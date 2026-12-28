"""Contre-relecture du 24/12/2026 : ce qu'un œil neuf a trouvé dans les corrections de la veille."""

import csv
from datetime import datetime, timedelta, timezone

import pytest

from chargeplan import favorites, irve, monthly, offers
from chargeplan.chargers import pricing_for
from chargeplan.pricing import evaluate_tariff

from .conftest import V2_HEADER
from .test_revue_bilan import P, recharge, z
from .test_revue_bornes import MIDI, PARIS, borne
from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

COLS = ["id_pdc_itinerance", "etat_pdc", "occupation_pdc", "horodatage", "etat_prise_type_2", "etat_prise_type_combo_ccs", "etat_prise_type_chademo"]


def tableau(p, cols, *lignes):
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows(lignes)
    return p


def etats(tmp_path, *lignes):
    return tableau(tmp_path / "dyn.csv", COLS, *lignes)


# ---- B.1
@pytest.mark.parametrize("ancienne", ["2026-12-20T08:00:00Z", "2026-12-20 08:00:00", "2026-12-20T09:00:00+01:00", "2026-12-20T08:00:00.250Z"])
def test_un_etat_note_par_l_ancienne_version_reste_a_jour(con, tmp_path, ancienne):
    """9 481 bornes libres passaient « inconnu » une heure après la mise à jour : à date égale, la ligne était refusée."""
    con.execute("INSERT OR REPLACE INTO dyn(id_pdc, etat, occupation, horodatage, fetched_at) VALUES('FRVIEUXE1','en_service','libre',?,'2026-12-20T08:05:00+00:00')",
                (ancienne,))
    con.commit()
    irve.import_dynamic(con, etats(tmp_path, ["FRVIEUXE1", "en_service", "libre", "2026-12-20T08:00:00Z", "", "", ""]))
    vu = datetime.fromisoformat(con.execute("SELECT fetched_at FROM dyn WHERE id_pdc='FRVIEUXE1'").fetchone()[0])
    assert datetime.now(timezone.utc) - vu < timedelta(minutes=1)


def test_un_etat_plus_ancien_ne_remplace_toujours_pas_le_recent(con, tmp_path):
    con.execute("INSERT OR REPLACE INTO dyn(id_pdc, etat, occupation, horodatage, fetched_at) VALUES('FRVIEUXE1','en_service','occupe','2026-12-20T08:00:00Z','x')")
    con.commit()
    irve.import_dynamic(con, etats(tmp_path, ["FRVIEUXE1", "en_service", "libre", "2026-12-20T07:59:00Z", "", "", ""]))
    assert con.execute("SELECT occupation FROM dyn WHERE id_pdc='FRVIEUXE1'").fetchone()[0] == "occupe"


def test_un_point_encore_au_fichier_garde_son_etat_meme_si_le_fichier_revient_en_arriere(con, tmp_path):
    """6 013 points le 24/12/2026 : deux sources pour une borne, le fichier redonne la plus ancienne. L'état gardé reste le bon."""
    now = datetime.now(timezone.utc)
    borne(con, "FRDEUX")
    con.execute("INSERT OR REPLACE INTO dyn(id_pdc, etat, occupation, horodatage, fetched_at) VALUES('FRDEUXE1','en_service','libre',?,?)",
                ((now - timedelta(hours=3)).isoformat(timespec="seconds"), (now - timedelta(hours=2)).isoformat(timespec="seconds")))
    con.commit()
    irve.import_dynamic(con, etats(tmp_path, ["FRDEUXE1", "en_service", "occupe", (now - timedelta(hours=5)).isoformat(), "", "", ""]))
    assert favorites.points(con, "FRDEUX", now)[0]["state"] == "libre"


# ---- B.2 : eborn.fr/tarifs, lu le 24/12/2026
@pytest.mark.parametrize("kw,dc,kwh,minute", [(100, True, 0.65, 0.12), (100, False, 0.65, 0.12), (50, True, 0.573, 0.12),
                                              (50, False, 0.573, 0.12), (24, True, 0.433, 0.075), (0, False, 0.433, 0.075)])
def test_eborn_prise_t2_et_frais_d_attente_suivent_la_puissance_de_la_borne(con, rules, kw, dc, kwh, minute):
    borne(con, "FREBNP1", max(kw, 22), dc=1, max_dc_kw=kw, max_ac_kw=22)
    st = dict(con.execute("SELECT * FROM station WHERE id_station='FREBNP1'").fetchone())
    t = pricing_for(con, rules, st, dc, MIDI)[0]
    sans = evaluate_tariff(t, MIDI, [(60, 10, 10)])[0]
    assert sans == pytest.approx(10 * kwh)
    assert evaluate_tariff(t, MIDI, [(60, 10, 10)], idle_minutes=90)[0] - sans == pytest.approx(60 * minute, abs=0.13)


