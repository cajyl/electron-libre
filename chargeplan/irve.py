"""Import de la base nationale IRVE (statique, dynamique, tarifs).

Gère les deux générations de schéma :
- v2.3.1 (la base publiée, vérifié le 6/12/2026) : `coordonneesXY` + `consolidated_latitude/longitude`,
  `puissance_nominale`, `tarification` en texte libre ;
- v3 (AFIR, schéma en version de travail `v3.0.0-alpha.1` le 6/12/2026, base pas encore publiée sous ce
  format) : `station_latitude/longitude`, `puissance_nominale_kw`, `tarif_ids` + fichier tarifs OCPI.
Tarifs structurés : jeu QualiCharge (`6818bce2d9af175f6e01a1b2`), importé par `import_qualicharge_tariffs`.
Les URLs sont résolues à l'exécution via l'API data.gouv.fr, ou fixées dans la config.

Volumes réels (6/12/2026) : statique 130 Mo, 181 000 points, 53 800 stations, import en ~3 s ;
dynamique 10 Mo, 140 000 états.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import logging
import math
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from . import db, net, observatory
from .pricing import ELEMENTS_MAX, check_element

log = logging.getLogger(__name__)
csv.field_size_limit(sys.maxsize)

# Base nationale consolidée et dédoublonnée du Point d'accès national (transport.data.gouv.fr).
# L'ancienne consolidation de data.gouv.fr (5448d3e0c751df01f85d0572) servait de repli : elle n'est plus mise
# à jour à partir du 1/1/2027 et sera supprimée le 31/12/2026 (fiche data.gouv.fr consultée le 6/12/2026).
# Le schéma v3, avec les tarifs obligatoires, doit remplacer la v2 en juin 2027.
DEFAULT_DATASETS = ["685965d0ab901919e14a4a1b"]
DATAGOUV_API = "https://www.data.gouv.fr/api/1/datasets/{}/"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# Résolution des ressources
# --------------------------------------------------------------------------


# Ressources du jeu de données qui ne sont PAS des bornes (rapports, documentation, doublons...)
_NOT_DATA = ("rapport", "documentation", "non dédoublonn", "non dedoublonn", "liste des", "geojson", "suivi")


def classify_resource(res: dict) -> str | None:
    """statique | dynamique | tarifs | None.

    Le schéma déclaré fait foi : sur data.gouv.fr, le jeu « Base nationale » contient aussi un
    « Rapport de consolidation - données statique » (CSV, sans schéma) qu'il ne faut surtout pas
    prendre pour la base elle-même.
    """
    schema = ((res.get("schema") or {}).get("name") or "").lower()
    title = (res.get("title") or "").lower()
    fmt = (res.get("format") or "").lower()
    url = (res.get("url") or "").lower()
    if fmt not in ("csv", "csv.gz", "") and not url.endswith((".csv", ".csv.gz")):
        return None
    if any(w in title for w in _NOT_DATA):
        return None
    if schema:
        if "irve" not in schema:
            return None
        for kind in ("dynamique", "tarif", "statique"):
            if kind in schema:
                return "tarifs" if kind == "tarif" else kind
        return None
    if "dynamique" in title or "dynamic" in title:
        return "dynamique"
    if "tarif" in title:
        return "tarifs"
    if "statique" in title or "consolid" in title or "static" in title:
        return "statique"
    return None


def resolve_sources(datasets: list[str] | None = None, client: httpx.Client | None = None) -> dict[str, str]:
    """Renvoie {"statique": url, "dynamique": url, "tarifs": url} (clés présentes si trouvées)."""
    client = client or net.client(timeout=60, follow_redirects=True)
    out: dict[str, tuple[str, str]] = {}
    for ds in datasets or DEFAULT_DATASETS:
        try:
            meta = client.get(DATAGOUV_API.format(ds)).raise_for_status().json()
        except Exception as e:  # noqa: BLE001
            log.warning("jeu de données %s injoignable : %s", ds, e)
            continue
        for res in meta.get("resources", []):
            kind = classify_resource(res)
            if not kind:
                continue
            # à type égal, une ressource qui déclare le schéma IRVE passe devant une ressource devinée au titre
            rank = (bool((res.get("schema") or {}).get("name")), res.get("last_modified") or "")
            if kind in out and out[kind][0] >= rank:
                continue
            out[kind] = (rank, res.get("latest") or res["url"])
        if "statique" in out:
            break
    return {k: v[1] for k, v in out.items()}


MAX_DOWNLOAD = 1 << 30  # 1 Go : la base nationale fait 130 Mo (12/2026) ; au-delà, quelque chose ne va pas


def download(url: str, dest: Path, client: httpx.Client | None = None, max_bytes: int = MAX_DOWNLOAD) -> Path:
    client = client or net.client(timeout=300, follow_redirects=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        with client.stream("GET", url) as r:
            r.raise_for_status()
            got = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    got += len(chunk)
                    if got > max_bytes:  # le disque du serveur ne se remplit pas pour un fichier anormal
                        raise ValueError(f"fichier de plus de {max_bytes >> 20} Mo : téléchargement arrêté")
                    f.write(chunk)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(dest)
    return dest


def _open_text(path: Path):
    with open(path, "rb") as fh:
        raw = fh.read(2)
    if raw == b"\x1f\x8b":
        return io.TextIOWrapper(gzip.open(path), encoding="utf-8-sig", newline="")
    return open(path, encoding="utf-8-sig", newline="")


def _reader(fh):
    sample = fh.readline(65536)   # la ligne d'en-tête seule : un texte plein de « ; » faisait refuser tout le fichier
    fh.seek(0)
    delim = ";" if sample.count(";") > sample.count(",") else ","
    return csv.DictReader(fh, delimiter=delim)


# --------------------------------------------------------------------------
# Normalisation d'une ligne statique
# --------------------------------------------------------------------------


def _b(v) -> bool | None:
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in ("true", "1", "vrai", "oui", "yes", "t"):
        return True
    if s in ("false", "0", "faux", "non", "no", "f"):
        return False
    return None


def _fl(v) -> float | None:
    try:
        x = float(str(v)[:40].replace(",", ".").strip())
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _kw(v) -> float | None:
    x = _fl(v)
    if x is None:
        return None
    # erreurs fréquentes : puissance saisie en W
    if x > 1000:
        x = x / 1000.0
    return x


def phone(text) -> str | None:
    """Le numéro de l'assistance, prêt à appeler (« +33… »). La base l'écrit de trente façons (« tel:+33-4-… », « +33(0)4… »,
    « 3,34E+10 » passé par un tableur) : ce qui ne donne pas un numéro complet n'en est pas un."""
    raw = str(text or "")[:60]
    if re.search(r"[eE]\+?\d", raw):
        return None
    d = re.sub(r"\D", "", raw.replace("(0)", ""))
    abroad = "+" in raw or d.startswith("00")
    d = d.removeprefix("00") if d.startswith("00") else d
    if d.startswith("33") and len(d) in (11, 12):
        d = d[2:].removeprefix("0")
    elif abroad:
        return f"+{d}" if 8 <= len(d) <= 15 and not d.startswith("33") else None
    elif len(d) == 10 and d.startswith("0"):
        d = d[1:]
    return f"+33{d}" if len(d) == 9 and d[0] != "0" else None


