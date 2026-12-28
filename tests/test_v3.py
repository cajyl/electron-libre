"""v0.3 : préchauffage, conso réelle par température, bilan mensuel, tarif saisi depuis la carte."""

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from chargeplan import comfort, monthly, notify, session, stats
from chargeplan.api import create_app
from chargeplan.chargers import ChargeRequest, evaluate_station
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import _state, svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")


class FakeCar:
    supports_hvac = True
    supports_limit = True

    def __init__(self):
        self.hvac = []

    async def hvac_start(self, temperature=21.0):
        self.hvac.append(temperature)

    async def fetch(self):
        return None


@pytest.fixture
def car(svc):  # noqa: F811
    c = FakeCar()
    svc.provider = lambda: c
    return c


# ---------------------------------------------------------------- préchauffage

def test_duree_selon_temperature(svc):  # noqa: F811
    cfg = svc.cfg["comfort"]
    assert comfort.lead_minutes(-6, cfg)[0] == 30
    assert comfort.lead_minutes(2, cfg)[0] == 20
    assert comfort.lead_minutes(18, cfg)[0] is None
    assert comfort.lead_minutes(30, cfg)[0] == 10 and "clim" in comfort.lead_minutes(30, cfg)[1]


def test_depart_programme_puis_lance(svc, car):  # noqa: F811
    now = datetime.now(P).replace(second=0, microsecond=0)
    comfort.add_departure(svc, now + timedelta(hours=1), "Boulot")
    acts = [a for a in comfort.upcoming(svc) if a["status"] == "pending"]
    assert len(acts) == 1
    due = datetime.fromisoformat(acts[0]["due_ts"])
    assert due == (now + timedelta(minutes=40)).astimezone(timezone.utc)  # 2 °C : 20 min avant
    ask = notify.pending(svc.con, acts[0]["key"])
    assert ask and [a["label"] for a in json.loads(ask[0]["actions"])] == ["Pas cette fois", "Lancer maintenant"]
    import asyncio
    assert asyncio.run(comfort.run_due(svc, due - timedelta(minutes=1))) == []
    assert asyncio.run(comfort.run_due(svc, due + timedelta(minutes=1))) == [acts[0]["key"]]
    assert car.hvac == [21]
    assert any("Chauffage lancé pour Boulot" in t for t, *_ in svc.sent)


def test_pas_cette_fois_et_temps_doux(svc, car):  # noqa: F811
    now = datetime.now(P)
    comfort.add_departure(svc, now + timedelta(hours=2))
    key = comfort.upcoming(svc)[0]["key"]
    comfort.skip(svc, key)
    import asyncio
    asyncio.run(comfort.run_due(svc, datetime.now(timezone.utc) + timedelta(hours=3)))
    assert car.hvac == []
    svc.temp_fn = lambda lat, lon, when: 18.0
    comfort.add_departure(svc, now + timedelta(hours=3))
    assert len([a for a in comfort.upcoming(svc) if a["status"] == "pending"]) == 0


# ---------------------------------------------------------------- conso réelle

def _drive(con, start, km, kwh100, temp, kmh=60, soc0=80.0, usable=87.0, mileage0=10000.0):
    """Écrit les relevés d'un trajet : départ, milieu, arrivée, puis arrêt."""
    hours = km / kmh
    kwh = km * kwh100 / 100
    soc1 = soc0 - kwh / usable * 100
    pts = [(0, 0, soc0), (hours / 2, km / 2, (soc0 + soc1) / 2), (hours, km, soc1), (hours + 0.5, km, soc1)]
    for h, k, s in pts:
        store_state(con, VehicleState(ts=(start + timedelta(hours=h)).isoformat(), soc=s, plug=0,
                                      mileage_km=mileage0 + k, lat=46.607, lon=1.693, outside_temp=temp))
    return mileage0 + km


