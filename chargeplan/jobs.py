"""Tâches de fond : relevé batterie, rafraîchissement des bornes, contrôle de l'agenda."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta

from .service import Service

log = logging.getLogger(__name__)


def _summary(res) -> str:
    """Ce que dit le journal d'une tâche : un relevé de la voiture sans sa position ni ses heures exactes."""
    if isinstance(res, list):
        return f"{len(res)} élément(s)"
    if hasattr(res, "soc") and hasattr(res, "lat"):
        return f"{res.soc} %, {res.autonomy_km} km, branchée={res.plug}, charge={res.charge_state}"
    return str(res)


async def _every(name: str, seconds_fn, fn):
    while True:
        try:
            res = fn()
            if asyncio.iscoroutine(res):
                res = await res
            log.info("%s : %s", name, _summary(res))
        except Exception:  # noqa: BLE001
            log.exception("tâche %s", name)
        await asyncio.sleep(seconds_fn())


async def vehicle_loop(svc: Service):
    """Le relevé de la voiture à rythme variable (`drive.poll_minutes`) : 30 min au repos, 10 branchée, 5 éveillée.
    Le rythme est revu chaque demi-minute : « je prends la voiture » ou un réveil vu par un autre relevé prennent
    effet tout de suite, sans attendre la fin d'une longue attente."""
    from . import drive
    last = None
    while True:
        due = last is None or time.monotonic() - last >= 60 * drive.poll_minutes(svc)
        if due:
            last = time.monotonic()
            try:
                log.info("voiture : %s", _summary(await svc.poll_vehicle()))
            except Exception:  # noqa: BLE001
                log.exception("tâche voiture")
        await asyncio.sleep(30)


async def run_jobs(svc: Service):
    v = svc.cfg["vehicle"]
    i = svc.cfg["irve"]

    def static_interval():
        now = datetime.now(svc.tz)
        target = now.replace(hour=i["static_hour"], minute=0, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return (target - now).total_seconds()

    def dynamic_interval():
        # 10 Mo par téléchargement, sans cache HTTP possible : 15 min seulement quand ça compte
        st = svc.soc_now()[1]
        busy = st is not None and st.plugged
        return 60 * (i["dynamic_minutes_active"] if busy else i["dynamic_minutes"])

    tasks = [
        _every("dynamique", dynamic_interval, lambda: svc.refresh_chargers(("dynamique",))),
        _every("agenda", lambda: 2 * 3600, svc.check_agenda_and_alert),
        _every("rappels", lambda: 60, svc.reminders_tick),
        _every("semaine", lambda: 15 * 60, svc.weekly_tick),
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
    # import statique au démarrage si la base est vide, puis chaque nuit
    empty = svc.con.execute("SELECT COUNT(*) FROM station").fetchone()[0] == 0

    async def static_loop():
        if not empty:
            await asyncio.sleep(static_interval())
        while True:
            try:
                # volontairement dans la boucle principale : une seule connexion SQLite, accès sérialisés
                log.info("statique+tarifs : %s", svc.refresh_chargers(("statique", "tarifs")))
            except Exception:  # noqa: BLE001
                log.exception("import statique")
            await asyncio.sleep(static_interval())

    tasks.append(static_loop())
    await asyncio.gather(*tasks)
