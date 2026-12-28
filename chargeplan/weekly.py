"""La question de la semaine (et du week-end) : « Des trajets longs prévus ? »

L'agenda ne dit pas tout (« on va au chalet samedi »). Une fois par semaine, une
notification demande ce qui est prévu, avec trois boutons :
- Répondre : ouvre la page /semaine (lieux connus en un clic, jour, moment, aller-retour) ;
- Rien de prévu ;
- Plus tard : la question revient au moment choisi (1 h, 3 h, ce soir, demain matin...).
Sans réponse, elle revient une seule fois le lendemain, puis se tait.
"""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta, timezone

from . import db, notify, nudges, patterns
from .patterns import DAYS_FR, norm

SLOTS = {"matin": time(8, 0), "midi": time(12, 0), "après-midi": time(14, 0), "soir": time(18, 0)}


def week_id(now: datetime) -> str:
    y, w, _ = (now + timedelta(days=1)).isocalendar()
    return f"{y}-W{w:02d}"


def _meta(svc, key, default=None):
    from .db import get_meta
    v = get_meta(svc.con, key)
    return json.loads(v) if v else default


def _set(svc, key, value):
    from .db import set_meta
    set_meta(svc.con, key, json.dumps(value))


def snooze_options(now: datetime) -> list[dict]:
    opts = [("Dans 1 h", now + timedelta(hours=1)), ("Dans 3 h", now + timedelta(hours=3))]
    tonight = now.replace(hour=20, minute=0, second=0, microsecond=0)
    if now < tonight - timedelta(hours=1):
        opts.append(("Ce soir 20 h", tonight))
    tomorrow = (now + timedelta(days=1)).replace(second=0, microsecond=0)
    opts.append(("Demain 8 h", tomorrow.replace(hour=8, minute=0)))
    opts.append(("Demain 19 h", tomorrow.replace(hour=19, minute=0)))
    return [{"label": label, "until": d.isoformat(timespec="minutes")} for label, d in opts]


def known_long_trips(svc, now: datetime, days: float = 8) -> list[dict]:
    """Trajets longs déjà connus (agenda + déclarés) dans les `days` jours."""
    out = []
    for t in svc.upcoming_trip_list(hours=days * 24, now=now):
        if t.get("distance_km") and t["distance_km"] >= svc.cfg["weekly"]["long_trip_km"]:
            out.append(t)
    return out


# Deux modes (demande d'Augustin du 8/12/2026 : « un mode week-end et un mode semaine, comme ça on est beaucoup plus
# tranquille ») : le vendredi matin pour le week-end (de quoi charger dans la journée, à la 24 kW la moins chère), le
# dimanche soir pour la semaine (de quoi brancher la nuit avant lundi). La question ne part que si la batterie est
# sous le seuil (50 %) et qu'aucun grand trajet n'est déjà connu sur la période : à 80 %, la voiture est prête.
MODES = ("semaine", "weekend")


def _keys(mode: str, now: datetime) -> tuple[str, str]:
    """(clé de l'état de la période, clé du report) ; le mode semaine garde ses anciennes clés."""
    if mode == "weekend":
        y, w, _ = now.isocalendar()
        return f"weekend:{y}-W{w:02d}", "weekend:snooze_until"
    return f"week:{week_id(now)}", "week:snooze_until"


def _schedule(svc, mode: str) -> tuple[bool, int, time]:
    cfg = svc.cfg["weekly"]
    if mode == "weekend":
        w = cfg.get("weekend") or {}
        day, at, on = w.get("day", "vendredi"), w.get("time", "08:00"), w.get("enabled", True)
    else:
        day, at, on = cfg["ask_day"], cfg["ask_time"], True
    h, m = map(int, at.split(":"))
    return on and cfg["enabled"], DAYS_FR.index(day), time(h, m)


def _window_days(svc, mode: str, now: datetime) -> float:
    """Jusqu'où regarder : dimanche soir pour le week-end, les `week_days` jours qui suivent pour la semaine."""
    if mode == "weekend":
        end = (now + timedelta(days=(6 - now.weekday()))).replace(hour=23, minute=59)
        return max(0.5, (end - now).total_seconds() / 86400)
    return float(svc.cfg["weekly"].get("week_days", 3))