def phone_label(number: str | None) -> str | None:
    """« 04 00 00 00 00 » : un numéro français comme on le lit, un autre tel quel."""
    if not number or not number.startswith("+33"):
        return number
    d = "0" + number[3:]
    return " ".join(d[i:i + 2] for i in range(0, 10, 2))


def _cap(v, n: int):
    """Un texte de la base nationale coupé à n caractères (les autres valeurs passent telles quelles)."""
    return v[:n] if isinstance(v, str) else v


def normalize_static_row(row: dict) -> dict | None:
    v3 = "station_latitude" in row
    if v3:
        lat, lon = _fl(row.get("station_latitude")), _fl(row.get("station_longitude"))
        power = _kw(row.get("puissance_nominale_kw"))
        updated = row.get("horodatage_maj")
        tariff_text = None
        try:
            tarif_ids = json.loads(row.get("tarif_ids") or "[]")
        except json.JSONDecodeError:
            tarif_ids = []
    else:
        lat = _fl(row.get("consolidated_latitude"))
        lon = _fl(row.get("consolidated_longitude"))
        if lat is None or lon is None:
            xy = (row.get("coordonneesXY") or "").strip("[] ")
            parts = [p for p in xy.split(",") if p.strip()]
            if len(parts) == 2:
                lon, lat = _fl(parts[0]), _fl(parts[1])
        power = _kw(row.get("puissance_nominale"))
        updated = row.get("date_maj")
        tariff_text = row.get("tarification")
        tarif_ids = []
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    # coordonnées inversées (erreur classique) : la France métropolitaine a lat 41..52, lon -5..10
    if 41 <= lon <= 52 and -5.5 <= lat <= 10:
        lat, lon = lon, lat
    t2, ccs = _b(row.get("prise_type_2")), _b(row.get("prise_type_combo_ccs"))
    chademo, ef = _b(row.get("prise_type_chademo")), _b(row.get("prise_type_ef"))
    ac = _b(row.get("courant_ac")) if v3 else None
    dc = _b(row.get("courant_dc")) if v3 else None
    if ac is None:
        ac = bool(t2 or ef)
    if dc is None:
        dc = bool(ccs or chademo)
    id_station = (row.get("id_station_itinerance") or "").strip()
    id_pdc = (row.get("id_pdc_itinerance") or "").strip()
    name = (row.get("nom_station") or "").strip()
    if not id_station or id_station.lower() in ("non concerné", "non concerne"):
        id_station = f"LOC:{round(lat, 4)}:{round(lon, 4)}:{name[:20]}"
    if not id_pdc or id_pdc.lower() in ("non concerné", "non concerne"):
        id_pdc = f"{id_station}#{row.get('id_pdc_local') or ''}#{power}#{t2}{ccs}"
    # textes bornés (revue de sécurité du 16/12/2026) : la base nationale n'en limite aucun, et un texte de plusieurs
    # milliers de caractères faisait tourner les expressions régulières des prix et des adresses plus d'une minute
    return {
        "id_station": id_station[:100],
        "id_pdc": id_pdc[:120],
        "name": name[:200],
        "address": (row.get("adresse_station") or "").strip()[:300],
        "operator": (row.get("nom_operateur") or "").strip()[:120],
        "enseigne": (row.get("nom_enseigne") or "").strip()[:120],
        "lat": lat,
        "lon": lon,
        "power_kw": power or 0.0,
        "ac": bool(ac),
        "dc": bool(dc),
        "t2": bool(t2),
        "ccs": bool(ccs),
        "chademo": bool(chademo),
        "ef": bool(ef),
        "cable_t2": _b(row.get("cable_t2_attache")),
        "access": _cap(row.get("condition_acces"), 200),
        "hours": _cap(row.get("horaires"), 300),
        "payment_cb": _b(row.get("paiement_cb")),
        "free": _b(row.get("gratuit")),
        "tariff_text": (tariff_text or "").strip()[:300] or None,
        "tarif_ids": tarif_ids,
        "updated": updated,
        "commissioned": row.get("date_mise_en_service"),
        "phone": phone(row.get("telephone_operateur")),
        "source": "irve_v3" if v3 else "irve_v2",
    }


