"""La voiture éveillée ou en route : relevé serré, et ce qui compte pendant un trajet (10/12/2026).

Mesuré le 10/12/2026 sur les 237 relevés du serveur (du 6 au 10/12) : la voiture envoie ses données en s'éveillant
(heure des données quelques minutes avant le relevé, kilométrage inchangé) et en se garant (heure des données égale
à l'heure du GPS) ; les sept trajets de la période (1 à 16 km) tiennent entre deux relevés de 30 min, si bien qu'on
n'en voit que les deux bouts. Ce que la voiture envoie pendant un trajet n'a jamais été vu : le relevé serré le
mesurera. D'où la règle : des données de moins de 15 min, voiture débranchée, veulent dire « éveillée » ; on relève
alors toutes les 5 min, puis on revient à 30 min dès qu'elle se rendort.

« En route » demande plus qu'un réveil : deux relevés frais de suite avec des kilomètres ou une position qui changent,
ou un relevé de l'appli de la voiture (elle ne tourne que voiture allumée).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from . import db
from .geo import haversine_km
from .vehicle import VehicleState, history, latest_state

log = logging.getLogger(__name__)

AWAKE_MIN = 15        # des données plus jeunes : la voiture est éveillée
CHAIN_GAP_MIN = 20    # deux relevés plus espacés n'appartiennent pas au même trajet
APP_FRESH_MIN = 6     # l'appli de la voiture envoie à chaque point de % ou toutes les 5 min
MOVE_GPS_KM = 0.3
HINT_MIN = 30         # « je prends la voiture » (raccourci de l'iPhone) : relevé serré pendant 30 min
QUOTA_BACKOFF_MIN = 60


def _t(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def data_time(st: VehicleState) -> datetime | None:
    """L'heure des données (celle de la voiture), sinon celle du relevé."""
    return _t(st.data_ts) or _t(st.ts)


def _moved(a: VehicleState, b: VehicleState) -> bool:
    if a.mileage_km is not None and b.mileage_km is not None and b.mileage_km - a.mileage_km >= 1:
        return True
    if None not in (a.lat, a.lon, b.lat, b.lon) and a.gps_ts != b.gps_ts:
        return haversine_km(a.lat, a.lon, b.lat, b.lon) > MOVE_GPS_KM
    return False


# ---------------------------------------------------------------- réglages
def tight_enabled(svc) -> bool:
    """Le relevé serré quand la voiture est éveillée : réglable dans les applis (activé par défaut)."""
    if not (svc.cfg["vehicle"].get("poll_minutes_driving") or 0):
        return False
    return db.get_meta(svc.con, "pref:poll_driving", "1") == "1"


def set_tight(svc, on: bool) -> None:
    db.set_meta(svc.con, "pref:poll_driving", "1" if on else "0")


def hint(svc, minutes: int = HINT_MIN, now: datetime | None = None) -> str:
    """« Je prends la voiture » : on relève de près pendant `minutes`, sans attendre que Renault le montre."""
    now = now or datetime.now(timezone.utc)
    until = (now + timedelta(minutes=max(5, min(minutes, 120)))).isoformat(timespec="seconds")
    db.set_meta(svc.con, "drive:hint_until", until)
    return until


def quota_hit(svc, now: datetime | None = None) -> None:
    """Renault dit « trop de demandes » : une heure au rythme lent, et on le note (le plafond n'est pas connu)."""
    now = now or datetime.now(timezone.utc)
    db.set_meta(svc.con, "vehicle:quota_until", (now + timedelta(minutes=QUOTA_BACKOFF_MIN)).isoformat(timespec="seconds"))
    n = int(db.get_meta(svc.con, "vehicle:quota_hits", "0") or 0) + 1
    db.set_meta(svc.con, "vehicle:quota_hits", str(n))
    db.set_meta(svc.con, "vehicle:quota_last", now.isoformat(timespec="seconds"))
    log.warning("Renault : quota atteint (%d fois en tout), relevé ralenti pendant %d min", n, QUOTA_BACKOFF_MIN)


def is_quota_error(e: Exception) -> bool:
    name = type(e).__name__
    return name == "QuotaLimitException" or "overloaded" in str(e) or "quota" in str(e).lower()


