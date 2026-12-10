"""Ce que le serveur pousse vers les iPhone reliés après chaque relevé (10/12/2026).

- la pastille de l'icône : le % arrondi, seulement s'il a changé, et seulement pour qui l'a allumée ;
- les widgets (iOS 26) : « contenu changé », iOS relit alors le résumé ;
- un réveil discret de l'appli (au plus tous les quarts d'heure) : elle relève et passe la voiture à la montre ;
- les activités en direct : la charge (borne, %, objectif, heure limite) et le trajet (la ligne utile de
  `drive.live`), démarrées par le serveur quand l'iPhone l'a permis, tenues à jour, puis closes.

Chaque appareil dit ce qu'il veut (`prefs`) : rien n'est imposé. Les jetons viennent des applis (`/api/v1/push`)
et meurent avec l'appareil (retiré dans Plus, ou jeton refusé par Apple).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from datetime import datetime, timezone

from . import apns, db

log = logging.getLogger(__name__)

PREFS = {"badge": False, "live_charge": True, "live_trip": True}
KINDS = ("device", "widgets", "start:charge", "start:trip", "activity:charge", "activity:trip")
BG_EVERY_S = 15 * 60


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


BUNDLE_RE = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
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
             widgets_token: str | None = None, start_tokens: dict | None = None, prefs: dict | None = None) -> dict:
    """Ce qu'une appli envoie à chaque lancement : ses jetons et ses envies. Un champ absent ne change rien."""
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
    con.execute("INSERT INTO push_device(device_id, bundle, env, prefs, updated_ts) VALUES(?,?,?,?,?) "
                "ON CONFLICT(device_id) DO UPDATE SET bundle=excluded.bundle, env=excluded.env, prefs=excluded.prefs, "
                "updated_ts=excluded.updated_ts", (device_id, bundle, env, json.dumps(merged), _now()))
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


def diag(con, device_id: int) -> dict | None:
    raw = db.get_meta(con, f"push:diag:{device_id}")
    return json.loads(raw) if raw else None


def forget(con, device_id: int) -> None:
    con.execute("DELETE FROM push_token WHERE device_id=?", (device_id,))
    con.execute("DELETE FROM push_device WHERE device_id=?", (device_id,))
    con.commit()
    rotate_channels(con)


def devices(con) -> list[dict]:
    out = []
    for r in con.execute("SELECT * FROM push_device"):
        toks = {t["kind"]: dict(t) for t in con.execute("SELECT * FROM push_token WHERE device_id=?", (r["device_id"],))}
        out.append({"device_id": r["device_id"], "bundle": r["bundle"], "env": r["env"],
                    "prefs": {**PREFS, **json.loads(r["prefs"] or "{}")}, "tokens": toks})
    return out


def sender(svc):
    """L'expéditeur, créé une fois. Tant que la clé n'est pas posée sur le serveur : None, et on regarde de nouveau
    toutes les 5 min (la clé posée prend effet sans redémarrer)."""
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
def charge_view(svc, st) -> tuple[str, dict, dict] | None:
    """(référence de la session, état, attributs) de la charge en cours, au format de ChargeAttributes (Swift)."""
    from . import session
    sess = session.current(svc)
    if not sess or not (st.plugged or st.charging):
        return None
    a = sess.get("advice") or {}

    def unix(iso):
        if not iso:
            return None
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()

    state = {"soc": float(st.soc or 0), "target": a.get("target_soc"), "etaTarget": apns.apple_date(unix(a.get("eta_target"))),
             "unplugBy": apns.apple_date(unix(a.get("unplug_by"))), "powerKW": st.power_kw}
    attrs = {"station": sess.get("station_name") or "Borne", "dc": bool(sess.get("dc"))}
    return f"s{sess['id']}", state, attrs