# --------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------


PDC_COLS = "id_pdc, id_station, power_kw, ac, dc, t2, ccs, chademo, ef, cable_t2, tarif_ids, tariff_text"


class ImportRefused(RuntimeError):
    """Fichier téléchargé suspect : on garde la base actuelle plutôt que de l'écraser."""


# ce que tu as noté sur une borne, à emporter quand son opérateur la renumérote
KEPT = ("favorite", "my_tariff", "checkin", "charge_history", "charge_session", "station_busy")


def _renumbered(con: sqlite3.Connection, stations: dict[str, dict]) -> dict[str, str]:
    """Les bornes à toi qui ont changé d'identifiant : l'ancien, absent du nouveau fichier, et le seul identifiant jamais vu du même
    opérateur à moins d'une trentaine de mètres. Dans le doute (deux possibles, un autre opérateur), rien ne bouge."""
    mine = {r[0] for t in KEPT for r in con.execute(f"SELECT DISTINCT id_station FROM {t} WHERE id_station IS NOT NULL")}
    lost = [r for i in mine - stations.keys() for r in con.execute("SELECT * FROM station WHERE id_station=?", (i,))]
    out = {}
    for r in lost:
        same = [s["id_station"] for s in stations.values() if abs(s["lat"] - r["lat"]) < 0.0003 and abs(s["lon"] - r["lon"]) < 0.0004
                and s["operator"] == r["operator"]
                and not con.execute("SELECT 1 FROM station WHERE id_station=?", (s["id_station"],)).fetchone()]
        if len(same) == 1:
            out[r["id_station"]] = same[0]
    # deux anciennes pour une seule nouvelle : impossible de dire laquelle, chacune garde ce qu'elle a
    return {old: new for old, new in out.items() if list(out.values()).count(new) == 1}


