"""Revue du 23/12/2026, bornes et prix : une borne sans puissance ne passe pas première, un fichier abîmé n'efface rien,
et le prix affiché est celui qu'on paie, frais d'attente compris."""

import csv
import json
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from chargeplan import db, favorites, irve, pricing
from chargeplan.chargers import ChargeRequest, evaluate_station, near
from chargeplan.optimize import _deadline
from chargeplan.pricing import evaluate_tariff, load_network_rules, parse_structured, parse_tarification, rates_at

from .conftest import v2_csv

PARIS = ZoneInfo("Europe/Paris")
MIDI = datetime(2026, 12, 8, 12, 0, tzinfo=PARIS)
ICI = (46.0400, 2.0880)


def borne(con, ident, kw=22.0, dc=0, operator="Réseau inventé", lat=ICI[0], lon=ICI[1], **k):
    v = {"id_station": ident, "name": f"Borne {ident}", "address": "1 place des Granges", "operator": operator, "lat": lat, "lon": lon,
         "max_kw": kw, "max_ac_kw": 0 if dc else kw, "max_dc_kw": kw if dc else 0, "has_ac": 1 - dc, "has_dc": dc, "has_t2": 1 - dc,
         "has_ccs": dc, "n_pdc": 1, "access": "Accès libre", "hours": "24/7", "tarif_ids": "[]", **k}
    con.execute(f"INSERT INTO station({','.join(v)}) VALUES({','.join('?' * len(v))})", tuple(v.values()))
    con.execute("INSERT INTO station_rtree SELECT id, lon, lon, lat, lat FROM station WHERE id_station=?", (ident,))
    con.execute("INSERT INTO pdc(id_pdc, id_station, power_kw, ac, dc, t2, ccs) VALUES(?,?,?,?,?,?,?)",
                (ident + "E1", ident, kw, 1 - dc, dc, 1 - dc, dc))
    con.commit()


def ligne(points, elements, start="2026-01-01T00:00:00Z", ident="T1", **raw):
    return {"raw": json.dumps({"id": ident, "currency": "EUR", "tax_included": "YES", "elements": elements,
                               "last_updated": start, "start_date_time": start, **raw}),
            "id_pdc_itinerance": json.dumps(points), "start": start, "end": ""}


def kwh(prix, **restr):
    return {"price_components": [{"type": "ENERGY", "price": prix, "step_size": 1}], "restrictions": restr}


def fichier(tmp_path, lignes, nom="q.csv"):
    p = tmp_path / nom
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, ["raw", "id_pdc_itinerance", "start", "end"])
        w.writeheader()
        w.writerows(lignes)
    return p


def prix(con, rules, profile, ident, de=20, a=80, at=MIDI):
    r = con.execute("SELECT * FROM station WHERE id_station=?", (ident,)).fetchone()
    return evaluate_station(con, r, profile, rules, ChargeRequest(de, a, at))


# ---- 2.1
def test_une_borne_sans_puissance_ne_passe_pas_premiere(con, profile, rules):
    borne(con, "FRZERO", 0.0)
    borne(con, "FRBONNE", 22.0, lat=46.05)
    ids = [e["id_station"] for e in near(con, *ICI, 5, profile, rules, ChargeRequest(20, 80, MIDI, "ac"), limit=50)]
    assert "FRBONNE" in ids and "FRZERO" not in ids


# ---- 2.2, 2.3
ABIMES = {
    "page d'erreur": "<html><body>Service indisponible</body></html>\n",
    "colonne renommée": "brut,id_pdc_itinerance,start,end\n{},[],,\n",
}


@pytest.fixture
def tarifs_d_hier(con, tmp_path):
    irve.import_qualicharge_tariffs(con, fichier(tmp_path, [
        ligne([f"FRLDLPLFR9001E{i}", f"FRALLEGO9000001E{i}"], [kwh(0.41)], ident=f"H{i}") for i in range(2)]), MIDI)
    assert hier(con) == 4
    return con


