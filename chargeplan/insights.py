"""Ce que l'appli dit d'elle-même : rythme de conso, batterie prévue sur 7 jours, brief du jour, courbe de charge.

Le serveur reste le cerveau : l'appli web (et plus tard l'iPhone, la montre) ne fait qu'afficher ces résultats.
Tout ce qui est estimé le dit (« environ », « à ton rythme »), avec la base du calcul.
"""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
from datetime import datetime, time, timedelta, timezone
from statistics import median

from . import db, money
from .energy import heure
from .money import eur as euros
from .security import safe
from .vehicle import latest_state

log = logging.getLogger(__name__)

FLOOR_PCT = 20.0  # sous ce %, l'appli conseille de recharger
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
JOURS_COURTS = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]
PAINTS = ("schiste", "titane", "minuit", "perle", "abysse", "braise", "sauge")


def _utc(s: str) -> datetime:
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _state_time(st) -> datetime | None:
    for ref in (st.data_ts, st.ts):
        if ref:
            try:
                return _utc(ref)
            except ValueError:
                continue
    return None


def day_name(d: datetime, now: datetime) -> str:
    """« ce soir », « demain », « jeudi », « jeudi 17 » (au-delà d'une semaine), « jeudi 17 février » (d'un mois)."""
    delta = (d.date() - now.date()).days
    if delta <= 0:
        return "ce soir" if d.hour >= 17 else "aujourd'hui"
    if delta == 1:
        return "demain"
    if delta < 7:
        return JOURS[d.weekday()]
    from .monthly import MOIS
    return f"{JOURS[d.weekday()]} {d.day}" + (f" {MOIS[d.month - 1]}" if delta > 28 else "")


def moment(d: datetime, now: datetime) -> str:
    """« jeudi matin », « dans la nuit de mercredi à jeudi », « ce soir » : assez précis pour une estimation."""
    if d.hour < 6:
        veille = d - timedelta(days=1)
        if (d.date() - now.date()).days <= 0:
            return "cette nuit"
        if (d.date() - now.date()).days == 1:
            return "cette nuit"
        return f"dans la nuit de {JOURS[veille.weekday()]} à {JOURS[d.weekday()]}"
    part = "matin" if d.hour < 12 else "après-midi" if d.hour < 18 else "soir"
    day = day_name(d, now)
    if day in ("ce soir", "aujourd'hui"):
        return "ce soir" if part == "soir" else f"cet {part}" if part == "après-midi" else f"ce {part}"
    return f"{day} {part}"


def advise_evening(x: datetime, now: datetime) -> datetime:
    """Le soir (20 h) où brancher pour ne pas passer sous le plancher à `x`."""
    eve = x.replace(hour=20, minute=0, second=0, microsecond=0)
    if x.hour < 20:
        eve -= timedelta(days=1)
    return max(eve, now)


# ---------------------------------------------------------------- rythme de consommation
BIG_DAY_KM = 80   # une journée de grand trajet, au moins
BIG_DAY_X = 3     # et trois fois une journée ordinaire : qui fait 100 km tous les jours garde son rythme


TRIP_DAYS = "calendar:trip_days"
NOTED_KM = 10  # une journée qui porte un trajet noté, et vraiment roulée, n'est pas ordinaire : il est compté à part


def note_trip_days(con, trips: list[dict], now: datetime) -> None:
    """Le jour d'un trajet du calendrier, noté à l'heure du départ : après coup, le calendrier peut avoir changé, et ce jour-là
    passait pour un jour ordinaire (revue du 24/12/2026)."""
    days = json.loads(db.get_meta(con, TRIP_DAYS) or "[]")
    kept = {d for d in days if d >= (now - timedelta(days=35)).date().isoformat()}
    kept |= {t["depart"][:10] for t in trips if not t.get("invited")
             and abs(datetime.fromisoformat(t["depart"]) - now) <= timedelta(hours=1)}
    if sorted(kept) != days:
        with contextlib.suppress(sqlite3.OperationalError):   # base pleine : noté au passage suivant
            db.set_meta(con, TRIP_DAYS, json.dumps(sorted(kept)))


