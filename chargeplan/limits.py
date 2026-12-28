"""La limite de charge de la voiture : celle qu'on conseille et pourquoi, ce que donne chaque palier (km, heure de fin), et si
elle s'arrête trop tôt pour ce qui t'attend. L'idée du réglage sur la voiture vient de l'écran « Battery settings » de
My Renault (capture d'Augustin du 22/12/2026) ; le conseil d'après les vrais trajets et les heures sont les nôtres."""

from __future__ import annotations

from datetime import datetime, timedelta

from . import db, insights, session
from .optimize import LIMIT_WHY, Need, _ceil5
from .vehicle import latest_state

ASKED = "il te faut"
MIN, MAX, STEP = 55, 100, 5   # ce que la voiture accepte (renault-api, `set_limit`)


def known(con) -> int | None:
    """La limite réglée dans la voiture, si on la connaît."""
    v = db.get_meta(con, "vehicle:limit")
    return int(min(100.0, float(v))) if v else None


def too_low(svc) -> Need | None:
    """Ce qu'il faut pour le prochain trajet (ou programme), quand la voiture s'arrêterait avant."""
    lim = known(svc.con)
    if lim is None or lim >= 100:
        return None
    need = svc.upcoming_need()
    return need if need and min(100.0, need.soc) > lim + 0.5 else None


def _asked(need: Need | None) -> str:
    return f"{need.why or 'prochain trajet'} : {ASKED} {min(100.0, need.soc):.0f} %" if need else ""


def advice(svc, now: datetime | None = None) -> dict:
    """{"pct", "why"} : l'objectif de la charge en cours s'il y en a une, sinon 80 %, ou ce que demande le prochain trajet."""
    from .service import is_coarse
    sess, st = session.current(svc, now), latest_state(svc.con)
    if sess and st and st.plugged and st.charging and st.soc is not None:
        a = sess["advice"]
        if not a.get("beyond") and a.get("target_reason") != LIMIT_WHY and (a.get("target_soc") or 0) > st.soc:
            why = a.get("target_reason") or ""
            if is_coarse() and ASKED in why:   # gardée avec la charge, elle cite un trajet et ses kilomètres exacts
                why = _asked(svc.upcoming_need())
            return {"pct": max(MIN, _ceil5(a["target_soc"])), "why": why}
    daily = int(svc.cfg["charging"]["daily_target_pct"])
    need = svc.upcoming_need()
    if need and need.soc > daily:
        return {"pct": _ceil5(need.soc), "why": _asked(need)}
    return {"pct": max(MIN, daily), "why": f"{daily} % au quotidien, ça ménage la batterie"}


def view(svc, now: datetime | None = None) -> dict:
    now = now or datetime.now(svc.tz)
    st, sess = latest_state(svc.con), session.current(svc, now)
    soc = float(st.soc) if st and st.soc is not None else None
    steps = list(range(MIN, MAX + 1, STEP))
    a = (sess or {}).get("advice") or {}
    at: dict[int, datetime] = {}
    charging = bool(sess and st and st.plugged and session.speed(svc, sess, st, now)["status"] == "charging")
    if charging:
        goal = a.get("target_soc")
        found = insights.milestones(svc, now, sorted({*steps, *([goal] if goal else [])})) or {}
        at = {x["soc"]: datetime.fromisoformat(x["at"]) for x in found.get("steps") or []}
        if a.get("eta_target") and goal in at:   # l'heure de l'objectif est déjà affichée partout : les autres la suivent
            shift = datetime.fromisoformat(a["eta_target"]) - at[goal]
            at = {p: max(now, t + shift) for p, t in at.items()}
    per_pct = st.autonomy_km / soc if st and st.autonomy_km and soc and soc >= 10 else None
    by = datetime.fromisoformat(a["unplug_by"]) if charging and a.get("unplug_by") else None

    def option(p: int) -> dict:
        t = at.get(p)
        return {"pct": p, "km": round(per_pct * p) if per_pct else None, "reached": soc is not None and soc >= p,
                "at": t.astimezone(svc.tz).isoformat(timespec="minutes") if t else None,
                "late": bool(t and by and t > by + timedelta(minutes=1))}
    return {"limit": known(svc.con), "min": MIN, "max": MAX, "step": STEP, "soc": soc, "charging": charging,
            "daily": int(svc.cfg["charging"]["daily_target_pct"]), "advised": advice(svc, now),
            "unplug_by": a.get("unplug_by") if charging else None, "options": [option(p) for p in steps]}
