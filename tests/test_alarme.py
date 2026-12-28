"""Demande du 23/12/2026 : une alarme de débranchement qui sonne même en silencieux, et qui ne sonne pas si la voiture est
déjà débranchée. Et le rappel réglé la veille, perdu en changeant de prise."""

import asyncio
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from chargeplan import api_v1, apns, drive, notify, nudges, push, session
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)
from .test_vraie_charge import AC, P

VRAI_ENVOI = notify.send   # le service d'essai le remplace
T0 = datetime(2027, 1, 12, 20, 6, tzinfo=P)
MATIN = datetime(2027, 1, 13, 7, 45, tzinfo=P)


def releve(svc, t, soc, state, plug=1):  # noqa: F811
    ts = t.astimezone(timezone.utc).isoformat(timespec="seconds")
    st = VehicleState(ts=ts, data_ts=ts, soc=soc, plug=plug, charge_state=state, lat=AC[0], lon=AC[1])
    store_state(svc.con, st)
    session.on_vehicle_state(svc, st, t)
    return st


def test_le_rappel_suit_quand_on_change_de_prise(svc):  # noqa: F811
    releve(svc, T0, 53, 0.3)
    first = session.open_session(svc.con)["id"]
    nudges.remind_unplug(svc, first, until=MATIN, now=T0 + timedelta(minutes=5))
    releve(svc, T0 + timedelta(minutes=18), 53, 0.0, plug=0)
    assert notify.pending(svc.con, "sess") == []
    releve(svc, T0 + timedelta(minutes=24), 54, 1.0)
    sess = session.current(svc)
    assert sess["id"] != first and sess["remind"] == "time"
    own = notify.get(svc.con, nudges.unplug_key(sess["id"]))
    assert datetime.fromisoformat(own["due_ts"]) == MATIN and not own["cancelled"]
    ask = notify.get(svc.con, nudges.ask_key(sess["id"]))
    assert ask["body"].endswith("Ton rappel demain à 7 h 45 est gardé.") and ask["actions"] == [] and not ask["cancelled"]


@pytest.mark.parametrize("cas", ["trop tard", "c'est fait", "heure passée"])
def test_le_rappel_ne_suit_pas(svc, cas):  # noqa: F811
    releve(svc, T0, 53, 1.0)
    sid = session.open_session(svc.con)["id"]
    until = T0 + timedelta(minutes=20) if cas == "heure passée" else MATIN
    nudges.remind_unplug(svc, sid, until=until, now=T0)
    if cas == "c'est fait":
        nudges.remind_unplug(svc, sid, off=True, now=T0)
    releve(svc, T0 + timedelta(minutes=10), 54, 0.0, plug=0)
    back = T0 + timedelta(minutes=100 if cas == "trop tard" else 30)
    releve(svc, back, 54, 1.0)
    new = session.current(svc)
    assert new["id"] != sid and new["remind"] is None
    assert notify.get(svc.con, nudges.unplug_key(new["id"])) is None


def test_les_heures_ou_sonner_et_plus_rien_une_fois_debranchee(svc):  # noqa: F811
    releve(svc, T0, 53, 1.0)
    sess = session.open_session(svc.con)
    nudges.remind_unplug(svc, sess["id"], until=MATIN, now=T0)
    notify.schedule(svc.con, f"sess{sess['id']}:deadline", MATIN + timedelta(minutes=15), "Toujours branchée", "", 5, None, None,
                    f"plugged:{sess['id']}", kind="heure_limite")
    g = api_v1.glance(svc, T0 + timedelta(minutes=1))
    assert [(datetime.fromisoformat(a.at), a.why) for a in g.charge.alarms] == [(MATIN, "rappel")]
    releve(svc, MATIN - timedelta(minutes=9), 100, 0.0, plug=0)
    assert api_v1.glance(svc, MATIN - timedelta(minutes=8)).charge is None


def test_on_regarde_plus_souvent_juste_avant(svc):  # noqa: F811
    svc.cfg["vehicle"]["peek_minutes"] = 5
    releve(svc, T0, 53, 1.0)
    nudges.remind_unplug(svc, session.open_session(svc.con)["id"], until=MATIN, now=T0)
    utc = lambda t: t.astimezone(timezone.utc)  # noqa: E731
    assert drive.peek_minutes(svc, utc(MATIN - timedelta(hours=3))) == 5
    assert drive.peek_minutes(svc, utc(MATIN - timedelta(minutes=12))) == drive.PEEK_CLOSE_MIN


