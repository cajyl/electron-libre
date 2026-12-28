"""Plusieurs voitures sur un serveur (23/12/2026) : ce qui est propre à chacune, ce qui est commun, et aucune confusion."""

import asyncio
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chargeplan import db, devices, garage, jobs, notify, push
from chargeplan.api import create_app
from chargeplan.config import DEFAULTS, Config
from chargeplan.service import Service
from chargeplan.vehicle import RenaultProvider, VehicleState, store_state

VRAI_ENVOI = notify.send
KEY = "cle-principale-de-test-longue-de-quarante-caracteres"
H = {"Authorization": f"Bearer {KEY}"}


@pytest.fixture
def duo(tmp_path):
    raw = db_raw(tmp_path)
    s = Service(Config(raw, tmp_path))
    g = garage.Garage(s)
    g.add({"provider": "demo"})
    yield g
    garage.CAR.set(None)


def db_raw(tmp_path):
    import copy
    raw = copy.deepcopy(DEFAULTS)
    raw["data_dir"] = str(tmp_path / "data")
    raw["vehicle"] |= {"provider": "manual", "profile": str(Path(__file__).parent.parent / "profiles/renault_scenic_etech_87.yaml")}
    raw["home"] |= {"address": None, "lat": 45.0, "lon": 5.0}
    raw["api"] |= {"token": KEY, "public_url": "https://voiture.example"}
    return raw


def _at(svc, soc, **k):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    store_state(svc.con, VehicleState(ts=now, data_ts=now, soc=soc, plug=0, charge_state=0.0, **k))


def test_chacune_ses_releves_et_ses_reglages_les_bornes_et_lieux_en_commun(duo):
    a, b = duo.cars[1], duo.cars[2]
    _at(a, 80)
    _at(b, 35)
    assert (a.soc_now()[0], b.soc_now()[0]) == (80, 35)
    db.set_meta(a.con, "vehicle:limit", "100")
    assert db.get_meta(b.con, "vehicle:limit") is None
    a.con.execute("INSERT INTO favorite(id_station, rank) VALUES('S1', 1)")
    a.con.execute("INSERT INTO place(name, lat, lon) VALUES('Bureau', 45.1, 5.1)")
    a.con.commit()
    assert b.con.execute("SELECT COUNT(*) FROM favorite").fetchone()[0] == 1
    assert b.con.execute("SELECT name FROM place").fetchone()[0] == "Bureau"
    b.save_my_tariff("S1", {"stations": ["S1"], "eur_kwh": 0.3})
    assert len(a.rules) == len(b.rules) and any("S1" in str(r.match) for r in a.rules)
    b.set_prices_ht(True)     # hors taxe ou TTC : le même choix pour toutes
    from chargeplan import insights
    assert insights.get_prefs(a.con)["prices_ht"] and insights.get_prefs(b.con)["prices_ht"]
    b.set_prices_ht(False)


def test_la_requete_dit_quelle_voiture_une_inconnue_est_refusee(duo):
    a, b = duo.cars[1], duo.cars[2]
    _at(a, 80)
    _at(b, 35)
    c = TestClient(create_app(a, with_jobs=False))
    soc = lambda **k: c.get("/api/v1/glance", headers=H | k.get("h", {}), params=k.get("q")).json()["car"]["soc"]  # noqa: E731
    assert soc() == 80 and soc(h={"X-Voiture": "2"}) == 35 and soc(q={"voiture": "2"}) == 35 and soc(h={"X-Voiture": "1"}) == 80
    for bad in ("3", "0", "abc", "-1"):
        assert c.get("/api/v1/glance", headers=H | {"X-Voiture": bad}).status_code == 404
        # surtout : une commande ne part jamais vers une autre voiture que celle demandée
        assert c.post("/api/v1/charge/limit", headers=H | {"X-Voiture": bad}, json={"pct": 80}).status_code == 404
    # sans clé, la réponse ne dit pas quelles voitures existent
    assert c.get("/api/v1/glance", headers={"X-Voiture": "3"}).status_code == 401
    assert c.post("/api/v1/charge/limit", headers=H | {"X-Voiture": "2"}, json={"pct": 70}).status_code == 200
    assert db.get_meta(b.con, "demo:limit") == "70" and db.get_meta(a.con, "demo:limit") is None
    got = c.get("/api/v1/cars", headers=H).json()["cars"]
    assert [(x["id"], x["glance"]["car"]["soc"]) for x in got] == [(1, 80), (2, 35)] and len({x["name"] for x in got}) == 2
    # et la requête suivante, sans rien dire, revient à la première
    assert soc() == 80


