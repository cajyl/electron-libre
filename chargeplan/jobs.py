"""Tâches de fond : relevé batterie, rafraîchissement des bornes, contrôle de l'agenda."""

from __future__ import annotations

import asyncio
import logging
import time
import traceback
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import comfort, favorites, security
from .garage import CAR, Garage, using
from .service import STATIC_RETRY_MIN, Service
from .vehicle import RenaultProvider, VehicleNotLinked

log = logging.getLogger(__name__)

NOT_LINKED = "compte Renault pas encore relié (renault-login)"


def _summary(res) -> str:
    """Ce que dit le journal d'une tâche : un relevé de la voiture sans sa position ni ses heures exactes."""
    if isinstance(res, list):
        return f"{len(res)} élément(s)"
    if hasattr(res, "soc") and hasattr(res, "lat"):
        return f"{res.soc} %, {res.autonomy_km} km, branchée={res.plug}, charge={res.charge_state}"
    return str(res)


def _trace(e: BaseException) -> str:
    """L'erreur et sa pile, sans les adresses appelées : elles portent la position de la voiture, l'identifiant du
    compte Renault, le numéro de série ou l'adresse secrète de l'agenda (revue de sécurité du 16/12/2026)."""
    return "".join(security.safe(part) for part in traceback.format_exception(e)).rstrip()


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


async def _every(name: str, seconds_fn, fn):
    car = CAR.get()
    if car is not None and car.car_id != 1:
        name = f"{name} (voiture {car.car_id})"
    while True:
        try:
            res = fn()
            if asyncio.iscoroutine(res):
                res = await res
            idle = res in (None, "rien") or isinstance(res, list) and not res   # un tour pour rien, toutes les minutes
            log.log(logging.DEBUG if idle else logging.INFO, "%s : %s", name, _summary(res))
        except VehicleNotLinked:
            log.info("%s : %s", name, NOT_LINKED)   # un état d'attente, pas une erreur : pas de pile
        except Exception as e:  # noqa: BLE001
            log.error("tâche %s : %s", name, _trace(e))
        try:
            if car is not None:
                car.garage.settle()
            wait = seconds_fn()
        except Exception as e:  # noqa: BLE001  (base illisible un instant : la boucle ne doit pas mourir avec)
            log.error("tâche %s : %s", name, _trace(e))
            wait = 60
        await _sleep(wait)


@dataclass
class VehicleWatch:
    """Où en est la boucle des relevés : heure du dernier, et le fichier de jeton Renault tel qu'on l'a vu."""
    last: float | None = None
    seen: float | None = None      # date de modification de renault.json après notre dernier passage
    waiting: bool = False          # « pas encore relié » déjà écrit au journal
    peek: float | None = None      # heure de la dernière petite question (la batterie seule)


