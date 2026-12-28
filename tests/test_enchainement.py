"""Les trajets à la suite (23/12/2026) : chacun part de ce que laissent les précédents, jamais du % du moment.

« Je fais l'aller-retour mercredi, ce soir la voiture sera moins remplie : est-ce que ça suffit pour jeudi ? »"""

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from chargeplan import agenda, chain, insights, nudges
from chargeplan.geo import Route
from chargeplan.vehicle import VehicleState, store_state

from .test_v2 import svc  # noqa: F401  (fixture réutilisée)

P = ZoneInfo("Europe/Paris")
NOW = datetime(2027, 1, 13, 7, 0, tzinfo=P)
HOME, VALMONT, GRANGES = (46.611, 1.695), (46.40, 1.90), (46.054, 2.120)
KM = {frozenset((HOME, VALMONT)): 30, frozenset((HOME, GRANGES)): 140, frozenset((VALMONT, GRANGES)): 125}


@pytest.fixture
def s(svc, monkeypatch):  # noqa: F811
    svc.cfg["home"].update(lat=HOME[0], lon=HOME[1])
    svc.temp_fn = lambda lat, lon, when: 5.0
    svc.route_fn = lambda o, d: Route(float(KM.get(frozenset((o, d)), 0)), KM.get(frozenset((o, d)), 0) * 0.7, [o, d], 0.6)
    svc.geocode_fn = lambda q: ((*VALMONT, q) if "Valmont" in q else (*GRANGES, q) if "Granges" in q else
                                tuple(map(float, q.split(","))) + (q,) if q[0].isdigit() else None)
    monkeypatch.setattr(insights, "daily_rate", lambda con, now, **_: {"pct_day": 3.0, "days": 16, "charges": 0, "ordinary": True})
    return svc


def _car(s, soc, at=HOME, when=NOW, plug=0, cs=0.4):
    ts = when.astimezone(timezone.utc).isoformat(timespec="seconds")
    store_state(s.con, VehicleState(ts=ts, data_ts=ts, soc=soc, plug=plug, charge_state=cs, lat=at[0], lon=at[1]))


def _note(s, title, at, dep, rt):
    s.con.execute("INSERT INTO planned_trip(title, place, address, lat, lon, depart_ts, round_trip, created_ts) VALUES(?,?,?,?,?,?,?,?)",
                  (title, title, title, *at, dep.isoformat(), int(rt), (NOW - timedelta(days=2)).isoformat()))


def _agenda(s, monkeypatch, *events):
    """(titre, lieu, début, fin, invitation) dans le calendrier de la voiture."""
    s.cfg["agenda"].update(ical_url="http://agenda.test/x.ics", dedicated=True)
    def z(d):
        return d.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    flux = "BEGIN:VCALENDAR\nVERSION:2.0\n" + "".join(
        f"BEGIN:VEVENT\nUID:e{i}\nDTSTART:{z(a)}\nDTEND:{z(b)}\nSUMMARY:{t}\nLOCATION:{w}\n{x}END:VEVENT\n"
        for i, (t, w, a, b, x) in enumerate(events)) + "END:VCALENDAR"
    monkeypatch.setattr(agenda, "_fetch", lambda url, max_age_s=300: flux)


JEUDI = (NOW + timedelta(days=1)).replace(hour=9)
SEJOUR = ("Séjour Granges", "Les Granges", JEUDI, JEUDI + timedelta(days=3, hours=8), "")


def test_l_aller_retour_de_la_veille_est_retire(s):
    _car(s, 100)
    _note(s, "Valmont", VALMONT, NOW.replace(hour=11), True)
    _note(s, "Les Granges", GRANGES, JEUDI, False)
    a, b = s.upcoming_trip_list(72, now=NOW)
    used = a["plan"].energy.soc_used_pct
    assert used > 10
    assert a["plan"].headline.startswith("Batterie suffisante : tu as 100 %")
    # 100 % moins l'aller-retour ; le jour du trajet ne compte qu'une fois dans le rythme, et la nuit n'use rien
    assert b["soc_before"] == pytest.approx(100 - used - 3 * (2 / 15), abs=0.3)
    assert f"tu partiras avec environ {b['soc_before']:.0f} % (après Valmont)" in b["plan"].headline
    assert b["soc_after"] == pytest.approx(b["soc_before"] - b["plan"].energy.soc_used_pct, abs=0.2)


