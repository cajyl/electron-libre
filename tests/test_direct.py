"""v0.11 (10/12/2026) : relevé serré quand la voiture est éveillée, trajet en direct, notifications d'Apple."""

import asyncio
from datetime import datetime, timedelta, timezone

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from chargeplan import apns, db, devices, drive, push, session
from chargeplan.api import create_app
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def _st(svc, minutes_ago, soc, km=1000.0, plug=0, lat=46.054, lon=2.120, source=None, data_lag=0):  # noqa: F811
    t = NOW - timedelta(minutes=minutes_ago)
    d = (t - timedelta(minutes=data_lag)).isoformat()
    st = VehicleState(ts=t.isoformat(), data_ts=d, soc=soc, mileage_km=km, plug=plug, lat=lat, lon=lon,
                      gps_ts=d, autonomy_km=soc * 4, charge_state=1.0 if plug else 0.4, source=source)
    store_state(svc.con, st)
    return st


# ---------------------------------------------------------------- rythme des relevés
def test_rythme_des_releves(svc):  # noqa: F811
    svc.cfg.raw["vehicle"]["provider"] = "renault"
    assert drive.poll_minutes(svc, NOW) == 30                       # aucun relevé
    _st(svc, 60, 70, data_lag=50)
    assert drive.poll_minutes(svc, NOW) == 30                       # voiture endormie (données vieilles)
    _st(svc, 1, 70, data_lag=4)
    assert drive.poll_minutes(svc, NOW) == 5                        # éveillée : données de 5 min
    drive.set_tight(svc, False)
    assert drive.poll_minutes(svc, NOW) == 30                       # réglage coupé dans les applis
    drive.set_tight(svc, True)
    drive.quota_hit(svc, NOW)
    assert drive.poll_minutes(svc, NOW) == 60                       # Renault a freiné : une heure au ralenti
    db.set_meta(svc.con, "vehicle:quota_until", "")
    _st(svc, 0, 70, plug=1)
    assert drive.poll_minutes(svc, NOW) == 10                       # branchée


def test_je_prends_la_voiture_et_appli_de_la_voiture(svc):  # noqa: F811
    _st(svc, 90, 70, data_lag=60)
    assert drive.poll_minutes(svc, NOW) == 30
    drive.hint(svc, 30, NOW)
    assert drive.state(svc, NOW)["awake"] and drive.poll_minutes(svc, NOW) == 5
    # l'appli de la voiture envoie en direct : interroger Renault en plus n'apporterait rien
    _st(svc, 1, 69, source="voiture")
    s = drive.state(svc, NOW)
    assert s["moving"] and s["source"] == "voiture" and drive.poll_minutes(svc, NOW) == 30


def test_en_route_seulement_vu_en_roulant(svc):  # noqa: F811
    # mesuré le 9/12 : la voiture garée envoie à l'arrivée ; un seul relevé neuf après 30 min ne dit pas « en route »
    _st(svc, 40, 92, km=22906, data_lag=20)
    _st(svc, 2, 91, km=22910, data_lag=1)
    assert not drive.state(svc, NOW)["moving"]
    # relevé serré : deux relevés frais de suite qui bougent, c'est un trajet
    _st(svc, 7, 91, km=22910, data_lag=1)
    _st(svc, 0, 89, km=22914, data_lag=1)
    s = drive.state(svc, NOW)
    assert s["moving"] and s["start_soc"] == 91 and s["start_km"] == 22910


# ---------------------------------------------------------------- trajet en direct
def test_ligne_du_trajet_loin_de_la_maison(svc):  # noqa: F811
    _st(svc, 6, 62, km=500, data_lag=1)
    _st(svc, 1, 60, km=508, data_lag=1)
    live = drive.live(svc, NOW)
    assert live["line"].startswith("Retour à la maison possible avec") and live["tone"] == "ok"
    assert live["km"] == 8 and live["arrive_soc"] is not None and live["sub"].startswith("8 km depuis le départ")
    c = TestClient(create_app(svc, with_jobs=False))
    g = c.get("/api/v1/glance").json()
    assert g["drive"]["line"] == live["line"] and g["drive"]["source"] == "cloud"


def test_ligne_du_trajet_batterie_basse(svc):  # noqa: F811
    _st(svc, 6, 16, km=500, data_lag=1)
    _st(svc, 1, 15, km=506, data_lag=1)
    live = drive.live(svc, NOW)
    assert live["tone"] == "bad" and live["line"].startswith("Borne fiable la plus proche")