def test_eborn_la_nuit_l_attente_ne_se_paie_que_sur_les_bornes_rapides(con, rules):
    nuit = datetime(2026, 12, 8, 22, 0, tzinfo=PARIS)
    for kw, du in ((50, 60 * 0.12), (22, 0)):
        borne(con, f"FREBNN{kw}", kw, dc=1)
        st = dict(con.execute("SELECT * FROM station WHERE id_station=?", (f"FREBNN{kw}",)).fetchone())
        t = pricing_for(con, rules, st, True, nuit)[0]
        assert evaluate_tariff(t, nuit, [(60, 10, 10)], idle_minutes=90)[0] - evaluate_tariff(t, nuit, [(60, 10, 10)])[0] == pytest.approx(du, abs=0.13)


def test_l_abonnement_eborn_ne_promet_pas_un_prix_t2_que_la_page_ne_dit_pas():
    st = {"id_station": "FREBNP1", "max_dc_kw": 100}
    assert not [o for o in offers.for_station(st, False, MIDI) if "eborn" in o["label"]]
    assert [o for o in offers.for_station(st, True, MIDI) if "eborn" in o["label"]]
    assert [o for o in offers.for_station({**st, "max_dc_kw": 0}, False, MIDI) if "eborn" in o["label"]]


# ---- B.3 : belib.paris, offres, lu le 24/12/2026
@pytest.mark.parametrize("ac_kw,dc_kw,dc,minutes,kwh,attendu", [
    (7, 0, False, 60, 7, 7 * 0.35 + 4 * 0.58),
    (22, 22, False, 60, 7, 4 * 2.30),
    (22, 0, False, 60, 7, 4 * 2.30),
    (43, 50, True, 60, 40, 60 * 0.42),
])
def test_belib_se_paie_au_temps_branche(con, rules, ac_kw, dc_kw, dc, minutes, kwh, attendu):
    borne(con, "FRV75PINVENTE", 22, operator="TotalEnergies Marketing France", enseigne="Belib'", max_ac_kw=ac_kw, max_dc_kw=dc_kw, has_dc=int(dc_kw > 0))
    st = dict(con.execute("SELECT * FROM station WHERE id_station='FRV75PINVENTE'").fetchone())
    t = pricing_for(con, rules, st, dc, MIDI)[0]
    total = evaluate_tariff(t, MIDI, [(minutes, kwh, kwh)])[0]
    assert total == pytest.approx(attendu, abs=0.1)
    # « même si la voiture est pleine » : le compteur tourne jusqu'au débranchement
    assert evaluate_tariff(t, MIDI, [(minutes, kwh, kwh)], idle_minutes=30)[0] - total == pytest.approx(30 * {7: 0.58 / 15, 22: 2.30 / 15, 43: 0.42}[ac_kw], abs=0.1)


# ---- B.4
ZEPH = "0,35€/kWh + 0,03€/min entre 6h et 18h, 15€ la session entre 18h et 6h"


@pytest.mark.parametrize("heure_,texte,kwh,minute,forfait", [
    (10, ZEPH, 0.35, 0.03, 0), (22, ZEPH, None, None, 15), (5, ZEPH, None, None, 15), (18, ZEPH, None, None, 15), (6, ZEPH, 0.35, 0.03, 0),
    (12, "0,25€/kWh + 2€ la session entre 6h et 18h, 0,25€/kWh entre 18h et 6h", 0.25, None, 2),
    (20, "0,25€/kWh + 2€ la session entre 6h et 18h, 0,25€/kWh entre 18h et 6h", 0.25, None, 0),
    # un trou dans les créneaux (de 18 h à 20 h) : rien n'est écarté
    (19, "0,3€/kWh + 0,03€/min entre 8h et 20h, 15€ la session entre 20h et 6h", 0.3, 0.03, 0),
    (7, "0,3€/kWh + 0,03€/min entre 8h et 20h, 15€ la session entre 20h et 6h", 0.3, 0.03, 15),
])
def test_un_prix_par_creneau_suit_l_heure(con, heure_, texte, kwh, minute, forfait):
    borne(con, "FRZINVENTE", tariff_text=texte)
    st = dict(con.execute("SELECT * FROM station WHERE id_station='FRZINVENTE'").fetchone())
    p = pricing_for(con, [], st, False, MIDI.replace(hour=heure_))[1]
    assert (p.energy_eur_kwh, p.time_eur_min, p.session_eur) == (kwh, minute, forfait)
    assert p.known and "selon l'heure" in " ".join(p.notes)