# ---------------------------------------------------------------- l'état
def state(svc, now: datetime | None = None) -> dict:
    """{awake, moving, source, since, start_soc, start_km, start_ts} d'après les relevés des 3 dernières heures."""
    now = now or datetime.now(timezone.utc)
    rows = [r for r in history(svc.con, 3) if r.soc is not None]
    out = {"awake": False, "moving": False, "source": None, "since": None, "start_soc": None, "start_km": None}
    hint_until = _t(db.get_meta(svc.con, "drive:hint_until"))
    hinted = bool(hint_until and hint_until > now)
    if not rows:
        out["awake"] = hinted
        return out
    last = rows[-1]
    if last.plugged:
        return out
    t_last = data_time(last)
    age = (now - t_last).total_seconds() / 60 if t_last else 1e9
    from_app = last.source == "voiture" and age <= APP_FRESH_MIN
    out["awake"] = hinted or age <= AWAKE_MIN or from_app
    out["source"] = "voiture" if from_app else ("cloud" if age <= AWAKE_MIN else ("indice" if hinted else None))
    # la chaîne du trajet : relevés débranchés, à moins de 20 min l'un de l'autre (heure des données)
    chain = [last]
    for r in reversed(rows[:-1]):
        if r.plugged or not data_time(r) or (data_time(chain[0]) - data_time(r)).total_seconds() > CHAIN_GAP_MIN * 60:
            break
        if data_time(r) == data_time(chain[0]):
            continue  # même donnée relue : la voiture n'a rien envoyé de neuf
        chain.insert(0, r)
    moved_pairs = [b for a, b in zip(chain, chain[1:]) if _moved(a, b)]
    seen_while_moving = len(chain) >= 2 and _moved(chain[-2], chain[-1]) and age <= AWAKE_MIN
    if from_app or seen_while_moving:
        out["moving"] = True
        start = chain[0]
        out["since"] = (data_time(start) or now).isoformat(timespec="seconds")
        out["start_soc"], out["start_km"] = start.soc, start.mileage_km
        out["moves"] = len(moved_pairs)
    return out


def poll_minutes(svc, now: datetime | None = None) -> float:
    """Le rythme des relevés Renault : 30 min au repos, 10 branchée, 5 éveillée (si le réglage le permet), 60 après
    un refus pour quota. Quand l'appli de la voiture envoie déjà, Renault n'apporte rien de plus : rythme lent."""
    now = now or datetime.now(timezone.utc)
    v = svc.cfg["vehicle"]
    until = _t(db.get_meta(svc.con, "vehicle:quota_until"))
    if until and until > now:
        return max(QUOTA_BACKOFF_MIN, v["poll_minutes"])
    st = latest_state(svc.con)
    if st is not None and st.plugged:
        return v["poll_minutes_charging"]
    if tight_enabled(svc):
        s = state(svc, now)
        if s["awake"] and s["source"] != "voiture":
            return v["poll_minutes_driving"]
    return v["poll_minutes"]


# ---------------------------------------------------------------- essai (chargeplan doctor --trajet)
ESSAI_LINES = {"1": "Essai : trajet en direct ouvert par ton serveur",
               "2": "Essai réussi : mise à jour reçue appli fermée"}


def set_essai(svc, minutes: float | None, step: str = "1", now: datetime | None = None) -> None:
    """Un faux trajet, marqué « Essai », pendant `minutes` (None : fin de l'essai), pour voir le trajet en direct."""
    now = now or datetime.now(timezone.utc)
    until = (now + timedelta(minutes=minutes)).isoformat(timespec="seconds") if minutes else ""
    if minutes and step == "1":
        db.set_meta(svc.con, "drive:essai_since", now.isoformat(timespec="seconds"))  # un seul trajet d'essai
    db.set_meta(svc.con, "drive:essai_until", until)
    db.set_meta(svc.con, "drive:essai_step", step)
    svc._drive_live = None


def essai(svc, now: datetime) -> dict | None:
    until = _t(db.get_meta(svc.con, "drive:essai_until"))
    if not until or until <= now:
        return None
    st = latest_state(svc.con)
    soc = float(st.soc) if st and st.soc is not None else 50.0
    line = ESSAI_LINES.get(db.get_meta(svc.con, "drive:essai_step", "1") or "1", ESSAI_LINES["1"])
    since = db.get_meta(svc.con, "drive:essai_since") or now.isoformat(timespec="seconds")
    return {"since": since, "start_soc": soc, "km": None, "soc": soc,
            "range_km": st.autonomy_km if st else None, "kwh_100": None, "line": line,
            "sub": "S'efface tout seul dans quelques minutes", "tone": "ok", "dest": None, "arrive_soc": None,
            "eta": None, "stop": None}


# ---------------------------------------------------------------- pendant un trajet
def _fmt(x: float, d: int = 0) -> str:
    return f"{x:.{d}f}".replace(".", ",")


def _hm(d: datetime, tz) -> str:
    d = d.astimezone(tz)
    return f"{d.hour} h {d.minute:02d}"


def _current_trip(svc, now: datetime) -> dict | None:
    """Le trajet de l'agenda (ou noté dans l'appli) qu'on est sans doute en train de faire : départ entre il y a
    2 h et dans 30 min, le plus proche de maintenant."""
    try:
        trips = svc.upcoming_trip_list(2.5, now=now - timedelta(hours=2), with_plan=False)
    except Exception:  # noqa: BLE001
        return None
    best, gap = None, None
    for t in trips:
        dep = _t(t.get("depart"))
        if not dep:
            continue
        g = abs((dep - now).total_seconds())
        if dep <= now + timedelta(minutes=30) and (gap is None or g < gap):
            best, gap = t, g
    return best


