"""« Si tu es juste » : ce que chaque geste rapporte sur un trajet serré, sans jamais promettre plus que les mesures."""

import pytest

from chargeplan import tight
from chargeplan.energy import trip_energy
from chargeplan.profiles import load_profile

SCENIC = load_profile("profiles/renault_scenic_etech_87.yaml")


def en(km=200, highway=0.8, temp=2.0, reserve=15.0):
    return trip_energy(SCENIC, km, highway, temp, reserve)


def test_rouler_a_110_rend_ce_que_l_essai_a_mesure():
    # 100 km d'autoroute au doux, 26,2 puis 22,1 kWh/100 mesurés : 4,7 points sur 87 kWh
    e = trip_energy(SCENIC, 100, 1.0, 20.0, 15.0, observed_kwh_100=26.2 / SCENIC.consumption.highway_factor)
    g = tight.slower(SCENIC, e, minutes=60)
    assert g["points"] == pytest.approx(4.7, abs=0.1)
    assert g["minutes"] == 8  # 100 km à 110 plutôt qu'à 130


def test_sans_autoroute_ralentir_n_est_pas_propose():
    assert tight.slower(SCENIC, en(highway=0.05), minutes=150) is None


def test_chauffage_jamais_plus_que_le_froid_compte_dans_le_trajet():
    """Le modèle compte le froid aux km : on ne peut pas rendre plus que ce qu'il a retiré."""
    e = en(km=15, highway=0.0, temp=0.0)
    cold = e.soc_used_pct - trip_energy(SCENIC, 15, 0.0, 20.0, 15.0).soc_used_pct
    g = tight.heating(SCENIC, e, minutes=60)
    assert g is None or g["points"] <= cold + 0.05


def test_chauffage_absent_quand_il_fait_doux():
    assert tight.heating(SCENIC, en(temp=16.0), minutes=150) is None


def test_un_trajet_large_n_en_parle_pas():
    assert tight.advise(SCENIC, en(km=80), minutes=60, soc=90) is None


def test_un_trajet_hors_de_portee_n_en_parle_pas():
    """Il manque 40 points : aucun geste n'y suffit, le proposer serait dangereux."""
    assert tight.advise(SCENIC, en(km=330), minutes=230, soc=65) is None


def test_un_trajet_serre_dit_ce_que_ca_change():
    e = en()
    soc = e.soc_used_pct + 6  # on arriverait à 6 %, sous la marge
    t = tight.advise(SCENIC, e, minutes=130, soc=soc)
    assert t["arrival"] == 6
    assert [g["key"] for g in t["gestures"]] == ["vitesse", "chauffage"]
    assert t["arrival_with"] == pytest.approx(6 + sum(g["points"] for g in t["gestures"]), abs=1)
    assert t["enough"] is (t["arrival_with"] >= 15)


def test_dit_quand_les_gestes_ne_suffisent_pas():
    e = en(km=120, highway=0.2, temp=12.0)
    t = tight.advise(SCENIC, e, minutes=100, soc=e.soc_used_pct + 1)
    assert t["enough"] is False and "recharge" in t["text"].lower()


def test_l_api_des_applis_le_donne():
    """Le même calcul arrive à l'iPhone : le modèle de l'API v1 l'accepte tel quel."""
    from chargeplan.api_v1 import Tight
    e = en()
    t = Tight(**tight.advise(SCENIC, e, minutes=130, soc=e.soc_used_pct + 6))
    assert t.arrival == 6 and t.gestures[0].points > 1 and t.gestures[0].minutes > 0
