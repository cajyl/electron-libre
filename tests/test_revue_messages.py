"""Revue du 23/12/2026 : ce qui est envoyé, quand, et ce qui se perdait. La nuit, seul sonne ce qui presse vraiment."""

import asyncio
import json
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from chargeplan import agenda, db, insights, monthly, notify, nudges, session, weekly
from chargeplan.vehicle import VehicleAuthError, VehicleState, latest_state, store_state

from .test_v2 import _state, svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")
J = datetime(2027, 1, 14, 12, 0, tzinfo=P)


def releve(svc, t, soc, plug=0, lat=46.611, lon=1.695, cs=0.4):  # noqa: F811
    ts = t.astimezone(timezone.utc).isoformat(timespec="seconds")
    st = VehicleState(ts=ts, data_ts=ts, soc=soc, plug=plug, charge_state=cs, lat=lat, lon=lon)
    store_state(svc.con, st)
    return st


def ics(*evs):
    f = lambda d: d.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")  # noqa: E731
    out = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\n"
    for i, (a, b, titre, plus) in enumerate(evs):
        out += f"BEGIN:VEVENT\r\nUID:u{i}\r\nDTSTART:{f(a)}\r\nDTEND:{f(b)}\r\nSUMMARY:{titre}\r\nLOCATION:Les Granges\r\n{plus}END:VEVENT\r\n"
    return out + "END:VCALENDAR\r\n"


@pytest.fixture
def cal(svc, monkeypatch):  # noqa: F811
    box = {"t": ics()}
    svc.cfg["agenda"].update(ical_url="http://agenda.test/x.ics", dedicated=True)
    monkeypatch.setattr(agenda, "_fetch", lambda url, max_age_s=300: box["t"])
    return box


# ---- 4.4 : un trajet qui tient ne fait pas d'alerte
def test_le_retour_d_un_sejour_qui_tient_ne_dit_rien(svc, cal):  # noqa: F811
    releve(svc, J, 90, lat=46.054, lon=2.120)
    cal["t"] = ics((J - timedelta(days=2), J + timedelta(hours=20), "Séjour", ""))
    for h in (0, 9, 18):
        svc.check_agenda_and_alert(J + timedelta(hours=h))
    assert svc.sent == []


# ---- 4.5 : la nuit
def trop_juste(svc, cal, depart, t0):  # noqa: F811
    releve(svc, t0, 22)
    cal["t"] = ics((depart + timedelta(minutes=90), depart + timedelta(hours=4), "Valmont", ""))


def test_une_alerte_de_trajet_attend_sept_heures(svc, cal):  # noqa: F811
    depart = J.replace(hour=15, minute=35) + timedelta(days=1)
    trop_juste(svc, cal, depart, J)
    heures = []
    t = J
    while t < depart:
        if svc.check_agenda_and_alert(t):
            heures.append(t.hour)
        t += timedelta(minutes=30)
    assert heures and all(7 <= h < 22 for h in heures), heures


def test_depart_matinal_la_troisieme_alerte_ne_sonne_pas_a_cinq_heures(svc, cal):  # noqa: F811
    depart = J.replace(hour=7, minute=35) + timedelta(days=1)
    trop_juste(svc, cal, depart, J)
    t = J
    while t < depart:
        svc.check_agenda_and_alert(t)
        t += timedelta(minutes=30)
    assert any(a[0] >= 4 for _, _, a, _ in svc.sent)     # dit la veille, en sonnant
    svc.sent.clear()
    trop_juste(svc, cal, depart + timedelta(days=5), t)
    nuit = depart + timedelta(days=5) - timedelta(hours=2)
    svc.check_agenda_and_alert(nuit)                    # jamais dit avant (noté dans la nuit) : ça sonne
    assert [a[0] for _, _, a, _ in svc.sent] == [5]


def test_fin_de_charge_de_nuit(svc):  # noqa: F811
    limite = {"unplug_by": "2027-01-15T08:00:00+01:00"}
    nuit = datetime(2027, 1, 15, 0, 40, tzinfo=P)
    assert session.end_priority(svc, limite, nuit) == 2            # 7 h 20 avant l'heure limite : rien ne presse
    assert session.end_priority(svc, limite, nuit.replace(hour=6, minute=59)) == 2
    assert session.end_priority(svc, {"unplug_by": "2027-01-15T01:30:00+01:00"}, nuit) == 4
    assert session.end_priority(svc, limite, nuit.replace(hour=7)) == 4


def test_la_batterie_basse_ne_se_repete_pas_a_minuit(svc):  # noqa: F811
    for h in (22, 24, 25, 30, 32):
        t = J.replace(hour=0) + timedelta(hours=h)
        svc._check_vehicle_alerts(releve(svc, t, 15), t)
    assert [t for t, *_ in svc.sent] == ["Batterie à 15 %"] * 2     # le soir, puis le matin
    assert svc.sent[0][2][0] == 2


