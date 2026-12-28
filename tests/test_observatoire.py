"""Observatoire des bornes : ce qui a changé d'état est gardé, le reste non, et rien ne se conclut trop tôt."""

import csv
from datetime import datetime, timedelta, timezone

import pytest

from chargeplan import db, irve, observatory

NOW = datetime(2027, 2, 10, 20, 0, tzinfo=timezone.utc)
COLS = ["id_pdc_itinerance", "etat_pdc", "occupation_pdc", "horodatage", "etat_prise_type_2", "etat_prise_type_combo_ccs",
        "etat_prise_type_chademo"]


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "x.sqlite")
    c.execute("INSERT INTO station(id, id_station, name, lat, lon) VALUES(1, 'S1', 'Borne des Granges', 45.1, 5.7)")
    c.executemany("INSERT INTO pdc(id_pdc, id_station) VALUES(?, 'S1')", [("P1",), ("P2",)])
    c.commit()
    return c


def releve(con, tmp_path, at, **etats):
    p = tmp_path / "dyn.csv"
    with open(p, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLS)
        for pid, v in etats.items():
            etat, occ = v if isinstance(v, tuple) else (v, "libre")
            w.writerow([pid, etat, occ, at.isoformat(), "", "", ""])
    irve.import_dynamic(con, p, clock=max(NOW, at) + timedelta(days=1))


def events(con):
    return [(r["id_pdc"], r["etat"]) for r in con.execute("SELECT * FROM pdc_event ORDER BY at, id_pdc")]


def test_seuls_les_changements_sont_gardes(con, tmp_path):
    for h in range(5):
        releve(con, tmp_path, NOW + timedelta(hours=h), P1="en_service", P2="en_service")
    assert events(con) == []
    releve(con, tmp_path, NOW + timedelta(hours=6), P1="hors_service", P2="en_service")
    releve(con, tmp_path, NOW + timedelta(hours=7), P1="hors_service", P2="en_service")
    assert events(con) == [("P1", "hors_service")]


def test_un_silence_n_est_pas_une_panne(con, tmp_path):
    releve(con, tmp_path, NOW, P1="en_service")
    releve(con, tmp_path, NOW + timedelta(hours=1), P1="inconnu")
    releve(con, tmp_path, NOW + timedelta(hours=2), P1="en_service")
    assert events(con) == []
    releve(con, tmp_path, NOW + timedelta(hours=3), P1="hors_service")
    releve(con, tmp_path, NOW + timedelta(hours=4), P1="inconnu")
    releve(con, tmp_path, NOW + timedelta(hours=5), P1="hors_service")
    assert events(con) == [("P1", "hors_service")]


def test_un_vieux_message_ne_refait_pas_l_histoire(con, tmp_path):
    releve(con, tmp_path, NOW, P1="en_service")
    releve(con, tmp_path, NOW - timedelta(days=2), P1="hors_service")
    assert events(con) == []


def test_panne_en_cours_et_pannes_passees(con, tmp_path):
    t = NOW - timedelta(days=20)
    releve(con, tmp_path, t, P1="en_service", P2="en_service")
    for d in (18, 12):
        releve(con, tmp_path, NOW - timedelta(days=d), P1="hors_service")
        releve(con, tmp_path, NOW - timedelta(days=d) + timedelta(hours=9), P1="en_service")
    releve(con, tmp_path, NOW - timedelta(days=3), P1="hors_service")
    h = observatory.history(con, "S1", NOW)
    assert h["down"] == 1 and h["total"] == 2 and h["down_days"] == 3
    assert h["outages"] == 3 and h["median_hours"] == 9
    assert observatory.lines(h) == ["1 prise sur 2 en panne depuis 3 jours", "3 pannes en 30 jours, réparées en 9 h en général"]


def test_rien_a_dire_sur_une_borne_sans_histoire(con, tmp_path):
    releve(con, tmp_path, NOW, P1="en_service", P2="en_service")
    assert observatory.lines(observatory.history(con, "S1", NOW)) == []


def test_affluence_apres_assez_de_passages_seulement(con, tmp_path):
    for d in range(5):
        at = NOW - timedelta(days=d + 1)
        releve(con, tmp_path, at, P1=("en_service", "occupe"), P2=("en_service", "libre" if d else "occupe"))
        observatory.note_busy(con, ["S1"], at)
    assert observatory.busy(con, "S1", NOW) is None
    for d in range(5, 14):
        at = NOW - timedelta(days=d + 1)
        observatory.note_busy(con, ["S1"], at)
    b = observatory.busy(con, "S1", NOW)
    assert b["seen"] >= 6 and 0 <= b["free_share"] <= 1


def test_un_seul_passage_par_heure_compte(con, tmp_path):
    releve(con, tmp_path, NOW, P1=("en_service", "libre"))
    for m in (0, 5, 40):
        observatory.note_busy(con, ["S1"], NOW + timedelta(minutes=m))
    assert con.execute("SELECT SUM(seen) FROM station_busy").fetchone()[0] == 1


def test_le_menage_garde_un_peu_plus_d_un_an(con, tmp_path):
    con.execute("INSERT INTO pdc_event VALUES('P1', ?, 'hors_service')", ((NOW - timedelta(days=500)).isoformat(),))
    con.execute("INSERT INTO pdc_event VALUES('P1', ?, 'en_service')", ((NOW - timedelta(days=100)).isoformat(),))
    observatory.prune(con, NOW)
    assert events(con) == [("P1", "en_service")]


