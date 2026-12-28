"""Voiture de démonstration (`vehicle.provider: demo`, 9/12/2026).

Pour essayer Électron libre sans voiture ni compte constructeur : une Renault 5 E-Tech 52 kWh fictive, garée dans
une ville d'exemple (Grenoble, la même que le mode démo de l'appli iPhone, jamais celle de l'utilisateur). Elle
roule le jour (environ 10 % par jour, le rythme mesuré sur une vraie voiture), se branche le soir quand il le faut,
se débranche le matin, et répond aux commandes (limite de charge, clim, klaxon, feux) sans rien envoyer nulle part.
Son historique de charges est inventé, mais cohérent, pour que le profil automatique et les prévisions marchent
dès le premier démarrage.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import db
from .vehicle import CHARGE_ENDED, VehicleState, latest_state

CENTER = (45.1885, 5.7245)        # Grenoble : un lieu d'exemple quelconque
# sa maison, quand config.yaml n'en règle aucune (revue d'usage du 16/12/2026) : elle dort devant chez elle, et
# rien ne s'affiche « à 483 km » d'une adresse d'exemple
HOME = CENTER
HOME_LABEL = "Grenoble (maison de la voiture de démonstration)"
MODEL_CODE = "R5E1VE"              # Renault 5 E-Tech (table de renault-api) : le profil automatique le reconnaît
MODEL = "Renault 5 E-Tech (démo)"
USABLE_KWH = 52.0
KWH_PER_KM = 0.165
DRIVE_PCT_PER_H = 0.75             # de 7 h à 20 h : environ 10 % par jour
AC_KW, DC_KW = 7.4, 70.0
EUR_AC, EUR_DC = 0.29, 0.45        # €/kWh TTC, des prix d'exemple
STEP = timedelta(minutes=10)
MAX_GAP = timedelta(days=3)        # serveur arrêté longtemps : on ne rejoue pas des semaines
UNPLUGGED = 0.0
CHARGING = 1.0
ENDPOINTS = {"soc-levels", "actions/hvac-start", "actions/hvac-stop", "actions/horn-start", "actions/lights-start"}


class DemoProvider:
    supports_limit = True
    supports_hvac = True
    supports_horn = True
    demo = True

    def __init__(self, con, tz: str = "Europe/Paris"):
        self.con = con
        self.tz = ZoneInfo(tz)

    # ---- ce que le reste de l'appli demande à une voiture ----------------------
    def model_code(self) -> str:
        return MODEL_CODE

    def endpoint_status(self, endpoint: str) -> str:
        return "ok" if endpoint in ENDPOINTS else "non documenté"

    def limit(self) -> int:
        return int(db.get_meta(self.con, "demo:limit", "80") or 80)

    async def get_limit(self) -> int:
        return self.limit()

    async def set_limit(self, target: float) -> int:
        t = int(min(100, max(55, round(float(target) / 5) * 5)))   # comme Renault : 55 à 100 %, par pas de 5
        db.set_meta(self.con, "demo:limit", str(t))
        return t

    async def hvac_start(self, temperature: float = 21.0) -> None:
        db.set_meta(self.con, "demo:hvac_until", _iso(_now() + timedelta(minutes=15)))

    async def hvac_stop(self) -> None:
        db.set_meta(self.con, "demo:hvac_until", "")

    async def horn(self) -> None:
        return None

    async def lights(self) -> None:
        return None

    async def details(self) -> dict:
        return {"vin": None, "plate": None, "model": MODEL, "model_code": MODEL_CODE, "delivery_date": None,
                "first_registration": None, "manufacturing_date": None, "years_of_maintenance": None, "images": {}}

    async def fetch(self) -> VehicleState:
        now = _now()
        prev = latest_state(self.con)
        if prev is None or prev.soc is None:
            soc, km, plug, cs = 64.0, 4210.0, 0, UNPLUGGED
            t = now
        else:
            soc, km = float(prev.soc), float(prev.mileage_km or 4210.0)
            plug, cs = prev.plug or 0, prev.charge_state if prev.charge_state is not None else UNPLUGGED
            t = max(datetime.fromisoformat(prev.ts), now - MAX_GAP)
        power = prev.power_kw if prev is not None and cs == CHARGING else None
        while t + STEP <= now:
            t += STEP
            soc, km, plug, cs, power = self._step(t, soc, km, plug, cs, power)
        hvac_until = db.get_meta(self.con, "demo:hvac_until", "") or ""
        hvac_on = bool(hvac_until) and hvac_until > _iso(now)
        charging = cs == CHARGING
        if charging and power is None:
            power = AC_KW if soc >= 15 else DC_KW
        left = (self.limit() - soc) / 100 * USABLE_KWH / power * 60 if charging and power else None
        left = left if left and left > 0 else None
        return VehicleState(
            ts=_iso(now), soc=round(soc, 1), autonomy_km=round(soc / 100 * USABLE_KWH / KWH_PER_KM),
            available_kwh=round(soc / 100 * USABLE_KWH, 1), plug=plug, charge_state=cs,
            power_kw=power if charging else None, mileage_km=round(km), lat=CENTER[0], lon=CENTER[1],
            data_ts=_iso(now), gps_ts=_iso(now), inside_temp=19.0 if hvac_on else 12.0,
            hvac_status="on" if hvac_on else "off", hvac_ts=_iso(now),
            charge_remaining_min=round(left) if left else None)

    def _step(self, t: datetime, soc: float, km: float, plug: int, cs: float, power):
        h = STEP.total_seconds() / 3600
        hour = t.astimezone(self.tz).hour
        day = 7 <= hour < 20
        if cs == CHARGING:
            power = power or AC_KW
            soc += power * h / USABLE_KWH * 100
            if soc >= self.limit():
                soc, cs, power = float(self.limit()), CHARGE_ENDED, None
            return soc, km, plug, cs, power
        if plug == 1:
            if day:                              # débranchée le matin
                return soc, km, 0, UNPLUGGED, None
            return soc, km, plug, cs, None
        if day:                                  # elle roule
            soc -= DRIVE_PCT_PER_H * h
            km += DRIVE_PCT_PER_H * h / 100 * USABLE_KWH / KWH_PER_KM
        if soc < 15:                             # urgence : une borne rapide, à toute heure
            return soc, km, 1, CHARGING, DC_KW
        if soc < 30 and 18 <= hour < 23:         # le soir, à la borne du quartier
            return soc, km, 1, CHARGING, AC_KW
        return soc, km, plug, cs, None

    async def charges(self, days: int = 180) -> list[dict]:
        """Quatre mois de charges inventées (toujours les mêmes), au format de l'historique Renault."""
        rnd = random.Random(7)
        out = []
        end = _now() - timedelta(days=2)
        since = end - timedelta(days=min(days, 120))
        # depuis une date fixe : calées sur l'heure présente, une nouvelle série s'ajoutait toutes les 6 h (390 charges en 14 jours)
        t = datetime(2026, 1, 1, tzinfo=timezone.utc)
        while t < end:
            start_soc = rnd.randint(17, 34)
            end_soc = 100 if rnd.random() < 0.15 else 80
            fast = rnd.random() < 0.3
            kwh = round((end_soc - start_soc) / 100 * USABLE_KWH * 1.02, 1)
            minutes = round(kwh / ((DC_KW * 0.8) if fast else AC_KW * 0.95) * 60)
            begin = t.replace(hour=11 if fast else 19, minute=rnd.choice((5, 20, 35, 50)))
            t += timedelta(days=rnd.uniform(3.5, 6.5))
            if not since <= begin < end:
                continue
            out.append({"chargeStartDate": _iso(begin), "chargeEndDate": _iso(begin + timedelta(minutes=minutes)),
                        "chargeStartBatteryLevel": start_soc, "chargeEndBatteryLevel": end_soc,
                        "chargeEnergyRecovered": kwh, "chargeDuration": minutes, "chargeEndStatus": "ok",
                        # inventé aussi, pertes de la charge comprises : le bilan a quelque chose à montrer
                        "paidEur": round(kwh / 0.9 * (EUR_DC if fast else EUR_AC), 2)})
        return out


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")
