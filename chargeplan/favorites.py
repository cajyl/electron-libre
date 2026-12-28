"""Bornes favorites (1re, 2e, 3e...) et leur état en direct, seulement quand elles sont près de toi.

Demande du 7/12/2026 : « on voit en temps réel si la borne est dispo » ; une favorite à 100 km (en famille, en
vacances) n'a rien à faire à l'écran quand la voiture est à la maison.

L'état vient du fichier national des disponibilités. Mesuré le 7/12/2026 : il est regénéré en une à deux minutes,
et un branchement sur une borne de rue (9 h 14 min 35 s) y figurait à 9 h 24. Mais il pèse 10 Mo : on ne le
retélécharge qu'à la demande (appli ouverte) et pas plus d'une fois toutes les 5 minutes.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone

from . import db, observatory
from .chargers import ChargeRequest, _dyn_rows, display_name, evaluate_station, haversine_km, price_window

log = logging.getLogger(__name__)

MAX_FAVORITES = 6
RADIUS_KM = 15.0
STALE_MIN = 5
FRESH_WAIT_S = 8     # ce qu'un écran attend un état neuf ; mesuré le 28/12/2026 : 4 s, téléchargement et import compris
ASKED_MIN = 1        # « Vérifier maintenant » : le fichier national est regénéré toutes les 1 à 2 min, insister n'apporte rien
ASKED_WAIT_S = 15    # et ce qu'on attend quand c'est demandé (l'iPhone renonce à 20 s)
RETRY_S = 60         # après un téléchargement raté, les écrans suivants n'attendent pas
SILENT_DAYS = 2      # sans état lisible depuis plus longtemps : « muette »
UNUSED_DAYS = 7      # « libre » sans que personne s'y branche : à vérifier. Mesuré le 22/12/2026 sur les bornes Izivia de
                     # Lyon : 9 points libres sur 221 n'avaient pas bougé depuis plus de 7 jours, la moitié avait servi le jour même

def ranks(con) -> dict[str, int]:
    return {r["id_station"]: r["rank"] for r in con.execute("SELECT * FROM favorite ORDER BY rank")}


class TooMany(ValueError):
    """La liste est pleine : la borne existe, la demande ne passe pas."""


def set_rank(con, id_station: str, rank: int | None) -> dict[str, int]:
    """Place une borne au rang voulu (1 = préférée) ; les autres glissent. `None` la retire."""
    order = [i for i, _ in sorted(ranks(con).items(), key=lambda x: x[1]) if i != id_station]
    if rank is not None:
        if not con.execute("SELECT 1 FROM station WHERE id_station=?", (id_station,)).fetchone():
            raise ValueError("borne inconnue")
        if len(order) >= MAX_FAVORITES:   # avant : la dernière sortait sans un mot
            raise TooMany(f"tu as déjà {MAX_FAVORITES} favorites : retires-en une d'abord")
        order.insert(max(0, min(len(order), int(rank) - 1)), id_station)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    names = {r["id_station"]: display_name(dict(r)) for r in con.execute("SELECT s.* FROM favorite f JOIN station s USING(id_station)")}
    names = {r["id_station"]: r["name"] for r in con.execute("SELECT * FROM favorite")} | names
    if rank is not None:
        names[id_station] = display_name(dict(con.execute("SELECT * FROM station WHERE id_station=?", (id_station,)).fetchone()))
    con.execute("DELETE FROM favorite")
    con.executemany("INSERT INTO favorite(id_station, rank, added_ts, name) VALUES(?,?,?,?)",
                    [(i, n + 1, now, names.get(i)) for n, i in enumerate(order)])
    con.commit()
    return ranks(con)


def _utc(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def point_state(d: dict | None, now: datetime) -> dict:
    """État lisible d'un point de charge : libre, occupé, hors service, muet (et depuis quand)."""
    if not d:
        return {"state": "inconnu", "label": "pas d'état publié", "since": None, "tone": "off"}
    since = _utc(d.get("horodatage"))
    etat, occ = (d.get("etat") or "").lower(), (d.get("occupation") or "").lower()
    if etat == "hors_service":
        return {"state": "hs", "label": "hors service", "since": since, "tone": "bad"}
    if etat == "en_service" and occ == "libre":
        if since and now - since > timedelta(days=UNUSED_DAYS):
            return {"state": "douteux", "label": f"libre, mais pas utilisée depuis {(now - since).days} jours",
                    "since": since, "tone": "doubt"}
        return {"state": "libre", "label": "libre", "since": since, "tone": "ok"}
    if occ in ("occupe", "reserve"):
        return {"state": "occupe", "label": "occupé" if occ == "occupe" else "réservé", "since": since,
                "tone": "warn"}
    muet = since and now - since > timedelta(days=SILENT_DAYS)
    return {"state": "muet" if muet else "inconnu", "label": "muet" if muet else "état inconnu", "since": since,
            "tone": "off"}


