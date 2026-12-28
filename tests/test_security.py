"""Garde-fous de l'API avant la publication du code (audit du 8/12/2026)."""

import os
import stat

import pytest
from fastapi.testclient import TestClient

from chargeplan import notify, security
from chargeplan.api import create_app

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)


def test_sans_cle_configuree_une_cle_est_creee_et_exigee(svc):  # noqa: F811
    svc.cfg["api"]["local_without_key"] = False
    svc.cfg["api"]["token"] = None
    try:
        app = create_app(svc, with_jobs=False)
        path = svc.cfg.data_dir / security.TOKEN_FILE
        key = path.read_text().strip()
        assert len(key) >= 40 and stat.S_IMODE(os.stat(path).st_mode) == 0o600
        c = TestClient(app)
        assert c.get("/api/prefs").status_code == 401              # même depuis la machine : la clé est exigée
        assert c.get("/api/prefs", headers={"Authorization": f"Bearer {key}"}).status_code == 200
        # au lancement suivant, la même clé
        create_app(svc, with_jobs=False)
        assert svc.cfg["api"]["token"] == key
    finally:
        svc.cfg["api"]["token"] = None
        svc.cfg["api"]["local_without_key"] = True


def test_une_cle_trop_courte_est_refusee(svc):  # noqa: F811
    svc.cfg["api"]["token"] = "court"
    try:
        with pytest.raises(SystemExit):   # même en mode « cette machine sans clé » : une clé donnée est contrôlée
            create_app(svc, with_jobs=False)
    finally:
        svc.cfg["api"]["token"] = None


