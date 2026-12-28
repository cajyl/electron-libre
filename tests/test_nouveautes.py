"""Ajouts de la nuit du 23 au 24/12/2026 : offres à conditions, téléphone de l'assistance, avis ailleurs, comparaison avec une
voiture à essence, export CSV, favorite sortie de la base nationale, borne réservée annoncée gratuite."""

import csv
import io
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from chargeplan import api_v1, db, doctor, export, favorites, fuel, irve, money, monthly, net, offers
from chargeplan.api import create_app
from chargeplan.chargers import ChargeRequest, evaluate_station, near

from .conftest import v2_csv
from .test_revue_bilan import recharge
from .test_revue_bornes import borne, prix
from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")
CLE = "cle-inventee-pour-cet-essai-seulement"
NUIT = {"label": "Réseau inventé, la nuit", "stations": ["FRNUIT"], "from": date(2026, 4, 2), "until": date(2026, 12, 31),
        "start_between": ["22:00", "08:00"], "dc": 0.29, "how": "par l'appli du réseau", "verified": date(2026, 12, 23),
        "source": "https://exemple.org"}


# ---- offres à conditions
@pytest.fixture
def nuit(con, monkeypatch):
    borne(con, "FRNUIT", 300.0, dc=1)
    borne(con, "FRVOISINE", 300.0, dc=1)
    monkeypatch.setattr(offers, "all_offers", lambda: [offers.Offer.read(NUIT)])
    return con


def offre(con, profile, ident, at):
    r = con.execute("SELECT * FROM station WHERE id_station=?", (ident,)).fetchone()
    return evaluate_station(con, r, profile, [], ChargeRequest(20, 80, at))["offers"]


@pytest.mark.parametrize("at,visible,maintenant", [
    (datetime(2026, 12, 31, 23, 0, tzinfo=P), True, True), (datetime(2027, 1, 1, 23, 0, tzinfo=P), False, None),
    (datetime(2026, 12, 24, 21, 59, tzinfo=P), True, False), (datetime(2026, 12, 25, 7, 59, tzinfo=P), True, True),
    (datetime(2026, 12, 25, 8, 0, tzinfo=P), True, False), (datetime(2026, 4, 1, 23, 0, tzinfo=P), False, None)])
def test_une_offre_se_montre_entre_ses_dates_et_dit_ses_heures(nuit, profile, at, visible, maintenant):
    found = offre(nuit, profile, "FRNUIT", at)
    assert [o["now"] for o in found] == ([maintenant] if visible else [])
    if visible:
        assert found[0]["text"] == "0,29 €/kWh de 22 h à 8 h par l'appli du réseau, jusqu'au 31/12/2026"


def test_une_offre_ne_vaut_que_pour_ses_bornes_et_ne_change_ni_le_prix_ni_le_rang(nuit, profile):
    at = datetime(2026, 12, 24, 23, 0, tzinfo=P)
    assert offre(nuit, profile, "FRVOISINE", at) == []
    assert prix(nuit, [], profile, "FRNUIT", at=at)["eur_kwh"] == prix(nuit, [], profile, "FRVOISINE", at=at)["eur_kwh"]


def test_une_offre_suit_le_reglage_hors_taxe(nuit, profile):
    money.configure(ht=True)
    try:
        assert offre(nuit, profile, "FRNUIT", datetime(2026, 12, 24, 23, 0, tzinfo=P))[0]["text"].startswith("0,242 € HT/kWh")
    finally:
        money.configure(ht=False)


def test_les_offres_livrees_sont_lisibles_datees_et_sourcees():
    livrees = offers.all_offers()
    assert any("ENGIE" in o.label and len(o.stations) == 63 and o.until == date(2026, 12, 31) for o in livrees)
    assert all(o.verified and o.source.startswith("https://") and (o.dc or o.ac) and (o.stations or o.match) for o in livrees)
    lidl = {"operator": "LIDL France", "id_station": "FRLDL1", "name": "Lidl", "max_dc_kw": 120}
    assert [o["text"] for o in offers.for_station(lidl, True, datetime(2026, 12, 24, 12, 0, tzinfo=P))] == ["0,29 €/kWh par l'appli Lidl Plus"]


