"""Les programmes (22/12/2026) : « prête à 7 h 45, du lundi au vendredi, 21 °C et 50 % au départ ».

L'idée vient de l'écran « Prépare ton départ » de My Renault : une heure, des jours, la clim, la charge. Deux différences :
- tout reste sur le serveur, rien n'est écrit dans la voiture. Chez Renault, la charge d'un programme attend une plage
  horaire (22 h 30 à 6 h 30) : utile avec une prise à la maison, un piège sur une borne publique, où la voiture resterait
  branchée sans charger ;
- la batterie voulue devient un besoin, comme un trajet : elle relève l'objectif de charge, prévient quand la charge
  finira trop tard, et entre dans le rappel du soir.

La clim part comme pour « Je pars à » (`comfort.py`) : seulement si le temps le demande, avec l'annonce et « Pas cette fois ».
"""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta, timezone

from . import db, insights, notify
from .energy import heure
from .optimize import Need

MAX = 10                     # Renault en permet 3 ; au-delà de 10, c'est une erreur
SOC_RANGE, TEMP_RANGE = (10, 100), (16, 26)
SAME_DEPARTURE_MIN = 45      # un trajet ou un « Je pars à » à moins de 45 min : c'est le même départ, une seule clim
JOURS = insights.JOURS
FIELDS = ("title", "time", "days", "climate", "temperature", "soc", "enabled")


def _hm(s: str) -> time:
    try:
        h, m = str(s).split(":")[:2]
        return time(int(h), int(m))
    except (ValueError, TypeError) as e:
        raise ValueError("heure attendue sous la forme 07:45") from e


def _row(r) -> dict:
    return {"id": r["id"], "title": r["title"] or "", "time": r["at"], "days": json.loads(r["days"]),
            "climate": bool(r["climate"]), "temperature": r["temp_c"], "soc": r["soc"], "enabled": bool(r["enabled"])}


def every(con) -> list[dict]:
    return sorted((_row(r) for r in con.execute("SELECT * FROM program")), key=lambda p: (p["time"], p["id"]))


def get(con, pid: int) -> dict | None:
    r = con.execute("SELECT * FROM program WHERE id=?", (pid,)).fetchone()
    return _row(r) if r else None


def save(svc, changes: dict, pid: int | None = None) -> int:
    """Crée un programme, ou en change les champs donnés (les autres ne bougent pas). ValueError si ça n'a pas de sens."""
    con = svc.con
    p = {"title": "", "time": None, "days": [], "climate": True, "temperature": None, "soc": None, "enabled": True}
    if pid is not None:
        p = get(con, pid)
        if p is None:
            raise KeyError(pid)
    elif con.execute("SELECT COUNT(*) FROM program").fetchone()[0] >= MAX:
        raise ValueError(f"{MAX} programmes au plus : retire ou change un de ceux que tu as déjà")
    p |= {k: v for k, v in changes.items() if k in FIELDS}
    at = _hm(p["time"])
    days = sorted(set(p["days"] or []))
    if not days or any(d not in range(7) for d in days):
        raise ValueError("choisis au moins un jour")
    for v, (lo, hi), what in ((p["soc"], SOC_RANGE, "batterie"), (p["temperature"], TEMP_RANGE, "température")):
        if v is not None and not lo <= v <= hi:
            raise ValueError(f"{what} entre {lo} et {hi}")
    if not p["climate"] and p["soc"] is None:
        raise ValueError("choisis la clim, la batterie, ou les deux")
    vals = ((p["title"] or "").strip()[:60], f"{at:%H:%M}", json.dumps(days), int(bool(p["climate"])), p["temperature"],
            p["soc"], int(bool(p["enabled"])))
    if pid is None:
        pid = con.execute("INSERT INTO program(title, at, days, climate, temp_c, soc, enabled, created_ts) "
                          "VALUES(?,?,?,?,?,?,?,?)",
                          (*vals, datetime.now(timezone.utc).isoformat(timespec="seconds"))).lastrowid
    else:
        con.execute("UPDATE program SET title=?, at=?, days=?, climate=?, temp_c=?, soc=?, enabled=? WHERE id=?", (*vals, pid))
    con.commit()
    return pid


