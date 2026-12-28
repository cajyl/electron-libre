"""La limite de charge (22/12/2026, d'après l'écran « Battery settings » de My Renault) : la limite conseillée et pourquoi,
ce que donne chaque palier, et les deux pièges : une limite plus haute que l'objectif (la voiture ne s'arrête pas là) et
une limite plus basse que ce qu'il faut pour le prochain trajet (elle s'arrête trop tôt)."""

import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from chargeplan import db, insights, limits, session
from chargeplan.api import create_app
from chargeplan.optimize import Need
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)
from .test_v3 import car  # noqa: F401

P = ZoneInfo("Europe/Paris")
T0 = datetime(2027, 1, 12, 20, 30, tzinfo=P)
AC = (46.0400, 2.0880)   # borne d'essai sans prise rapide, 22 kW en alternatif


def releve(svc, t, soc=54.0, plug=1, etat=1.0, km=220.0):  # noqa: F811
    ts = t.astimezone(timezone.utc).isoformat(timespec="seconds")
    st = VehicleState(ts=ts, data_ts=ts, soc=soc, plug=plug, charge_state=etat, autonomy_km=km, lat=AC[0], lon=AC[1])
    store_state(svc.con, st)
    session.on_vehicle_state(svc, st, t)
    return st


def limite(svc, pct):  # noqa: F811
    db.set_meta(svc.con, "vehicle:limit", str(pct))


def besoin(svc, soc, titre="Mer (317 km)", dans_h=12):  # noqa: F811
    svc.upcoming_need = lambda hours=None: Need(float(soc), T0 + timedelta(hours=dans_h), titre)


# ---------------------------------------------------------------- le conseil

def test_au_quotidien_80(svc):  # noqa: F811
    releve(svc, T0, plug=0, etat=0.0)
    a = limits.advice(svc, T0)
    assert a["pct"] == 80 and "quotidien" in a["why"]


@pytest.mark.parametrize("faut, conseil", [(62, 80), (81, 85), (95, 95), (99, 100)])
def test_un_trajet_releve_le_conseil(svc, faut, conseil):  # noqa: F811
    releve(svc, T0, plug=0, etat=0.0)
    besoin(svc, faut)
    a = limits.advice(svc, T0)
    assert a["pct"] == conseil
    assert ("Mer (317 km)" in a["why"] and f"{faut} %" in a["why"]) == (conseil > 80)


def test_en_charge_le_conseil_est_l_objectif_affiche(svc):  # noqa: F811
    limite(svc, 100)
    releve(svc, T0)
    s = session.current(svc)["advice"]
    a = limits.advice(svc, T0)
    assert (a["pct"], a["why"]) == (s["target_soc"], s["target_reason"])


def test_objectif_deja_atteint_ne_devient_pas_un_conseil(svc):  # noqa: F811
    """À 91 %, l'objectif de la charge vaut 91 (« déjà atteint ») : le conseil reste celui de tous les jours."""
    limite(svc, 100)
    releve(svc, T0, soc=91)
    assert limits.advice(svc, T0)["pct"] == 80


# ---------------------------------------------------------------- les paliers

def test_les_paliers(svc):  # noqa: F811
    limite(svc, 100)
    releve(svc, T0)
    v = limits.view(svc, T0)
    assert (v["limit"], v["min"], v["max"], v["step"], v["soc"], v["charging"]) == (100, 55, 100, 5, 54.0, True)
    assert [o["pct"] for o in v["options"]] == list(range(55, 101, 5))
    par = {o["pct"]: o for o in v["options"]}
    assert par[80]["km"] == pytest.approx(220 / 54 * 80, abs=1)
    # l'heure du palier conseillé est celle affichée partout ailleurs, et les heures montent
    assert par[80]["at"] == session.current(svc)["advice"]["eta_target"]
    heures = [datetime.fromisoformat(o["at"]) for o in v["options"]]
    assert heures == sorted(heures) and heures[-1] > heures[0]


def test_sans_courant_aucune_heure(svc):  # noqa: F811
    limite(svc, 80)
    releve(svc, T0, plug=0, etat=0.0)
    v = limits.view(svc, T0)
    assert not v["charging"] and all(o["at"] is None for o in v["options"]) and v["options"][-1]["km"]


def test_palier_deja_depasse(svc):  # noqa: F811
    limite(svc, 100)
    releve(svc, T0, soc=66)
    par = {o["pct"]: o for o in limits.view(svc, T0)["options"]}
    assert par[65]["at"] is None and par[65]["reached"] and not par[70]["reached"] and par[70]["at"]


def test_batterie_presque_vide_pas_de_km_inventes(svc):  # noqa: F811
    releve(svc, T0, soc=4, km=10, plug=0, etat=0.0)
    assert all(o["km"] is None for o in limits.view(svc, T0)["options"])


# ---------------------------------------------------------------- les deux pièges