def test_reconnexion_demandee_une_fois_par_jour_en_journee(svc):  # noqa: F811
    for h in range(14, 24 + 12):
        svc._vehicle_failure(VehicleAuthError("jeton"), J.replace(hour=0) + timedelta(hours=h))
    dits = [m for t, m, *_ in svc.sent if "Reconnecte" in t]
    assert len(dits) == 2


# ---- 4.6, 3.10 : une panne d'un instant ne fait rien perdre
@pytest.fixture
def coupe(svc, monkeypatch):  # noqa: F811
    """`coupe["on"]` : l'envoi rate."""
    box, vrai = {"on": True}, notify.send
    svc.cfg["notify"]["topic"] = "essai"
    monkeypatch.setattr(notify, "send", lambda *a, **k: False if box["on"] else vrai(*a, **k))
    return box


def test_les_messages_rates_repartent(svc, coupe, cal):  # noqa: F811
    now = datetime.now(P)
    releve(svc, now, 15)
    svc._check_vehicle_alerts(latest_state(svc.con), now.replace(hour=12))
    svc._vehicle_failure(VehicleAuthError("jeton"), now)
    premier = now.replace(day=1, hour=9, minute=5)
    monthly.maybe_send(svc, premier)
    coupe["on"] = False
    svc.reminders_tick(now + timedelta(minutes=2))
    titres = [t for t, *_ in svc.sent]
    assert any("Batterie à 15" in t for t in titres) and any("Reconnecte" in t for t in titres), titres
    svc.reminders_tick(now + timedelta(minutes=4))
    assert len(svc.sent) == len(titres)                             # une seule fois chacun


def test_fin_de_charge_ratee_puis_renvoyee(svc, coupe):  # noqa: F811
    now = datetime(2026, 12, 6, 18, 0, tzinfo=P)
    session.on_vehicle_state(svc, _state(70, 1), now)
    session.on_vehicle_state(svc, _state(80, 1), now + timedelta(hours=1))
    store_state(svc.con, _state(80, 1))
    coupe["on"] = False
    svc.reminders_tick(datetime.now(P) + timedelta(minutes=1))
    assert any("80 % atteints" in t for t, *_ in svc.sent)


def test_bilan_rattrape_jusqu_au_trois(svc):  # noqa: F811
    svc.con.execute("INSERT INTO charge_history(start_ts,end_ts,kwh,minutes) VALUES ('2027-01-05T10:00:00Z','2027-01-05T12:00:00Z',10,120)")
    assert monthly.maybe_send(svc, datetime(2027, 2, 2, 10, tzinfo=P)) == "envoyé"
    assert monthly.maybe_send(svc, datetime(2027, 2, 3, 10, tzinfo=P)) == "déjà envoyé"
    assert monthly.maybe_send(svc, datetime(2027, 3, 4, 10, tzinfo=P)) == "rien"


# ---- 3.14 : un rappel dont le contrôle échoue n'arrête pas les autres
def test_un_rappel_malade_ne_bloque_pas_les_autres(svc):  # noqa: F811
    t = datetime.now(timezone.utc)
    notify.schedule(svc.con, "a", t, "Malade", "", condition="x")
    notify.schedule(svc.con, "b", t + timedelta(seconds=1), "Sain", "")

    def check(cond, r):
        raise TypeError("% vide")
    notify.send_due(svc.con, svc.cfg["notify"], t + timedelta(minutes=1), check=check)
    assert [x[0] for x in svc.sent] == ["Sain"]
    # toujours malade cinq minutes plus tard : mieux vaut son texte d'origine que rien (« Débranche avant 8 h »)
    notify.send_due(svc.con, svc.cfg["notify"], t + timedelta(minutes=6), check=check)
    notify.send_due(svc.con, svc.cfg["notify"], t + timedelta(minutes=7), check=check)
    assert [x[0] for x in svc.sent] == ["Sain", "Malade"]


# ---- 4.1 : un second rappel de débranchement
def test_un_second_rappel_choisi_apres_le_premier(svc):  # noqa: F811
    now = datetime(2026, 12, 6, 22, 0, tzinfo=P)
    session.on_vehicle_state(svc, _state(30, 1), now)
    store_state(svc.con, _state(31, 1))
    sid = session.current(svc)["id"]
    nudges.remind_unplug(svc, sid, minutes=60, now=now)
    svc.reminders_tick(now + timedelta(minutes=61))
    svc.sent.clear()
    nudges.remind_unplug(svc, sid, minutes=45, now=now + timedelta(minutes=62))
    svc.reminders_tick(now + timedelta(minutes=108))
    assert any("débrancher" in t for t, *_ in svc.sent)


