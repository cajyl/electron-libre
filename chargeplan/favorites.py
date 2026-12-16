"""Bornes favorites (1re, 2e, 3e...) et leur état en direct, seulement quand elles sont près de toi.

Demande du 7/12/2026 : « on voit en temps réel si la borne est dispo » ; une favorite à 100 km (en famille, en
vacances) n'a rien à faire à l'écran quand la voiture est à la maison.

L'état vient du fichier national des disponibilités. Mesuré le 7/12/2026 : il est regénéré en une à deux minutes,
et un branchement sur une borne de rue (9 h 14 min 35 s) y figurait à 9 h 24. Mais il pèse 10 Mo : on ne le
retélécharge qu'à la demande (appli ouverte) et pas plus d'une fois toutes les 5 minutes.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from . import db
from .chargers import ChargeRequest, _dyn_rows, evaluate_station, haversine_km, price_window

MAX_FAVORITES = 6
RADIUS_KM = 15.0
STALE_MIN = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS favorite (
    id_station TEXT PRIMARY KEY, rank INTEGER NOT NULL, added_ts TEXT
);
"""


def ensure(con) -> None:
    con.executescript(SCHEMA)


def ranks(con) -> dict[str, int]:
    ensure(con)
    return {r["id_station"]: r["rank"] for r in con.execute("SELECT * FROM favorite ORDER BY rank")}


def set_rank(con, id_station: str, rank: int | None) -> dict[str, int]:
    """Place une borne au rang voulu (1 = préférée) ; les autres glissent. `None` la retire."""
    ensure(con)
    order = [i for i, _ in sorted(ranks(con).items(), key=lambda x: x[1]) if i != id_station]
    if rank is not None:
        if not con.execute("SELECT 1 FROM station WHERE id_station=?", (id_station,)).fetchone():
            raise ValueError("borne inconnue")
        order.insert(max(0, min(len(order), int(rank) - 1)), id_station)
    order = order[:MAX_FAVORITES]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    con.execute("DELETE FROM favorite")
    con.executemany("INSERT INTO favorite(id_station, rank, added_ts) VALUES(?,?,?)",
                    [(i, n + 1, now) for n, i in enumerate(order)])
    con.commit()
    return ranks(con)