def test_l_appli_recoit_les_offres_le_telephone_et_les_avis(nuit, profile):
    nuit.execute("UPDATE station SET phone='+33400000000' WHERE id_station='FRNUIT'")
    r = nuit.execute("SELECT * FROM station WHERE id_station='FRNUIT'").fetchone()
    s = api_v1.station(evaluate_station(nuit, r, profile, [], ChargeRequest(20, 80, datetime(2026, 12, 24, 23, 0, tzinfo=P))))
    assert s.offers[0].now and s.offers[0].text.startswith("0,29") and s.phone == "+33400000000" and s.phone_label == "04 00 00 00 00"
    assert s.reviews_url.startswith("https://www.google.com/maps/search/?api=1&query=") and " " not in s.reviews_url


# ---- le téléphone de l'assistance
@pytest.mark.parametrize("texte,attendu", [
    ("tel:+33-4-00-00-00-00", "+33400000000"), ("0400000000", "+33400000000"), ("04 00 00 00 00", "+33400000000"),
    ("+33(0)400000000", "+33400000000"), ("400000000", "+33400000000"), ("33400000000", "+33400000000"),
    ("+(33)-(400)-000000", "+33400000000"), ("\u2066+33 4 00 00 00 00", "+33400000000"), ("0 800 000 000", "+33800000000"),
    ("+352 26 00 00 00", "+35226000000"), ("0033 4 00 00 00 00", "+33400000000"), ("3,34E+10", None), ("", None), (None, None),
    ("0 00 00 00", None), ("9" * 40, None), ("appeler le gardien", None)])
def test_un_numero_se_lit_sous_toutes_ses_ecritures(texte, attendu):
    assert irve.phone(texte) == attendu


def test_le_numero_est_importe_avec_la_borne(con, tmp_path):
    rows = list(csv.DictReader(io.StringIO(v2_csv())))
    for r in rows:
        r["telephone_operateur"] = "tel:+33-4-00-00-00-00" if r["nom_enseigne"] == "Lidl" else ""
    p = tmp_path / "s.csv"
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, rows[0])
        w.writeheader()
        w.writerows(rows)
    irve.import_static(con, p)
    got = dict(con.execute("SELECT id_station, phone FROM station").fetchall())
    assert got["FRLDLPLFR9001"] == "+33400000000" and got["FRIZFPFAST901"] is None


# ---- borne réservée annoncée gratuite, favorite disparue
def test_une_borne_reservee_annoncee_gratuite_ne_passe_pas_devant(con, profile, rules):
    borne(con, "FRDEPOT", 100.0, dc=1, access="Accès réservé", free=1, operator="Transports inventés")
    borne(con, "FROUVERTE", 100.0, dc=1, tariff_text="0,45 €/kWh", operator="Réseau inventé")
    at = datetime(2026, 12, 24, 12, 0, tzinfo=P)
    found = near(con, 46.0400, 2.0880, 1, profile, rules, ChargeRequest(20, 80, at))
    ids = [e["id_station"] for e in found if e["id_station"] in ("FRDEPOT", "FROUVERTE")]
    assert ids[0] == "FROUVERTE"
    e = prix(con, rules, profile, "FRDEPOT", at=at)
    assert e["eur"] is None and any("réserv" in n for n in e["price"]["notes"])


def test_une_favorite_sortie_de_la_base_reste_visible_avec_son_nom(svc):  # noqa: F811
    favorites.set_rank(svc.con, "FRLDLPLFR9001", 1)
    svc.con.execute("DELETE FROM station WHERE id_station='FRLDLPLFR9001'")
    svc.con.commit()
    gone = favorites.items(svc)["gone"]
    assert [(g["id_station"], g["rank"]) for g in gone] == [("FRLDLPLFR9001", 1)] and "Lidl" in gone[0]["name"]
    assert favorites.set_rank(svc.con, "FRLDLPLFR9001", None) == {}


def test_les_favorites_d_avant_prennent_leur_nom_a_l_ouverture(tmp_path, con):
    con.execute("INSERT INTO favorite(id_station, rank) VALUES('FRLDLPLFR9001', 1)")
    con.commit()
    chemin = con.execute("PRAGMA database_list").fetchone()["file"]
    assert "Lidl" in db.connect(chemin).execute("SELECT name FROM favorite").fetchone()["name"]


# ---- la même distance avec une voiture à essence
REPONSE = {"total_count": 7086, "results": [{"e10": 1.89, "n": 7086}]}


@pytest.fixture
def pompe(monkeypatch):
    vus = []

    def get(url, params=None, with_client=None):
        vus.append((url, params))
        return REPONSE
    monkeypatch.setattr(net, "get_json", get)
    return vus