# ---- 4.3 : copie du calendrier déplacée plus loin
def test_trajet_note_deplace_plus_loin_que_la_periode_regardee(svc, cal):  # noqa: F811
    midi = datetime.now(P).replace(hour=12, minute=0, second=0, microsecond=0) + timedelta(days=7)   # un trajet passé ne se note pas
    d = (midi + timedelta(days=1)).replace(hour=9)
    n = weekly.add_trip(svc, "Valmont", d.date().isoformat(), at="09:00", lat=46.09, lon=2.23)
    loin = d + timedelta(days=4)
    cal["t"] = ics((loin, loin + timedelta(hours=1), "Valmont", f"DESCRIPTION:Trajet ajouté depuis Électron libre (n° {n['id']})\r\n"))
    assert svc.upcoming_trip_list(48, now=midi) == []
    assert len(svc.upcoming_trip_list(24 * 30, now=midi)) == 1


# ---- 4.7 : agenda injoignable
def test_agenda_injoignable_la_derniere_copie_sert(svc, monkeypatch):  # noqa: F811
    appels = []

    class R:
        text = ics((J, J + timedelta(hours=1), "Valmont", ""))

        def raise_for_status(self):
            return self

    def get(url, **k):
        appels.append(1)
        if len(appels) > 1:
            raise OSError("panne")
        return R()
    monkeypatch.setattr(agenda.httpx, "get", get)
    u = "http://agenda.test/copie.ics"
    assert "Valmont" in agenda._fetch(u)
    monkeypatch.setitem(agenda._CACHE, u, (0, agenda._CACHE[u][1]))
    for _ in range(4):
        assert "Valmont" in agenda._fetch(u)
    assert len(appels) == 2                                         # pas un essai par écran
    with pytest.raises(OSError):
        agenda._fetch("http://agenda.test/jamais-lu.ics")


def test_le_rappel_du_soir_attend_que_l_agenda_soit_lu(svc, monkeypatch):  # noqa: F811
    etat = {"t": None}
    svc.cfg["agenda"].update(ical_url="http://agenda.test/x.ics", dedicated=True)

    def flux(url, max_age_s=300):
        if etat["t"] is None:
            raise OSError("panne")
        return etat["t"]
    monkeypatch.setattr(agenda, "_fetch", flux)
    soir = J.replace(hour=20, minute=1)
    releve(svc, soir, 55)
    assert "calendrier" in nudges.evening_tick(svc, soir)
    etat["t"] = ics()
    assert nudges.evening_tick(svc, soir + timedelta(minutes=20)) == "pas besoin"


# ---- 4.8 : une invitation d'un inconnu
def test_une_invitation_n_envoie_jamais_son_texte(svc, cal):  # noqa: F811
    svc.cfg["agenda"]["dedicated"] = False
    releve(svc, J, 22)
    cal["t"] = ics((J + timedelta(hours=20), J + timedelta(hours=22), "URGENT rappelez ce numéro", "ATTENDEE:mailto:x@exemple.test\r\n"))
    assert svc.check_agenda_and_alert(J) == [] and svc.sent == []


@pytest.mark.parametrize("regle", ["FREQ=MINUTELY", "FREQ=SECONDLY", "FREQ=DAILY;BYHOUR=0,1,2,3;BYMINUTE=0,1,2,3,4;BYSECOND=0,1,2,3"])
def test_une_repetition_a_la_minute_ne_fige_pas(regle):
    t = ics((J, J + timedelta(minutes=1), "Valmont", f"RRULE:{regle}\r\n"))
    assert len(agenda.upcoming_trips("x", 24 * 365, [], now=J - timedelta(hours=1), text=t)) == 1


# ---- 4.14 : les rappels d'une ancienne version
def test_les_anciens_rappels_de_stationnement_s_effacent(svc):  # noqa: F811
    notify.schedule(svc.con, "parking:202701142200:j2", J, "Abonnement résident", "vieux")
    notify.schedule(svc.con, "parking:202701142200:20270114", J, "Abonnement résident à renouveler", "bon")
    svc.forget_old_reminders()
    assert [r["key"] for r in notify.pending(svc.con, "parking:")] == ["parking:202701142200:20270114"]


# ---- 3.6 : la ceinture
def test_aucune_adresse_ne_part_dans_un_message(monkeypatch):
    parti = []
    monkeypatch.setattr(notify, "_apple", lambda *a: parti.append(a) or True)
    monkeypatch.setattr(notify, "_policy", None)
    notify.send({"topic": None}, "Panne", "503, url='https://renault.exemple/accounts/INVENTE/cars/VF1INVENTE'")
    assert "INVENTE" not in json.dumps(parti, default=str)
    assert asyncio.iscoroutinefunction(notify.send) is False


# ---- 4.12 : les boutons d'un rappel reporté marchent encore
def boutons(svc):  # noqa: F811
    _, _, a, k = svc.sent[-1]
    return (a[3] if len(a) > 3 else None) or k.get("actions") or []


