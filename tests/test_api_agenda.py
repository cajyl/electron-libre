from datetime import timedelta

from fastapi.testclient import TestClient

from chargeplan.agenda import upcoming_trips
from chargeplan.api import create_app
from chargeplan.config import Config, DEFAULTS, _merge
from chargeplan.service import Service

from .conftest import ROOT, NOW


def _svc(tmp_path, con_db):
    cfg = Config(_merge(DEFAULTS, {"data_dir": str(tmp_path), "vehicle": {"provider": "manual",
                                   "profile": str(ROOT / "profiles" / "renault_scenic_etech_87.yaml")},
                                   "api": {"token": "secret.de.test.assez.long.pour.les.tests"}}), tmp_path)
    svc = Service.__new__(Service)
    Service.__init__(svc, cfg)
    svc.con = con_db
    return svc


def test_api_carte_et_retours(tmp_path, con):
    svc = _svc(tmp_path, con)
    svc.set_soc(16)
    client = TestClient(create_app(svc, with_jobs=False))
    assert client.get("/").status_code == 200
    assert client.get("/api/vehicle").status_code == 401
    h = {"Authorization": "Bearer secret.de.test.assez.long.pour.les.tests"}
    assert client.get("/api/vehicle", headers=h).json()["state"]["soc"] == 16
    fc = client.get("/api/chargers", params={"bbox": "2.033,45.987,2.283,46.137", "mode": "dc"}, headers=h).json()
    names = {f["properties"]["id_station"] for f in fc["features"]}
    assert "FRLDLPLFR9001" in names
    r = client.post("/api/checkins", json={"id_station": "FRLDLPLFR9001", "status": "degrade", "observed_kw": 40},
                    headers=h)
    assert r.json() == {"ok": True}
    fc = client.get("/api/chargers", params={"bbox": "2.033,45.987,2.283,46.137", "mode": "dc"}, headers=h).json()
    lidl = next(f["properties"] for f in fc["features"] if f["properties"]["id_station"] == "FRLDLPLFR9001")
    assert lidl["observed_kw"] == 40 and lidl["car_avg_kw"] <= 40


ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//FR
BEGIN:VEVENT
UID:a1
DTSTART:{s1}
DTEND:{e1}
SUMMARY:Week-end chez Camille
LOCATION:Les Granges
END:VEVENT
BEGIN:VEVENT
UID:a2
DTSTART:{s1}
DTEND:{e1}
SUMMARY:Point visio
LOCATION:https://meet.google.com/abc
END:VEVENT
BEGIN:VEVENT
UID:a3
DTSTART:{s3}
DTEND:{e3}
SUMMARY:Trop loin dans le temps
LOCATION:Lyon
END:VEVENT
END:VCALENDAR
"""


def test_agenda_ne_garde_que_les_vrais_deplacements():
    f = "%Y%m%dT%H%M%SZ"
    s1 = NOW + timedelta(hours=20)
    s3 = NOW + timedelta(days=10)
    text = ICS.format(s1=s1.strftime(f), e1=(s1 + timedelta(hours=2)).strftime(f),
                      s3=s3.strftime(f), e3=(s3 + timedelta(hours=1)).strftime(f))
    trips = upcoming_trips("", 72, ["visio", "meet.google", "http"], now=NOW, text=text)
    assert [t.title for t in trips] == ["Week-end chez Camille"]