def needs_question(svc, mode: str, now: datetime) -> tuple[bool, str, float | None]:
    """(poser la question ?, pourquoi, % de batterie)."""
    from .vehicle import latest_state
    st = latest_state(svc.con)
    soc = st.soc if st else None
    limit = svc.cfg["weekly"].get("below_pct", 50)
    if soc is None:
        return False, "batterie inconnue", None
    if soc >= limit:
        return False, f"batterie à {soc:.0f} %, la voiture est prête", soc
    if known_long_trips(svc, now, days=_window_days(svc, mode, now)):
        return False, "un grand trajet est déjà prévu", soc
    return True, f"batterie à {soc:.0f} %", soc


def ask(svc, now: datetime, reminder: bool = False, mode: str = "semaine") -> bool:
    api = svc.cfg["api"]
    key, _ = _keys(mode, now)
    from .vehicle import latest_state
    st_car = latest_state(svc.con)
    lines = []
    if st_car and st_car.soc is not None:
        lines.append(f"Batterie à {st_car.soc:.0f} %" + (f" ({st_car.autonomy_km:.0f} km)." if st_car.autonomy_km else "."))
    home = svc.home_place()
    habits = patterns.weekday_habits(svc.con, (home.lat, home.lon) if home else None, svc.cfg["timezone"])
    if mode == "weekend":
        lines.append("Des déplacements ce week-end ? Je te dis s'il faut charger avant, et où.")
        title = "Rappel : ton week-end en voiture" if reminder else "Ton week-end en voiture"
    else:
        last = now + timedelta(days=_window_days(svc, mode, now))
        if habits:
            h = habits[0]
            lines.append(f"Souvent le {h['day']} : {h['place']}.")
        lines.append(f"Des déplacements d'ici {DAYS_FR[last.weekday()]} ? Je te dis s'il faut brancher cette nuit.")
        title = "Rappel : ta semaine en voiture" if reminder else "Ta semaine en voiture"
    # notée d'abord : si rien ne s'écrit, elle attend, au lieu de repartir tous les quarts d'heure
    st = _meta(svc, key, {})
    st.update({"status": "asked", "asked_ts": now.isoformat(), "reasked": reminder or st.get("reasked", False)})
    _set(svc, key, st)
    notify.send(svc.cfg["notify"], title, "\n".join(lines), 3, ["calendar"], None, [
        notify.action_view("Répondre", api, "/#/trajets"),
        notify.action_http("Rien de prévu", api, f"/api/week/none?mode={mode}"),
        notify.action_http("Dans 3 h", api, f"/api/week/snooze?minutes=180&mode={mode}"),
    ], kind=mode)
    return True


def maybe_ask(svc, now: datetime | None = None, mode: str = "semaine") -> str:
    on, day, at = _schedule(svc, mode)
    if not on:
        return "désactivé"
    now = now or datetime.now(svc.tz)
    key, snooze_key = _keys(mode, now)
    st = _meta(svc, key, {})
    if st.get("status") in ("answered", "none"):
        return "déjà répondu"
    snooze = _meta(svc, snooze_key)
    if snooze:
        if now >= datetime.fromisoformat(snooze):
            _set(svc, snooze_key, None)
            if needs_question(svc, mode, now)[0]:
                ask(svc, now, reminder=True, mode=mode)
                return "relance après report"
            return "plus besoin"
        return "reporté"
    if not st and now.weekday() == day and now.time() >= at:
        ok, why, _ = needs_question(svc, mode, now)
        if not ok:
            _set(svc, key, {"status": "none", "skipped": why, "ts": now.isoformat()})
            return f"pas de question : {why}"
        ask(svc, now, mode=mode)
        return "posée"
    if st.get("status") == "asked" and not st.get("reasked"):
        asked = datetime.fromisoformat(st["asked_ts"])
        if now - asked >= timedelta(hours=10) and 8 <= now.hour < 21:
            if not needs_question(svc, mode, now)[0]:  # branchée entre-temps, ou trajet noté : on se tait
                return "plus besoin"
            ask(svc, now, reminder=True, mode=mode)
            return "relancée"
    return "rien"


def tick(svc, now: datetime | None = None) -> dict[str, str]:
    """Les deux modes, toutes les 15 min."""
    return {m: maybe_ask(svc, now, m) for m in MODES}


def answer_none(svc, now: datetime | None = None, mode: str = "semaine") -> None:
    now = now or datetime.now(svc.tz)
    key, snooze_key = _keys(mode, now)
    _set(svc, key, {"status": "none", "answered_ts": now.isoformat()})
    _set(svc, snooze_key, None)


