"""Ce que le serveur pousse vers les iPhone reliés après chaque relevé (10/12/2026).

- la pastille de l'icône : le % arrondi, seulement s'il a changé, et seulement pour qui l'a allumée ;
- les widgets (iOS 26) : « contenu changé », iOS relit alors le résumé ;
- un réveil discret de l'appli (dès que l'état change, sinon au plus tous les quarts d'heure) : elle relève, passe la
  voiture à la montre et remet d'aplomb l'activité en direct si une diffusion s'est perdue ;
- les activités en direct : la charge (borne, %, objectif, heure limite) et le trajet (la ligne utile de
  `drive.live`), démarrées par le serveur quand l'iPhone l'a permis, tenues à jour, puis closes ;
- les messages (22/12/2026, `alert`) : rappels et alertes affichés par l'appli elle-même, avec leurs boutons. Dès
  qu'un iPhone les accepte, ntfy se tait ; il ne sert plus que de repli (Android, ou serveur sans clé d'Apple).

Chaque appareil dit ce qu'il veut (`prefs`) : rien n'est imposé. Les jetons viennent des applis (`/api/v1/push`)
et meurent avec l'appareil (retiré dans Plus, ou jeton refusé par Apple).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit

from . import apns, db, net
from .vehicle import latest_state

log = logging.getLogger(__name__)

PREFS = {"badge": False, "live_charge": True, "live_trip": True,
         "evening_alarm": False,   # sonner comme un réveil quand il faut aller la charger (23/12/2026)
         "other_cars": True,   # à plusieurs voitures : recevoir aussi les messages de celles que cet iPhone ne suit pas
         "alerts": False}   # l'appli le demande quand iOS lui permet d'afficher (une version plus ancienne ne dit rien)
# Les jeux de boutons, connus d'avance de l'appli (iOS n'en accepte pas d'autres) : à garder identiques à `Alerts` dans
# ios/App/Push.swift. Le premier bouton du branchement change d'heure à chaque fois : sur l'iPhone, l'heure est dans le texte.
CATEGORIES = {
    "soir": ("Dans 1 h", "Autre heure…", "Pas ce soir"),
    "branchement": ("Oui", "Autre heure…", "Non merci"),
    "debrancher": ("Dans 15 min", "Autre heure…", "C'est fait"),
    "semaine": ("Répondre", "Rien de prévu", "Dans 3 h"),
    "stationnement": ("C'est payé…", "Dans 1 semaine", "Autre choix…"),
    "clim": ("Pas cette fois", "Lancer maintenant"),
    "clim_marche": ("Arrêter",),
    "bilan": ("Voir le bilan",),
    "essai": ("Tester le bouton", "Ouvrir la carte"),
}
KINDS = ("device", "widgets", "start:charge", "start:trip", "activity:charge", "activity:trip")
BG_EVERY_S = 15 * 60


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


BUNDLE_RE = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
CHANNEL_RETRY_S = 6 * 3600
MAX_CHANNELS = 12   # trajet et charge, par appli et environnement : bien assez pour un foyer


def valid_bundle(bundle: str | None) -> bool:
    """Un identifiant d'appli ne contient que lettres, chiffres, tirets et points : il entre dans une adresse d'Apple
    (revue de sécurité du 10/12/2026)."""
    return bool(bundle) and len(bundle) <= 120 and bool(BUNDLE_RE.match(bundle))


def rotate_channels(con) -> None:
    """Un appareil retiré ne doit plus rien recevoir : les canaux partagés changent (les activités en cours des autres
    appareils s'arrêtent de suivre, les suivantes prennent le nouveau canal)."""
    con.execute("DELETE FROM meta WHERE key LIKE 'push:channel:%' OR key LIKE 'push:bc:%'")
    con.commit()


def _clean_token(t: str | None) -> str | None:
    if not t:
        return None
    t = t.strip().lower()
    if not (16 <= len(t) <= 400) or any(c not in "0123456789abcdef" for c in t):
        raise ValueError("jeton APNs illisible (hexadécimal attendu)")
    return t


# ---------------------------------------------------------------- registre
def register(con, device_id: int, bundle: str, env: str, device_token: str | None = None,
             widgets_token: str | None = None, start_tokens: dict | None = None, prefs: dict | None = None,
             car_id: int = 1) -> dict:
    """Ce qu'une appli envoie à chaque lancement : ses jetons, ses envies et la voiture qu'elle suit (widgets, activité en
    direct, pastille). Un champ absent ne change rien."""
    if env not in ("sandbox", "production"):
        raise ValueError("env : sandbox ou production")
    if not valid_bundle(bundle):
        raise ValueError("identifiant d'appli illisible")
    tokens = {"device": device_token, "widgets": widgets_token}
    for k, v in (start_tokens or {}).items():
        if k in ("charge", "trip"):
            tokens[f"start:{k}"] = v
    tokens = {k: _clean_token(v) for k, v in tokens.items()}   # tout vérifier avant d'écrire quoi que ce soit
    row = con.execute("SELECT prefs FROM push_device WHERE device_id=?", (device_id,)).fetchone()
    merged = {**PREFS, **(json.loads(row["prefs"]) if row and row["prefs"] else {})}
    for k, v in (prefs or {}).items():
        if k in PREFS and isinstance(v, bool):
            merged[k] = v
    con.execute("INSERT INTO push_device(device_id, bundle, env, prefs, updated_ts, car_id) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(device_id) DO UPDATE SET bundle=excluded.bundle, env=excluded.env, prefs=excluded.prefs, "
                "updated_ts=excluded.updated_ts, car_id=excluded.car_id",
                (device_id, bundle, env, json.dumps(merged), _now(), car_id))
    if tokens["device"]:   # la clé oubliée puis l'iPhone relié : c'est le même, sous un autre numéro ; l'ancien ne reçoit plus rien
        for old in [r["device_id"] for r in con.execute("SELECT device_id FROM push_token WHERE kind='device' AND token=? AND device_id<>?",
                                                        (tokens["device"], device_id))]:
            con.execute("DELETE FROM push_token WHERE device_id=?", (old,))
            con.execute("DELETE FROM push_device WHERE device_id=?", (old,))
    for kind, tok in tokens.items():
        if tok:
            _put(con, device_id, kind, tok)
    con.commit()
    return merged


def _put(con, device_id: int, kind: str, token: str, ref: str | None = None) -> None:
    con.execute("INSERT INTO push_token(device_id, kind, token, ref, updated_ts) VALUES(?,?,?,?,?) "
                "ON CONFLICT(device_id, kind) DO UPDATE SET token=excluded.token, ref=excluded.ref, "
                "updated_ts=excluded.updated_ts", (device_id, kind, token, ref, _now()))


def activity(con, device_id: int, kind: str, activity_id: str | None, token: str | None) -> None:
    """Le jeton d'une activité en cours (pour la tenir à jour), ou rien quand elle s'est terminée sur l'iPhone."""
    if kind not in ("charge", "trip"):
        raise ValueError("activité : charge ou trip")
    tok = _clean_token(token)
    if tok:
        _put(con, device_id, f"activity:{kind}", tok, (activity_id or "")[:80])
    else:
        con.execute("DELETE FROM push_token WHERE device_id=? AND kind=?", (device_id, f"activity:{kind}"))
    con.commit()


def note_diag(con, device_id: int, enabled: bool | None, counts: dict | None) -> None:
    """Ce que l'iPhone dit de ses activités à chaque réveil (permises par iOS, ouvertes) : pour `doctor --trajet`."""
    db.set_meta(con, f"push:diag:{device_id}", json.dumps({"ts": _now(), "permises": enabled, "ouvertes": counts or {}}))


def note_lost(con, device_id: int, install: str | None, enabled: bool | None, counts: dict | None) -> None:
    """Une activité disparue sans que personne ne l'ait voulu se rouvre au prochain passage : l'appli vient d'être mise à
    jour (iOS ferme alors ses activités), ou iOS l'a retirée au bout de 8 h, en pleine charge de nuit (22/12/2026).
    Balayée à la main, elle ne revient pas ; déjà rouverte par l'appli, le serveur n'en ouvre pas une seconde.
    Une ouverture que l'iPhone n'a jamais vue arriver se refait une fois (Apple l'accepte sans garantir qu'elle arrive)."""
    key = f"push:install:{device_id}"
    fresh = bool(install) and db.get_meta(con, key) != install
    if fresh:
        db.set_meta(con, key, install)
    if not enabled or counts is None:
        return
    for kind in ("charge", "trip"):
        ref, seen = db.get_meta(con, f"push:started:{device_id}:{kind}"), f"push:seen:{device_id}:{kind}"
        if counts.get(kind):
            db.set_meta(con, f"push:reopen:{device_id}:{kind}", "")
            db.set_meta(con, seen, ref or "")
            continue
        at = db.get_meta(con, f"push:started_ts:{device_id}:{kind}")
        age = datetime.now(timezone.utc) - datetime.fromisoformat(at) if at else timedelta(0)
        lost = bool(ref) and age >= LOST_AFTER and db.get_meta(con, seen) != ref
        if lost:
            db.set_meta(con, seen, ref)   # un seul nouvel essai par charge ou trajet
        if fresh or lost or age >= timedelta(hours=8):
            db.set_meta(con, f"push:reopen:{device_id}:{kind}", "1")
            con.execute("DELETE FROM push_token WHERE device_id=? AND kind=?", (device_id, f"activity:{kind}"))
            con.commit()


def diag(con, device_id: int) -> dict | None:
    raw = db.get_meta(con, f"push:diag:{device_id}")
    return json.loads(raw) if raw else None


def forget(con, device_id: int) -> None:
    con.execute("DELETE FROM push_token WHERE device_id=?", (device_id,))
    con.execute("DELETE FROM push_device WHERE device_id=?", (device_id,))
    con.commit()
    rotate_channels(con)


def devices(con, car_id: int | None = None) -> list[dict]:
    """Les appareils enregistrés ; avec `car_id`, ceux qui suivent cette voiture."""
    out = []
    for r in con.execute("SELECT * FROM push_device"):
        if car_id is not None and (r["car_id"] or 1) != car_id:
            continue
        toks = {t["kind"]: dict(t) for t in con.execute("SELECT * FROM push_token WHERE device_id=?", (r["device_id"],))}
        out.append({"device_id": r["device_id"], "car_id": r["car_id"] or 1, "bundle": r["bundle"], "env": r["env"],
                    "prefs": {**PREFS, **json.loads(r["prefs"] or "{}")}, "tokens": toks})
    return out


def sender(svc):
    """L'expéditeur, créé une fois. Tant que la clé n'est pas posée sur le serveur : None, et on regarde de nouveau
    toutes les 5 min (la clé posée prend effet sans redémarrer). Le même pour toutes les voitures."""
    svc = getattr(svc, "root", svc)
    cached = getattr(svc, "_apns", None)
    if cached is not None and not isinstance(cached, tuple):
        return cached
    if isinstance(cached, tuple) and time.monotonic() - cached[0] < 300:
        return None
    a = apns.from_config(svc.cfg)
    svc._apns = a if a is not None else (time.monotonic(),)
    return a


def status(svc) -> dict:
    devs = devices(svc.con)
    s = sender(svc)
    return {"ready": s is not None, "envs": s.envs if s else [], "devices": len(devs),
            "last_error": db.get_meta(svc.con, "push:last_error"), "last_ok": db.get_meta(svc.con, "push:last_ok")}


# ---------------------------------------------------------------- ce qu'on montre
LOST_AFTER = timedelta(minutes=3)   # une ouverture que l'iPhone ne montre toujours pas au bout de ce temps est perdue
HEARTBEAT_S = 12 * 60   # une charge confirmée se redit à l'iPhone : sans nouvelle, l'activité cesse de dire « en charge »


def charge_view(svc, st, now=None) -> tuple[str, dict, dict] | None:
    """(référence de la session, état, attributs) de la charge en cours, au format de ChargeAttributes (Swift)."""
    from . import session
    sess = session.current(svc, now)
    if not sess or not (st.plugged or st.charging):
        return None
    a = sess.get("advice") or {}

    def unix(iso):
        if not iso:
            return None
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()

    v = session.speed(svc, sess, st, now)
    status = v["status"] or ("charging" if st.charging else "plugged")   # état inconnu : branchée, rien de plus
    on = status == "charging"   # sans courant, aucune heure d'arrivée à annoncer
    kw = v["kw"] or v["max_kw"]
    short = "0 kW" if v["tone"] == "bad" and not on else \
        f"{'' if v['kw'] else '< '}{session._fr(kw)} kW" if on and kw else None   # la Dynamic Island n'a la place que pour ça
    state = {"soc": float(st.soc or 0), "target": a.get("target_soc"),
             "etaTarget": apns.apple_date(unix(a.get("eta_target"))) if on else None,
             "unplugBy": apns.apple_date(unix(a.get("unplug_by"))), "powerKW": v["kw"], "status": status,
             "speed": short, "tone": v["tone"], "startSOC": sess.get("start_soc"),
             "since": apns.apple_date(unix(sess.get("charge_start_ts"))), "seen": apns.apple_date(unix(v.get("seen")))}
    attrs = {"station": sess.get("station_name") or "Borne", "dc": bool(sess.get("dc"))}
    return f"s{sess['id']}", state, attrs


def trip_view(svc, now=None) -> tuple[str, dict, dict] | None:
    """La même chose pour un trajet, au format de TripAttributes (Swift)."""
    from . import api_v1, drive
    live = drive.live(svc, now)
    if not live:
        return None
    eta, st = live.get("eta"), latest_state(svc.con)
    seen = (st.data_ts or st.ts) if st else None
    state = {"soc": live["soc"], "rangeKM": live.get("range_km"), "line": live.get("line") or "",
             "sub": live.get("sub"), "tone": live.get("tone") or "ok", "arriveSOC": live.get("arrive_soc"),
             "eta": apns.apple_date(datetime.fromisoformat(eta).timestamp()) if eta else None,
             "updated": apns.apple_date(time.time()),   # l'envoi ; `measured` : ce que dit la voiture, parfois 20 min plus tôt
             "measured": apns.apple_date(datetime.fromisoformat(seen.replace("Z", "+00:00")).timestamp()) if seen else None}
    try:
        name = api_v1.car_name(svc)
    except Exception:  # noqa: BLE001
        name = "Ma voiture"
    attrs = {"name": name, "startSOC": live.get("start_soc") or live["soc"]}
    return f"t{live.get('since')}", state, attrs


# ---------------------------------------------------------------- les envois
def _digest(x) -> str:
    return hashlib.sha1(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:16]


async def ensure_channel(svc, keys, client, env: str, bundle: str, kind: str) -> str | None:
    """Le canal de diffusion d'un type d'activité (trajet, charge) pour une appli et un environnement : créé une fois,
    gardé ensuite (Apple en permet 10 000 par environnement). None si Apple refuse (on se rabat sur les jetons)."""
    key = f"push:channel:{env}:{bundle}:{kind}"
    cid = db.get_meta(svc.con, key)
    if cid:
        return cid
    if time.time() - float(db.get_meta(svc.con, "push:channel_try") or 0) < CHANNEL_RETRY_S:
        return None   # refusé il y a peu, ou port d'Apple injoignable d'ici (mesuré sur un serveur) : on n'attend pas à chaque fois
    n = svc.con.execute("SELECT COUNT(*) FROM meta WHERE key LIKE 'push:channel:%' AND value != ''").fetchone()[0]
    if not valid_bundle(bundle) or env not in ("sandbox", "production") or n >= MAX_CHANNELS:
        return None
    code, cid, reason = await apns.create_channel(keys, client, env, bundle)
    if code in (200, 201) and cid:
        db.set_meta(svc.con, key, cid)
        log.info("APNs : canal %s créé (%s)", kind, env)
        return cid
    db.set_meta(svc.con, "push:channel_try", str(time.time()))
    db.set_meta(svc.con, "push:last_error", f"{_now()} canal {kind} {code} {reason}")
    log.warning("APNs : canal %s refusé : %s %s", kind, code, reason)
    return None


def channels(con, env: str, bundle: str) -> dict[str, str]:
    out = {}
    for kind in ("trip", "charge"):
        cid = db.get_meta(con, f"push:channel:{env}:{bundle}:{kind}")
        if cid:
            out[kind] = cid
    return out


async def after_state(svc, st, now: datetime | None = None) -> dict:
    """Après un relevé enregistré : ce qui a changé part vers les iPhone qui le veulent.

    Les activités en direct passent par un canal de diffusion (10/12/2026) : le serveur ouvre l'activité sur chaque
    iPhone abonnée au canal, puis la met à jour et la ferme par le canal, sans attendre de jeton de l'iPhone (iOS ne
    le donnait pas toujours après une ouverture par le serveur, mesuré le 10/12)."""
    if st is None or st.soc is None:
        return {"skipped": "pas de %"}
    s = sender(svc)
    devs = devices(svc.con, svc.car_id)
    if s is None or not devs:
        return {"skipped": "pas de clé APNs" if s is None else "aucun appareil"}
    con = svc.con
    now_s = time.time()
    soc = int(round(float(st.soc)))
    soc_changed = db.get_meta(con, "push:soc") != str(soc)
    bg_due = now_s - float(db.get_meta(con, "push:bg_ts", "0") or 0) >= BG_EVERY_S
    views = {"charge": charge_view(svc, st, now), "trip": trip_view(svc, now)}
    # l'état (branchée, en charge, sans courant, débranchée, en route) : quand il change, l'iPhone doit le savoir tout de
    # suite, même au même % (22/12/2026 : débranchée et rebranchée en 5 min, l'écran gardait la charge d'avant)
    phase = "|".join(f"{views[k][0]}:{views[k][1].get('status') or ''}" if views[k] else "" for k in ("charge", "trip"))
    phase_changed = (db.get_meta(con, "push:phase") or "|") != phase
    wake = phase_changed or (soc_changed and bg_due)
    sent, gone = [], []
    async with apns.client() as c:
        # les canaux des activités en cours, par appli et environnement
        groups = sorted({(d["env"], d["bundle"]) for d in devs})
        chans: dict[tuple[str, str, str], str | None] = {}
        for env, bundle in groups:
            for kind in ("charge", "trip"):
                if views[kind] and isinstance(s, apns.Keys):
                    chans[(env, bundle, kind)] = await ensure_channel(svc, s, c, env, bundle, kind)
        for d in devs:
            topic, env, prefs, toks = d["bundle"], d["env"], d["prefs"], d["tokens"]
            jobs = []
            dev = toks.get("device")
            if soc_changed and dev and prefs["badge"]:
                jobs.append(("device", dev["token"], topic, "alert", {"aps": {"badge": soc}}, 10, now_s + 3600, "badge"))
            if dev and wake:
                jobs.append(("device", dev["token"], topic, "background", {"aps": {"content-available": 1}}, 5,
                             now_s + 900, None))
            w = toks.get("widgets")
            if w and (soc_changed or phase_changed):
                jobs.append(("widgets", w["token"], f"{topic}.push-type.widgets", "widgets",
                             {"aps": {"content-changed": True}}, 10, now_s + 1800, None))
            for kind in ("charge", "trip"):
                view, want = views[kind], prefs[f"live_{kind}"]
                act, start = toks.get(f"activity:{kind}"), toks.get(f"start:{kind}")
                la_topic = f"{topic}.push-type.liveactivity"
                chan = chans.get((env, topic, kind))
                if view and want:
                    ref, state, attrs = view
                    if act and not chan:
                        # activité ouverte par l'appli avec un jeton (ancien chemin, sans canal)
                        key = f"push:last:{d['device_id']}:{kind}"
                        dg = _digest(state | {"_": None, "updated": None, "seen": None})
                        if db.get_meta(con, key) != dg:
                            db.set_meta(con, key, dg)
                            aps = {"timestamp": int(now_s), "event": "update", "content-state": state,
                                   "stale-date": int(now_s + (20 if kind == "trip" else 30) * 60)}
                            jobs.append((f"activity:{kind}", act["token"], la_topic, "liveactivity", {"aps": aps},
                                         10 if soc_changed else 5, None, None))
                    elif start and not act and (db.get_meta(con, f"push:started:{d['device_id']}:{kind}") != ref
                                                or db.get_meta(con, f"push:reopen:{d['device_id']}:{kind}")) \
                            and state.get("status") in (None, "charging", "waiting", "plugged", "planned"):
                        db.set_meta(con, f"push:started:{d['device_id']}:{kind}", ref)
                        db.set_meta(con, f"push:started_ts:{d['device_id']}:{kind}", _now())
                        db.set_meta(con, f"push:reopen:{d['device_id']}:{kind}", "")
                        # branchée n'est pas en charge : l'activité s'ouvre dès le branchement et le dit
                        title = "Trajet en cours" if kind == "trip" else {
                            "waiting": "Branchée", "plugged": "Branchée", "planned": "Charge programmée"}.get(state.get("status"), "En charge")
                        body = state.get("line") if kind == "trip" else f"{attrs['station']} : {state['soc']:.0f} %" + (
                            ", elle attend le courant" if state.get("status") == "waiting" else "")
                        aps = {"timestamp": int(now_s), "event": "start", "content-state": state,
                               "attributes-type": "TripAttributes" if kind == "trip" else "ChargeAttributes",
                               "attributes": attrs, "alert": {"title": title, "body": body},
                               "stale-date": int(now_s + 30 * 60)}
                        if chan:
                            aps["input-push-channel"] = chan       # abonnée au canal dès l'ouverture
                        else:
                            aps["input-push-token"] = 1            # sinon iOS n'en donne aucun
                        jobs.append((f"start:{kind}", start["token"], la_topic, "liveactivity", {"aps": aps}, 10,
                                     None, None))
                elif act:
                    aps = {"timestamp": int(now_s), "event": "end", "dismissal-date": int(now_s + 15 * 60)}
                    if view:
                        aps["content-state"] = view[1]
                    jobs.append((f"end:{kind}", act["token"], la_topic, "liveactivity", {"aps": aps}, 10, None, None))
                    con.execute("DELETE FROM push_token WHERE device_id=? AND kind=?", (d["device_id"], f"activity:{kind}"))
            for kind, tok, tp, ptype, payload, prio, exp, coll in jobs:
                code, reason = await s.send(c, env, tok, tp, ptype, payload, prio, exp, coll)
                sent.append({"device": d["device_id"], "what": kind, "code": code, "reason": reason})
                _note(con, kind, code, reason)
                if code == 410 or reason in apns.GONE:
                    gone.append((d["device_id"], kind.replace("end:", "activity:")))
        # puis une seule diffusion par canal : mise à jour quand l'état change, fin quand l'activité n'a plus lieu
        for env, bundle in groups:
            for kind in ("charge", "trip"):
                key = f"push:bc:{env}:{bundle}:{kind}"
                last = db.get_meta(con, key) or ""
                view = views[kind]
                chan = chans.get((env, bundle, kind)) or (db.get_meta(con, f"push:channel:{env}:{bundle}:{kind}")
                                                         if last else None)
                if not chan or not isinstance(s, apns.Keys):
                    continue
                if view:
                    state = view[1]
                    dg = _digest(state | {"updated": None, "seen": None})
                    if not last:
                        db.set_meta(con, key, dg)   # tout juste ouverte : l'ouverture porte déjà cet état
                        db.set_meta(con, f"{key}:ts", str(now_s))
                        continue
                    if dg == last and not (state.get("status") == "charging" and now_s - float(
                            db.get_meta(con, f"{key}:ts", "0") or 0) >= HEARTBEAT_S):
                        continue
                    aps = {"timestamp": int(now_s), "event": "update", "content-state": state,
                           "stale-date": int(now_s + (20 if kind == "trip" else 30) * 60)}
                    what = f"diffusion:{kind}"
                    prio = 5 if dg == last else 10   # une simple confirmation ne presse pas
                    db.set_meta(con, key, dg)
                    db.set_meta(con, f"{key}:ts", str(now_s))
                elif last:
                    aps = {"timestamp": int(now_s), "event": "end", "dismissal-date": int(now_s + 60)}
                    what, prio = f"fin:{kind}", 10
                    db.set_meta(con, key, "")
                else:
                    continue
                code, reason = await apns.broadcast(s, c, env, bundle, chan, {"aps": aps}, prio)
                sent.append({"device": env, "what": what, "code": code, "reason": reason})
                _note(con, what, code, reason)
    for did, kind in gone:
        con.execute("DELETE FROM push_token WHERE device_id=? AND kind=?", (did, kind))
    if soc_changed:
        db.set_meta(con, "push:soc", str(soc))
    if phase_changed:
        db.set_meta(con, "push:phase", phase)
    if any(j["what"] == "device" for j in sent) and wake:
        db.set_meta(con, "push:bg_ts", str(now_s))
    con.commit()
    return {"sent": sent}


ALARM_WAKES, ALARM_WAKE_S = 6, 110


def _alarm_state(con, device_id: int) -> tuple[int, float, int]:
    """(essais, heure du dernier, dernière charge) pour faire annuler l'alarme d'un iPhone ; repart à zéro à chaque charge."""
    last = con.execute("SELECT COALESCE(MAX(id), 0) FROM charge_session").fetchone()[0]
    tries, at, sid = json.loads(db.get_meta(con, f"push:alarm_wake:{device_id}") or "[0, 0, 0]")
    return (tries, at, last) if sid == last else (0, 0, last)


def _alarm_note(con, device_id: int, tries: int) -> None:
    db.set_meta(con, f"push:alarm_wake:{device_id}", json.dumps([tries, time.time(), _alarm_state(con, device_id)[2]]))


def unplugged(con) -> bool:
    """Voiture débranchée, sûr : plus de charge ouverte et le dernier relevé le dit."""
    from . import session
    row = con.execute("SELECT plug FROM vehicle_state WHERE plug IS NOT NULL ORDER BY ts DESC LIMIT 1").fetchone()
    return session.open_session(con) is None and row is not None and not row["plug"]


def alarm_wanted(con) -> bool:
    """Un iPhone au moins a « Alarme pour débrancher » allumée (chacun rend compte à la voiture qu'il suit)."""
    return any(((diag(con, d["device_id"]) or {}).get("ouvertes") or {}).get("alarme") for d in devices(con))


async def wake_alarms(svc) -> int:
    """La voiture est débranchée et un iPhone garde une alarme de débranchement (il le dit à chaque relève). Tout message
    parti depuis l'a déjà fait annuler (`el.unplugged`, voir `alert` et ios/Messages) ; sinon, on en envoie un exprès. Un
    iPhone sans messages n'a que les réveils discrets, qu'iOS retient souvent (mesuré le 23/12/2026) : on insiste."""
    n = 0
    s = sender(svc)
    if not isinstance(s, apns.Keys):
        return 0
    for d in devices(svc.con, svc.car_id):
        left, dev = ((diag(svc.con, d["device_id"]) or {}).get("ouvertes") or {}).get("alarmes", 0), d["tokens"].get("device")
        tries, at, _ = _alarm_state(svc.con, d["device_id"])
        if not left or not dev or tries >= ALARM_WAKES or time.time() - at < ALARM_WAKE_S:
            continue
        shown = bool(d["prefs"].get("alerts"))
        payload = {"aps": {"content-available": 1}}
        if shown:   # l'extension remplace le texte une fois l'alarme annulée : sans elle, il dit quoi faire
            payload = {"aps": {"mutable-content": 1, "content-available": 1, "interruption-level": "passive", "alert": {
                "title": "Voiture débranchée", "body": "Ouvre l'appli pour annuler l'alarme."}},
                "el": {"open": "/", "actions": [], "unplugged": True, "alarm": True}}
        async with apns.client() as c:
            code, reason = await s.send(c, d["env"], dev["token"], d["bundle"], "alert" if shown else "background", payload,
                                        10 if shown else 5, time.time() + 600, None)
        _note(svc.con, "alarme", code, reason)
        _alarm_note(svc.con, d["device_id"], ALARM_WAKES if shown and code == 200 else tries + 1)
        n += 1
    return n


def category_of(actions: list[dict]) -> str | None:
    labels = [a.get("label") or "" for a in actions]
    for name, wanted in CATEGORIES.items():
        if len(labels) == len(wanted) and all(x == w or (w == "Oui" and x.startswith("Oui")) for x, w in zip(labels, wanted)):
            return name
    return None


def _path(action_or_url) -> str | None:
    """Le chemin d'un bouton ou d'un lien, sans l'adresse du serveur ni la signature faite pour ntfy : l'appli appelle son
    serveur avec sa propre clé."""
    url = action_or_url.get("url") if isinstance(action_or_url, dict) else action_or_url
    if not url:
        return None
    p = urlsplit(url)
    if p.scheme == "electronlibre":
        return dict(parse_qsl(p.query)).get("path")
    q = urlencode([(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k not in ("sig", "exp", "token")])
    return p.path + (f"?{q}" if q else "") + (f"#{p.fragment}" if p.fragment else "")


RING_KINDS = ("soir_dehors", "soir_maison")
RING_S = 2 * 3600   # un iPhone resté sans réseau plus longtemps que ça : le message arrive, l'alarme ne sonne plus


def evening_alarm_on(svc) -> bool:
    """Un iPhone au moins veut sonner quand il faut aller charger la voiture (seulement celle qu'il suit)."""
    return any(d["prefs"].get("evening_alarm") and d["car_id"] == svc.car_id for d in alert_devices(svc))


def alert_devices(svc) -> list[dict]:
    s = sender(svc)
    if not isinstance(s, apns.Keys):
        return []
    return [d for d in devices(svc.con) if d["prefs"].get("alerts") and d["tokens"].get("device") and s.by_env.get(d["env"])
            and (d["car_id"] == svc.car_id or d["prefs"].get("other_cars"))]


def alert(svc, title: str, body: str, priority: int = 3, click: str | None = None, actions: list[dict] | None = None,
          kind: str | None = None) -> bool:
    """Un message affiché par l'appli sur chaque iPhone qui les accepte. Vrai si Apple en a accepté au moins un."""
    devs = alert_devices(svc)
    if not devs or net.paused("apple"):   # il vient de ne pas répondre : ne pas faire attendre tout le serveur une seconde fois
        return False
    acts = [a for a in (actions or []) if a]
    cat = category_of(acts) if acts else None
    paths = [_path(a) for a in acts]
    # le toucher du message : son lien, sinon l'écran que son bouton ouvre, sinon l'appli
    opened = _path(click) or next((p for p, a in zip(paths, acts) if a.get("action") == "view"), None) or "/"
    # `mutable-content` : iOS lance l'extension de l'appli (ios/Messages), qui annule l'alarme si la voiture est débranchée,
    # même en économie d'énergie ; `content-available` : si iOS le veut bien, l'appli se réveille aussi et se met à jour
    aps = {"alert": {"title": title, "body": body}, "thread-id": kind or "divers", "content-available": 1, "mutable-content": 1,
           "interruption-level": "active" if priority >= 3 else "passive"}
    if priority >= 3:
        aps["sound"] = "default"
    if cat:
        aps["category"] = cat
    out = unplugged(svc.con)
    payload = {"aps": aps, "el": {"open": opened, "actions": paths if cat else [], "unplugged": False, "car": svc.car_id}}
    ring = {"title": title, "until": int(time.time()) + RING_S} if kind in RING_KINDS else None
    keys, ok, gone = sender(svc), False, []
    with apns.sync_client() as c:
        for d in devs:
            # l'extension de l'appli pose l'alarme à l'arrivée du message, appli fermée comprise (mesuré le 23/12/2026)
            follows = d["car_id"] == svc.car_id   # les alarmes d'un iPhone ne parlent que de la voiture qu'il suit
            mine = {**payload, "el": {**payload["el"], "unplugged": out and follows,
                                      **({"ring": ring} if ring and follows and d["prefs"].get("evening_alarm") else {})}}
            code, reason = keys.by_env[d["env"]].send_alert(c, d["env"], d["tokens"]["device"]["token"], d["bundle"], mine,
                                                            10, int(time.time()) + 6 * 3600)
            _note(svc.con, "message", code, reason)
            if code == 0:
                net.pause("apple", 55)
                break
            ok = ok or code == 200
            if out and follows and code == 200:
                _alarm_note(svc.con, d["device_id"], ALARM_WAKES)
            if code == 410 or reason in apns.GONE:
                gone.append(d["device_id"])
    for did in gone:
        svc.con.execute("DELETE FROM push_token WHERE device_id=? AND kind='device'", (did,))
    svc.con.commit()
    return ok


def alarm_test(svc, device_id: int | None = None, quiet: bool = False) -> bool:
    """« Essayer l'alarme » : le même chemin que le soir (serveur, Apple, extension de l'appli), pour cet iPhone ou pour
    tous. `quiet` : l'alarme est posée loin dans le temps, sans rien faire sonner ; l'appli la compte puis la retire à son
    réveil (`alarme_soir` dans son diagnostic)."""
    ring = {"title": "Voiture à brancher (essai)", "until": int(time.time()) + 120, "trial": True}
    aps = {"alert": {"title": "Essai de l'alarme", "body": "Le soir, elle ne sonne que s'il faut aller charger la voiture."},
           "thread-id": "essai", "content-available": 1, "mutable-content": 1, "interruption-level": "active"}
    if quiet:
        ring |= {"quiet": True, "until": int(time.time()) + 3600}
        aps |= {"interruption-level": "passive", "alert": {"title": "Contrôle de l'alarme", "body": "Sans bruit : rien ne sonnera."}}
    keys, ok = sender(svc), False
    with apns.sync_client() as c:
        for d in alert_devices(svc):
            if device_id is not None and d["device_id"] != device_id:
                continue
            code, reason = keys.by_env[d["env"]].send_alert(
                c, d["env"], d["tokens"]["device"]["token"], d["bundle"],
                {"aps": aps, "el": {"open": "/", "actions": [], "unplugged": False, "ring": ring}}, 10, ring["until"])
            _note(svc.con, "essai de l'alarme", code, reason)
            ok = ok or code == 200
    return ok


def _note(con, what: str, code: int, reason: str | None) -> None:
    if code in (200, 201):
        db.set_meta(con, "push:last_ok", _now())
    else:
        db.set_meta(con, "push:last_error", f"{_now()} {what} {code} {reason}")
        log.warning("APNs %s : %s %s", what, code, reason)


async def trip_test(svc, wait_s: float = 60, say=print) -> list[dict]:
    """`chargeplan doctor --trajet` : un trajet « Essai » ouvert par le serveur sur chaque iPhone qui l'accepte, mis
    à jour une minute plus tard (appli fermée, par le canal), puis clos. Tout ce qu'on voit vient du serveur."""
    import asyncio
    from . import drive
    from .vehicle import latest_state
    out = []
    for d in devices(svc.con):
        db.set_meta(svc.con, f"push:started:{d['device_id']}:trip", "")
        db.set_meta(svc.con, f"push:last:{d['device_id']}:trip", "")
    st = latest_state(svc.con)
    for step, label in (("1", "ouverture"), ("2", "mise à jour"), (None, "fin")):
        drive.set_essai(svc, 4 if step else None, step or "1")
        r = await after_state(svc, st)
        got = [x for x in r.get("sent", []) if "trip" in x["what"]]
        out += got
        say(f"{label} : {got or r}")
        if step == "1":
            await asyncio.sleep(min(15, wait_s))
            for d in devices(svc.con):
                say(f"iPhone {d['device_id']}, dernier réveil : {diag(svc.con, d['device_id'])}")
            await asyncio.sleep(max(0, wait_s - 15))
        elif step == "2":
            await asyncio.sleep(wait_s)
    return out


async def test(svc) -> list[dict]:
    """`chargeplan doctor --push` : la pastille et les widgets de chaque appareil, tout de suite."""
    from .vehicle import latest_state
    db.set_meta(svc.con, "push:soc", "")
    db.set_meta(svc.con, "push:bg_ts", "0")
    res = await after_state(svc, latest_state(svc.con))
    return res.get("sent") or [res]


__all__ = ["register", "alert", "alert_devices", "evening_alarm_on", "alarm_test", "category_of", "CATEGORIES", "activity", "note_diag", "note_lost", "diag", "forget", "devices", "status", "after_state", "ensure_channel", "channels", "test", "trip_test", "PREFS",
           "charge_view", "trip_view"]

