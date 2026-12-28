"""Services géographiques : itinéraire (OSRM), météo (Open-Meteo), géocodage (BAN / Géoplateforme).

Tous auto-hébergeables. Par défaut on pointe vers les instances publiques.
"""

from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from .chargers import haversine_km

from . import net, security

log = logging.getLogger(__name__)

PARIS = ZoneInfo("Europe/Paris")


def _say(text: str, e: Exception) -> None:
    """Un service en pause l'a déjà dit une fois : le journal ne le répète pas à chaque trajet."""
    log.log(logging.DEBUG if isinstance(e, net.Paused) else logging.WARNING, text, security.safe(e))


DEFAULT_GEOCODERS = [
    "https://data.geopf.fr/geocodage/search",
    "https://api-adresse.data.gouv.fr/search/",
]


@dataclass
class Route:
    distance_km: float
    duration_min: float
    coords: list[tuple[float, float]]  # (lat, lon)
    highway_share: float
    approximate: bool = False


_HW = re.compile(r"^\s*A\s?\d", re.I)


def route(origin: tuple[float, float], dest: tuple[float, float], osrm_url: str,
          client: httpx.Client | None = None) -> Route:
    url = (f"{osrm_url.rstrip('/')}/route/v1/driving/{origin[1]},{origin[0]};{dest[1]},{dest[0]}"
           "?overview=full&geometries=geojson&steps=true")
    try:
        data = net.get_json(url, None, client)
        r = data["routes"][0]
        hw = tot = 0.0
        for leg in r["legs"]:
            for st in leg.get("steps", []):
                d = st.get("distance", 0.0)
                tot += d
                ref = st.get("ref") or ""
                name = st.get("name") or ""
                if _HW.search(ref) or "autoroute" in name.lower():
                    hw += d
        coords = [(c[1], c[0]) for c in r["geometry"]["coordinates"]]
        return Route(r["distance"] / 1000, r["duration"] / 60, coords, hw / tot if tot else 0.0)
    except Exception as e:  # noqa: BLE001
        _say("itinéraire estimé à vol d'oiseau : %s", e)
        d = haversine_km(*origin, *dest) * 1.3
        n = max(2, int(d / 2))
        coords = [(origin[0] + (dest[0] - origin[0]) * i / n, origin[1] + (dest[1] - origin[1]) * i / n)
                  for i in range(n + 1)]
        return Route(d, d / 80 * 60, coords, 0.5 if d > 40 else 0.1, approximate=True)


def project_on_route(lat: float, lon: float, coords: list[tuple[float, float]]) -> tuple[float, float]:
    """(distance au tracé en km, position le long du tracé en km)."""
    best = (float("inf"), 0.0)
    along = 0.0
    k = math.cos(math.radians(lat))
    for (a_lat, a_lon), (b_lat, b_lon) in zip(coords, coords[1:]):
        ax, ay = a_lon * k * 111.32, a_lat * 110.57
        bx, by = b_lon * k * 111.32, b_lat * 110.57
        px, py = lon * k * 111.32, lat * 110.57
        dx, dy = bx - ax, by - ay
        seg = math.hypot(dx, dy)
        t = 0.0 if seg == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (seg * seg)))
        qx, qy = ax + t * dx, ay + t * dy
        d = math.hypot(px - qx, py - qy)
        if d < best[0]:
            best = (d, along + t * seg)
        along += seg
    return best


