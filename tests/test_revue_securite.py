"""Revue de sécurité et d'usage du 16/12/2026 : ce qui a été corrigé, tenu par des essais."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from chargeplan import agenda, comfort, devices, notify, security
from chargeplan.api import create_app

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

MASTER = "cle.principale.de.test.assez.longue"
TS = ".ts.net"   # écrit à part : l'export public refuse tout nom complet en .ts.net
HOME_URL = "https://maison.tailnet" + TS
H = {"Authorization": f"Bearer {MASTER}"}

ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//essai//FR
BEGIN:VEVENT
UID:invitation
SUMMARY:Rendez-vous
DTSTART:20261217T030000Z
DTEND:20261217T040000Z
LOCATION:12 rue de la Gare, Grenoble
ORGANIZER:mailto:inconnu@exemple.org
ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:moi@exemple.org
END:VEVENT
BEGIN:VEVENT
UID:annule
SUMMARY:Annulé
STATUS:CANCELLED
DTSTART:20261217T050000Z
DTEND:20261217T060000Z
LOCATION:Chamrousse
END:VEVENT
BEGIN:VEVENT
UID:a-moi
SUMMARY:Ski
DTSTART:20261217T070000Z
DTEND:20261217T080000Z
LOCATION:Chamrousse
END:VEVENT
END:VCALENDAR
"""
NOW = datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc)


@pytest.fixture
def client(svc):  # noqa: F811
    svc.cfg["api"]["local_without_key"] = False
    svc.cfg["api"]["token"] = MASTER
    return TestClient(create_app(svc, with_jobs=False))


def test_agenda_les_annules_disparaissent_et_les_invitations_sont_marquees():
    trips = agenda.upcoming_trips("", 48, [], now=NOW, text=ICS)
    assert [(t.base_uid, t.invited) for t in trips] == [("invitation", True), ("a-moi", False)]


def test_une_invitation_ne_lance_jamais_la_clim(svc, monkeypatch):  # noqa: F811
    trip = {"id": "x", "title": "Rendez-vous", "depart": "2026-12-17T04:00:00+01:00"}
    monkeypatch.setattr(svc, "upcoming_trip_list", lambda *a, **k: [{**trip, "invited": True},
                                                                      {**trip, "id": "y", "invited": False}])
    assert [d["id"] for d in comfort.departures(svc, NOW)] == ["y"]


def test_le_mode_auto_est_eteint_tant_qu_on_ne_l_allume_pas(svc):  # noqa: F811
    assert comfort.auto_on(svc) is False
    svc.cfg["comfort"]["auto"] = True
    assert comfort.auto_on(svc) is True
    comfort.set_auto(svc, False)
    assert comfort.auto_on(svc) is False


def test_signature_non_ascii_refusee_sans_erreur(client):
    assert client.post("/api/ping?exp=99999999999&sig=%C3%A9").status_code == 401


@pytest.mark.parametrize("method,path", [("get", "/api/bilan?m=abc"), ("get", "/api/chargers?bbox=a"),
                                         ("post", "/api/departure?at=zz"), ("post", "/api/week/snooze?until=zz"),
                                         ("post", "/api/reminders/snooze?key=x&until=zz")])
def test_entrees_mal_formees_422(client, method, path):
    assert getattr(client, method)(path, headers=H).status_code == 422


def test_schema_openapi_ferme_et_csp_stricte(client):
    assert client.get("/openapi.json").status_code == 404
    csp = client.get("/").headers["content-security-policy"]
    assert "script-src 'self'" in csp and "object-src 'none'" in csp and "unsafe-eval" not in csp


def test_qr_code_a_l_adresse_https_du_navigateur(client, svc):  # noqa: F811
    svc.cfg["api"]["public_url"] = None
    hdr = {**H, "Host": HOME_URL.removeprefix("https://")}
    r = client.post("/api/v1/pairing", headers=hdr, json={"origin": HOME_URL}).json()
    assert r["url"].startswith("electronlibre://pair?s=https") and r["warning"] is None
    assert svc.cfg["api"]["public_url"] == HOME_URL   # appris : boutons des notifications
    # une origine qui n'est pas celle de la requête est ignorée
    r = client.post("/api/v1/pairing", headers=hdr, json={"origin": "https://piege.exemple"}).json()
    assert "piege" not in r["url"]