def import_static(con: sqlite3.Connection, path: Path, prune: bool = True, min_ratio: float = 0.6) -> dict:
    """Importe la base statique. Refuse un fichier qui ferait fondre la base (`min_ratio`).

    Le 6/12/2026, la résolution automatique pointait vers le rapport de consolidation (un CSV
    de 750 Ko sans aucune borne) : sans ce garde-fou, l'import de la nuit vidait la base.
    """
    run = _now()
    stations: dict[str, dict] = {}
    # les points partent par paquets dans une table d'attente : gardés en mémoire, les 181 000 faisaient un pic de 572 Mo
    con.execute("DROP TABLE IF EXISTS temp.pdc_new")
    con.execute("CREATE TEMP TABLE pdc_new AS SELECT * FROM pdc WHERE 0")
    packet: list[tuple] = []
    n_pdc = skipped = 0

    def store():
        con.executemany(f"INSERT INTO temp.pdc_new({PDC_COLS}) VALUES({','.join('?' * 12)})", packet)
        con.commit()
        packet.clear()
    with _open_text(path) as fh:
        reader = _reader(fh)
        cols = set(reader.fieldnames or [])
        if not cols & {"id_pdc_itinerance", "coordonneesXY", "station_latitude", "consolidated_latitude"}:
            raise ImportRefused(f"{path.name} ne ressemble pas à la base IRVE statique (colonnes : "
                                f"{', '.join(sorted(cols)[:6])}...)")
        for row in reader:
            n = normalize_static_row(row)
            if n is None:
                skipped += 1
                continue
            n_pdc += 1
            packet.append((n["id_pdc"], n["id_station"], n["power_kw"], n["ac"], n["dc"], n["t2"], n["ccs"], n["chademo"], n["ef"],
                           n["cable_t2"], json.dumps(n["tarif_ids"]), n["tariff_text"]))
            if len(packet) >= 2000:
                store()
            s = stations.get(n["id_station"])
            if s is None:
                s = stations[n["id_station"]] = {**n, "max_kw": 0.0, "max_ac_kw": 0.0, "max_dc_kw": 0.0,
                                                 "n_pdc": 0, "tarif_set": set(), "texts": set()}
            s["n_pdc"] += 1
            s["max_kw"] = max(s["max_kw"], n["power_kw"])
            if n["dc"]:
                s["max_dc_kw"] = max(s["max_dc_kw"], n["power_kw"])
            if n["ac"]:
                s["max_ac_kw"] = max(s["max_ac_kw"], min(n["power_kw"], 43.0))
            for k in ("ac", "dc", "t2", "ccs", "chademo"):
                s[k] = s[k] or n[k]
            s["tarif_set"].update(n["tarif_ids"])
            if n["tariff_text"]:
                s["texts"].add(n["tariff_text"])
            if (n["updated"] or "") > (s["updated"] or ""):
                s["updated"] = n["updated"]

    store()
    before = con.execute("SELECT COUNT(*) FROM station").fetchone()[0]
    if prune and before >= 1000 and len(stations) < before * min_ratio:
        raise ImportRefused(f"{len(stations)} stations dans le fichier contre {before} en base : "
                            "import refusé, la base actuelle est conservée")

    moved = _renumbered(con, stations)
    cur = con.cursor()
    try:
        for old, new in moved.items():
            for t in KEPT:
                cur.execute(f"UPDATE OR IGNORE {t} SET id_station=? WHERE id_station=?", (new, old))
            cur.execute("DELETE FROM favorite WHERE id_station=?", (old,))     # la nouvelle y était déjà
            # le retour noté sur une seule prise la suit aussi, quand la borne n'en a qu'une
            was, now = ([r[0] for r in cur.execute(f"SELECT id_pdc FROM {t} WHERE id_station=?", (i,))] for t, i in (("pdc", old), ("temp.pdc_new", new)))
            if len(was) == len(now) == 1:
                cur.execute("UPDATE checkin SET id_pdc=? WHERE id_pdc=?", (now[0], was[0]))
        for s in stations.values():
            cur.execute(
                """INSERT INTO station(id_station, name, address, operator, enseigne, lat, lon, max_kw, max_ac_kw,
                       max_dc_kw, has_ac, has_dc, has_t2, has_ccs, has_chademo, n_pdc, access, hours, payment_cb,
                       free, tariff_text, tarif_ids, static_updated, commissioned, source, import_run, phone)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id_station) DO UPDATE SET name=excluded.name, address=excluded.address,
                       operator=excluded.operator, enseigne=excluded.enseigne, lat=excluded.lat, lon=excluded.lon,
                       max_kw=excluded.max_kw, max_ac_kw=excluded.max_ac_kw, max_dc_kw=excluded.max_dc_kw,
                       has_ac=excluded.has_ac, has_dc=excluded.has_dc, has_t2=excluded.has_t2,
                       has_ccs=excluded.has_ccs, has_chademo=excluded.has_chademo, n_pdc=excluded.n_pdc,
                       access=excluded.access, hours=excluded.hours, payment_cb=excluded.payment_cb,
                       free=excluded.free, tariff_text=excluded.tariff_text, tarif_ids=excluded.tarif_ids,
                       static_updated=excluded.static_updated, commissioned=excluded.commissioned,
                       source=excluded.source, import_run=excluded.import_run, phone=excluded.phone""",
                (s["id_station"], s["name"], s["address"], s["operator"], s["enseigne"], s["lat"], s["lon"],
                 s["max_kw"], s["max_ac_kw"], s["max_dc_kw"], s["ac"], s["dc"], s["t2"], s["ccs"], s["chademo"],
                 s["n_pdc"], s["access"], s["hours"], s["payment_cb"], s["free"],
                 " | ".join(sorted(s["texts"]))[:1000] or None, json.dumps(sorted(s["tarif_set"])),
                 s["updated"], s["commissioned"], s["source"], run, s["phone"]),
            )
        if prune:
            cur.execute("DELETE FROM station WHERE import_run IS NOT ?", (run,))
        cur.execute("DELETE FROM station_rtree")
        cur.execute("INSERT INTO station_rtree SELECT id, lon, lon, lat, lat FROM station")
        cur.execute("DELETE FROM pdc")
        cur.execute(f"INSERT OR REPLACE INTO pdc({PDC_COLS}) SELECT {PDC_COLS} FROM temp.pdc_new ORDER BY rowid")
        cur.execute("DROP TABLE temp.pdc_new")
        con.commit()
    except Exception:
        con.rollback()
        raise
    if moved:
        log.info("bornes renumérotées par leur opérateur : %d", len(moved))
    return {"stations": len(stations), "pdc": n_pdc, "ignorées": skipped, "renumérotées": len(moved)}


