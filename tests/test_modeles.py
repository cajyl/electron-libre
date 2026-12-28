"""Plusieurs voitures (9/12/2026) : ce que chaque modèle accepte se lit dans la table de renault-api."""

import json

import pytest

from chargeplan.vehicle import RenaultProvider


@pytest.mark.parametrize("code, limite, clim, klaxon", [
    ("XCB1SE", True, True, True),      # Scénic E-Tech
    ("XCB1VE", True, True, True),      # Mégane E-Tech
    ("X102VE", False, True, False),    # Zoe phase 2 : pas de limite à distance, pas de klaxon documenté
    ("X101VE", False, True, False),    # Zoe phase 1 : klaxon non documenté, donc pas proposé
    ("X071VE", False, True, False),    # Twingo électrique
])
def test_ce_que_chaque_modele_accepte(tmp_path, code, limite, clim, klaxon):
    cred = tmp_path / "renault.json"
    cred.write_text(json.dumps({"model_code": code}))
    prov = RenaultProvider(cred)
    assert (prov.supports_limit, prov.supports_hvac, prov.supports_horn) == (limite, clim, klaxon)


def test_sans_connexion_rien_n_est_propose(tmp_path):
    prov = RenaultProvider(tmp_path / "absent.json")
    assert not (prov.supports_limit or prov.supports_hvac or prov.supports_horn)


# ---- profil choisi tout seul

from chargeplan import profiles  # noqa: E402

ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent


def test_capacite_deduite_de_l_historique():
    # kWh reçus / % gagnés ; les charges de moins de 15 points ne comptent pas
    rows = [(20, 80, 50.4), (30, 90, 51.0), (10, 60, 41.5), (50, 55, 9.0), (40, 100, 50.0)]
    assert profiles.capacity_from_charges(rows) == 83.7   # médiane de 83,0 ; 83,3 ; 84,0 ; 85,0
    assert profiles.capacity_from_charges(rows[:2]) is None          # trop peu de charges


def test_choix_du_profil():
    cat = profiles.catalog(ROOT / "profiles")
    assert profiles.choose(cat, "XCB1SE")["id"] == "renault_scenic_etech_87"
    assert profiles.choose(cat, "xcb1se", 84.0)["id"] == "renault_scenic_etech_87"
    assert profiles.choose(cat, "ZZZZZZ") is None and profiles.choose(cat, None) is None
    assert any(p["id"] == profiles.GENERIC_ID for p in cat)
    # deux batteries pour un même modèle : la plus proche de la mesure
    two = [{"id": "a40", "models": ["X"], "usable_kwh": 40.0, "default": True},
           {"id": "a52", "models": ["X"], "usable_kwh": 52.0, "default": False}]
    assert profiles.choose(two, "X")["id"] == "a40"
    assert profiles.choose(two, "X", 50.1)["id"] == "a52"


def test_le_service_prend_le_profil_du_modele(svc, tmp_path):  # noqa: F811
    svc.cfg["vehicle"].update(profile="auto", provider="renault")
    (svc.cfg.data_dir / "renault.json").write_text(json.dumps({"model_code": "XCB1SE"}))
    p = svc.resolve_profile()
    assert p.id == "renault_scenic_etech_87" and p.chosen == {"auto": True, "model_code": "XCB1SE",
                                                              "capacity_kwh": None, "generic": False}
    # voiture inconnue : le profil générique, à la capacité mesurée
    (svc.cfg.data_dir / "renault.json").write_text(json.dumps({"model_code": "ZZZZZZ"}))
    for s, e, k in [(20, 80, 30.6), (30, 90, 31.2), (10, 60, 25.5)]:
        svc.con.execute("INSERT INTO charge_history(start_ts, soc_start, soc_end, kwh) VALUES(?,?,?,?)",
                        (f"2026-12-0{s // 10}T10:00:00Z", s, e, k))
    p = svc.resolve_profile()
    assert p.id == "generique" and p.usable_kwh == 51.0 and p.chosen["generic"] is True


from .test_v2 import svc  # noqa: E402,F401  (fixture réutilisée)


def test_catalogue_des_profils_renault_et_dacia():
    cat = profiles.catalog(ROOT / "profiles")
    for p in cat:   # chaque profil se charge et décrit une voiture plausible
        prof = profiles.load_profile(p["path"])
        assert 15 <= prof.usable_kwh <= 100 and prof.ac_max_kw > 0 and 12 <= prof.consumption.reference_kwh_100 <= 22
    codes = {m for p in cat for m in p["models"]}
    for code in codes:   # un seul profil par défaut par modèle
        assert sum(1 for p in cat if code in p["models"] and p["default"]) == 1, code
    # la batterie mesurée départage les versions d'un même modèle
    assert profiles.choose(cat, "X102VE")["id"] == "renault_zoe_ze50"
    assert profiles.choose(cat, "X102VE", 40.2)["id"] == "renault_zoe_ze40_ph2"
    assert profiles.choose(cat, "R5E1VE", 38.9)["id"] == "renault_5_etech_40"
    assert profiles.choose(cat, "R5E1VE", 50.7)["id"] == "renault_5_etech_52"
    assert profiles.choose(cat, "XCB1SE", 58.0)["id"] == "renault_scenic_etech_60"
    assert profiles.choose(cat, "XCB1SE", 84.0)["id"] == "renault_scenic_etech_87"
    assert profiles.choose(cat, "XBG2VE")["id"] == "dacia_spring"
    # sans prise rapide, aucune borne DC
    assert profiles.load_profile(ROOT / "profiles" / "renault_zoe_ze40.yaml").dc_connector is None


def test_le_catalogue_ignore_les_fichiers_caches_du_mac(tmp_path):
    # vu le 9/12/2026 : une copie faite depuis un Mac glisse « ._x.yaml » (binaire) à côté de chaque profil
    (tmp_path / "a.yaml").write_text("id: a\nname: A\nusable_kwh: 40\n", encoding="utf-8")
    (tmp_path / "._a.yaml").write_bytes(b"\x00\x05\x16\x07\xa3\xff")
    (tmp_path / "b.yaml").write_bytes(b"\xa3 pas de l'UTF-8")
    assert [p["id"] for p in profiles.catalog(tmp_path)] == ["a"]


def test_sans_dossier_des_profils_le_serveur_dit_quoi_faire(svc):  # noqa: F811
    """Un `compose` recopié sans le dossier `profiles` : Docker en crée un vide, et le serveur redémarrait en boucle sur
    « StopIteration »."""
    svc.cfg.raw["vehicle"]["profile"] = "auto"
    vide = svc.cfg.base_dir / "profiles"
    vide.mkdir()
    avant = svc.profile
    assert svc.resolve_profile() is avant                 # en route, elle garde celui qu'elle a
    svc.profile = None
    with pytest.raises(SystemExit, match="profiles") as e:
        svc.resolve_profile()
    assert str(vide) in str(e.value)