def hier(con):
    return con.execute("SELECT COUNT(*) FROM pdc_tariff p JOIN tariff t USING(tarif_id) WHERE components LIKE '%0.41%'").fetchone()[0]


@pytest.mark.parametrize("texte", ABIMES.values(), ids=ABIMES.keys())
def test_un_fichier_de_tarifs_abime_laisse_les_prix_d_hier(tarifs_d_hier, tmp_path, texte):
    p = tmp_path / "x.csv"
    p.write_text(texte, encoding="utf-8")
    rep = irve.load(tarifs_d_hier, {"tarifs": {"path": p, "loader": "qualicharge"}})
    assert "refusé" in rep["tarifs"] and hier(tarifs_d_hier) == 4 and not tarifs_d_hier.in_transaction


PIEGES = {
    "prix en texte": [kwh("0,40")],
    "prix en objet": [kwh({"excl_vat": 1})],
    "prix négatif": [kwh(-5)],
    "prix absurde": [kwh(400)],
    "prix infini": [kwh(float("inf"))],
    "heure illisible": [kwh(0.4, start_time="8h", end_time="20:00")],
    "heure vide": [kwh(0.4, start_time=None)],
    "seuil en lettres": [kwh(0.4, min_kwh="dix")],
    "restrictions en liste": [{"price_components": [{"type": "ENERGY", "price": 0.4}], "restrictions": ["x"]}],
    "élément en texte": ["x"],
}


@pytest.mark.parametrize("elements", PIEGES.values(), ids=PIEGES.keys())
def test_un_tarif_mal_forme_est_ecarte_sans_gener_les_autres(tarifs_d_hier, profile, rules, tmp_path, elements):
    irve.import_qualicharge_tariffs(tarifs_d_hier, fichier(tmp_path, [
        ligne(["FRLDLPLFR9001E0"], elements, ident="PIEGE"),
        ligne(["FRLDLPLFR9001E1", "FRALLEGO9000001E0", "FRALLEGO9000001E1"], [kwh(0.41)], ident="BON")]), MIDI)
    assert hier(tarifs_d_hier) == 3
    found = near(tarifs_d_hier, 46.10, 2.23, 20, profile, rules, ChargeRequest(20, 80, MIDI), include_unusable=True)
    assert {"FRLDLPLFR9001", "FRALLEGO9000001"} <= {e["id_station"] for e in found}
    assert all(e["eur"] is None or 0 <= e["eur"] < 100 for e in found)


def test_un_tarif_abime_deja_en_base_ne_casse_pas_la_recherche(tarifs_d_hier, profile, rules):
    tarifs_d_hier.execute("UPDATE tariff SET restrictions='{\"start_time\": \"8h\"}'")
    tarifs_d_hier.commit()
    assert near(tarifs_d_hier, 46.10, 2.23, 20, profile, rules, ChargeRequest(20, 80, MIDI), include_unusable=True)


def test_un_import_qui_tombe_en_route_n_ecrit_rien(con, tmp_path):
    avant = con.execute("SELECT COUNT(*) FROM tariff").fetchone()[0]
    con.execute("CREATE TEMP TRIGGER plein BEFORE INSERT ON tariff WHEN NEW.tarif_id='B' BEGIN SELECT RAISE(FAIL, 'disque plein'); END")
    p = tmp_path / "t.csv"
    p.write_text("tarif_id,element_index,restrictions,price_components\nA,0,{},[]\nB,0,{},[]\n", encoding="utf-8")
    irve.load(con, {"tarifs": {"path": p, "loader": "tarifs"}})
    assert not con.in_transaction and con.execute("SELECT COUNT(*) FROM tariff").fetchone()[0] == avant


