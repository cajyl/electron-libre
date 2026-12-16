"""État de la voiture : relevé régulier du % de batterie, historique, conso réelle.

Fournisseurs :
- `renault` : API My Renault via la bibliothèque open source renault-api (non officielle) ;
- `manual`  : tu saisis le % toi-même (`chargeplan set-soc 16`), utile pour tester ou en secours ;
- `demo`    : une voiture fictive qui vit toute seule (`chargeplan/demo.py`), pour essayer sans voiture.
Pour d'autres marques, il suffit d'ajouter une classe avec `async fetch() -> VehicleState`
(Smartcar, High Mobility, Tesla Fleet API...).
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import math
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .security import safe

log = logging.getLogger(__name__)

CHARGING_STATES = {1.0, 0.3}  # CHARGE_IN_PROGRESS, WAITING_FOR_CURRENT_CHARGE
CHARGE_ENDED = 0.2  # ChargeState.CHARGE_ENDED (voir renault_api.kamereon.enums)


@dataclass
class VehicleState:
    ts: str
    soc: float | None
    autonomy_km: float | None = None
    available_kwh: float | None = None
    plug: int | None = None
    charge_state: float | None = None
    power_kw: float | None = None
    battery_temp: float | None = None
    mileage_km: float | None = None
    lat: float | None = None
    lon: float | None = None
    data_ts: str | None = None
    outside_temp: float | None = None
    inside_temp: float | None = None
    hvac_status: str | None = None
    hvac_ts: str | None = None  # heure de l'état de la clim, envoyé par la voiture à ses propres moments (8/12/2026)
    charge_remaining_min: float | None = None  # estimation de la voiture elle-même
    gps_ts: str | None = None  # heure du relevé GPS (la voiture l'envoie surtout en se garant)
    source: str | None = None  # None : cloud du constructeur ; « voiture », « telephone » : envoyé par une appli (API v1)

    @property
    def plugged(self) -> bool:
        return self.plug == 1

    @property
    def charging(self) -> bool:
        return self.charge_state in CHARGING_STATES


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def commande(args: str) -> str:
    """Une commande du serveur écrite pour les deux installations, paquet Python et Docker (revue d'usage du
    16/12/2026 : l'utilisateur de Docker devait deviner le préfixe)."""
    return f"`chargeplan {args}` (avec Docker : `docker compose exec chargeplan chargeplan {args}`)"


class VehicleAuthError(RuntimeError):
    """Jeton My Renault expiré ou refusé : il faut relancer `chargeplan renault-login`."""


class VehicleNotLinked(RuntimeError):
    """Compte du constructeur pas encore relié (pas de `data/renault.json`) : un état d'attente, pas une panne.
    Rien à compter ni à notifier ; `Service.health()` le dit dans les applis (revue d'usage du 16/12/2026)."""


def _write_secret(path: Path, data: dict) -> None:
    """Écrit le fichier de jeton en 600 dès sa création (jamais lisible par d'autres, même un instant)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# Renault
# --------------------------------------------------------------------------


@functools.lru_cache(maxsize=256)
def _endpoint_status(code: str, endpoint: str) -> str:
    """La table de renault-api, sans réseau (gardée en mémoire : elle ne change qu'avec la bibliothèque)."""
    import warnings

    from renault_api.kamereon.models import get_model_endpoints
    with warnings.catch_warnings():   # « modèle non documenté » : la bibliothèque prend les appels par défaut
        warnings.simplefilter("ignore")
        table = get_model_endpoints(code)
        if endpoint not in table:
            return "non documenté"
        return "ok" if table[endpoint] is not None else "refusé"


class RenaultProvider:
    """Toutes les électriques Renault et Dacia que connaît renault-api. Ce que la voiture accepte (limite de charge,
    clim, klaxon et feux) se lit dans la table de la bibliothèque, d'après le code du modèle gardé à la connexion :
    la Zoe phase 1 ne règle pas sa limite ni ne donne sa position, la Twingo ne coupe pas sa clim... (9/12/2026).
    L'arrêt d'une charge en cours n'est autorisé pour aucun modèle récent (charge-stop refusé) : d'où la limite."""

    def __init__(self, cred_path: Path, locale: str = "fr_FR", vin: str | None = None):
        self.cred_path = Path(cred_path)
        self.locale = locale
        self.vin = vin

    def model_code(self) -> str | None:
        try:
            return self._load().get("model_code")
        except (RuntimeError, OSError, ValueError):
            return None

    @property
    def supports_limit(self) -> bool:
        return self.endpoint_status("soc-levels") == "ok"

    @property
    def supports_hvac(self) -> bool:
        return self.endpoint_status("actions/hvac-start") == "ok"

    @property
    def supports_horn(self) -> bool:   # klaxon et feux (« Retrouver »)
        return self.endpoint_status("actions/horn-start") == "ok"

    def _load(self) -> dict:
        if not self.cred_path.exists():
            raise VehicleNotLinked(f"Compte Renault pas encore relié : lance {commande('renault-login')}.")
        return json.loads(self.cred_path.read_text())

    async def login(self, email: str, password: str, ask_code=None, choose_email=None, choose_vehicle=None,
                    known_models=None) -> dict:
        """Échange le mot de passe contre un jeton, choisit compte + véhicule, ne stocke PAS le mot de passe.

        Renault impose la double authentification (code reçu par e-mail) depuis 2026 : `ask_code()` doit
        renvoyer le code saisi, `choose_email(liste)` l'identifiant de l'adresse si le compte en a plusieurs.
        L'appareil est mémorisé (identifiants Gigya, ~30 jours) pour ne pas redemander de code à chaque fois.
        Plusieurs voitures sur le compte : `choose_vehicle(liste)` rend celle à suivre (voir `pick_vehicle`) ;
        `known_models`, les codes de modèle qui ont un profil, pour les proposer en premier.
        """
        import aiohttp
        from renault_api.gigya.exceptions import (InvalidVerificationCodeException,
                                                  PendingTwoFactorAuthenticationException)
        from renault_api.renault_client import RenaultClient

        previous = json.loads(self.cred_path.read_text()) if self.cred_path.exists() else {}
        async with aiohttp.ClientSession() as ws:
            client = RenaultClient(websession=ws, locale=self.locale)
            if previous.get("device_ids"):
                client.session.set_device_ids(previous["device_ids"])
            try:
                await client.session.login(email, password)
            except PendingTwoFactorAuthenticationException:
                if ask_code is None:
                    raise RuntimeError("My Renault demande un code reçu par e-mail : lance la connexion "
                                       f"dans un terminal, {commande('renault-login')}.") from None
                emails = await client.session.get_two_factor_auth_emails()
                email_id = None
                if len(emails) > 1:
                    email_id = choose_email(emails) if choose_email else emails[0].id
                await client.session.request_two_factor_auth_code(email_id)
                for attempt in range(3):
                    try:
                        await client.session.complete_two_factor_auth(ask_code(attempt).strip(), remember_device=True)
                        break
                    except InvalidVerificationCodeException:
                        if attempt == 2:
                            raise RuntimeError("code refusé trois fois, recommence plus tard") from None
            token = client.session.login_token
            device_ids = dict(client.session.device_ids)
            accounts = await client.get_api_accounts()
            cars = []
            for acc in accounts:
                vehicles = await acc.get_vehicles()
                for link in vehicles.vehicleLinks or []:
                    det = link.vehicleDetails
                    cars.append({"account_id": acc.account_id, "vin": link.vin,
                                 "model": det.get_model_label() if det else None,
                                 "model_code": det.get_model_code() if det else None})
            chosen = pick_vehicle(cars, self.vin, previous.get("vin"), known_models, choose_vehicle)
        data = {"login_token": token, "account_id": chosen["account_id"], "vin": chosen["vin"],
                "model": chosen["model"], "model_code": chosen["model_code"], "locale": self.locale,
                "device_ids": device_ids, "login_ts": _now()}
        _write_secret(self.cred_path, data)
        return data

    async def fetch(self) -> VehicleState:
        import aiohttp
        from renault_api.exceptions import NotAuthenticatedException
        from renault_api.gigya.exceptions import GigyaException

        cred = self._load()
        try:
            async with aiohttp.ClientSession() as ws:
                vehicle, client = await self._vehicle(ws, cred, with_client=True)
                b = await vehicle.get_battery_status()
                st = VehicleState(
                    ts=_now(), soc=b.batteryLevel, autonomy_km=b.batteryAutonomy,
                    available_kwh=b.batteryAvailableEnergy, plug=b.plugStatus, charge_state=b.chargingStatus,
                    power_kw=b.chargingInstantaneousPower, battery_temp=b.batteryTemperature, data_ts=b.timestamp,
                    charge_remaining_min=b.chargingRemainingTime,
                )
                # Selon les modèles, la puissance instantanée est en W ou en kW.
                if st.power_kw and st.power_kw > 400:
                    st.power_kw = st.power_kw / 1000
                for name, fn in (("cockpit", vehicle.get_cockpit), ("location", vehicle.get_location),
                                 ("hvac", vehicle.get_hvac_status)):
                    try:
                        try:
                            d = await fn()
                        except Exception:  # noqa: BLE001  (échecs passagers vus le 6/12/2026 : un second essai)
                            await asyncio.sleep(1.5)
                            d = await fn()
                        if name == "cockpit":
                            st.mileage_km = d.totalMileage
                        elif name == "location":
                            st.lat, st.lon, st.gps_ts = d.gpsLatitude, d.gpsLongitude, d.lastUpdateTime
                        else:
                            st.outside_temp, st.inside_temp = d.externalTemperature, d.internalTemperature
                            st.hvac_status = d.hvacStatus
                            st.hvac_ts = getattr(d, "lastUpdateTime", None)
                    except Exception as e:  # noqa: BLE001
                        log.info("%s indisponible : %s", name, safe(e))
                # Le jeton peut avoir été renouvelé
                new_token = client.session.login_token
                if new_token and new_token != cred["login_token"]:
                    cred["login_token"] = new_token
                    _write_secret(self.cred_path, cred)
        except (NotAuthenticatedException, GigyaException) as e:
            raise VehicleAuthError(f"My Renault refuse le jeton ({safe(e)}) : relance "
                                   f"{commande('renault-login')}") from e
        return st

    async def _vehicle(self, ws, cred: dict | None = None, with_client: bool = False):
        from renault_api.renault_client import RenaultClient
        cred = cred or self._load()
        client = RenaultClient(websession=ws, locale=cred.get("locale", self.locale))
        client.session.set_login_token(cred["login_token"])
        if cred.get("device_ids"):
            client.session.set_device_ids(cred["device_ids"])
        account = await client.get_api_account(cred["account_id"])
        vehicle = await account.get_api_vehicle(cred["vin"])
        return (vehicle, client) if with_client else vehicle

    async def details(self) -> dict:
        """Fiche du véhicule chez Renault : plaque, numéro de série, modèle, dates, et les rendus officiels de la
        voiture exacte (configuration, peinture, jantes), plusieurs angles (vérifié le 7/12/2026)."""
        import aiohttp
        async with aiohttp.ClientSession() as ws:
            v = await self._vehicle(ws)
            raw = (await v.get_details()).raw_data
        views = {}
        for a in raw.get("assets") or []:
            for r in a.get("renditions") or []:
                if r.get("resolutionType") == "ONE_MYRENAULT_LARGE" and r.get("url"):
                    url = r["url"]
                    for key, mark in (("droite", "EXT_RIGHT_SI"), ("gauche", "EXT_LEFT_SI"), ("avant", "EXT_34_AV"),
                                      ("dessus", "EXT_LEFT_TO"), ("trois_quarts", "EXT_34_DESSUS")):
                        if mark in url and key not in views:
                            views[key] = url
        return {"vin": raw.get("vin"), "plate": raw.get("registrationNumber"),
                "model": (raw.get("model") or {}).get("label"), "model_code": (raw.get("model") or {}).get("code"),
                "delivery_date": raw.get("deliveryDate"), "first_registration": raw.get("firstRegistrationDate"),
                "manufacturing_date": raw.get("manufacturingDate"), "years_of_maintenance": raw.get("yearsOfMaintenance"),
                "images": views}

    async def charges(self, days: int = 180) -> list[dict]:
        """Historique des charges vu par la voiture (6 mois glissants chez Renault, vérifié le 6/12/2026)."""
        import aiohttp
        out: list[dict] = []
        end = datetime.now(timezone.utc)
        async with aiohttp.ClientSession() as ws:
            v = await self._vehicle(ws)
            while days > 0:
                span = min(90, days)
                start = end - timedelta(days=span)
                try:
                    r = await v.get_charges(start, end)
                    out += (r.raw_data.get("charges") or [])
                except Exception as e:  # noqa: BLE001  (« No charge history » au-delà de 6 mois)
                    log.debug("historique des charges %s : %s", start.date(), safe(e))
                    break
                end, days = start, days - span
        return out

    def endpoint_status(self, endpoint: str) -> str:
        """« ok » (documenté pour ce modèle), « refusé » (l'API le refuse) ou « non documenté ».

        Lu dans la table de renault-api, sans réseau. « non documenté » : la bibliothèque tenterait
        l'appel générique, qui peut marcher ou non (le Scénic et `actions/hvac-stop` avec renault-api 0.6.3 ;
        « ok » depuis 0.6.4, lu le 16/12/2026).
        """
        code = self.model_code()
        if not code:
            return "non documenté"
        return _endpoint_status(code, endpoint)

    async def get_limit(self) -> int | None:
        import aiohttp
        async with aiohttp.ClientSession() as ws:
            v = await self._vehicle(ws)
            return (await v.get_battery_soc()).socTarget

    async def set_limit(self, target: float) -> int:
        """Règle la limite de charge de la voiture (55 à 100 %, par pas de 5). Garde le minimum actuel."""
        import aiohttp
        t = int(min(100, max(55, math.ceil(target / 5.0) * 5)))
        async with aiohttp.ClientSession() as ws:
            v = await self._vehicle(ws)
            try:
                soc_min = (await v.get_battery_soc()).socMin or 15
            except Exception:  # noqa: BLE001
                soc_min = 15
            await v.set_battery_soc(min=int(soc_min), target=t)
        return t


    async def hvac_start(self, temperature: float = 21.0) -> None:
        """Lance la clim (chauffe ou refroidit l'habitacle jusqu'à `temperature`). Durée avant arrêt seul : non mesurée."""
        import aiohttp
        async with aiohttp.ClientSession() as ws:
            v = await self._vehicle(ws)
            await v.set_ac_start(temperature=temperature)

    async def hvac_stop(self) -> None:
        import aiohttp
        async with aiohttp.ClientSession() as ws:
            v = await self._vehicle(ws)
            await v.set_ac_stop()

    async def lights(self) -> None:
        """Fait clignoter les feux, pour retrouver la voiture (Renault « lights-start »)."""
        import aiohttp
        async with aiohttp.ClientSession() as ws:
            v = await self._vehicle(ws)
            await v.start_lights()

    async def horn(self) -> None:
        """Klaxonne, pour retrouver la voiture (Renault « horn-start »)."""
        import aiohttp
        async with aiohttp.ClientSession() as ws:
            v = await self._vehicle(ws)
            await v.start_horn()


def pick_vehicle(cars: list[dict], vin: str | None = None, previous_vin: str | None = None,
                 known_models=None, choose=None) -> dict:
    """La voiture à suivre parmi celles du compte My Renault (revue d'usage du 16/12/2026 : la première était prise
    sans demander, une thermique faisait échouer chaque relevé).

    `vin` (vehicle.renault.vin) s'impose ; sinon celle de la connexion précédente si elle y est encore ; sinon, s'il
    y en a plusieurs, `choose(liste)` la désigne. La liste met en tête les voitures dont le modèle a un profil
    (`known`), dans l'ordre du compte. Sans `choose`, la première de la liste.
    """
    seen, out = set(), []
    for c in cars:
        if c.get("vin") and c["vin"] not in seen:
            seen.add(c["vin"])
            out.append(c)
    known = {str(m).upper() for m in (known_models or ())}
    for c in out:
        c["known"] = bool(c.get("model_code")) and str(c["model_code"]).upper() in known
    if vin:
        hit = next((c for c in out if c["vin"] == vin), None)
        if hit is None:
            raise RuntimeError(f"Aucune voiture de numéro {vin[:6]}… sur ce compte My Renault (vehicle.renault.vin).")
        return hit
    if not out:
        raise RuntimeError("Aucun véhicule trouvé sur ce compte My Renault.")
    out.sort(key=lambda c: not c["known"])   # tri stable : l'ordre du compte est gardé à l'intérieur
    if previous_vin:
        hit = next((c for c in out if c["vin"] == previous_vin), None)
        if hit is not None:
            return hit   # reconnexion : la même voiture qu'avant, sans redemander
    if len(out) == 1 or choose is None:
        return out[0]
    pick = choose(out)
    if pick not in out:
        raise RuntimeError("voiture choisie inconnue")
    return pick


class ManualProvider:
    supports_limit = False
    supports_hvac = False
    supports_horn = False

    def __init__(self, con):
        self.con = con

    async def fetch(self) -> VehicleState | None:
        return latest_state(self.con)


# --------------------------------------------------------------------------
# Historique
# --------------------------------------------------------------------------


def store_state(con, st: VehicleState) -> None:
    d = asdict(st)
    con.execute(f"INSERT OR REPLACE INTO vehicle_state({', '.join(d)}) VALUES({', '.join('?' * len(d))})",
                tuple(d.values()))
    con.commit()


def latest_state(con) -> VehicleState | None:
    r = con.execute("SELECT * FROM vehicle_state ORDER BY ts DESC LIMIT 1").fetchone()
    return VehicleState(**dict(r)) if r else None


def history(con, hours: float = 48) -> list[VehicleState]:
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    return [VehicleState(**dict(r)) for r in
            con.execute("SELECT * FROM vehicle_state WHERE ts >= ? ORDER BY ts", (since,))]


def observed_consumption(con, usable_kwh: float, days: int = 60, min_km: float = 150) -> float | None:
    """Conso réelle (kWh/100 km) sur les trajets enregistrés, hors charge."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = con.execute("SELECT soc, mileage_km, plug FROM vehicle_state WHERE ts >= ? AND soc IS NOT NULL "
                       "AND mileage_km IS NOT NULL ORDER BY ts", (since,)).fetchall()
    km = kwh = 0.0
    for a, b in zip(rows, rows[1:]):
        dkm = b["mileage_km"] - a["mileage_km"]
        dsoc = a["soc"] - b["soc"]
        if dkm > 0.5 and dsoc > 0 and not b["plug"] and dkm < 600:
            km += dkm
            kwh += dsoc / 100 * usable_kwh
    if km < min_km:
        return None
    return kwh / km * 100


def detect_stall(states: list[VehicleState], min_minutes: float = 20, max_kw: float = 1.0) -> bool:
    """Charge bloquée : branchée, censée charger, mais ~0 kW et % qui ne monte pas.

    Seuls comptent les relevés où la voiture a vraiment envoyé une nouvelle donnée (`data_ts` qui
    change) : l'API renvoie le dernier état connu, et dix relevés identiques d'une voiture endormie
    ne prouvent pas qu'une charge est bloquée.
    """
    if len(states) < 2:
        return False
    last = states[-1]
    if not last.plugged or not last.charging:
        return False

    def when(s: VehicleState) -> datetime:
        for v in (s.data_ts, s.ts):
            try:
                d = datetime.fromisoformat((v or "").replace("Z", "+00:00"))
                return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
        return datetime.fromisoformat(s.ts)

    fresh: dict[str, VehicleState] = {}
    for s in states:
        fresh.setdefault(s.data_ts or s.ts, s)
    seq = sorted(fresh.values(), key=when)
    t_last = when(seq[-1])
    window = [s for s in seq if (t_last - when(s)).total_seconds() <= min_minutes * 90 and s.plugged and s.charging]
    if len(window) < 2:
        return False
    span = (t_last - when(window[0])).total_seconds() / 60
    if span < min_minutes:
        return False
    # Puissance vide sur le Scénic débranché (6/12/2026, à revérifier en charge) : sans elle, seul « charge en cours »
    # (1.0) avec un % immobile compte ; « en attente de courant » (0.3) peut être une charge programmée.
    low_power = all((s.power_kw <= max_kw) if s.power_kw is not None else s.charge_state == 1.0 for s in window)
    soc_flat = (window[-1].soc or 0) - (window[0].soc or 0) < 1
    return low_power and soc_flat
