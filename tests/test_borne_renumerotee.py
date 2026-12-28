"""Un opérateur change l'identifiant d'une borne : ta favorite, ton prix et tes charges la suivent (24/12/2026).

Vu sur les vraies données : une borne toujours au même endroit, sous un autre identifiant, passait pour disparue."""

import csv

import pytest

from chargeplan import db, irve

COLS = ["nom_operateur", "nom_station", "id_station_itinerance", "id_pdc_itinerance", "adresse_station", "coordonneesXY",
        "puissance_nominale", "prise_type_2", "prise_type_combo_ccs", "condition_acces", "date_maj"]


def borne(sid, lon, lat, op="Volt des Granges"):
    return [op, f"Borne {sid}", sid, sid.replace("P", "E", 1) + "1", "1 place des Granges", f"[{lon}, {lat}]", "22", "true", "false",
            "Accès libre", "2027-01-05"]


def importe(con, tmp_path, *rows):
    p = tmp_path / "s.csv"
    with open(p, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(COLS)
        w.writerows(rows)
    return irve.import_static(con, p)


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "x.sqlite")
    importe(c, tmp_path, borne("FRAAAPVIEILLE", 5.7, 45.1), borne("FRAAAPAUTRE", 5.9, 45.3))
    c.execute("INSERT INTO favorite(id_station, rank, added_ts, name) VALUES('FRAAAPVIEILLE', 1, '2027-01-01', 'Borne')")
    c.execute("INSERT INTO my_tariff VALUES('FRAAAPVIEILLE', '{}', '2027-01-01')")
    c.execute("INSERT INTO checkin(id_station, ts, status) VALUES('FRAAAPVIEILLE', '2027-01-01T10:00:00+00:00', 'ok')")
    c.execute("INSERT INTO charge_history(start_ts, id_station) VALUES('2027-01-01T10:00:00+00:00', 'FRAAAPVIEILLE')")
    c.execute("INSERT INTO charge_session(start_ts, id_station) VALUES('2027-01-01T10:00:00+00:00', 'FRAAAPVIEILLE')")
    c.commit()
    return c


def suit(con):
    return {t: [r[0] for r in con.execute(f"SELECT id_station FROM {t}")]
            for t in ("favorite", "my_tariff", "checkin", "charge_history", "charge_session")}


def test_tout_suit_la_borne_renumerotee(con, tmp_path):
    r = importe(con, tmp_path, borne("FRAAAPNEUVE", 5.7001, 45.1001), borne("FRAAAPAUTRE", 5.9, 45.3))
    assert suit(con) == dict.fromkeys(suit(con), ["FRAAAPNEUVE"])
    assert con.execute("SELECT rank FROM favorite").fetchone()[0] == 1
    assert r["renumérotées"] == 1


@pytest.mark.parametrize("rows", [
    [borne("FRAAAPNEUVE", 5.7001, 45.1001, op="Un autre")],                                     # un autre opérateur
    [borne("FRAAAPNEUVE", 5.71, 45.1)],                                                         # à 800 mètres
    [borne("FRAAAPNEUVE", 5.7001, 45.1001), borne("FRAAAPNEUVE2", 5.6999, 45.0999)],            # deux possibles : on ne choisit pas
])
def test_dans_le_doute_rien_ne_bouge(con, tmp_path, rows):
    importe(con, tmp_path, *rows, borne("FRAAAPAUTRE", 5.9, 45.3))
    assert suit(con) == dict.fromkeys(suit(con), ["FRAAAPVIEILLE"])


def test_une_voisine_deja_connue_n_est_pas_la_meme_borne(con, tmp_path):
    importe(con, tmp_path, borne("FRAAAPVIEILLE", 5.7, 45.1), borne("FRAAAPVOISINE", 5.7001, 45.1001))
    importe(con, tmp_path, borne("FRAAAPVOISINE", 5.7001, 45.1001))
    assert suit(con)["favorite"] == ["FRAAAPVIEILLE"]


def test_la_nouvelle_deja_favorite_n_empeche_pas_l_import(con, tmp_path):
    con.execute("INSERT INTO favorite(id_station, rank, added_ts) VALUES('FRAAAPNEUVE', 2, '2027-01-02')")
    con.commit()
    importe(con, tmp_path, borne("FRAAAPNEUVE", 5.7001, 45.1001), borne("FRAAAPAUTRE", 5.9, 45.3))
    assert [tuple(r) for r in con.execute("SELECT id_station, rank FROM favorite")] == [("FRAAAPNEUVE", 2)]


def test_un_prix_deja_note_sur_la_nouvelle_n_est_pas_ecrase(con, tmp_path):
    con.execute("INSERT INTO my_tariff VALUES('FRAAAPNEUVE', '{\"eur_kwh\": 0.31}', '2027-01-02')")
    con.commit()
    importe(con, tmp_path, borne("FRAAAPNEUVE", 5.7001, 45.1001), borne("FRAAAPAUTRE", 5.9, 45.3))
    assert con.execute("SELECT rule FROM my_tariff WHERE id_station='FRAAAPNEUVE'").fetchone()[0] == '{"eur_kwh": 0.31}'


def test_deux_anciennes_pour_une_seule_nouvelle_on_ne_melange_pas(con, tmp_path):
    importe(con, tmp_path, borne("FRAAAPVIEILLE", 5.7, 45.1), borne("FRAAAPVIEILLE2", 5.70005, 45.10005))
    con.execute("INSERT INTO favorite(id_station, rank, added_ts) VALUES('FRAAAPVIEILLE2', 2, '2027-01-02')")
    con.commit()
    importe(con, tmp_path, borne("FRAAAPNEUVE", 5.7001, 45.1001))
    assert sorted(suit(con)["favorite"]) == ["FRAAAPVIEILLE", "FRAAAPVIEILLE2"]