def last_import(con) -> datetime | None:
    """L'heure du dernier fichier des disponibilités ; rien tant qu'aucun import ne l'a notée."""
    return _utc(db.get_meta(con, "dyn:last_import"))


def points(con, id_station: str, now: datetime) -> list[dict]:
    """Chaque point de charge d'une station, avec son état publié ou ton dernier retour s'il est plus récent."""
    dyns = {x["id_pdc"]: x for x in _dyn_rows(con, id_station)}
    last = last_import(con)
    for d in dyns.values():   # sorti du fichier national : son dernier état connu ne dit plus rien
        if last and last <= now and d.get("fetched_at") and _utc(d["fetched_at"]) < last - timedelta(hours=1):
            d.update(etat="", occupation="")
    seen = observatory.reports(con, id_station)
    pts = []
    for p in con.execute("SELECT * FROM pdc WHERE id_station=? ORDER BY id_pdc", (id_station,)):
        s = point_state(dyns.get(p["id_pdc"]), now)
        ci = seen.get(p["id_pdc"])
        if ci and ci["status"] in observatory.BROKEN:   # jusqu'à preuve du contraire (`observatory.lift_reports`)
            s = {"state": "hs", "label": f"ne démarre pas (essayé le {_utc(ci['ts']):%d/%m})", "since": None, "tone": "bad",
                 "reported": ci["ts"]}
        elif ci and ci["status"] == "ok" and (s["since"] is None or _utc(ci["ts"]) > s["since"]):
            s = {"state": "ok_terrain", "label": f"a marché le {_utc(ci['ts']):%d/%m}", "since": None, "tone": "ok"}
        pts.append({"id_pdc": p["id_pdc"], "dc": bool(p["dc"]), "kw": p["power_kw"], **s,
                    "since": s["since"].isoformat(timespec="minutes") if s["since"] else None})
    return pts


def kw_text(kw: float | None) -> str:
    kw = float(kw or 0)
    return (f"{kw:.0f}" if kw >= 7 or abs(kw - round(kw)) < 0.05 else f"{kw:.1f}".replace(".", ",")) + " kW"


def _since(iso: str | None) -> str:
    return f" depuis le {_utc(iso):%d/%m}" if iso else ""


def groups(pts: list[dict]) -> list[dict]:
    """Une ligne par type de prise (« 24 kW continu », « 7 kW alternatif ») : la réponse à « est-ce que je peux y aller ? ».

    `state` : libre, occupe, douteux (muette, ou libre mais inutilisée depuis longtemps), hs, ou sans_etat (la borne ne
    publie rien) ; `note` : ce qu'il faut savoir en plus (« une autre muette depuis le 23/11 »). Une borne et une station
    ne sont pas la même chose : deux bornes de 24 kW dont une muette, c'est une seule chance, pas deux (22/12/2026)."""
    by: dict[tuple[bool, int], list[dict]] = {}
    for p in pts:
        by.setdefault((p["dc"], round(p["kw"] or 0)), []).append(p)
    out = []
    for (dc, _), g in sorted(by.items(), key=lambda x: (not x[0][0], -x[0][1])):
        n = lambda *s: [p for p in g if p["state"] in s]  # noqa: E731
        free, busy, down, doubt = n("libre"), n("occupe"), n("hs"), n("douteux", "muet", "inconnu")
        unpublished = [p for p in doubt if p["state"] == "inconnu" and p["since"] is None]
        known = len(g) - len(unpublished)
        if free:
            state, label = "libre", f"{len(free)} libre{'s' if len(free) > 1 else ''} sur {len(g)}" if len(g) > 1 else "libre"
        elif len(unpublished) == len(g) or not (busy or down or doubt):
            ok = n("ok_terrain")
            state, label = "sans_etat", ok[0]["label"] if ok else "pas d'état en direct"
        elif busy:
            state, label = "occupe", "occupée" if len(busy) == 1 else "toutes occupées" if len(busy) == len(g) else \
                f"{len(busy)} occupées"
        elif doubt:
            state, label = "douteux", _doubt_label(doubt)
        else:
            state, label = "hs", _reported_label(down) if all(p.get("reported") for p in down) else "hors service"
        notes = []
        if state in ("libre", "occupe"):
            silent = [p for p in doubt if p["state"] in ("muet", "inconnu") and p["since"]]
            unused = [p for p in doubt if p["state"] == "douteux"]
            if silent:
                notes.append(f"{'une autre muette' if len(silent) == 1 else f'{len(silent)} autres muettes'}"
                             f"{_since(min(p['since'] for p in silent))}")
            if unused:
                notes.append(f"{'une autre' if len(unused) == 1 else f'{len(unused)} autres'} à vérifier")
            told = [p for p in down if p.get("reported")]
            if k := len(down) - len(told):
                notes.append(f"{'une' if k == 1 else k} hors service")
            if told:
                notes.append(f"{'une' if len(told) == 1 else len(told)} {_reported_label(told)}")
        out.append({"dc": dc, "kw": max((p["kw"] or 0) for p in g), "total": len(g), "free": len(free), "busy": len(busy),
                    "down": len(down), "doubt": len(doubt) - len(unpublished), "known": known,
                    "silent": sum(p["state"] in ("muet", "inconnu") for p in g),
                    "state": state, "label": label, "note": ", ".join(notes) or None,
                    "text": f"{kw_text(max((p['kw'] or 0) for p in g))} {'continu' if dc else 'alternatif'}"})
    return out


