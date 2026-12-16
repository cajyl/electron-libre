"""Accueil d'un serveur neuf (9/12/2026) : le premier navigateur en devient le propriétaire, sans clé à recopier,
mais seulement tant que personne ne l'a fait, dans le délai après le démarrage et depuis un réseau privé."""

import pytest
from fastapi.testclient import TestClient

from chargeplan import devices, security
from chargeplan.api import create_app

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

MASTER = "cle.principale.de.test.assez.longue"
TS = ".ts.net"   # suffixe Tailscale (écrit à part : l'export public refuse tout nom complet en .ts.net)


@pytest.fixture
def client(svc):  # noqa: F811
    # un vrai serveur : clé principale exigée, pas de mode « cette machine sans clé »
    svc.cfg["api"]["local_without_key"] = False
    svc.cfg["api"]["token"] = MASTER
    return TestClient(create_app(svc, with_jobs=False))


def bearer(k):
    return {"Authorization": f"Bearer {k}"}


def test_le_premier_navigateur_devient_proprietaire_une_seule_fois(client, svc):  # noqa: F811
    w = client.get("/api/v1/welcome").json()
    assert w["open"] is True and w["minutes"] == security.WELCOME_MINUTES and w["seconds_left"] > 0
    r = client.post("/api/v1/welcome", json={"name": "Safari sur Mac"})
    assert r.status_code == 200
    key = r.json()["key"]
    assert key.startswith("el_")
    assert svc.sent and "propriétaire" in svc.sent[-1][0]          # prévenu sur le téléphone, si ntfy est réglé
    # c'est fait : plus personne d'autre
    assert client.get("/api/v1/welcome").json() == {"open": False, "reason": "owner", "seconds_left": 0,
                                                      "minutes": security.WELCOME_MINUTES}
    assert client.post("/api/v1/welcome", json={"name": "intrus"}).status_code == 403
    # le navigateur principal lit tout et relie un iPhone, comme la clé principale
    assert client.get("/api/prefs", headers=bearer(key)).status_code == 200
    assert client.post("/api/v1/pairing", headers=bearer(key)).status_code == 200
    devs = client.get("/api/v1/devices", headers=bearer(key)).json()
    assert [(d["name"], d["role"]) for d in devs] == [("Safari sur Mac", "owner")]


def test_un_telephone_ne_relie_rien_et_le_dernier_proprietaire_reste(client, svc):  # noqa: F811
    owner = client.post("/api/v1/welcome", json={"name": "Chrome sur Mac"}).json()["key"]
    phone = devices.add(svc.con, "iPhone")
    assert client.post("/api/v1/pairing", headers=bearer(phone)).status_code == 403
    listed = client.get("/api/v1/devices", headers=bearer(owner)).json()
    ids = {d["name"]: d["id"] for d in listed}
    me, other = ids["Chrome sur Mac"], ids["iPhone"]
    # « Cet appareil » : celui qui demande, et lui seul ; la clé principale n'est aucun d'eux
    assert {d["name"]: d["current"] for d in listed} == {"Chrome sur Mac": True, "iPhone": False}
    assert not any(d["current"] for d in client.get("/api/v1/devices", headers=bearer(MASTER)).json())
    assert client.delete(f"/api/v1/devices/{me}", headers=bearer(owner)).status_code == 409   # pas de porte fermée
    assert client.delete(f"/api/v1/devices/{other}", headers=bearer(owner)).status_code == 200
    assert client.get("/api/prefs", headers=bearer(phone)).status_code == 401
    # la clé principale peut tout, même retirer le dernier navigateur principal (secours)
    assert client.delete(f"/api/v1/devices/{me}", headers=bearer(MASTER)).status_code == 200
    # l'accueil ne sert qu'une fois : il ne revient pas de lui-même (seulement `chargeplan welcome --reopen`)
    assert client.get("/api/v1/welcome").json()["reason"] == "owner"
    devices.reopen_welcome(svc.con)
    assert client.get("/api/v1/welcome").json()["open"] is True