def test_retirer_puis_ajouter_un_numero_ne_resert_jamais(duo):
    a = duo.cars[1]
    c = TestClient(create_app(a, with_jobs=False))
    push.register(a.con, 7, "com.cajyl.electronlibre", "sandbox", "ab" * 32, car_id=2)
    assert push.devices(a.con)[0]["car_id"] == 2
    assert c.delete("/api/v1/cars/1", headers=H).status_code == 409
    assert [x["id"] for x in c.delete("/api/v1/cars/2", headers=H).json()["cars"]] == [1]
    assert c.get("/api/v1/glance", headers=H | {"X-Voiture": "2"}).status_code == 404
    assert push.devices(a.con)[0]["car_id"] == 1                    # son iPhone suit de nouveau la première
    assert (a.cfg.data_dir / "voitures" / "2" / "chargeplan.sqlite").exists()   # rien n'est effacé
    assert duo.add({"provider": "demo"}).car_id == 3
    # au redémarrage, les mêmes voitures reviennent
    assert sorted(garage.Garage(Service(a.cfg)).cars) == [1, 3]


def test_messages_nommes_et_boutons_qui_visent_la_bonne_voiture(duo):
    a, b = duo.cars[1], duo.cars[2]
    api = a.cfg["api"]
    out = []

    class R:
        status_code = 200
        def raise_for_status(self): return self
        def post(self, url, **k): return out.append(k) or self
    a.cfg["notify"].update(topic="essai-de-sujet-long-et-prive", ntfy_url="https://ntfy.example")
    with garage.using(b):
        VRAI_ENVOI(b.cfg["notify"], "À brancher", "35 %", kind="soir_maison", client=R())
        url = notify.action_http("Oui", api, "/api/evening/snooze")["url"]
        assert "voiture=2" in notify.click_url(api, "/#/bornes") and notify.click_url(api, "/#/bornes").endswith("#/bornes")
    assert b.car_name() in str(out[-1]) and " : À brancher" in str(out[-1])
    path = url.removeprefix("https://voiture.example")
    assert "voiture=2" in path
    from urllib.parse import parse_qsl, urlsplit
    p = urlsplit(path)
    q = parse_qsl(p.query)
    assert notify.check_signed(KEY, p.path, q)
    # changer la voiture d'un bouton signé casse sa signature
    assert not notify.check_signed(KEY, p.path, [(k, "1" if k == "voiture" else v) for k, v in q])
    with garage.using(a):
        # à plusieurs, la première se nomme aussi : son message n'ouvre pas la dernière voiture regardée
        assert "voiture=1" in notify.click_url(api, "/#/bornes")


def test_un_en_tete_ne_detourne_pas_un_bouton_signe(duo, monkeypatch):
    from chargeplan import comfort
    seen = []
    a, b = duo.cars[1], duo.cars[2]
    monkeypatch.setattr(comfort, "note_command", lambda svc, what: seen.append(svc.car_id))
    c = TestClient(create_app(a, with_jobs=False))
    with garage.using(b):
        path = notify.signed_path(a.cfg["api"], "/api/comfort/stop")
    r = c.post(path, headers={"X-Voiture": "1"})
    assert r.status_code == 200 and set(seen) == {2}


def test_une_seule_voiture_rien_ne_change(tmp_path):
    s = Service(Config(db_raw(tmp_path), tmp_path))
    g = garage.Garage(s)
    with garage.using(s):
        assert garage.titled("Charge terminée") == "Charge terminée" and garage.with_car("/#/bornes") == "/#/bornes"
    assert g.name(s) == "Scénic E-Tech"


def test_taches_de_fond_chacune_dans_le_contexte_de_sa_voiture(duo, monkeypatch):
    seen = []

    async def fake(svc):
        seen.append((svc.car_id, garage.CAR.get().car_id))
        await asyncio.sleep(60)
    monkeypatch.setattr(jobs, "car_jobs", fake)

    async def run():
        t = asyncio.create_task(jobs.garage_loop(duo, every_s=0.01))
        await asyncio.sleep(0.05)
        duo.add({"provider": "demo"})
        await asyncio.sleep(0.05)
        t.cancel()
    asyncio.run(run())
    assert seen == [(1, 1), (2, 2), (3, 3)]


def test_autre_voiture_du_meme_compte_sans_se_reconnecter_et_sans_montrer_son_numero(duo, monkeypatch):
    a = duo.cars[1]
    a.cfg.raw["vehicle"]["provider"] = "renault"
    from chargeplan.vehicle import _write_secret
    _write_secret(a.cfg.data_dir / "renault.json", {"login_token": "jeton", "account_id": "c", "vin": "VF1AAAAAAAAAA0001",
                                                    "model_code": "XCB1SE", "locale": "fr_FR"})

    async def cars(self):
        return [{"account_id": "c", "vin": "VF1AAAAAAAAAA0001", "model": "SCENIC", "model_code": "XCB1SE"},
                {"account_id": "c", "vin": "VF1BBBBBBBBBB0002", "model": "ZOE", "model_code": "X102VE"}]
    monkeypatch.setattr(RenaultProvider, "account_cars", cars)
    c = TestClient(create_app(a, with_jobs=False))
    r = c.get("/api/v1/cars/available", headers=H)
    assert [x["model"] for x in r.json()] == ["ZOE"] and "VF1" not in r.text
    assert c.post("/api/v1/cars", headers=H, json={"ref": r.json()[0]["ref"]}).status_code == 200
    z = duo.cars[3].provider()
    assert z.borrowed() and z.credentials()["vin"].endswith("0002") and z.credentials()["login_token"] == "jeton"
    z._save_token("nouveau")            # le jeton renouvelé sert aux deux
    assert a.provider().credentials()["login_token"] == "nouveau" and a.provider().credentials()["vin"].endswith("0001")
    assert "--voiture" not in z.relink()  # c'est le compte de la première qui se reconnecte
    assert c.post("/api/v1/cars", headers=H, json={"ref": "0" * 16}).status_code == 429   # pas deux essais de suite chez Renault
    a.cooldown.last.clear()
    assert c.post("/api/v1/cars", headers=H, json={"ref": "0" * 16}).status_code == 409