# ---- 2.4
def test_les_textes_d_easycharge_et_de_citeos_sont_hors_taxe(con, profile):
    texte = ("entre 08:00 et 20:00 : 0.30916667€ par kwh de charge, 3.75€ par heure d'occupation hors charge, "
             "par défaut : 0.30916667€ par kwh de charge")
    for ident, op, attendu in (("FRHT", "EASYCHARGE", 0.371), ("FRHT2", "Citeos Solutions", 0.371), ("FRTTC", "Réseau inventé", 0.309)):
        borne(con, ident, operator=op, tariff_text=texte)
        e = prix(con, [], profile, ident)
        assert e["price"]["eur_kwh_affiche"] == pytest.approx(attendu, abs=1e-3)
        assert ("TTC" in " ".join(e["price"]["notes"])) == (attendu > 0.35)
    assert rates_at(parse_structured(texte, 1.2), MIDI)["eur_h_idle"] == pytest.approx(4.5)


# ---- 2.5
def test_un_palier_de_puissance_suit_la_borne_pas_la_voiture(con, profile, tmp_path):
    """« Jusqu'à 49 kW : 0,29 ; à partir de 50 : 0,39 » distingue les bornes lentes des rapides."""
    borne(con, "FRRAPIDE", 120.0, dc=1)
    borne(con, "FRLENTE", 22.0)
    irve.import_qualicharge_tariffs(con, fichier(tmp_path, [
        ligne(["FRRAPIDEE1", "FRLENTEE1"], [kwh(0.29, max_power=49), kwh(0.39, min_power=50)])]), MIDI)
    e = prix(con, [], profile, "FRRAPIDE", 20, 95)
    assert e["eur_kwh"] == pytest.approx(0.39) and e["price"]["eur_kwh_affiche"] == pytest.approx(0.39)
    assert prix(con, [], profile, "FRLENTE")["eur_kwh"] == pytest.approx(0.29)


def test_entre_deux_paliers_le_kwh_n_est_pas_gratuit(con, profile, tmp_path):
    borne(con, "FRMILIEU", 49.5, dc=1)
    irve.import_qualicharge_tariffs(con, fichier(tmp_path, [
        ligne(["FRMILIEUE1"], [kwh(0.29, max_power=49), kwh(0.39, min_power=50)])]), MIDI)
    assert prix(con, [], profile, "FRMILIEU")["eur_kwh"] == pytest.approx(0.39)


def test_un_prix_a_la_minute_qui_ne_court_qu_apres_une_heure_n_est_pas_annonce_des_le_debut(con, profile, tmp_path):
    borne(con, "FRHEURE", 150.0, dc=1)
    irve.import_qualicharge_tariffs(con, fichier(tmp_path, [ligne(["FRHEUREE1"], [
        {"price_components": [{"type": "TIME", "price": 30}, {"type": "ENERGY", "price": 0.64}], "restrictions": {"min_duration": 3600}},
        kwh(0.64)])]), MIDI)
    p = prix(con, [], profile, "FRHEURE")["price"]
    assert p["eur_kwh_affiche"] == pytest.approx(0.64) and not p["eur_min_affiche"]


# ---- 2.6
def reseau(verified, dc=0.573):
    return load_network_rules({"networks": [{"match": {"id_station": "^FREXE"}, "dc": {"eur_kwh": dc}, "verified": verified,
                                             "source": "https://exemple.org/tarifs", "label": "Réseau d'exemple"}]})


@pytest.mark.parametrize("verifie,attendu", [("2027-01-13", 0.573), ("2025-12-01", 0.504)])
def test_deux_sources_se_contredisent_la_plus_recente_gagne_et_l_autre_est_dite(con, profile, tmp_path, verifie, attendu):
    borne(con, "FREXE1", 50.0, dc=1)
    irve.import_qualicharge_tariffs(con, fichier(tmp_path, [ligne(["FREXE1E1"], [kwh(0.504)], start="2026-02-19T00:00:00Z")]),
                                    datetime(2027, 1, 13, tzinfo=PARIS))
    e = prix(con, reseau(verifie), profile, "FREXE1")
    assert e["eur_kwh"] == pytest.approx(attendu)
    notes = " ".join(e["price"]["notes"])
    assert ("0,504 €" in notes and "19/02/2026" in notes) if attendu == 0.573 else "19/02/2026" in notes