def _restart(svc):  # noqa: F811
    return TestClient(create_app(svc, with_jobs=False))


def test_l_accueil_ne_revient_pas_apres_un_redemarrage_si_la_cle_principale_a_servi(client, svc):  # noqa: F811
    # revue de sécurité du 16/12/2026 : avant, un serveur jamais « accueilli » rouvrait l'accueil 15 min après chaque
    # redémarrage, même relié par la clé principale ; n'importe quel appareil du réseau privé pouvait le prendre
    assert client.get("/api/prefs", headers=bearer(MASTER)).status_code == 200
    again = _restart(svc)
    assert again.get("/api/v1/welcome").json()["open"] is False
    assert again.post("/api/v1/welcome", json={"name": "intrus"}).status_code == 403


def test_l_accueil_ne_revient_pas_si_un_appareil_a_ete_relie(svc):  # noqa: F811
    svc.cfg["api"]["local_without_key"] = False
    svc.cfg["api"]["token"] = MASTER
    devices.add(svc.con, "iPhone")            # relié par `chargeplan pair` ou `device-key`, sans l'accueil
    c = _restart(svc)
    assert c.get("/api/v1/welcome").json()["open"] is False
    assert c.post("/api/v1/welcome", json={"name": "intrus"}).status_code == 403


def test_un_serveur_vierge_garde_son_accueil_a_chaque_demarrage(client, svc):  # noqa: F811
    assert client.get("/api/v1/welcome").json()["open"] is True
    assert _restart(svc).get("/api/v1/welcome").json()["open"] is True
    assert _restart(svc).get("/api/v1/welcome").json()["open"] is True


def test_la_reouverture_dure_24_heures_au_plus(client, svc):  # noqa: F811
    devices.add(svc.con, "iPhone")
    assert client.get("/api/prefs", headers=bearer(MASTER)).status_code == 200
    devices.reopen_welcome(svc.con)
    c = _restart(svc)
    assert c.get("/api/prefs", headers=bearer(MASTER)).status_code == 200   # la clé principale ne la referme pas
    assert c.get("/api/v1/welcome").json()["open"] is True
    assert c.post("/api/v1/welcome", json={"name": "Safari"}).status_code == 200
    assert c.get("/api/v1/welcome").json()["open"] is False
    # une réouverture vieille de plus de 24 h ne compte plus
    svc.con.execute("DELETE FROM device WHERE role='owner'")
    svc.con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('welcome_reopen', '2020-01-01T00:00:00+00:00')")
    svc.con.commit()
    assert _restart(svc).get("/api/v1/welcome").json()["open"] is False


@pytest.mark.parametrize("headers", [
    {"X-Forwarded-For": "203.0.113.5"},                    # un relais annonce une adresse d'Internet
    {"X-Forwarded-For": "192.168.1.20, 203.0.113.5"},
    {"CF-Connecting-IP": "198.51.100.7"},                   # tunnel Cloudflare
    {"Forwarded": 'for="[2001:db8::1]";proto=https'},
    {"X-Forwarded-For": "unknown"},
    {"Tailscale-Funnel-Request": "?1"},                    # Tailscale Funnel : ouvert à Internet
    {"Sec-Fetch-Site": "cross-site"},                      # un autre site ouvert dans le même navigateur
    {"Origin": "https://piege.exemple"},
    # rebinding DNS : une page piégée fait pointer son propre nom vers ce serveur, et passe pour « la même page »
    {"Host": "piege.exemple", "Sec-Fetch-Site": "same-origin"},
    {"Host": "a.b.rebind.example:8080", "Sec-Fetch-Site": "same-origin"},
    {"X-Forwarded-Host": "piege.exemple"},
])
def test_pas_d_accueil_depuis_internet_ni_depuis_un_autre_site(client, headers):
    w = client.get("/api/v1/welcome", headers=headers).json()
    assert w["open"] is False and w["reason"] == "network"
    assert client.post("/api/v1/welcome", json={}, headers=headers).status_code == 403