def test_un_telephone_voit_les_voitures_mais_n_en_ajoute_ni_n_en_retire(duo):
    a, b = duo.cars[1], duo.cars[2]
    c = TestClient(create_app(a, with_jobs=False))
    key = devices.add(a.con, "iPhone")
    did = devices.lookup(a.con, key)["id"]
    h = {"Authorization": "Bearer " + key}
    assert [x["id"] for x in c.get("/api/v1/cars", headers=h).json()["cars"]] == [1, 2]
    assert c.get("/api/v1/cars/available", headers=h).status_code == 403
    assert c.post("/api/v1/cars", headers=h, json={"ref": "0" * 16}).status_code == 403
    assert c.delete("/api/v1/cars/2", headers=h).status_code == 403 and 2 in duo.cars
    # retiré, il ne garde le canal d'aucune voiture
    for s in (a, b):
        db.set_meta(s.con, "push:channel:sandbox:charge", "canal")
        s.con.commit()
    assert duo.revoke_device(did) and not duo.revoke_device(did)
    assert all(db.get_meta(s.con, "push:channel:sandbox:charge") is None for s in (a, b))
    assert c.get("/api/v1/cars", headers=h).status_code == 401


def test_alarme_du_soir_seulement_pour_la_voiture_suivie(duo, monkeypatch):
    a, b = duo.cars[1], duo.cars[2]
    dev = lambda i, car, other: {"device_id": i, "car_id": car, "env": "sandbox", "bundle": "x", "tokens": {"device": {"token": "t"}},  # noqa: E731
                                 "prefs": {"alerts": True, "evening_alarm": True, "other_cars": other}}
    monkeypatch.setattr(push, "devices", lambda con, car_id=None: [dev(1, 1, True), dev(2, 2, False)])

    class Keys(push.apns.Keys):
        def __init__(self): self.by_env = {"sandbox": object()}
    monkeypatch.setattr(push, "sender", lambda svc: Keys())
    assert [d["device_id"] for d in push.alert_devices(a)] == [1]       # l'iPhone 2 ne veut que la sienne
    assert [d["device_id"] for d in push.alert_devices(b)] == [1, 2]
    assert push.evening_alarm_on(a) and push.evening_alarm_on(b)
    monkeypatch.setattr(push, "devices", lambda con, car_id=None: [dev(1, 1, True)])
    assert push.alert_devices(b) and not push.evening_alarm_on(b)       # prévenu, mais sans sonnerie


def test_debrancher_l_autre_voiture_n_annule_pas_l_alarme_de_la_mienne(duo, monkeypatch):
    from contextlib import nullcontext
    a, b = duo.cars[1], duo.cars[2]
    sent = {}

    class Key:
        def send_alert(self, c, env, token, bundle, payload, prio, exp):
            sent[token] = payload["el"]
            return 200, None
    keys = push.apns.Keys({"sandbox": Key()})
    monkeypatch.setattr(push, "sender", lambda svc: keys)
    monkeypatch.setattr(push.apns, "sync_client", lambda: nullcontext())
    for i, car in ((1, 1), (2, 2)):
        push.register(a.con, i, "com.exemple.el", "sandbox", device_token=f"{i}" * 64, prefs={"alerts": True}, car_id=car)
    _at(b, 60)                           # la seconde est débranchée
    push.alert(b, "Débranchée à 60 %", "", 2)
    assert sent["2" * 64]["unplugged"] and not sent["1" * 64]["unplugged"]
    assert sent["1" * 64]["car"] == sent["2" * 64]["car"] == 2


def test_l_heure_du_soir_est_la_meme_pour_toutes(duo):
    from chargeplan import nudges
    a, b = duo.cars[1], duo.cars[2]
    nudges.set_evening_time(b, "19:30")
    assert nudges.evening_time(a) == nudges.evening_time(b) == "19:30"


def test_trop_de_voitures(duo):
    while len(duo.cars) < garage.MAX:
        duo.add({"provider": "demo"})
    with pytest.raises(ValueError):
        duo.add({"provider": "demo"})