def test_le_verdict_change_quand_le_trajet_d_avant_prend_trop(s):
    """62 % suffisent pour jeudi pris seul, plus une fois l'aller-retour de mercredi fait."""
    _car(s, 62)
    _note(s, "Les Granges", GRANGES, JEUDI, False)
    seul = s.upcoming_trip_list(72, now=NOW)[0]
    assert seul["plan"].verdict == "ok"
    _note(s, "Valmont", VALMONT, NOW.replace(hour=11), True)
    apres = s.upcoming_trip_list(72, now=NOW)[1]
    assert apres["plan"].verdict in ("stop", "charge_before") and "après Valmont" in apres["plan"].headline
    b = insights.brief(s, NOW)
    assert b["title"].startswith("Recharge avant Les Granges, demain")


def test_la_courbe_dit_le_meme_chiffre_que_la_ligne(s):
    _car(s, 90)
    _note(s, "Valmont", VALMONT, NOW.replace(hour=11), True)
    _note(s, "Les Granges", GRANGES, JEUDI, False)
    lignes = [t["soc_before"] for t in s.upcoming_trip_list(24 * 7, now=NOW)]
    assert [t["soc_before"] for t in insights.forecast(s, NOW)["trips"]] == lignes


def test_retour_de_sejour_recharge_sur_place(s, monkeypatch):
    _car(s, 100)
    _agenda(s, monkeypatch, ("Valmont", "Valmont", NOW.replace(hour=11), NOW.replace(hour=12), ""), SEJOUR)
    aller, retour = [t for t in s.upcoming_trip_list(24 * 7, now=NOW) if t.get("leg")]
    assert aller["plan"].verdict == "ok"
    assert retour["soc_before"] < aller["soc_after"]                       # les jours sur place comptent aussi
    assert retour["plan"].verdict == "charge_before"
    assert "prévois une recharge sur place" in retour["plan"].headline
    fc = insights.forecast(s, NOW)
    assert fc["charge_by"]["reason"].startswith("pour rentrer de Séjour Granges")
    assert insights.brief(s, NOW)["title"] == "Recharge sur place avant de rentrer, dimanche."


def test_apres_une_recharge_a_faire_on_n_invente_pas(s):
    """Il faudra recharger avant le premier : jusqu'où ? Le suivant dit ce qu'il faut, sans % prévu."""
    _car(s, 30)
    _note(s, "Les Granges", GRANGES, NOW.replace(hour=11), True)
    _note(s, "Valmont", VALMONT, JEUDI, True)
    a, b = s.upcoming_trip_list(72, now=NOW)
    assert a["plan"].verdict in ("stop", "charge_before", "arret") and "soc_after" not in a
    assert "soc_before" not in b and b["plan"].verdict == "prevoir" and "te faudra" in b["plan"].headline


def test_garee_dehors_elle_rentre_d_abord(s):
    _car(s, 80, at=VALMONT)
    _note(s, "Les Granges", GRANGES, JEUDI, False)
    t = s.upcoming_trip_list(72, now=NOW)[0]
    assert t["distance_km"] == 140                       # depuis la maison, pas depuis Valmont
    assert t["back_used"] > 5 and t["soc_before"] < 80 - t["back_used"] + 3
    assert "retour à la maison compris" in t["plan"].headline
    pts = insights.forecast(s, NOW)["points"]
    assert any(p["kind"] == "back" for p in pts)


def test_en_sejour_elle_ne_rentre_pas_le_soir(s, monkeypatch):
    """Déjà sur place : la balade de demain part de là, et le retour aussi."""
    _car(s, 70, at=GRANGES)
    _agenda(s, monkeypatch, ("Séjour Granges", "Les Granges", NOW - timedelta(days=1), NOW + timedelta(days=3), ""))
    _note(s, "Valmont", VALMONT, JEUDI, True)
    a, retour = s.upcoming_trip_list(24 * 7, now=NOW)
    assert a["distance_km"] == 125 and "back_used" not in a
    assert retour["leg"] == "retour" and retour["distance_km"] == 140


def test_une_invitation_ne_vide_pas_la_batterie(s, monkeypatch):
    _car(s, 100)
    _agenda(s, monkeypatch, ("Réunion", "Valmont", NOW.replace(hour=11), NOW.replace(hour=12), "ATTENDEE:mailto:x@y.test\n"))
    s.cfg["agenda"]["dedicated"] = False
    _note(s, "Les Granges", GRANGES, JEUDI, False)
    t = next(x for x in s.upcoming_trip_list(72, now=NOW) if x["title"] == "Les Granges")
    assert t["counted"] == [] and t["soc_before"] > 96