# ---- B.5
def session(svc, debut, minutes, kwh=20.0, cost=8.0, fini=True):  # noqa: F811
    svc.con.execute("INSERT INTO charge_session(start_ts, end_ts, station_name, start_soc, last_soc, kwh, cost, dc) VALUES(?,?,'Borne inventée',40,70,?,?,0)",
                    (z(debut), z(debut + timedelta(minutes=minutes)) if fini else None, kwh, cost))
    svc.con.commit()


def test_une_charge_suivie_que_renault_ne_donne_pas_compte_quand_meme(svc):  # noqa: F811
    recharge(svc, datetime(2026, 11, 3, 19, 0, tzinfo=P), 40, 360)
    session(svc, datetime(2026, 11, 3, 19, 20, tzinfo=P), 330)               # la même, vue 20 minutes plus tard
    session(svc, datetime(2026, 11, 3, 22, 0, tzinfo=P), 60)                 # la même, reprise après une coupure de réseau
    session(svc, datetime(2026, 11, 20, 10, 0, tzinfo=P), 60)                # absente de l'historique Renault
    session(svc, datetime(2026, 11, 21, 10, 0, tzinfo=P), 60, fini=False)    # en cours : elle se comptera finie
    vues = monthly.charges(svc, 2026, 11)
    assert [(c["start_ts"][:10], c["station_name"], c["est_eur"]) for c in vues] == [("2026-11-20", "Borne inventée", 8.0), ("2026-11-03", None, None)]


# ---- B.6
def statique(p, d):
    return tableau(p, V2_HEADER, [d.get(c, "") for c in V2_HEADER])


def test_le_retour_note_sur_une_prise_suit_la_borne_renumerotee(tmp_path):
    from chargeplan import db
    con = db.connect(tmp_path / "r.sqlite")
    ligne = {"id_station_itinerance": "FRVALPANCIEN", "id_pdc_itinerance": "FRVALEANCIEN1", "nom_station": "Mairie de Valmont", "nom_operateur": "Réseau inventé",
             "coordonneesXY": "[2.0880, 46.0400]", "puissance_nominale": "22", "prise_type_2": "true", "prise_type_combo_ccs": "false", "nbre_pdc": "1"}
    irve.import_static(con, statique(tmp_path / "a.csv", ligne))
    favorites.set_rank(con, "FRVALPANCIEN", 1)
    con.execute("INSERT INTO checkin(id_station, ts, status, id_pdc) VALUES('FRVALPANCIEN','2026-12-20T08:00:00+00:00','ko','FRVALEANCIEN1')")
    con.commit()
    irve.import_static(con, statique(tmp_path / "b.csv", {**ligne, "id_station_itinerance": "FRVALPNOUVEAU", "id_pdc_itinerance": "FRVALENOUVEAU1"}))
    assert tuple(con.execute("SELECT id_station, id_pdc FROM checkin").fetchone()) == ("FRVALPNOUVEAU", "FRVALENOUVEAU1")


# ---- B.7
def test_une_favorite_de_trop_n_est_pas_une_borne_introuvable(svc):  # noqa: F811
    from fastapi.testclient import TestClient

    from chargeplan.api import create_app
    for k in range(7):
        borne(svc.con, f"FRFAV{k}")
    c = TestClient(create_app(svc, with_jobs=False))
    for k in range(6):
        assert c.post("/api/favorites", json={"id_station": f"FRFAV{k}", "rank": k + 1}).status_code == 200
    r = c.post("/api/favorites", json={"id_station": "FRFAV6", "rank": 1})
    assert r.status_code == 409 and "6 favorites" in r.json()["detail"]
    assert c.post("/api/favorites", json={"id_station": "FRRIEN", "rank": 1}).status_code == 404


# ---- vu par la relecture de l'iPhone
def test_un_pourcent_qui_recule_puis_revient_ne_fait_pas_tomber_l_appli(svc):  # noqa: F811
    """60, 61, 60, 61 : deux « montées » au même %, donc zéro point gagné, et une division par zéro sur tous les écrans."""
    from chargeplan import api_v1, session as charge
    from .test_revue_charge import AC, T0, releve
    borne(svc.con, "FRLENTE", 7.4, lat=AC[0], lon=AC[1])
    for k, soc in enumerate((60, 61, 60, 61)):
        releve(svc, T0 + timedelta(minutes=10 * k), soc)
    now = T0 + timedelta(minutes=31)
    v = charge.speed(svc, now=now)
    assert v["status"] == "charging" and (v["kw"] is None or v["kw"] > 0)
    assert api_v1.glance(svc, now).charge is not None