def _reported_label(told: list[dict]) -> str:
    return "signalées en panne" if len(told) > 1 else f"signalée en panne le {_utc(told[0]['reported']):%d/%m}"


def _doubt_label(doubt: list[dict]) -> str:
    unused = [p for p in doubt if p["state"] == "douteux"]
    if unused:
        return "à vérifier, " + unused[0]["label"].replace("libre, mais ", "")
    dates = [p["since"] for p in doubt if p["since"]]
    return ("muettes" if len(doubt) > 1 else "muette") + _since(min(dates) if dates else None)


def _frozen(con) -> timedelta:
    """L'âge qu'avait déjà le fichier national à son dernier import : quelques secondes d'ordinaire, des jours s'il est figé."""
    last, newest = last_import(con), _utc(db.get_meta(con, "dyn:newest"))
    return max(timedelta(), last - newest) if last and newest else timedelta()


def state_age_min(con, id_station: str, now: datetime) -> int | None:
    """Minutes depuis le dernier fichier national où une prise de cette station avait un état."""
    r = con.execute("SELECT MAX(d.fetched_at) FROM pdc p JOIN dyn d USING(id_pdc) WHERE p.id_station=?", (id_station,)).fetchone()
    return max(0, round((now - _utc(r[0]) + _frozen(con)).total_seconds() / 60)) if r[0] else None


def dyn_age_min(con, now: datetime) -> float | None:
    """L'âge des états : celui du dernier import, plus celui qu'avait déjà le fichier."""
    age = _import_age_min(con, now)
    return None if age is None else age + _frozen(con).total_seconds() / 60


def _import_age_min(con, now: datetime) -> float | None:
    t = last_import(con)   # sinon les 140 000 états sont lus à chaque écran
    if t is None:
        r = con.execute("SELECT MAX(fetched_at) m FROM dyn").fetchone()
        t = _utc(r["m"]) if r and r["m"] else None
    return (now - t).total_seconds() / 60 if t else None


def items(svc, lat: float | None = None, lon: float | None = None, radius_km: float = RADIUS_KM,
          now: datetime | None = None) -> dict:
    """Favorites autour d'un point (la voiture par défaut), avec l'état de chaque point de charge et le prix."""
    now = now or datetime.now(timezone.utc)
    ref = "position"
    if lat is None or lon is None:
        st = svc.soc_now()[1]
        if st and st.lat is not None:
            lat, lon, ref = st.lat, st.lon, "voiture"
        else:
            home = svc.home_place()
            lat, lon, ref = (home.lat, home.lon, "maison") if home else (None, None, "aucune")
    soc = svc.soc_now()[0] or 20
    req = ChargeRequest(*price_window(float(soc), float(max(80, min(100, soc + 20)))), now.astimezone(svc.tz), "auto")
    out, far = [], []
    for fav in svc.con.execute("SELECT f.rank, s.* FROM favorite f JOIN station s ON s.id_station=f.id_station "
                               "ORDER BY f.rank"):
        row = dict(fav)
        d = haversine_km(lat, lon, row["lat"], row["lon"]) if lat is not None else None
        if d is not None and d > radius_km:
            far.append({"id_station": row["id_station"], "rank": row["rank"], "distance_km": round(d, 1),
                        "name": display_name(row), "lat": row["lat"], "lon": row["lon"]})
            continue
        ev = evaluate_station(svc.con, row, svc.profile, svc.rules, req, now)
        pts = points(svc.con, row["id_station"], now)
        ev.update({"rank": row["rank"], "distance_km": None if d is None else round(d, 2), "points": pts,
                   "groups": groups(pts), "state_age_min": state_age_min(svc.con, row["id_station"], now)})
        out.append(ev)
    age = dyn_age_min(svc.con, now)
    # une borne dont l'identifiant a quitté la base nationale : elle se dit, au lieu de disparaître de l'écran
    gone = [{"id_station": r["id_station"], "rank": r["rank"], "name": r["name"] or r["id_station"]} for r in svc.con.execute(
        "SELECT * FROM favorite WHERE id_station NOT IN (SELECT id_station FROM station) ORDER BY rank")]
    return {"ref": ref, "radius_km": radius_km, "items": out, "far": far, "gone": gone,
            "dyn_age_min": None if age is None else round(age, 1),
            "stale": age is None or age > STALE_MIN}