def test_acces_local_sans_cle_ni_rebinding_ni_autre_site(svc):  # noqa: F811
    c = TestClient(create_app(svc, with_jobs=False))
    assert c.get("/api/prefs").status_code == 200
    # une page piégée qui fait pointer son nom vers 127.0.0.1 envoie son nom à elle
    assert c.get("/api/prefs", headers={"Host": "piege.exemple:8080"}).status_code == 401
    # une page ouverte sur un autre site ne commande rien, même par un formulaire
    assert c.post("/api/refresh", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 401
    assert c.post("/api/refresh", headers={"Origin": "https://piege.exemple"}).status_code == 401
    assert c.post("/api/refresh", headers={"Origin": "null"}).status_code == 401
    assert c.get("/api/prefs", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200


def test_bouton_signe_une_seule_fois_et_jamais_par_un_lien(svc):  # noqa: F811
    svc.cfg["api"]["token"] = "jeton.de.test.assez.long.pour.les.tests"
    try:
        c = TestClient(create_app(svc, with_jobs=False))
        url = notify.signed_path(svc.cfg["api"], "/api/ping")
        assert c.get(url).status_code == 401           # ouvert dans un navigateur : rien ne part
        assert c.post(url).status_code == 200
        assert c.post(url).status_code == 401          # rejoué : refusé
        # la clé dans l'adresse sert à lire, jamais à commander
        assert c.get("/api/prefs?token=jeton.de.test.assez.long.pour.les.tests").status_code == 200
        assert c.post("/api/refresh?token=jeton.de.test.assez.long.pour.les.tests").status_code == 401
    finally:
        svc.cfg["api"]["token"] = None


def test_trop_d_essais_rates_puis_attente(svc):  # noqa: F811
    svc.cfg["api"]["token"] = "jeton.de.test.assez.long.pour.les.tests"
    try:
        c = TestClient(create_app(svc, with_jobs=False), client=("100.64.0.9", 1234))
        for _ in range(30):
            assert c.get("/api/prefs", headers={"Authorization": "Bearer faux"}).status_code == 401
        assert c.get("/api/prefs", headers={"Authorization": "Bearer faux"}).status_code == 429
        good = {"Authorization": "Bearer jeton.de.test.assez.long.pour.les.tests"}
        assert c.get("/api/prefs", headers=good).status_code == 200        # une bonne clé passe toujours
        # derrière un relais, la source est la dernière adresse ajoutée : la falsifier devant ne fait pas repartir à zéro
        relay = TestClient(c.app)
        for i in range(30):
            relay.get("/api/prefs", headers={"Authorization": "Bearer faux", "X-Forwarded-For": f"1.2.3.{i}, 100.64.0.11"})
        assert relay.get("/api/prefs", headers={"Authorization": "Bearer faux",
                                                "X-Forwarded-For": "9.9.9.9, 100.64.0.11"}).status_code == 429
    finally:
        svc.cfg["api"]["token"] = None


def test_corps_trop_gros_entetes_et_pas_de_docs(svc):  # noqa: F811
    c = TestClient(create_app(svc, with_jobs=False))
    r = c.post("/api/places", content=b"{" + b" " * (70 * 1024) + b"}", headers={"Content-Type": "application/json"})
    assert r.status_code == 413
    r = c.get("/")
    assert r.headers["X-Content-Type-Options"] == "nosniff" and "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert c.get("/docs").status_code == 404 and c.get("/redoc").status_code == 404


def test_rebinding_nom_d_hote():
    assert security._host_name("127.0.0.1:8080") == "127.0.0.1"
    assert security._host_name("[::1]:8080") == "::1"
    assert security._host_name("localhost") == "localhost"
    assert security._host_name("Piege.Exemple:80") == "piege.exemple"


def test_delai_entre_deux_commandes():
    cd = security.Cooldown(20)
    assert cd.wait("klaxon", now=1000) == 0
    assert cd.wait("klaxon", now=1005) == 16
    assert cd.wait("feux", now=1005) == 0
    assert cd.wait("klaxon", now=1021) == 0


def test_releve_du_futur_et_commandes_espacees(svc):  # noqa: F811
    from datetime import datetime, timedelta, timezone
    c = TestClient(create_app(svc, with_jobs=False))
    futur = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    assert c.post("/api/v1/vehicle/readings", json={"ts": futur, "soc": 50}).status_code == 422
    first = c.post("/api/v1/vehicle/horn").status_code
    assert first in (200, 409, 502) and c.post("/api/v1/vehicle/horn").status_code == 429


def test_un_joker_n_annule_pas_tous_les_rappels(svc):  # noqa: F811
    from datetime import datetime, timezone
    notify.schedule(svc.con, "soir:a", datetime.now(timezone.utc), "A", "a", 3)
    notify.schedule(svc.con, "hvac:b", datetime.now(timezone.utc), "B", "b", 3)
    c = TestClient(create_app(svc, with_jobs=False))
    assert c.post("/api/comfort/skip?key=%25").status_code == 404   # aucun rappel de ce nom
    assert {r["key"] for r in notify.pending(svc.con)} >= {"soir:a", "hvac:b"}


def test_mode_local_ni_reseau_ni_appairage(svc):  # noqa: F811
    app = create_app(svc, with_jobs=False)
    # une machine du réseau qui envoie « Host: localhost » n'est pas la machine elle-même
    lan = TestClient(app, client=("192.168.1.20", 4000), base_url="http://localhost:8080")
    assert lan.get("/api/prefs").status_code == 401
    # même la machine elle-même ne relie pas d'appareil sans la clé principale (un tunnel vers ce port suffirait)
    assert TestClient(app).post("/api/v1/pairing").status_code == 403
    assert security.is_loopback_bind("127.0.0.1") and not security.is_loopback_bind("0.0.0.0")


def test_droits_du_dossier_des_donnees(tmp_path):
    d = tmp_path / "donnees"
    d.mkdir(mode=0o755)
    (d / "chargeplan.sqlite").write_text("x")
    os.chmod(d / "chargeplan.sqlite", 0o644)
    security.tighten_data_dir(d)
    assert stat.S_IMODE(os.stat(d).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(d / "chargeplan.sqlite").st_mode) == 0o600
