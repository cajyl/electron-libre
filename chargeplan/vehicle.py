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
import contextlib
import functools
import json
import logging
import math
import os
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .security import safe

log = logging.getLogger(__name__)

# Seul 1,0 veut dire que le courant passe. 0,3 (WAITING_FOR_CURRENT_CHARGE) était compté avec : le 22/12/2026, branchée sur
# une borne qui ne donnait rien, la voiture était annoncée « en charge » partout.
CHARGING_STATES = {1.0}  # CHARGE_IN_PROGRESS
PLANNED = 0.1            # WAITING_FOR_A_PLANNED_CHARGE : charge programmée, la voiture attend son heure
WAITING_STATES = {0.0, 0.3, 0.4}  # branchée sans courant : badge pas pris, borne muette, câble mal enclenché
CHARGE_ENDED = 0.2  # ChargeState.CHARGE_ENDED (voir renault_api.kamereon.enums)


# les bornes bidirectionnelles (V2G) ont leurs propres états : ramenés à ceux que tout le reste connaît
V2G = {-1.6: 1.0, -1.3: 0.3}   # V2G_CHARGING_NORMAL, V2G_CHARGING_WAITING


def _battery(b) -> "VehicleState":
    """L'état de la batterie rendu par Renault (`battery-status`)."""
    st = VehicleState(
        ts=_now(), soc=b.batteryLevel, autonomy_km=b.batteryAutonomy, available_kwh=b.batteryAvailableEnergy,
        plug=b.plugStatus, charge_state=V2G.get(b.chargingStatus, b.chargingStatus), power_kw=b.chargingInstantaneousPower,
        battery_temp=b.batteryTemperature, data_ts=b.timestamp, charge_remaining_min=b.chargingRemainingTime)
    if st.power_kw and st.power_kw > 400:   # selon les modèles, la puissance instantanée est en W ou en kW
        st.power_kw = st.power_kw / 1000
    return st


BATTERY_FIELDS = ("soc", "autonomy_km", "available_kwh", "plug", "charge_state", "power_kw", "battery_temp", "data_ts",
                  "charge_remaining_min")


BY_HAND = "main"   # le % écrit par toi quand Renault se tait : ni un trajet, ni un séjour, ni une charge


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
    source: str | None = None  # None : cloud du constructeur ; « voiture », « telephone » : une appli (API v1) ; BY_HAND

    @property
    def plugged(self) -> bool:
        return self.plug == 1

    @property
    def charging(self) -> bool:
        return self.charge_state in CHARGING_STATES

    @property
    def waiting(self) -> bool:
        """Branchée, mais aucun courant (l'état inconnu, lui, ne dit rien)."""
        return self.plugged and self.charge_state in WAITING_STATES


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def commande(args: str) -> str:
    """Une commande du serveur écrite pour les deux installations, paquet Python et Docker (revue d'usage du
    16/12/2026 : l'utilisateur de Docker devait deviner le préfixe)."""
    return f"`chargeplan {args}` (avec Docker : `docker compose exec chargeplan chargeplan {args}`)"


class VehicleAuthError(RuntimeError):
    """Jeton My Renault expiré ou refusé : il faut relancer `chargeplan renault-login`."""


class VehicleDown(RuntimeError):
    """Le service de connexion de Renault est en panne ou freine : rien à refaire de ton côté, ça passera."""


class VehicleNotLinked(RuntimeError):
    """Compte du constructeur pas encore relié (pas de `data/renault.json`) : un état d'attente, pas une panne.
    Rien à compter ni à notifier ; `Service.health()` le dit dans les applis (revue d'usage du 16/12/2026)."""


TIMEOUT_S = 20   # une réponse de Renault prend une à trois secondes ; sans borne, aiohttp attend cinq minutes


def passing_error(e: BaseException) -> bool:
    """Une panne d'un instant (réseau, serveur de Renault, quota), à réessayer, plutôt qu'un refus de la voiture."""
    import aiohttp
    from renault_api.kamereon import exceptions as k
    if isinstance(e, aiohttp.ClientResponseError):
        return e.status >= 500 or e.status in (408, 429)
    if isinstance(e, k.KamereonResponseException):
        return (e.error_code == "Invalid JSON"   # une page d'erreur à la place de la réponse
                or isinstance(e, (k.InvalidUpstreamException, k.FailedForwardException, k.QuotaLimitException, k.UnauthorizedException)))
    return isinstance(e, (VehicleDown, aiohttp.ClientError, asyncio.TimeoutError, OSError))


def explain(e: BaseException) -> str:
    """Ce qui s'est passé, en français et sans le texte brut de l'erreur : il cite l'adresse appelée, avec le compte Renault et
    le numéro de série de la voiture (revue du 23/12/2026)."""
    if isinstance(e, VehicleAuthError):
        return "Renault demande de te reconnecter."
    if isinstance(e, (ValueError, VehicleNotLinked)):
        return safe(e)   # une phrase écrite par nous
    if type(e).__name__ == "QuotaLimitException" or "quota" in str(e).lower():
        return "Renault limite les demandes en ce moment."
    if type(e).__name__ == "InsufficientBatteryLevelException":
        return "La batterie est trop basse pour cette commande."
    if type(e).__name__ == "PrivacyModeOnException":
        return "La voiture est en mode privé : elle n'accepte rien à distance."
    return "Renault ne répond pas pour l'instant." if passing_error(e) else "Renault a renvoyé une erreur."