def test_deux_sources_d_accord_on_garde_le_prix_publie(con, profile, tmp_path):
    borne(con, "FREXE1", 50.0, dc=1)
    irve.import_qualicharge_tariffs(con, fichier(tmp_path, [ligne(["FREXE1E1"], [kwh(0.57)], start="2026-02-19T00:00:00Z")]),
                                    datetime(2027, 1, 13, tzinfo=PARIS))
    assert prix(con, reseau("2027-01-13"), profile, "FREXE1")["price"]["source"] == "qualicharge"


# ---- 2.7
FRAIS = [{"price_components": [{"type": "ENERGY", "price": 0.433}, {"type": "PARKING_TIME", "price": 4.5}],
          "restrictions": {"start_time": "08:00", "end_time": "20:00"}}, kwh(0.433)]
ATTENTE = [{"language": "en", "text": "Idle fee starts 30 minutes after charging ends."}]


@pytest.fixture
def attente(con, tmp_path):
    borne(con, "FRFRAIS", 22.0)
    irve.import_qualicharge_tariffs(con, fichier(tmp_path, [ligne(["FRFRAISE1"], FRAIS, tariff_alt_text=ATTENTE)]), MIDI)
    r = dict(con.execute("SELECT * FROM station WHERE id_station='FRFRAIS'").fetchone())
    return pricing_for(con, r)


def pricing_for(con, r, rules=()):
    from chargeplan.chargers import pricing_for as f
    return f(con, list(rules), r, False, MIDI)[0]


@pytest.mark.parametrize("minutes,du", [(25, 0), (60, 2.25), (30, 0)])
def test_l_attente_n_est_comptee_qu_apres_le_delai_de_grace(attente, minutes, du):
    t0 = MIDI.replace(hour=10)
    sans = evaluate_tariff(attente, t0, [(60, 7, 7)])[0]
    assert evaluate_tariff(attente, t0, [(60, 7, 7)], idle_minutes=minutes)[0] - sans == pytest.approx(du, abs=0.08)


def test_l_heure_limite_tient_compte_du_delai_de_grace(attente):
    t0 = MIDI.replace(hour=10)
    until, why = _deadline(attente, t0, t0 + timedelta(hours=2))
    assert until == t0 + timedelta(hours=2, minutes=30) and "0,075 €/min" in why


def test_la_fiche_dit_les_frais_apres_la_charge(con, attente, profile):
    notes = " ".join(prix(con, [], profile, "FRFRAIS")["price"]["notes"])
    assert "après la charge : 0,075 €/min de 8 h à 20 h, au bout de 30 min" in notes


def test_le_delai_connu_du_reseau_vaut_pour_le_tarif_publie(con, profile, tmp_path):
    borne(con, "FREXE2", 22.0)
    irve.import_qualicharge_tariffs(con, fichier(tmp_path, [ligne(["FREXE2E1"], FRAIS)]), MIDI)
    regle = load_network_rules({"networks": [{"match": {"id_station": "^FREXE"}, "ac": {"eur_kwh": 0.433}, "fallback": True,
                                              "idle": [{"eur_min": 0.075, "grace_min": 30}]}]})
    r = dict(con.execute("SELECT * FROM station WHERE id_station='FREXE2'").fetchone())
    t = pricing_for(con, r, regle)
    assert evaluate_tariff(t, MIDI, [(60, 7, 7)], idle_minutes=25)[0] == pytest.approx(7 * 0.433)


