"""Profils véhicule : capacité, puissances AC/DC, courbe de charge, modèle de conso.

Rien ici n'est propre au Scénic : chaque voiture est décrite par un fichier YAML.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class Consumption:
    reference_kwh_100: float = 18.0
    highway_factor: float = 1.15
    cold_penalty_per_deg: float = 0.015
    mild_temp_c: float = 15.0
    cold_penalty_max: float = 0.35
    hot_temp_c: float = 25.0
    hot_penalty_per_deg: float = 0.01
    calibrated: str = ""  # renseigné quand le modèle a été recalé sur tes trajets


@dataclass
class VehicleProfile:
    id: str
    name: str
    usable_kwh: float
    ac_max_kw: float
    dc_max_kw: float
    dc_curve: list[tuple[float, float]]
    ac_connector: str = "type_2"
    dc_connector: str | None = "combo_ccs"
    charge_efficiency_ac: float = 0.90
    charge_efficiency_dc: float = 0.93
    cold_battery_dc_factor: float = 0.6
    # Batterie froide : plafond mesuré de la puissance DC (prioritaire sur le facteur s'il est connu).
    # Un plafond colle mieux aux essais qu'un facteur : au-delà de ~45 %, la courbe est déjà sous le plafond.
    cold_battery_dc_max_kw: float | None = None
    consumption: Consumption = field(default_factory=Consumption)
    # Puissance AC réellement obtenue (câble monophasé, borne bridée...). None = ac_max_kw.
    ac_effective_kw: float | None = None
    # Bornes DC lentes (24 kW de rue) : courbe mesurée, la courbe haute puissance ne s'y applique pas.
    dc_curve_slow: list[tuple[float, float]] | None = None
    dc_slow_max_charger_kw: float = 0.0

    # ---- puissance ------------------------------------------------------
    def ac_power_kw(self, charger_kw: float) -> float:
        car = self.ac_effective_kw or self.ac_max_kw
        return max(0.0, min(car, charger_kw))

    def dc_power_kw(self, soc_pct: float, charger_kw: float, cold: bool = False) -> float:
        soc = max(0.0, min(100.0, soc_pct))
        slow = bool(self.dc_curve_slow) and charger_kw <= self.dc_slow_max_charger_kw
        p = _interp(self.dc_curve_slow if slow else self.dc_curve, soc)
        if cold:
            p = min(p, self.cold_battery_dc_max_kw) if self.cold_battery_dc_max_kw else p * self.cold_battery_dc_factor
        return max(0.0, min(p, self.dc_max_kw, charger_kw))

    # ---- simulation de charge -------------------------------------------
    def simulate_charge(
        self,
        soc_from: float,
        soc_to: float,
        charger_kw: float,
        dc: bool,
        cold: bool = False,
        step_pct: float = 0.5,
    ) -> list[tuple[float, float, float]]:
        """Renvoie une liste de tranches (minutes, kWh côté réseau, kW réseau).

        Chaque tranche couvre `step_pct` % de batterie. Sert au calcul du temps
        et du coût (les tarifs peuvent dépendre de la durée ou de l'heure).
        """
        if soc_to <= soc_from or charger_kw <= 0:
            return []
        slices = []
        soc = soc_from
        eff = self.charge_efficiency_dc if dc else self.charge_efficiency_ac
        while soc < soc_to - 1e-9:
            nxt = min(soc + step_pct, soc_to)
            mid = (soc + nxt) / 2
            p_batt = self.dc_power_kw(mid, charger_kw, cold) if dc else self.ac_power_kw(charger_kw) * eff
            if dc:
                # la courbe DC est exprimée côté borne ; on la plafonne à la borne
                p_grid = p_batt
                p_batt = p_grid * eff
            else:
                p_grid = self.ac_power_kw(charger_kw)
            if p_batt <= 0.05:
                break
            kwh_batt = (nxt - soc) / 100.0 * self.usable_kwh
            minutes = kwh_batt / p_batt * 60.0
            slices.append((minutes, kwh_batt / eff, p_grid))
            soc = nxt
        return slices

    def charge_time_min(self, soc_from, soc_to, charger_kw, dc, cold=False) -> float:
        return sum(s[0] for s in self.simulate_charge(soc_from, soc_to, charger_kw, dc, cold))

    def soc_from_kwh(self, kwh: float) -> float:
        return kwh / self.usable_kwh * 100.0


def _interp(curve, soc: float) -> float:
    pts = sorted(curve)
    for (s0, p0), (s1, p1) in zip(pts, pts[1:]):
        if s0 <= soc <= s1:
            return p0 + (p1 - p0) * (soc - s0) / (s1 - s0) if s1 > s0 else p0
    return pts[-1][1]


def load_profile(path: str | Path, overrides: dict | None = None) -> VehicleProfile:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    overrides = overrides or {}
    cons = Consumption(**{**data.get("consumption", {}), **overrides.get("consumption", {})})
    conn = data.get("connectors", {})
    prof = VehicleProfile(
        id=data["id"],
        name=data["name"],
        usable_kwh=float(overrides.get("usable_kwh", data["usable_kwh"])),
        ac_max_kw=float(overrides.get("ac_max_kw", data["ac_max_kw"])),
        dc_max_kw=float(overrides.get("dc_max_kw", data.get("dc_max_kw", 0) or 0)),
        dc_curve=[tuple(map(float, p)) for p in data.get("dc_curve", [[0, 0], [100, 0]])],
        ac_connector=conn.get("ac", "type_2"),
        dc_connector=conn.get("dc"),
        charge_efficiency_ac=float(data.get("charge_efficiency_ac", 0.9)),
        charge_efficiency_dc=float(data.get("charge_efficiency_dc", 0.93)),
        cold_battery_dc_factor=float(data.get("cold_battery_dc_factor", 0.6)),
        cold_battery_dc_max_kw=(float(data["cold_battery_dc_max_kw"]) if data.get("cold_battery_dc_max_kw")
                                else None),
        consumption=cons,
        ac_effective_kw=overrides.get("ac_effective_kw"),
        dc_curve_slow=([tuple(map(float, p)) for p in data["dc_curve_slow"]] if data.get("dc_curve_slow")
                       else None),
        dc_slow_max_charger_kw=float(data.get("dc_slow_max_charger_kw", 0) or 0),
    )
    return prof
