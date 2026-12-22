"""Tâches de fond : relevé batterie, rafraîchissement des bornes, contrôle de l'agenda."""

from __future__ import annotations

import asyncio
import logging
import time
import traceback
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import security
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


async def _every(name: str, seconds_fn, fn):
    while True:
        try:
            res = fn()
            if asyncio.iscoroutine(res):
                res = await res
            log.info("%s : %s", name, _summary(res))
        except VehicleNotLinked:
            log.info("%s : %s", name, NOT_LINKED)   # un état d'attente, pas une erreur : pas de pile
        except Exception as e:  # noqa: BLE001
            log.error("tâche %s : %s", name, _trace(e))
        await asyncio.sleep(seconds_fn())


@dataclass
class VehicleWatch:
    """Où en est la boucle des relevés : heure du dernier, et le fichier de jeton Renault tel qu'on l'a vu."""
    last: float | None = None
    seen: float | None = None      # date de modification de renault.json après notre dernier passage
    waiting: bool = False          # « pas encore relié » déjà écrit au journal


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
        return "rien"
    w.last = now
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
        await vehicle_tick(svc, w)
        await asyncio.sleep(30)


def static_delay(svc: Service, now: datetime | None = None) -> float:
    """Secondes avant le prochain import de la base des bornes : la nuit (`irve.static_hour`), ou dans 10 min tant
    que la base est vide (premier téléchargement raté : réseau pas prêt, data.gouv.fr en panne)."""
    if svc.station_count() == 0:
        return STATIC_RETRY_MIN * 60
    now = now or datetime.now(svc.tz)
    target = now.replace(hour=svc.cfg["irve"]["static_hour"], minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


async def run_jobs(svc: Service):
    v = svc.cfg["vehicle"]
    i = svc.cfg["irve"]

    def dynamic_interval():
        # 10 Mo par téléchargement, sans cache HTTP possible : 15 min seulement quand ça compte
        st = svc.soc_now()[1]
        busy = st is not None and st.plugged
        return 60 * (i["dynamic_minutes_active"] if busy else i["dynamic_minutes"])

    tasks = [
        _every("dynamique", dynamic_interval, lambda: svc.refresh_chargers_async(("dynamique",))),
        _every("agenda", lambda: 2 * 3600, svc.check_agenda_and_alert),
        _every("rappels", lambda: 60, svc.reminders_tick),
        _every("semaine", lambda: 15 * 60, svc.weekly_tick),
        _every("veille", lambda: 5 * 60, svc.eve_tick),
        _every("soir", lambda: 5 * 60, svc.evening_tick),
        _every("stationnement", lambda: 10 * 60, svc.parking_tick),
        _every("confort", lambda: 5 * 60, svc.comfort_tick),
        _every("actions", lambda: 60, svc.actions_tick),
        _every("bilan", lambda: 3600, svc.monthly_tick),
        _every("sauvegarde", lambda: 30 * 60, svc.backup_tick),
        _every("conso", lambda: 24 * 3600, svc.daily_tick),
    ]
    if v["provider"] != "manual":
        tasks.append(vehicle_loop(svc))
        tasks.append(_every("historique des charges", lambda: 6 * 3600, svc.import_charge_history))

    async def static_loop():
        # base vide : import tout de suite, puis toutes les 10 min jusqu'au succès ; sinon chaque nuit
        if svc.station_count():
            await asyncio.sleep(static_delay(svc))
        while True:
            try:
                # téléchargement dans un fil à part, import dans la boucle (une seule connexion SQLite)
                log.info("statique+tarifs : %s", await svc.refresh_chargers_async(("statique", "tarifs")))
            except Exception as e:  # noqa: BLE001
                log.error("import statique : %s", _trace(e))
            await asyncio.sleep(static_delay(svc))

    tasks.append(static_loop())
    await asyncio.gather(*tasks)
