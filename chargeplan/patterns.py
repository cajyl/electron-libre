"""Habitudes tirées de l'historique : lieux fréquents, jours habituels, kilomètres quotidiens.

Rien n'est inventé : tout vient des relevés de la voiture (GPS, compteur) et des trajets
que tu as déclarés. Sert à pré-remplir la question de la semaine et à estimer le besoin
« de base » des jours sans trajet prévu.
"""

from __future__ import annotations

import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .chargers import haversine_km

DAYS_FR = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower().strip()
    for p in ("aller chez ", "chez ", "voir ", "aller a ", "aller au ", "a "):
        if s.startswith(p):
            s = s[len(p):]
    return " ".join(s.replace("'", " ").replace("-", " ").split())


@dataclass
class Stay:
    lat: float
    lon: float
    start: datetime
    end: datetime

    @property
    def minutes(self) -> float:
        return (self.end - self.start).total_seconds() / 60


def stays(con, home: tuple[float, float] | None, days: int = 120, min_minutes: int = 45,
          min_km_from_home: float = 5) -> list[Stay]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = con.execute("SELECT ts, lat, lon FROM vehicle_state WHERE ts >= ? AND lat IS NOT NULL ORDER BY ts",
                       (since,)).fetchall()
    out: list[Stay] = []
    cur: Stay | None = None
    for r in rows:
        t = datetime.fromisoformat(r["ts"])
        if cur and haversine_km(cur.lat, cur.lon, r["lat"], r["lon"]) < 0.2 and t - cur.end < timedelta(hours=6):
            cur.end = t
            continue
        if cur and cur.minutes >= min_minutes:
            out.append(cur)
        cur = Stay(r["lat"], r["lon"], t, t)
    if cur and cur.minutes >= min_minutes:
        out.append(cur)
    if home:
        out = [s for s in out if haversine_km(s.lat, s.lon, *home) >= min_km_from_home]
    return out


def frequent_spots(con, home, min_days: int = 2, tz: str = "Europe/Paris") -> list[dict]:
    """Regroupe les arrêts à moins de 500 m ; renvoie ceux visités au moins `min_days` jours différents."""
    zone = ZoneInfo(tz)
    clusters: list[dict] = []
    for s in stays(con, home):
        for c in clusters:
            if haversine_km(c["lat"], c["lon"], s.lat, s.lon) < 0.5:
                c["days"].add(s.start.astimezone(zone).date())
                c["weekdays"][s.start.astimezone(zone).weekday()] += 1
                break
        else:
            clusters.append({"lat": s.lat, "lon": s.lon, "days": {s.start.astimezone(zone).date()},
                             "weekdays": defaultdict(int, {s.start.astimezone(zone).weekday(): 1})})
    out = []
    for c in clusters:
        if len(c["days"]) >= min_days:
            wd = max(c["weekdays"], key=c["weekdays"].get)
            by_wd: dict[int, list[str]] = defaultdict(list)
            for d in sorted(c["days"]):
                by_wd[d.weekday()].append(d.isoformat())
            out.append({"lat": c["lat"], "lon": c["lon"], "visits": len(c["days"]),
                        "usual_day": DAYS_FR[wd], "usual_weekday": wd,
                        "last": max(c["days"]).isoformat(), "dates_by_weekday": dict(by_wd)})
    return sorted(out, key=lambda c: -c["visits"])


def name_for(con, lat: float, lon: float, radius_km: float = 0.5) -> str | None:
    for p in con.execute("SELECT name, lat, lon FROM place WHERE lat IS NOT NULL"):
        if haversine_km(lat, lon, p["lat"], p["lon"]) < radius_km:
            return p["name"]
    return None


def weekday_habits(con, home, tz: str = "Europe/Paris", weeks: int = 8) -> list[dict]:
    """« Souvent le samedi : chez Camille » à partir des trajets déclarés et des arrêts GPS."""
    zone = ZoneInfo(tz)
    since = (datetime.now(timezone.utc) - timedelta(weeks=weeks)).isoformat()
    count: dict[tuple[str, int], set] = defaultdict(set)
    coords: dict[str, tuple[float, float]] = {}
    for r in con.execute("SELECT place, lat, lon, depart_ts FROM planned_trip WHERE depart_ts >= ? AND place IS NOT NULL",
                         (since,)):
        d = datetime.fromisoformat(r["depart_ts"]).astimezone(zone)
        count[(r["place"], d.weekday())].add(d.date())
        coords[r["place"]] = (r["lat"], r["lon"])
    for s in frequent_spots(con, home, tz=tz):
        label = name_for(con, s["lat"], s["lon"])
        if label:
            for wd, dates in s["dates_by_weekday"].items():
                count[(label, wd)].update(dates)
            coords[label] = (s["lat"], s["lon"])
    out = [{"place": p, "weekday": wd, "day": DAYS_FR[wd], "times": len(dates), "lat": coords[p][0],
            "lon": coords[p][1]} for (p, wd), dates in count.items() if len(dates) >= 2]
    return sorted(out, key=lambda h: -h["times"])


def daily_km(con, days: int = 28, tz: str = "Europe/Paris") -> dict[int, float]:
    """Kilomètres moyens par jour de semaine (0 = lundi), d'après le compteur."""
    zone = ZoneInfo(tz)
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    per_day: dict = {}
    for r in con.execute("SELECT ts, mileage_km FROM vehicle_state WHERE ts >= ? AND mileage_km IS NOT NULL "
                         "ORDER BY ts", (since,)):
        d = datetime.fromisoformat(r["ts"]).astimezone(zone).date()
        lo, hi = per_day.get(d, (r["mileage_km"], r["mileage_km"]))
        per_day[d] = (min(lo, r["mileage_km"]), max(hi, r["mileage_km"]))
    acc: dict[int, list[float]] = defaultdict(list)
    for d, (lo, hi) in per_day.items():
        acc[d.weekday()].append(hi - lo)
    return {wd: sum(v) / len(v) for wd, v in acc.items() if v}