def test_pas_de_trajet_voiture_garee(svc):  # noqa: F811
    _st(svc, 1, 60, data_lag=40)
    c = TestClient(create_app(svc, with_jobs=False))
    g = c.get("/api/v1/glance").json()
    assert g["drive"] is None
    # la position et son âge, pour « Voir sur Google Maps » (21/12/2026)
    assert g["car"]["lat"] == 46.054 and g["car"]["lon"] == 2.120 and g["car"]["gps_age_min"] >= 41


# ---------------------------------------------------------------- notifications d'Apple
class FakeAPNs:
    envs = ["production", "sandbox"]

    def __init__(self, answer=(200, None)):
        self.sent, self.answer = [], answer

    async def send(self, client, env, token, topic, push_type, payload, priority=10, expiration=None, collapse_id=None):
        self.sent.append({"token": token, "topic": topic, "type": push_type, "payload": payload, "prio": priority})
        return self.answer


class _NoClient:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *a):
        return False


def _ready(svc, monkeypatch, answer=(200, None)):  # noqa: F811
    fake = FakeAPNs(answer)
    svc._apns = fake
    monkeypatch.setattr(apns, "client", lambda: _NoClient())
    return fake


def test_jetons_et_pastille(svc, monkeypatch):  # noqa: F811
    c = TestClient(create_app(svc, with_jobs=False))
    r = c.post("/api/v1/push", json={"bundle": "com.exemple.el", "env": "sandbox", "device_token": "ab" * 32,
                                     "widgets_token": "cd" * 32, "prefs": {"badge": True}})
    assert r.status_code == 200 and r.json()["ready"] is False and r.json()["prefs"]["badge"] is True
    assert c.post("/api/v1/push", json={"bundle": "x", "env": "sandbox", "device_token": "zz"}).status_code == 422
    fake = _ready(svc, monkeypatch)
    st = _st(svc, 1, 61.4, data_lag=40)
    asyncio.run(push.after_state(svc, st))
    kinds = {(s["type"], s["topic"]) for s in fake.sent}
    assert ("alert", "com.exemple.el") in kinds and ("background", "com.exemple.el") in kinds
    assert ("widgets", "com.exemple.el.push-type.widgets") in kinds
    assert [s["payload"] for s in fake.sent if s["type"] == "alert"] == [{"aps": {"badge": 61}}]
    fake.sent.clear()
    asyncio.run(push.after_state(svc, st))
    assert fake.sent == []                                             # même % : rien ne repart
    # pastille coupée dans l'appli : plus de pastille, les widgets suivent quand même
    c.post("/api/v1/push", json={"bundle": "com.exemple.el", "env": "sandbox", "prefs": {"badge": False}})
    asyncio.run(push.after_state(svc, _st(svc, 0, 60, data_lag=40)))
    assert {s["type"] for s in fake.sent} == {"widgets"}


def test_activite_de_charge_poussee(svc, monkeypatch):  # noqa: F811
    c = TestClient(create_app(svc, with_jobs=False))
    c.post("/api/v1/push", json={"bundle": "com.exemple.el", "env": "production",
                                 "start_tokens": {"charge": "11" * 32, "trip": "22" * 32}})
    fake = _ready(svc, monkeypatch)
    st = _st(svc, 1, 40, plug=1)
    session.on_vehicle_state(svc, st)
    asyncio.run(push.after_state(svc, st))
    starts = [s for s in fake.sent if s["payload"]["aps"].get("event") == "start"]
    assert len(starts) == 1 and starts[0]["topic"] == "com.exemple.el.push-type.liveactivity"
    aps = starts[0]["payload"]["aps"]
    assert aps["attributes-type"] == "ChargeAttributes" and aps["content-state"]["soc"] == 40 and aps["alert"]
    assert aps["input-push-token"] == 1                                # sinon pas de jeton pour la tenir à jour
    fake.sent.clear()
    asyncio.run(push.after_state(svc, _st(svc, 0, 41, plug=1)))
    assert not [s for s in fake.sent if s["payload"]["aps"].get("event") == "start"]   # une seule fois par charge
    # l'iPhone donne le jeton de l'activité : on la tient à jour, puis on la clôt au débranchement
    c.post("/api/v1/push/activity", json={"kind": "charge", "activity_id": "A1", "token": "33" * 32})
    asyncio.run(push.after_state(svc, _st(svc, 0, 42, plug=1)))
    assert [s["payload"]["aps"]["event"] for s in fake.sent if s["token"] == "33" * 32] == ["update"]
    fake.sent.clear()
    unplugged = _st(svc, -1, 42, plug=0)
    session.on_vehicle_state(svc, unplugged)
    asyncio.run(push.after_state(svc, unplugged))
    assert [s["payload"]["aps"]["event"] for s in fake.sent if s["token"] == "33" * 32] == ["end"]