def live(svc, now: datetime | None = None, ds: dict | None = None) -> dict | None:
    """Ce qu'on a envie de voir en roulant, la ligne la plus utile d'abord :
    1. vers un trajet connu : « Arrivée à Chamrousse vers 18 h 40 avec 42 % », ou l'arrêt conseillé s'il en faut un ;
    2. batterie basse : la borne fiable la plus proche ;
    3. loin de la maison : de quoi rentrer (« Retour à la maison possible avec 38 % ») ;
    4. sinon : l'autonomie, et la conso de ce trajet une fois quelques kilomètres faits.
    Calculé une fois par relevé (l'itinéraire passe par OSRM) : gardé tant qu'aucun relevé neuf n'arrive."""
    now = now or datetime.now(svc.tz)
    test = essai(svc, now)
    if test:
        return test
    ds = ds or state(svc, now.astimezone(timezone.utc))
    if not ds.get("moving"):
        return None
    st = latest_state(svc.con)
    if st is None or st.soc is None:
        return None
    key = f"{st.ts}|{st.soc}|{st.lat}|{st.lon}"
    cached = getattr(svc, "_drive_live", None)
    if cached and cached[0] == key:
        return cached[1]
    soc = float(st.soc)
    km = None
    if st.mileage_km is not None and ds.get("start_km") is not None:
        km = max(0.0, st.mileage_km - ds["start_km"])
    used = (ds["start_soc"] - soc) if ds.get("start_soc") is not None else None
    kwh_100 = None
    if km and km >= 5 and used and used >= 1:
        kwh_100 = used / 100 * svc.profile.usable_kwh / km * 100
    out = {"since": ds.get("since"), "start_soc": ds.get("start_soc"), "km": km, "soc": soc,
           "range_km": st.autonomy_km, "kwh_100": round(kwh_100, 1) if kwh_100 else None,
           "line": None, "sub": None, "tone": "ok", "dest": None, "arrive_soc": None, "eta": None, "stop": None}
    # l'autonomie est déjà affichée partout à côté du % : la précision dit ce qu'on ne voit pas ailleurs
    sub = []
    if km and km >= 1:
        sub.append(f"{_fmt(km)} km depuis le départ")
    if kwh_100:
        sub.append(f"{_fmt(kwh_100, 1)} kWh/100")
    low = float(svc.cfg["notify"].get("low_soc_pct") or 20)
    try:
        trip = _current_trip(svc, now)
        if trip and trip.get("where"):
            p = svc.plan(trip["where"], now)
            out["dest"] = p.destination if not trip.get("title") else trip["title"]
            eta = now + timedelta(minutes=p.duration_min)
            out["eta"] = eta.isoformat(timespec="minutes")
            arrive = soc - p.energy.soc_used_pct
            if p.stops:
                s = p.stops[0]
                out["stop"] = {"name": s.get("name"), "along_km": s.get("along_km"), "minutes": s.get("minutes")}
                out["tone"] = "warn"
                out["line"] = (f"Arrêt conseillé : {s.get('name')}"
                               + (f", dans {_fmt(s['along_km'])} km" if s.get("along_km") is not None else ""))
            elif arrive < 3:
                out["tone"] = "bad"
                out["line"] = f"Pas assez pour {out['dest']} : recharge en route"
            else:
                out["arrive_soc"] = round(arrive)
                out["tone"] = "ok" if arrive >= low else "warn"
                out["line"] = f"Arrivée à {out['dest']} vers {_hm(eta, svc.tz)} avec {_fmt(arrive)} %"
        elif soc < low:
            found = svc.nearby((st.lat, st.lon), 20, soc, 80, "auto", 20, 3) if st.lat is not None else []
            out["tone"] = "bad"
            if found:
                f = found[0]
                out["stop"] = {"name": f.get("name"), "distance_km": f.get("distance_km")}
                out["line"] = f"Borne fiable la plus proche : {f.get('name')}, à {_fmt(f.get('distance_km') or 0)} km"
            else:
                out["line"] = f"{_fmt(soc)} % : pense à recharger"
        else:
            home = svc.home_place()
            if home and st.lat is not None and haversine_km(st.lat, st.lon, home.lat, home.lon) > 3:
                p = svc.plan("maison", now)
                arrive = soc - p.energy.soc_used_pct
                out["dest"] = "la maison"
                if p.stops:
                    out["tone"] = "warn"
                    out["line"] = f"Pour rentrer : un arrêt conseillé ({p.stops[0].get('name')})"
                else:
                    out["arrive_soc"] = round(arrive)
                    out["tone"] = "ok" if arrive >= low else "warn"
                    out["line"] = f"Retour à la maison possible avec {_fmt(max(arrive, 0))} %"
    except Exception as e:  # noqa: BLE001  (un itinéraire raté ne doit jamais faire tomber l'écran du trajet)
        log.info("trajet en direct : %s", e)
    if not out["line"]:
        out["line"] = (f"{_fmt(st.autonomy_km)} km d'autonomie" if st.autonomy_km else f"{_fmt(soc)} %")
    out["sub"] = ", ".join(sub) or None
    svc._drive_live = (key, out)
    return out


__all__ = ["state", "live", "essai", "set_essai", "poll_minutes", "tight_enabled", "set_tight", "hint", "quota_hit", "is_quota_error"]
