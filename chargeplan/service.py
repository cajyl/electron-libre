"""Assemblage : config + base + profil + services externes. Utilisé par la CLI, l'API et les tâches."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time as _time
import logging
import re
from contextvars import ContextVar
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from zoneinfo import ZoneInfo

from . import (agenda, chain, comfort, db, favorites, fuel, geo, insights, irve, money, monthly, notify, observatory, patterns, programs, security,
               session, stats, weekly)
from .pricing import load_network_rules
from .optimize import Need
from .chargers import ChargeRequest, haversine_km, near, price_window
from .config import Config
from .energy import JOURS, heure, quand
from .planner import Place, plan_trip
from .vehicle import (BY_HAND, ManualProvider, RenaultProvider, VehicleAuthError, VehicleNotLinked, VehicleState, explain,
                      BATTERY_FIELDS, commande, detect_stall, history, latest_state, store_state)

log = logging.getLogger(__name__)

# énergie au compteur de la borne pour 1 kWh de l'historique Renault (factures des 5, 7 et 22/12/2026)
GRID_PER_RENAULT_KWH_DC = 35.233 / 36.65
GRID_PER_RENAULT_KWH_AC = (60.4 + 39.72) / (55.1 + 37.6)

STATIC_RETRY_MIN = 10   # base des bornes vide (premier import raté) : nouvel essai toutes les 10 min, pas à 4 h


def km_text(km: float, round_trip: bool = False) -> str:
    """Les kilomètres à rouler : « 140 km », ou « 280 km aller-retour » (la distance d'un plan est celle d'un aller)."""
    return f"{km * 2:.0f} km aller-retour" if round_trip else f"{km:.0f} km"


def same_name(a: str | None, b: str | None) -> bool:
    """« Chalet » et « Week-end au chalet » : des mots entiers, jamais un titre vide ou d'une lettre."""
    x, y = (" ".join(re.findall(r"\w+", patterns.norm(s or ""))) for s in (a, b))
    return min(len(x), len(y)) >= 3 and (f" {x} " in f" {y} " or f" {y} " in f" {x} ")


def calendar_copy(cal: list[dict], noted) -> dict | None:
    """L'événement du calendrier qui porte ce trajet noté : sa copie, où qu'elle ait été déplacée, ou le même nom vers la même heure."""
    dep = datetime.fromisoformat(noted["depart_ts"])
    return next((c for c in cal if c.get("noted_id") == noted["id"]
                 or (abs((datetime.fromisoformat(c["depart"]) - dep).total_seconds()) < 3 * 3600
                     and (same_name(c["title"], noted["title"]) or same_name(c.get("where"), noted["title"])))), None)


ACT = {"charge_before", "charge_home", "stop", "arret"}   # les verdicts qui te demandent quelque chose


def _until_seven(now: datetime) -> float:
    at = now.replace(hour=7, minute=0, second=0, microsecond=0)
    return ((at if at > now else at + timedelta(days=1)) - now).total_seconds() / 3600


def trip_stage(hours: float) -> str:
    """L'étape d'une alerte de trajet : une seule par étape et par verdict."""
    return "J-1" if hours > 12 else "H-12" if hours > 3 else "H-3"


QUIET = "nuit"   # l'étape d'un message de nuit, sans bruit : le jour venu, il ne dispense pas de sonner


def trip_alert_key(trip: dict, plan, stage: str) -> str:
    return f"trip:{trip['id']}:{plan.verdict}:{stage}"


def _duree(minutes: float) -> str:
    """« 45 min », « 3 h », « 2 jours » : une durée lisible d'un coup d'œil."""
    m = max(0, round(minutes))
    if m < 60:
        return f"{m} min"
    h = m / 60
    return f"{h:.0f} h" if h < 48 else f"{h / 24:.0f} jours"


_COARSE: ContextVar[bool] = ContextVar("lieux_arrondis", default=False)


@contextlib.contextmanager
def coarsely():
    """Le temps d'un calcul dont le résultat part chez une IA, tous les lieux sont au kilomètre près (geo.coarse) : distance,
    durée, énergie et arrêts en sortent arrondis d'eux-mêmes. Arrondir chaque résultat laissait le point se recalculer en
    essayant des destinations choisies (second contrôle de sécurité du 23/12/2026). Le titre d'un trajet noté par une IA y
    porte sa marque (`from_ai`), que `assistant._no_home` lit puis retire."""
    token = _COARSE.set(True)
    try:
        yield
    finally:
        _COARSE.reset(token)


def is_coarse() -> bool:
    """À mettre dans la clé de tout ce qu'on garde en mémoire : ce qui est calculé pour une IA ne sert jamais aux applis."""
    return _COARSE.get()


_NO_CHARGE: ContextVar[bool] = ContextVar("sans_la_charge_en_cours", default=False)


@contextlib.contextmanager
def leaving_charge_out():
    """Le temps de refaire le conseil d'une charge pour une IA (`session.advice_of`) : ce que demandent les trajets ne dépend
    pas de la charge en cours, elle n'y entre pas."""
    token = _NO_CHARGE.set(True)
    try:
        yield
    finally:
        _NO_CHARGE.reset(token)


def no_charge() -> bool:
    return _NO_CHARGE.get()


AI_OPEN, AI_CLOSE = "\ue000", "\ue001"   # deux caractères sans dessin, jamais envoyés


def from_ai(text: str | None) -> str | None:
    """Un texte écrit par une IA, marqué pour lui être rendu tel quel. Y cacher l'adresse de la maison lui dirait qu'elle est
    tombée dessus : elle essaierait les numéros de la rue (contrôle de sécurité du 28/12/2026)."""
    return AI_OPEN + text.replace(AI_OPEN, "").replace(AI_CLOSE, "") + AI_CLOSE if text else text


def _rough(p: Place | None) -> Place | None:
    if p is None or not _COARSE.get():
        return p
    lat, lon = geo.coarse(p.lat, p.lon)
    return replace(p, lat=lat, lon=lon)


