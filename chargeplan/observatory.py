"""Observatoire des bornes : la base nationale ne dit que l'état du moment, on garde ici ce qui change.

Deux choses seulement, pour rester petit : chaque passage d'un point de « en service » à « hors service » ou l'inverse
(tout le pays, quelques milliers par jour), et l'affluence heure par heure des bornes qui te concernent. Un silence de
l'opérateur (« inconnu ») n'est ni une panne ni une réparation. Rien n'est conclu avant d'avoir assez vu.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from statistics import median

KNOWN = ("en_service", "hors_service")
KEEP_DAYS = 400
WINDOW_DAYS = 30
MIN_SEEN = 6  # passages à cette heure-là avant de parler d'affluence
BROKEN = ("ko", "absent")
PROOF_MIN = 15  # une prise signalée en panne et occupée depuis ce temps-là charge vraiment ; un essai raté est plus court


def when(s, now: datetime | None = None) -> datetime | None:
    """Une date de la base nationale, en temps universel ; rien si elle est illisible, ou à venir quand `now` est donné."""
    try:
        d = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
        d = (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None
    return None if now is not None and d > now + timedelta(hours=1) else d


def record(con, rows) -> int:
    """Avant l'import d'un fichier dynamique : garde les changements. `rows` : (id_pdc, état, occupation, date, ...), la
    date déjà lue et réécrite par `irve.import_dynamic` (une seule écriture, donc comparable)."""
    before = {r[0]: (r[1], r[2] or "") for r in con.execute("SELECT id_pdc, etat, horodatage FROM dyn")}
    out = []
    for pid, etat, _, at, *_ in rows:
        if etat not in KNOWN or not at or pid not in before or etat == before[pid][0]:
            continue
        was, seen = before[pid]
        old = when(seen)
        if old and when(at) <= old:
            continue
        if was not in KNOWN:  # après un silence : comparer au dernier état connu, s'il y en a un
            last = con.execute("SELECT etat FROM pdc_event WHERE id_pdc=? ORDER BY at DESC LIMIT 1", (pid,)).fetchone()
            if (last[0] if last else "en_service") == etat:
                continue
        out.append((pid, at, etat))
    con.executemany("INSERT INTO pdc_event(id_pdc, at, etat) VALUES(?,?,?)", out)
    return len(out)


def history(con, id_station: str, now: datetime) -> dict | None:
    """Pannes en cours et passées d'une station, sur les WINDOW_DAYS derniers jours ; rien si rien n'a bougé."""
    rows = con.execute("SELECT e.id_pdc, e.at, e.etat FROM pdc p JOIN pdc_event e USING(id_pdc) WHERE p.id_station=? "
                       "ORDER BY e.at", (id_station,)).fetchall()
    if not rows:   # le cas courant : une seule question par borne, des centaines par recherche
        return None
    points = [r[0] for r in con.execute("SELECT id_pdc FROM pdc WHERE id_station=?", (id_station,))]
    state = dict(con.execute("SELECT d.id_pdc, d.etat FROM dyn d JOIN pdc p USING(id_pdc) WHERE p.id_station=?",
                             (id_station,)).fetchall())
    since, lasted, count = [], [], 0
    start = now - timedelta(days=WINDOW_DAYS)
    for pid in points:
        broke = None
        for at, etat in ((r[1], r[2]) for r in rows if r[0] == pid):
            t = when(at, now)
            if t is None:
                continue
            if etat == "hors_service":
                broke = broke or t
                count += t >= start
            elif broke:
                if t >= start:
                    lasted.append((t - broke).total_seconds() / 3600)
                broke = None
        if broke and state.get(pid) != "en_service":
            since.append(broke)
    return {"total": len(points), "down": len(since), "outages": count,
            "down_days": (now - min(since)).days if since else None,
            "down_since": min(since).isoformat() if since else None,
            "median_hours": round(median(lasted)) if lasted else None}


def _span(days: int) -> str:
    return "depuis aujourd'hui" if days < 1 else f"depuis {days} jour{'s' if days > 1 else ''}"


def penalty(h: dict) -> int:
    """Une borne qui tombe souvent en panne retombera : jusqu'à 20 points de fiabilité en moins."""
    return min(20, 5 * (h["outages"] - 1)) if h["outages"] >= 2 else 0


def lines(h: dict | None) -> list[str]:
    """Ce qu'on peut en dire, en clair. Une seule panne passée ne dit rien de la borne."""
    out = []
    if not h:
        return out
    if h["down"]:
        who = ("la seule prise" if h["total"] == 1 else "toutes les prises" if h["down"] == h["total"]
               else f"{h['down']} prise{'s' if h['down'] > 1 else ''} sur {h['total']}")
        out.append(f"{who} en panne {_span(h['down_days'])}")
    if h["outages"] >= 2:
        m = h["median_hours"]
        fixed = "" if m is None else (f", réparées en {max(1, m)} h en général" if m < 48
                                      else f", réparées en {round(m / 24)} jours en général")
        out.append(f"{h['outages']} pannes en {WINDOW_DAYS} jours{fixed}")
    return out