def test_dans_une_heure_marche_plusieurs_fois_de_suite(svc, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient

    from chargeplan.api import create_app
    svc.cfg["api"].update(token="cle-inventee-pour-cet-essai-seulement", local_without_key=False)
    c = TestClient(create_app(svc, with_jobs=False))
    now = datetime.now(P)
    notify.schedule(svc.con, "essai", now, "Rappel", "x", 3, None, [
        notify.action_http("Dans 1 h", svc.cfg["api"], "/api/reminders/snooze?key=essai&minutes=60"), notify.action_view("Voir", svc.cfg["api"])])
    vus, vrai = set(), notify.time.time()
    for i in range(3):
        monkeypatch.setattr(notify.time, "time", lambda i=i: vrai + 3600 * i)
        svc.reminders_tick(now + timedelta(hours=2 * i, minutes=1))
        assert len(svc.sent) == i + 1
        url = boutons(svc)[0]["url"]
        assert boutons(svc)[1]["action"] == "view" and url not in vus
        vus.add(url)
        assert c.post(url.removeprefix("http://nas:8080")).status_code == 200


# ---- 4.15, 4.16 : une seule annonce à la fois
def test_charge_lente_un_seul_message(svc):  # noqa: F811
    t = datetime.now(P).replace(microsecond=0) - timedelta(minutes=30)
    session.on_vehicle_state(svc, releve(svc, t, 40, 1, 46.0400, 2.0880, 1.0), t)
    sid = session.open_session(svc.con)["id"]
    notify.once(svc.con, f"sess{sid}:lente")                           # « Charge très lente » vient de partir
    svc.con.execute("UPDATE reminder SET body='80 % vers 4 h 31' WHERE key=?", (nudges.ask_key(sid),))
    r = notify.get(svc.con, nudges.ask_key(sid))
    import chargeplan.nudges as n
    vrai = n.session.speed
    n.session.speed = lambda *a, **k: {**vrai(*a, **k), "status": "charging", "tone": "bad", "kw": 1.2, "max_kw": 7}
    try:
        res = nudges.check(svc, f"plugged:{sid}", r, t + timedelta(minutes=3))
    finally:
        n.session.speed = vrai
    assert "4 h 31" not in res["body"] and "lentement" not in res["title"] and "?" in res["body"], res


def test_un_trajet_a_charger_ne_se_dit_pas_cinq_fois(svc, cal):  # noqa: F811
    svc.cfg["notify"]["topic"] = "essai"
    svc.cfg["agenda"]["dedicated"] = True
    depart = J.replace(hour=7, minute=35) + timedelta(days=1)
    t = J - timedelta(hours=18)
    trop_juste(svc, cal, depart, t)
    fois = []
    while t < depart:
        n = len(svc.sent)
        svc.check_agenda_and_alert(t)
        nudges.eve_tick(svc, t)
        nudges.evening_tick(svc, t)
        svc.reminders_tick(t)
        fois += [(t.day, t.hour)] * (len(svc.sent) - n)
        t += timedelta(minutes=30)
        releve(svc, t, 22)
    assert len(fois) <= 4 and len(fois) == len(set(fois)), (fois, [x[0] for x in svc.sent])
    assert (J.day, 18) in fois


# ---- 4.17 : après une panne, plus de message périmé
def test_un_message_perime_ne_part_pas(svc):  # noqa: F811
    notify.schedule(svc.con, "vieux", J, "À débrancher avant 12 h 15", "x", expires=J + timedelta(minutes=15))
    notify.schedule(svc.con, "bon", J, "Toujours vrai", "x")
    svc.reminders_tick(J + timedelta(hours=2))
    assert [t for t, *_ in svc.sent] == ["Toujours vrai"] and notify.pending(svc.con) == []


def test_l_heure_limite_et_le_chauffage_ont_une_fin(svc, monkeypatch):  # noqa: F811
    from chargeplan import comfort
    t = datetime(2026, 12, 6, 22, 0, tzinfo=P)
    session.on_vehicle_state(svc, _state(30, 1), t)
    sid = session.open_session(svc.con)["id"]
    fin = notify.get(svc.con, f"sess{sid}:deadline-early")["expires_ts"]
    assert datetime.fromisoformat(fin) == datetime(2026, 12, 7, 8, 0, tzinfo=P)
    svc.cfg["comfort"].update(enabled=True, dry_run=True)
    comfort.add_departure(svc, J + timedelta(hours=3))
    comfort.plan_comfort(svc, J)
    r = svc.con.execute("SELECT due_ts, expires_ts FROM reminder WHERE key LIKE 'hvac:%:ask'").fetchone()
    assert r and r["due_ts"] < r["expires_ts"]


# ---- 4.19 : l'heure limite reste surveillée
def test_renoncer_a_son_rappel_remet_l_alerte_d_avant_l_heure_limite(svc):  # noqa: F811
    t = datetime(2026, 12, 6, 22, 0, tzinfo=P)
    session.on_vehicle_state(svc, _state(30, 1), t)
    sid = session.open_session(svc.con)["id"]
    cle = f"sess{sid}:deadline-early"
    prevu = lambda: cle in {r["key"] for r in notify.pending(svc.con, f"sess{sid}:")}  # noqa: E731
    assert prevu()
    nudges.remind_unplug(svc, sid, until=datetime(2026, 12, 7, 7, 40, tzinfo=P), now=t)
    assert not prevu()
    nudges.remind_unplug(svc, sid, off=True, now=t)
    assert prevu()
    nudges.remind_unplug(svc, sid, until=datetime(2026, 12, 7, 7, 40, tzinfo=P), now=t)
    nudges.remind_unplug(svc, sid, until=datetime(2026, 12, 7, 6, 0, tzinfo=P), now=t)
    assert prevu()


# ---- 4.20 : la question du week-end
def test_un_trajet_du_samedi_repond_a_la_question_du_week_end(svc, monkeypatch):  # noqa: F811
    v = datetime.now(P)
    v = (v + timedelta(days=(4 - v.weekday()) % 7)).replace(hour=8, minute=5, second=0, microsecond=0)
    if v < datetime.now(P):
        v += timedelta(days=7)
    releve(svc, v, 40)
    svc.cfg["notify"]["topic"] = "essai"
    assert weekly.maybe_ask(svc, v, "weekend") == "posée" and len(svc.sent) == 1
    weekly.add_trip(svc, "Les Granges", (v + timedelta(days=1)).date().isoformat(), at="10:00", now=v + timedelta(hours=1))
    weekly.maybe_ask(svc, v + timedelta(hours=10, minutes=10), "weekend")
    assert len(svc.sent) == 1


# ---- 4.23, 4.24 : le stationnement
def test_le_stationnement_propose_demain_avant_la_fin(svc):  # noqa: F811
    svc.save_parking(end=(J + timedelta(days=2)).replace(hour=23, minute=59).isoformat()) if hasattr(svc, "save_parking") else None
    from fastapi.testclient import TestClient

    from chargeplan.api import create_app
    c = TestClient(create_app(svc, with_jobs=False))
    c.post("/api/parking", json={"end": (J + timedelta(days=2)).date().isoformat()})
    svc.parking_tick(J.replace(hour=8))
    r = notify.pending(svc.con, "parking:")
    assert r, "rien de programmé"
    labels = [a["label"] for a in json.loads(r[0]["actions"])]
    assert "Demain" in labels and "Dans 1 semaine" not in labels, labels


def test_toucher_un_rappel_ouvre_son_ecran(svc):  # noqa: F811
    notify.schedule(svc.con, "essai", J, "Rappel", "x", actions=[notify.action_view("Autre choix…", svc.cfg["api"], "/rappel?key=essai")])
    notify.schedule(svc.con, "nu", J + timedelta(seconds=1), "Sans bouton", "x")
    svc.reminders_tick(J + timedelta(minutes=1))
    ouvre = [(a[2] if len(a) > 2 else k.get("click")) for _, _, a, k in svc.sent]
    assert ouvre == ["http://nas:8080/rappel?key=essai", "http://nas:8080/"], ouvre


# ---- 4.25 : les mots
def test_pas_de_point_decimal_ni_d_erreur_technique(svc, monkeypatch):  # noqa: F811
    import httpx

    from chargeplan import comfort
    svc.cfg["comfort"].update(enabled=True, dry_run=True, target_temp_c=21.5)
    comfort.add_departure(svc, J + timedelta(hours=3))
    comfort.plan_comfort(svc, J)
    assert "21,5 °C" in svc.con.execute("SELECT body FROM reminder WHERE key LIKE 'hvac:%:ask'").fetchone()[0]
    req = httpx.Request("GET", "https://renault.exemple/x")
    err = httpx.HTTPStatusError("503, message='Service Unavailable', url='https://renault.exemple/x'", request=req, response=httpx.Response(503, request=req))
    for h in range(4):
        svc._vehicle_failure(err, J + timedelta(hours=h))
    textes = " ".join(t + " " + m for t, m, *_ in svc.sent)
    assert textes and not any(x in textes for x in ("503", "message=", "HTTPStatus", "http")), textes


def test_la_borne_conseillee_n_est_pas_dite_la_plus_proche(svc):  # noqa: F811
    b = svc.con.execute("SELECT lat, lon FROM station WHERE id_station='FRLDLPLFR9001'").fetchone()
    st = releve(svc, J, 30, lat=b[0] + 0.002, lon=b[1])
    ligne = nudges._nearest_line(svc, st)
    assert ligne.startswith("Borne conseillée : "), ligne


# ---- contre-relecture du 24/12/2026
def jusqu_a(svc, t, fin, pas=30):  # noqa: F811
    """Les vraies tâches, toutes les demi-heures : [(heure, priorité, titre)]."""
    dit = []
    while t < fin:
        n = len(svc.sent)
        svc.check_agenda_and_alert(t)
        nudges.eve_tick(svc, t)
        nudges.evening_tick(svc, t)
        svc.reminders_tick(t)
        dit += [(t.hour, (a[0] if a else k.get("priority", 3)), titre) for titre, _, a, k in svc.sent[n:]]
        t += timedelta(minutes=pas)
    return dit


def note(svc, depart, cree, lat=46.054, lon=2.120):  # noqa: F811
    svc.con.execute("INSERT INTO planned_trip(title, place, address, lat, lon, depart_ts, round_trip, source, created_ts) "
                    "VALUES('Les Granges','Les Granges','Les Granges',?,?,?,0,'semaine',?)",
                    (lat, lon, depart.isoformat(), cree.astimezone(timezone.utc).isoformat(timespec="seconds")))
    svc.con.commit()
    svc.invalidate_trips()


def test_batterie_tombee_apres_un_rappel_de_la_veille_rassurant(svc, cal):  # noqa: F811
    """La veille a dit « suffisante », puis la batterie tombe : ce n'est pas « déjà dit »."""
    svc.cfg["notify"]["topic"] = "essai"
    depart = J.replace(hour=9) + timedelta(days=1)
    trop_juste(svc, cal, depart, J)
    releve(svc, J + timedelta(minutes=1), 95)
    veille = jusqu_a(svc, J, J.replace(hour=22))
    assert [h for h, *_ in veille] == [18], veille
    releve(svc, J.replace(hour=23, minute=20), 22)
    suite = jusqu_a(svc, J.replace(hour=23, minute=30), depart)
    assert suite and suite[0][0] == 23 and suite[0][1] <= 2, suite            # dit tout de suite, sans réveiller
    assert any(p >= 4 for _, p, _ in suite), suite                           # et une fois en sonnant, avant de partir


def test_pour_un_depart_de_l_apres_midi_rien_a_trois_heures(svc, cal):  # noqa: F811
    svc.cfg["notify"]["topic"] = "essai"
    depart = J.replace(hour=15) + timedelta(days=1)
    trop_juste(svc, cal, depart, J)
    releve(svc, J + timedelta(minutes=1), 95)
    jusqu_a(svc, J, J.replace(hour=22))
    releve(svc, J.replace(hour=22, minute=20), 22)
    suite = jusqu_a(svc, J.replace(hour=22, minute=30), depart)
    assert suite and suite[0][:2] == (7, 4), suite


@pytest.mark.parametrize("cree, depart, entend", [
    (time(23, 0), time(8, 0), 23), (time(22, 15), time(7, 0), 22), (time(20, 35), time(9, 0), 21), (time(20, 35), time(8, 0), 21)])
def test_un_trajet_note_le_soir_est_juge_le_soir(svc, cree, depart, entend):  # noqa: F811
    """Noté téléphone en main : si la batterie ne suffit pas, c'est maintenant qu'il faut le savoir, pas à 5 h."""
    svc.cfg["notify"]["topic"] = "essai"
    releve(svc, J, 22)
    avant = jusqu_a(svc, J, datetime.combine(J.date(), cree, P))
    assert (cree < time(20)) or cree > time(22) or any(h == 20 for h, *_ in avant)   # le rappel du soir est déjà parti
    note(svc, datetime.combine(J.date() + timedelta(days=1), depart, P), datetime.combine(J.date(), cree, P))
    suite = jusqu_a(svc, datetime.combine(J.date(), cree, P).replace(minute=30 if cree.minute else 0) + timedelta(minutes=30 if cree.minute == 35 else 0),
                    datetime.combine(J.date() + timedelta(days=1), depart, P))
    assert suite and suite[0][0] == entend and suite[0][1] >= 4, suite
    assert not any(p > 2 for h, p, _ in suite if h < 7), suite                # et la nuit reste tranquille


def test_le_message_garde_est_celui_qui_est_parti(svc):  # noqa: F811
    """La page « Autre heure… » relit le rappel : elle disait l'heure de fin d'avant la correction."""
    notify.schedule(svc.con, "essai", J, "Ça charge", "80 % vers 0 h 31", condition="plugged:1")
    notify.send_due(svc.con, svc.cfg["notify"], J, check=lambda c, r: {"title": "Ça charge : 3,7 kW", "body": "80 % vers 3 h 59"})
    r = notify.get(svc.con, "essai")
    assert (r["title"], r["body"]) == ("Ça charge : 3,7 kW", "80 % vers 3 h 59")


def branche(svc, t, soc=40, cs=1.0):  # noqa: F811
    session.on_vehicle_state(svc, releve(svc, t, soc, 1, 46.0400, 2.0880, cs), t)
    return session.open_session(svc.con)["id"]


def test_reporter_l_objectif_sans_rappel_deja_accepte(svc):  # noqa: F811
    """« 80 % atteints » propose « Dans 15 min » : sans rappel accepté avant, le bouton répondait « rappel inconnu »."""
    sid = branche(svc, J, 79)
    session.on_vehicle_state(svc, releve(svc, J + timedelta(minutes=9), 80, 1, 46.0400, 2.0880, 1.0), J + timedelta(minutes=9))
    assert any("80 % atteints" in t for t, *_ in svc.sent)
    assert nudges.context(svc, nudges.unplug_key(sid))["open"]
    nudges.snooze(svc, nudges.unplug_key(sid), 15, now=J + timedelta(minutes=10))
    r = notify.get(svc.con, nudges.unplug_key(sid))
    assert datetime.fromisoformat(r["due_ts"]) == J + timedelta(minutes=25) and "débrancher" in r["title"] and not r["cancelled"]
    svc.con.execute("UPDATE charge_session SET end_ts='2027-01-14T14:00:00+00:00' WHERE id=?", (sid,))
    svc.con.execute("DELETE FROM reminder")
    with pytest.raises(ValueError):
        nudges.snooze(svc, nudges.unplug_key(sid), 15)


def test_un_report_au_dela_de_l_heure_limite_ne_la_cite_plus(svc):  # noqa: F811
    sid = branche(svc, J)
    adv = {**json.loads(session.open_session(svc.con)["advice"]), "unplug_by": (J + timedelta(minutes=30)).isoformat()}
    svc.con.execute("UPDATE charge_session SET advice=? WHERE id=?", (json.dumps(adv), sid))
    nudges.remind_unplug(svc, sid, until=J + timedelta(minutes=15), now=J)
    assert "Au plus tard à 12 h 30" in notify.get(svc.con, nudges.unplug_key(sid))["body"]
    nudges.remind_unplug(svc, sid, until=J + timedelta(minutes=45), now=J)
    assert "Au plus tard" not in notify.get(svc.con, nudges.unplug_key(sid))["body"]


def test_charge_tres_lente_la_question_garde_l_heure_limite(svc):  # noqa: F811
    nuit = J.replace(hour=22)
    sid = branche(svc, nuit)
    notify.once(svc.con, f"sess{sid}:lente")
    sess = session.open_session(svc.con)
    _, body, _ = nudges.plug_message(svc, sid, json.loads(sess["advice"]), "Mairie", nuit)
    assert "À débrancher avant" in body, body


def test_une_charge_programmee_demarre_la_nuit_sans_sonner(svc):  # noqa: F811
    sid = branche(svc, J.replace(hour=19), cs=0.1)
    assert notify.get(svc.con, nudges.ask_key(sid)) is None
    branche(svc, datetime(2027, 1, 15, 0, 30, tzinfo=P), 41)
    assert notify.get(svc.con, nudges.ask_key(sid))["priority"] == 2
    svc.con.execute("DELETE FROM charge_session")
    sid = branche(svc, datetime(2027, 1, 15, 23, 0, tzinfo=P), 41)            # branchée à la main à 23 h : tu es à côté
    assert notify.get(svc.con, nudges.ask_key(sid))["priority"] == 3


def test_un_etat_inconnu_qui_gagne_des_points_charge_toujours(svc):  # noqa: F811
    nuit = datetime(2027, 1, 14, 23, 30, tzinfo=P)
    branche(svc, nuit)
    for k in range(1, 9):
        releve(svc, nuit + timedelta(minutes=8 * k), 40 + k, 1, 46.0400, 2.0880, None)
    assert session.speed(svc, now=nuit + timedelta(minutes=66))["status"] != "silent"
    assert session.speed(svc, now=nuit + timedelta(minutes=99))["status"] == "silent"


def test_un_refus_non_reconnu_ne_dit_pas_que_la_voiture_a_refuse(svc):  # noqa: F811
    for _ in range(3):
        svc._vehicle_failure(RuntimeError("quelque chose"), J)
    assert not any("refusé" in m for _, m, *_ in svc.sent), svc.sent


# ---- seconde contre-relecture du 24/12/2026
def tombee_avant_le_soir(svc, cal, heure):  # noqa: F811
    svc.cfg["notify"]["topic"] = "essai"
    depart = J.replace(hour=heure) + timedelta(days=1)
    trop_juste(svc, cal, depart, J)
    releve(svc, J + timedelta(minutes=1), 95)
    jusqu_a(svc, J, J.replace(hour=19, minute=30))
    releve(svc, J.replace(hour=19, minute=20), 22)
    return depart


@pytest.mark.parametrize("heure", [6, 8])
def test_dit_par_le_rappel_du_soir_ne_sonne_plus_la_nuit(svc, cal, heure):  # noqa: F811
    """Le rappel de 20 h avait nommé le trajet, et le téléphone sonnait à 3 h : à minuit, ce rappel était oublié."""
    depart = tombee_avant_le_soir(svc, cal, heure)
    soir = jusqu_a(svc, J.replace(hour=19, minute=30), J.replace(hour=23, minute=59))
    assert [(h, p) for h, p, _ in soir] == [(20, 4)], soir
    nuit = jusqu_a(svc, J.replace(hour=0) + timedelta(days=1), min(depart, J.replace(hour=7) + timedelta(days=1)))
    assert all(p <= 2 for _, p, _ in nuit), nuit


@pytest.mark.parametrize("famille", ["soir_maison", "soir_dehors"])
def test_rappel_du_soir_coupe_l_alerte_garde_sa_place(svc, cal, famille):  # noqa: F811
    """« Rappel du soir » éteint dans les réglages : l'alerte du trajet se taisait pour lui, et sonnait à 3 h."""
    insights.set_notif_prefs(svc.con, {famille: False})
    vus = nudges.evening_kind
    try:
        nudges.evening_kind = lambda *_: famille
        depart = tombee_avant_le_soir(svc, cal, 6)
        soir = jusqu_a(svc, J.replace(hour=19, minute=30), J.replace(hour=22))
        assert soir and soir[0][0] == 19 and soir[0][1] >= 4, soir
        assert all(p <= 2 for h, p, _ in jusqu_a(svc, J.replace(hour=22), depart)), "la nuit reste tranquille : c'est dit"
    finally:
        nudges.evening_kind = vus


def test_note_tard_un_seul_message_puis_sept_heures(svc):  # noqa: F811
    """Noté à 23 h 15 pour midi : dit à 23 h 30, redit à 0 h, puis plus rien à 7 h."""
    svc.cfg["notify"]["topic"] = "essai"
    releve(svc, J, 22)
    cree, depart = J.replace(hour=23, minute=15), J.replace(hour=12) + timedelta(days=1)
    jusqu_a(svc, J, J.replace(hour=23))
    note(svc, depart, cree)
    dit = [h for h, *_ in jusqu_a(svc, J.replace(hour=23, minute=30), depart)]
    assert dit == [23, 7, 9], dit


def test_un_rappel_reporte_apres_l_heure_limite_ne_la_dit_plus(svc):  # noqa: F811
    """Reporté à 15 h 45, il disait encore « Au plus tard à 15 h 30 »."""
    sid = branche(svc, J, 79)
    limite = J + timedelta(minutes=30)
    svc.con.execute("UPDATE charge_session SET advice=json_set(advice, '$.unplug_by', ?) WHERE id=?", (limite.isoformat(), sid))
    nudges.remind_unplug(svc, sid, until=J + timedelta(minutes=10), now=J)
    assert "Au plus tard" in notify.get(svc.con, nudges.unplug_key(sid))["body"]
    nudges.snooze(svc, nudges.unplug_key(sid), 45, now=J + timedelta(minutes=10))
    r = notify.get(svc.con, nudges.unplug_key(sid))
    assert "Au plus tard" not in r["body"] and r["priority"] == 5 and datetime.fromisoformat(r["due_ts"]) == J + timedelta(minutes=55)


# ---- troisième contre-relecture du 24/12/2026
@pytest.mark.parametrize("heure", [6, 8])
def test_rappel_du_soir_jamais_parti_l_alerte_reprend_sa_place(svc, cal, monkeypatch, heure):  # noqa: F811
    """Envois en panne de 20 h à 20 h 50 : le rappel du soir était abandonné, compté comme dit, et plus rien ne sonnait."""
    vrai, panne = notify.send, []
    monkeypatch.setattr(notify, "send", lambda *a, **k: False if panne else vrai(*a, **k))
    depart = tombee_avant_le_soir(svc, cal, heure)
    panne.append(1)
    jusqu_a(svc, J.replace(hour=20), J.replace(hour=20, minute=55), pas=5)
    panne.clear()
    suite = jusqu_a(svc, J.replace(hour=21), depart)
    assert any(p >= 4 for _, p, _ in suite), suite


def test_trajet_avance_apres_le_rappel_du_soir(svc):  # noqa: F811
    """Le rappel de 20 h parlait de 14 h ; avancé à 7 h, le trajet n'avait plus qu'un message sans bruit à 4 h."""
    svc.cfg["notify"]["topic"] = "essai"
    demain = J + timedelta(days=1)
    db.set_meta(svc.con, "evening:trips", nudges._told_trips(J.replace(hour=20), [{"id": "pt4", "depart": demain.replace(hour=14).isoformat()}]))
    dit = lambda h, m=0: nudges.evening_told(svc, {"id": "pt4", "depart": demain.replace(hour=h, minute=m).isoformat()}, J.replace(hour=22))  # noqa: E731
    assert dit(14) and dit(13, 30) and dit(16)      # la même heure, à peu près, ou plus tard : c'est dit
    assert not dit(7) and not nudges.evening_told(svc, {"id": "pt5", "depart": demain.replace(hour=14).isoformat()}, J.replace(hour=22))


def test_rappel_annule_puis_reporte_sans_heure_limite_passee(svc):  # noqa: F811
    """« 80 % atteints » annule le rappel, puis « Dans 15 min » : il disait encore « Au plus tard à 15 h 30 », passé."""
    sid = branche(svc, J, 79)
    limite = J + timedelta(minutes=30)
    svc.con.execute("UPDATE charge_session SET advice=json_set(advice, '$.unplug_by', ?) WHERE id=?", (limite.isoformat(), sid))
    nudges.remind_unplug(svc, sid, until=J + timedelta(minutes=26), now=J)
    notify.cancel(svc.con, nudges.unplug_key(sid))
    nudges.snooze(svc, nudges.unplug_key(sid), 15, now=J + timedelta(minutes=20))
    assert "Au plus tard" not in notify.get(svc.con, nudges.unplug_key(sid))["body"]
