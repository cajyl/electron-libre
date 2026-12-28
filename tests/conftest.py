"""Jeu d'essai : les bornes de la journée du 5 décembre 2026 autour de Les Granges."""

import csv
import io
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from chargeplan import db, irve
from chargeplan.config import PKG
from chargeplan.pricing import load_network_rules
from chargeplan.profiles import load_profile

ROOT = Path(__file__).resolve().parent.parent
V2_HEADER = ("nom_amenageur,siren_amenageur,contact_amenageur,nom_operateur,contact_operateur,telephone_operateur,"
             "nom_enseigne,id_station_itinerance,id_station_local,nom_station,implantation_station,adresse_station,"
             "code_insee_commune,coordonneesXY,nbre_pdc,id_pdc_itinerance,id_pdc_local,puissance_nominale,"
             "prise_type_ef,prise_type_2,prise_type_combo_ccs,prise_type_chademo,prise_type_autre,gratuit,"
             "paiement_acte,paiement_cb,paiement_autre,tarification,condition_acces,reservation,horaires,"
             "accessibilite_pmr,restriction_gabarit,station_deux_roues,raccordement,num_pdl,"
             "date_mise_en_service,observations,date_maj,cable_t2_attache").split(",")

NOW = datetime.now(timezone.utc)

# (id_station, nom, opérateur, enseigne, lat, lon, nb_pdc, kW, t2, ccs, tarification, date_maj)
STATIONS = [
    ("FRIZFPFAST901", "IZIVIA FAST - McDonald's - Vallon", "IZIVIA", "IZIVIA FAST", 46.0355, 2.0845, 4, 150, False, True, "", "2025-10-10"),
    ("FRLDLPLFR9001", "Lidl Bourg-Neuf", "LIDL France", "Lidl", 46.0940, 2.2370, 2, 120, False, True, "0,39 €/kWh", "2026-11-01"),
    ("FRALLEGO9000001", "Allego - Burger King Bourg Neuf", "Allego", "Allego", 46.1154, 2.2332, 4, 150, False, True, "45 cts/kWh", "2026-07-12"),
    ("FRSWSE9000000001", "ALB 2x22 INTERMARCHE VALLON", "Sowatt Solutions", "Intermarché", 46.0400, 2.0880, 2, 22, True, False, "0,336 € TTC / kWh", "2026-04-29"),
    ("FRTSTHOUR0001", "Parking au temps (test 6 €/h)", "Opérateur X", "Ville", 46.0470, 2.1030, 2, 22, True, False, "6€/h en journée", "2026-06-01"),
    ("FRTSLPLAINE", "Plaine Supercharger", "Tesla", "Tesla", 46.2740, 2.1910, 24, 250, False, True, "", "2026-09-01"),
    ("FRTSLSUD", "Sud Supercharger", "Tesla", "Tesla", 46.4720, 1.7180, 36, 250, False, True, "", "2026-09-01"),
    ("FRIONCOL", "Ionity Col Nord", "Ionity", "Ionity", 46.2470, 2.3630, 6, 350, False, True, "", "2026-05-01"),
]

ROUTE = [(46.0540, 2.1200), (46.0970, 2.1530), (46.1870, 2.2230), (46.2740, 2.1930), (46.3370, 2.1030),
         (46.4670, 1.7230), (46.6110, 1.6950)]


def v2_csv() -> str:
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=V2_HEADER)
    w.writeheader()
    for sid, name, op, ens, lat, lon, n, kw, t2, ccs, tarif, maj in STATIONS:
        for i in range(n):
            w.writerow({
                "nom_amenageur": op, "nom_operateur": op, "nom_enseigne": ens, "id_station_itinerance": sid,
                "nom_station": name, "adresse_station": f"{name}, Exemple", "coordonneesXY": f"[{lon}, {lat}]",
                "nbre_pdc": n, "id_pdc_itinerance": f"{sid}E{i}", "puissance_nominale": kw,
                "prise_type_ef": "false", "prise_type_2": str(t2 or not ccs).lower(),
                "prise_type_combo_ccs": str(ccs).lower(), "prise_type_chademo": "false",
                "prise_type_autre": "false", "gratuit": "false", "paiement_acte": "true", "paiement_cb": "true",
                "tarification": tarif, "condition_acces": "Accès libre", "reservation": "false",
                "horaires": "24/7", "date_maj": maj,
            })
    # ligne avec coordonnées inversées et puissance en W : doit être corrigée
    w.writerow({"nom_operateur": "Erreurs", "nom_enseigne": "Erreurs", "id_station_itinerance": "FRERRINV",
                "nom_station": "Coordonnées inversées", "coordonneesXY": "[46.087, 2.133]",
                "id_pdc_itinerance": "FRERRINVE1", "puissance_nominale": "22000", "prise_type_2": "true",
                "prise_type_combo_ccs": "false", "date_maj": "2020-01-01"})
    return out.getvalue()


def dyn_csv(now: datetime) -> str:
    fresh = (now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old = (now - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = ["id_pdc_itinerance,etat_pdc,occupation_pdc,horodatage,etat_prise_type_2,etat_prise_type_combo_ccs,"
            "etat_prise_type_chademo,etat_prise_type_ef,etat_prise_type_mcs"]
    for i in range(4):
        rows.append(f"FRIZFPFAST901E{i},inconnu,inconnu,{old},,inconnu,,,")
    for i in range(2):
        rows.append(f"FRLDLPLFR9001E{i},en_service,{'libre' if i else 'occupe'},{fresh},,fonctionnel,,,")
    for i in range(4):
        rows.append(f"FRALLEGO9000001E{i},en_service,{'libre' if i < 2 else 'occupe'},{fresh},,fonctionnel,,,")
    return "\n".join(rows) + "\n"


@pytest.fixture
def profile():
    return load_profile(ROOT / "profiles" / "renault_scenic_etech_87.yaml", {"ac_effective_kw": 7.0})


@pytest.fixture
def rules():
    import yaml
    return load_network_rules(yaml.safe_load((PKG / "data" / "networks.yaml").read_text(encoding="utf-8")))


@pytest.fixture(autouse=True)
def sans_internet(monkeypatch):
    """Aucun essai ne sort sur Internet : vite, pareil partout, et rien de demandé aux services publics (24/12/2026 : un essai attendait
    le géocodeur de l'IGN, et bloquait quand il ne répondait pas)."""
    vrai = socket.getaddrinfo

    def local(host, *a, **k):
        nom = host.decode() if isinstance(host, bytes) else host
        if nom not in (None, "", "localhost", "127.0.0.1", "::1", "0.0.0.0"):
            raise socket.gaierror(socket.EAI_NONAME, f"pas d'Internet dans les essais ({nom})")
        return vrai(host, *a, **k)
    monkeypatch.setattr(socket, "getaddrinfo", local)


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.sqlite")
    (tmp_path / "s.csv").write_text(v2_csv(), encoding="utf-8")
    (tmp_path / "d.csv").write_text(dyn_csv(NOW), encoding="utf-8")
    irve.import_static(c, tmp_path / "s.csv")
    irve.import_dynamic(c, tmp_path / "d.csv")
    # le retour terrain du 5 décembre : les bornes rapides du McDo ont été démontées
    c.execute("INSERT INTO checkin(id_station, ts, status, note) VALUES(?,?,?,?)",
              ("FRIZFPFAST901", (NOW - timedelta(hours=1)).isoformat(), "absent", "plus de prises DC"))
    c.commit()
    return c
