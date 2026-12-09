"""v0.7 : brief du jour, batterie prévue, courbe de charge, préférences de la voiture."""

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from chargeplan import insights
from chargeplan.api import create_app
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")


def _charges(svc, now, rows):  # noqa: F811
    for days_ago, a, b in rows:
        t = (now - timedelta(days=days_ago)).astimezone(timezone.utc).isoformat(timespec="seconds")
        svc.con.execute("INSERT INTO charge_history(start_ts, soc_start, soc_end, kwh, minutes) VALUES(?,?,?,?,?)",
                        (t, a, b, (b - a) * 0.87, 300))
    svc.con.commit()


def _state(svc, now, soc, **kw):  # noqa: F811
    ts = now.astimezone(timezone.utc).isoformat(timespec="seconds")
    kw.setdefault("plug", 0)
    store_state(svc.con, VehicleState(ts=ts, data_ts=ts, soc=soc, autonomy_km=soc * 4, **kw))


def test_rythme_de_conso_d_apres_l_historique(svc):  # noqa: F811
    now = datetime(2026, 12, 7, 9, 0, tzinfo=P)
    # 30 jours : 40 % au départ, +60 +50 +40 de charges, 50 % maintenant : 140 % consommés en 30 jours
    _charges(svc, now, [(30, 40, 100), (20, 45, 95), (10, 50, 90)])
    _state(svc, now, 50)
    r = insights.daily_rate(svc.con, now)
    assert r == {"pct_day": round(140 / 30, 1), "days": 30, "charges": 3}
    # trop peu de recul : pas de rythme inventé
    svc.con.execute("DELETE FROM charge_history")
    _charges(svc, now, [(5, 40, 100), (3, 45, 95), (1, 50, 90)])
    assert insights.daily_rate(svc.con, now) is None


def test_batterie_prevue_et_moment_de_recharger(svc):  # noqa: F811
    now = datetime(2026, 12, 7, 9, 0, tzinfo=P)  # lundi
    _charges(svc, now, [(30, 40, 100), (20, 30, 100), (10, 30, 100)])  # 200 + 40 - 50 = 190 % en 30 j
    _state(svc, now, 50)
    fc = insights.forecast(svc, now, trips=[])
    assert fc["rate"]["pct_day"] == round(190 / 30, 1)
    cb = fc["charge_by"]
    # 30 points au-dessus du plancher à 6,3 % par jour : sous 20 % samedi vers 3 h, donc brancher vendredi soir
    assert cb["t"].startswith("2026-12-12T03") and cb["advise"].startswith("2026-12-11T20:00")
    assert cb["reason"] == "sous 20 % dans la nuit de vendredi à samedi"
    assert [d["below"] for d in fc["days"]][:6] == [False, False, False, False, False, True]
    assert "6,3 % par jour" in fc["basis"]
    b = insights.brief(svc, now)
    assert b["tone"] == "ok" and b["title"] == "Tranquille jusqu'à vendredi soir."


def test_un_grand_trajet_passe_avant_le_rythme(svc):  # noqa: F811
    now = datetime(2026, 12, 7, 9, 0, tzinfo=P)
    _state(svc, now, 60)
    pt = svc.con.execute("INSERT INTO planned_trip(title, lat, lon, depart_ts, round_trip) VALUES(?,?,?,?,1)",
                         ("Valmont", 46.607, 1.693, (now + timedelta(days=1, hours=1)).isoformat())).lastrowid
    assert pt
    fc = insights.forecast(svc, now)
    assert fc["rate"] is None and len(fc["trips"]) == 1
    tr = fc["trips"][0]
    if not tr["ok"]:
        assert fc["charge_by"]["reason"].startswith("pour Valmont")
        b = insights.brief(svc, now)
        assert b["tone"] == "warn" and b["title"] == "Recharge avant Valmont, demain."


def test_brief_en_charge_et_charge_terminee(svc):  # noqa: F811
    now = datetime.now(P).replace(microsecond=0)
    eta = (now + timedelta(hours=2)).isoformat(timespec="minutes")
    adv = {"target_soc": 80, "eta_target": eta, "charger_kw": 7.4, "dc": False, "soc_now": 40,
           "unplug_by": None, "cost_to_target": 9.5}
    svc.con.execute("INSERT INTO charge_session(start_ts, start_soc, advice, dc) VALUES(?,?,?,0)",
                    ((now - timedelta(hours=1)).isoformat(), 40, json.dumps(adv)))
    _state(svc, now, 47, plug=1, charge_state=1.0)
    b = insights.brief(svc, now)
    assert b["tone"] == "charge" and b["title"].startswith("En charge : 80 % vers")
    assert b["detail"] == "Environ 9,50 € jusqu'à 80 %."
    c = insights.charge_curve(svc, now)
    assert c["plan"][0]["soc"] == 40 and c["plan"][-1]["soc"] == 100 and c["real"][-1]["soc"] == 47
    # la courbe AC du Scénic : 7,4 kW tout du long, environ 40 points en 5 h
    t40 = next(p for p in c["plan"] if p["soc"] >= 80)
    hours = (datetime.fromisoformat(t40["t"]) - datetime.fromisoformat(c["plan"][0]["t"])).total_seconds() / 3600
    assert 4.5 < hours < 6
    svc.con.execute("UPDATE vehicle_state SET soc=80, charge_state=0.4")
    assert insights.brief(svc, now)["title"] == "Charge terminée : 80 %."


def test_preferences_de_la_voiture(svc):  # noqa: F811
    c = TestClient(create_app(svc, with_jobs=False))
    assert c.get("/api/prefs").json() == {"nickname": None, "paint": "titane", "visual": "photo",
                                          "owned_since": None, "owned_km": None}
    r = c.post("/api/prefs", json={"nickname": "  La   Baleine ", "paint": "abysse", "visual": "dessin"}).json()
    assert (r["nickname"], r["paint"], r["visual"]) == ("La Baleine", "abysse", "dessin")
    assert c.post("/api/prefs", json={"paint": "fuchsia"}).status_code == 400
    assert c.get("/api/home").json()["prefs"]["paint"] == "abysse"
    assert c.get("/api/session/curve").status_code == 404


def test_moments_en_francais():
    n = datetime(2026, 12, 7, 9, 0, tzinfo=P)
    assert insights.moment(datetime(2026, 12, 7, 21, 0, tzinfo=P), n) == "ce soir"
    assert insights.moment(datetime(2026, 12, 9, 15, 0, tzinfo=P), n) == "mercredi après-midi"
    assert insights.moment(datetime(2026, 12, 8, 8, 0, tzinfo=P), n) == "demain matin"
    assert insights.moment(insights.advise_evening(datetime(2026, 12, 10, 2, 46, tzinfo=P), n), n) == "mercredi soir"