def test_aller_simple_puis_retour_note(s):
    """Deux allers simples : le second est le retour, il part de là-bas et n'est pas compté deux fois."""
    _car(s, 100)
    _note(s, "Valmont", VALMONT, NOW.replace(hour=11), False)
    _note(s, "Maison", HOME, NOW.replace(hour=18), False)
    a, b = s.upcoming_trip_list(72, now=NOW)
    assert b["distance_km"] == 30 and b["soc_before"] == pytest.approx(a["soc_after"], abs=4)


def test_parti_mais_la_voiture_n_a_encore_rien_dit(s):
    _car(s, 100, when=NOW)
    _note(s, "Valmont", VALMONT, NOW.replace(hour=11), True)
    _note(s, "Les Granges", GRANGES, JEUDI, False)
    t = s.upcoming_trip_list(72, now=NOW.replace(hour=11, minute=30))[0]
    assert t["title"] == "Les Granges" and t["soc_before"] < 92 and t["counted"] == ["Valmont"]


@pytest.mark.parametrize("title,moved,note", [
    ("Valmont", 0, "DESCRIPTION:Trajet ajouté depuis Électron libre (n° 1)\n"),       # la copie posée par l'appli
    ("Valmont", 0, ""),                                                              # recopié à la main, même nom, même heure
    ("Chez Paul", 27, "DESCRIPTION:Trajet ajouté depuis Électron libre (n° 1)\n"),   # la copie déplacée au lendemain, renommée
])
def test_parti_un_trajet_note_et_dans_le_calendrier_ne_compte_qu_une_fois(s, monkeypatch, title, moved, note):
    """11 h 01, départ à 11 h, la voiture n'a encore rien dit : le trajet noté et sa copie du calendrier sont le même."""
    dep = NOW.replace(hour=11)
    _car(s, 99, when=NOW.replace(hour=10, minute=50))
    _note(s, "Valmont", VALMONT, dep, True)
    at = dep + timedelta(hours=moved)
    _agenda(s, monkeypatch, (title, "Valmont", at, at + timedelta(hours=3), note),
            ("Séjour Granges", "Les Granges", JEUDI + timedelta(hours=8), JEUDI + timedelta(days=3), ""))
    trips = s.upcoming_trip_list(72, now=dep + timedelta(minutes=1))
    stay = next(t for t in trips if t.get("leg") == "aller")
    assert (trips[0]["title"], trips[0]["counted"]) == (title, [])
    assert stay["counted"] == [title]


def test_sur_place_il_ne_reste_que_le_retour(s, monkeypatch):
    _agenda(s, monkeypatch, ("Valmont", "Valmont", NOW.replace(hour=11), NOW.replace(hour=17), ""))
    _car(s, 92, at=VALMONT, when=NOW.replace(hour=12))
    t = s.upcoming_trip_list(72, now=NOW.replace(hour=14))[0]
    assert t["plan"].headline.startswith("Pour rentrer (30 km) : batterie suffisante")
    assert t["distance_km"] == 30 and 80 < t["soc_after"] < 90


def test_le_besoin_additionne_ce_qui_se_fait_sans_recharger(s):
    _car(s, 40)
    _note(s, "Valmont", VALMONT, NOW.replace(hour=11), True)
    _note(s, "Les Granges", GRANGES, JEUDI, False)
    a, b = s.upcoming_trip_list(36, now=NOW)
    s.upcoming_trip_list = lambda hours, **_: [a, b]
    n = s.trip_need(36)
    assert n.soc == pytest.approx(b["soc_needed"] + a["plan"].energy.soc_used_pct)
    assert n.by == datetime.fromisoformat(a["depart"]) and n.why == "Les Granges (140 km), après Valmont"


def test_en_charge_le_compte_part_de_la_fin_de_charge(s):
    _car(s, 50, plug=1, cs=1.0)
    fin = NOW + timedelta(hours=3)
    s.con.execute("INSERT INTO charge_session(start_ts, start_soc, last_soc, advice) VALUES(?,?,?,?)",
                  (NOW.isoformat(), 50, 50, json.dumps({"target_soc": 80, "eta_target": fin.isoformat()})))
    _note(s, "Valmont", VALMONT, NOW.replace(hour=11), True)
    _note(s, "Les Granges", GRANGES, JEUDI, False)
    a, b = s.upcoming_trip_list(72, now=NOW)
    assert a["soc_before"] == pytest.approx(80, abs=0.5)
    assert b["soc_before"] == pytest.approx(80 - a["plan"].energy.soc_used_pct, abs=1.5)
    # partie avant la fin de la charge : ce qu'elle aura à ce moment-là, et la courbe le montre
    s.con.execute("DELETE FROM planned_trip")
    _note(s, "Valmont", VALMONT, NOW + timedelta(hours=1), True)
    t = s.upcoming_trip_list(72, now=NOW)[0]
    assert t["soc_before"] == pytest.approx(60, abs=0.5)
    fc = insights.forecast(s, NOW)
    assert fc["trips"][0]["soc_before"] == t["soc_before"]