def trip_view(svc, now=None) -> tuple[str, dict, dict] | None:
    """La même chose pour un trajet, au format de TripAttributes (Swift)."""
    from . import api_v1, drive
    live = drive.live(svc, now)
    if not live:
        return None
    eta = live.get("eta")
    state = {"soc": live["soc"], "rangeKM": live.get("range_km"), "line": live.get("line") or "",
             "sub": live.get("sub"), "tone": live.get("tone") or "ok", "arriveSOC": live.get("arrive_soc"),
             "eta": apns.apple_date(datetime.fromisoformat(eta).timestamp()) if eta else None,
             "updated": apns.apple_date(time.time())}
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
    n = svc.con.execute("SELECT COUNT(*) FROM meta WHERE key LIKE 'push:channel:%' AND value != ''").fetchone()[0]
    if not valid_bundle(bundle) or env not in ("sandbox", "production") or n >= MAX_CHANNELS:
        return None
    code, cid, reason = await apns.create_channel(keys, client, env, bundle)
    if code in (200, 201) and cid:
        db.set_meta(svc.con, key, cid)
        log.info("APNs : canal %s créé (%s)", kind, env)
        return cid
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
    devs = devices(svc.con)
    if s is None or not devs:
        return {"skipped": "pas de clé APNs" if s is None else "aucun appareil"}
    con = svc.con
    now_s = time.time()
    soc = int(round(float(st.soc)))
    soc_changed = db.get_meta(con, "push:soc") != str(soc)
    bg_due = now_s - float(db.get_meta(con, "push:bg_ts", "0") or 0) >= BG_EVERY_S
    views = {"charge": charge_view(svc, st), "trip": trip_view(svc, now)}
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
            if soc_changed and dev and bg_due:
                jobs.append(("device", dev["token"], topic, "background", {"aps": {"content-available": 1}}, 5,
                             now_s + 900, None))
            w = toks.get("widgets")
            if soc_changed and w:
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
                        dg = _digest(state | {"_": None, "updated": None})
                        if db.get_meta(con, key) != dg:
                            db.set_meta(con, key, dg)
                            aps = {"timestamp": int(now_s), "event": "update", "content-state": state,
                                   "stale-date": int(now_s + (20 if kind == "trip" else 30) * 60)}
                            jobs.append((f"activity:{kind}", act["token"], la_topic, "liveactivity", {"aps": aps},
                                         10 if soc_changed else 5, None, None))
                    elif start and not act and db.get_meta(con, f"push:started:{d['device_id']}:{kind}") != ref:
                        db.set_meta(con, f"push:started:{d['device_id']}:{kind}", ref)
                        title = "Trajet en cours" if kind == "trip" else "Charge en cours"
                        body = state.get("line") if kind == "trip" else f"{attrs['station']} : {state['soc']:.0f} %"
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
                    dg = _digest(state | {"updated": None})
                    if not last:
                        db.set_meta(con, key, dg)   # tout juste ouverte : l'ouverture porte déjà cet état
                        continue
                    if dg == last:
                        continue
                    aps = {"timestamp": int(now_s), "event": "update", "content-state": state,
                           "stale-date": int(now_s + (20 if kind == "trip" else 30) * 60)}
                    what = f"diffusion:{kind}"
                    db.set_meta(con, key, dg)
                elif last:
                    aps = {"timestamp": int(now_s), "event": "end", "dismissal-date": int(now_s + 60)}
                    what = f"fin:{kind}"
                    db.set_meta(con, key, "")
                else:
                    continue
                code, reason = await apns.broadcast(s, c, env, bundle, chan, {"aps": aps}, 10)
                sent.append({"device": env, "what": what, "code": code, "reason": reason})
                _note(con, what, code, reason)
    for did, kind in gone:
        con.execute("DELETE FROM push_token WHERE device_id=? AND kind=?", (did, kind))
    if soc_changed:
        db.set_meta(con, "push:soc", str(soc))
    if any(j["what"] == "device" for j in sent) and bg_due:
        db.set_meta(con, "push:bg_ts", str(now_s))
    con.commit()
    return {"sent": sent}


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
            await asyncio.sleep(15)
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


__all__ = ["register", "activity", "note_diag", "diag", "forget", "devices", "status", "after_state", "ensure_channel", "channels", "test", "trip_test", "PREFS",
           "charge_view", "trip_view"]