# ---------------------------------------------------------------- sur la fiche d'une borne et dans le service
def test_la_fiche_dit_les_pannes_et_la_fiabilite_baisse(con, tmp_path):
    from chargeplan.chargers import ChargeRequest, evaluate_station
    from chargeplan.profiles import load_profile
    con.execute("UPDATE station SET max_kw=22, max_ac_kw=22, has_ac=1, has_t2=1, n_pdc=2, hours='24/7'")
    con.execute("UPDATE pdc SET power_kw=22, ac=1, t2=1, dc=0")
    con.commit()
    row = con.execute("SELECT * FROM station").fetchone()
    auj = datetime.now(timezone.utc).replace(microsecond=0)   # la fiche lit l'heure du jour
    prof = load_profile("profiles/renault_scenic_etech_87.yaml")
    releve(con, tmp_path, auj - timedelta(days=20), P1="en_service", P2="en_service")
    for d in (18, 12, 6):
        releve(con, tmp_path, auj - timedelta(days=d), P1="hors_service", P2="en_service")
        releve(con, tmp_path, auj - timedelta(days=d) + timedelta(hours=9), P1="en_service", P2="en_service")
    after = evaluate_station(con, row, prof, [], ChargeRequest(40, 80, auj, "ac"))["reliability"]
    assert "3 pannes en 30 jours, réparées en 9 h en général" in after["reasons"]
    con.execute("DELETE FROM pdc_event")   # la même borne, au même instant, sans ses pannes
    before = evaluate_station(con, row, prof, [], ChargeRequest(40, 80, auj, "ac"))["reliability"]
    assert after["score"] < before["score"] and after["usable"]


def test_le_service_ne_suit_que_les_bornes_qui_te_concernent(tmp_path):
    from chargeplan.config import DEFAULTS, Config, _merge
    from chargeplan.service import Service
    d = tmp_path / "d"
    d.mkdir()
    svc = Service(Config(_merge(DEFAULTS, {"data_dir": str(d), "vehicle": {"provider": "manual"},
                                           "home": {"lat": 45.1, "lon": 5.7}}), tmp_path))
    for i, (sid, lat) in enumerate((("PRES", 45.105), ("LOIN", 47.0), ("FAVORITE", 48.0)), 1):
        svc.con.execute("INSERT INTO station(id, id_station, name, lat, lon) VALUES(?,?,?,?,5.7)", (i, sid, sid, lat))
        svc.con.execute("INSERT INTO station_rtree VALUES(?,5.7,5.7,?,?)", (i, lat, lat))
    svc.con.execute("INSERT INTO favorite(id_station, rank) VALUES('FAVORITE', 1)")
    svc.con.commit()
    assert set(svc.watched_stations()) == {"PRES", "FAVORITE"}


def test_une_date_illisible_ou_future_ne_casse_ni_l_import_ni_la_fiche(con, tmp_path):
    """La base nationale n'est pas sûre : une date absurde gardée ferait échouer la fiche de la borne pour toujours."""
    p = tmp_path / "dyn.csv"
    releve(con, tmp_path, NOW - timedelta(days=5), P1="en_service", P2="en_service")
    for bad in ("zzzz pas une date", "9999-12-31T23:59:59+00:00", "2027-02-30T10:00:00+00:00"):
        with open(p, "w", newline="") as f:
            csv.writer(f).writerows([COLS, ["P1", "hors_service", "libre", bad, "", "", ""]])
        irve.import_dynamic(con, p, clock=NOW + timedelta(days=1))
    assert events(con) == []
    con.execute("INSERT INTO pdc_event VALUES('P2', 'déjà là', 'hors_service')")   # base d'une version de cette nuit
    assert observatory.history(con, "S1", NOW) is None or observatory.lines(observatory.history(con, "S1", NOW)) == []
    observatory.prune(con, NOW)
    assert events(con) == []


def test_les_deux_ecritures_de_date_se_comparent(con, tmp_path):
    p = tmp_path / "dyn.csv"
    for at, etat in (("2027-02-01T08:00:00+00:00", "en_service"), ("2027-02-01 07:00:00+00:00", "hors_service"),
                     ("2027-02-01 10:30:00.123000+01:00", "hors_service")):
        with open(p, "w", newline="") as f:
            csv.writer(f).writerows([COLS, ["P1", etat, "libre", at, "", "", ""]])
        irve.import_dynamic(con, p, clock=NOW + timedelta(days=1))
    assert [tuple(r) for r in con.execute("SELECT * FROM pdc_event")] == [("P1", "2027-02-01T09:30:00+00:00", "hors_service")]


def test_un_point_bloque_par_une_date_folle_repart(con, tmp_path):
    con.execute("INSERT INTO dyn(id_pdc, etat, occupation, horodatage) VALUES('P1', 'hors_service', 'libre', '9999-01-01T00:00:00+00:00')")
    releve(con, tmp_path, NOW, P1="en_service")
    assert con.execute("SELECT etat FROM dyn WHERE id_pdc='P1'").fetchone()[0] == "en_service"