def test_le_prix_du_litre_est_garde_par_mois_et_demande_une_fois_par_jour(svc, pompe):  # noqa: F811
    j = datetime(2026, 11, 20, 12, 0, tzinfo=P)
    assert fuel.refresh(svc, j) and not fuel.refresh(svc, j + timedelta(hours=3))
    assert len(pompe) == 1 and "lat" not in str(pompe) and "2026-11" in str(pompe[0][1])   # seuls les prix récents, rien sur toi
    assert fuel.price(svc, "2026-11")["eur_l"] == 1.89
    REPONSE["results"][0]["e10"] = 2.0
    try:
        assert fuel.refresh(svc, j + timedelta(days=20)) and fuel.price(svc, "2026-11")["eur_l"] == 1.89
    finally:
        REPONSE["results"][0]["e10"] = 1.89


@pytest.mark.parametrize("reponse", [{}, {"results": []}, {"results": [{"e10": None, "n": 0}]}, {"results": [{"e10": 45.0, "n": 9}]},
                                     {"results": [{"e10": 1.9, "n": 3}]}, httpx.ConnectError("muet")])
def test_une_reponse_inutilisable_ne_donne_aucun_prix(svc, monkeypatch, reponse):  # noqa: F811
    def get(*a, **k):
        if isinstance(reponse, Exception):
            raise reponse
        return reponse
    monkeypatch.setattr(net, "get_json", get)
    assert not fuel.refresh(svc, datetime(2026, 11, 20, 12, 0, tzinfo=P)) and fuel.price(svc, "2026-11") is None


def roule(svc, km, kwh, jour=10):  # noqa: F811
    svc.con.execute("INSERT INTO drive(start_ts, end_ts, km, kwh, soc_start, soc_end) VALUES(?,?,?,?,90,20)",
                    (f"2026-11-{jour:02d}T12:00:00+00:00", f"2026-11-{jour:02d}T17:00:00+00:00", km, kwh))
    svc.con.commit()


def test_le_bilan_compare_a_une_essence(svc, pompe):  # noqa: F811
    roule(svc, 500, 100)                                        # 20 kWh aux 100 km, mesurés en route
    recharge(svc, datetime(2026, 11, 3, 19, 0, tzinfo=P), 40, 360, "FRLDLPLFR9001", 12.0)
    assert monthly.report(svc, 2026, 11)["fuel"] is None        # pas encore de prix : rien d'inventé
    fuel.refresh(svc, datetime(2026, 11, 20, 12, 0, tzinfo=P))
    r = monthly.report(svc, 2026, 11)
    f = r["fuel"]
    assert r["eur_100km"] == pytest.approx(20 * 12 / 40, abs=0.02)     # 12 € pour 40 kWh, 20 kWh aux 100 km : 6 €
    assert f["eur"] == pytest.approx(500 * 6.7 / 100 * 1.89, abs=0.01) and f["saved_eur"] == pytest.approx(f["eur"] - 30, abs=0.1)
    assert f["text"] == "Une voiture à essence : environ 63 € pour ces 500 km (6,7 L aux 100, 1,89 € le litre)"
    m = api_v1.month(svc, "2026-11")
    assert m.fuel.eur == f["eur"] and m.eur_100km == r["eur_100km"]
    assert f["mine"] == m.fuel.mine == "La tienne : 30 €, soit 33 € de moins"     # 63 moins 30, comme on le refait de tête


@pytest.mark.parametrize("cout, paye, dit", [
    (96.4, 57.5, "La tienne : 58 €, soit 38 € de moins"),       # l'écart exact, 38,90 €, s'écrivait 39 sous « 96 » et « 58 »
    (60.0, 71.2, "La tienne : 71 €, soit 11 € de plus"),
    (60.2, 59.9, "La tienne : 60 €, autant")])
def test_l_ecart_avec_l_essence_se_refait_de_tete(cout, paye, dit):
    assert fuel.mine(cout, paye) == dit


def test_l_ecart_avec_l_essence_hors_taxe():
    money.configure(ht=True)
    try:
        assert fuel.mine(120, 60) == "La tienne : 50 € HT, soit 50 € HT de moins"
    finally:
        money.configure(ht=False)


