"""Planification d'un trajet : faut-il charger, où, combien de temps, pour combien."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

from . import db
from .chargers import ChargeRequest, evaluate_station, near, rank_key
from .energy import TripEnergy, quand, trip_energy, whole
from .geo import Route, RouteIndex, bbox_of
from .money import eur as euros
from .profiles import VehicleProfile
from .tight import advise as tight_advice


# Températures de référence prudentes par mois (France, nuit/matin), si la météo ne répond pas
SEASONAL_C = [2, 3, 6, 9, 13, 16, 18, 18, 14, 10, 5, 3]


@dataclass
class Place:
    lat: float
    lon: float
    label: str


@dataclass
class TripPlan:
    origin: str
    destination: str
    depart: str
    distance_km: float
    duration_min: float
    highway_share: float
    route_approximate: bool
    temp_c: float | None
    energy: TripEnergy
    soc_now: float | None
    soc_target: float
    verdict: str  # ok | charge_home | stop | charge_before | inconnu
    headline: str
    advice: list[str] = field(default_factory=list)
    stops: list[dict] = field(default_factory=list)
    nearby_now: list[dict] = field(default_factory=list)
    two_stops: bool = False    # un seul arrêt ne suffit pas : `stops` ne donne que le premier
    tight: dict | None = None  # « Si tu es juste » : ce que rapporte chaque geste (tight.py)

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


def _fmt_h(minutes: float) -> str:
    h, m = divmod(int(round(minutes)), 60)
    return f"{h} h {m:02d}" if h else f"{m} min"


# En dessous de cette température, une batterie qui a roulé moins de COLD_WARMUP_KM n'a pas chauffé :
# la charge rapide est bridée (facteur `cold_battery_dc_factor` du profil), sauf préconditionnement.
COLD_BELOW_C = 5.0
COLD_WARMUP_KM = 40.0


def find_stops(con, profile: VehicleProfile, rules, rt: Route, depart: datetime, soc_dep: float,
               kwh_100: float, reserve_pct: float, p: dict, limit: int = 3, extra_km: float = 0.0,
               temp_c: float | None = None, beyond: list | None = None) -> list[dict]:
    """Les meilleurs arrêts d'où la route se finit. `beyond` : reçoit les autres, atteignables mais trop loin du but."""
    min_kw = p["min_dc_kw"]
    corridor = p["corridor_km"]
    rows = db.stations_in_bbox(con, *bbox_of(rt.coords, corridor), limit=20000)
    # le tracé OSRM et la distance routière diffèrent un peu : on recale
    ix = RouteIndex(rt.coords)
    scale = rt.distance_km / max(1.0, ix.length or rt.distance_km)
    out = []
    for r in rows:
        if not (r["has_dc"] and r["has_ccs"] and (r["max_dc_kw"] or 0) >= min_kw):
            continue
        off, along = ix.project(r["lat"], r["lon"], within=corridor)
        if off > corridor:
            continue
        along *= scale
        soc_arr = soc_dep - profile.soc_from_kwh((along + off) * kwh_100 / 100)
        if soc_arr < p["min_arrival_at_stop_pct"]:
            continue
        remaining = rt.distance_km - along + off + extra_km
        needed = profile.soc_from_kwh(remaining * kwh_100 / 100) + reserve_pct
        if needed > p["max_charge_pct"]:   # il faudrait un 2e arrêt : on cherche plus loin
            if beyond is not None:
                beyond.append((along, off, soc_arr, r))
            continue
        soc_to = max(needed, soc_arr + 5)
        if soc_arr >= needed:
            continue
        start = depart + timedelta(minutes=rt.duration_min * along / max(1.0, rt.distance_km))
        cold = temp_c is not None and temp_c < COLD_BELOW_C and along < COLD_WARMUP_KM
        ev = evaluate_station(con, r, profile, rules, ChargeRequest(soc_arr, soc_to, start, mode="dc", cold=cold))
        ev["cold_battery"] = cold
        if not ev["compatible"] or not ev["reliability"]["usable"] or not ev["minutes"] or ev["open"] is False:
            continue  # fermée à l'heure où tu y passes : inutile
        ev.update(along_km=round(along), off_route_km=round(off, 1), soc_arrival=round(soc_arr),
                  detour_min=round(off * 2 / 50 * 60), arrive_at=start.isoformat(timespec="minutes"))
        out.append(ev)
    out.sort(key=lambda e: rank_key(e, p["time_value_eur_h"]))
    return out[:limit]