def test_calibration_retrouve_base_et_effet_du_froid(svc):  # noqa: F811
    t = datetime.now(timezone.utc) - timedelta(days=20)
    m = 10000.0
    # vérité terrain synthétique : 17 kWh/100 à 20 °C, +2 % par degré sous 15 °C
    for i, temp in enumerate([20, 18, 22, 10, 5, 0, -3, 2, 19, 8]):
        k = 17 * (1 + max(0, 15 - temp) * 0.02)
        m = _drive(svc.con, t + timedelta(days=i), 60, k, temp, mileage0=m)
    stats.extract_drives(svc.con, 87)
    bins = {b["label"]: b for b in stats.by_temperature(svc.con)}
    assert bins["15 à 20 °C"]["kwh_100"] == pytest.approx(17, abs=0.3)
    assert bins["< 0 °C"]["kwh_100"] == pytest.approx(17 * 1.36, abs=0.4)
    cal = stats.calibrate(svc.con)
    assert cal.usable and cal.base_kwh_100 == pytest.approx(17, abs=0.3)
    assert cal.cold_per_deg == pytest.approx(0.02, abs=0.003)
    svc.apply_calibration()
    assert svc.profile.consumption.reference_kwh_100 == pytest.approx(17, abs=0.3)
    assert svc.observed_kwh_100() is None  # le modèle calibré remplace la moyenne brute


# ---------------------------------------------------------------- tarif saisi + bilan

def test_tarif_saisi_depuis_la_carte_et_bilan(svc):  # noqa: F811
    c = TestClient(create_app(svc, with_jobs=False))
    sid = "FRQWCVALMONT"
    svc.con.execute("INSERT INTO station(id_station, name, address, operator, enseigne, lat, lon, max_kw, max_ac_kw, "
                    "max_dc_kw, has_ac, has_dc, has_t2, has_ccs, has_chademo, n_pdc, tarif_ids) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (sid, "Valmont rue de la Mairie", "3 rue de la Mairie", "Qwello", "Qwello", 46.6115, 1.6935,
                     22, 22, 0, 1, 0, 1, 0, 0, 1, "[]"))
    svc.con.execute("INSERT INTO station_rtree SELECT id, lon, lon, lat, lat FROM station WHERE id_station=?", (sid,))
    svc.con.commit()
    r = c.post(f"/api/my-tariff/{sid}", json={"eur_kwh": 0.35, "eur_min": 0.02, "time_from": "08:00",
                                               "time_to": "20:00"})
    assert r.json() == {"ok": True}
    assert c.get(f"/api/my-tariff/{sid}").json()["eur_kwh"] == 0.35
    row = svc.con.execute("SELECT * FROM station WHERE id_station=?", (sid,)).fetchone()
    ev = evaluate_station(svc.con, row, svc.profile, svc.rules,
                          ChargeRequest(30, 80, datetime(2026, 12, 6, 22, 0, tzinfo=P), "ac"))
    assert ev["price"]["source"] == "manuel" and ev["eur_kwh"] == pytest.approx(0.35, abs=0.005)

    # session à Valmont branchée à 22 h, débranchée à 9 h 30 : 90 min après l'heure limite
    start = datetime(2026, 12, 6, 22, 0, tzinfo=P)
    session.on_vehicle_state(svc, _state(30, 1, lat=46.6115, lon=1.6935), start)
    s = session.current(svc)
    assert s["id_station"] == sid and s["advice"]["unplug_by"].startswith("2026-12-07T08:00")
    session.on_vehicle_state(svc, _state(80, 1, cs=0.2, lat=46.6115, lon=1.6935), start + timedelta(hours=7))
    session.on_vehicle_state(svc, _state(80, 0, cs=0.0, lat=46.6115, lon=1.6935), start + timedelta(hours=11, minutes=30))
    rep = monthly.report(svc, 2026, 12)
    assert rep["sessions"] == 1 and rep["eur"] > 0
    late = [b for b in rep["bad"] if "après l'heure limite" in b["what"]]
    assert late and late[0]["eur"] == pytest.approx(90 * 0.02, abs=0.05)
    assert any("économisés" in g for g in rep["good"])
    assert c.get("/bilan").status_code == 200
    assert c.get("/api/bilan", params={"m": "2026-12"}).json()["sessions"] == 1


def test_bilan_envoye_le_1er_une_seule_fois(svc):  # noqa: F811
    svc.con.execute("INSERT INTO charge_history(start_ts,end_ts,kwh,minutes) VALUES ('2026-12-05T10:00:00Z','2026-12-05T12:00:00Z',10,120)")
    first = datetime(2027, 1, 1, 9, 30, tzinfo=P)
    assert monthly.maybe_send(svc, first) == "envoyé"
    assert monthly.maybe_send(svc, first + timedelta(hours=1)) == "déjà envoyé"
    assert any(t.startswith("Bilan de décembre 2026") for t, *_ in svc.sent)
