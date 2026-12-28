"""v0.5 : les coups de pouce demandés par Augustin le 6/12/2026.

À 20 h, un message doit partir si la voiture n'est pas branchée, avec le %, et trois choix : couper,
reporter, ou une alarme dans X temps. Même chose après le branchement : « tu veux un rappel pour venir
la débrancher ? ».
"""

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from chargeplan import db, notify, nudges, session
from chargeplan.api import create_app
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import _state, svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")
EVENING = datetime(2026, 12, 7, 20, 5, tzinfo=P)


def _parked(svc, soc, plug=0, when=EVENING):  # noqa: F811
    ts = when.astimezone(timezone.utc).isoformat(timespec="seconds")
    store_state(svc.con, VehicleState(ts=ts, soc=soc, plug=plug, autonomy_km=soc * 4, data_ts=ts))


def _labels(sent_item):
    _, _, a, kw = sent_item
    actions = kw.get("actions") or (a[3] if len(a) > 3 else [])
    return [x["label"] for x in actions if x]


def _due(svc, when):  # noqa: F811
    return notify.send_due(svc.con, svc.cfg["notify"], now=when, check=lambda c, r: nudges.check(svc, c, r, when))


# ---------------------------------------------------------------- rappel du soir

def test_rappel_du_soir_part_une_fois_avec_le_pourcentage_et_trois_choix(svc):  # noqa: F811
    _parked(svc, 38)
    assert nudges.evening_tick(svc, EVENING - timedelta(hours=1)) == "rien"  # 19 h 05 : trop tôt
    assert nudges.evening_tick(svc, EVENING) == "envoyé"
    title, body, *_ = svc.sent[-1]
    assert title == "Voiture à brancher ce soir"
    assert body == "Batterie à 38 % (environ 152 km) : sous 50 %."
    assert _labels(svc.sent[-1]) == ["Dans 1 h", "Autre heure…", "Pas ce soir"]
    assert nudges.evening_tick(svc, EVENING + timedelta(minutes=5)) == "déjà fait"


def test_pas_de_rappel_si_assez_de_batterie_ou_deja_branchee(svc):  # noqa: F811
    _parked(svc, 62)
    assert nudges.evening_tick(svc, EVENING) == "pas besoin"
    assert svc.sent == []


def test_pas_de_rappel_si_branchee(svc):  # noqa: F811
    _parked(svc, 30, plug=1)
    assert nudges.evening_tick(svc, EVENING) == "pas besoin"


def test_rappel_du_soir_si_un_trajet_demande_plus(svc, monkeypatch):  # noqa: F811
    from chargeplan.optimize import Need
    _parked(svc, 62)
    monkeypatch.setattr(svc, "trip_need", lambda h=None: Need(78, EVENING + timedelta(hours=14), "Valmont (110 km)"))
    assert nudges.evening_tick(svc, EVENING) == "envoyé"
    assert "il te faut 78 % pour Valmont (110 km)" in svc.sent[-1][1]


def test_dans_une_heure_puis_branchee_entre_temps_rien_ne_part(svc):  # noqa: F811
    _parked(svc, 38)
    nudges.evening_tick(svc, EVENING)
    key = f"soir:{EVENING.date()}"
    due = nudges.snooze(svc, key, minutes=60, now=EVENING)
    assert due == EVENING + timedelta(minutes=60)
    _parked(svc, 39, plug=1, when=EVENING + timedelta(minutes=30))
    n = len(svc.sent)
    assert _due(svc, EVENING + timedelta(minutes=61)) == []
    assert len(svc.sent) == n


def test_dans_une_heure_toujours_pas_branchee_ca_insiste(svc):  # noqa: F811
    _parked(svc, 38)
    nudges.evening_tick(svc, EVENING)
    key = f"soir:{EVENING.date()}"
    nudges.snooze(svc, key, minutes=60, now=EVENING)
    _parked(svc, 36, when=EVENING + timedelta(minutes=50))
    assert _due(svc, EVENING + timedelta(minutes=61)) == [key]
    title, body, a, _ = svc.sent[-1]
    assert title == "Rappel : voiture à brancher" and "36 %" in body and a[0] == 5  # priorité d'alarme


def test_pas_ce_soir(svc):  # noqa: F811
    _parked(svc, 38)
    nudges.evening_tick(svc, EVENING)
    key = f"soir:{EVENING.date()}"
    nudges.turn_off(svc, key)
    assert db.get_meta(svc.con, f"evening:{EVENING.date()}") == "pas ce soir"
    assert notify.pending(svc.con, "soir:") == []


# ---------------------------------------------------------------- 5 min après le branchement

def _plug(svc, now):  # noqa: F811
    st = _state(30, 1, ts=now.astimezone(timezone.utc).isoformat(timespec="seconds"))
    store_state(svc.con, st)
    session.on_vehicle_state(svc, st, now)
    return session.open_session(svc.con)["id"]


def test_question_du_branchement_apres_le_branchement(svc):  # noqa: F811
    now = datetime(2026, 12, 6, 22, 0, tzinfo=P)
    sid = _plug(svc, now)
    assert svc.sent == []  # rien tout de suite
    assert _due(svc, now + timedelta(minutes=5)) == [f"sess{sid}:ask"]
    title, body, *_ = svc.sent[-1]
    # l'essentiel tient dans une bannière : la vitesse, la fin, le prix, puis la question
    assert title == "Ça charge : 7 kW" and body.endswith("Te rappeler demain à 7 h 45 ?")
    assert " : 80 % vers " in body.splitlines()[0] and "ménage" not in body and len(body) < 130
    labels = _labels(svc.sent[-1])
    assert labels[0] == "Oui, à 7 h 45" and labels[1:] == ["Autre heure…", "Non merci"]