def test_activite_de_trajet_poussee_et_reglable(svc, monkeypatch):  # noqa: F811
    c = TestClient(create_app(svc, with_jobs=False))
    c.post("/api/v1/push", json={"bundle": "com.exemple.el", "env": "sandbox", "start_tokens": {"trip": "44" * 32},
                                 "prefs": {"live_trip": False}})
    fake = _ready(svc, monkeypatch)
    _st(svc, 6, 62, km=500, data_lag=1)
    st = _st(svc, 1, 60, km=508, data_lag=1)
    asyncio.run(push.after_state(svc, st))
    assert not [s for s in fake.sent if s["type"] == "liveactivity"]      # trajet en direct coupé sur cet iPhone
    c.post("/api/v1/push", json={"bundle": "com.exemple.el", "env": "sandbox", "prefs": {"live_trip": True}})
    asyncio.run(push.after_state(svc, st))
    start = [s for s in fake.sent if s["type"] == "liveactivity"]
    assert len(start) == 1
    state = start[0]["payload"]["aps"]["content-state"]
    assert state["line"].startswith("Retour à la maison") and state["soc"] == 60
    assert isinstance(state["updated"], float) and state["updated"] < datetime.now().timestamp() - 9e8  # depuis 2001


def test_jeton_refuse_oublie_et_appareil_retire(svc, monkeypatch):  # noqa: F811
    push.register(svc.con, 7, "com.exemple.el", "sandbox", device_token="ab" * 32, prefs={"badge": True})
    _ready(svc, monkeypatch, answer=(410, "Unregistered"))
    asyncio.run(push.after_state(svc, _st(svc, 1, 55, data_lag=40)))
    assert "device" not in push.devices(svc.con)[0]["tokens"]
    push.register(svc.con, 7, "com.exemple.el", "sandbox", widgets_token="cd" * 32)
    svc.con.execute("INSERT INTO device(id, name, key_hash, created_ts) VALUES(7, 'iPhone', 'h7', '2026-12-10')")
    devices.revoke(svc.con, 7)
    assert push.devices(svc.con) == []


def test_jeton_apple_es256():
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    a = apns.APNs(pem, "KEY1234567", "TEAM765432")
    tok = a.bearer()
    assert a.bearer() == tok                                           # gardé 40 min
    assert jwt.get_unverified_header(tok)["kid"] == "KEY1234567"
    assert jwt.decode(tok, key.public_key(), algorithms=["ES256"])["iss"] == "TEAM765432"
    assert apns.apple_date(978_307_200 + 60) == 60


def test_reglages_du_serveur(svc):  # noqa: F811
    c = TestClient(create_app(svc, with_jobs=False))
    assert c.get("/api/v1/settings").json()["poll_driving"] is True
    r = c.post("/api/v1/settings", json={"poll_driving": False}).json()
    assert r["poll_driving"] is False and r["poll_minutes"]["eveillee"] == 5
    r = c.post("/api/v1/vehicle/awake", json={"minutes": 30})
    assert r.status_code == 200 and "relevés serrés" in r.json()["detail"]
    assert c.get("/api/v1/settings").json()["awake"] is True