class Service:
    def __init__(self, cfg: Config, main: "Service | None" = None):
        """`main` : la première voiture du serveur, pour une voiture de plus (voir garage.py)."""
        self.cfg = cfg
        self.root = main or self       # ce qui n'existe qu'une fois : bornes, appareils, clés d'Apple, prix hors taxe
        self.car_id, self.garage = 1, None
        self.con = db.connect(cfg.db_path, main.cfg.db_path if main else None)
        if main is None:
            money.configure(ht=insights.get_prefs(self.con)["prices_ht"], rate=cfg["prices"]["vat_rate"])
        self.profile = self.resolve_profile()
        self.rules = self.load_rules()
        self.tz = ZoneInfo(cfg["timezone"])
        s = cfg["services"]
        self.route_fn = geo.remember(partial(geo.route, osrm_url=s["osrm_url"]), keep=lambda r: not r.approximate)
        self.temp_fn = geo.remember(lambda lat, lon, when: geo.temperature(lat, lon, when, s["open_meteo_url"]), ttl_s=1800)
        self.weather_fn = lambda lat, lon: geo.weather_now(lat, lon, s["open_meteo_url"])
        self.geocode_fn = geo.remember(partial(geo.geocode, endpoints=s.get("geocoders")))
        self.pending_limit: float | None = None
        self.agenda_read = True   # le calendrier a-t-il pu être lu la dernière fois ? (voir _upcoming_trip_list)
        self._watched: tuple[str | None, float] = (None, 0.0)   # état de la charge au dernier passage de la veille
        self._charger_lock = asyncio.Lock()
        self.fresh_task, self.fresh_failed = None, float("-inf")   # `favorites.freshen`
        self.cooldown = security.Cooldown(20)  # commandes de la voiture : une même commande au plus toutes les 20 s
        self.calibration = None
        self._home: tuple[str, Place | None] | None = None
        self._home_miss: tuple[str, float] | None = None   # adresse introuvable : pas de nouvel essai avant 5 min
        if main is None:   # à plusieurs, le garage les règle sur la voiture dont on parle
            from . import push
            notify.set_policy(self.notif_allowed)  # tes réglages : familles de notifications coupées ou non
            notify.set_apple(lambda *a: push.alert(self, *a), lambda: bool(push.alert_devices(self)))
        else:
            self.route_fn, self.temp_fn, self.weather_fn, self.geocode_fn = (main.route_fn, main.temp_fn, main.weather_fn,
                                                                             main.geocode_fn)
        try:
            self.apply_calibration()
        except Exception:  # noqa: BLE001
            log.exception("calibration")

    def set_prices_ht(self, on: bool) -> None:
        """Prix hors taxe ou TTC, pour toutes les applis et tous les messages ; la charge en cours se réécrit aussitôt."""
        from . import session
        insights.set_prefs(self.root.con, prices_ht=on)
        for s in self.all_cars():
            session.readvise(s)

    def all_cars(self) -> list["Service"]:
        return list(self.garage.cars.values()) if self.garage else [self]

    def car_name(self) -> str:
        """Le petit nom, sinon le modèle sans la marque ni la batterie (« Scénic E-Tech »)."""
        from .garage import model_name
        return insights.get_prefs(self.con)["nickname"] or model_name(self.profile.name)

    # ---- tarifs perso (formulaire de la carte) + fichiers ---------------------
    def notif_allowed(self, kind: str) -> bool:
        from . import push
        # l'alarme demandée passe avant une famille coupée : sinon elle se tairait sans rien dire
        return insights.notif_prefs(self.con).get(kind, True) or (kind in push.RING_KINDS and push.evening_alarm_on(self))

    def load_rules(self):
        mine = []
        for r in self.con.execute("SELECT id_station, rule FROM my_tariff"):
            item = json.loads(r["rule"])
            item["match"] = {"id_station": "^" + re.escape(r["id_station"]) + "$"}
            item["personal"] = True
            mine.append(item)
        return load_network_rules({"networks": mine}) + self.cfg.network_rules()

    def save_my_tariff(self, id_station: str, rule: dict) -> None:
        self.con.execute("INSERT INTO my_tariff(id_station, rule, updated_ts) VALUES(?,?,?) ON CONFLICT(id_station) "
                         "DO UPDATE SET rule=excluded.rule, updated_ts=excluded.updated_ts",
                         (id_station, json.dumps(rule, ensure_ascii=False),
                          datetime.now(timezone.utc).isoformat(timespec="seconds")))
        self.con.commit()
        self.reload_rules()

    def reload_rules(self) -> None:
        for s in self.all_cars():
            s.rules = s.load_rules()

    # ---- conso réelle ---------------------------------------------------------
    def apply_calibration(self):
        stats.extract_drives(self.con, self.profile.usable_kwh, None)
        cal = stats.calibrate(self.con, highway_factor=self.profile.consumption.highway_factor)
        self.calibration = cal
        if cal.usable:
            c = self.profile.consumption
            c.reference_kwh_100 = cal.base_kwh_100
            if cal.cold_per_deg is not None:
                c.cold_penalty_per_deg = cal.cold_per_deg
            if cal.hot_per_deg is not None:
                c.hot_penalty_per_deg = cal.hot_per_deg
            c.calibrated = cal.note
        return cal

    def daily_tick(self):
        if self.root is self:
            observatory.prune(self.con, datetime.now(timezone.utc))
        limit = f"{datetime.now(self.tz) - timedelta(days=2):%Y%m%d}"   # la météo gardée porte son heure dans son nom
        old = [(k,) for k, in self.con.execute("SELECT key FROM meta WHERE key LIKE 'meteo%'") if k.rpartition(":")[2][:8] < limit]
        self.con.executemany("DELETE FROM meta WHERE key=?", old)
        self.con.commit()
        stats.extract_drives(self.con, self.profile.usable_kwh, self.temp_fn, self.route_fn)
        if self.root is self:
            fuel.refresh(self)
        return self.apply_calibration().note

    def comfort_tick(self):
        return comfort.plan_comfort(self)

    async def actions_tick(self):
        return await comfort.run_due(self)

    def backup_tick(self):
        from . import backup
        return backup.tick(self)

    def monthly_tick(self):
        return monthly.maybe_send(self)

    # ---- voiture ------------------------------------------------------------
    def resolve_profile(self):
        """Le profil de la voiture : celui de la config, ou (profil auto) celui du modèle et de la batterie mesurée."""
        from . import profiles
        v = self.cfg["vehicle"]
        over = {"ac_effective_kw": v.get("ac_effective_kw")}
        if not self.cfg.auto_profile:
            return self.cfg.profile()
        prov = self.provider()
        code = prov.model_code() if hasattr(prov, "model_code") else None
        cap = profiles.capacity_from_charges(self.con.execute(
            "SELECT soc_start, soc_end, kwh FROM charge_history").fetchall())
        cat = profiles.catalog(self.cfg.profiles_dir)
        pick = profiles.choose(cat, code, cap)
        if not pick:
            pick = next((p for p in cat if p["id"] == profiles.GENERIC_ID), None)
            if not pick:
                if getattr(self, "profile", None):
                    return self.profile
                raise SystemExit(f"Aucun profil de voiture dans {self.cfg.profiles_dir}. Copies-y le dossier `profiles` du dépôt "
                                 "(avec Docker : la ligne `./profiles:/app/profiles:ro` du docker-compose.yml, ou retire-la : l'image a les siens).")
            if cap:
                over["usable_kwh"] = cap
        prof = profiles.load_profile(pick["path"], over)
        prof.chosen = {"auto": True, "model_code": code, "capacity_kwh": cap, "generic": pick["id"] == profiles.GENERIC_ID}
        if getattr(self, "profile", None) is None or self.profile.id != prof.id:
            log.info("profil de la voiture : %s (modèle %s, batterie mesurée %s kWh)", prof.name, code or "?", cap or "?")
        return prof

    def provider(self):
        v = self.cfg["vehicle"]
        if v["provider"] == "renault":
            return RenaultProvider(self.cfg.data_dir / "renault.json", v["renault"]["locale"], v["renault"]["vin"])
        if v["provider"] == "demo":
            from .demo import DemoProvider
            return DemoProvider(self.con, self.cfg["timezone"])
        return ManualProvider(self.con)

    async def poll_vehicle(self) -> VehicleState | None:
        prov = self.provider()
        try:
            st = await prov.fetch()
        except VehicleNotLinked:
            raise   # compte pas encore relié : pas une panne, health() le dit, rien à compter ni à notifier
        except Exception as e:
            from . import drive
            if drive.is_quota_error(e):
                drive.quota_hit(self)   # Renault freine : une heure au rythme lent, sans alerte
            self._vehicle_failure(e)
            raise
        if getattr(prov, "slowed", False):   # la batterie est là, le reste a été refusé pour quota
            from . import drive
            drive.quota_hit(self)
        self._vehicle_ok()
        if self.cfg.auto_profile and self.profile.chosen.get("model_code") is None:
            self.profile = self.resolve_profile()   # connexion faite depuis : le modèle est connu
        if st and st.lat is None and self.cfg["vehicle"]["provider"] != "manual":
            # position manquée cette fois : on garde la dernière connue, avec son heure (la voiture garée ne bouge pas)
            r = self.con.execute("SELECT lat, lon, gps_ts, ts FROM vehicle_state WHERE lat IS NOT NULL "
                                 "ORDER BY ts DESC LIMIT 1").fetchone()
            if r:
                st.lat, st.lon, st.gps_ts = r["lat"], r["lon"], r["gps_ts"] or r["ts"]
        await self._read(st, prov)
        return st

    async def peek_vehicle(self) -> bool | str | None:
        """La petite question entre deux relevés. True : du nouveau, il faut un relevé complet ; « léger » : la charge a
        avancé, déjà enregistré (branchée, la voiture n'a pas bougé : position et compteur sont ceux d'avant) ; False : rien
        de neuf ; None : pas de réponse, sans bruit (le relevé complet dira s'il y a une panne)."""
        from . import drive
        prov, last = self.provider(), latest_state(self.con)
        if not hasattr(prov, "peek") or drive.quota_active(self):   # Renault freine : personne ne le questionne, d'où que ça vienne
            return None
        try:
            b = await prov.peek()
        except VehicleNotLinked:
            return None
        except Exception as e:  # noqa: BLE001
            if drive.is_quota_error(e):
                drive.quota_hit(self)
            log.info("petite question sans réponse : %s", security.safe(e))
            return None
        self._vehicle_ok()
        if last is None:
            return True
        if self._older(b, last):   # un relevé complet dirait la même chose, et serait ignoré : une demande de plus pour rien
            return False
        if all(getattr(b, f) == getattr(last, f) for f in ("data_ts", "soc", "plug", "charge_state", "charge_remaining_min")):
            return False
        # plus basse qu'avant : elle a roulé, puis s'est rebranchée ailleurs ; la petite question ne dit pas où
        if not (b.plugged and last.plugged) or b.soc is None or (last.soc is not None and b.soc < last.soc - 2):
            return True
        await self._read(replace(last, ts=b.ts, source=None, **{f: getattr(b, f) for f in BATTERY_FIELDS}), prov)
        return "léger"

    async def charge_watch_tick(self) -> None:
        """Chaque minute : la charge en cours est-elle toujours certaine ? L'écran verrouillé suit quand l'état change, et
        reçoit une confirmation régulière tant que ça charge (sans elle, il s'éteint de lui-même)."""
        v = session.watch(self)
        if not v or not v["status"]:
            self._watched = (None, 0.0)
            if session.open_session(self.con) is None:
                from . import push
                await push.wake_alarms(self)
            return
        state, (before, at) = f"{v['status']}:{v['tone']}", self._watched
        if state != before or _time.monotonic() - at > 300:
            self._watched = (state, _time.monotonic())
            await self.after_state(latest_state(self.con))

    async def _read(self, st: VehicleState | None, prov) -> None:
        """Ce qui suit un relevé, complet ou léger : l'enregistrer, suivre la charge, alerter, tenir les iPhone à jour."""
        last = latest_state(self.con)
        if st and last and self._older(st, last):
            log.info("relevé plus ancien que le précédent : ignoré")
            return
        if st and st.plugged and self.cfg["vehicle"]["provider"] != "manual":
            if last and not last.plugged:   # elle vient d'être branchée : l'objectif et les heures partent de la vraie limite
                await self.refresh_limit(prov)
        if st and self.cfg["vehicle"]["provider"] != "manual":
            store_state(self.con, st)
            try:
                session.on_vehicle_state(self, st)
            except Exception:  # noqa: BLE001
                log.exception("suivi de session")
        if st:
            self._check_vehicle_alerts(st)
        if self.pending_limit and getattr(prov, "supports_limit", False):
            try:
                await self.set_limit(self.pending_limit, tell=True)
                self.pending_limit = None
            except Exception as e:  # noqa: BLE001  (refusée un instant : nouvel essai au prochain relevé)
                log.warning("limite de charge : %s", security.safe(e))
        if st and self.cfg["vehicle"]["provider"] != "manual":
            await self.after_state(st)

    def _older(self, st: VehicleState, last: VehicleState) -> bool:
        """Renault rend parfois un état d'avant le dernier connu : le croire fermait la charge en cours. Une heure dans le futur
        ne fait pas foi, sinon plus aucun relevé ne passerait."""
        from .drive import _t
        a, b = _t(st.data_ts), _t(last.data_ts)
        return bool(a and b and a < b <= datetime.now(timezone.utc) + timedelta(minutes=5))

    async def after_state(self, st: VehicleState) -> None:
        """Après un relevé : la pastille, les widgets et les activités en direct des iPhone reliés suivent."""
        from . import push
        try:
            await push.after_state(self, st)
        except Exception:  # noqa: BLE001  (un envoi raté ne doit jamais bloquer les relevés)
            log.exception("notifications d'Apple")

    def _vehicle_ok(self) -> None:
        """Relevé réussi : la série d'échecs et l'erreur retenue pour les applis s'effacent."""
        db.set_meta(self.con, "vehicle:failures", "0")
        db.set_meta(self.con, "vehicle:last_error", "")
        db.set_meta(self.con, "vehicle:failing_since", "")
        db.set_meta(self.con, "vehicle:last_ok", datetime.now(timezone.utc).isoformat(timespec="seconds"))

    def _day(self, now: datetime) -> str:
        """Le jour d'un message répété une fois par jour : il commence à 7 h, pour ne pas repartir à minuit."""
        return (now.astimezone(self.tz) - timedelta(hours=7)).date().isoformat()

    def _calm(self, now: datetime, priority: int) -> int:
        """La nuit, ce qui peut attendre le matin arrive sans sonner."""
        return min(priority, 2) if notify.night(now.astimezone(self.tz)) else priority

    def _vehicle_failure(self, e: Exception, at: datetime | None = None) -> None:
        """Prévient (une fois par jour) quand la voiture ne répond plus : sans relevé, tout le reste est aveugle.
        Retient aussi la nature de la panne (`vehicle:last_error`) : les applis la disent par `health()`."""
        from . import drive
        n = int(db.get_meta(self.con, "vehicle:failures", "0") or 0) + 1
        db.set_meta(self.con, "vehicle:failures", str(n))
        at = at or datetime.now(timezone.utc)
        now = at.astimezone(timezone.utc).isoformat(timespec="seconds")
        if n == 1 or not db.get_meta(self.con, "vehicle:failing_since"):
            db.set_meta(self.con, "vehicle:failing_since", now)
        kind = ("auth" if isinstance(e, VehicleAuthError) else "quota" if drive.is_quota_error(e)
                else "down" if n >= 3 else None)
        if kind:
            db.set_meta(self.con, "vehicle:last_error", json.dumps({"kind": kind, "ts": now, "n": n}))
        day, cfg = self._day(at), self.cfg["notify"]
        if isinstance(e, VehicleAuthError):
            relink = getattr(self.provider(), "relink", lambda: commande("renault-login"))()
            notify.deliver(self.con, cfg, f"vehicle-auth:{day}", "Reconnecte Électron libre à My Renault",
                           "Renault demande de te reconnecter (environ tous les 30 jours) : plus de relevé de "
                           f"batterie ni de suivi de charge d'ici là. Sur le serveur : {relink}, code reçu par "
                           "e-mail.", self._calm(at, 4), ["key"], kind="systeme")
        elif n >= 3:
            notify.deliver(self.con, cfg, f"vehicle-down:{day}", "La voiture ne répond plus",
                           f"{n} relevés ratés d'affilée. {explain(e)} Les alertes de batterie sont en pause tant que ça dure.",
                           self._calm(at, 3), ["warning"], kind="systeme")

    def last_ok_minutes(self, now: datetime | None = None) -> int | None:
        """Minutes depuis le dernier relevé réussi (l'heure du relevé, pas celle des données de la voiture)."""
        now = now or datetime.now(timezone.utc)
        ref = db.get_meta(self.con, "vehicle:last_ok")
        if not ref:   # base d'avant le 16/12/2026 : le dernier relevé du fournisseur (pas une saisie d'une appli)
            r = self.con.execute("SELECT ts FROM vehicle_state WHERE source IS NULL ORDER BY ts DESC LIMIT 1").fetchone()
            ref = r["ts"] if r else None
        if not ref:
            return None
        try:
            t = datetime.fromisoformat(ref.replace("Z", "+00:00"))
        except ValueError:
            return None
        t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        return max(0, round((now - t).total_seconds() / 60))

    def health(self, now: datetime | None = None) -> dict:
        """Les relevés de la voiture marchent-ils, et sinon, que faire (revue d'usage du 16/12/2026 : compte pas
        relié, jeton expiré et Renault en panne ressemblaient tous à une voiture garée depuis trois jours).

        `vehicle` : « ok », « login » (compte Renault pas relié), « auth » (Renault redemande la connexion),
        « quota » (Renault freine les demandes), « down » (trois relevés ratés d'affilée ou plus) ; `text` : la
        phrase à montrer, None si tout va bien ; `checked_min` : minutes depuis le dernier relevé réussi.
        La voiture de démonstration et la saisie à la main sont toujours « ok »."""
        now = now or datetime.now(timezone.utc)
        out = {"vehicle": "ok", "text": None, "checked_min": self.last_ok_minutes(now)}
        prov = self.provider()
        if not isinstance(prov, RenaultProvider):
            return out
        if not prov.cred_path.exists():
            return out | {"vehicle": "login", "text": f"Compte Renault pas encore relié. Sur le serveur : {prov.relink()}."}
        try:
            err = json.loads(db.get_meta(self.con, "vehicle:last_error") or "{}")
        except ValueError:
            err = {}
        kind = err.get("kind") if isinstance(err, dict) else None
        if kind == "auth":
            return out | {"vehicle": "auth", "text": "Renault demande de te reconnecter (environ tous les 30 jours). "
                                                     f"Sur le serveur : {prov.relink()}."}
        if kind == "quota":
            return out | {"vehicle": "quota", "text": "Renault limite les demandes : relevés ralentis pendant une heure."}
        if kind == "down":
            from . import drive
            since = db.get_meta(self.con, "vehicle:failing_since") or err.get("ts")
            try:
                t = datetime.fromisoformat(since)
                t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
                ago = f" depuis {_duree((now - t).total_seconds() / 60)}"
            except (TypeError, ValueError):
                ago = ""
            return out | {"vehicle": "down", "text": f"Renault ne répond plus{ago}. Rien à faire : nouvel essai "
                                                     f"toutes les {drive.poll_minutes(self, now):.0f} min."}
        return out

    def endpoint_status(self, endpoint: str) -> str:
        """« ok », « refusé » ou « non documenté » pour ta voiture (table de renault-api, sans réseau)."""
        prov = self.provider()
        if not hasattr(prov, "endpoint_status") or isinstance(prov, RenaultProvider) and not prov.cred_path.exists():
            return "non documenté"
        try:
            return prov.endpoint_status(endpoint)
        except Exception:  # noqa: BLE001
            return "non documenté"

    def supports(self, endpoint: str) -> bool:
        return self.endpoint_status(endpoint) == "ok"

    # ---- accueil de l'appli ---------------------------------------------------
    def place_label(self, lat: float | None, lon: float | None) -> str | None:
        """« à la maison », un lieu nommé (« Chalet »), sinon la commune (géocodage inverse en cache)."""
        if lat is None or lon is None:
            return None
        home = self.home_place()
        if home and haversine_km(lat, lon, home.lat, home.lon) < 0.3:
            return "à la maison"
        from .patterns import name_for
        named = name_for(self.con, lat, lon)
        if named:
            return f"chez {named}" if not named.lower().startswith(("chez", "au ", "à ")) else named
        key = f"revgeo:{lat:.3f},{lon:.3f}"
        cached = db.get_meta(self.con, key)
        if cached is not None:
            return cached or None
        r = geo.reverse(lat, lon)
        city = (r or {}).get("city") or ""
        if r is not None:
            db.set_meta(self.con, key, f"à {city}" if city else "")
        return f"à {city}" if city else None

    def outside_temp(self, st: VehicleState | None, now: datetime) -> tuple[float | None, str | None]:
        """Température dehors : celle de la voiture si elle l'envoie (pas le Scénic), sinon la météo à sa
        position, gardée une heure par endroit (Open-Meteo)."""
        if st is None:
            return None, None
        if st.outside_temp is not None:
            return st.outside_temp, "voiture"
        place = (st.lat, st.lon) if st.lat is not None else None
        if place is None:
            home = self.home_place()
            place = (home.lat, home.lon) if home else None
        if place is None:
            return None, None
        key = f"meteo:{place[0]:.2f},{place[1]:.2f}:{now:%Y%m%d%H}"
        cached = db.get_meta(self.con, key)
        if cached is not None:
            return (float(cached) if cached else None), "météo"
        t = self.temp_fn(place[0], place[1], now)
        db.set_meta(self.con, key, "" if t is None else str(t))
        return t, "météo"

    def weather(self, now: datetime | None = None) -> dict | None:
        """Météo à la voiture (ou à la maison), gardée 30 min par endroit."""
        now = now or datetime.now(self.tz)
        st = latest_state(self.con)
        place = (st.lat, st.lon) if st and st.lat is not None else None
        if place is None:
            home = self.home_place()
            place = (home.lat, home.lon) if home else None
        if place is None:
            return None
        key = f"meteo-now:{place[0]:.2f},{place[1]:.2f}:{now:%Y%m%d%H}{now.minute // 30}"
        cached = db.get_meta(self.con, key)
        if cached:
            return json.loads(cached)
        w = self.weather_fn(place[0], place[1])
        if w:
            db.set_meta(self.con, key, json.dumps(w, ensure_ascii=False))
        return w

    def home_summary(self, now: datetime | None = None) -> dict:
        """Tout ce que l'écran d'accueil montre, en un appel (sans réseau, sauf géocodage inverse en cache)."""
        from . import nudges
        now = now or datetime.now(self.tz)
        st = latest_state(self.con)
        sess = session.current(self, now)
        car = None
        if st:
            ref = st.data_ts or st.ts
            try:
                t = datetime.fromisoformat(ref.replace("Z", "+00:00"))
                t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
                age = (now - t).total_seconds() / 60
            except ValueError:
                age = None
            away, dist = nudges.where_is_car(self, st)
            out_t, out_src = self.outside_temp(st, now)
            gps_age = None
            if st.gps_ts:
                try:
                    g = datetime.fromisoformat(st.gps_ts.replace("Z", "+00:00"))
                    gps_age = round((now - (g if g.tzinfo else g.replace(tzinfo=timezone.utc))).total_seconds() / 60)
                except ValueError:
                    pass
            v = session.speed(self, sess, st, now)
            power, power_src = v["kw"], v["source"]
            car = {"soc": st.soc, "range_km": st.autonomy_km, "plugged": st.plugged,
                   "charging": st.charging and v["status"] != "silent",   # sans nouvelle : on ne l'affirme plus
                   "power_kw": round(power, 1) if power else None, "power_source": power_src if power else None,
                   "charge_status": v["status"], "speed": v,
                   "mileage_km": st.mileage_km,
                   "inside_temp": st.inside_temp, "hvac": st.hvac_status, "age_min": round(age) if age is not None else None,
                   "lat": st.lat, "lon": st.lon, "away": away,
                   "home_km": round(dist, 1) if dist is not None else None,
                   "place": self.place_label(st.lat, st.lon), "charge_remaining_min": st.charge_remaining_min,
                   "outside_temp": round(out_t, 1) if out_t is not None else None, "outside_source": out_src,
                   "gps_ts": st.gps_ts, "gps_age_min": gps_age}
            from . import comfort
            hv = comfort.hvac_view(self, st.hvac_status, st.hvac_ts, now)
            car.update(hvac_state=hv["state"], hvac_label=hv["label"], hvac_ts=hv["ts"])
        lim = db.get_meta(self.con, "vehicle:limit")
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        su = start.astimezone(timezone.utc).isoformat()
        month = stats.totals(self.con, su)
        ch = self.con.execute("SELECT COUNT(*) n, COALESCE(SUM(kwh), 0) k FROM charge_history WHERE start_ts >= ?",
                              (su,)).fetchone()
        prov = self.provider()
        nxt = self.con.execute("SELECT * FROM scheduled_action WHERE kind='hvac_start' AND status='pending' "
                               "ORDER BY due_ts LIMIT 1").fetchone()
        return {
            "car": car, "profile": {"name": self.profile.name, "usable_kwh": self.profile.usable_kwh,
                        "auto": bool(self.profile.chosen.get("auto")), "generic": bool(self.profile.chosen.get("generic")),
                        "measured_kwh": self.profile.chosen.get("capacity_kwh")},
            "limit": int(lim) if lim else None, "session": sess,
            "month": {**month, "charges": ch["n"], "kwh_charged": round(ch["k"], 1)},
            "comfort": {"next": json.loads(nxt["payload"]) | {"due": nxt["due_ts"]} if nxt else None,
                        "available": bool(getattr(prov, "supports_hvac", False))},
            "can": {"limit": bool(getattr(prov, "supports_limit", False)),
                    "hvac": bool(getattr(prov, "supports_hvac", False)),
                    "horn": bool(getattr(prov, "supports_horn", False)),
                    "poll": self.cfg["vehicle"]["provider"] != "manual",
                    "demo": bool(getattr(prov, "demo", False))},
            "evening": db.get_meta(self.con, f"evening:{now.date().isoformat()}"),
            "prefs": insights.get_prefs(self.con),
            "prices": money.view(),
            "vehicle": self.vehicle_info(),
            "favorites": favorites.ranks(self.con),
            "calendar_id": self.cfg["agenda"].get("calendar_id"),
            # ce qui manque au réglage, pour que les applis le disent (revue d'usage du 16/12/2026)
            "health": self.health(),
            "notify": {"configured": notify.ready(self.cfg["notify"]),
                       "buttons": bool(self.cfg["api"].get("public_url"))},
            "stations": self.station_count(),
            "home_set": self.home_place() is not None,
            "calendar_connected": bool(self.cfg["agenda"].get("ical_url")),
        }

    def station_count(self) -> int:
        """Nombre de stations dans la base des bornes (0 : premier téléchargement pas encore fait ou raté)."""
        return self.con.execute("SELECT COUNT(*) FROM station").fetchone()[0]

    async def refresh_vehicle_details(self) -> dict:
        """Plaque, numéro de série et photos officielles de la voiture, gardés en local seulement (data/, jamais
        versionné ; décision d'Augustin du 7/12/2026 : « tant que c'est du local, je veux que ce soit gardé »)."""
        import httpx
        prov = self.provider()
        if not hasattr(prov, "details"):
            raise ValueError("ce fournisseur ne donne pas la fiche du véhicule")
        d = await prov.details()
        folder = self.cfg.data_dir / "voiture"
        folder.mkdir(parents=True, exist_ok=True)
        got = []
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            for view, url in (d.get("images") or {}).items():
                try:
                    r = (await client.get(url)).raise_for_status()
                except Exception as e:  # noqa: BLE001
                    log.warning("photo %s indisponible : %s", view, security.safe(e))
                    continue
                if r.headers.get("content-type", "").startswith("image/png") and len(r.content) < 10 << 20:
                    (folder / f"{view}.png").write_bytes(r.content)
                    got.append(view)
        info = {k: v for k, v in d.items() if k != "images"} | {"views": sorted(got),
                                                                "fetched": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        db.set_meta(self.con, "vehicle:details", json.dumps(info, ensure_ascii=False))
        return info

    PARKING_DEFAULTS = {"lead_days": 2, "hour": "19:00", "daily": True}

    def parking_settings(self) -> dict:
        raw = db.get_meta(self.con, "parking:settings")
        try:
            mine = json.loads(raw) if raw else {}
        except ValueError:
            mine = {}
        return {**self.PARKING_DEFAULTS, **{k: v for k, v in mine.items() if k in self.PARKING_DEFAULTS}}

    def set_parking_settings(self, lead_days: int | None = None, hour: str | None = None,
                             daily: bool | None = None) -> dict:
        cur = self.parking_settings()
        if lead_days is not None:
            cur["lead_days"] = max(0, min(10, int(lead_days)))
        if hour is not None:
            h, m = hour.split(":")[:2]
            cur["hour"] = f"{int(h):02d}:{int(m):02d}"
        if daily is not None:
            cur["daily"] = bool(daily)
        db.set_meta(self.con, "parking:settings", json.dumps(cur))
        self.parking_tick()
        return cur

    def parking(self, now: datetime | None = None) -> dict:
        """Abonnement de stationnement résident : date de fin saisie dans l'appli, ou note « abonnement » du
        calendrier dédié (la plus lointaine des deux : une nouvelle date = renouvellement noté)."""
        now = now or datetime.now(self.tz)
        raw = db.get_meta(self.con, "parking:resident")
        info = json.loads(raw) if raw else {}
        end, source = info.get("end"), (info.get("end_source") or "appli") if info.get("end") else None
        a = self.cfg["agenda"]
        if a.get("ical_url") and a.get("dedicated"):
            try:
                notes = [n for n in agenda.upcoming_notes(a["ical_url"], 24 * 62, now=now)
                         if any(w in n.title.lower() for w in ("abonnement", "stationnement", "easypark"))]
                if notes and (not end or notes[-1].start.astimezone(self.tz).isoformat(timespec="minutes") > end):
                    end, source = notes[-1].start.astimezone(self.tz).isoformat(timespec="minutes"), "calendrier"
                    # gardée en base : une fois la date passée, le calendrier ne la renvoie plus, et il faut
                    # pouvoir continuer à rappeler tant que le renouvellement n'est pas noté
                    stored = json.loads(db.get_meta(self.con, "parking:resident") or "{}")
                    stored.update({"end": end, "end_source": "calendrier"})
                    # nouvelle période notée : fin du report et de la pause, les rappels de l'ancienne date se taisent
                    stored.pop("snooze_until", None)
                    stored.pop("paused", None)
                    info.pop("snooze_until", None)
                    info.pop("paused", None)
                    db.set_meta(self.con, "parking:resident", json.dumps(stored))
                    notify.cancel(self.con, "parking:")
            except Exception as e:  # noqa: BLE001
                log.debug("notes du calendrier : %s", security.safe(e))
        info.update({"end": end, "source": source, "settings": self.parking_settings(),
                     "paused": bool(info.get("paused"))})
        if end:
            info["days_left"] = round((self._aware(end) - now).total_seconds() / 86400, 1)
        due, _ = self._parking_due(info, now)
        info["next_reminder"] = due.isoformat(timespec="minutes") if due else None
        return info

    def _aware(self, iso: str) -> datetime:
        d = datetime.fromisoformat(iso)
        return d if d.tzinfo else d.replace(tzinfo=self.tz)

    def _parking_due(self, pk: dict, now: datetime) -> tuple[datetime | None, str]:
        """Prochain rappel du renouvellement et sa raison (None : pas de date, en pause ou plus rien de prévu)."""
        if not pk.get("end"):
            return None, "pas de date"
        if pk.get("paused"):
            return None, "en pause"
        st = pk["settings"]
        e = self._aware(pk["end"])
        h, m = (int(x) for x in st["hour"].split(":"))

        def at(d: datetime) -> datetime:
            return d.replace(hour=h, minute=m, second=0, microsecond=0)

        grace = now - timedelta(minutes=5)
        if pk.get("snooze_until"):
            s = self._aware(pk["snooze_until"])
            if s >= grace:   # « pas payé, rappelle-moi dans une semaine » : silence jusque-là
                return s, "reporté"
        first = at(e - timedelta(days=st["lead_days"]))
        if st["daily"]:
            if now.date() < first.date():
                return first, "trop tôt"
            today = at(now)
            return (today, "aujourd'hui") if today >= grace else (today + timedelta(days=1), "demain")
        for d in (first, at(e)):   # seulement `lead_days` avant et le jour même
            if d >= grace:
                return d, "prévu"
        return None, "fini"

    def parking_tick(self, now: datetime | None = None) -> str:
        """Rappel du renouvellement : à partir de `lead_days` jours avant la fin, chaque jour à l'heure choisie
        tant qu'une nouvelle date de fin n'est pas notée (ou seulement la veille et le jour même si `daily` est
        coupé). Demande d'Augustin du 7/12/2026 : « si je m'en rends compte après une semaine, ça ferait cher ».
        Depuis le 20/12/2026 : rappel reporté de quelques jours (« pas payé, rappelle-moi dans une semaine ») ou
        mis en pause jusqu'au prochain paiement noté. Le rappel n'est programmé que le jour même : ses boutons
        signés ne vivent que 36 h."""
        now = now or datetime.now(self.tz)
        pk = self.parking(now)
        due, why = self._parking_due(pk, now)
        if due is None:
            if why == "en pause":
                notify.cancel(self.con, "parking:")
            return why
        if due.date() != now.date():
            return {"trop tôt": "trop tôt", "reporté": "reporté", "demain": "déjà passé aujourd'hui"}.get(
                why, "pas aujourd'hui")
        e = self._aware(pk["end"])
        key = f"parking:{e:%Y%m%d%H%M}"
        asked = "Tu m'as demandé de te le rappeler aujourd'hui. " if why == "reporté" else ""
        if due > e:
            body = (f"{asked}Ton abonnement résident est terminé depuis {quand(e, date=True)}. Renouvelle-le, puis note la "
                    f"nouvelle date dans l'appli (sinon je te le redemande demain).")
            title = "Stationnement : abonnement terminé"
        else:
            body = (f"{asked}Ton abonnement résident se termine {quand(e, date=True)}. Renouvelle-le, puis note la nouvelle "
                    f"date dans l'appli.")
            title = "Abonnement résident à renouveler"
        api, page = self.cfg["api"], f"/rappel?key={key}:{due:%Y%m%d}"
        notify.schedule(self.con, f"{key}:{due:%Y%m%d}", due, title, body, 4, ["parking"],
                        [notify.action_view("C'est payé…", api, page),
                         # avant la fin, « Dans 1 semaine » ferait passer la date sans un mot
                         notify.action_http("Demain", api, "/api/parking/snooze?days=1") if due < e < due + timedelta(days=8)
                         else notify.action_http("Dans 1 semaine", api, "/api/parking/snooze?days=7"),
                         notify.action_view("Autre choix…", api, page)],
                        kind="stationnement")
        return "programmé"

    def snooze_parking(self, days: int | None = None, until: str | None = None,
                       now: datetime | None = None) -> dict:
        """« Pas encore payé, rappelle-moi dans X jours » : plus rien jusqu'à ce jour-là, à l'heure du rappel,
        puis de nouveau chaque jour tant que la nouvelle date n'est pas notée."""
        now = now or datetime.now(self.tz)
        h, m = (int(x) for x in self.parking_settings()["hour"].split(":"))
        if until:
            day = datetime.fromisoformat(until[:10]).date()
        else:
            day = (now + timedelta(days=int(7 if days is None else days))).date()
        if day <= now.date() or day > (now + timedelta(days=62)).date():
            raise ValueError("choisis un jour entre demain et dans deux mois")
        s = datetime(day.year, day.month, day.day, h, m, tzinfo=self.tz)
        info = json.loads(db.get_meta(self.con, "parking:resident") or "{}")
        info["snooze_until"] = s.isoformat(timespec="minutes")
        info.pop("paused", None)
        db.set_meta(self.con, "parking:resident", json.dumps(info))
        notify.cancel(self.con, "parking:")
        self.parking_tick(now)
        return self.parking(now)

    def pause_parking(self, paused: bool = True, now: datetime | None = None) -> dict:
        """Pause : plus aucun rappel jusqu'à la reprise ou au prochain paiement noté. Reprise : fin du report
        aussi, le cycle normal repart."""
        info = json.loads(db.get_meta(self.con, "parking:resident") or "{}")
        info.pop("snooze_until", None)
        if paused:
            info["paused"] = True
        else:
            info.pop("paused", None)
        db.set_meta(self.con, "parking:resident", json.dumps(info))
        notify.cancel(self.con, "parking:")
        self.parking_tick(now)
        return self.parking(now)

    def set_parking(self, end: str | None = None, zone: str | None = None, price_eur: float | None = None) -> dict:
        raw = db.get_meta(self.con, "parking:resident")
        info = json.loads(raw) if raw else {}
        if end is not None:
            old = info.get("end")
            info["end"], info["end_source"] = end or None, "appli"
            if end != old:
                # nouveau paiement noté : on reprend le cycle normal (fin du report et de la pause), et les rappels
                # de l'ancienne date se taisent
                info.pop("snooze_until", None)
                info.pop("paused", None)
                notify.cancel(self.con, "parking:")
        if zone is not None:
            info["zone"] = zone
        if price_eur is not None:
            info["price_eur"] = price_eur
        db.set_meta(self.con, "parking:resident", json.dumps(info))
        self.parking_tick()
        return self.parking()

    def vehicle_info(self) -> dict | None:
        raw = db.get_meta(self.con, "vehicle:details")
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            return None

    async def import_charge_history(self) -> int:
        """Importe l'historique des charges de la voiture (Renault : 6 mois au plus)."""
        prov = self.provider()
        if not hasattr(prov, "charges"):
            return 0
        rows = await prov.charges(180)
        n = 0
        for c in rows:
            if not c.get("chargeStartDate"):
                continue
            self.con.execute(
                "INSERT INTO charge_history(start_ts, end_ts, soc_start, soc_end, kwh, minutes, status) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(start_ts) DO UPDATE SET end_ts=excluded.end_ts, "
                "soc_start=excluded.soc_start, soc_end=excluded.soc_end, kwh=excluded.kwh, minutes=excluded.minutes, "
                "status=excluded.status",
                (c["chargeStartDate"], c.get("chargeEndDate"), c.get("chargeStartBatteryLevel"),
                 c.get("chargeEndBatteryLevel"), c.get("chargeEnergyRecovered"), c.get("chargeDuration"),
                 c.get("chargeEndStatus")))
            if c.get("paidEur") is not None:   # la voiture de démonstration ; Renault ne donne aucun prix
                self.con.execute("UPDATE charge_history SET paid_eur=? WHERE start_ts=? AND paid_eur IS NULL",
                                 (c["paidEur"], c["chargeStartDate"]))
            n += 1
        self.con.commit()
        if self.cfg.auto_profile:   # la batterie se mesure sur l'historique : le profil peut s'affiner
            self.profile = self.resolve_profile()
        return n

    def charge_history(self, days: int = 180) -> list[dict]:
        """Les charges vues par la voiture, avec la borne quand on la connaît (suivie par l'appli, ou indiquée par
        toi), le coût estimé à son tarif et le prix payé si tu l'as saisi."""
        from .chargers import display_name, pricing_for
        from .pricing import estimate_cost
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        mine = insights.owned_since(self.con)
        if mine and mine > since[:10]:
            since = mine  # l'historique d'avant toi ne compte pas
        sessions = [dict(r) for r in self.con.execute(
            "SELECT start_ts, id_station, station_name, dc, cost FROM charge_session WHERE id_station IS NOT NULL")]
        ac = self.profile.ac_effective_kw or self.profile.ac_max_kw
        out = []
        for r in self.con.execute("SELECT * FROM charge_history WHERE start_ts >= ? ORDER BY start_ts DESC",
                                  (since.replace("+00:00", "Z"),)):
            d = dict(r)
            kw = (d["kwh"] or 0) / (d["minutes"] / 60) if d["minutes"] else None
            d["avg_kw"] = round(kw, 1) if kw else None
            # au-delà de ce que le chargeur embarqué accepte en AC, c'était forcément du courant continu
            d["fast"] = bool(kw and kw > ac * 1.15)
            d["kind"] = ("avortée" if (d["kwh"] or 0) < 0.5 else "rapide" if kw and kw > 30
                         else "24 kW" if d["fast"] else "lente")
            t0 = datetime.fromisoformat(d["start_ts"].replace("Z", "+00:00"))
            tracked = None
            for s_ in sessions:
                ts = datetime.fromisoformat(s_["start_ts"].replace("Z", "+00:00"))
                ts = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
                if abs((ts - t0).total_seconds()) < 45 * 60:
                    tracked = s_
                    break
            if not d.get("id_station"):
                if tracked:
                    d["id_station"], d["station_source"] = tracked["id_station"], "suivie par l'appli"
            elif not d.get("station_source"):
                d["station_source"] = "indiquée par toi"
            d["station_name"] = d["est_eur"] = d["est_source"] = None
            # l'énergie de l'historique Renault n'est pas celle que compte la borne : 36,65 kWh annoncés pour 35,23 au
            # compteur en DC (7/12/2026) ; en AC, 55,1 pour 60,4 (5/12/2026) et 37,6 pour 39,72 (22/12/2026), pertes comprises
            d["kwh_grid"] = round(d["kwh"] * (GRID_PER_RENAULT_KWH_DC if d.get("fast") else GRID_PER_RENAULT_KWH_AC), 1) \
                if d.get("kwh") else None
            if d.get("id_station"):
                row = self.con.execute("SELECT * FROM station WHERE id_station=?", (d["id_station"],)).fetchone()
                if row:
                    st = dict(row)
                    d["station_name"] = display_name(st)
                    if d["kwh"] and d["minutes"]:
                        tariff, simple, src, _ = pricing_for(self.con, self.rules, st, d["fast"],
                                                             t0.astimezone(self.tz))
                        c = estimate_cost([(d["minutes"], d["kwh_grid"], kw or 0)], t0.astimezone(self.tz), simple,
                                          tariff, src)
                        if c.total_eur is not None:
                            d["est_eur"], d["est_source"] = round(c.total_eur, 2), src
            if tracked and tracked["cost"] is not None and tracked["id_station"] == d.get("id_station"):
                # le coût suivi minute par minute, attente comprise, plutôt qu'une estimation sur la durée de charge
                d["est_eur"], d["est_source"] = round(tracked["cost"], 2), "suivie par l'appli"
            out.append(d)
        return out

    def annotate_charge(self, start_ts: str, id_station: str | None = None, paid_eur: float | None = None,
                        note: str | None = None, clear_station: bool = False) -> dict:
        r = self.con.execute("SELECT * FROM charge_history WHERE start_ts=?", (start_ts,)).fetchone()
        if not r:
            raise ValueError("charge inconnue")
        if id_station and not self.con.execute("SELECT 1 FROM station WHERE id_station=?", (id_station,)).fetchone():
            raise ValueError("borne inconnue")
        sets, vals = [], []
        if id_station or clear_station:
            sets += ["id_station=?", "station_source=?"]
            vals += [id_station, "indiquée par toi" if id_station else None]
        if paid_eur is not None:
            sets.append("paid_eur=?")
            vals.append(paid_eur if paid_eur >= 0 else None)
        if note is not None:
            sets.append("note=?")
            vals.append(note.strip()[:200] or None)
        if sets:
            self.con.execute(f"UPDATE charge_history SET {', '.join(sets)} WHERE start_ts=?", (*vals, start_ts))
            self.con.commit()
        return next(c for c in self.charge_history(400) if c["start_ts"] == start_ts)

    async def refresh_limit(self, prov=None) -> None:
        """Relit la limite dans la voiture (elle se change aussi dans My Renault et au combiné), une fois par minute au plus.
        Sans réponse, la dernière connue reste."""
        from . import drive
        prov = prov or self.provider()
        if not hasattr(prov, "get_limit") or drive.quota_active(self) or self.cooldown.wait("limite:lue", seconds=60):
            return
        try:
            t = await asyncio.wait_for(prov.get_limit(), 20)
        except Exception as e:  # noqa: BLE001
            if drive.is_quota_error(e):
                drive.quota_hit(self)
            log.info("limite non relue : %s", security.safe(e))
            return
        if t and str(t) != db.get_meta(self.con, "vehicle:limit"):
            db.set_meta(self.con, "vehicle:limit", str(t))
            try:
                session.readvise(self)
            except Exception:  # noqa: BLE001
                log.exception("conseil de charge après relecture de la limite")

    async def set_limit(self, soc: float, tell: bool = False) -> int:
        """`tell` : posée toute seule au branchement, un message le dit ; réglée à la main, l'appli vient de répondre."""
        prov = self.provider()
        if not getattr(prov, "supports_limit", False):
            raise ValueError("ce fournisseur ne sait pas régler la limite de charge")
        t = await prov.set_limit(soc)
        db.set_meta(self.con, "vehicle:limit", str(t))
        try:
            session.readvise(self)  # la fin de charge et l'heure limite changent avec la limite
        except Exception:  # noqa: BLE001
            log.exception("conseil de charge après changement de limite")
        if tell:
            notify.send(self.cfg["notify"], f"Limite de charge réglée à {t} %", "La voiture s'arrêtera d'elle-même.",
                        2, ["white_check_mark"], kind="systeme")
        return t

    def home_station(self) -> dict | None:
        h = self.cfg["home"]
        place = self.home_place()
        if not place:
            return None
        kw = h.get("charger_kw") or 2.3
        return {"id_station": session.HOME_ID, "name": "Maison", "address": place.label, "operator": "",
                "enseigne": "", "lat": place.lat, "lon": place.lon, "has_t2": 1, "has_dc": 0, "has_ccs": 0,
                "max_kw": kw, "max_ac_kw": kw, "max_dc_kw": 0, "tariff_text": None, "tarif_ids": "[]",
                "free": None}

    # ---- trajets à venir (agenda + déclarés) -------------------------------
    def invalidate_trips(self) -> None:
        self._trip_cache, self._ai_advice = {}, None

    def upcoming_trip_list(self, hours: float = 72, now: datetime | None = None, with_plan: bool = True) -> list[dict]:
        if now is None:  # appels « maintenant » : gardés 90 s (les tests passent une heure fixe, sans cache)
            cache = getattr(self, "_trip_cache", None)
            if cache is None:
                cache = self._trip_cache = {}
            key = (hours, with_plan, is_coarse(), no_charge())
            hit = cache.get(key)
            if hit and _time.monotonic() - hit[0] < 90:
                return [dict(t) for t in hit[1]]
            res = self._upcoming_trip_list(hours, datetime.now(self.tz), with_plan)
            cache[key] = (_time.monotonic(), res)
            return [dict(t) for t in res]
        return self._upcoming_trip_list(hours, now, with_plan)

    def _upcoming_trip_list(self, hours: float, now: datetime, with_plan: bool) -> list[dict]:
        out = []
        linked = set()  # trajets notés dont le calendrier porte la copie : lui seul fait foi, même déplacé
        a = self.cfg["agenda"]
        self.agenda_read = True   # la liste ci-dessous est-elle complète ? (la clim n'efface rien d'après un agenda illisible)
        if a.get("ical_url"):
            try:
                linked |= agenda.noted_copies(a["ical_url"], bool(a.get("dedicated")))
                for t in agenda.upcoming_trips(a["ical_url"], hours, a["ignore_keywords"], self.cfg["timezone"],
                                               now=now, dedicated=bool(a.get("dedicated"))):
                    ov = self.agenda_override(t.base_uid)
                    # invitation reçue dans un agenda de tous les jours : affichée, jamais de clim lancée pour elle, et sa
                    # note ne compte pas : un inconnu peut en envoyer, il ne doit pas pouvoir masquer un trajet noté
                    invited = t.invited and not a.get("dedicated")
                    ours = t.departs and not invited
                    noted = self.con.execute("SELECT * FROM planned_trip WHERE id=?",
                                             (t.noted_id,)).fetchone() if ours and t.noted_id else None
                    if noted:
                        linked.add(noted["id"])
                    if ov.get("ignore"):
                        continue
                    # le lieu choisi dans l'appli, tant que celui de l'événement n'a pas été changé
                    same = noted and (noted["address"] or "").strip().lower() == t.location.strip().lower()
                    where = ov.get("where") or (f"{noted['lat']},{noted['lon']}" if same else t.location)
                    base = {"source": "agenda", "uid": t.base_uid, "title": t.title, "where": where,
                            "guess": t.location, "address": ov.get("address") or (t.location if same else where), "needs_place": bool(a.get("dedicated")) and not t.has_location
                            and not ov.get("where"), "round_trip": ours and t.round_trip and not t.stay,
                            "invited": invited, "all_day": t.all_day,
                            # rappelé la veille : dans un agenda de tous les jours, seulement ce que tu as noté ici
                            "reminded": bool(a.get("dedicated")) or ours,
                            "noted_id": noted["id"] if noted else None, "noted_ts": noted["created_ts"] if noted else None}
                    start = t.start
                    # sans heure, 9 h est supposé : tant que la voiture n'est pas partie, le trajet du jour reste à faire
                    if t.all_day and not invited and start < now and chain.waiting(self, start, where, now):
                        start = chain.next_quarter(now, self.tz)
                    if t.stay:
                        last = (t.end - timedelta(days=1)).replace(hour=15) if t.all_day else t.end
                        stay = {"start": t.start.isoformat(), "end": last.isoformat(),
                                "nights": max(1, (last.date() - t.start.date()).days)}
                        if start >= now:
                            out.append({**base, "id": t.uid + ":aller", "leg": "aller", "stay": stay,
                                        "depart": start.isoformat(), "arrive_by": False})
                        out.append({**base, "id": t.uid + ":retour", "leg": "retour", "stay": stay,
                                    "depart": last.isoformat(), "arrive_by": False})
                    else:
                        out.append({**base, "id": t.uid, "depart": start.isoformat(),
                                    "arrive_by": not ours and start == t.start})
            except Exception as e:  # noqa: BLE001
                self.agenda_read = False
                # l'adresse iCal est secrète : elle ne va jamais dans le journal (une erreur httpx la cite)
                log.warning("agenda illisible : %s", re.sub(r"https?://\S+", "<adresse de l'agenda>", str(e)))
        end = (now + timedelta(hours=hours)).isoformat()
        # une invitation reçue ne compte pas : un inconnu peut en envoyer, elle masquait un trajet noté et son rappel
        cal = [t for t in out if t["source"] == "agenda" and not t.get("invited")]
        for r in self.con.execute("SELECT * FROM planned_trip WHERE depart_ts >= ? AND depart_ts <= ? "
                                  "ORDER BY depart_ts", (now.isoformat(), end)):
            # le même trajet ajouté aussi au calendrier « Voiture » : le calendrier fait foi (tu as pu l'y déplacer)
            if r["id"] in linked:
                continue
            twin = calendar_copy(cal, r)
            if twin:  # l'événement le remplace à l'écran, et garde son rappel de la veille
                twin["reminded"], twin["noted_ts"] = True, twin.get("noted_ts") or r["created_ts"]
                continue
            by_ai = r["source"] == weekly.BY_AI
            out.append({"source": "semaine", "id": f"pt{r['id']}", "pid": r["id"],
                        "title": from_ai(r["title"]) if by_ai and is_coarse() else r["title"],
                        "where": f"{r['lat']},{r['lon']}", "place": r["place"], "address": r["address"],
                        "lat": r["lat"], "lon": r["lon"], "depart": r["depart_ts"],
                        "round_trip": bool(r["round_trip"]), "arrive_by": False, "reminded": True,
                        "by_ai": by_ai, "noted_ts": r["created_ts"]})
        if with_plan:
            chain.plan_all(self, out, now)
        return sorted(out, key=lambda t: t["depart"])

    def agenda_override(self, uid: str) -> dict:
        """Ce que tu as précisé pour un événement du calendrier (adresse exacte, ou « pas un trajet »). Rangé par
        identifiant Google : ça suit l'événement quand tu changes ses dates."""
        raw = db.get_meta(self.con, f"agenda:place:{uid}")
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            return {}

    def set_agenda_override(self, uid: str, where: str | None = None, ignore: bool = False,
                            address: str | None = None) -> dict:
        if not uid:
            raise ValueError("événement inconnu")
        if where:
            if not self.geocode_fn(where):
                raise ValueError(f"adresse introuvable : {where}")
            data = {"where": where.strip(), **({"address": address.strip()} if address and address.strip() else {})}
        elif ignore:
            data = {"ignore": True}
        else:
            data = {}
        db.set_meta(self.con, f"agenda:place:{uid}", json.dumps(data, ensure_ascii=False))
        self.invalidate_trips()
        return data

    def projected_soc(self, at: datetime) -> tuple[float, str] | None:
        """% prévu à `at` si une charge est en cours (d'après le conseil de la session), sinon None."""
        sess = session.open_session(self.con)
        st = latest_state(self.con)
        if not sess or not st or not st.plugged or st.soc is None:
            return None
        adv = session.advice_of(self, sess)
        target, eta = adv.get("target_soc"), adv.get("eta_target")
        if not target or not eta:
            return None
        eta = datetime.fromisoformat(eta)
        stop = at
        if adv.get("unplug_by"):
            stop = min(at, datetime.fromisoformat(adv["unplug_by"]))
        if eta <= stop:   # elle peut avoir dépassé l'objectif, jusqu'à sa limite : le % relevé fait foi
            if st.soc >= target:
                return float(st.soc), f"en charge : {st.soc:.0f} %"
            return float(target), f"en charge : {target:.0f} % prévus vers {heure(eta.astimezone(self.tz))}"
        start = datetime.fromisoformat(sess["start_ts"])
        span = (eta - start).total_seconds()
        frac = max(0.0, min(1.0, (stop - start).total_seconds() / span)) if span > 0 else 0.0
        soc = (sess["start_soc"] or st.soc) + (target - (sess["start_soc"] or st.soc)) * frac
        return max(soc, st.soc), f"en charge : environ {soc:.0f} % à {heure(stop.astimezone(self.tz))}"

    def charge_end(self) -> datetime | None:
        """Quand s'arrêtera la charge en cours : l'objectif atteint, ou l'heure limite de débranchement si elle est avant."""
        sess, st = session.open_session(self.con), latest_state(self.con)
        if not sess or not st or not st.plugged or st.soc is None:
            return None
        adv = session.advice_of(self, sess)
        if not adv.get("target_soc") or not adv.get("eta_target"):
            return None
        return min(datetime.fromisoformat(adv[k]) for k in ("eta_target", "unplug_by") if adv.get(k))

    def _covered_by_charge(self, p) -> None:
        """Le trajet manque de batterie, mais la charge en cours y pourvoit : pas d'alarme."""
        if p.verdict not in ("charge_home", "stop", "charge_before"):
            return
        proj = self.projected_soc(datetime.fromisoformat(p.depart))
        if proj and proj[0] >= p.soc_target:
            p.verdict = "en_charge"
            p.headline = f"{proj[1][:1].upper()}{proj[1][1:]}, il te faut {p.soc_target:.0f} %."

    def upcoming_need(self, hours: float | None = None) -> Need | None:
        """La batterie qu'il faut d'ici `hours` heures : le plus exigeant des trajets et des programmes."""
        hours = hours or self.cfg["charging"]["need_horizon_h"]
        trip, asked = self.trip_need(hours), programs.need(self, hours)
        return asked if asked and (trip is None or asked.soc > trip.soc) else trip

    def trip_need(self, hours: float) -> Need | None:
        n = chain.need(self, self.upcoming_trip_list(hours))
        if not n:
            return None
        soc, t, before, first = n
        why = f"{t['title']} ({km_text(t.get('distance_km') or 0, t.get('round_trip'))})"
        if before:   # débranchée avant le premier départ : c'est à ce moment-là qu'il faut le compte
            why += f", après {before[0]}" if len(before) == 1 else f", après {len(before)} autres trajets"
        return Need(soc, datetime.fromisoformat(first["depart"]), why)

    def set_soc(self, soc: float) -> VehicleState:
        """Saisi à la main (Renault en panne, ou pas de voiture reliée). Le reste vient du dernier relevé : sans position, plus de
        bornes autour, plus de départ pour les trajets (revue du 24/12/2026). Vue branchée, rien ne dit qu'elle l'est encore : la
        dire en charge annonçait un trajet faisable à tort. `source` : ni la conso, ni les habitudes ne s'y fient."""
        last = latest_state(self.con)
        names = ("mileage_km", "lat", "lon", "gps_ts") + (() if last and last.plugged else ("plug", "charge_state"))
        kept = {k: getattr(last, k) for k in names} if last else {}
        if last and last.autonomy_km and last.soc:
            kept["autonomy_km"] = round(last.autonomy_km * soc / last.soc)
        st = VehicleState(ts=datetime.now(timezone.utc).isoformat(timespec="seconds"), soc=soc, source=BY_HAND, **kept)
        store_state(self.con, st)
        return st

    def soc_now(self) -> tuple[float | None, VehicleState | None]:
        st = latest_state(self.con)
        return (st.soc if st else None), st

    def observed_kwh_100(self) -> float | None:
        if self.calibration is not None and self.calibration.usable:
            return None  # le modèle calibré (base + froid + chaud) remplace la moyenne mesurée
        return stats.observed_base(self.con, self.profile.consumption)

    def car_place(self) -> Place | None:
        st = latest_state(self.con)
        if not st or not st.lat or not st.lon:
            return None
        spot = Place(st.lat, st.lon, "position de la voiture")
        if _COARSE.get():   # garée à la maison, elle y reste : le GPS peut tomber dans le carreau d'à côté
            home = self._home_spot()
            if home and haversine_km(spot.lat, spot.lon, home.lat, home.lon) < 0.3:
                spot = replace(spot, lat=home.lat, lon=home.lon)
        return _rough(spot)

    def home_place(self) -> Place | None:
        return _rough(self._home_spot())

    def _home_spot(self) -> Place | None:
        """La maison : lat et lon, sinon l'adresse géocodée. Sans rien de réglé : aucune (tout le reste s'en passe),
        sauf avec la voiture de démonstration, qui a la sienne à Grenoble (sinon elle s'affichait « à 483 km » d'une
        adresse d'exemple, revue d'usage du 16/12/2026)."""
        h = self.cfg["home"]
        if h.get("lat") and h.get("lon"):
            return Place(h["lat"], h["lon"], h.get("address") or "maison")
        if not h.get("address"):
            if self.cfg["vehicle"]["provider"] == "demo":
                from . import demo
                return Place(demo.HOME[0], demo.HOME[1], demo.HOME_LABEL)
            return None
        # géocodée une fois par processus (appelée à chaque relevé, plan, préchauffage...)
        if self._home is None or self._home[0] != h["address"]:
            miss = getattr(self, "_home_miss", None)
            if miss and miss[0] == h["address"] and _time.monotonic() - miss[1] < 300:
                return None   # introuvable il y a moins de 5 min : pas un géocodage à chaque appel
            g = self.geocode_fn(h["address"])
            place = Place(g[0], g[1], g[2]) if g else None
            if place is None:
                self._home_miss = (h["address"], _time.monotonic())
                return None  # on retentera : panne réseau passagère
            self._home = (h["address"], place)
        return self._home[1]

    def is_at_home(self) -> bool:
        car, home = self.car_place(), self.home_place()
        if not car or not home:
            return bool(home) and not car  # pas de GPS : on suppose la maison
        return haversine_km(car.lat, car.lon, home.lat, home.lon) < 0.3

    def place(self, query: str | None) -> Place | None:
        if not query or query in ("voiture", "car"):
            return self.car_place() or self.home_place()
        if query in ("maison", "home"):
            return self.home_place()
        g = self.geocode_fn(query)
        return _rough(Place(g[0], g[1], g[2])) if g else None

    # ---- planification ------------------------------------------------------
    def plan(self, dest: str, depart: datetime | None = None, origin: str | None = None,
             soc: float | None = None, round_trip: bool = False, after: str | None = None, leaving: float | None = None):
        o = self.place(origin)
        d = self.place(dest)
        if not o or not d:
            raise ValueError("adresse introuvable : " + (dest if not d else origin or "origine"))
        depart = depart or datetime.now(self.tz) + timedelta(minutes=10)
        if depart.tzinfo is None:
            depart = depart.replace(tzinfo=self.tz)
        stale = None
        if soc is None:
            soc, st = self.soc_now()
            stale = self._stale_note(st)
        p = plan_trip(self.con, self.profile, self.rules, o, d, depart.astimezone(self.tz), soc,
                      self.cfg["planning"], self.route_fn, self.temp_fn, self.cfg["home"],
                      at_home=(origin in (None, "maison", "home", "voiture") and self.is_at_home()),
                      observed_kwh_100=self.observed_kwh_100(), round_trip=round_trip, after=after, leaving=leaving)
        if stale:
            p.advice.insert(0, stale)
        return p

    def _stale_note(self, st: VehicleState | None, max_h: float = 6) -> str | None:
        """« % relevé il y a 14 h » : un plan bâti sur un vieux chiffre doit le dire."""
        if not st or st.soc is None:
            return None
        ref = st.data_ts or st.ts
        try:
            t = datetime.fromisoformat(ref.replace("Z", "+00:00"))
        except ValueError:
            return None
        t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        h = (datetime.now(timezone.utc) - t).total_seconds() / 3600
        if h <= max_h:
            return None
        return f"batterie relevée il y a {h:.0f} h ({st.soc:.0f} %) : le chiffre a pu changer"

    def nearby(self, where: str | tuple[float, float], radius_km=15, soc_from=None, soc_to=80, mode="auto",
               min_kw=0, limit=15, **filters):
        if isinstance(where, tuple):
            lat, lon = where
        else:
            p = self.place(where)
            if not p:
                raise ValueError("adresse introuvable")
            lat, lon = p.lat, p.lon
        if soc_from is None:
            soc_from = self.soc_now()[0] or 20
        req = ChargeRequest(*price_window(float(soc_from), float(soc_to)), datetime.now(self.tz), mode)
        return near(self.con, lat, lon, radius_km, self.profile, self.rules, req, min_kw=min_kw, limit=limit,
                    time_value_eur_h=self.cfg["planning"]["time_value_eur_h"], **filters)

    # ---- alertes trajets ----------------------------------------------------
    def agenda_plans(self):
        """(trajet, plan) pour l'agenda ET les trajets déclarés dans la question de la semaine."""
        return [(t, t["plan"]) for t in self.upcoming_trip_list(self.cfg["planning"]["horizon_h"]) if "plan" in t]

    def check_agenda_and_alert(self, now: datetime | None = None) -> list[str]:
        """Un trajet que la batterie ne permet pas : dit la veille, 12 h puis 3 h avant. Ce qui tomberait la nuit attend 7 h,
        sauf un départ à moins de 3 h : il sonne s'il n'a encore rien dit, sinon il arrive sans bruit. Un départ d'avant 10 h dont
        rien n'a été dit (la batterie est tombée après le rappel de la veille) se dit tout de suite, sans bruit ; noté dans
        l'heure, il sonne : le téléphone est encore dans ta main (contre-relecture du 24/12/2026)."""
        from . import nudges
        self.invalidate_trips()  # les alertes lisent toujours la liste fraîche
        trips = self.upcoming_trip_list(self.cfg["planning"]["horizon_h"], now=now)
        now = now or datetime.now(self.tz)
        dark = notify.night(now.astimezone(self.tz))
        sent = []
        url = notify.click_url(self.cfg["api"], "/#/trajets")
        insights.note_trip_days(self.con, trips, now)
        for trip in trips:
            p = trip.get("plan")
            # une invitation peut venir d'un inconnu : son titre n'arrive jamais sur ton téléphone
            if p is None or p.verdict not in ACT or trip.get("invited"):
                continue
            hours = (datetime.fromisoformat(p.depart) - now).total_seconds() / 3600
            if hours > 36:
                continue  # trop tôt : la première alerte part la veille
            stage, told = trip_stage(hours), self._warned(trip) or nudges.evening_told(self, trip, now.astimezone(self.tz))
            if self._told_elsewhere(trip, stage, now, told):
                continue
            noted = trip.get("noted_ts")
            in_hand = noted and not told and now - datetime.fromisoformat(noted) <= timedelta(hours=1)   # tu viens de le noter
            quiet = dark and hours > 3 and not in_hand
            if quiet and (told or stage != "H-12" or hours - _until_seven(now.astimezone(self.tz)) > 3):
                continue  # attend 7 h : il restera plus de 3 h pour charger
            key = trip_alert_key(trip, p, QUIET if quiet else stage)
            prio = 2 if quiet or (dark and told) else 3 if stage == "J-1" else 4 if stage == "H-12" else 5
            at = datetime.fromisoformat(p.depart)
            title = (f"{trip['title']} : {km_text(p.distance_km, trip.get('round_trip'))}, "
                     + ("départ " + (quand(at) if not trip.get("all_day") else JOURS[at.weekday()])))
            body = p.headline + ("\n" + "\n".join(p.advice) if p.advice else "")
            if notify.deliver(self.con, self.cfg["notify"], key, title, body, prio, ["electric_plug"], url, kind="trajet"):
                sent.append(title)
        return sent

    def _warned(self, trip: dict) -> bool:
        """Un message a-t-il déjà dit que ce trajet demande une recharge ? « Batterie suffisante », la veille, ne compte pas ;
        un message de nuit sans bruit non plus."""
        start = f"trip:{trip['id']}:"
        said = [r["key"][len(start):].split(":") for r in self.con.execute(
            "SELECT key FROM alert_sent WHERE substr(key, 1, ?) = ?", (len(start), start))]
        return any(s[0] in ACT and s[-1] != QUIET for s in said)

    def _told_elsewhere(self, trip: dict, stage: str, now: datetime, told: bool) -> bool:
        """Un trajet à charger faisait cinq messages, dont deux à la même minute (revue du 23/12/2026). La première alerte laisse
        la place au rappel de la veille ; celle du soir se tait quand la veille ou le rappel du soir l'a déjà dit."""
        from . import nudges
        now = now.astimezone(self.tz)
        dep = datetime.fromisoformat(trip["depart"]).astimezone(self.tz)
        eve = nudges.trip_alerts(self)["eve_at"] if trip.get("reminded") else None
        if stage == "J-1":
            at = datetime.combine(dep.date() - timedelta(days=1), nudges._hm(eve), self.tz) if eve else None
            noted = trip.get("noted_ts")   # noté après l'heure du rappel : il ne partira pas, l'alerte garde sa place
            return bool(at) and not (noted and datetime.fromisoformat(noted) >= at)
        if stage != "H-12":
            return False
        if told and self.con.execute("SELECT 1 FROM alert_sent WHERE key IN (?, ?)",
                                     (f"veille:{trip['id']}", f"veille:{trip['id']}:{trip['depart']}")).fetchone():
            return True
        if nudges.evening_told(self, trip, now):
            return True
        said = db.get_meta(self.con, f"evening:{now.date().isoformat()}")
        at = datetime.combine(now.date(), nudges._hm(nudges.evening_time(self)), self.tz)
        return bool(nudges.evening_heard(self) and not said and timedelta() <= at - now < timedelta(hours=1))

    def weekly_tick(self):
        return weekly.tick(self)

    def reminders_tick(self, now: datetime | None = None):
        from . import nudges
        return notify.send_due(self.con, self.cfg["notify"], now=now, click=notify.click_url(self.cfg["api"]), api=self.cfg["api"],
                               check=lambda cond, r: nudges.check(self, cond, r, now))

    def eve_tick(self):
        from . import nudges
        return nudges.eve_tick(self)

    def evening_tick(self):
        from . import nudges
        return nudges.evening_tick(self)

    def forget_old_reminders(self) -> None:
        """Les rappels de stationnement écrits par une version d'avant le 20/12/2026 (« …:j2 ») partiraient en double."""
        for r in notify.pending(self.con, "parking:"):
            if not re.fullmatch(r"parking:\d{12}:\d{8}", r["key"]):
                self.con.execute("UPDATE reminder SET cancelled=1 WHERE key=?", (r["key"],))
        self.con.commit()

    def _check_vehicle_alerts(self, st: VehicleState, now: datetime | None = None) -> None:
        n, now = self.cfg["notify"], now or datetime.now(self.tz)
        sess = session.open_session(self.con)
        told = sess and self.con.execute("SELECT 1 FROM alert_sent WHERE key=?", (f"sess{sess['id']}:lente",)).fetchone()
        if not told and detect_stall(history(self.con, 2)):   # déjà dit avec la vitesse (« Charge très lente ») : pas deux fois
            notify.deliver(self.con, n, f"stall:{st.ts[:13]}", "La charge ne démarre pas",
                           f"La voiture se dit en charge, mais la batterie reste à {st.soc:.0f} % depuis 20 min. Essaie une "
                           "autre prise ou une autre borne.", 5, ["warning"], kind="anomalie")
        if st.soc is not None and st.soc < n["low_soc_pct"] and not st.plugged:
            notify.deliver(self.con, n, f"low:{self._day(now)}", f"Batterie à {st.soc:.0f} %", "La voiture n'est pas branchée.",
                           self._calm(now, 4), ["battery"], kind="batterie_basse")

    # ---- bornes -------------------------------------------------------------
    def refresh_chargers(self, kinds=("statique", "dynamique", "tarifs")):
        """Téléchargement et import d'un bloc (ligne de commande, tests). Le serveur passe par la version async."""
        i = self.cfg["irve"]
        rep = irve.refresh(self.con, self.cfg.data_dir, kinds, i.get("urls") or {}, i.get("datasets"))
        return self._after_chargers(rep)

    async def refresh_chargers_async(self, kinds=("statique", "dynamique", "tarifs")):
        """Le téléchargement (130 Mo pour la base complète) dans un fil à part, l'import dans un processus à part : le serveur
        répond pendant ce temps (revues du 16 et du 23/12/2026) et la mémoire de l'import est rendue."""
        if self.root is not self:   # les bornes sont communes : une seule base, un seul import
            return await self.root.refresh_chargers_async(kinds)
        i = self.cfg["irve"]
        async with self._charger_lock:   # jamais deux téléchargements dans les mêmes fichiers
            fetched = await asyncio.to_thread(irve.fetch, self.cfg.data_dir, kinds, i.get("urls") or {},
                                              i.get("datasets"))
            return self._after_chargers(await asyncio.to_thread(irve.load_apart, self.cfg.db_path, fetched))

    def watched_stations(self, km: float = 2.0, limit: int = 40) -> list[str]:
        """Les bornes dont l'affluence t'intéresse : tes favorites, et les plus proches de chez toi, de tes lieux et de
        tes trajets notés. Tout le pays pèserait des centaines de Mo pour rien."""
        ids = list(favorites.ranks(self.con))
        h = self.cfg["home"]
        spots = [(h.get("lat"), h.get("lon"))] + [tuple(r) for r in self.con.execute(
            "SELECT lat, lon FROM place UNION SELECT lat, lon FROM planned_trip WHERE depart_ts >= ?",
            (datetime.now(timezone.utc).isoformat(),))]
        for lat, lon in spots:
            if lat is None or lon is None:
                continue
            dlat, dlon = km / 111, km / 78
            close = sorted((haversine_km(lat, lon, r["lat"], r["lon"]), r["id_station"]) for r in
                           db.stations_in_bbox(self.con, lon - dlon, lat - dlat, lon + dlon, lat + dlat))
            ids += [sid for d, sid in close[:limit] if d <= km]
        return list(dict.fromkeys(ids))

    def _after_chargers(self, rep: dict) -> dict:
        if isinstance(rep.get("dynamique"), dict):
            observatory.lift_reports(self.con, datetime.now(timezone.utc))
            observatory.note_busy(self.con, self.watched_stations(), datetime.now(self.tz))
        bad = rep.get("statique")
        if isinstance(bad, str):
            log.warning("base des bornes : %s", security.safe(bad)[:300])   # le détail au journal, pas sur ton téléphone
            if self.station_count() == 0:
                title = "Base des bornes pas encore téléchargée"
                body = f"La base des bornes n'a pas pu être téléchargée : nouvel essai dans {STATIC_RETRY_MIN} min."
            else:
                title = "Base des bornes non mise à jour"
                body = "Le téléchargement de la nuit a échoué. Les bornes d'hier restent en place."
            notify.deliver(self.con, self.cfg["notify"], f"irve-static:{datetime.now(self.tz):%Y-%m-%d}", title, body, 2, ["warning"],
                           kind="systeme")
        bad = rep.get("tarifs")
        if isinstance(bad, str) and "source introuvable" not in bad and notify.once(self.con, f"irve-tarifs:{datetime.now(self.tz):%Y-%m-%d}"):
            log.warning("tarifs non mis à jour, ceux d'hier restent en place : %s", bad[:300])
        return rep

    def checkin(self, id_station: str, status: str, observed_kw=None, price_seen=None, note=None,
                source="moi", id_pdc: str | None = None):
        self.con.execute("INSERT INTO checkin(id_station, ts, status, observed_kw, price_seen, note, source, id_pdc) "
                         "VALUES(?,?,?,?,?,?,?,?)",
                         (id_station, datetime.now(timezone.utc).isoformat(timespec="seconds"), status,
                          observed_kw, price_seen, note, source, id_pdc))
        self.con.commit()