def test_limite_plus_haute_que_l_objectif(svc):  # noqa: F811
    limite(svc, 100)
    releve(svc, T0)
    assert "ira jusqu'à 100 %, ta limite" in insights.brief(svc, T0)["detail"]
    limite(svc, 80)
    session.readvise(svc, T0)
    assert "ta limite" not in insights.brief(svc, T0)["detail"]


def test_objectif_atteint_dit_que_ca_continue(svc):  # noqa: F811
    limite(svc, 100)
    releve(svc, T0)
    releve(svc, T0 + timedelta(hours=3), soc=80)
    msg = next(m for t, m, *_ in svc.sent if t == "80 % atteints")
    assert "continue jusqu'à 100 %" in msg


def test_objectif_passe_on_vise_la_limite(svc):  # noqa: F811
    """À 2 h du matin, elle charge toujours : plus de « 80 % vers 23 h 51 », mais la limite et son heure."""
    limite(svc, 100)
    releve(svc, T0)
    t = T0 + timedelta(hours=4)
    releve(svc, t, soc=85)
    a = session.current(svc, t)["advice"]
    assert a["target_soc"] == 100 and datetime.fromisoformat(a["eta_target"]) > t
    assert insights.brief(svc, t)["title"].startswith("En charge : 100 % vers")
    assert limits.advice(svc, t)["pct"] == 80   # viser la limite n'est pas un conseil


def test_limite_trop_basse_pour_le_trajet(svc):  # noqa: F811
    """95 % demandés demain, limite à 80 : la voiture s'arrêterait à 80 sans que rien ne prévienne."""
    limite(svc, 80)
    besoin(svc, 95)
    releve(svc, T0)
    adv = session.current(svc)["advice"]
    assert adv["target_soc"] == 95 and any("s'arrêtera à 80 %" in w for w in adv["warnings"])
    b = insights.brief(svc, T0)
    assert b["tone"] == "warn" and "s'arrêtera à 80 %" in b["title"] and "95 %" in b["detail"]
    limite(svc, 95)
    session.readvise(svc, T0)
    assert not session.current(svc)["advice"]["warnings"] and insights.brief(svc, T0)["tone"] == "charge"


def test_arretee_a_sa_limite_mais_il_en_faut_plus(svc):  # noqa: F811
    limite(svc, 80)
    besoin(svc, 95)
    releve(svc, T0)
    releve(svc, T0 + timedelta(hours=3), soc=80, etat=0.2)
    b = insights.brief(svc, T0 + timedelta(hours=3))
    assert b["tone"] == "warn" and "95 %" in b["detail"]


# ---------------------------------------------------------------- la limite relue dans la voiture, et l'API

def test_api(svc, car, monkeypatch):  # noqa: F811
    limite(svc, 100)
    releve(svc, datetime.now(P), plug=0, etat=0.0)
    lues = []

    async def lire():
        lues.append(1)
        return 90
    car.get_limit = lire
    c = TestClient(create_app(svc))
    d = c.get("/api/v1/charge/limit").json()
    assert d["limit"] == 100 and d["advised"]["pct"] == 80 and not lues     # sans rien demander à la voiture
    assert c.get("/api/v1/charge/limit?fresh=true").json()["limit"] == 90 and lues == [1]
    assert c.get("/api/v1/charge/limit?fresh=true").json()["limit"] == 90 and lues == [1]   # pas deux fois par minute
    assert c.get("/api/v1/glance").json()["limit_advice"]["pct"] == 80


def test_api_voiture_muette(svc, car):  # noqa: F811
    limite(svc, 85)

    async def lire():
        raise RuntimeError("endort")
    car.get_limit = lire
    r = TestClient(create_app(svc)).get("/api/v1/charge/limit?fresh=true")
    assert r.status_code == 200 and r.json()["limit"] == 85


def test_api_voiture_sans_limite(svc):  # noqa: F811
    assert TestClient(create_app(svc)).get("/api/v1/charge/limit").status_code == 409


def test_relue_au_branchement(svc, car):  # noqa: F811
    """Changée dans My Renault ou dans la voiture : nos heures et nos alertes partiraient d'une vieille limite."""
    limite(svc, 100)
    svc.cfg["vehicle"]["provider"] = "renault"
    lues = []

    async def lire():
        lues.append(1)
        return 80
    car.get_limit = lire
    t = datetime.now(P)

    def st(m, plug):
        ts = (t + timedelta(minutes=m)).astimezone(timezone.utc).isoformat(timespec="seconds")
        return VehicleState(ts=ts, data_ts=ts, soc=54.0, plug=plug, charge_state=1.0 if plug else 0.0, lat=AC[0], lon=AC[1])

    async def suite():
        await svc._read(st(-20, 0), car)
        assert not lues
        await svc._read(st(-10, 1), car)
        await svc._read(st(-5, 1), car)
    asyncio.run(suite())
    assert lues == [1] and db.get_meta(svc.con, "vehicle:limit") == "80"