class RouteIndex:
    """`project_on_route` pour des centaines de bornes le long d'un même tracé : les segments sont rangés par paquets
    avec leur cadre, et un paquet plus loin que le meilleur point déjà trouvé (ou que `within`) n'est pas parcouru.
    22/12/2026 : la recherche des arrêts prenait plus de la moitié du temps de la liste des trajets."""
    PACK = 40

    def __init__(self, coords: list[tuple[float, float]]):
        self.packs, along = [], 0.0
        k = math.cos(math.radians(sum(c[0] for c in coords) / len(coords))) if coords else 1.0
        self.kx, self.ky = k * 111.32, 110.57
        pts = [(lon * self.kx, lat * self.ky) for lat, lon in coords]
        for i in range(0, max(0, len(pts) - 1), self.PACK):
            segs = []
            for (ax, ay), (bx, by) in zip(pts[i:i + self.PACK], pts[i + 1:i + self.PACK + 1]):
                n = math.hypot(bx - ax, by - ay)
                segs.append((ax, ay, bx - ax, by - ay, n, along))
                along += n
            xs, ys = zip(*pts[i:i + self.PACK + 1])
            self.packs.append((min(xs), min(ys), max(xs), max(ys), segs))
        self.length = along

    def project(self, lat: float, lon: float, within: float = float("inf")) -> tuple[float, float]:
        """(distance au tracé en km, position le long du tracé en km) ; au-delà de `within`, (infini, 0)."""
        px, py, best = lon * self.kx, lat * self.ky, (float("inf"), 0.0)
        for x0, y0, x1, y1, segs in self.packs:
            if math.hypot(max(x0 - px, 0.0, px - x1), max(y0 - py, 0.0, py - y1)) > min(best[0], within):
                continue
            for ax, ay, dx, dy, n, along in segs:
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (n * n))) if n else 0.0
                d = math.hypot(px - ax - t * dx, py - ay - t * dy)
                if d < best[0]:
                    best = (d, along + t * n)
        return best


def remember(fn, keep=lambda r: r is not None, ttl_s: float = 6 * 3600, size: int = 256):
    """Garde en mémoire les réponses d'un service (itinéraire, adresse) : la liste des trajets les redemandait à chaque
    ouverture. Une réponse ratée (`keep` faux) n'est jamais gardée."""
    memo: dict = {}

    def call(*args):
        hit = memo.get(args)
        if hit and time.monotonic() - hit[0] < ttl_s:
            return hit[1]
        r = fn(*args)
        if keep(r):
            if len(memo) >= size:
                memo.pop(next(iter(memo)))
            memo.pop(args, None)
            memo[args] = (time.monotonic(), r)
        return r
    return call


def bbox_of(coords, pad_km: float):
    lats = [c[0] for c in coords]
    lons = [c[1] for c in coords]
    dlat = pad_km / 111.0
    dlon = pad_km / (111.0 * max(0.2, math.cos(math.radians(sum(lats) / len(lats)))))
    return min(lons) - dlon, min(lats) - dlat, max(lons) + dlon, max(lats) + dlat


def temperature(lat: float, lon: float, when: datetime, base_url: str = "https://api.open-meteo.com",
                client: httpx.Client | None = None) -> float | None:
    now = datetime.now(when.tzinfo) if when.tzinfo else datetime.now()
    if when - now > timedelta(days=15):  # au-delà, Open-Meteo refuse (400) : inutile de demander
        return None
    if when.tzinfo:  # les heures demandées sont celles de Paris : un relevé en temps universel lisait 1 ou 2 h trop tôt
        when = when.astimezone(PARIS)
    day = when.date().isoformat()
    try:
        data = net.get_json(f"{base_url.rstrip('/')}/v1/forecast", {
            "latitude": coarse(lat, lon)[0], "longitude": coarse(lat, lon)[1], "hourly": "temperature_2m",
            "timezone": "Europe/Paris", "start_date": day, "end_date": day,
        }, client)
        temps = data["hourly"]["temperature_2m"]
        return float(temps[min(23, when.hour)])
    except Exception as e:  # noqa: BLE001
        _say("météo indisponible : %s", e)
        return None


# Codes météo WMO (Open-Meteo) : libellé et pictogramme de l'appli
WMO = {0: ("ciel dégagé", "clair"), 1: ("plutôt dégagé", "clair"), 2: ("nuageux", "nuage-soleil"),
       3: ("couvert", "nuage"), 45: ("brouillard", "brouillard"), 48: ("brouillard givrant", "brouillard"),
       51: ("bruine", "pluie"), 53: ("bruine", "pluie"), 55: ("bruine forte", "pluie"),
       56: ("bruine verglaçante", "pluie"), 57: ("bruine verglaçante", "pluie"),
       61: ("pluie faible", "pluie"), 63: ("pluie", "pluie"), 65: ("forte pluie", "pluie"),
       66: ("pluie verglaçante", "pluie"), 67: ("pluie verglaçante", "pluie"),
       71: ("neige faible", "neige"), 73: ("neige", "neige"), 75: ("forte neige", "neige"), 77: ("grésil", "neige"),
       80: ("averses", "pluie"), 81: ("averses", "pluie"), 82: ("fortes averses", "pluie"),
       85: ("averses de neige", "neige"), 86: ("averses de neige", "neige"),
       95: ("orage", "orage"), 96: ("orage et grêle", "orage"), 99: ("orage et grêle", "orage")}
