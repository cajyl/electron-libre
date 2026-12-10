"""v0.6 : l'appli (onglets Voiture, Bornes, Trajets, Bilan) et ce qu'elle demande au serveur."""

import asyncio
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from chargeplan import geo
from chargeplan.api import create_app
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)


def _client(svc):  # noqa: F811
    return TestClient(create_app(svc, with_jobs=False))


def test_l_appli_est_servie_et_les_anciens_liens_y_menent(svc):  # noqa: F811
    c = _client(svc)
    r = c.get("/")
    assert r.status_code == 200 and "/static/app/app.js" in r.text
    assert c.get("/static/app/app.js").headers["cache-control"] == "no-cache"
    assert c.get("/manifest.webmanifest").json()["display"] == "standalone"
    for old, new in (("/semaine", "/#/trajets"), ("/bilan?m=2026-12", "/?m=2026-12#/bilan"), ("/carte", "/#/bornes")):
        r = c.get(old, follow_redirects=False)
        assert r.status_code == 307 and r.headers["location"] == new


def test_accueil_en_un_appel(svc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(geo, "reverse", lambda lat, lon, **k: {"city": "Les Granges"})
    ts = datetime.now(timezone.utc) - timedelta(minutes=12)
    store_state(svc.con, VehicleState(ts=ts.isoformat(timespec="seconds"), soc=84, autonomy_km=336, plug=0,
                                      lat=46.054, lon=2.120, data_ts=ts.isoformat(timespec="seconds"), inside_temp=4))
    h = _client(svc).get("/api/home").json()
    car = h["car"]
    assert car["soc"] == 84 and car["range_km"] == 336 and car["age_min"] == 12
    assert car["away"] is True and car["place"] == "à Les Granges" and car["home_km"] > 50
    assert h["can"] == {"limit": False, "hvac": False, "horn": False, "poll": False, "demo": False}  # fournisseur manuel
    assert h["month"]["charges"] == 0 and h["session"] is None


def test_lieu_de_la_voiture(svc, monkeypatch):  # noqa: F811
    calls = []
    monkeypatch.setattr(geo, "reverse", lambda lat, lon, **k: calls.append(1) or {"city": "Valmont"})
    assert svc.place_label(46.6111, 1.6951) == "à la maison"  # maison du jeu d'essai
    svc.con.execute("INSERT INTO place(name, lat, lon) VALUES('Chalet', 45.137, 1.883)")
    assert svc.place_label(45.1375, 1.8835) == "chez Chalet"
    assert svc.place_label(46.337, 1.383) == "à Valmont" and svc.place_label(46.3371, 1.3831) == "à Valmont"
    assert len(calls) == 1  # géocodage inverse gardé en cache


def test_historique_des_charges_importe(svc):  # noqa: F811
    class Car:
        async def charges(self, days):
            return [{"chargeStartDate": "2026-12-05T22:05:00Z", "chargeEndDate": "2026-12-06T06:47:00Z",
                     "chargeStartBatteryLevel": 13, "chargeEndBatteryLevel": 83, "chargeEnergyRecovered": 55.1,
                     "chargeDuration": 522, "chargeEndStatus": "ok"},
                    {"chargeStartDate": "2026-12-05T16:30:00Z", "chargeEndDate": "2026-12-05T16:40:00Z",
                     "chargeStartBatteryLevel": 11, "chargeEndBatteryLevel": 38, "chargeEnergyRecovered": 22.65,
                     "chargeDuration": 10, "chargeEndStatus": "ok"}]

    svc.provider = lambda: Car()
    assert asyncio.run(svc.import_charge_history()) == 2
    assert asyncio.run(svc.import_charge_history()) == 2  # sans doublon
    h = _client(svc).get("/api/charges/history", params={"days": 3650}).json()
    assert [x["start_ts"][:10] for x in h] == ["2026-12-05", "2026-12-05"] and len(h) == 2
    night, fast = h
    assert night["avg_kw"] == 6.3 and not night["fast"]
    assert fast["avg_kw"] == 135.9 and fast["fast"]


def test_temperature_dehors_par_la_meteo_et_heure_du_gps(svc, monkeypatch):  # noqa: F811
    monkeypatch.setattr(geo, "reverse", lambda lat, lon, **k: None)
    calls = []
    svc.temp_fn = lambda lat, lon, when: calls.append(1) or 2.4
    now = datetime.now(timezone.utc)
    gps = (now - timedelta(hours=3)).isoformat(timespec="seconds")
    store_state(svc.con, VehicleState(ts=now.isoformat(timespec="seconds"), soc=60, lat=46.054, lon=2.120,
                                      inside_temp=4, gps_ts=gps))
    c = _client(svc)
    car = c.get("/api/home").json()["car"]
    assert car["outside_temp"] == 2.4 and car["outside_source"] == "météo"  # le Scénic ne l'envoie pas
    assert 179 <= car["gps_age_min"] <= 181
    c.get("/api/home")
    assert len(calls) == 1  # météo gardée une heure
    store_state(svc.con, VehicleState(ts=(now + timedelta(seconds=1)).isoformat(timespec="seconds"), soc=60,
                                      outside_temp=-1.0))
    assert c.get("/api/home").json()["car"]["outside_source"] == "voiture"


def test_position_manquee_on_garde_la_derniere(svc):  # noqa: F811
    svc.cfg.raw["vehicle"]["provider"] = "renault"
    old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds")
    store_state(svc.con, VehicleState(ts=old, soc=60, lat=45.894, lon=1.715, gps_ts=old))

    class Car:
        async def fetch(self):
            return VehicleState(ts=datetime.now(timezone.utc).isoformat(timespec="seconds"), soc=58, plug=0)

    svc.provider = lambda: Car()
    st = asyncio.run(svc.poll_vehicle())
    assert (st.lat, st.lon, st.gps_ts) == (45.894, 1.715, old)
