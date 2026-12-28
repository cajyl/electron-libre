"""Demande du 23/12/2026 : voir les coûts hors taxe quand on a une société qui récupère la TVA. Tout reste compté TTC."""

from datetime import datetime

import pytest

from fastapi.testclient import TestClient

from chargeplan import api_v1, favorites, insights, money, monthly, session
from chargeplan.api import create_app
from chargeplan.optimize import _deadline
from chargeplan.pricing import parse_structured
from chargeplan.service import Service

from .test_alarme import T0, releve
from .test_bornes_et_alertes import _near, coin  # noqa: F401
from .test_v2 import svc  # noqa: F401  (fixture réutilisée)
from .test_v4 import EASYCHARGE
from .test_vraie_charge import P


@pytest.fixture(autouse=True)
def ttc():
    money.configure(ht=False, rate=20)
    yield
    money.configure(ht=False, rate=20)


def test_ecriture():
    assert money.eur(0.35) == "0,35 €" and money.eur(None) == "?" and money.eur(0.1, 3) == "0,100 €"
    money.configure(ht=True)
    assert money.eur(0.35) == "0,29 € HT" and money.eur(12.4) == "10,33 € HT"
    assert money.quoted("0,49 €/kWh le plus souvent") == "0,49 €/kWh le plus souvent (prix TTC)"
    assert money.quoted("frais : 0,08 € HT/min") == "frais : 0,08 € HT/min" and money.quoted("fermée la nuit") == "fermée la nuit"
    money.configure(rate=8.5)
    assert money.eur(1.085) == "1,00 € HT"


def test_reglage_garde_et_donne_aux_applis(svc, monkeypatch):  # noqa: F811
    assert api_v1.glance(svc, T0).prices.ht is False
    svc.set_prices_ht(True)
    assert api_v1.glance(svc, T0).prices.model_dump() == {"ht": True, "vat_rate": 20.0}
    money.configure(ht=False)
    monkeypatch.setattr("chargeplan.service.db.connect", lambda *_p: svc.con)
    Service(svc.cfg)                      # au redémarrage, le réglage est relu
    assert money.is_ht()
    insights.set_prefs(svc.con, nickname="Zoé")   # un autre réglage de la voiture n'y touche pas
    assert insights.get_prefs(svc.con)["prices_ht"] is True


def test_les_montants_de_l_api_restent_ttc_les_phrases_changent(coin, monkeypatch):  # noqa: F811
    async def fresh(*_a, **_k):
        return False
    monkeypatch.setattr(favorites, "refresh_if_stale_async", fresh)
    cher = lambda: next(x for x in _near(coin, kind="dc", sort="proche") if x["id_station"] == "FRCHER")  # noqa: E731
    before = cher()
    coin.set_prices_ht(True)
    assert cher()["eur_kwh"] == before["eur_kwh"] == pytest.approx(0.79) and cher()["eur"] == before["eur"]
    plan = coin.nearby((46.611, 1.700), radius_km=5, soc_from=30, soc_to=80, limit=9)
    e = next(e for e in plan if e["id_station"] == "FRCHER")
    assert e["price"]["detail"].startswith(f"énergie {money.eur(e['eur'])} + ") and "€ HT" in e["price"]["detail"]


def test_la_charge_en_cours_se_reecrit_aussitot(svc, monkeypatch):  # noqa: F811
    releve(svc, T0, 53, 1.0)
    sess = session.open_session(svc.con)
    seen = []
    monkeypatch.setattr(session, "readvise", lambda s, now=None: seen.append(money.is_ht()))
    c = TestClient(create_app(svc, with_jobs=False))
    r = c.post("/api/v1/settings", json={"prices_ht": True}).json()
    assert r["prices"] == {"ht": True, "vat_rate": 20.0} and seen == [True] and sess
    assert c.get("/api/home").json()["prices"]["ht"] is True
    assert c.post("/api/v1/settings", json={}).json()["prices"]["ht"] is True      # un autre réglage n'y touche pas
    assert c.post("/api/v1/settings", json={"prices_ht": False}).json()["prices"]["ht"] is False


def test_raison_de_l_heure_limite():
    start = datetime(2027, 1, 12, 21, 0, tzinfo=P)
    limite = lambda: _deadline(parse_structured(EASYCHARGE), start, datetime(2027, 1, 13, 2, 33, tzinfo=P))  # noqa: E731
    at, ttc = limite()
    money.configure(ht=True)
    assert limite()[0] == at and "€ HT/min" in limite()[1] and "€/min" in ttc and "HT" not in ttc


def test_bilan(svc):  # noqa: F811
    r = {"km": 1200, "kwh_100": 18.2, "sessions": 6, "kwh_charged": 210.0, "eur": 60.0, "eur_kwh": 0.3, "bad": [{"what": "x", "eur": 1.2}],
         "overstay_eur": 1.2, "good": []}
    assert "environ 60,00 € (0,300 €/kWh)" in monthly.summary_text(r)
    money.configure(ht=True)
    t = monthly.summary_text(r)
    assert "environ 50,00 € HT (0,250 € HT/kWh)" in t and "1,00 € HT perdus" in t
