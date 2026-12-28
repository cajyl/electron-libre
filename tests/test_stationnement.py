"""Rappel de l'abonnement résident : report de quelques jours, pause, nouveau paiement (20/12/2026)."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from chargeplan import db, notify
from chargeplan.api import create_app

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")


def _fin(svc, end="2026-12-19T20:00"):  # noqa: F811
    db.set_meta(svc.con, "parking:resident", json.dumps({"end": end}))


def test_pas_paye_rappelle_moi_dans_une_semaine(svc):  # noqa: F811
    _fin(svc)
    d17 = datetime(2026, 12, 17, 12, 0, tzinfo=P)
    assert svc.parking_tick(d17) == "programmé"
    r = notify.get(svc.con, "parking:202612192000:20261217")
    labels = [a["label"] for a in r["actions"]]
    # à deux jours de la fin, une semaine ferait passer la date sans un mot : elle reste dans « Autre choix… »
    assert labels == ["C'est payé…", "Demain", "Autre choix…"]
    # « pas payé, rappelle-moi dans une semaine » : le rappel du jour se tait, plus rien pendant 7 jours
    pk = svc.snooze_parking(days=7, now=d17)
    assert notify.get(svc.con, "parking:202612192000:20261217")["cancelled"] == 1
    assert pk["snooze_until"].startswith("2026-12-24T19:00") and pk["next_reminder"].startswith("2026-12-24T19:00")
    for day in (18, 19, 20, 23):   # même après la fin du 19 : silence demandé
        assert svc.parking_tick(datetime(2026, 12, day, 18, 0, tzinfo=P)) == "reporté"
    assert not notify.pending(svc.con, "parking:")
    # le jour dit, à l'heure du rappel, avec un mot qui rappelle la demande
    assert svc.parking_tick(datetime(2026, 12, 24, 9, 0, tzinfo=P)) == "programmé"
    r = notify.get(svc.con, "parking:202612192000:20261224")
    assert r["due_ts"].startswith("2026-12-24T18:00") and r["body"].startswith("Tu m'as demandé")
    assert r["title"] == "Stationnement : abonnement terminé"
    # puis de nouveau chaque jour tant que rien n'est noté
    notify.send_due(svc.con, {}, now=datetime(2026, 12, 24, 19, 1, tzinfo=P))
    assert svc.parking_tick(datetime(2026, 12, 25, 10, 0, tzinfo=P)) == "programmé"
    r = notify.get(svc.con, "parking:202612192000:20261225")
    assert not r["body"].startswith("Tu m'as demandé") and r["actions"][1]["label"] == "Dans 1 semaine"


def test_report_borne(svc):  # noqa: F811
    _fin(svc)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=P)
    for bad in ({"days": 0}, {"until": "2026-12-17"}, {"until": "2027-06-01"}):
        try:
            svc.snooze_parking(**bad, now=now)
        except ValueError:
            continue
        raise AssertionError(f"report accepté : {bad}")
    assert svc.snooze_parking(until="2026-12-21", now=now)["snooze_until"].startswith("2026-12-21T19:00")


def test_pause_puis_nouveau_paiement(svc):  # noqa: F811
    _fin(svc)
    d17 = datetime(2026, 12, 17, 12, 0, tzinfo=P)
    svc.parking_tick(d17)
    pk = svc.pause_parking(True, now=d17)
    assert pk["paused"] and pk["next_reminder"] is None and not notify.pending(svc.con, "parking:")
    assert svc.parking_tick(datetime(2027, 1, 3, 18, 0, tzinfo=P)) == "en pause"
    # nouveau paiement noté : le cycle normal reprend, 2 jours avant la nouvelle fin
    pk = svc.set_parking(end="2027-01-20T20:00")
    assert not pk["paused"] and not pk.get("snooze_until")
    assert svc.parking(datetime(2027, 1, 3, 18, 0, tzinfo=P))["next_reminder"].startswith("2027-01-18T19:00")
    assert svc.parking_tick(datetime(2027, 1, 18, 12, 0, tzinfo=P)) == "programmé"


def test_un_paiement_note_annule_le_report(svc):  # noqa: F811
    _fin(svc)
    d17 = datetime(2026, 12, 17, 12, 0, tzinfo=P)
    svc.snooze_parking(days=7, now=d17)
    pk = svc.set_parking(end="2027-01-20T20:00")
    assert not pk.get("snooze_until") and not pk["paused"]
    assert svc.parking_tick(datetime(2027, 1, 18, 12, 0, tzinfo=P)) == "programmé"


def test_reprise_annule_le_report(svc):  # noqa: F811
    _fin(svc)
    d17 = datetime(2026, 12, 17, 12, 0, tzinfo=P)
    svc.snooze_parking(days=7, now=d17)
    pk = svc.pause_parking(False, now=d17)
    assert not pk.get("snooze_until") and pk["next_reminder"].startswith("2026-12-17T19:00")
    assert svc.parking_tick(d17) == "programmé"


def test_api_du_rappel_de_stationnement(svc):  # noqa: F811
    _fin(svc, "2099-12-19T20:00")
    c = TestClient(create_app(svc, with_jobs=False))
    assert c.post("/api/parking/snooze?days=0").status_code == 422
    r = c.post("/api/parking/snooze?days=3").json()
    assert r["snooze_until"] and r["next_reminder"] == r["snooze_until"]
    assert c.post("/api/parking/pause").json()["paused"] is True
    r = c.post("/api/parking/resume").json()
    assert r["paused"] is False and not r.get("snooze_until")
    # la page ouverte depuis la notification sait que c'est un rappel de stationnement
    notify.schedule(svc.con, "parking:209912192000:20991217", datetime(2099, 12, 17, 19, 0, tzinfo=P), "t", "b")
    ctx = c.get("/api/reminders?key=parking:209912192000:20991217").json()
    assert ctx["kind"] == "stationnement" and ctx["parking"]["end"] == "2099-12-19T20:00"
    assert ctx["parking"]["hour"] == "19:00"