def import_dynamic(con: sqlite3.Connection, path: Path, clock: datetime | None = None) -> dict:
    now = _now()
    clock = datetime.now(timezone.utc) if clock is None else clock
    rows = []
    with _open_text(path) as fh:
        for r in _reader(fh):
            pid = (r.get("id_pdc_itinerance") or "").strip()
            if not pid:
                continue
            # une seule écriture des dates (le fichier en a plusieurs) ; illisible ou à venir : la ligne ne change rien,
            # sinon un point daté de 9999 ne bougerait plus jamais (revue du 23/12/2026)
            at = observatory.when(r.get("horodatage"), clock)
            rows.append((pid, r.get("etat_pdc"), r.get("occupation_pdc"), at.isoformat(timespec="seconds") if at else None,
                         r.get("etat_prise_type_2"), r.get("etat_prise_type_combo_ccs"),
                         r.get("etat_prise_type_chademo"), now))
    observatory.record(con, rows)
    # les dates gardées par une version d'avant (« ...Z », heure locale) se comparent en texte à celles-ci : à date égale, la
    # ligne neuve était refusée, et des milliers de bornes libres passaient pour muettes (contre-relecture du 24/12/2026)
    con.execute("UPDATE dyn SET horodatage=strftime('%Y-%m-%dT%H:%M:%S+00:00', horodatage) WHERE horodatage NOT LIKE '____-__-__T__:__:__+00:00'")
    con.executemany(
        """INSERT INTO dyn VALUES(?1,?2,?3,?4,?5,?6,?7,?8)
           ON CONFLICT(id_pdc) DO UPDATE SET etat=excluded.etat, occupation=excluded.occupation,
             horodatage=excluded.horodatage, etat_t2=excluded.etat_t2, etat_ccs=excluded.etat_ccs,
             etat_chademo=excluded.etat_chademo, fetched_at=excluded.fetched_at
           WHERE (excluded.horodatage >= COALESCE(dyn.horodatage, '') OR dyn.horodatage > ?9)
             AND (excluded.horodatage, excluded.etat, excluded.occupation, excluded.etat_t2, excluded.etat_ccs, excluded.etat_chademo)
              IS NOT (dyn.horodatage, dyn.etat, dyn.occupation, dyn.etat_t2, dyn.etat_ccs, dyn.etat_chademo)""",
        [(*r, f"{clock + timedelta(days=1):%Y-%m-%dT%H:%M:%S}") for r in rows],
    )
    # `fetched_at` dit « encore au fichier », même quand le fichier redonne un état plus ancien que le nôtre
    con.executemany("UPDATE dyn SET fetched_at=? WHERE id_pdc=?", [(now, r[0]) for r in rows if r[3]])
    if len(rows) > 1000 or not con.execute("SELECT 1 FROM dyn LIMIT 1 OFFSET 1000").fetchone():
        if newest := max((r[3] for r in rows if r[3]), default=None):
            db.set_meta(con, "dyn:newest", newest)   # le fichier peut se télécharger très bien et ne plus bouger
        db.set_meta(con, "dyn:last_import", now)   # un fichier presque vide ne rend pas tout le pays muet
    con.commit()
    return {"pdc": len(rows)}