def mark_answered(svc, now: datetime | None = None, mode: str = "semaine") -> None:
    now = now or datetime.now(svc.tz)
    key, snooze_key = _keys(mode, now)
    _set(svc, key, {"status": "answered", "answered_ts": now.isoformat()})
    _set(svc, snooze_key, None)


def snooze(svc, until: datetime, mode: str = "semaine") -> None:
    _set(svc, _keys(mode, until)[1], until.isoformat())


# ---- lieux et trajets déclarés ----------------------------------------------------


def find_place(svc, text: str) -> dict | None:
    q = norm(text)
    for r in svc.con.execute("SELECT * FROM place"):
        names = [r["name"]] + json.loads(r["aliases"] or "[]")
        if any(norm(n) == q for n in names):
            return dict(r)
    return None


def save_place(svc, name: str, address: str | None = None, lat: float | None = None, lon: float | None = None,
               aliases: list[str] | None = None) -> dict:
    if lat is None or lon is None:
        g = svc.geocode_fn(address or name)
        if not g:
            raise ValueError(f"adresse introuvable : {address or name}")
        lat, lon, address = g[0], g[1], address or g[2]
    svc.con.execute(
        "INSERT INTO place(name, aliases, address, lat, lon, created_ts) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(name) DO UPDATE SET aliases=excluded.aliases, address=excluded.address, lat=excluded.lat, "
        "lon=excluded.lon", (name.strip(), json.dumps(aliases or []), address, lat, lon,
                             datetime.now(timezone.utc).isoformat(timespec="seconds")))
    svc.con.commit()
    return find_place(svc, name)


HORIZON_DAYS = 365   # un an (22/12/2026, 45 jours avant : trop court pour des vacances). La liste des trajets va
#                      jusque-là : un départ plus lointain serait noté sans jamais se voir
ASKED_DAYS = 8       # les jours que propose la question de la semaine


BY_AI = "ia"         # planned_trip.source d'un trajet noté par une IA, jusqu'à ce que tu l'enregistres dans l'appli


class BadTrip(ValueError):
    """Départ impossible (déjà passé, trop lointain, date illisible) ; un lieu introuvable reste un ValueError."""


class SameTrip(BadTrip):
    """Le même lieu à la même heure : un double toucher, ou l'appli et le web en même temps."""


def _trip_fields(svc, where: str, day: str, slot: str, at: str | None, title: str | None, address: str | None,
                 lat: float | None, lon: float | None) -> dict:
    """Le lieu et l'heure d'un trajet noté, vérifiés avant d'écrire quoi que ce soit."""
    where = (where or "").strip()
    if not where:
        raise BadTrip("indique où tu vas")
    if (lat is None) != (lon is None):
        raise BadTrip("lat et lon vont ensemble")
    p = None if lat is not None else find_place(svc, where)
    if p:
        lat, lon, address, where = p["lat"], p["lon"], p["address"], p["name"]
    elif lat is None:
        g = svc.geocode_fn(where)
        if not g:
            raise ValueError(f"lieu inconnu : {where}. Enregistre-le d'abord avec son adresse.")
        lat, lon, address = g[0], g[1], g[2]
    try:
        d = datetime.fromisoformat(day).date()
        t = time.fromisoformat(at) if at else SLOTS.get(slot, SLOTS["matin"])
    except ValueError as e:
        raise BadTrip("date attendue au format AAAA-MM-JJ, heure au format HH:MM") from e
    depart = datetime.combine(d, t, tzinfo=svc.tz)
    now = datetime.now(svc.tz)
    if depart < now:
        raise BadTrip("ce départ est déjà passé")
    if depart > now + timedelta(days=HORIZON_DAYS):
        raise BadTrip("trop loin : un trajet se note jusqu'à un an à l'avance")
    return {"title": (title or "").strip() or where, "place": where, "address": address or where, "lat": lat, "lon": lon,
            "depart_ts": depart.isoformat()}