WET = {"pluie", "neige", "orage"}


def weather_now(lat: float, lon: float, base_url: str = "https://api.open-meteo.com",
                client: httpx.Client | None = None) -> dict | None:
    """Temps qu'il fait et tendance des 12 prochaines heures (Open-Meteo, gratuit pour un usage non commercial)."""
    try:
        d = net.get_json(f"{base_url.rstrip('/')}/v1/forecast", {
            "latitude": coarse(lat, lon)[0], "longitude": coarse(lat, lon)[1], "current": "temperature_2m,weather_code,is_day",
            "hourly": "temperature_2m,weather_code,precipitation_probability", "forecast_hours": 12,
            "timezone": "Europe/Paris",
        }, client)
    except Exception as e:  # noqa: BLE001
        _say("météo indisponible : %s", e)
        return None
    cur = d.get("current") or {}
    code = int(cur.get("weather_code") or 0)
    label, icon = WMO.get(code, ("?", "nuage"))
    if icon == "clair" and not cur.get("is_day", 1):
        icon = "lune"
    h = d.get("hourly") or {}
    hours = [{"t": t, "temp": tp, "code": int(c or 0), "rain": pr}
             for t, tp, c, pr in zip(h.get("time", []), h.get("temperature_2m", []), h.get("weather_code", []),
                                     h.get("precipitation_probability", []))]
    trend = None
    now_wet = icon in WET
    for x in hours[1:]:
        lab, ic = WMO.get(x["code"], ("?", "nuage"))
        wet = ic in WET or (x["rain"] or 0) >= 60
        if wet != now_wet:
            hh = x["t"][11:13].lstrip("0") or "0"
            trend = f"{lab} vers {hh} h" if wet else f"jusqu'à {hh} h environ"
            break
    temps = [x["temp"] for x in hours if x["temp"] is not None]
    return {"temp": cur.get("temperature_2m"), "code": code, "label": label, "icon": icon,
            "trend": trend, "min": min(temps) if temps else None, "max": max(temps) if temps else None}


_LATLON = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


def coarse(lat: float, lon: float) -> tuple[float, float]:
    """Le carreau d'un kilomètre environ où tombe un point : ce que voit une IA (assistant.py). Depuis le vrai point, vingt
    bornes à 100 m près suffisaient à le recalculer (contrôle de sécurité du 23/12/2026). Le quartier, lui, se devine :
    demander les bornes proches de la voiture, c'est dire où elle est à peu près."""
    return round(lat, 2), round(lon, 2)


def geocode(query: str, endpoints: list[str] | None = None,
            client: httpx.Client | None = None) -> tuple[float, float, str] | None:
    m = _LATLON.match(query)
    if m:
        return float(m.group(1)), float(m.group(2)), query
    for ep in endpoints or DEFAULT_GEOCODERS:
        try:
            data = net.get_json(ep, {"q": query, "limit": 1}, client)
            f = data["features"][0]
            lon, lat = f["geometry"]["coordinates"]
            return lat, lon, f["properties"].get("label", query)
        except Exception as e:  # noqa: BLE001
            log.debug("géocodeur %s : %s", ep, e)
    return None


def reverse(lat: float, lon: float, client: httpx.Client | None = None,
            endpoint: str = "https://data.geopf.fr/geocodage/reverse") -> dict | None:
    """Commune et adresse la plus proche (Géoplateforme IGN). None si injoignable."""
    try:
        # trois décimales, une centaine de mètres : assez pour une commune, trop peu pour une place de parking
        data = net.get_json(endpoint, {"lat": f"{lat:.3f}", "lon": f"{lon:.3f}", "limit": 1}, client)
        p = data["features"][0]["properties"]
        return {"city": p.get("city"), "label": p.get("label"), "postcode": p.get("postcode")}
    except Exception as e:  # noqa: BLE001
        log.debug("géocodage inverse : %s", e)
        return None