def delete(svc, pid: int) -> bool:
    from . import comfort
    n = svc.con.execute("DELETE FROM program WHERE id=?", (pid,)).rowcount
    svc.con.commit()
    comfort.forget(svc, f"hvac:prog{pid}:")
    return n > 0


# --------------------------------------------------------------------------- quand


def days_text(days: list[int]) -> str:
    """« du lundi au vendredi », « le week-end », « lundi, mercredi et vendredi »."""
    d = sorted(set(days))
    if len(d) == 7:
        return "tous les jours"
    if d == [5, 6]:
        return "le week-end"
    if len(d) == 1:
        return f"le {JOURS[d[0]]}"
    if len(d) > 2 and d[-1] - d[0] == len(d) - 1:
        return f"du {JOURS[d[0]]} au {JOURS[d[-1]]}"
    return ", ".join(JOURS[x] for x in d[:-1]) + f" et {JOURS[d[-1]]}"


def label(p: dict) -> str:
    return p["title"] or f"Départ de {heure(_hm(p['time']))}"


def said(p: dict) -> str:
    """Le même, au milieu d'une phrase : « pour Travail », « pour ton départ de 7 h 45 »."""
    return p["title"] or f"ton départ de {heure(_hm(p['time']))}"


def times(p: dict, now: datetime, hours: float):
    """Ses départs d'ici `hours` heures, à l'heure de la montre (changement d'heure compris). `now` : heure locale."""
    at, end = _hm(p["time"]), now + timedelta(hours=hours)
    for k in range(int(hours // 24) + 2):
        day = now.date() + timedelta(days=k)
        d = datetime.combine(day, at, now.tzinfo)
        if day.weekday() in p["days"] and now < d <= end:
            yield d


def next_time(p: dict, now: datetime) -> datetime | None:
    return next(times(p, now, 8 * 24), None)


def when_text(d: datetime, now: datetime) -> str:
    n = (d.date() - now.date()).days
    day = "aujourd'hui" if n == 0 else "demain" if n == 1 else JOURS[d.weekday()] + (" prochain" if n >= 7 else "")
    return f"{day} à {heure(d)}"


# --------------------------------------------------------------------------- ce que le reste du serveur en fait


def departures(svc, now: datetime, hours: float) -> list[dict]:
    """Les départs à préparer, pour `comfort.departures`."""
    return [{"id": f"prog{p['id']}", "title": label(p), "say": said(p), "depart": d, "manual": False, "program": True,
             "temp": p["temperature"]}
            for p in every(svc.con) if p["enabled"] and p["climate"] for d in times(p, now, hours)]


def need(svc, hours: float, now: datetime | None = None) -> Need | None:
    """La batterie la plus haute demandée d'ici `hours` heures, et pour quand."""
    now = (now or datetime.now(svc.tz)).astimezone(svc.tz)
    best = None
    for p in every(svc.con):
        d = next(times(p, now, hours), None) if p["enabled"] and p["soc"] else None
        if d and (best is None or (p["soc"], -d.timestamp()) > (best.soc, -best.by.timestamp())):
            best = Need(float(p["soc"]), d, f"{p['title']} (départ à {heure(d)})" if p["title"] else said(p))
    return best


# --------------------------------------------------------------------------- ce que l'écran montre


def _soc_at(fc: dict | None, when: datetime) -> float | None:
    """La batterie prévue à une heure donnée, lue sur la prévision (rythme, trajets, charge en cours)."""
    pts = [(datetime.fromisoformat(x["t"]), x["soc"]) for x in (fc or {}).get("points", [])]
    for (a, sa), (b, sb) in zip(pts, pts[1:]):
        if a <= when <= b:
            span = (b - a).total_seconds()
            return sb if span <= 0 else sa + (sb - sa) * (when - a).total_seconds() / span
    return None


def _climate_note(svc, p: dict, d: datetime, now: datetime) -> tuple[str | None, bool, str | None]:
    """(ce qui est prévu pour la clim, écartée pour cette fois, clé pour « Pas cette fois »)."""
    from . import comfort
    cfg = svc.cfg["comfort"]
    if not p["climate"]:
        return None, False, None
    temp = f"{p['temperature'] or cfg['target_temp_c']:g} °C"
    key = comfort.action_key(f"prog{p['id']}", d)
    row = svc.con.execute("SELECT * FROM scheduled_action WHERE key=?", (key,)).fetchone()
    if row and row["status"] == "skipped":
        return "Pas cette fois : rien ne sera lancé.", True, None
    if row and row["status"] == "pending":
        why = json.loads(row["payload"] or "{}").get("why")
        start = heure(datetime.fromisoformat(row["due_ts"]).astimezone(svc.tz))
        return f"Clim à {start}, {temp} visés" + (f" ({why})" if why else "") + ".", False, key
    if d - now <= timedelta(hours=25):
        home = svc.car_place() or svc.home_place()
        out = svc.temp_fn(home.lat, home.lon, d) if home else None
        if out is not None and comfort.lead_minutes(out, cfg)[0] is None:
            return f"Rien à lancer : {out:.0f} °C dehors à cette heure-là.", False, None
    return f"{temp} au départ, si le temps le demande.", False, None


def _soc_note(p: dict, then: float | None, limit: float | None) -> tuple[bool | None, str | None]:
    want = p["soc"]
    if not want:
        return None, None
    ok = None if then is None else then >= want - 1
    if limit and want > limit and not ok:
        return ok, f"La limite de charge est réglée à {limit:.0f} % : monte-la avant de brancher."
    if then is None:
        return None, None
    return ok, f"Environ {then:.0f} % prévus." if ok else f"Environ {then:.0f} % prévus : à recharger d'ici là."


def view(svc, now: datetime | None = None) -> dict:
    now = (now or datetime.now(svc.tz)).astimezone(svc.tz)
    cfg = svc.cfg["comfort"]
    progs = every(svc.con)
    fc = insights.forecast(svc, now, days=8) if any(p["enabled"] and p["soc"] for p in progs) else None
    lim = db.get_meta(svc.con, "vehicle:limit")
    items = []
    for p in progs:
        it = {**p, "label": label(p), "days_text": days_text(p["days"]), "next": None, "next_text": None,
              "climate_note": None, "skipped": False, "climate_key": None, "soc_then": None, "soc_ok": None, "soc_note": None}
        d = next_time(p, now) if p["enabled"] else None
        if d:
            then = _soc_at(fc, d) if p["soc"] else None
            it |= {"next": d.isoformat(timespec="minutes"), "next_text": when_text(d, now),
                   "soc_then": None if then is None else round(then)}
            it["climate_note"], it["skipped"], it["climate_key"] = _climate_note(svc, p, d, now)
            it["soc_ok"], it["soc_note"] = _soc_note(p, then, float(lim) if lim else None)
        items.append(it)
    from . import nudges
    on, ready, ev = insights.notif_prefs(svc.con), notify.ready(svc.cfg["notify"]), svc.cfg["evening"]
    return {"notice_min": cfg["notice_min"] if ready and on["prechauffage"] else None,   # ce qui partira vraiment
            "evening_at": nudges.evening_time(svc) if ready and ev["enabled"] and on["soir_dehors"] and on["soir_maison"] else None,
            "items": items, "max": MAX, "target_temp_c": cfg["target_temp_c"], "heat_below_c": cfg["heat_below_c"],
            "cool_above_c": cfg["cool_above_c"], "limit": float(lim) if lim else None,
            "climate_available": bool(cfg["enabled"] and (getattr(svc.provider(), "supports_hvac", False) or cfg.get("dry_run")))}


def saved_text(svc, pid: int, now: datetime | None = None) -> str:
    """La confirmation, en une phrase."""
    now = (now or datetime.now(svc.tz)).astimezone(svc.tz)
    p = get(svc.con, pid)
    if not p["enabled"]:
        return f"{label(p)} : en pause"
    d = next_time(p, now)
    return f"{label(p)} : {days_text(p['days'])}, prochain départ {when_text(d, now)}"