def import_tariffs(con: sqlite3.Connection, path: Path) -> dict:
    rows, bad = [], set()
    with _open_text(path) as fh:
        for r in _reader(fh):
            try:
                restr, comps = r.get("restrictions") or "{}", r.get("price_components") or "[]"
                check_element(json.loads(restr), json.loads(comps))
                i = int(r["element_index"])
                if not r["tarif_id"] or not 0 <= i < 100_000:
                    raise ValueError("tarif sans nom ou numéro d'élément impossible")
                rows.append((r["tarif_id"], i, restr, comps, _fl(r.get("min_price")), _fl(r.get("max_price")),
                             r.get("start_date_time"), r.get("end_date_time"), r.get("horodatage_maj_tarif")))
            except (ValueError, TypeError, OverflowError, RecursionError):
                bad.add(r.get("tarif_id"))   # un créneau illisible : le tarif entier est faux sans lui
    rows = [r for r in rows if r[0] not in bad]
    con.executemany("INSERT OR REPLACE INTO tariff VALUES(?,?,?,?,?,?,?,?,?)", rows)
    con.commit()
    return {"éléments": len(rows), "illisibles": len(bad)}


# ---------------------------------------------------------------- tarifs QualiCharge
# Jeu data.gouv.fr 6818bce2d9af175f6e01a1b2 (Licence Ouverte), fichier « qualicharge-irve-tarifs » : un tarif
# OCPI complet par ligne (colonne `raw`), et la liste des points concernés (`id_pdc_itinerance`, en JSON).
# Mesuré le 7/12/2026 : 6 744 tarifs, surtout Monta, Tesla, Power Dot, Engie Vianeo, Electra, Ionity, Lidl.
QUALICHARGE_DATASET = "6818bce2d9af175f6e01a1b2"
QUALICHARGE_TITLE = "qualicharge-irve-tarifs"


def qualicharge_url(client=None) -> str | None:
    client = client or net.client(timeout=30, follow_redirects=True)
    try:
        d = client.get(f"https://www.data.gouv.fr/api/1/datasets/{QUALICHARGE_DATASET}/").raise_for_status().json()
    except Exception as e:  # noqa: BLE001
        log.warning("jeu QualiCharge injoignable : %s", e)
        return None
    for r in d.get("resources", []):
        if (r.get("title") or "").strip().lower() == QUALICHARGE_TITLE:
            return r.get("url")
    return None


_ID = re.compile(r"[^\s\ud800-\udfff]{1,120}")   # un point de charge : borné comme à l'import des bornes, et enregistrable
_GRACE = re.compile(r"(\d{1,3})\s*minutes?\s*(?:after charging ends|après la fin de la recharge|de branchement après la fin de charge)", re.I)


def qc_grace(raw: dict) -> float | None:
    """« Idle fee starts 30 minutes after charging ends » : le délai avant les frais d'attente n'est écrit qu'en toutes lettres."""
    for a in raw.get("tariff_alt_text") or []:
        m = _GRACE.search(str(a.get("text") or "")[:600]) if isinstance(a, dict) else None
        if m:
            return float(m.group(1))
    return None


def _qc_elements(raw: dict) -> tuple[list[tuple[str, str]], bool, float]:
    """(éléments prêts à écrire, prix sûrs, prix du kWh le plus cher). ValueError si le tarif ne peut pas être calculé."""
    els, sure, top, grace = [], True, 0.0, qc_grace(raw)
    if len(raw["elements"]) > ELEMENTS_MAX:
        raise ValueError("trop d'éléments")
    for el in raw["elements"]:
        restr, comps = el.get("restrictions") or {}, []
        for c in el.get("price_components") or []:
            if isinstance(c.get("price"), bool) or not isinstance(c.get("price"), (int, float)):
                raise ValueError("prix illisible")
            ttc, ok = qc_price_ttc(raw, c)
            sure &= ok
            # seulement ce qu'on relit : le reste de la ligne vient de n'importe qui
            comps.append({"type": str(c.get("type"))[:20], "price": round(ttc, 5), "step_size": _fl(c.get("step_size")),
                          **({"grace_min": grace} if grace and c.get("type") == "PARKING_TIME" else {})})
            if c.get("type") == "ENERGY":
                top = max(top, ttc)
        check_element(restr, comps)
        els.append((json.dumps(restr), json.dumps(comps)))
    if not els:
        raise ValueError("tarif vide")
    return els, sure, top


def _qc_total(v) -> float | None:
    if isinstance(v, dict):
        v, ht = _fl(v.get("incl_vat")), _fl(v.get("excl_vat"))
        v = v if v is not None else ht * 1.2 if ht is not None else None
    v = _fl(v)
    return v if v is not None and v >= 0 else None