def test_une_cle_par_environnement(svc, tmp_path):  # noqa: F811
    pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    (tmp_path / "apns-sandbox.p8").write_text(pem)
    svc.cfg.raw["apns"] = {"team_id": "TEAM765432", "sandbox": {"key_id": "DEV1234567"},
                           "production": {"key_id": "PROD123456"}}
    keys = apns.from_config(svc.cfg)
    assert keys.envs == ["sandbox"]                                   # la clé App Store n'est pas encore posée
    assert keys.by_env["sandbox"].key_id == "DEV1234567"
    got = asyncio.run(keys.send(None, "production", "ab" * 32, "x", "alert", {}))
    assert got[0] == 0 and "production" in got[1]                     # rien ne part sans la bonne clé
    (tmp_path / "apns-production.p8").write_text(pem)
    assert apns.from_config(svc.cfg).envs == ["production", "sandbox"]
    svc.cfg.raw["apns"] = {"team_id": "TEAM765432", "key_id": "BOTH123456", "key_file": str(tmp_path / "apns-sandbox.p8")}
    assert apns.from_config(svc.cfg).by_env["production"].key_id == "BOTH123456"


def test_essai_du_trajet_en_direct(svc, monkeypatch):  # noqa: F811
    c = TestClient(create_app(svc, with_jobs=False))
    c.post("/api/v1/push", json={"bundle": "com.exemple.el", "env": "sandbox", "start_tokens": {"trip": "55" * 32}})
    fake = _ready(svc, monkeypatch)
    _st(svc, 1, 70, data_lag=40)                                       # voiture garée
    assert c.get("/api/v1/glance").json()["drive"] is None
    drive.set_essai(svc, 4, "1")
    g = c.get("/api/v1/glance").json()
    assert g["drive"]["line"].startswith("Essai")                      # l'appli réveillée garde l'activité ouverte
    asyncio.run(push.after_state(svc, _st(svc, 0, 70, data_lag=40)))
    assert [s["payload"]["aps"]["event"] for s in fake.sent if s["type"] == "liveactivity"] == ["start"]
    drive.set_essai(svc, None)
    assert c.get("/api/v1/glance").json()["drive"] is None


def test_activites_par_canal_de_diffusion(svc, monkeypatch):  # noqa: F811
    sent, casts = [], []

    class Keys(apns.Keys):
        async def send(self, client, env, token, topic, push_type, payload, priority=10, expiration=None, collapse_id=None):
            sent.append({"topic": topic, "payload": payload})
            return 200, None

    async def create(keys, client, env, bundle):
        return 201, "Q0FOQUw=", None

    async def cast(keys, client, env, bundle, channel, payload, priority=10):
        casts.append((channel, payload["aps"]["event"], payload["aps"].get("content-state", {}).get("line")))
        return 200, None

    svc._apns = Keys({"sandbox": object()})
    monkeypatch.setattr(apns, "client", lambda: _NoClient())
    monkeypatch.setattr(apns, "create_channel", create)
    monkeypatch.setattr(apns, "broadcast", cast)
    _st(svc, 1, 70, data_lag=40)
    c = TestClient(create_app(svc, with_jobs=False))
    r = c.post("/api/v1/push", json={"bundle": "com.exemple.el", "env": "sandbox", "start_tokens": {"trip": "66" * 32}})
    assert r.json()["channels"] == {"trip": "Q0FOQUw=", "charge": "Q0FOQUw="}   # l'appli s'y abonne aussi
    out = asyncio.run(push.trip_test(svc, wait_s=0, say=lambda *_: None))
    start = [x for x in sent if x["payload"]["aps"].get("event") == "start"]
    assert len(start) == 1 and start[0]["payload"]["aps"]["input-push-channel"] == "Q0FOQUw="
    assert [e for _, e, _ in casts] == ["update", "end"]                 # sans aucun jeton de l'iPhone
    assert casts[0][2].startswith("Essai réussi") and len(out) == 3


def test_canaux_proteges(svc):  # noqa: F811
    assert push.valid_bundle("com.cajyl.electronlibre") and not push.valid_bundle("com.x/../y")
    assert not push.valid_bundle("com.x?y=1") and not push.valid_bundle("seul")
    c = TestClient(create_app(svc, with_jobs=False))
    assert c.post("/api/v1/push", json={"bundle": "com.x/../y", "env": "sandbox"}).status_code == 422
    db.set_meta(svc.con, "push:channel:sandbox:com.exemple.el:trip", "Q0FOQUw=")
    push.register(svc.con, 9, "com.exemple.el", "sandbox", device_token="ab" * 32)
    svc.con.execute("INSERT INTO device(id, name, key_hash, created_ts) VALUES(9, 'iPhone', 'h9', '2026-12-10')")
    devices.revoke(svc.con, 9)
    assert push.channels(svc.con, "sandbox", "com.exemple.el") == {}   # un appareil retiré : nouveau canal