def test_totalenergies_compte_la_connexion_des_45_minutes(profile, rules):
    st = {"operator": "TotalEnergies", "id_station": "FRX", "max_dc_kw": 50}
    r = pricing.match_rule(rules, st, True, fallback=True)
    t = pricing.rule_tariff(r, True)
    assert r.dc.energy_eur_kwh == pytest.approx(0.55)
    total = evaluate_tariff(t, MIDI, [(66, 45, 41)])[0]
    assert total == pytest.approx(45 * 0.55 + 21 * 0.50, abs=0.6)
    assert pricing.match_rule(rules, {**st, "max_dc_kw": 175}, True, fallback=True).dc.energy_eur_kwh == pytest.approx(0.65)


# ---- 2.8
def test_une_borne_en_acces_reserve_le_dit_et_passe_derriere(con, profile, rules):
    borne(con, "FRLIBRE", 22.0)
    borne(con, "FRRESERVE", 22.0, access="Accès réservé")
    borne(con, "FRPUBLIC", 22.0, access="Accès réservé", operator="Electra")
    par = {e["id_station"]: e for e in near(con, *ICI, 3, profile, [], ChargeRequest(20, 80, MIDI, "ac"), limit=50)}
    dit = {k: any("accès réservé" in r for r in v["reliability"]["reasons"]) for k, v in par.items()}
    assert dit["FRRESERVE"] and not dit["FRLIBRE"] and not dit["FRPUBLIC"]
    assert list(par).index("FRLIBRE") < list(par).index("FRRESERVE")


def test_une_station_pour_camions_n_est_jamais_proposee(con, profile, rules):
    borne(con, "FRCAMION", 400.0, dc=1, operator="Milence", access="Accès réservé")
    assert "FRCAMION" not in [e["id_station"] for e in near(con, *ICI, 3, profile, rules, ChargeRequest(20, 80, MIDI))]


# ---- 2.9
def test_plusieurs_tarifs_pour_un_point_l_ordre_du_fichier_ne_compte_pas(con, profile, tmp_path):
    borne(con, "FRPLUS", 22.0)
    lignes = [ligne(["FRPLUSE1"], [kwh(0.35)], ident="ECO"), ligne(["FRPLUSE1"], [kwh(0.45)], ident="RAPIDE"),
              ligne(["FRPLUSE1"], [kwh(0.40)], ident="NORMAL")]
    for k, ordre in enumerate((lignes, lignes[::-1])):
        irve.import_qualicharge_tariffs(con, fichier(tmp_path, ordre, f"p{k}.csv"), MIDI)
        assert prix(con, [], profile, "FRPLUS")["eur_kwh"] == pytest.approx(0.45)   # à date égale, le plus cher


def test_le_paiement_a_l_acte_passe_avant_les_autres(con, profile, tmp_path):
    borne(con, "FRACTE", 22.0)
    irve.import_qualicharge_tariffs(con, fichier(tmp_path, [
        ligne(["FRACTEE1"], [kwh(0.44)], ident="A", type="AD_HOC_PAYMENT"),
        ligne(["FRACTEE1"], [kwh(0.30)], ident="B", start="2026-06-01T00:00:00Z")]), MIDI)
    assert prix(con, [], profile, "FRACTE")["eur_kwh"] == pytest.approx(0.44)


def test_deux_versions_du_meme_tarif_ne_se_melangent_pas(con, profile, tmp_path):
    borne(con, "FRVERS", 22.0)
    irve.import_qualicharge_tariffs(con, fichier(tmp_path, [
        ligne(["FRVERSE1"], [kwh(0.50)], ident="V", start="2026-06-01T00:00:00Z"),
        ligne(["FRVERSE1"], [kwh(0.20, start_time="22:00", end_time="06:00"), kwh(0.30)], ident="V", start="2025-01-01T00:00:00Z")]), MIDI)
    assert prix(con, [], profile, "FRVERS")["eur_kwh"] == pytest.approx(0.50)
    assert prix(con, [], profile, "FRVERS", at=MIDI.replace(hour=23))["eur_kwh"] == pytest.approx(0.50)