def test_le_cout_aux_100_km_ne_compte_pas_les_charges_d_avant_les_releves(svc, pompe):  # noqa: F811
    """Vu le 24/12/2026 : quarante euros aux 100 km, tout le mois payé divisé par les seuls kilomètres relevés."""
    roule(svc, 90, 24)
    for d in (1, 2, 3):
        recharge(svc, datetime(2026, 11, d, 19, 0, tzinfo=P), 40, 360, "FRLDLPLFR9001", 14.0)
    assert monthly.report(svc, 2026, 11)["eur_100km"] == pytest.approx(24 / 90 * 100 * 14 / 40, abs=0.05)   # 9,33 €


def test_sans_conso_ou_sans_assez_de_prix_pas_de_cout_aux_100_km(svc, pompe):  # noqa: F811
    fuel.refresh(svc, datetime(2026, 11, 20, 12, 0, tzinfo=P))
    recharge(svc, datetime(2026, 11, 3, 19, 0, tzinfo=P), 40, 360, "FRLDLPLFR9001", 14.0)
    assert monthly.report(svc, 2026, 11)["eur_100km"] is None   # aucune route mesurée
    roule(svc, 500, 100)
    recharge(svc, datetime(2026, 11, 9, 19, 0, tzinfo=P), 45, 360)       # la plus grosse, sans prix connu
    r = monthly.report(svc, 2026, 11)
    assert r["eur_100km"] is None and r["fuel"]["eur"] and r["fuel"]["saved_eur"] is None and r["fuel"]["mine"] is None


def test_la_comparaison_s_eteint(svc, pompe):  # noqa: F811
    svc.cfg["fuel"]["l_100"] = 0
    assert not fuel.refresh(svc, datetime(2026, 11, 20, 12, 0, tzinfo=P)) and not pompe
    assert monthly.report(svc, 2026, 11)["fuel"] is None


# ---- export
def lignes(texte):
    assert texte.startswith("\ufeff")
    return list(csv.DictReader(io.StringIO(texte[1:]), delimiter=";"))


def test_les_recharges_s_exportent_pour_un_tableur_francais(svc):  # noqa: F811
    recharge(svc, datetime(2026, 11, 3, 19, 0, tzinfo=P), 40.5, 360, "FRLDLPLFR9001", 25.0)
    x = lignes(export.charges(svc))[0]
    assert (x["Début"], x["kWh"], x["Payé (€ TTC)"], x["Minutes"], x["% avant"]) == ("03/11/2026 19:00", "40,5", "25,00", "360", "40")
    assert "Lidl" in x["Borne"]


def test_un_nom_de_borne_ne_devient_pas_une_formule(svc):  # noqa: F811
    svc.con.execute("UPDATE station SET name='=HYPERLINK(\"http://exemple.org\")', enseigne='', operator='' WHERE id_station='FRLDLPLFR9001'")
    recharge(svc, datetime(2026, 11, 3, 19, 0, tzinfo=P), 40, 360, "FRLDLPLFR9001", 25.0)
    assert not any(v.startswith(("=", "+", "-", "@", "\t")) for v in lignes(export.charges(svc))[0].values())


def test_les_trajets_s_exportent(svc):  # noqa: F811
    svc.con.execute("INSERT INTO drive(start_ts,end_ts,km,kwh,soc_start,soc_end,avg_kmh,temp_c) "
                    "VALUES('2026-11-03T08:00:00+00:00','2026-11-03T09:00:00+00:00',62.4,12.1,80,66,62.4,-3.5)")
    svc.con.commit()
    x = lignes(export.drives(svc))[0]
    assert (x["Départ"], x["km"], x["Température (°C)"], x["kWh/100 km"]) == ("03/11/2026 09:00", "62,4", "-3,5", "19,4")


def test_l_export_demande_la_cle_et_se_telecharge(svc):  # noqa: F811
    svc.cfg["api"]["token"] = CLE
    c = TestClient(create_app(svc, with_jobs=False))
    assert c.get("/api/v1/export/recharges.csv").status_code == 401
    r = c.get("/api/v1/export/recharges.csv", headers={"Authorization": f"Bearer {CLE}"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="electron-libre-recharges.csv"' in r.headers["content-disposition"] and r.headers["cache-control"] == "no-store"
    assert c.get("/api/v1/export/secrets.csv", headers={"Authorization": f"Bearer {CLE}"}).status_code == 422


# ---- prix relevés à la main
def test_doctor_dit_les_prix_a_relire():
    assert doctor.stale_prices(date(2026, 12, 24)) == []
    vieux = doctor.stale_prices(date(2027, 6, 1))
    assert vieux and any("Lidl" in v for v in vieux)