def first_stop(con, profile: VehicleProfile, rules, rt: Route, depart: datetime, beyond: list, p: dict,
               temp_c: float | None) -> dict | None:
    """Quand il faut au moins deux arrêts : le premier, le plus loin possible sur la route."""
    for along, off, soc_arr, r in sorted(beyond, key=lambda x: -x[0])[:25]:
        start = depart + timedelta(minutes=rt.duration_min * along / max(1.0, rt.distance_km))
        cold = temp_c is not None and temp_c < COLD_BELOW_C and along < COLD_WARMUP_KM
        ev = evaluate_station(con, r, profile, rules, ChargeRequest(soc_arr, p["max_charge_pct"], start, mode="dc", cold=cold))
        if ev["compatible"] and ev["reliability"]["usable"] and ev["minutes"] and ev["open"] is not False:
            ev.update(cold_battery=cold, along_km=round(along), off_route_km=round(off, 1), soc_arrival=round(soc_arr),
                      detour_min=round(off * 2 / 50 * 60), arrive_at=start.isoformat(timespec="minutes"))
            return ev
    return None


def plan_trip(con, profile: VehicleProfile, rules, origin: Place, dest: Place, depart: datetime,
              soc_now: float | None, planning: dict, route_fn, temp_fn, home: dict | None = None,
              at_home: bool = False, observed_kwh_100: float | None = None,
              now: datetime | None = None, round_trip: bool = False, after: str | None = None,
              leaving: float | None = None) -> TripPlan:
    """`after` : `soc_now` est la batterie prévue au départ, et pourquoi elle diffère de maintenant (« après Valmont »).
    `leaving` : ce qu'elle aura au départ quand la phrase parle de maintenant ; le % à l'arrivée en part."""
    now = now or datetime.now(timezone.utc)
    rt: Route = route_fn((origin.lat, origin.lon), (dest.lat, dest.lon))
    temps = [t for t in (temp_fn(origin.lat, origin.lon, depart),
                         temp_fn(dest.lat, dest.lon, depart + timedelta(minutes=rt.duration_min))) if t is not None]
    temp = sum(temps) / len(temps) if temps else None
    seasonal_note = None
    if temp is None:
        # météo injoignable : on ne suppose surtout pas qu'il fait doux
        temp = SEASONAL_C[depart.month - 1]
        seasonal_note = f"météo indisponible : {temp:.0f} °C supposés (normale de saison, prudent)"
    reserve = planning["reserve_pct"]
    en = trip_energy(profile, rt.distance_km * (2 if round_trip else 1), rt.highway_share, temp, reserve,
                     observed_kwh_100)
    if round_trip:
        en.explanation.insert(0, "aller-retour sans recharge sur place : distance doublée")
    target = en.departure_soc_needed_pct

    plan = TripPlan(origin.label, dest.label, depart.isoformat(timespec="minutes"), round(rt.distance_km, 1),
                    round(rt.duration_min), round(rt.highway_share, 2), rt.approximate, temp, en, soc_now,
                    round(target), "inconnu", "")
    if rt.approximate:
        plan.advice.append("itinéraire estimé à vol d'oiseau (OSRM injoignable), marge à prendre")
    if seasonal_note:
        plan.advice.append(seasonal_note)

    plan.tight = tight_advice(profile, en, rt.duration_min * (2 if round_trip else 1),
                              soc_now if leaving is None else leaving)
    if soc_now is None:
        need = f"Il te faut {target:.0f} % au départ" if target <= 100 else "Même pleine, la batterie ne suffit pas"
        plan.headline = f"{need} ({en.energy_kwh:.0f} kWh). Batterie actuelle inconnue."
        return plan

    have = f"tu partiras avec environ {whole(soc_now)} % ({after})" if after else f"tu as {whole(soc_now)} %"
    if not after and leaving is not None and leaving > soc_now + 2:
        have = f"tu partiras avec environ {whole(leaving)} % (charge en cours)"
    if soc_now >= target:
        plan.verdict = "ok"
        # le % à l'arrivée, pas le minimum au départ : ce minimum contient la marge, et « 83 - 60 » ne tombait pas juste
        left = whole(max(0.0, (soc_now if leaving is None else leaving) - en.soc_used_pct))
        plan.headline = (f"Batterie suffisante : {have}, il t'en restera environ {left} % au retour." if round_trip
                         else f"Batterie suffisante : {have}, tu arriveras avec environ {left} %.")
        return plan

    missing_pct = target - soc_now
    hours_left = (depart - now).total_seconds() / 3600
    hk = (home or {}).get("charger_kw")
    if hk and at_home:
        eff = profile.charge_efficiency_ac
        kw = profile.ac_power_kw(hk)
        need_h = missing_pct / 100 * profile.usable_kwh / (kw * eff)
        if need_h <= hours_left and target <= (home or {}).get("charge_limit_pct", 100):
            plug_by = depart - timedelta(hours=need_h * 1.15)
            plan.verdict = "charge_home"
            plan.headline = (f"Branche-toi à la maison : {_fmt_h(need_h * 60)} à {kw:.1f} kW pour passer de "
                             f"{soc_now:.0f} à {target:.0f} %.")
            plan.advice.append(f"au plus tard vers {quand(plug_by.astimezone(depart.tzinfo))}")
            return plan

    beyond: list = []
    stops = find_stops(con, profile, rules, rt, depart, soc_now, en.kwh_100, reserve, planning,
                       extra_km=rt.distance_km if round_trip else 0.0, temp_c=temp, beyond=beyond)
    if stops:
        best = stops[0]
        if best.get("cold_battery"):
            plan.advice.append(f"{temp:.0f} °C et seulement {best['along_km']} km avant l'arrêt : batterie froide, "
                               "charge rapide bridée (durée comptée ainsi). Choisir la borne dans le GPS de la "
                               "voiture lance le préchauffage de la batterie, si ton Scénic le propose.")
        plan.verdict = "stop"
        plan.stops = stops
        price = euros(best["eur"]) if best["eur"] is not None else "prix inconnu"
        # au-delà de 100 %, un « % qui manque » ne veut plus rien dire : la voiture ne fait pas la route d'une traite
        lack = f"Il manque {missing_pct:.0f} %" if target <= 100 else "Même pleine, la batterie ne suffit pas"
        if after:
            lack = f"{have[:1].upper()}{have[1:]}, {lack[:1].lower()}{lack[1:]}"
        plan.headline = (f"{lack} : arrêt conseillé au km {best['along_km']}, {best['name']} : "
                         f"{best['minutes']} min de {best['soc_arrival']} à {best['soc_to']:.0f} %, {price}.")
        return plan

    first = first_stop(con, profile, rules, rt, depart, beyond, planning, temp) if beyond else None
    if first and target > 100:
        plan.verdict, plan.stops, plan.two_stops = "stop", [first], True
        price = euros(first["eur"]) if first["eur"] is not None else "prix inconnu"
        plan.headline = (f"Même pleine, la batterie ne suffit pas : il faudra au moins deux arrêts. Le premier au km "
                         f"{first['along_km']}, {first['name']} : {first['minutes']} min de {first['soc_arrival']} à "
                         f"{first['soc_to']:.0f} %, {price}.")
        return plan

    plan.verdict = "charge_before"
    slow = profile.dc_connector is None
    if target <= 100 and slow:
        plan.headline = (f"Charge avant de partir : {have}, il te faut {target:.0f} %. Ta voiture ne prend pas la charge "
                         "rapide : un arrêt en route durerait des heures.")
    elif target <= 100 and first:
        plan.headline = (f"Charge avant de partir : {have}, il te faut {target:.0f} %. Sinon, il faudra au moins deux arrêts, "
                         f"le premier au km {first['along_km']}, {first['name']}.")
    elif slow:
        plan.headline = (f"Charge avant de partir : {have}, et même pleine la batterie ne suffit pas. Ta voiture ne prend pas "
                         "la charge rapide : prévois un long arrêt sur une borne lente.")
    elif target <= 100:
        plan.headline = (f"Charge avant de partir : {have}, il te faut {target:.0f} %, "
                         "et aucun arrêt rapide fiable n'est atteignable sur la route.")
    else:
        plan.headline = (f"Charge avant de partir : {have}, et même pleine la batterie ne suffit pas. "
                         "Aucun arrêt rapide fiable n'est atteignable pour l'instant.")
    plan.nearby_now = near(con, origin.lat, origin.lon, 25, profile, rules,
                           ChargeRequest(soc_now, min(target, planning["max_charge_pct"]), now), limit=5,
                           time_value_eur_h=planning["time_value_eur_h"])
    return plan