@pytest.mark.parametrize("headers", [
    {},
    {"X-Forwarded-For": "100.101.102.103"},                # tailscale serve : une adresse du tailnet
    {"X-Forwarded-For": "fd7a:115c:a1e0::1"},
    {"X-Forwarded-For": "192.168.1.20:51234"},
    {"Sec-Fetch-Site": "same-origin"},
    {"Origin": "http://testserver"},
    {"Host": "192.168.1.10:8080"},
    {"Host": "nas.local:8080"},
    {"Host": "machine.tail1234" + TS, "X-Forwarded-For": "100.101.102.103"},
    {"Host": "nas:8080"},                                    # l'adresse réglée (api.public_url)
])
def test_accueil_depuis_la_maison_ou_le_tailnet(client, headers):
    assert client.get("/api/v1/welcome", headers=headers).json()["open"] is True


def test_pas_d_accueil_apres_le_delai(svc):  # noqa: F811
    svc.cfg["api"].update(local_without_key=False, token=MASTER, welcome_minutes=0)
    c = TestClient(create_app(svc, with_jobs=False))
    assert c.get("/api/v1/welcome").json()["reason"] == "late"
    assert "redémarre" in c.post("/api/v1/welcome", json={}).json()["detail"]


def test_adresses_privees():
    for ip in ("192.168.1.2", "10.0.0.1", "172.20.20.3", "100.64.1.1", "127.0.0.1", "::1", "fd7a:115c:a1e0::1",
               "[::1]:443", "192.168.1.2:5555", "::ffff:192.168.1.9", "fe80::1"):
        assert security._private_ip(ip), ip
    for ip in ("8.8.8.8", "2001:4860::1", "203.0.113.5", "unknown", "", "testclient", "100.128.0.1"):
        assert not security._private_ip(ip), ip


def test_relier_un_autre_navigateur_par_un_lien(client):
    owner = client.post("/api/v1/welcome", json={"name": "Safari sur Mac"}).json()["key"]
    p = client.post("/api/v1/pairing", headers=bearer(owner)).json()
    assert p["url"].startswith("electronlibre://pair?") and "<svg" in p["web_svg"]
    server, code = p["web_url"].split("/#/relier?c=")
    assert server == "http://nas:8080" and len(code) >= 30    # le code reste dans le fragment de l'adresse
    key = client.post("/api/v1/pairing/claim", json={"code": code, "name": "Firefox sur Linux"}).json()["key"]
    assert client.get("/api/prefs", headers=bearer(key)).status_code == 200
    assert client.post("/api/v1/pairing", headers=bearer(key)).status_code == 403   # un simple appareil, pas un second propriétaire


def test_noms_surs_pour_l_accueil():
    for h in ("192.168.1.10:8080", "[fd7a:115c:a1e0::1]:443", "nas", "localhost:8080", "nas.local",
              "maison.home.arpa", "srv.internal", "machine.tail1234" + TS, "machine.tail1234" + TS + "."):
        assert security.is_trusted_host(h), h
    for h in ("piege.exemple", "ts.net.piege.exemple", "local.piege.exemple", "nas.lan", "", "exemple.com:8080"):
        assert not security.is_trusted_host(h), h
    assert security.is_trusted_host("ev.mondomaine.fr", {"ev.mondomaine.fr"})


def test_le_qr_code_se_redimensionne_sans_etre_rogne():
    # jusqu'au 9/12/2026 : 270 points fixes sans viewBox, réduits par le CSS, droite et bas coupés, illisible
    import re
    svg = devices.qr_svg("https://exemple.lan/#/relier?c=" + "x" * 32)
    w, h = re.search(r'<svg width="(\d+)" height="(\d+)"', svg).groups()
    assert w == h and f'viewBox="0 0 {w} {h}"' in svg