def refresh_if_stale(svc, now: datetime | None = None) -> bool:
    """Retélécharge l'état des bornes s'il a plus de 5 minutes (et seulement s'il y a des favorites)."""
    now = now or datetime.now(timezone.utc)
    if not ranks(svc.con):
        return False
    age = _import_age_min(svc.con, now)   # figé, le retélécharger toutes les 5 min n'y change rien
    if age is not None and age <= STALE_MIN:
        return False
    svc.refresh_chargers(("dynamique",))
    db.set_meta(svc.con, "favorites:last_refresh", now.isoformat(timespec="seconds"))
    return True


async def refresh_if_stale_async(svc, now: datetime | None = None, always: bool = False, older_than: float = STALE_MIN) -> bool:
    """La même, pour l'API : le téléchargement (10 Mo) se fait hors de la boucle principale (16/12/2026). `always` : même
    sans favorite (la recherche « libre maintenant »)."""
    now = now or datetime.now(timezone.utc)
    if not always and not ranks(svc.con):
        return False
    age = _import_age_min(svc.con, now)
    if age is not None and age <= older_than:
        return False
    await asyncio.shield(_refresh(svc.root))
    return True


def _refresh(root) -> asyncio.Task:
    """Le téléchargement en cours, ou un nouveau : un seul pour tous les écrans ouverts ensemble."""
    async def run():
        await root.refresh_chargers_async(("dynamique",))
        db.set_meta(root.con, "favorites:last_refresh", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    if root.fresh_task is None or root.fresh_task.done():
        root.fresh_task = asyncio.create_task(run())
        root.fresh_task.add_done_callback(lambda t: _refreshed(root, t))
    return root.fresh_task


async def freshen(svc) -> None:
    """À l'ouverture des bornes : l'état du moment plutôt que celui d'il y a une heure. Le 28/12/2026, « 2 libres sur 2 »
    datait de 47 min, et une voiture chargeait depuis 37. Trop lent ou raté, l'état d'avant part avec son âge, et le
    téléchargement finit derrière."""
    root = svc.root
    age = _import_age_min(root.con, datetime.now(timezone.utc))
    if age is None or age <= STALE_MIN:   # rien encore : l'import du démarrage est en route
        return
    if time.monotonic() - root.fresh_failed >= RETRY_S:
        await asyncio.wait({_refresh(root)}, timeout=FRESH_WAIT_S)


class NotRefreshed(RuntimeError):
    """La relecture demandée n'a pas eu lieu : ça se dit, au lieu de laisser croire que l'état est neuf."""


async def recheck(svc) -> dict:
    """« Vérifier maintenant », avant de se déplacer (28/12/2026) : l'état relu à la source, à une minute près."""
    try:
        done = await asyncio.wait_for(refresh_if_stale_async(svc, always=True, older_than=ASKED_MIN), ASKED_WAIT_S)
    except Exception as e:  # noqa: BLE001  (injoignable, trop lent ou refusé : l'état d'avant reste, avec son âge)
        from .service import _duree
        age = dyn_age_min(svc.con, datetime.now(timezone.utc))
        raise NotRefreshed("La base nationale des bornes ne répond pas"
                           + (f" : l'état affiché date d'il y a {_duree(age)}." if age is not None else ".")) from e
    age = dyn_age_min(svc.con, datetime.now(timezone.utc))
    return {"refreshed": done, "age_min": None if age is None else round(age, 1)}


def _refreshed(root, task) -> None:
    if not task.cancelled() and (e := task.exception()):
        root.fresh_failed = time.monotonic()
        log.warning("disponibilités des bornes : téléchargement raté (%s)", type(e).__name__)


__all__ = ["ranks", "set_rank", "items", "points", "groups", "refresh_if_stale", "refresh_if_stale_async", "point_state", "RADIUS_KM"]