# ---------------------------------------------------------------- prises signalées
def reports(con, id_station: str) -> dict[str, dict]:
    """Le dernier retour sur chaque prise de la station. Une prise signalée en panne le reste quoi qu'en dise l'opérateur :
    le 28/12/2026, une borne à l'écran éteint depuis trois semaines était publiée « en service, libre », état redaté la veille."""
    return {r["id_pdc"]: dict(r) for r in con.execute(
        "SELECT * FROM checkin WHERE id_station=? AND id_pdc IS NOT NULL ORDER BY ts", (id_station,))}


def broken(con, id_station: str) -> dict[str, str]:
    """Les prises signalées en panne ou démontées, et quand."""
    return {pid: c["ts"] for pid, c in reports(con, id_station).items() if c["status"] in BROKEN}


def lift_reports(con, now: datetime) -> int:
    """La preuve du contraire, cherchée après chaque import : quelqu'un y charge depuis un quart d'heure, ou l'opérateur l'a
    dite en panne puis réparée. Notée comme un retour (source `vu`) à l'heure de la preuve, pour que l'état publié ensuite
    reprenne la main."""
    latest = con.execute("SELECT id_station, id_pdc, status, MAX(ts) AS ts FROM checkin WHERE id_pdc IS NOT NULL GROUP BY id_pdc").fetchall()
    n = 0
    for c in latest:
        told = when(c["ts"])
        if c["status"] not in BROKEN or not told:
            continue
        proof = why = None
        d = con.execute("SELECT etat, occupation, horodatage, fetched_at FROM dyn WHERE id_pdc=?", (c["id_pdc"],)).fetchone()
        if d and d["etat"] == "en_service" and d["occupation"] == "occupe":
            since, seen = when(d["horodatage"], now), when(d["fetched_at"], now)
            if since and seen and since > told and seen - since >= timedelta(minutes=PROOF_MIN):
                proof, why = since, "une voiture y charge"
        if not proof:
            fixed = con.execute("SELECT MAX(at) FROM pdc_event WHERE id_pdc=? AND etat='en_service'", (c["id_pdc"],)).fetchone()[0]
            if (at := when(fixed)) and at > told:
                proof, why = at, "réparée d'après l'opérateur"
        if proof:
            con.execute("INSERT INTO checkin(id_station, ts, status, note, source, id_pdc) VALUES(?,?,'ok',?,'vu',?)",
                        (c["id_station"], proof.isoformat(timespec="seconds"), why, c["id_pdc"]))
            n += 1
    con.commit()
    return n


# ---------------------------------------------------------------- affluence
def _slot(local: datetime) -> int:
    return (24 if local.weekday() >= 5 else 0) + local.hour


def note_busy(con, stations, local: datetime) -> None:
    """Une fois par heure au plus : y avait-il au moins une prise libre ?"""
    hour, slot = local.strftime("%Y-%m-%dT%H"), _slot(local)
    for sid in stations:
        dead = broken(con, sid)
        occ = [r[1] for r in con.execute("SELECT d.id_pdc, d.occupation FROM dyn d JOIN pdc p USING(id_pdc) "
                                         "WHERE p.id_station=? AND d.etat='en_service'", (sid,)) if r[0] not in dead]
        known = [o for o in occ if o in ("libre", "occupe", "reserve")]
        if not known:
            continue
        con.execute("INSERT INTO station_busy(id_station, slot, seen, free, last_hour) VALUES(?,?,1,?,?) "
                    "ON CONFLICT(id_station, slot) DO UPDATE SET seen=seen+1, free=free+excluded.free, "
                    "last_hour=excluded.last_hour WHERE last_hour<>excluded.last_hour",
                    (sid, slot, int("libre" in known), hour))
    con.commit()


def busy(con, id_station: str, local: datetime) -> dict | None:
    """À cette heure-là (une heure avant et après), la part des passages où une prise était libre."""
    base = 24 if local.weekday() >= 5 else 0
    slots = [base + (local.hour + k) % 24 for k in (-1, 0, 1)]
    r = con.execute(f"SELECT SUM(seen), SUM(free) FROM station_busy WHERE id_station=? AND slot IN ({','.join('?' * 3)})",
                    (id_station, *slots)).fetchone()
    if not r or (r[0] or 0) < MIN_SEEN or broken(con, id_station):   # une prise en panne y a longtemps compté comme libre
        return None
    return {"seen": r[0], "free_share": round(r[1] / r[0], 2), "weekend": bool(base), "hour": local.hour}


def busy_line(b: dict | None) -> str | None:
    if not b:
        return None
    n = round(b["free_share"] * 10)
    when = f"vers {b['hour']} h, {'le week-end' if b['weekend'] else 'en semaine'}"
    return (f"une prise presque toujours libre {when}" if n >= 9 else f"rarement une prise libre {when}" if n <= 2
            else f"une prise libre {n} fois sur 10 {when}")


def prune(con, now: datetime) -> None:
    con.execute("DELETE FROM pdc_event WHERE at < ? OR datetime(at) IS NULL", ((now - timedelta(days=KEEP_DAYS)).isoformat(),))
    con.commit()


__all__ = ["when", "record", "history", "penalty", "lines", "note_busy", "busy", "busy_line", "prune"]
