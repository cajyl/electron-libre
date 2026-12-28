"""Modèle d'énergie d'un trajet : conso corrigée par la température et l'autoroute.

C'est ce qui manquait le soir où tout a commencé : une moyenne de 18,5 kWh/100 km ne vaut
pas pour une nuit de décembre à 130 km/h.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .profiles import VehicleProfile


def fr(x: float, d: int = 1) -> str:
    return f"{x:.{d}f}".replace(".", ",")


def whole(pct: float) -> int:
    """Le même nombre rond que les applis, qui arrondissent la valeur donnée à une décimale, la moitié vers le haut."""
    return math.floor(round(pct, 1) + 0.5)


JOURS = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]


def quand(d, date: bool = False) -> str:
    """« sam. 19 h » (ou « sam. 06/12 19 h 30 ») : strftime('%a') donnerait « Sat » sur le NAS."""
    return f"{JOURS[d.weekday()]} {d:%d/%m} {heure(d)}" if date else f"{JOURS[d.weekday()]} {heure(d)}"


def heure(d) -> str:
    """« 7 h 45 », « 8 h » : la même écriture partout, notifications et applis (22/12/2026)."""
    return f"{d.hour} h" + (f" {d.minute:02d}" if d.minute else "")


@dataclass
class TripEnergy:
    distance_km: float
    highway_share: float
    temp_c: float | None
    kwh_100: float
    energy_kwh: float
    soc_used_pct: float
    reserve_pct: float
    departure_soc_needed_pct: float
    explanation: list[str]


def consumption_kwh_100(profile: VehicleProfile, highway_share: float, temp_c: float | None,
                        observed_kwh_100: float | None = None) -> tuple[float, list[str]]:
    c = profile.consumption
    base = observed_kwh_100 or c.reference_kwh_100
    tag = " (mesurée sur ta voiture)" if observed_kwh_100 else (f" ({c.calibrated})" if c.calibrated else "")
    why = [f"base {fr(base)} kWh/100 km{tag}"]
    hw = max(0.0, min(1.0, highway_share))
    f_hw = 1 + (c.highway_factor - 1) * hw
    if hw > 0:
        why.append(f"autoroute {hw * 100:.0f} % du trajet : +{(f_hw - 1) * 100:.0f} %")
    f_cold = 1.0
    if temp_c is not None and temp_c < c.mild_temp_c:
        f_cold = 1 + min(c.cold_penalty_max, (c.mild_temp_c - temp_c) * c.cold_penalty_per_deg)
        why.append(f"{temp_c:.0f} °C prévus : +{(f_cold - 1) * 100:.0f} %")
    elif temp_c is not None and temp_c > c.hot_temp_c and c.hot_penalty_per_deg:
        f_cold = 1 + min(0.25, (temp_c - c.hot_temp_c) * c.hot_penalty_per_deg)
        why.append(f"{temp_c:.0f} °C prévus (clim) : +{(f_cold - 1) * 100:.0f} %")
    return base * f_hw * f_cold, why


def trip_energy(profile: VehicleProfile, distance_km: float, highway_share: float,
                temp_c: float | None, reserve_pct: float = 15.0,
                observed_kwh_100: float | None = None) -> TripEnergy:
    k, why = consumption_kwh_100(profile, highway_share, temp_c, observed_kwh_100)
    kwh = distance_km * k / 100.0
    used = profile.soc_from_kwh(kwh)
    need = used + reserve_pct
    why.append(f"{distance_km:.0f} km x {fr(k)} kWh/100 = {fr(kwh)} kWh, soit {used:.0f} % de batterie")
    why.append(f"+ {reserve_pct:.0f} % de marge à l'arrivée = départ à {need:.0f} % minimum")
    return TripEnergy(distance_km, highway_share, temp_c, k, kwh, used, reserve_pct, need, why)


def range_km(profile: VehicleProfile, soc_pct: float, highway_share: float, temp_c: float | None,
             floor_pct: float = 5.0, observed_kwh_100: float | None = None) -> float:
    k, _ = consumption_kwh_100(profile, highway_share, temp_c, observed_kwh_100)
    usable = max(0.0, soc_pct - floor_pct) / 100.0 * profile.usable_kwh
    return usable / k * 100.0