# ---- 2.10
def test_dans_une_grande_ville_la_plus_proche_ne_manque_jamais(con, profile):
    con.executemany("INSERT INTO station(id_station, name, lat, lon, max_kw, max_ac_kw, has_ac, has_t2, tarif_ids) VALUES(?,?,?,?,22,22,1,1,'[]')",
                    [(f"FRV{k}", f"Ville {k}", 48.80 + (k % 80) / 1000, 2.30 + (k // 80) / 1000) for k in range(6000)])
    con.execute("INSERT INTO station(id_station, name, lat, lon, max_kw, max_ac_kw, has_ac, has_t2, tarif_ids) VALUES('FRICI','Ici',48.9001,2.4001,22,22,1,1,'[]')")
    con.execute("DELETE FROM station_rtree")
    con.execute("INSERT INTO station_rtree SELECT id, lon, lon, lat, lat FROM station")
    rows = db.stations_in_bbox(con, 2.2, 48.7, 2.6002, 49.1002, limit=100)
    assert rows[0]["id_station"] == "FRICI"
    assert len(db.stations_in_bbox(con, 2.2, 48.7, 2.6002, 49.1002, limit=100, min_kw=50)) == 0


# ---- 2.13
def test_un_point_sorti_du_fichier_national_n_est_plus_libre(con, tmp_path):
    now = datetime.now(timezone.utc)
    assert favorites.points(con, "FRLDLPLFR9001", now)[1]["state"] == "libre"
    con.execute("UPDATE dyn SET fetched_at=? WHERE id_pdc='FRLDLPLFR9001E1'", ((now - timedelta(days=2)).isoformat(),))
    con.commit()
    assert favorites.points(con, "FRLDLPLFR9001", now)[1]["state"] != "libre"


# ---- 2.14
@pytest.mark.parametrize("texte,kwh_,minute,forfait,note", [
    ("0,42€KWHHT", 0.504, None, 0, "HT"),
    ("0,30 €/kWh, branché sans charger : 0,12 € par minute", 0.30, None, 0, "après la charge"),
    ("0,30 €/kWh, 30 minutes après la recharge 2.40€/h", 0.30, None, 0, "après la charge"),
    ("0,35€/kWh + 0,03€/min entre 6h et 18h, 15€ la session entre 18h et 6h", 0.35, 0.03, 15, "selon l'heure"),
])
def test_textes_libres_mal_lus(texte, kwh_, minute, forfait, note):
    p = parse_tarification(texte)
    assert p.energy_eur_kwh == pytest.approx(kwh_) and p.session_eur == forfait
    assert (p.time_eur_min == pytest.approx(minute)) if minute else p.time_eur_min is None
    assert note in " ".join(p.notes)


def test_les_centimes_d_un_prix_ne_changent_pas_le_suivant():
    assert parse_tarification("0,35cts/kWh puis 45 cts/kWh").energy_eur_kwh == pytest.approx(0.45)


# ---- 2.15
def test_les_frais_d_attente_qui_demandent_une_charge_commencee(con, tmp_path):
    borne(con, "FRMINI", 22.0)
    irve.import_qualicharge_tariffs(con, fichier(tmp_path, [ligne(["FRMINIE1"], [
        {"price_components": [{"type": "ENERGY", "price": 0.45}, {"type": "PARKING_TIME", "price": 18}], "restrictions": {"min_kwh": 0.1}},
        kwh(0.45)])]), MIDI)
    t = pricing_for(con, dict(con.execute("SELECT * FROM station WHERE id_station='FRMINI'").fetchone()))
    assert _deadline(t, MIDI, MIDI + timedelta(hours=1))[0] == MIDI + timedelta(hours=1)


# ---- 2.18
def test_une_septieme_favorite_est_refusee_pas_echangee_en_silence(con):
    for k in range(7):
        borne(con, f"FRFAV{k}")
    for k in range(6):
        favorites.set_rank(con, f"FRFAV{k}", k + 1)
    with pytest.raises(ValueError, match="6 favorites"):
        favorites.set_rank(con, "FRFAV6", 1)
    assert len(favorites.ranks(con)) == 6
    assert favorites.set_rank(con, "FRFAV5", 1)["FRFAV5"] == 1      # changer l'ordre reste possible


# ---- 5a.2, 5a.9, 5b.9
def test_une_suite_de_chiffres_ne_gele_pas_le_serveur():
    t = time.perf_counter()
    for _ in range(20):
        parse_tarification("9" * 300)
    assert time.perf_counter() - t < 0.1


def test_des_points_virgules_dans_un_texte_ne_changent_pas_le_separateur(tmp_path):
    c = db.connect(tmp_path / "p.sqlite")
    entete, premiere, reste = v2_csv().split("\n", 2)
    p = tmp_path / "piege.csv"
    p.write_text("\n".join([entete, premiere.replace("IZIVIA FAST - McDonald's - Vallon", ";" * 20000), reste]), encoding="utf-8")
    assert irve.import_static(c, p)["stations"] >= 8


# ---- 9.3
def test_l_import_rend_la_main_et_garde_les_memes_bornes(tmp_path):
    """Les points partent par paquets : mêmes stations, mêmes totaux qu'avant."""
    c = db.connect(tmp_path / "i.sqlite")
    p = tmp_path / "s.csv"
    p.write_text(v2_csv(), encoding="utf-8")
    irve.import_static(c, p)
    r = dict(c.execute("SELECT * FROM station WHERE id_station='FRTSLPLAINE'").fetchone())
    assert (r["n_pdc"], r["max_dc_kw"], r["has_ccs"], r["max_ac_kw"]) == (24, 250.0, 1, 0.0)
    assert c.execute("SELECT COUNT(*) FROM pdc WHERE id_station='FRTSLPLAINE'").fetchone()[0] == 24


# ---- trouvé en route : les minutes déjà branchées avançaient aussi l'horloge
def test_les_minutes_deja_branchees_ne_font_pas_avancer_l_heure_du_tarif():
    r = load_network_rules({"networks": [{"match": {}, "ac": {"eur_kwh": 0.40}, "windows": [{"from": "20:00", "to": "08:00", "eur_kwh": 0.10}]}]})[0]
    t = pricing.rule_tariff(r, False)
    assert evaluate_tariff(t, MIDI.replace(hour=17), [(60, 10, 10)], elapsed=240)[0] == pytest.approx(4.0)


def test_un_prix_a_la_minute_ne_porte_une_troisieme_decimale_que_si_elle_compte():
    from chargeplan import money
    assert money.fine(0.5) == "0,50 €" and money.fine(0.075) == "0,075 €" and money.eur(0.1, 3) == "0,100 €"


# ---- contrôle de sécurité du 24/12/2026 : le fichier est public, chacun peut y écrire
PIEGES_2 = {
    "délai glissé dans le prix": [{"price_components": [{"type": "PARKING_TIME", "price": 4, "grace_min": "x"}, {"type": "ENERGY", "price": 0.4}]}],
    "seuil trop grand pour un nombre": [kwh(0.4, min_power=10 ** 400)],
    "des milliers d'éléments": [kwh(0.4, min_power=k) for k in range(5000)],
    "des milliers de prix": [{"price_components": [{"type": "TIME", "price": 1}] * 5000}],
}


@pytest.mark.parametrize("elements", PIEGES_2.values(), ids=PIEGES_2.keys())
def test_un_tarif_piege_ne_gele_ni_ne_casse_rien(tarifs_d_hier, profile, rules, tmp_path, elements):
    irve.import_qualicharge_tariffs(tarifs_d_hier, fichier(tmp_path, [
        ligne(["FRLDLPLFR9001E0"], elements, ident="PIEGE"),
        ligne(["FRLDLPLFR9001E1", "FRALLEGO9000001E0", "FRALLEGO9000001E1"], [kwh(0.41)], ident="BON")]), MIDI)
    t = time.perf_counter()
    found = near(tarifs_d_hier, 46.10, 2.23, 20, profile, rules, ChargeRequest(20, 80, MIDI), include_unusable=True)
    assert "FRLDLPLFR9001" in {e["id_station"] for e in found} and time.perf_counter() - t < 2
    assert not [r for r in tarifs_d_hier.execute("SELECT components FROM tariff") if "grace_min" in r[0]]


@pytest.mark.parametrize("extra", [{"min_price": {"excl_vat": "x"}}, {"last_updated": {"a": 1}}, {"id": "\ud800"}, {"max_price": 1e400}, {"min_price": [1]}])
def test_un_champ_illisible_n_arrete_pas_l_import(tarifs_d_hier, tmp_path, extra):
    irve.import_qualicharge_tariffs(tarifs_d_hier, fichier(tmp_path, [
        ligne(["FRLDLPLFR9001E0"], [kwh(0.41)], **{"ident": "X", **extra} if "id" not in extra else {"ident": extra["id"]}),
        ligne(["FRLDLPLFR9001E1", "FRALLEGO9000001E0", "FRALLEGO9000001E1"], [kwh(0.41)], ident="BON")]), MIDI)
    assert hier(tarifs_d_hier) >= 3


@pytest.mark.parametrize("restr,comps", [('{"min_power": 1' + "0" * 400 + '}', '[{"type": "ENERGY", "price": 0.4}]'), ("[" * 100000, "[]"),
                                         ("{}", '[{"type": "PARKING_TIME", "price": 4, "grace_min": "x"}]')])
def test_un_tarif_piege_deja_en_base_ne_casse_pas_la_recherche(tarifs_d_hier, profile, rules, restr, comps):
    tarifs_d_hier.execute("UPDATE tariff SET restrictions=?, components=?", (restr, comps))
    tarifs_d_hier.commit()
    assert near(tarifs_d_hier, 46.10, 2.23, 20, profile, rules, ChargeRequest(20, 80, MIDI), include_unusable=True)


def test_l_autre_fichier_de_tarifs_est_verifie_aussi(con, tmp_path):
    p = tmp_path / "t.csv"
    p.write_text('tarif_id,element_index,restrictions,price_components\n'
                 'A,0,{},"[{""type"": ""ENERGY"", ""price"": 0.4}]"\nB,0,"{""start_time"": ""8h""}","[{""type"": ""ENERGY"", ""price"": 0.4}]"\n')
    irve.load(con, {"tarifs": {"path": p, "loader": "tarifs"}})
    assert {r[0] for r in con.execute("SELECT tarif_id FROM tariff WHERE tarif_id IN ('A','B')")} == {"A"}


@pytest.mark.parametrize("point", ["FR\ud800E1", "F" * 5000, "", 12, None])
def test_un_identifiant_de_point_piege_n_arrete_pas_l_import(tarifs_d_hier, tmp_path, point):
    out = irve.import_qualicharge_tariffs(tarifs_d_hier, fichier(tmp_path, [
        ligne([point, "FRLDLPLFR9001E0"], [kwh(0.41)], ident="MIXTE"),
        ligne(["FRLDLPLFR9001E1", "FRALLEGO9000001E0", "FRALLEGO9000001E1"], [kwh(0.41)], ident="BON")]), MIDI)
    assert out["points"] == 4


@pytest.mark.parametrize("index", ["9" * 30, "-1", "", "x"])
def test_un_numero_d_element_demesure_n_arrete_pas_l_import(con, tmp_path, index):
    p = tmp_path / "t.csv"
    p.write_text(f"tarif_id,element_index,restrictions,price_components\nA,{index},{{}},[]\n,0,{{}},[]\nB,0,{{}},[]\n", encoding="utf-8")
    assert irve.import_tariffs(con, p) == {"éléments": 1, "illisibles": 2}