class Key:
    def __init__(self):
        self.sent = []

    async def send(self, client, env, token, topic, kind, payload, prio, exp, coll):
        self.sent.append((kind, payload))
        return 200, None

    def send_alert(self, client, env, token, topic, payload, prio, exp):
        self.sent.append(("alert", payload))
        return 200, None


@pytest.fixture
def iphone(svc, monkeypatch):  # noqa: F811
    """Un iPhone relié, qui garde une alarme ; (ce qui lui est envoyé, l'horloge)."""
    @asynccontextmanager
    async def client():
        yield None

    @contextmanager
    def sync_client():
        yield None

    k, clock = Key(), [1000.0]
    svc._apns = apns.Keys({"sandbox": k})
    monkeypatch.setattr(svc._apns, "send", k.send)
    monkeypatch.setattr(apns, "client", client)
    monkeypatch.setattr(apns, "sync_client", sync_client)
    monkeypatch.setattr(push.time, "time", lambda: clock[0])
    push.register(svc.con, 7, "com.exemple.el", "sandbox", device_token="ab" * 32, prefs={"alerts": True})
    push.note_diag(svc.con, 7, True, {"alarmes": 1, "alarme": 1})
    return k.sent, clock


def test_le_message_de_debranchement_annule_l_alarme(svc, iphone):  # noqa: F811
    sent, clock = iphone
    releve(svc, T0, 53, 1.0)
    push.alert(svc, "80 % atteints", "", 3)
    assert sent[-1][1]["el"]["unplugged"] is False and sent[-1][1]["aps"]["mutable-content"] == 1   # encore branchée
    releve(svc, T0 + timedelta(hours=1), 60, 0.0, plug=0)
    push.alert(svc, "Débranchée à 60 %", "", 2)
    assert sent[-1][1]["el"]["unplugged"] is True
    clock[0] += 600
    assert asyncio.run(push.wake_alarms(svc)) == 0      # ce message a suffi, pas de second


def test_sans_ce_message_un_seul_part_expres(svc, iphone):  # noqa: F811
    sent, clock = iphone
    for sid in (1, 2):       # la charge suivante repart de zéro
        releve(svc, T0 + timedelta(hours=sid), 53, 1.0)
        releve(svc, T0 + timedelta(hours=sid, minutes=30), 53, 0.0, plug=0)
        for _ in range(12):
            asyncio.run(push.wake_alarms(svc))
            clock[0] += 60
        assert len(sent) == sid
    kind, p = sent[-1]
    assert kind == "alert" and p["el"]["unplugged"] and p["el"]["alarm"] and p["aps"]["mutable-content"] == 1
    assert "Ouvre l'appli" in p["aps"]["alert"]["body"]   # vrai même si l'extension n'a pas pu l'annuler


def test_messages_refuses_reveils_discrets(svc, iphone):  # noqa: F811
    sent, clock = iphone
    push.register(svc.con, 7, "com.exemple.el", "sandbox", device_token="ab" * 32, prefs={"alerts": False})
    for _ in range(14):
        asyncio.run(push.wake_alarms(svc))
        clock[0] += 60
    assert [k for k, _ in sent] == ["background"] * push.ALARM_WAKES
    push.note_diag(svc.con, 7, True, {"alarmes": 0})      # annulée : on se tait
    releve(svc, T0, 53, 1.0)
    clock[0] += 600
    assert asyncio.run(push.wake_alarms(svc)) == 0


def test_rebranchee_le_message_dit_comment_remettre_l_alarme(svc, iphone):  # noqa: F811
    releve(svc, T0, 53, 0.3)
    nudges.remind_unplug(svc, session.open_session(svc.con)["id"], until=MATIN, now=T0)
    releve(svc, T0 + timedelta(minutes=18), 53, 0.0, plug=0)
    releve(svc, T0 + timedelta(minutes=24), 54, 1.0)
    ask = notify.get(svc.con, nudges.ask_key(session.open_session(svc.con)["id"]))
    assert ask["body"].endswith("est gardé. Pour l'alarme, ouvre l'appli une fois.")


# --------------------------------------------------------------------------- « va charger la voiture »
SOIR = datetime(2027, 1, 12, 20, 0, tzinfo=P)


def _soir(svc, monkeypatch, soc=18, plug=0, vu=SOIR - timedelta(minutes=1), alarme=True):  # noqa: F811
    """La voiture dehors, ce qu'on sait d'elle à `vu` ; les bornes et l'agenda n'entrent pas en compte."""
    releve(svc, vu, soc, 0.0, plug=plug)
    monkeypatch.setattr(svc, "trip_need", lambda *a, **k: None)
    monkeypatch.setattr(svc, "nearby", lambda *a, **k: [])
    monkeypatch.setattr(notify, "send", VRAI_ENVOI)
    push.register(svc.con, 7, "com.exemple.el", "sandbox", prefs={"evening_alarm": alarme})


