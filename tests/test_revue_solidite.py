"""Revue du 23/12/2026 : un service muet, un disque plein ou une base abîmée ne doivent jamais arrêter le reste."""

import asyncio
import collections
import socket
import sqlite3
import threading
import time
from datetime import datetime

import pytest

from chargeplan import api, drive, garage, geo, jobs, net, notify
from chargeplan.garage import Garage

from .test_garage import VRAI_ENVOI
from .test_v2 import svc  # noqa: F401  (fixture réutilisée)


@pytest.fixture
def muet():
    """Un serveur qui accepte la connexion et ne répond jamais."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(50)
    pris = []

    def garde():
        while True:
            try:
                pris.append(s.accept()[0])
            except OSError:
                return
    threading.Thread(target=garde, daemon=True).start()
    yield f"http://127.0.0.1:{s.getsockname()[1]}", pris
    s.close()
    for c in pris:
        c.close()


@pytest.fixture(autouse=True)
def net_neuf(monkeypatch):
    monkeypatch.setattr(net, "TIMEOUT_S", 0.3)
    net.PAUSED.clear()
    yield
    net.PAUSED.clear()


# ---- 5b.1
def test_un_service_muet_n_est_attendu_qu_une_fois(muet):
    url, pris = muet
    t = time.monotonic()
    for k in range(10):
        r = geo.route((46.0 + k / 100, 2.0), (46.5, 2.5), url)
        assert r.approximate
        assert geo.temperature(46.0 + k / 10, 2.0, datetime.now(), url) is None
        assert geo.weather_now(46.0 + k / 10, 2.0, url) is None
        assert geo.reverse(46.0 + k / 10, 2.0, endpoint=url + "/reverse") is None
        assert geo.geocode(f"adresse {k}", [url + "/search"]) is None
    assert time.monotonic() - t < 2 and len(pris) == 1


def test_apres_la_pause_le_service_est_redemande(muet, monkeypatch):
    url, pris = muet
    geo.reverse(46.0, 2.0, endpoint=url)
    vrai = time.monotonic
    monkeypatch.setattr(net, "clock", lambda: vrai() + net.PAUSE_S + 1)
    geo.reverse(46.0, 2.0, endpoint=url)
    assert len(pris) == 2


def test_une_adresse_introuvable_n_est_pas_une_panne(monkeypatch):
    import httpx
    appels = []

    def repond(req):
        appels.append(1)
        return httpx.Response(200, json={"features": []}) if len(appels) > 1 else httpx.Response(400, json={})
    monkeypatch.setattr(net, "client", lambda **k: httpx.Client(transport=httpx.MockTransport(repond), **k))
    monkeypatch.setattr(net, "_CLIENTS", {})
    for k in range(3):
        assert geo.geocode(f"rue {k}", ["https://adresse.exemple/search"]) is None
    assert len(appels) == 3


# ---- 4.11
def test_ntfy_muet_ne_retient_le_serveur_qu_une_fois(svc, muet, monkeypatch):  # noqa: F811
    url, pris = muet
    monkeypatch.setattr(notify, "send", VRAI_ENVOI)
    monkeypatch.setattr(notify, "_apple", None)
    svc.cfg["notify"].update(ntfy_url=url, topic="essai")
    for k in range(5):
        notify.schedule(svc.con, f"r{k}", datetime.now(svc.tz), f"Rappel {k}", "")
    t = time.monotonic()
    svc.reminders_tick()
    assert len(pris) == 1 and time.monotonic() - t < 5   # un seul essai ; le délai laisse de la marge à une machine chargée
    assert len(notify.pending(svc.con, "r")) == 5      # aucun perdu


# ---- 3.2, 5b.2
@pytest.fixture
def vite(monkeypatch):
    vrai = asyncio.sleep
    monkeypatch.setattr(jobs, "_sleep", lambda s: vrai(min(s, 60) / 20000))
    return vrai


def compte(svc, monkeypatch):  # noqa: F811
    n = collections.Counter()

    async def tour():
        n["rappels"] += 1
    monkeypatch.setattr(svc, "reminders_tick", tour)
    return n


def test_une_erreur_de_base_pendant_la_petite_question_ne_double_pas_les_taches(svc, vite, monkeypatch):  # noqa: F811
    n = compte(svc, monkeypatch)

    async def peek():
        n["petites"] += 1
        if n["petites"] <= 5:
            raise sqlite3.OperationalError("database is locked")
        return False

    async def poll():
        return None
    svc.cfg["vehicle"]["provider"] = "demo"
    monkeypatch.setattr(svc, "peek_vehicle", peek)
    monkeypatch.setattr(svc, "poll_vehicle", poll)
    monkeypatch.setattr(drive, "peek_minutes", lambda s: 1e-6)
    monkeypatch.setattr(drive, "poll_minutes", lambda s: 30)

    async def go():
        t = asyncio.create_task(jobs.garage_loop(Garage(svc)))
        await vite(0.3)
        avant = len(asyncio.all_tasks())
        await vite(0.3)
        assert n["petites"] > 6 and len(asyncio.all_tasks()) == avant < 25
        t.cancel()
    asyncio.run(go())


def test_une_liste_de_voitures_illisible_n_arrete_rien(svc, vite, monkeypatch):  # noqa: F811
    n, g = compte(svc, monkeypatch), Garage(svc)
    vrai = g.sync

    def sync():
        n["sync"] += 1
        if n["sync"] == 3:
            raise sqlite3.OperationalError("disk I/O error")
        return vrai()
    monkeypatch.setattr(g, "sync", sync)

    async def go():
        t = asyncio.create_task(jobs.garage_loop(g))
        await vite(0.3)
        avant = n["rappels"]
        await vite(0.3)
        assert not t.done() and n["sync"] > 5 and n["rappels"] > avant
        t.cancel()
    asyncio.run(go())


def test_les_taches_de_fond_arretees_repartent(svc, vite, monkeypatch):  # noqa: F811
    n = collections.Counter()

    async def une_fois(s):
        n["lancées"] += 1
        if n["lancées"] < 3:
            raise RuntimeError("arrêt imprévu")
        await vite(60)
    monkeypatch.setattr(jobs, "run_jobs", une_fois)

    async def go():
        t = asyncio.create_task(jobs.supervise(svc))
        await vite(0.3)
        assert n["lancées"] == 3 and not t.done()
        t.cancel()
    asyncio.run(go())
    assert api.supervise is jobs.supervise      # c'est bien elle que le serveur lance


def test_tout_s_arrete_ensemble(svc, vite, monkeypatch):  # noqa: F811
    """Une boucle qui tombe malgré tout : ses sœurs s'arrêtent avec elle, avant que la voiture ne reparte."""
    n = compte(svc, monkeypatch)

    async def tombe(s):
        await vite(0.02)
        raise RuntimeError("boucle tombée")
    svc.cfg["vehicle"]["provider"] = "demo"
    monkeypatch.setattr(jobs, "vehicle_loop", tombe)

    async def go():
        with garage.using(None):
            with pytest.raises(BaseExceptionGroup):
                await jobs.car_jobs(svc)
        avant = n["rappels"]
        await vite(0.05)
        assert n["rappels"] == avant
    asyncio.run(go())