def test_le_rappel_de_la_veille_dit_ce_qui_restera(s):
    _car(s, 100)
    _note(s, "Valmont", VALMONT, NOW.replace(hour=11), True)
    _note(s, "Les Granges", GRANGES, JEUDI, False)
    t = s.upcoming_trip_list(72, now=NOW)[1]
    body = nudges.eve_message(s, t)[1]
    assert f"Tu partiras avec environ {t['soc_before']:.0f} % (après Valmont)" in body and "100 %" not in body


def test_une_liste_vide_ne_casse_rien(s):
    assert chain.need(s, []) is None and s.trip_need(36) is None


def test_une_invitation_en_cours_ne_fait_pas_croire_a_un_sejour(s, monkeypatch):
    """Un inconnu envoie un événement déjà commencé : la voiture, chez des amis, rentre quand même à la maison ce soir."""
    s.cfg["agenda"]["dedicated"] = False
    _car(s, 60, at=VALMONT)
    _note(s, "Granges", GRANGES, JEUDI, False)
    seul = next(t for t in s.upcoming_trip_list(72, now=NOW) if t["title"] == "Granges")
    _agenda(s, monkeypatch, ("Séminaire", "Les Granges", NOW - timedelta(days=1), NOW + timedelta(days=2),
                             "ATTENDEE;CN=x:mailto:x@exemple.fr\n"))
    s.cfg["agenda"]["dedicated"] = False
    avec = next(t for t in s.upcoming_trip_list(72, now=NOW) if t["title"] == "Granges")
    assert seul["soc_before"] is not None and avec["soc_before"] == seul["soc_before"] and avec["counted"] == seul["counted"]


@pytest.mark.parametrize("before, shown", [(31.46, 32), (31.44, 31), (32.5, 33), (31.0, 31)])
def test_la_phrase_dit_le_meme_nombre_que_la_carte(before, shown):
    """Vu le 23/12/2026 : « Départ 32 % » sur la carte, « environ 31 % » dans la phrase. Les applis arrondissent `soc_before`,
    donné à une décimale, et la moitié va vers le haut."""
    assert chain.whole(before) == shown


def test_garee_la_nuit_elle_ne_perd_rien(s):
    """« Je vais perdre 2 pendant la nuit ? » Non : 16 nuits relevées, pas un point de perdu."""
    soir = NOW.replace(hour=22)
    _car(s, 85, when=soir)
    _note(s, "Les Granges", GRANGES, JEUDI, False)
    t = s.upcoming_trip_list(72, now=soir)[0]
    assert t["soc_before"] == pytest.approx(85 - 3 * 2 / 15, abs=0.1)   # de 7 h à 9 h, le lendemain
    fc = insights.forecast(s, soir)
    assert fc["points"][1]["kind"] == "day" and fc["points"][1]["soc"] == 85
    assert fc["trips"][0]["soc_before"] == t["soc_before"]


def test_une_journee_entiere_use_le_rythme_du_jour():
    a = NOW.replace(hour=22, minute=30)
    assert insights.ordinary_days(a, a + timedelta(hours=8), P) == 0
    assert insights.ordinary_days(a, a + timedelta(days=1), P) == pytest.approx(1)
    assert insights.ordinary_days(NOW, NOW + timedelta(days=2, hours=7.5), P) == pytest.approx(2.5)
    # et dans l'autre sens : quand aura-t-elle usé tant de jours ?
    assert insights.after_ordinary_days(a, 0.5, P) == (NOW + timedelta(days=1)).replace(hour=14, minute=30)
    assert insights.after_ordinary_days(NOW, 2.5, P) == NOW + timedelta(days=2, hours=7.5)


def test_la_phrase_dit_ce_qui_restera_a_l_arrivee(s):
    """« 83 - 60 = 38 ? » : 60 comptait 15 % de marge. On dit le % au départ et celui à l'arrivée, qui se comprennent seuls."""
    _car(s, 85)
    _note(s, "Les Granges", GRANGES, JEUDI, False)
    _note(s, "Valmont", VALMONT, NOW.replace(hour=11), True)
    ar, aller = s.upcoming_trip_list(72, now=NOW)
    assert ar["plan"].headline == f"Batterie suffisante : tu as 85 %, il t'en restera environ {chain.whole(ar['soc_after'])} % au retour."
    assert aller["plan"].headline.endswith(f"tu arriveras avec environ {chain.whole(aller['soc_after'])} %.")