@dataclass
class _Kept:
    """Ce qui resservira d'une question à l'autre : l'accès de Renault, valable un quart d'heure, et la fiche de la voiture.
    Redemandés à chaque fois, ils triplaient le nombre de demandes (revue du 23/12/2026)."""
    login: str
    store: object
    details: object = None


_KEPT: dict[tuple[str, str], _Kept] = {}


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
        self.slowed = False   # Renault a refusé une demande secondaire pour quota pendant le dernier relevé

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

    def relink(self) -> str:
        """La commande qui reconnecte ce compte (celle de la voiture qui porte la connexion)."""
        folder = self._account_path().parent
        car = f" --voiture {folder.name}" if folder.parent.name == "voitures" else ""
        return commande("renault-login" + car)

    def linked(self) -> bool:
        return self.cred_path.exists()

    def borrowed(self) -> bool:
        """Une voiture de plus sur un compte déjà relié : elle se sert de la connexion de l'autre."""
        return self._account_path() != self.cred_path

    def _account_path(self) -> Path:
        """Le fichier qui porte la connexion au compte : une seule par compte, son jeton change de temps en temps."""
        try:
            other = json.loads(self.cred_path.read_text()).get("account_file")
        except (OSError, ValueError):
            other = None
        return (self.cred_path.parent / other).resolve() if other else self.cred_path

    def _load(self) -> dict:
        path = self._account_path()
        if not self.cred_path.exists() or not path.exists():
            raise VehicleNotLinked(f"Compte Renault pas encore relié : lance {self.relink()}.")
        mine = json.loads(self.cred_path.read_text())
        return mine if path == self.cred_path else {**json.loads(path.read_text()), **mine}

    def credentials(self) -> dict:
        return self._load()

    def _save_token(self, token: str) -> None:
        path = self._account_path()
        _write_secret(path, {**json.loads(path.read_text()), "login_token": token})

    async def account_cars(self) -> list[dict]:
        """Toutes les voitures du compte relié (sans nouvelle connexion)."""
        import aiohttp
        from renault_api.renault_client import RenaultClient
        cred = self._load()
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as ws:
            client = RenaultClient(websession=ws, locale=cred.get("locale", self.locale))
            client.session.set_login_token(cred["login_token"])
            if cred.get("device_ids"):
                client.session.set_device_ids(cred["device_ids"])
            return await _cars_of(client)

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
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as ws:
            client = RenaultClient(websession=ws, locale=self.locale)
            if previous.get("device_ids"):
                client.session.set_device_ids(previous["device_ids"])
            try:
                await client.session.login(email, password)
            except PendingTwoFactorAuthenticationException:
                if ask_code is None:
                    raise RuntimeError("My Renault demande un code reçu par e-mail : lance la connexion "
                                       f"dans un terminal, {self.relink()}.") from None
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
            chosen = pick_vehicle(await _cars_of(client), self.vin, previous.get("vin"), known_models, choose_vehicle)
        data = {"login_token": token, "account_id": chosen["account_id"], "vin": chosen["vin"],
                "model": chosen["model"], "model_code": chosen["model_code"], "locale": self.locale,
                "device_ids": device_ids, "login_ts": _now()}
        _write_secret(self.cred_path, data)
        return data

    async def fetch(self) -> VehicleState:
        async with self._car() as vehicle:
            st = _battery(await vehicle.get_battery_status())
            for name, fn in (("cockpit", vehicle.get_cockpit), ("location", vehicle.get_location),
                             ("hvac", vehicle.get_hvac_status)):
                try:
                    try:
                        d = await fn()
                    except Exception as e:  # noqa: BLE001  (échecs passagers vus le 6/12/2026 : un second essai)
                        if type(e).__name__ == "QuotaLimitException":
                            self.slowed = True   # Renault freine : on garde la batterie, et on n'insiste pas
                            break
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
        return st

    async def peek(self) -> VehicleState:
        """La petite question : la batterie seule (%, branchée, état de charge), une demande au lieu de quatre."""
        async with self._car() as vehicle:
            return _battery(await vehicle.get_battery_status())

    @contextlib.asynccontextmanager
    async def _car(self):
        """La voiture chez Renault, prête à répondre. L'accès et la fiche resservent d'un appel à l'autre ; chaque demande est
        bornée dans le temps ; une erreur de connexion sort triée (`_login_error`)."""
        import aiohttp
        from renault_api.credential_store import CredentialStore
        from renault_api.exceptions import NotAuthenticatedException
        from renault_api.gigya.exceptions import GigyaException
        from renault_api.kamereon.exceptions import UnauthorizedException
        from renault_api.renault_client import RenaultClient
        from renault_api.renault_vehicle import RenaultVehicle
        cred = self._load()
        spot = (str(self._account_path()), cred["vin"])
        kept = _KEPT.get(spot)
        fresh = kept is None or kept.login != cred["login_token"]
        if fresh:
            kept = _KEPT[spot] = _Kept(cred["login_token"], CredentialStore())
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as ws:
            client = RenaultClient(websession=ws, locale=cred.get("locale", self.locale), credential_store=kept.store)
            if fresh:
                client.session.set_login_token(cred["login_token"])   # efface l'accès gardé : seulement s'il a changé
                if cred.get("device_ids"):
                    client.session.set_device_ids(cred["device_ids"])
            vehicle = RenaultVehicle(cred["account_id"], cred["vin"], session=client.session, vehicle_details=kept.details)
            try:
                yield vehicle
            except (NotAuthenticatedException, GigyaException) as e:
                _KEPT.pop(spot, None)
                raise self._login_error(e) from e
            except UnauthorizedException:
                _KEPT.pop(spot, None)   # accès révoqué avant l'heure : l'essai suivant en redemande un
                raise
            kept.details = vehicle._vehicle_details
            token = client.session.login_token   # peut avoir été renouvelé
            if token and token != cred["login_token"]:
                kept.login = token
                self._save_token(token)

    def _login_error(self, e: Exception) -> Exception:
        """Ce que dit vraiment une erreur du service de connexion (Gigya). renault-api les annonce toutes comme « connexion
        expirée » : une panne de Renault faisait demander une reconnexion pour rien (revue du 23/12/2026)."""
        code = getattr(e, "error_code", None) or getattr(e.__cause__, "error_code", None)
        if code == 403048:
            return VehicleDown("quota de demandes atteint au service de connexion de Renault")
        if code is not None and code not in (403005, 403013):
            return VehicleDown(f"service de connexion de Renault en panne (erreur {code})")
        return VehicleAuthError(f"My Renault refuse le jeton ({safe(e)}) : relance {self.relink()}")

    async def details(self) -> dict:
        """Fiche du véhicule chez Renault : plaque, numéro de série, modèle, dates, et les rendus officiels de la
        voiture exacte (configuration, peinture, jantes), plusieurs angles (vérifié le 7/12/2026)."""
        async with self._car() as v:
            v._vehicle_details = None   # la vraie fiche, pas celle gardée pour connaître le modèle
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
        out: list[dict] = []
        end = datetime.now(timezone.utc)
        async with self._car() as v:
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
        async with self._car() as v:
            return (await v.get_battery_soc()).socTarget

    async def set_limit(self, target: float) -> int:
        """Règle la limite de charge de la voiture (55 à 100 %, par pas de 5). Garde le minimum actuel."""
        t = int(min(100, max(55, math.ceil(target / 5.0) * 5)))
        async with self._car() as v:
            try:
                soc_min = (await v.get_battery_soc()).socMin or 15
            except Exception:  # noqa: BLE001
                soc_min = 15
            await v.set_battery_soc(min=int(soc_min), target=t)
        return t

    async def hvac_start(self, temperature: float = 21.0) -> None:
        """Lance la clim (chauffe ou refroidit l'habitacle jusqu'à `temperature`). Durée avant arrêt seul : non mesurée."""
        async with self._car() as v:
            await v.set_ac_start(temperature=temperature)

    async def hvac_stop(self) -> None:
        async with self._car() as v:
            await v.set_ac_stop()

    async def lights(self) -> None:
        """Fait clignoter les feux, pour retrouver la voiture (Renault « lights-start »)."""
        async with self._car() as v:
            await v.start_lights()

    async def horn(self) -> None:
        """Klaxonne, pour retrouver la voiture (Renault « horn-start »)."""
        async with self._car() as v:
            await v.start_horn()


async def _cars_of(client) -> list[dict]:
    cars = []
    for acc in await client.get_api_accounts():
        for link in (await acc.get_vehicles()).vehicleLinks or []:
            det = link.vehicleDetails
            cars.append({"account_id": acc.account_id, "vin": link.vin, "model": det.get_model_label() if det else None,
                         "model_code": det.get_model_code() if det else None})
    return cars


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


_FIELDS = {f.name for f in fields(VehicleState)}


def state_of(row) -> VehicleState:
    """Un relevé lu dans la base : une colonne qu'une version plus récente aurait ajoutée est ignorée (retour en arrière)."""
    return VehicleState(**{k: row[k] for k in row.keys() if k in _FIELDS})


def latest_state(con) -> VehicleState | None:
    r = con.execute("SELECT * FROM vehicle_state ORDER BY ts DESC LIMIT 1").fetchone()
    return state_of(r) if r else None


def history(con, hours: float = 48, now: datetime | None = None) -> list[VehicleState]:
    since = ((now or datetime.now(timezone.utc)).astimezone(timezone.utc) - timedelta(hours=hours)).isoformat()
    return [state_of(r) for r in
            con.execute("SELECT * FROM vehicle_state WHERE ts >= ? ORDER BY ts", (since,))]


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