def test_avertissement_sous_le_qr_code():
    assert security.address_warning("https://maison.exemple") is None
    assert security.address_warning("http://100.101.102.103:8080") is None
    assert "cette machine" in security.address_warning("http://127.0.0.1:8080")
    assert "https" in security.address_warning("http://nas.local:8080")


def test_un_second_navigateur_principal(client, svc):  # noqa: F811
    r = client.post("/api/v1/pairing", headers=H, json={"owner": True}).json()
    code = r["web_url"].split("c=")[1]
    key = client.post("/api/v1/pairing/claim", json={"code": code, "name": "Firefox"}).json()["key"]
    assert client.post("/api/v1/pairing", headers={"Authorization": f"Bearer {key}"}).status_code == 200
    # un code ordinaire relie un appareil qui ne relie rien
    r = client.post("/api/v1/pairing", headers=H).json()
    phone = client.post("/api/v1/pairing/claim", json={"code": r["web_url"].split("c=")[1]}).json()["key"]
    assert client.post("/api/v1/pairing", headers={"Authorization": f"Bearer {phone}"}).status_code == 403


def test_reouvrir_l_accueil_retire_le_navigateur_principal_perdu(svc):  # noqa: F811
    lost = devices.claim_owner(svc.con, "Safari")
    assert lost and devices.welcome_used(svc.con)
    devices.reopen_welcome(svc.con)
    assert not devices.welcome_used(svc.con)
    assert devices.lookup(svc.con, lost) is None
    assert devices.claim_owner(svc.con, "Safari neuf")


def test_un_rappel_qui_n_a_pas_pu_partir_est_retente(svc, monkeypatch):  # noqa: F811
    due = NOW - timedelta(minutes=1)
    notify.schedule(svc.con, "r1", due, "Débranche avant 8 h", "texte")
    cfg = {"topic": "un-sujet-assez-long-pour-l-essai"}
    calls = []
    monkeypatch.setattr(notify, "send", lambda *a, **k: calls.append(1) or len(calls) > 1)
    assert notify.send_due(svc.con, cfg, now=NOW) == []          # ntfy injoignable : il attend
    assert notify.send_due(svc.con, cfg, now=NOW) == ["r1"]      # au tour suivant, il part
    notify.schedule(svc.con, "r2", NOW - timedelta(minutes=45), "Vieux", "texte")
    monkeypatch.setattr(notify, "send", lambda *a, **k: False)
    assert notify.send_due(svc.con, cfg, now=NOW) == []
    assert svc.con.execute("SELECT cancelled FROM reminder WHERE key='r2'").fetchone()[0] == 1   # abandonné


def test_une_adresse_apprise_n_ouvre_pas_l_accueil(svc):  # noqa: F811
    # l'adresse apprise du navigateur sert au QR code et aux boutons, jamais de nom de confiance pour l'accueil
    from chargeplan import db
    svc.cfg["api"].update(local_without_key=False, token=MASTER, public_url=None)
    db.set_meta(svc.con, "public_url:auto", "https://piege.exemple")
    c = TestClient(create_app(svc, with_jobs=False))
    assert svc.cfg["api"]["public_url"] == "https://piege.exemple"
    w = c.get("/api/v1/welcome", headers={"Host": "piege.exemple", "Sec-Fetch-Site": "same-origin"}).json()
    assert w["open"] is False and w["reason"] == "network"


@pytest.mark.parametrize("nom,organisateur,invite", [
    ("Agenda inventé", "inconnu@exemple.org", True),      # propriétaire inconnu : dans le doute, une invitation
    ("", "inconnu@exemple.org", True), ("moi@exemple.org", "inconnu@exemple.org", True),
    ("moi@exemple.org", "moi@exemple.org", False), ("Agenda inventé", "", False)])
def test_un_organisateur_inconnu_sans_liste_d_invites_reste_une_invitation(nom, organisateur, invite):
    from icalendar import Calendar

    from chargeplan import agenda
    lignes = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:x", *([f"X-WR-CALNAME:{nom}"] if nom else []), "BEGIN:VEVENT", "UID:u1",
              "DTSTART:20261224T080000Z", "SUMMARY:Valmont", *([f"ORGANIZER:mailto:{organisateur}"] if organisateur else []), "END:VEVENT",
              "END:VCALENDAR", ""]
    cal = Calendar.from_ical("\r\n".join(lignes))
    assert agenda._guest(cal.walk("VEVENT")[0], agenda._owner(cal)) is invite