def ordinary_rate(con, now: datetime, days: int = 28, min_days: float = 5) -> dict | None:
    """% de batterie consommés un jour ordinaire, d'après les relevés, journées de grand trajet à part.

    Les grands trajets à venir sont comptés un par un dans la prévision : les laisser aussi dans le rythme les
    comptait deux fois (21/12/2026 : 9,4 % par jour annoncés pour 3 % réels, 0 % prévu à 7 jours pour 63 % relevés).
    Les trous de relevés (serveur arrêté) ne comptent ni en % ni en jours. None : pas encore assez de relevés."""
    since = (now - timedelta(days=days)).astimezone(timezone.utc).isoformat()
    until = now.astimezone(timezone.utc).isoformat()
    rows = con.execute("SELECT ts, soc, mileage_km, plug FROM vehicle_state WHERE ts >= ? AND ts <= ? "
                       "AND soc IS NOT NULL ORDER BY ts", (since, until)).fetchall()
    per_day: dict = {}
    odo = rows[0]["mileage_km"] if rows else None  # le dernier kilométrage connu : un relevé peut arriver sans
    for a, b in zip(rows, rows[1:]):
        km = max(0.0, b["mileage_km"] - odo) if odo is not None and b["mileage_km"] is not None else 0.0
        odo = b["mileage_km"] if b["mileage_km"] is not None else odo
        t = _utc(b["ts"]).astimezone(now.tzinfo)
        span = (t - _utc(a["ts"])).total_seconds() / 86400
        if span > 0.5:
            continue
        # une journée va de 3 h à 3 h : un retour après minuit garde ses km et sa batterie du même côté
        d = per_day.setdefault((t - timedelta(hours=3)).date(), {"span": 0.0, "drop": 0.0, "km": 0.0})
        d["span"] += span
        d["km"] += km
        if not a["plug"] and not b["plug"]:
            d["drop"] += a["soc"] - b["soc"]
    noted = {datetime.fromisoformat(r["depart_ts"]).date().isoformat() for r in
             con.execute("SELECT depart_ts FROM planned_trip WHERE depart_ts >= ?", (since[:10],)) if r["depart_ts"]}
    noted |= set(json.loads(db.get_meta(con, TRIP_DAYS) or "[]"))
    per_day = {k: d for k, d in per_day.items() if k.isoformat() not in noted or d["km"] < NOTED_KM}
    driven = sorted(d["km"] for d in per_day.values() if d["km"] >= 1)
    big = max(BIG_DAY_KM, BIG_DAY_X * driven[len(driven) // 2]) if driven else BIG_DAY_KM
    kept = [d for d in per_day.values() if d["km"] < big]
    span, used = sum(d["span"] for d in kept), sum(d["drop"] for d in kept)
    if span < min_days or used <= 0:
        return None
    return {"pct_day": round(used / span, 1), "days": round(span), "charges": 0, "ordinary": True}


DAY_FROM, DAY_TO = 7, 22   # la voiture ne s'use que le jour : garée la nuit, elle ne perd rien (mesuré, 16 nuits en décembre 2026)
_DAY = timedelta(hours=DAY_TO - DAY_FROM)


def _daytime(day, tz) -> tuple[datetime, datetime]:
    return datetime.combine(day, time(DAY_FROM), tz), datetime.combine(day, time(DAY_TO), tz)


def ordinary_days(a: datetime, b: datetime, tz) -> float:
    """Combien de journées ordinaires entre `a` et `b`, la nuit ne comptant pas."""
    a, b = a.astimezone(tz), b.astimezone(tz)
    n, d = timedelta(0), a.date()
    while d <= b.date():
        lo, hi = _daytime(d, tz)
        n += max(timedelta(0), min(b, hi) - max(a, lo))
        d += timedelta(days=1)
    return n / _DAY


def after_ordinary_days(a: datetime, days: float, tz) -> datetime:
    """L'inverse : le moment où `days` journées ordinaires seront passées depuis `a`."""
    a, left, d = a.astimezone(tz), _DAY * days, a.astimezone(tz).date()
    while True:
        lo, hi = _daytime(d, tz)
        free = hi - max(a, lo)
        if left <= free:
            return max(a, lo) + left
        left -= max(timedelta(0), free)
        d += timedelta(days=1)


def daily_rate(con, now: datetime, days: int = 60, min_span_days: float = 10) -> dict | None:
    """% de batterie consommés par jour : un jour ordinaire d'après les relevés, sinon l'historique des charges.

    Sans assez de relevés (les premiers jours d'un serveur) : le % perdu par jour entre deux charges, en prenant la
    médiane. La moyenne mêlait les grands trajets, déjà comptés un par un : 68 points d'écart à 7 jours sur les vraies
    données (revue du 23/12/2026). Une charge absente de l'historique donne une baisse négative, écartée."""
    seen = ordinary_rate(con, now)
    if seen:
        return seen
    since = (now - timedelta(days=days)).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    mine = owned_since(con)
    if mine and mine > since[:10]:
        since = mine
    rows = con.execute("SELECT start_ts, soc_start, soc_end FROM charge_history WHERE start_ts >= ? "
                       "AND soc_start IS NOT NULL AND soc_end IS NOT NULL ORDER BY start_ts", (since,)).fetchall()
    st = latest_state(con)
    if len(rows) < 3 or not st or st.soc is None:
        return None
    t0, t1 = _utc(rows[0]["start_ts"]), _state_time(st) or now
    span = (t1 - t0).total_seconds() / 86400
    if span < min_span_days:
        return None
    pace = []
    ends = [*((_utc(r["start_ts"]), r["soc_start"]) for r in rows[1:]), (t1, st.soc)]
    for r, (t, soc) in zip(rows, ends):
        gap = (t - _utc(r["start_ts"])).total_seconds() / 86400
        if gap >= 0.5 and r["soc_end"] >= soc:
            pace.append((r["soc_end"] - soc) / gap)
    if not pace or median(pace) <= 0:
        return None
    return {"pct_day": round(median(pace), 1), "days": round(span), "charges": len(rows)}


# ---------------------------------------------------------------- batterie prévue
def forecast(svc, now: datetime | None = None, days: int = 7, trips: list[dict] | None = None) -> dict | None:
    """% prévu jour par jour : rythme habituel, plus les grands trajets connus, depuis le dernier relevé.

    Renvoie aussi le moment où il faut recharger (sous FLOOR_PCT, ou pas assez pour un trajet).
    """
    asked, now = now, now or datetime.now(svc.tz)
    st = latest_state(svc.con)
    if not st or st.soc is None:
        return None
    rate = daily_rate(svc.con, now)
    r = rate["pct_day"] if rate else 0.0
    soc, t = float(st.soc), now
    note = None
    sess = svc.con.execute("SELECT advice FROM charge_session WHERE end_ts IS NULL ORDER BY id DESC LIMIT 1").fetchone()
    if sess and st.plugged:
        adv = json.loads(sess["advice"] or "{}")
        if adv.get("target_soc") and adv.get("eta_target"):
            eta = datetime.fromisoformat(adv["eta_target"])
            if eta > now:  # on part du % visé, à l'heure où il sera atteint
                soc, t = float(adv["target_soc"]), eta
                note = f"en charge jusqu'à {adv['target_soc']} %"
    if trips is None:
        try:
            trips = svc.upcoming_trip_list(hours=days * 24, now=asked)
        except Exception as e:  # noqa: BLE001
            log.warning("trajets à venir illisibles : %s", safe(e))
            trips = []
    events = []
    for tr in trips:
        p = tr.get("plan")
        if not p or tr.get("invited"):
            continue
        dep = datetime.fromisoformat(tr["depart"])
        if dep.tzinfo is None:
            dep = dep.replace(tzinfo=svc.tz)
        events.append({"t": max(dep, now), "title": tr["title"], "used": p.energy.soc_used_pct, "leg": tr.get("leg"),
                       "needed": float(p.soc_target), "km": p.distance_km, "round_trip": tr.get("round_trip"),
                       "before": tr.get("soc_before"), "left": tr.get("soc_left")})
        if tr.get("back_used"):   # garée dehors ce soir : le retour à la maison, compté avant ce trajet
            back = max(now, min(dep, now.replace(hour=20, minute=0, second=0, microsecond=0)))
            events.append({"t": back, "back": tr["back_used"]})
    events.sort(key=lambda e: e["t"])
    if events and t > now and events[0]["t"] < t:   # elle part avant la fin de la charge
        soc, t = float(st.soc), now

    end = (now + timedelta(days=days)).replace(hour=23, minute=59, second=0, microsecond=0)
    points = [{"t": now.isoformat(timespec="minutes"), "soc": round(float(st.soc), 1), "kind": "now"}]
    if t > now:
        points.append({"t": t.isoformat(timespec="minutes"), "soc": soc, "kind": "charge"})
    charge_by = None
    low_after = None   # le trajet qui a fait passer sous le plancher
    out_trips = []

    def at(t_from, soc_from, t_to):
        return soc_from - r * ordinary_days(t_from, t_to, svc.tz)

    def floor_crossing(t_from, soc_from, t_to):
        if r <= 0 or soc_from <= FLOOR_PCT:
            return t_from if soc_from < FLOOR_PCT else None
        t_x = after_ordinary_days(t_from, (soc_from - FLOOR_PCT) / r, svc.tz)
        return t_x if t_x <= t_to else None

    day_ends = []
    d = now.replace(hour=23, minute=59, second=0, microsecond=0)
    while d <= end:
        day_ends.append(d)
        d += timedelta(days=1)
    marks = sorted([(e["t"], "trip", e) for e in events if now <= e["t"] <= end]
                   + [(x, "day", None) for x in day_ends], key=lambda m: m[0])
    for when, kind, ev in marks:
        if when < t:
            continue
        if charge_by is None:
            x = floor_crossing(t, soc, when)
            if x is not None:
                charge_by = {"t": x.isoformat(timespec="minutes"), "soc": FLOOR_PCT,
                             "advise": advise_evening(x, now).isoformat(timespec="minutes"),
                             "reason": f"sous {FLOOR_PCT:.0f} % "
                                       + (f"après {low_after}" if low_after and x == t else moment(x, now))}
        soc, t = at(t, soc, when), when
        if kind == "trip" and ev.get("back"):
            soc = max(0.0, soc - max(0.0, ev["back"] - r))
            points.append({"t": when.isoformat(timespec="minutes"), "soc": round(soc, 1), "kind": "back"})
        elif kind == "trip":
            soc = ev["before"] if ev["before"] is not None else soc   # le même chiffre que sur la ligne du trajet
            before = soc = max(0.0, soc)  # une batterie ne descend pas sous zéro : elle aura été rechargée d'ici là
            # plus de 100 % : le trajet dépasse une charge, on part pleine et on s'arrête en route
            need, stop = min(100, round(ev["needed"])), ev["needed"] > 100
            enough = before >= (99 if stop else ev["needed"])
            out_trips.append({"t": when.isoformat(timespec="minutes"), "title": ev["title"],
                              "soc_before": round(before, 1), "soc_needed": need, "stop": stop,
                              "km": round(ev["km"]), "ok": enough, "leg": ev["leg"]})
            if charge_by is None and not enough:
                charge_by = {"t": when.isoformat(timespec="minutes"), "soc": need,
                             "advise": advise_evening(when, now).isoformat(timespec="minutes"),
                             "reason": f"pour {'rentrer de ' if ev['leg'] == 'retour' else ''}{ev['title']}, il faut {need} % au départ"
                                       + (" et un arrêt en route" if stop else "")}
            points.append({"t": when.isoformat(timespec="minutes"), "soc": round(before, 1), "kind": "trip",
                           "label": ev["title"]})
            # un trajet prend la place d'une journée ordinaire (déjà comptée dans le rythme), il ne s'y ajoute pas
            soc = ev["left"] if ev["left"] is not None else max(0.0, soc - max(0.0, ev["used"] - r))
            low_after = ev["title"] if soc < FLOOR_PCT else None
            points.append({"t": when.isoformat(timespec="minutes"), "soc": round(soc, 1), "kind": "after"})
        else:
            points.append({"t": when.isoformat(timespec="minutes"), "soc": round(max(0.0, soc), 1), "kind": "day"})
    # au-delà de l'horizon : quand passera-t-on sous le plancher ?
    later = None
    if charge_by is None and r > 0 and soc > FLOOR_PCT:
        x = after_ordinary_days(t, (soc - FLOOR_PCT) / r, svc.tz)
        later = {"t": x.isoformat(timespec="minutes"), "label": moment(advise_evening(x, now), now)}
    days_out = []
    for p in points:
        if p["kind"] == "day":
            dt = datetime.fromisoformat(p["t"])
            days_out.append({"date": dt.date().isoformat(), "label": f"{JOURS_COURTS[dt.weekday()]} {dt.day}",
                             "soc": p["soc"], "below": p["soc"] < FLOOR_PCT})
    return {
        "rate": rate, "rate_kwh_day": round(r * svc.profile.usable_kwh / 100, 1) if rate else None,
        "floor": FLOOR_PCT, "points": points, "days": days_out, "trips": out_trips,
        "charge_by": charge_by, "later": later, "note": note,
        "basis": ((f"à ton rythme des {rate['days']} derniers jours ({rate['pct_day']:.1f} % par jour, "
                  + ("grands trajets à part)" if rate.get("ordinary") else f"d'après {rate['charges']} charges)")
                  ).replace(".", ",") if rate
                  else "pas assez d'historique de charges pour connaître ton rythme"),
    }


# ---------------------------------------------------------------- brief du jour
def _fmt_pct(x: float) -> str:
    return f"{x:.0f} %"


def cold_note(svc, st, now: datetime) -> str | None:
    """« Demain 7 h : -3 °C, compte environ 25 % de conso en plus. » (météo à la position de la voiture)."""
    if st is None or st.lat is None:
        return None
    morning = (now + timedelta(days=1)).replace(hour=7, minute=0, second=0, microsecond=0)
    key = f"meteo:{st.lat:.2f},{st.lon:.2f}:{morning:%Y%m%d%H}"
    cached = db.get_meta(svc.con, key)
    if cached is None:
        try:
            temp = svc.temp_fn(st.lat, st.lon, morning)
        except Exception as e:  # noqa: BLE001
            log.debug("météo de demain : %s", safe(e))
            return None
        db.set_meta(svc.con, key, "" if temp is None else str(temp))
    else:
        temp = float(cached) if cached else None
    if temp is None or temp > 3:
        return None
    c = svc.profile.consumption
    pen = min(c.cold_penalty_max, max(0.0, (c.mild_temp_c - temp) * c.cold_penalty_per_deg))
    t = f"{round(temp) or 0:.0f}".replace("-", "\u2212")
    return f"Demain 7 h : {t} °C, compte environ {pen * 100:.0f} % de conso en plus."


def brief(svc, now: datetime | None = None) -> dict:
    """Une phrase qui dit ce qui compte maintenant, une ligne de détail, un ton (ok, charge, warn, bad)."""
    from . import limits, session
    asked, now = now, now or datetime.now(svc.tz)
    st = latest_state(svc.con)
    fc = forecast(svc, asked)
    health = svc.health()
    if health["vehicle"] != "ok":
        # compte pas relié, jeton expiré, Renault en panne : le dire avant tout, sinon l'écran montre un relevé qui
        # vieillit comme celui d'une voiture garée (revue d'usage du 16/12/2026)
        return {"title": "Voiture non relevée.", "detail": health["text"], "extra": [], "tone": "warn",
                "forecast": fc}
    if not st or st.soc is None:
        manual = svc.cfg["vehicle"]["provider"] == "manual"
        return {"title": "Pas encore de relevé de la voiture.",
                "detail": "Saisis le % à la main." if manual else "Le premier relevé arrive : actualise dans un instant.",
                "extra": [], "tone": "warn", "forecast": fc}
    soc = float(st.soc)
    sess = session.current(svc, now)
    extra = []
    tone, title, detail = "ok", "", ""
    if sess and st.plugged:
        a = sess.get("advice") or {}
        v = session.speed(svc, sess, st, now)
        lim, short = limits.known(svc.con), limits.too_low(svc)
        if short and v["status"] == "ended" and soc < min(100.0, short.soc) - 0.5:
            tone, title = "warn", f"Arrêtée à {_fmt_pct(soc)}, ta limite."
            detail = f"{short.why} : il te faut {_fmt_pct(min(100.0, short.soc))}. Remonte la limite de charge."
        elif short and st.charging and v["status"] == "charging" and v["tone"] != "bad":
            tone, title = "warn", f"Elle s'arrêtera à {lim} %, ta limite."
            detail = f"{short.why} : il te faut {_fmt_pct(min(100.0, short.soc))}. Remonte la limite de charge."
        elif not st.charging and (v["status"] == "ended" or soc >= float(a.get("target_soc") or 101) - 1):
            tone, title = "ok", f"Charge terminée : {_fmt_pct(soc)}."
            detail = "Tu peux la débrancher."
        elif v["status"] == "planned":
            tone, title = "warn", "Branchée, charge programmée."
            detail = "Elle attend l'heure réglée dans la voiture ou dans My Renault."
        elif v["status"] == "silent":
            tone, title = "warn", "Plus de nouvelles de la charge."
            detail = f"{v['label'][:1].upper()}{v['label'][1:]}, à {_fmt_pct(soc)}. Vérifie qu'elle charge encore."
        elif v["status"] == "waiting" and v["tone"] == "wait":
            tone, title = "ok", "Branchée, elle attend le courant."
            detail = "Reste près de la borne : tu sauras dans quelques minutes si ça charge."
        elif not st.charging:
            tone, title = "bad", "Branchée, mais elle ne charge pas."
            detail = "Aucun courant ne passe : repasse ton badge, ou essaie une autre prise."
            if sess.get("charge_start_ts") and soc > (sess.get("start_soc") or soc):
                title = f"La charge s'est arrêtée à {_fmt_pct(soc)}."
                detail = "Le courant ne passe plus : regarde l'écran de la borne, ou l'appli de l'opérateur."
        else:
            eta = datetime.fromisoformat(a["eta_target"]).astimezone(svc.tz) if a.get("eta_target") else None
            tone = "bad" if v["tone"] == "bad" else "charge"
            title = f"En charge : {a.get('target_soc', '?')} % vers {heure(eta)}." if eta else "En charge."
            if v["tone"] == "bad":
                detail = f"{v['label'][:1].upper()}{v['label'][1:]}. Il y a peut-être mieux à côté."
            elif a.get("unplug_by"):
                u = datetime.fromisoformat(a["unplug_by"]).astimezone(svc.tz)
                detail = f"À débrancher avant {heure(u)} : {a.get('unplug_reason') or 'heure limite'}."
            elif a.get("cost_to_target") is not None:
                detail = f"Environ {euros(a['cost_to_target'])} jusqu'à {a.get('target_soc')} %."
            if v["tone"] != "bad" and lim and lim >= float(a.get("target_soc") or 101) + 5:
                detail = f"{detail} Elle ira jusqu'à {lim} %, ta limite.".strip()   # l'objectif n'arrête pas la voiture
    elif st.plugged:
        tone, title, detail = "ok", f"Branchée, {_fmt_pct(soc)}.", "Elle ne charge pas : c'est peut-être la limite atteinte."
    if not title:
        cb = fc.get("charge_by") if fc else None
        nxt_trip = next((x for x in (fc or {}).get("trips", []) if not x["ok"]), None)
        if soc < FLOOR_PCT:
            tone, title = "bad", f"Batterie basse : {_fmt_pct(soc)}."
            detail = "Recharge dès que possible. Les bornes fiables les plus proches sont plus bas."
        elif nxt_trip:
            when = datetime.fromisoformat(nxt_trip["t"]).astimezone(svc.tz)
            tone = "warn"
            title = (f"Recharge sur place avant de rentrer, {day_name(when, now)}." if nxt_trip.get("leg") == "retour"
                     else f"Recharge avant {nxt_trip['title']}, {day_name(when, now)}.")
            left = nxt_trip["soc_before"]
            detail = (f"Il te faudra {nxt_trip['soc_needed']} % au départ"
                      + (" et un arrêt en route" if nxt_trip["stop"] else "")
                      + (f", tu en aurais environ {left:.0f} %." if left >= FLOOR_PCT
                         else ". D'ici là, la batterie sera presque vide."))
        elif cb:
            eve = datetime.fromisoformat(cb["advise"]).astimezone(svc.tz)
            soon = (eve.date() - now.date()).days <= 1
            tone = "warn" if soon else "ok"
            title = (f"Recharge conseillée {moment(eve, now)}." if soon
                     else f"Tranquille jusqu'à {moment(eve, now)}.")
            detail = f"À ton rythme, tu passeras {cb['reason']}."
        elif fc and fc.get("later"):
            tone = "ok"
            title = f"Tranquille jusqu'à {fc['later']['label']}."
            detail = f"{_fmt_pct(soc)}, de quoi faire environ {st.autonomy_km:.0f} km." if st.autonomy_km else ""
        else:
            title = f"{_fmt_pct(soc)}" + (f", de quoi faire environ {st.autonomy_km:.0f} km." if st.autonomy_km else ".")
    try:
        w = svc.weather(now)
    except Exception:  # noqa: BLE001
        w = None
    if w and (w.get("code") in (56, 57, 66, 67) or ((w.get("temp") or 9) <= 1 and w.get("icon") in ("pluie", "neige"))):
        extra.append(f"{w['label'].capitalize()} à {w['temp']:.0f} °C : routes glissantes possibles.".replace("-0 ", "0 ")
                     .replace("-", "\u2212"))
    try:
        pk = svc.parking(now)
    except Exception:  # noqa: BLE001
        pk = {}
    lead = (pk.get("settings") or {}).get("lead_days", 2)
    if pk.get("end") is not None and pk.get("days_left") is not None and pk["days_left"] <= lead:
        e = datetime.fromisoformat(pk["end"])
        extra.append(("Ton abonnement résident est terminé depuis " if pk["days_left"] < 0
                      else "Ton abonnement résident se termine ") + f"{day_name(e, now)} : renouvelle-le.")
    cold = cold_note(svc, st, now)
    if cold:
        extra.append(cold)
    return {"title": title, "detail": detail, "extra": extra, "tone": tone, "forecast": fc}


# ---------------------------------------------------------------- courbe de charge
def charge_curve(svc, now: datetime | None = None) -> dict | None:
    """Courbe prévue de la session en cours (% et kW dans le temps) et relevés réels depuis le branchement."""
    now = now or datetime.now(svc.tz)
    sess = svc.con.execute("SELECT * FROM charge_session WHERE end_ts IS NULL ORDER BY id DESC LIMIT 1").fetchone()
    if not sess:
        return None
    from . import session
    if session.status_of(svc, dict(sess), latest_state(svc.con)) in ("waiting", "planned"):
        return None   # rien ne passe : aucune courbe à dessiner
    adv = json.loads(sess["advice"] or "{}")
    start = session.power_since(dict(sess))
    soc0 = float(sess["start_soc"] or adv.get("soc_now") or 0)
    target = float(adv.get("target_soc") or 80)
    kw = float(adv.get("charger_kw") or (svc.profile.ac_effective_kw or svc.profile.ac_max_kw))
    dc = bool(adv.get("dc", sess["dc"]))
    st = latest_state(svc.con)
    v = session.speed(svc, dict(sess), st, now) if st else {}
    slices = session.tuned(svc, v, dc).simulate_charge(soc0, 100.0, kw, dc, step_pct=1.0)
    plan, t, soc = [{"t": start.isoformat(timespec="minutes"), "soc": round(soc0, 1), "kw": None}], start, soc0
    for minutes, _kwh, p in slices:
        t += timedelta(minutes=minutes)
        soc = min(100.0, soc + 1.0)
        plan.append({"t": t.isoformat(timespec="minutes"), "soc": round(soc, 1), "kw": round(p, 1)})
    real = []
    since = start.astimezone(timezone.utc).isoformat()
    for r in svc.con.execute("SELECT ts, data_ts, soc, power_kw FROM vehicle_state WHERE ts >= ? ORDER BY ts",
                             (since,)):
        if r["soc"] is None:
            continue
        ref = r["data_ts"] or r["ts"]
        real.append({"t": _utc(ref).isoformat(timespec="minutes"), "soc": r["soc"], "kw": r["power_kw"]})
    return {"start": start.isoformat(timespec="minutes"), "soc_start": soc0, "target": target, "dc": dc,
            "charger_kw": kw, "plan": plan, "real": real, "now": now.isoformat(timespec="minutes")}


# ---------------------------------------------------------------- paliers de la charge en cours
def milestones(svc, now: datetime | None = None, steps=(80, 85, 90, 95, 100)) -> dict | None:
    """Heure prévue de chaque palier au-dessus du % actuel, au rythme réellement constaté (montée du %), avec la
    courbe de la voiture pour la fin de charge (elle ralentit au-dessus de 90 % en DC)."""
    from . import session
    now = now or datetime.now(svc.tz)
    sess = session.open_session(svc.con)
    st = latest_state(svc.con)
    if not sess or not st or st.soc is None or not st.plugged:
        return None
    v = session.speed(svc, sess, st, now)
    if v["status"] in ("waiting", "planned", "error", "silent"):
        return None   # aucun courant : aucune heure à annoncer
    adv = json.loads(sess["advice"] or "{}")
    dc = bool(sess["dc"])
    kw = v["kw"] or v["max_kw"] or adv.get("charger_kw") or 7.4
    car_now = session.tuned(svc, v, dc)
    ref = session._when(st)  # le % est celui du dernier relevé, pas de maintenant
    out = []
    for target in steps:
        if target <= st.soc:
            continue
        sl = car_now.simulate_charge(float(st.soc), float(target), float(kw), dc)
        minutes = sum(x[0] for x in sl)
        if not sl or minutes <= 0:
            continue
        at = ref.astimezone(svc.tz) + timedelta(minutes=minutes)
        out.append({"soc": target, "at": at.isoformat(timespec="minutes")})
    car = None
    lim = db.get_meta(svc.con, "vehicle:limit")
    if st.charging and lim and session.car_implied_kw(svc, st, None if dc else v["expected_kw"]):   # s'il est crédible
        car = {"soc": int(float(lim)),
               "at": (ref.astimezone(svc.tz) + timedelta(minutes=st.charge_remaining_min)).isoformat(timespec="minutes")}
    return {"soc": st.soc, "kw": round(kw, 1), "steps": out, "car": car}


# ---------------------------------------------------------------- préférences de la voiture
def get_prefs(con) -> dict:
    raw = db.get_meta(con, "prefs")
    try:
        p = json.loads(raw) if raw else {}
    except ValueError:
        p = {}
    return {"nickname": p.get("nickname") or None, "paint": p.get("paint") if p.get("paint") in PAINTS else "titane",
            "visual": p.get("visual") if p.get("visual") in ("photo", "dessin") else "photo",
            "owned_since": p.get("owned_since") or None, "owned_km": p.get("owned_km"),
            # hors taxe ou TTC : le même choix pour toutes les voitures, gardé avec la première
            "prices_ht": money.view()["ht"] if getattr(con, "commun", False) else bool(p.get("prices_ht"))}


def owned_since(con) -> str | None:
    """Date (AAAA-MM-JJ) depuis laquelle la voiture est à toi : l'historique d'avant (autre conducteur, autre
    style de conduite) n'entre dans aucun calcul (demande d'Augustin du 7/12/2026)."""
    return get_prefs(con).get("owned_since")


def set_prefs(con, nickname: str | None = None, paint: str | None = None, visual: str | None = None,
              owned_since: str | None = None, owned_km: float | None = None, prices_ht: bool | None = None) -> dict:
    p = get_prefs(con)
    if prices_ht is not None:
        p["prices_ht"] = prices_ht
        money.configure(ht=prices_ht)   # tout ce que le serveur écrit ensuite : messages, raisons, bilan
    if owned_since is not None:
        if owned_since:
            datetime.fromisoformat(owned_since)  # ValueError si la date est invalide
        p["owned_since"] = owned_since[:10] or None
    if owned_km is not None:
        p["owned_km"] = owned_km if owned_km >= 0 else None
    if visual is not None:
        if visual not in ("photo", "dessin"):
            raise ValueError(f"affichage inconnu : {visual}")
        p["visual"] = visual
    if nickname is not None:
        n = " ".join(nickname.split())[:30]
        p["nickname"] = n or None
    if paint is not None:
        if paint not in PAINTS:
            raise ValueError(f"teinte inconnue : {paint}")
        p["paint"] = paint
    db.set_meta(con, "prefs", json.dumps(p, ensure_ascii=False))
    return p


# ---------------------------------------------------------------- notifications : ce que tu veux recevoir
def notif_prefs(con) -> dict[str, bool]:
    from . import notify
    raw = db.get_meta(con, "notif_prefs")
    try:
        mine = json.loads(raw) if raw else {}
    except ValueError:
        mine = {}
    return {k: bool(mine.get(k, default)) for k, (_, _, default) in notify.KINDS.items()}


def set_notif_prefs(con, changes: dict[str, bool]) -> dict[str, bool]:
    from . import notify
    bad = [k for k in changes if k not in notify.KINDS]
    if bad:
        raise ValueError("famille inconnue : " + ", ".join(bad))
    cur = notif_prefs(con)
    cur.update({k: bool(v) for k, v in changes.items()})
    db.set_meta(con, "notif_prefs", json.dumps(cur))
    return cur


__all__ = ["daily_rate", "ordinary_rate", "forecast", "brief", "charge_curve", "get_prefs", "set_prefs", "FLOOR_PCT", "PAINTS"]