def test_l_alarme_du_soir_part_avec_le_message(svc, iphone, monkeypatch):  # noqa: F811
    sent, _ = iphone
    _soir(svc, monkeypatch)
    assert nudges.evening_tick(svc, SOIR) == "envoyé"
    el = sent[-1][1]["el"]
    assert el["ring"]["title"] == "Voiture à brancher ce soir" and el["ring"]["until"] == 1000 + push.RING_S
    assert el["actions"][0].startswith("/api/reminders/snooze?key=soir") and el["actions"][0].endswith("minutes=60")


def test_pas_demandee_ou_branchee_rien_ne_sonne(svc, iphone, monkeypatch):  # noqa: F811
    sent, _ = iphone
    _soir(svc, monkeypatch, plug=1)
    assert nudges.evening_tick(svc, SOIR) == "pas besoin" and not sent
    _soir(svc, monkeypatch, alarme=False, vu=SOIR + timedelta(minutes=2))
    svc.con.execute("DELETE FROM meta WHERE key LIKE 'evening:%'")
    assert nudges.evening_tick(svc, SOIR + timedelta(minutes=5)) == "envoyé"
    assert "ring" not in sent[-1][1]["el"]


def test_on_attend_des_nouvelles_fraiches_puis_on_sonne_quand_meme(svc, iphone, monkeypatch):  # noqa: F811
    sent, _ = iphone
    _soir(svc, monkeypatch, vu=SOIR - timedelta(minutes=25))
    assert nudges.evening_tick(svc, SOIR).startswith("attend") and not sent
    assert drive.peek_minutes(svc, SOIR.astimezone(timezone.utc)) == drive.PEEK_CLOSE_MIN
    assert nudges.evening_tick(svc, SOIR + timedelta(minutes=nudges.EVENING_WAIT_MIN)) == "envoyé"


def test_l_alarme_passe_avant_la_famille_coupee_et_suit_l_heure_choisie(svc, iphone, monkeypatch):  # noqa: F811
    from chargeplan import insights
    sent, _ = iphone
    _soir(svc, monkeypatch, vu=SOIR - timedelta(minutes=91))
    insights.set_notif_prefs(svc.con, {"soir_dehors": False, "soir_maison": False})
    nudges.set_evening_time(svc, "18:30")
    assert nudges.evening_tick(svc, SOIR - timedelta(minutes=91)) == "rien"
    assert nudges.evening_tick(svc, SOIR - timedelta(minutes=90)) == "envoyé" and sent[-1][1]["el"]["ring"]
    assert any("À 18 h 30" in h.replace("\u00a0", " ") for _, _, h in nudges.notif_kinds(svc))
    with pytest.raises(ValueError):
        nudges.set_evening_time(svc, "03:00")


def test_l_essai_passe_par_le_meme_chemin_et_le_controle_ne_sonne_pas(svc, iphone):  # noqa: F811
    sent, _ = iphone
    assert push.alarm_test(svc, 7) and "quiet" not in sent[-1][1]["el"]["ring"]
    assert sent[-1][1]["el"]["ring"]["trial"] is True          # voiture branchée, l'essai doit sonner quand même
    assert not push.alarm_test(svc, 8) and len(sent) == 1      # un autre appareil : rien ne part ici
    assert push.alarm_test(svc, quiet=True) and sent[-1][1]["el"]["ring"]["quiet"]
    assert sent[-1][1]["aps"]["interruption-level"] == "passive" and "sound" not in sent[-1][1]["aps"]


def test_un_iphone_relie_de_nouveau_ne_recoit_pas_tout_en_double(svc, iphone):  # noqa: F811
    """La clé oubliée puis l'iPhone relié : un nouvel appareil, le même jeton d'Apple, et deux fois chaque message."""
    push.register(svc.con, 9, "com.exemple.el", "sandbox", device_token="ab" * 32, prefs={"alerts": True})
    assert [d["device_id"] for d in push.alert_devices(svc)] == [9]
    push.register(svc.con, 12, "com.exemple.el", "sandbox", device_token="ef" * 32, prefs={"alerts": True})
    assert [d["device_id"] for d in push.alert_devices(svc)] == [9, 12]      # un autre iPhone, lui, reste