def qc_price_ttc(raw: dict, comp: dict) -> tuple[float, bool]:
    """Prix TTC d'un composant et « sûr ou pas ». OCPI donne les prix hors taxe sauf `tax_included`.

    Vérifié le 7/12/2026 sur des prix connus : Ionity 0,4542 HT + 20 % = 0,545 (0,55 affichés), Fastned 0,5083 HT
    = 0,61, Monta 0,2333 HT = 0,28, Lidl `tax_included` = 0,29 et 0,39 tels quels.
    """
    ti = str(raw.get("tax_included") or "").strip().upper()
    price = float(comp.get("price") or 0)
    if ti in ("YES", "TRUE"):
        return price, True
    if comp.get("vat") is not None:
        return price * (1 + float(comp["vat"]) / 100), True
    if ti in ("NO", "FALSE"):
        return price * 1.2, True
    return price, False  # ni TVA ni mention (Power Dot : prix ronds, TTC probables) : pris tel quel, moins sûr


def _when(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def import_qualicharge_tariffs(con: sqlite3.Connection, path: Path, now: datetime | None = None, min_ratio: float = 0.6) -> dict:
    """Charge les tarifs en vigueur et les rattache à chaque point de charge (table `pdc_tariff`).

    Tout est lu et vérifié avant de toucher à la base : le 23/12/2026, une page d'erreur à la place du fichier, ou une seule ligne
    mal formée, effaçait les prix de 46 000 points jusqu'à la nuit suivante. Plusieurs tarifs pour un point : le paiement à l'acte
    d'abord, puis le plus récent, puis le plus cher (12 000 points sur 46 000 en ont plusieurs)."""
    now = now or datetime.now(timezone.utc)
    csv.field_size_limit(10 ** 9)
    tariffs: list[tuple] = []
    best: dict[str, tuple[tuple, int]] = {}
    skipped = broken = unsure = 0
    with _open_text(path) as fh:
        for r in csv.DictReader(fh):
            try:
                raw = json.loads(r["raw"])
                pdcs = json.loads(r.get("id_pdc_itinerance") or "[]")
                start = _when(r.get("start") or raw.get("start_date_time"))
                end = _when(r.get("end") or raw.get("end_date_time"))
                if (end and end <= now) or (start and start > now) or (raw.get("currency") or "EUR") != "EUR":
                    skipped += 1
                    continue
                els, sure, top = _qc_elements(raw)
                tid, mn, mx = str(raw.get("id"))[:80], _qc_total(raw.get("min_price")), _qc_total(raw.get("max_price"))
                updated = raw["last_updated"][:40] if isinstance(raw.get("last_updated"), str) else None
                (tid + (updated or "") + "".join(a + b for a, b in els)).encode()   # ce qui ne s'écrit pas n'entre pas
                pdcs = [p for p in pdcs if isinstance(p, str) and _ID.fullmatch(p)] if isinstance(pdcs, list) else []
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                broken += 1
                continue
            unsure += not sure
            since = start.isoformat() if start else ""
            key = (raw.get("type") == "AD_HOC_PAYMENT", since, updated or "", round(top, 4))
            n = len(tariffs)
            tariffs.append((f"qc:{tid}:{n}", els, mn, mx, since or None, end.isoformat() if end else None, updated))
            for pdc in pdcs:
                if pdc not in best or key > best[pdc][0]:
                    best[pdc] = (key, n)
    before = con.execute("SELECT COUNT(*) FROM pdc_tariff WHERE source='qualicharge'").fetchone()[0]
    if not best or len(best) < before * min_ratio:
        raise ImportRefused(f"{len(best)} points tarifés dans le fichier contre {before} en base : import refusé, les prix d'hier sont gardés")
    kept = {n for _, n in best.values()}
    try:
        con.execute("DELETE FROM tariff WHERE tarif_id LIKE 'qc:%'")
        con.executemany("INSERT INTO tariff VALUES(?,?,?,?,?,?,?,?,?)",
                        [(tid, i, restr, comps, mn, mx, st, en, up) for n in sorted(kept) for tid, els, mn, mx, st, en, up in [tariffs[n]]
                         for i, (restr, comps) in enumerate(els)])
        con.execute("DELETE FROM pdc_tariff WHERE source='qualicharge'")
        con.executemany("INSERT OR REPLACE INTO pdc_tariff(id_pdc, tarif_id, source) VALUES(?,?,'qualicharge')",
                        [(pdc, tariffs[n][0]) for pdc, (_, n) in best.items()])
        con.commit()
    except Exception:
        con.rollback()
        raise
    known = con.execute("SELECT COUNT(*) FROM pdc_tariff t JOIN pdc p ON p.id_pdc=t.id_pdc").fetchone()[0]
    return {"tarifs": len(tariffs), "points": len(best), "points de notre base": known, "écartés": skipped, "illisibles": broken,
            "TVA incertaine": unsure}


_SOURCES: dict = {"at": 0.0, "key": None, "urls": {}}


def cached_sources(datasets: list[str] | None = None, max_age_s: float = 6 * 3600) -> dict[str, str]:
    """Les URLs changent rarement : une requête à data.gouv.fr toutes les 6 h suffit."""
    import time
    key = tuple(datasets or DEFAULT_DATASETS)
    if _SOURCES["key"] != key or time.time() - _SOURCES["at"] > max_age_s or "statique" not in _SOURCES["urls"]:
        found = resolve_sources(list(key))
        if found:
            _SOURCES.update(at=time.time(), key=key, urls=found)
        return found
    return dict(_SOURCES["urls"])


def fetch(data_dir: Path, kinds=("statique", "dynamique", "tarifs"), urls: dict | None = None,
          datasets: list[str] | None = None) -> dict:
    """Résout les sources et télécharge les fichiers, sans toucher à la base : appelable dans un fil à part
    (revue d'usage du 16/12/2026 : 130 Mo téléchargés dans la boucle principale, serveur muet 30 s).

    Rend {type: {"path": fichier, "loader": import à faire}} ou {type: {"error": texte}} ; `load` fait les imports."""
    urls = {**(cached_sources(datasets) if not urls or any(k not in urls for k in kinds) else {}),
            **(urls or {})}
    out: dict = {}
    for kind in kinds:
        url, loader = urls.get(kind), kind
        if not url and kind == "tarifs":
            # pas de fichier tarifs dans le jeu du PAN (schéma 2.3.1) : les tarifs viennent du jeu QualiCharge
            url, loader = urls.get("qualicharge") or qualicharge_url(), "qualicharge"
        if not url:
            out[kind] = {"error": "source introuvable"}
            continue
        dest = Path(data_dir) / f"irve_{kind}.csv"
        try:
            download(url, dest)
            out[kind] = {"path": dest, "loader": loader}
        except Exception as e:  # noqa: BLE001
            log.warning("téléchargement %s : %s", kind, e)
            out[kind] = {"error": f"erreur : {e}"}
    return out


def load(con: sqlite3.Connection, fetched: dict) -> dict:
    """Importe ce que `fetch` a téléchargé (dans le fil de la base). Rend le compte rendu de chaque type."""
    loaders = {"statique": import_static, "dynamique": import_dynamic, "tarifs": import_tariffs,
               "qualicharge": import_qualicharge_tariffs}
    report = {}
    for kind, f in fetched.items():
        if "error" in f:
            report[kind] = f["error"]
            continue
        try:
            report[kind] = loaders[f["loader"]](con, f["path"])
            db.set_meta(con, f"imported:{kind}", datetime.now(timezone.utc).isoformat(timespec="seconds"))
        except Exception as e:  # noqa: BLE001
            con.rollback()   # rien d'à moitié écrit : la prochaine écriture du serveur l'aurait validé
            if isinstance(e, ImportRefused):
                log.warning("import %s : %s", kind, e)
            else:
                log.exception("import %s", kind)
            report[kind] = f"erreur : {e}"
    return report


def load_apart(db_path: Path, fetched: dict, timeout_s: float = 600) -> dict:
    """`load` dans un processus à part : le serveur répond pendant l'import (sept secondes muettes chaque nuit, une toutes les 15 à
    60 min), et la mémoire est rendue à la fin. La base n'est prise que le temps de l'écriture."""
    job = {k: ({**f, "path": str(f["path"])} if "path" in f else f) for k, f in fetched.items()}
    try:
        p = subprocess.run([sys.executable, "-m", "chargeplan.irve", str(db_path)], input=json.dumps(job), capture_output=True,
                           text=True, timeout=timeout_s, check=False)
        if p.returncode == 0:
            return json.loads(p.stdout.strip().splitlines()[-1])
        why = (p.stderr.strip().splitlines() or [f"code {p.returncode}"])[-1]
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as e:
        why = str(e)
    log.error("import des bornes : %s", why[:300])
    return {k: f"erreur : import interrompu ({why[:150]})" for k in fetched}


def refresh(con: sqlite3.Connection, data_dir: Path, kinds=("statique", "dynamique", "tarifs"),
            urls: dict | None = None, datasets: list[str] | None = None) -> dict:
    """Téléchargement puis import, d'un bloc (ligne de commande, tests)."""
    return load(con, fetch(data_dir, kinds, urls, datasets))


if __name__ == "__main__":   # voir load_apart
    _fetched = {k: ({**f, "path": Path(f["path"])} if "path" in f else f) for k, f in json.loads(sys.stdin.read()).items()}
    print(json.dumps(load(db.connect(sys.argv[1]), _fetched), default=str))
