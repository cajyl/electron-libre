"""Ce que disent les documents publics reste vrai : routes de l'API, sources et licences, essais sans donnée réelle (24/12/2026)."""

import importlib.util
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chargeplan import db, doctor, irve
from chargeplan.api import create_app
from chargeplan.config import load_config

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

ROOT = Path(__file__).resolve().parents[1]
CLE = "cle-inventee-pour-cet-essai-seulement"


@pytest.fixture
def client(svc):  # noqa: F811
    svc.cfg["api"]["token"] = CLE
    return TestClient(create_app(svc, with_jobs=False), headers={"Authorization": f"Bearer {CLE}"})


def test_chaque_route_promise_est_dans_le_document_de_l_api(client):
    def norm(p):
        return re.sub(r"\{[^}]+\}", "{}", p)
    doc = norm((ROOT / "docs" / "API.md").read_text(encoding="utf-8"))
    # les routes groupées du document : « /api/v1/parking (/snooze, /pause) »
    grouped = {"/api/v1/parking/snooze", "/api/v1/parking/pause", "/api/v1/parking/resume", "/api/v1/parking/settings",
               "/api/v1/reminders/snooze", "/api/v1/reminders/off", "/api/v1/session/milestones", "/api/v1/session/curve",
               "/api/v1/assistant/stations/favorites", "/api/v1/assistant/tariffs"}
    paths = {norm(p) for p in client.app.openapi()["paths"] if p.startswith("/api/v1")}
    assert len(paths) > 60
    assert sorted(p for p in paths - grouped if p not in doc) == []


def test_les_sources_et_licences_se_lisent_dans_l_appli(client, svc):  # noqa: F811
    db.set_meta(svc.con, "imported:statique", "2026-11-03T03:00:00+00:00")
    r = client.get("/api/v1/sources").json()["sources"]
    by = {s["name"]: s for s in r}
    assert by["Base nationale des bornes (IRVE)"]["updated"].startswith("2026-11-03")
    assert by["Base nationale des bornes (IRVE)"]["licence"] == "Licence Ouverte 2.0"
    assert by["Open-Meteo"]["licence"] == "CC BY 4.0" and by["OpenStreetMap"]["licence"] == "ODbL"
    assert all(s["url"].startswith("https://") and s["licence_url"].startswith("https://") and s["what"] for s in r)
    assert client.get("/api/v1/sources", headers={"Authorization": "Bearer x"}).status_code == 401


def test_un_import_reussi_garde_sa_date(svc, tmp_path):  # noqa: F811
    f = tmp_path / "x.csv"
    f.write_text("tarif_id,element_index\nT1,0\n", encoding="utf-8")
    assert not db.get_meta(svc.con, "imported:tarifs")
    irve.load(svc.con, {"tarifs": {"path": f, "loader": "tarifs"}, "statique": {"error": "panne"}})
    assert db.get_meta(svc.con, "imported:tarifs") and not db.get_meta(svc.con, "imported:statique")


def test_doctor_dit_qu_il_n_y_a_pas_de_config(tmp_path):
    absent = load_config(str(tmp_path / "config.yaml"))
    assert "config.yaml" in doctor.no_config(absent) and "config.example.yaml" in doctor.no_config(absent)
    (tmp_path / "config.yaml").write_text("home: {address: ici}\n", encoding="utf-8")
    assert doctor.no_config(load_config(str(tmp_path / "config.yaml"))) is None


def _export():
    spec = importlib.util.spec_from_file_location("export_public", ROOT / "scripts" / "export_public.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_l_export_cherche_aussi_les_noms_courts_les_descriptions_et_les_positions():
    m = _export()
    raw = ("BEGIN:VCALENDAR\r\nSUMMARY:Noël chez Zoé\r\nLOCATION:Rue des Ifs\\, Valmont\r\n"
           "DESCRIPTION:Digicode au 06 00 00 00 00\\, demander Ulysse\\nOctave\\nContact : Perrine (Quentin) 12 Rosalie\r\n")
    pats = m.words_of(raw)
    assert any(p.search("chez Zoé") for p in pats) and any(p.search("Valmont") for p in pats)
    for nom in ("Ulysse", "Octave", "Perrine", "Quentin", "Rosalie"):
        assert any(p.search(nom) for p in pats), nom
    assert not any(p.search("une rue de la gare, le mois prochain") for p in pats)
    near = m.around([(45.18712, 5.72441)])
    assert any(p.search("lat=45.1871, lon=5.7244") for p in near) and any(p.search("[45.18712,") for p in near)
    assert any(p.search("45.187") for p in near) and any(p.search("(45.1868, 5.7238)") for p in near)   # arrondie autrement
    assert not any(p.search("45.18, 5.72") for p in near) and not any(p.search("145.1871") for p in near)


def test_l_export_cherche_les_lieux_de_la_vraie_base_et_s_arrete_sans_elle(svc, tmp_path):  # noqa: F811
    m = _export()
    con = db.connect(svc.cfg.db_path)
    con.execute("INSERT INTO place(name, lat, lon) VALUES('Chalet', 45.1234, 6.4321)")
    con.execute("INSERT INTO planned_trip(title, lat, lon, depart_ts) VALUES('Refuge', 44.4321, -1.2345, '2027-02-10T08:00:00+00:00')")
    con.commit()
    autre = svc.cfg.data_dir / "voitures" / "2"
    autre.mkdir(parents=True)
    con2 = db.connect(autre / "chargeplan.sqlite", svc.cfg.db_path)
    con2.execute("INSERT INTO vehicle_state(ts, soc, lat, lon) VALUES('2027-02-10T08:00:00+00:00', 50, 43.7654, 3.4567)")
    con2.commit()
    near = m.my_places(svc.cfg)
    for ligne in ("lat: 45.1235", "44.432", "1.2345 W", "43.765"):   # lieu, destination, sans son signe, l'autre voiture
        assert any(p.search(ligne) for p in near), ligne
    # la base de l'autre voiture reste branchée sur la première : aucune table commune créée à côté (elle masquerait la vraie)
    assert not con2.execute("SELECT 1 FROM main.sqlite_master WHERE name='place'").fetchone()
    vide = load_config(str(tmp_path / "ailleurs" / "config.yaml"))
    vide.raw["data_dir"] = str(tmp_path / "rien")
    with pytest.raises(SystemExit, match="pas de base"):
        m.my_places(vide)


def test_l_image_docker_attend_les_essais():
    text = (ROOT / ".github" / "workflows" / "image.yml").read_text(encoding="utf-8")
    assert "uses: ./.github/workflows/tests.yml" in text and "needs: tests" in text
    assert "workflow_call:" in (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
