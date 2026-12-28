"""Le retour du 22/12/2026 : tes bornes en une vue (par type de prise, douteuses à part), la recherche filtrée, et les
messages affichés par l'appli, sans doublon ntfy. Bornes, noms et lieux inventés."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chargeplan import apns, favorites, notify, nudges, push
from chargeplan.api import create_app

from .test_v2 import svc  # noqa: F401

NOW = datetime(2027, 1, 12, 19, 0, tzinfo=timezone.utc)


def _station(con, sid, pdcs, lon=1.700, now=NOW, price="0,40 €/kWh"):  # noqa: F811
    """pdcs : (continu, kW, état, occupation, âge de l'état en jours) ; un état None : rien de publié."""
    dc = [kw for d, kw, *_ in pdcs if d]
    ac = [kw for d, kw, *_ in pdcs if not d]
    con.execute("INSERT INTO station(id_station, name, operator, lat, lon, has_t2, has_dc, has_ccs, max_kw, max_ac_kw, "
                "max_dc_kw, n_pdc, tariff_text) VALUES(?,?,'X',46.611,?,?,?,?,?,?,?,?,?)",
                (sid, f"Borne {sid}", lon, bool(ac), bool(dc), bool(dc), max(dc + ac), max(ac, default=None),
                 max(dc, default=None), len(pdcs), price))
    rowid = con.execute("SELECT rowid FROM station WHERE id_station=?", (sid,)).fetchone()[0]
    con.execute("INSERT INTO station_rtree VALUES(?,?,?,?,?)", (rowid, lon, lon, 46.611, 46.611))
    for i, (d, kw, etat, occ, age) in enumerate(pdcs):
        pid = f"{sid}{i}"
        con.execute("INSERT INTO pdc(id_pdc, id_station, power_kw, ac, dc, t2, ccs, tariff_text) VALUES(?,?,?,?,?,?,?,?)",
                    (pid, sid, kw, int(not d), int(d), int(not d), int(d), price))
        if etat:
            con.execute("INSERT INTO dyn(id_pdc, etat, occupation, horodatage, fetched_at) VALUES(?,?,?,?,?)",
                        (pid, etat, occ, (now - timedelta(days=age)).isoformat(), now.isoformat()))
    con.commit()


def _groups(con, sid, now=NOW):  # noqa: F811
    return {(g["dc"], round(g["kw"])): g for g in favorites.groups(favorites.points(con, sid, now))}


def test_deux_bornes_de_24_dont_une_muette_ne_font_pas_deux_chances(svc):  # noqa: F811
    _station(svc.con, "FRDEUX", [(1, 24, "en_service", "libre", 0.03), (0, 22, "en_service", "occupe", 0.01),
                                 (1, 24, "inconnu", "inconnu", 29), (0, 22, "inconnu", "inconnu", 29)])
    g = _groups(svc.con, "FRDEUX")
    dc, ac = g[(True, 24)], g[(False, 22)]
    assert dc["text"] == "24 kW continu" and dc["state"] == "libre" and dc["label"] == "1 libre sur 2"
    assert dc["note"] == "une autre muette depuis le 14/12"
    assert ac["state"] == "occupe" and ac["label"] == "occupée" and ac["free"] == 0


def test_libre_mais_plus_utilisee_depuis_des_jours_est_douteuse(svc):  # noqa: F811
    _station(svc.con, "FRVIDE", [(1, 24, "en_service", "libre", 12)])
    g = _groups(svc.con, "FRVIDE")[(True, 24)]
    assert g["state"] == "douteux" and g["free"] == 0 and "pas utilisée depuis 12 jours" in g["label"]


def test_sans_etat_publie_on_le_dit(svc):  # noqa: F811
    _station(svc.con, "FRMUET", [(0, 7.36, None, None, 0), (0, 7.36, None, None, 0), (0, 3.68, None, None, 0)])
    g = _groups(svc.con, "FRMUET")
    assert g[(False, 7)]["state"] == "sans_etat" and g[(False, 7)]["label"] == "pas d'état en direct"
    assert g[(False, 7)]["text"] == "7 kW alternatif" and g[(False, 4)]["text"] == "3,7 kW alternatif"


def test_hors_service(svc):  # noqa: F811
    _station(svc.con, "FRHS", [(1, 50, "hors_service", "inconnu", 1)])
    assert _groups(svc.con, "FRHS")[(True, 50)]["state"] == "hs"


@pytest.fixture
def coin(svc):  # noqa: F811
    now = datetime.now(timezone.utc)
    _station(svc.con, "FRLIBRE", [(1, 24, "en_service", "libre", 0.02)], 1.705, now)
    _station(svc.con, "FRPRIS", [(1, 24, "en_service", "occupe", 0.02)], 1.702, now)
    _station(svc.con, "FRCHER", [(1, 150, "en_service", "libre", 0.02)], 1.703, now, "0,79 €/kWh")
    _station(svc.con, "FRLENTE", [(0, 7.4, "en_service", "libre", 0.02)], 1.701, now)
    _station(svc.con, "FRDOUTE", [(1, 24, "en_service", "libre", 20)], 1.7015, now)
    return svc


def _near(svc, **q):  # noqa: F811
    c = TestClient(create_app(svc, with_jobs=False))
    r = c.get("/api/v1/chargers/near", params={"lat": 46.611, "lon": 1.700, "radius_km": 5, **q})
    assert r.status_code == 200, r.text
    return r.json()


def test_24_kw_continu_libre_dans_le_coin(coin, monkeypatch):
    async def fresh(*_a, **_k):
        return False
    monkeypatch.setattr(favorites, "refresh_if_stale_async", fresh)
    got = _near(coin, kind="dc", min_kw=20, free=True, sort="proche")
    assert [x["id_station"] for x in got] == ["FRCHER", "FRLIBRE"]   # ni l'occupée, ni la douteuse, ni la lente
    assert got[1]["plugs"][0]["text"] == "24 kW continu" and got[1]["plugs"][0]["label"] == "libre"
    assert [x["id_station"] for x in _near(coin, kind="dc", min_kw=20, free=True, max_eur_kwh=0.5)] == ["FRLIBRE"]
    assert _near(coin, kind="dc", free=True, sort="prix")[0]["id_station"] == "FRLIBRE"
    assert {x["id_station"] for x in _near(coin, kind="ac")} == {"FRLENTE"}


def test_les_memes_filtres_sur_le_web(coin, monkeypatch):
    async def fresh(*_a, **_k):
        return False
    monkeypatch.setattr(favorites, "refresh_if_stale_async", fresh)
    c = TestClient(create_app(coin, with_jobs=False))
    q = {"lat": 46.611, "lon": 1.700, "radius_km": 5, "mode": "dc", "min_kw": 20, "free": True, "max_eur_kwh": 0.5, "sort": "proche"}
    got = c.get("/api/chargers/near", params=q).json()
    assert [x["id_station"] for x in got] == ["FRLIBRE"] and got[0]["groups"][0]["label"] == "libre"
    fc = c.get("/api/chargers", params={"bbox": "1.6,46.5,1.8,46.7", "mode": "dc", "min_kw": 20, "free": True}).json()
    assert {f["properties"]["id_station"] for f in fc["features"]} == {"FRLIBRE", "FRCHER"}
    assert all(f["properties"]["groups"] for f in fc["features"])


def test_le_web_recoit_l_age_de_l_etat_et_filtre_sur_la_fiabilite(coin):
    c = TestClient(create_app(coin, with_jobs=False))
    q = {"lat": 46.611, "lon": 1.700, "radius_km": 5}
    tous = {x["id_station"]: x for x in c.get("/api/chargers/near", params=q).json()}
    assert isinstance(tous["FRLIBRE"]["state_age_min"], int)
    seuil = min(x["reliability"]["score"] for x in tous.values()) + 1
    fiables = c.get("/api/chargers/near", params={**q, "min_score": seuil}).json()
    assert {x["id_station"] for x in fiables} == {i for i, x in tous.items() if x["reliability"]["score"] >= seuil} != set(tous)
    # le filtre passe avant la limite : une seule borne demandée est la meilleure des fiables, pas une place vide
    assert len(c.get("/api/chargers/near", params={**q, "min_score": seuil, "limit": 1}).json()) == 1
    assert c.get("/api/chargers/near", params={**q, "min_score": 101}).status_code == 422
    favorites.set_rank(coin.con, "FRLIBRE", 1)
    assert isinstance(c.get("/api/favorites", params={"lat": 46.611, "lon": 1.700}).json()["items"][0]["state_age_min"], int)


def test_mes_bornes_en_une_vue(coin, monkeypatch):
    async def fresh(*_a, **_k):
        raise OSError("data.gouv.fr injoignable")   # l'état d'avant, avec son âge, plutôt qu'une erreur
    monkeypatch.setattr(favorites, "refresh_if_stale_async", fresh)
    from chargeplan.vehicle import VehicleState, store_state
    store_state(coin.con, VehicleState(ts=datetime.now(timezone.utc).isoformat(timespec="seconds"), soc=53, plug=0,
                                       charge_state=0.0, lat=46.611, lon=1.700))
    for i, sid in enumerate(("FRPRIS", "FRLIBRE", "FRDOUTE"), 1):
        favorites.set_rank(coin.con, sid, i)
    c = TestClient(create_app(coin, with_jobs=False))
    r = c.get("/api/v1/favorites/live")
    assert r.status_code == 200, r.text
    assert [(x["id_station"], x["plugs"][0]["state"]) for x in r.json()["stations"]] == [
        ("FRPRIS", "occupe"), ("FRLIBRE", "libre"), ("FRDOUTE", "douteux")]


# ---------------------------------------------------------------- messages affichés par l'appli

class _Sync:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _iphone(svc, monkeypatch, code=200, reason=None, alerts=True):  # noqa: F811
    sent = []

    class Key:
        def send_alert(self, client, env, token, topic, payload, priority=10, expiration=None, collapse_id=None):
            sent.append(payload)
            return code, reason

    svc._apns = apns.Keys({"sandbox": Key()})
    monkeypatch.setattr(apns, "sync_client", _Sync)
    push.register(svc.con, 7, "com.exemple.el", "sandbox", device_token="ab" * 32, prefs={"alerts": alerts})
    notify.set_apple(lambda *a: push.alert(svc, *a), lambda: bool(push.alert_devices(svc)))
    return sent


@pytest.fixture
def ntfy(monkeypatch):
    """Ce qui partirait par ntfy ; et l'accroche d'Apple remise à zéro après l'essai."""
    posted = []

    class R:
        def raise_for_status(self):
            return None

    class Client:
        def __init__(self, **_k):
            pass

        def post(self, url, **k):
            posted.append(k)
            return R()

        def close(self):
            pass

    monkeypatch.setattr(notify.httpx, "Client", Client)
    yield posted
    notify.set_apple(None, None)


REAL_SEND = notify.send
CFG = {"topic": "sujet-invente", "ntfy_url": "https://ntfy.exemple.org"}


def test_l_appli_affiche_le_message_et_ntfy_se_tait(svc, monkeypatch, ntfy):  # noqa: F811
    sent = _iphone(svc, monkeypatch)
    api = {"public_url": "https://el.exemple.org", "token": "x"}
    acts = [notify.action_http("Oui, à 7 h 45", api, "/api/session/remind?sid=3&until=2027-01-13T07%3A45%2B01%3A00"),
            notify.action_view("Autre heure…", api, "/rappel?key=sess3:ask"),
            notify.action_http("Non merci", api, "/api/session/remind?sid=3&off=1")]
    assert REAL_SEND(CFG, "En charge", "54 %", 3, ["electric_plug"], None, acts, kind="branchement") is True
    assert ntfy == []
    p = sent[0]
    assert p["aps"]["alert"] == {"title": "En charge", "body": "54 %"} and p["aps"]["category"] == "branchement"
    assert p["aps"]["thread-id"] == "branchement" and p["aps"]["sound"] == "default"
    assert p["el"]["actions"][0] == "/api/session/remind?sid=3&until=2027-01-13T07%3A45%2B01%3A00"   # ni signature ni adresse
    assert p["el"]["open"].startswith("/rappel?key=")


def test_sans_autorisation_ou_si_apple_refuse_ntfy_prend_le_relais(svc, monkeypatch, ntfy):  # noqa: F811
    sent = _iphone(svc, monkeypatch, alerts=False)
    assert REAL_SEND(CFG, "T", "B") and sent == [] and len(ntfy) == 1
    _iphone(svc, monkeypatch, code=410, reason="Unregistered")
    assert REAL_SEND(CFG, "T", "B") and len(ntfy) == 2
    assert push.alert_devices(svc) == []   # jeton périmé : oublié


def test_chaque_bouton_a_son_jeu_connu_de_l_iphone(svc):  # noqa: F811
    """Un bouton rebaptisé sur le serveur sans l'appli ferait disparaître les boutons : les deux listes se répondent."""
    swift = (Path(__file__).parent.parent / "ios/App/Push.swift").read_text(encoding="utf-8")
    for name, labels in push.CATEGORIES.items():
        assert f'"{name}"' in swift, name
        for x in labels:
            if x != "Oui":
                assert f'"{x}"' in swift, x


def test_un_rappel_programme_garde_son_theme(svc, monkeypatch):  # noqa: F811
    seen = []
    monkeypatch.setattr(notify, "send", lambda *a, **k: seen.append(k.get("kind")) or True)
    notify.schedule(svc.con, "x:1", NOW, "T", "B", kind="debrancher")
    assert notify.send_due(svc.con, CFG, now=NOW) == ["x:1"] and seen == ["debrancher"]


def test_les_vrais_messages_ont_tous_des_boutons_connus(svc):  # noqa: F811
    from chargeplan.vehicle import VehicleState, store_state
    evening = datetime(2026, 12, 6, 20, 5, tzinfo=svc.tz)
    store_state(svc.con, VehicleState(ts=evening.astimezone(timezone.utc).isoformat(timespec="seconds"), soc=38, plug=0,
                                      charge_state=0.0, autonomy_km=152, lat=46.04, lon=2.088))
    nudges.evening_tick(svc, evening)
    _, _, a, kw = svc.sent[-1]
    acts = [x for x in (kw.get("actions") or a[3]) if x]
    assert push.category_of(acts) == "soir"