def add_trip(svc, where: str, day: str, slot: str = "matin", round_trip: bool = False, title: str | None = None,
             at: str | None = None, address: str | None = None, lat: float | None = None,
             lon: float | None = None, by_ai: bool = False, now: datetime | None = None) -> dict:
    """`where` : un lieu nommé (« chalet »), une adresse ou « lat,lon » ; avec `lat` et `lon`, un lieu déjà choisi sur la
    carte, dont `where` est le nom. `day` : AAAA-MM-JJ. `at` : l'heure exacte (HH:MM), sinon celle du créneau `slot`.
    `by_ai` : noté par une IA reliée ; la clim ne part pas toute seule pour lui (comfort.departures)."""
    f = _trip_fields(svc, where, day, slot, at, title, address, lat, lon)
    if svc.con.execute("SELECT 1 FROM planned_trip WHERE depart_ts=? AND abs(lat - ?) < 0.001 AND abs(lon - ?) < 0.001",
                       (f["depart_ts"], f["lat"], f["lon"])).fetchone():
        raise SameTrip("Ce trajet est déjà noté : même lieu, même heure.")
    # un numéro ne ressert jamais : la copie d'un trajet dans le calendrier le cite (agenda._FROM_APP)
    pid = 1 + max(int(db.get_meta(svc.con, "planned:last_id") or 0),
                  svc.con.execute("SELECT coalesce(max(id), 0) FROM planned_trip").fetchone()[0])
    svc.con.execute(
        "INSERT INTO planned_trip(id, title, place, address, lat, lon, depart_ts, round_trip, source, created_ts) "
        "VALUES(:pid, :title, :place, :address, :lat, :lon, :depart_ts, :rt, :source, :created)",
        {**f, "pid": pid, "source": BY_AI if by_ai else "semaine", "rt": int(round_trip), "created": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    db.set_meta(svc.con, "planned:last_id", str(pid))  # valide aussi l'ajout
    svc.invalidate_trips()
    now, dep = now or datetime.now(svc.tz), datetime.fromisoformat(f["depart_ts"]).astimezone(svc.tz)
    if dep < now + timedelta(days=ASKED_DAYS + 1):
        mark_answered(svc, now)  # des vacances notées des mois à l'avance ne répondent pas à la question de cette semaine
    if dep.weekday() >= 4 and dep.isocalendar()[:2] == now.isocalendar()[:2]:
        mark_answered(svc, now, "weekend")
    return dict(svc.con.execute("SELECT * FROM planned_trip WHERE id=?", (pid,)).fetchone())


def update_trip(svc, pid: int, where: str, day: str, slot: str = "matin", round_trip: bool = False,
                title: str | None = None, at: str | None = None, address: str | None = None,
                lat: float | None = None, lon: float | None = None) -> dict | None:
    """Remplace un trajet noté (None : il n'existe plus)."""
    if not svc.con.execute("SELECT 1 FROM planned_trip WHERE id=?", (pid,)).fetchone():
        return None
    f = _trip_fields(svc, where, day, slot, at, title, address, lat, lon)
    svc.con.execute("UPDATE planned_trip SET title=:title, place=:place, address=:address, lat=:lat, lon=:lon, "
                    "depart_ts=:depart_ts, round_trip=:rt, created_ts=:now, source='semaine' WHERE id=:pid",
                    {**f, "rt": int(round_trip), "pid": pid,  # noté ou changé à l'instant : pas de rappel dans la minute
                     "now": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    svc.con.commit()
    svc.invalidate_trips()
    return dict(svc.con.execute("SELECT * FROM planned_trip WHERE id=?", (pid,)).fetchone())


def week_view(svc, now: datetime | None = None) -> dict:
    asked_now = now  # None : « maintenant », la liste des trajets peut venir du cache
    now = now or datetime.now(svc.tz)
    home = svc.home_place()
    homec = (home.lat, home.lon) if home else None
    days = []
    for i in range(1, ASKED_DAYS + 1):
        d = (now + timedelta(days=i)).date()
        days.append({"date": d.isoformat(), "label": f"{DAYS_FR[d.weekday()]} {d.day}"})
    places = [dict(r) for r in svc.con.execute("SELECT name, address, lat, lon FROM place ORDER BY name")]
    spots = [s for s in patterns.frequent_spots(svc.con, homec, tz=svc.cfg["timezone"])
             if not patterns.name_for(svc.con, s["lat"], s["lon"])]
    return {
        "week": week_id(now),
        "status": _meta(svc, f"week:{week_id(now)}", {}),
        "snooze_until": _meta(svc, "week:snooze_until"),
        "days": days,
        "trips": svc.upcoming_trip_list(hours=HORIZON_DAYS * 24, now=asked_now),  # les séjours du calendrier, même lointains
        "alerts": nudges.trip_alerts(svc),
        "places": places,
        "habits": patterns.weekday_habits(svc.con, homec, svc.cfg["timezone"]),
        "unnamed_spots": spots[:5],
        "snooze_options": snooze_options(now),
        "slots": list(SLOTS),
    }