def _utc(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def point_state(d: dict | None, now: datetime) -> dict:
    """État lisible d'un point de charge : libre, occupé, hors service, muet (et depuis quand)."""
    if not d:
        return {"state": "inconnu", "label": "pas d'état publié", "since": None, "tone": "off"}
    since = _utc(d.get("horodatage"))
    etat, occ = (d.get("etat") or "").lower(), (d.get("occupation") or "").lower()
    if etat == "hors_service":
        return {"state": "hs", "label": "hors service", "since": since, "tone": "bad"}
    if etat == "en_service" and occ == "libre":
        return {"state": "libre", "label": "libre", "since": since, "tone": "ok"}
    if occ in ("occupe", "reserve"):
        return {"state": "occupe", "label": "occupé" if occ == "occupe" else "réservé", "since": since,
                "tone": "warn"}
    muet = since and now - since > timedelta(days=2)
    return {"state": "muet" if muet else "inconnu", "label": "muet" if muet else "état inconnu", "since": since,
            "tone": "off"}


def dyn_age_min(con, now: datetime) -> float | None:
    r = con.execute("SELECT MAX(fetched_at) m FROM dyn").fetchone()
    t = _utc(r["m"]) if r and r["m"] else None
    return (now - t).total_seconds() / 60 if t else None


def items(svc, lat: float | None = None, lon: float | None = None, radius_km: float = RADIUS_KM,
          now: datetime | None = None) -> dict:
    """Favorites autour d'un point (la voiture par défaut), avec l'état de chaque point de charge et le prix."""
    now = now or datetime.now(timezone.utc)
    ref = "position"
    if lat is None or lon is None:
        st = svc.soc_now()[1]
        if st and st.lat is not None:
            lat, lon, ref = st.lat, st.lon, "voiture"
        else:
            home = svc.home_place()
            lat, lon, ref = (home.lat, home.lon, "maison") if home else (None, None, "aucune")
    soc = svc.soc_now()[0] or 20
    req = ChargeRequest(*price_window(float(soc), float(max(80, min(100, soc + 20)))), now.astimezone(svc.tz), "auto")
    out, far = [], []
    for fav in svc.con.execute("SELECT f.rank, s.* FROM favorite f JOIN station s ON s.id_station=f.id_station "
                               "ORDER BY f.rank"):
        row = dict(fav)
        d = haversine_km(lat, lon, row["lat"], row["lon"]) if lat is not None else None
        if d is not None and d > radius_km:
            far.append({"id_station": row["id_station"], "rank": row["rank"], "distance_km": round(d, 1),
                        "name": row["name"], "lat": row["lat"], "lon": row["lon"]})
            continue
        ev = evaluate_station(svc.con, row, svc.profile, svc.rules, req, now)
        pts, dyns = [], {x["id_pdc"]: x for x in _dyn_rows(svc.con, row["id_station"])}
        seen = {}  # dernier retour terrain par prise (le plus récent l'emporte sur un état publié plus ancien)
        for c in svc.con.execute("SELECT * FROM checkin WHERE id_station=? AND id_pdc IS NOT NULL ORDER BY ts",
                                 (row["id_station"],)):
            seen[c["id_pdc"]] = dict(c)
        for p in svc.con.execute("SELECT * FROM pdc WHERE id_station=? ORDER BY id_pdc", (row["id_station"],)):
            dyn = dyns.get(p["id_pdc"])
            s = point_state(dyn, now)
            ci = seen.get(p["id_pdc"])
            if ci and (s["since"] is None or _utc(ci["ts"]) > s["since"]):
                ci_t = _utc(ci["ts"])
                if ci["status"] in ("ko", "absent"):
                    s = {"state": "hs", "label": f"ne démarre pas (essayé le {ci_t:%d/%m})", "since": None, "tone": "bad"}
                elif ci["status"] == "ok":
                    s = {"state": "ok_terrain", "label": f"a marché le {ci_t:%d/%m}", "since": None, "tone": "ok"}
            pts.append({"id_pdc": p["id_pdc"], "dc": bool(p["dc"]), "kw": p["power_kw"], **s,
                        "since": s["since"].isoformat(timespec="minutes") if s["since"] else None})
        groups = []
        for dc in (True, False):
            g = [p for p in pts if p["dc"] == dc]
            if not g:
                continue
            groups.append({"dc": dc, "kw": max((p["kw"] or 0) for p in g), "total": len(g),
                           "free": sum(p["state"] == "libre" for p in g),
                           "silent": sum(p["state"] in ("muet", "inconnu") for p in g)})
        ev.update({"rank": row["rank"], "distance_km": None if d is None else round(d, 2), "points": pts,
                   "groups": groups})
        out.append(ev)
    age = dyn_age_min(svc.con, now)
    return {"ref": ref, "radius_km": radius_km, "items": out, "far": far,
            "dyn_age_min": None if age is None else round(age, 1),
            "stale": age is None or age > STALE_MIN}


def refresh_if_stale(svc, now: datetime | None = None) -> bool:
    """Retélécharge l'état des bornes s'il a plus de 5 minutes (et seulement s'il y a des favorites)."""
    now = now or datetime.now(timezone.utc)
    if not ranks(svc.con):
        return False
    age = dyn_age_min(svc.con, now)
    if age is not None and age <= STALE_MIN:
        return False
    svc.refresh_chargers(("dynamique",))
    db.set_meta(svc.con, "favorites:last_refresh", now.isoformat(timespec="seconds"))
    return True


async def refresh_if_stale_async(svc, now: datetime | None = None) -> bool:
    """La même, pour l'API : le téléchargement (10 Mo) se fait hors de la boucle principale (16/12/2026)."""
    now = now or datetime.now(timezone.utc)
    if not ranks(svc.con):
        return False
    age = dyn_age_min(svc.con, now)
    if age is not None and age <= STALE_MIN:
        return False
    await svc.refresh_chargers_async(("dynamique",))
    db.set_meta(svc.con, "favorites:last_refresh", now.isoformat(timespec="seconds"))
    return True


__all__ = ["ranks", "set_rank", "items", "refresh_if_stale", "refresh_if_stale_async", "point_state", "RADIUS_KM"]