def test_question_abandonnee_si_debranchee_avant(svc):  # noqa: F811
    now = datetime(2026, 12, 6, 22, 0, tzinfo=P)
    sid = _plug(svc, now)
    st = _state(31, 0, cs=0.0, ts=(now + timedelta(minutes=3)).astimezone(timezone.utc).isoformat(timespec="seconds"))
    store_state(svc.con, st)
    session.on_vehicle_state(svc, st, now + timedelta(minutes=3))
    assert _due(svc, now + timedelta(minutes=5)) == []
    assert f"sess{sid}:ask" not in [k for k in (r["key"] for r in notify.pending(svc.con))]


def test_oui_quand_elle_sera_chargee(svc):  # noqa: F811
    now = datetime(2026, 12, 6, 22, 0, tzinfo=P)
    sid = _plug(svc, now)
    r = nudges.remind_unplug(svc, sid, at="target", now=now)
    adv = json.loads(session.open_session(svc.con)["advice"])
    assert r["remind"] == "target" and r["at"] == datetime.fromisoformat(adv["eta_target"]).isoformat(timespec="seconds")
    keys = {x["key"] for x in notify.pending(svc.con, f"sess{sid}:")}
    assert f"sess{sid}:unplug" in keys and f"sess{sid}:ask" not in keys


def test_rappel_dans_x_temps_puis_reporte(svc):  # noqa: F811
    now = datetime(2026, 12, 6, 22, 0, tzinfo=P)
    sid = _plug(svc, now)
    r = nudges.remind_unplug(svc, sid, minutes=90, now=now)
    assert r["at"] == (now + timedelta(minutes=90)).isoformat(timespec="seconds")
    assert _due(svc, now + timedelta(minutes=91)) == [f"sess{sid}:unplug"]
    assert _labels(svc.sent[-1]) == ["Dans 15 min", "Autre heure…", "C'est fait"]
    nudges.snooze(svc, f"sess{sid}:unplug", minutes=15, now=now + timedelta(minutes=91))
    assert _due(svc, now + timedelta(minutes=107)) == [f"sess{sid}:unplug"]


def test_non_merci_pas_de_message_a_l_objectif(svc):  # noqa: F811
    now = datetime(2026, 12, 6, 22, 0, tzinfo=P)
    sid = _plug(svc, now)
    nudges.remind_unplug(svc, sid, off=True, now=now)
    n = len(svc.sent)
    st = _state(80, 1, cs=0.2, ts=(now + timedelta(hours=7)).astimezone(timezone.utc).isoformat(timespec="seconds"))
    session.on_vehicle_state(svc, st, now + timedelta(hours=7))
    assert not any("atteints" in t for t, *_ in svc.sent[n:])
    # les heures limites (frais, fermeture) restent surveillées
    assert {x["key"].split(":")[1] for x in notify.pending(svc.con, f"sess{sid}:")} == {"deadline-early", "deadline"}


# ---------------------------------------------------------------- page et API

def test_page_et_api_des_rappels(svc):  # noqa: F811
    c = TestClient(create_app(svc, with_jobs=False))
    _parked(svc, 38)
    nudges.evening_tick(svc, EVENING)
    key = f"soir:{EVENING.date()}"
    assert c.get("/rappel").status_code == 200
    ctx = c.get("/api/reminders", params={"key": key}).json()
    assert ctx["kind"] == "soir" and ctx["title"] == "Voiture à brancher ce soir"
    r = c.post("/api/reminders/snooze", params={"key": key, "minutes": 30})
    assert r.status_code == 200 and "at" in r.json()
    assert c.post("/api/reminders/off", params={"key": key}).json() == {"ok": True}

    now = datetime.now(P)
    sid = _plug(svc, now)
    ctx = c.get("/api/reminders", params={"key": f"sess{sid}:ask"}).json()
    assert ctx["kind"] == "session" and ctx["open"] and ctx["eta_target"]
    assert c.post("/api/session/remind", params={"sid": sid, "minutes": 45}).json()["remind"] == "time"
    assert c.post("/api/session/remind", params={"sid": sid, "off": 1}).json() == {"remind": "off"}


# ---------------------------------------------------------------- « surtout si hors de la maison »

def _at(svc, soc, lat, lon):  # noqa: F811
    ts = EVENING.astimezone(timezone.utc).isoformat(timespec="seconds")
    store_state(svc.con, VehicleState(ts=ts, soc=soc, plug=0, autonomy_km=soc * 4, lat=lat, lon=lon, data_ts=ts))


def test_loin_de_la_maison_assez_pour_rentrer(svc):  # noqa: F811
    # la maison du jeu d'essai est à Valmont ; la voiture chez Camille, à Les Granges (110 km, 2 °C, 80 % d'autoroute)
    _at(svc, 50, 46.054, 2.120)
    assert nudges.evening_tick(svc, EVENING) == "envoyé"
    body = svc.sent[-1][1]
    assert "pour rentrer à la maison il en faut 51 % (110 km, 2 °C)" in body


def test_a_la_maison_seulement_si_vraiment_bas(svc):  # noqa: F811
    _at(svc, 38, 46.611, 1.695)
    assert nudges.evening_tick(svc, EVENING) == "pas besoin"  # 38 % à la maison : pas de rappel


def test_a_la_maison_sous_25(svc):  # noqa: F811
    _at(svc, 20, 46.611, 1.695)
    assert nudges.evening_tick(svc, EVENING) == "envoyé"
    assert "sous 25 %" in svc.sent[-1][1]