def _mtime(path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


async def vehicle_tick(svc: Service, w: VehicleWatch, now: float | None = None) -> str:
    """Un tour de la boucle des relevés : « attente » (compte pas relié), « relevé » ou « rien ».

    Le compte relié pendant que le serveur tourne (`renault.json` apparu, ou réécrit par une reconnexion) : relevé
    au tour suivant, sous 30 s, sans attendre la fin du rythme lent (revue d'usage du 16/12/2026), sauf si un relevé
    vient de réussir (celui que fait `renault-login`)."""
    from . import drive
    now = time.monotonic() if now is None else now
    prov = svc.provider()
    cred = prov.cred_path if isinstance(prov, RenaultProvider) else None
    if cred is not None:
        m = _mtime(cred)
        if m is None:
            if not w.waiting:
                log.info("voiture : %s", NOT_LINKED)
                w.waiting = True
            w.last, w.seen = None, None
            return "attente"
        if m != w.seen:
            if w.seen is not None or w.waiting:
                # changé par quelqu'un d'autre que cette boucle : une connexion (`renault-login`)
                fresh = svc.last_ok_minutes()
                w.last = None if fresh is None or fresh >= 2 else now - fresh * 60
                log.info("voiture : compte Renault relié%s", ", relevé tout de suite" if w.last is None else "")
            w.seen, w.waiting = m, False
    if not (w.last is None or now - w.last >= 60 * drive.poll_minutes(svc)):
        every = drive.peek_minutes(svc)
        if not every or now - max(w.peek or 0, w.last) < 60 * every:
            return "rien"
        w.peek = now
        new = await svc.peek_vehicle()
        if new is not True:
            return "relevé" if new else "rien"
        log.info("voiture : du nouveau, relevé complet")
    w.last = w.peek = now
    try:
        log.info("voiture : %s", _summary(await svc.poll_vehicle()))
    except VehicleNotLinked:
        log.info("voiture : %s", NOT_LINKED)
    except Exception as e:  # noqa: BLE001
        # erreurs de Renault : le message seul, sans les adresses appelées (compte, numéro de série)
        log.warning("tâche voiture : %s", security.safe(e))
    if cred is not None:
        w.seen = _mtime(cred)   # le relevé a pu renouveler le jeton : ce n'est pas une reconnexion
    return "relevé"


async def vehicle_loop(svc: Service):
    """Le relevé de la voiture à rythme variable (`drive.poll_minutes`) : 30 min au repos, 10 branchée, 5 éveillée.
    Le rythme est revu chaque demi-minute : « je prends la voiture » ou un réveil vu par un autre relevé prennent
    effet tout de suite, sans attendre la fin d'une longue attente."""
    w = VehicleWatch()
    while True:
        try:
            await vehicle_tick(svc, w)
        except Exception as e:  # noqa: BLE001  (disque plein, base occupée : au tour suivant)
            log.error("tâche voiture : %s", _trace(e))
        await _sleep(30)


def _stocked(svc: Service) -> bool:
    """Faux pour une base neuve, ou restaurée d'une sauvegarde (elle ne garde que tes bornes) : le téléchargement part tout de suite."""
    return svc.con.execute("SELECT 1 FROM pdc LIMIT 1").fetchone() is not None


def static_delay(svc: Service, now: datetime | None = None) -> float:
    """Secondes avant le prochain import de la base des bornes : la nuit (`irve.static_hour`), ou dans 10 min tant
    que la base est vide (premier téléchargement raté : réseau pas prêt, data.gouv.fr en panne)."""
    if not _stocked(svc):
        return STATIC_RETRY_MIN * 60
    now = now or datetime.now(svc.tz)
    target = now.replace(hour=svc.cfg["irve"]["static_hour"], minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


async def car_jobs(svc: Service):
    """Les tâches propres à une voiture (la voiture en cours est la sienne : messages, liens, réglages)."""
    comfort.recover(svc)
    svc.forget_old_reminders()
    tasks = [
        _every("agenda", lambda: 30 * 60, svc.check_agenda_and_alert),
        _every("rappels", lambda: 60, svc.reminders_tick),
        _every("charge", lambda: 60, svc.charge_watch_tick),
        _every("semaine", lambda: 15 * 60, svc.weekly_tick),
        _every("veille", lambda: 5 * 60, svc.eve_tick),
        _every("soir", lambda: 60, svc.evening_tick),
        _every("stationnement", lambda: 10 * 60, svc.parking_tick),
        _every("confort", lambda: 5 * 60, svc.comfort_tick),
        _every("actions", lambda: 60, svc.actions_tick),
        _every("bilan", lambda: 3600, svc.monthly_tick),
        _every("sauvegarde", lambda: 30 * 60, svc.backup_tick),
        _every("conso", lambda: 24 * 3600, svc.daily_tick),
    ]
    if svc.cfg["vehicle"]["provider"] != "manual":
        tasks.append(vehicle_loop(svc))
        tasks.append(_every("historique des charges", lambda: 6 * 3600, svc.import_charge_history))
    async with asyncio.TaskGroup() as g:   # si l'une tombe malgré tout, les autres s'arrêtent : jamais deux jeux de tâches
        for t in tasks:
            g.create_task(t)


async def garage_loop(garage: Garage, every_s: float = 30):
    """Chaque voiture a ses tâches ; une voiture ajoutée ou retirée pendant que le serveur tourne est vue ici."""
    running: dict[int, asyncio.Task] = {}
    try:
        while True:
            try:
                garage.sync()
                for cid in [c for c, t in running.items() if garage.cars.get(c) is None or t.done()]:
                    t = running.pop(cid)
                    if t.done() and not t.cancelled() and t.exception():
                        log.error("tâches de la voiture %s arrêtées, relancées : %s", cid, _trace(t.exception()))
                    t.cancel()
                for cid, s in garage.cars.items():
                    if cid not in running:
                        with using(s):   # la tâche garde le contexte de sa création
                            running[cid] = asyncio.create_task(car_jobs(s))
            except Exception as e:  # noqa: BLE001
                log.error("liste des voitures : %s", _trace(e))
            await _sleep(every_s)
    finally:
        for t in running.values():
            t.cancel()


def dynamic_minutes(cars, now: datetime | None = None) -> float:
    """Le rythme de l'état des bornes. 10 Mo par téléchargement, sans cache HTTP possible : 15 min seulement quand ça compte,
    voiture branchée, ou en route vers une borne (28/12/2026)."""
    from . import drive
    i = cars[0].cfg["irve"]
    busy = any((st := s.soc_now()[1]) is not None and st.plugged or drive.state(s, now)["awake"] for s in cars)
    return i["dynamic_minutes_active"] if busy else i["dynamic_minutes"]


def dynamic_due(cars, last: datetime | None, now: datetime) -> bool:
    """Revu chaque minute : partir à 8 h 24 n'attend pas le téléchargement de 9 h."""
    return last is None or last > now or now - last >= timedelta(minutes=dynamic_minutes(cars, now))


async def run_jobs(svc: Service):
    garage = svc.garage or Garage(svc)
    tried: datetime | None = None

    async def dynamic_tick():
        nonlocal tried
        now = datetime.now(timezone.utc)
        last = max((t for t in (tried, favorites.last_import(svc.con)) if t), default=None)
        if not dynamic_due(list(garage.cars.values()), last, now):
            return "rien"
        tried = now   # raté, il attend son tour comme un autre
        return await svc.refresh_chargers_async(("dynamique",))

    async def static_loop():
        # base vide : import tout de suite, puis toutes les 10 min jusqu'au succès ; sinon chaque nuit
        if _stocked(svc):
            await _sleep(static_delay(svc))
        while True:
            try:
                # téléchargement dans un fil à part, import dans la boucle (une seule connexion SQLite)
                log.info("statique+tarifs : %s", await svc.refresh_chargers_async(("statique", "tarifs")))
            except Exception as e:  # noqa: BLE001
                log.error("import statique : %s", _trace(e))
            await _sleep(static_delay(svc))

    await asyncio.gather(garage_loop(garage), static_loop(),
                         _every("dynamique", lambda: 60, dynamic_tick))


async def supervise(svc: Service):
    """Les tâches de fond ne s'arrêtent jamais sans un mot : si elles tombent, le journal le dit et elles repartent."""
    while True:
        try:
            await run_jobs(svc)
        except Exception as e:  # noqa: BLE001
            log.error("tâches de fond arrêtées, relancées : %s", _trace(e))
        await _sleep(30)
