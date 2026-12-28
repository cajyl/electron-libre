"""Profils véhicule : capacité, puissances AC/DC, courbe de charge, modèle de conso.

Rien ici n'est propre au Scénic : chaque voiture est décrite par un fichier YAML (`profiles/`). Avec
`vehicle.profile: auto`, le profil se choisit seul (9/12/2026) : le modèle d'après son code chez Renault (champ
`models` du profil), la batterie d'après l'historique des charges (kWh reçus et % gagnés), à défaut le profil
`default: true` du modèle ; une voiture inconnue prend le profil générique, à la capacité mesurée.
"""

from __future__ import annotations

import logging
import statistics
from dataclasses import dataclass, field
from pathlib import Path

import yaml

log = logging.getLogger(__name__)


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
    # Puissance AC réellement obtenue (câble monophasé, borne bridée...). None (ou `vehicle.ac_effective_kw: null`)
    # = ac_max_kw, la puissance AC du profil : la valeur d'un Scénic imposée à une Zoe faussait durées et prix.
    ac_effective_kw: float | None = None
    # Bornes DC lentes (24 kW de rue) : courbe mesurée, la courbe haute puissance ne s'y applique pas.
    dc_curve_slow: list[tuple[float, float]] | None = None
    dc_slow_max_charger_kw: float = 0.0
    # la charge en cours, en alternatif : le rythme constaté (min par point de %), qui passe avant la puissance ; et ce que
    # demande un point au-dessus de `top_from`, par rapport aux autres (1,25 = un quart de plus). Voir `session.tuned`.
    ac_point_min: float | None = None
    top_weight: float = 1.0
    top_from: float = 85.0
    # comment ce profil a été choisi (profil auto) : code du modèle, capacité mesurée, profil trouvé ou générique
    chosen: dict = field(default_factory=dict)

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
            if not dc and mid > self.top_from:
                kwh_batt *= self.top_weight
            minutes = kwh_batt / p_batt * 60.0
            if not dc and self.ac_point_min:
                minutes = (nxt - soc) * self.ac_point_min * (self.top_weight if mid > self.top_from else 1.0)
                kwh_batt = p_batt * minutes / 60.0
            slices.append((minutes, kwh_batt / eff, p_grid))
            soc = nxt
        return slices

    def charge_time_min(self, soc_from, soc_to, charger_kw, dc, cold=False) -> float:
        return sum(s[0] for s in self.simulate_charge(soc_from, soc_to, charger_kw, dc, cold))

    def soc_from_kwh(self, kwh: float) -> float:
        return kwh / self.usable_kwh * 100.0


def _kw_or_none(v) -> float | None:
    """`null`, vide ou 0 : pas de réglage (la puissance du profil) ; sinon des kW, même écrits en texte (« 7.4 »)."""
    if v in (None, ""):
        return None
    x = float(str(v).replace(",", "."))
    return x if x > 0 else None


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
        ac_effective_kw=_kw_or_none(overrides.get("ac_effective_kw")),
        dc_curve_slow=([tuple(map(float, p)) for p in data["dc_curve_slow"]] if data.get("dc_curve_slow")
                       else None),
        dc_slow_max_charger_kw=float(data.get("dc_slow_max_charger_kw", 0) or 0),
    )
    return prof


# --------------------------------------------------------------------------- profil choisi tout seul (9/12/2026)

GENERIC_ID = "generique"
MIN_SOC_GAIN = 15      # une charge de moins de 15 points de % mesure mal la capacité
MIN_CHARGES = 3


def catalog(directory: Path) -> list[dict]:
    """Les profils connus : id, nom, fichier, codes de modèle Renault, capacité utile, profil par défaut du modèle."""
    out = []
    for f in sorted(Path(directory).glob("*.yaml")):
        if f.name.startswith("."):
            continue   # « ._x.yaml » : métadonnées qu'un Mac glisse dans une copie (tar, clé USB, partage réseau)
        try:
            d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        except (UnicodeDecodeError, yaml.YAMLError) as e:
            log.warning("profil %s illisible, ignoré : %s", f.name, e)
            continue
        if isinstance(d, dict) and "id" in d and "usable_kwh" in d:
            out.append({"id": d["id"], "name": d["name"], "path": f, "usable_kwh": float(d["usable_kwh"]),
                        "models": [str(m).upper() for m in d.get("models") or []], "default": bool(d.get("default"))})
    return out


def capacity_from_charges(rows) -> float | None:
    """Capacité utile déduite de l'historique : kWh reçus / % gagnés, médiane des charges d'au moins 15 points.
    Sur le Scénic 87 kWh : 84 kWh (33 charges, 9/12/2026), assez pour séparer 40 de 52 ou 60 de 87 kWh."""
    vals = sorted(k / ((e - s) / 100) for s, e, k in rows
                  if k and s is not None and e is not None and e - s >= MIN_SOC_GAIN)
    return round(statistics.median(vals), 1) if len(vals) >= MIN_CHARGES else None


def choose(cat: list[dict], model_code: str | None, capacity_kwh: float | None = None) -> dict | None:
    """Le profil du modèle ; s'il en a plusieurs (batteries), celui dont la capacité est la plus proche de la mesure,
    sinon celui marqué `default`. None : modèle inconnu (profil générique)."""
    code = (model_code or "").upper()
    cands = [p for p in cat if code and code in p["models"]]
    if not cands:
        return None
    if capacity_kwh:
        return min(cands, key=lambda p: abs(p["usable_kwh"] - capacity_kwh))
    return next((p for p in cands if p["default"]), cands[0])
