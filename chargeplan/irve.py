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
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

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
    client = client or httpx.Client(timeout=60, follow_redirects=True)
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
    client = client or httpx.Client(timeout=300, follow_redirects=True)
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
    raw = path.read_bytes()[:2]
    if raw == b"\x1f\x8b":
        return io.TextIOWrapper(gzip.open(path), encoding="utf-8-sig", newline="")
    return open(path, encoding="utf-8-sig", newline="")


def _reader(fh):
    sample = fh.read(65536)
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
        return float(str(v).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None


def _kw(v) -> float | None:
    x = _fl(v)
    if x is None:
        return None
    # erreurs fréquentes : puissance saisie en W
    if x > 1000:
        x = x / 1000.0
    return x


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
        "source": "irve_v3" if v3 else "irve_v2",
    }


# --------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------


class ImportRefused(RuntimeError):
    """Fichier téléchargé suspect : on garde la base actuelle plutôt que de l'écraser."""


def import_static(con: sqlite3.Connection, path: Path, prune: bool = True, min_ratio: float = 0.6) -> dict:
    """Importe la base statique. Refuse un fichier qui ferait fondre la base (`min_ratio`).

    Le 6/12/2026, la résolution automatique pointait vers le rapport de consolidation (un CSV
    de 750 Ko sans aucune borne) : sans ce garde-fou, l'import de la nuit vidait la base.
    """
    run = _now()
    stations: dict[str, dict] = {}
    pdcs: list[dict] = []
    skipped = 0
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
            pdcs.append(n)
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

    before = con.execute("SELECT COUNT(*) FROM station").fetchone()[0]
    if prune and before >= 1000 and len(stations) < before * min_ratio:
        raise ImportRefused(f"{len(stations)} stations dans le fichier contre {before} en base : "
                            "import refusé, la base actuelle est conservée")

    cur = con.cursor()
    try:
        for s in stations.values():
            cur.execute(
                """INSERT INTO station(id_station, name, address, operator, enseigne, lat, lon, max_kw, max_ac_kw,
                       max_dc_kw, has_ac, has_dc, has_t2, has_ccs, has_chademo, n_pdc, access, hours, payment_cb,
                       free, tariff_text, tarif_ids, static_updated, commissioned, source, import_run)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id_station) DO UPDATE SET name=excluded.name, address=excluded.address,
                       operator=excluded.operator, enseigne=excluded.enseigne, lat=excluded.lat, lon=excluded.lon,
                       max_kw=excluded.max_kw, max_ac_kw=excluded.max_ac_kw, max_dc_kw=excluded.max_dc_kw,
                       has_ac=excluded.has_ac, has_dc=excluded.has_dc, has_t2=excluded.has_t2,
                       has_ccs=excluded.has_ccs, has_chademo=excluded.has_chademo, n_pdc=excluded.n_pdc,
                       access=excluded.access, hours=excluded.hours, payment_cb=excluded.payment_cb,
                       free=excluded.free, tariff_text=excluded.tariff_text, tarif_ids=excluded.tarif_ids,
                       static_updated=excluded.static_updated, commissioned=excluded.commissioned,
                       source=excluded.source, import_run=excluded.import_run""",
                (s["id_station"], s["name"], s["address"], s["operator"], s["enseigne"], s["lat"], s["lon"],
                 s["max_kw"], s["max_ac_kw"], s["max_dc_kw"], s["ac"], s["dc"], s["t2"], s["ccs"], s["chademo"],
                 s["n_pdc"], s["access"], s["hours"], s["payment_cb"], s["free"],
                 " | ".join(sorted(s["texts"]))[:1000] or None, json.dumps(sorted(s["tarif_set"])),
                 s["updated"], s["commissioned"], s["source"], run),
            )
        if prune:
            cur.execute("DELETE FROM station WHERE import_run IS NOT ?", (run,))
        cur.execute("DELETE FROM station_rtree")
        cur.execute("INSERT INTO station_rtree SELECT id, lon, lon, lat, lat FROM station")
        cur.execute("DELETE FROM pdc")
        cur.executemany(
            "INSERT OR REPLACE INTO pdc(id_pdc, id_station, power_kw, ac, dc, t2, ccs, chademo, ef, cable_t2, "
            "tarif_ids, tariff_text) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            [(p["id_pdc"], p["id_station"], p["power_kw"], p["ac"], p["dc"], p["t2"], p["ccs"], p["chademo"],
              p["ef"], p["cable_t2"], json.dumps(p["tarif_ids"]), p["tariff_text"]) for p in pdcs],
        )
        con.commit()
    except Exception:
        con.rollback()
        raise
    return {"stations": len(stations), "pdc": len(pdcs), "ignorées": skipped}


def import_dynamic(con: sqlite3.Connection, path: Path) -> dict:
    now = _now()
    rows = []
    with _open_text(path) as fh:
        for r in _reader(fh):
            pid = (r.get("id_pdc_itinerance") or "").strip()
            if not pid:
                continue
            rows.append((pid, r.get("etat_pdc"), r.get("occupation_pdc"), r.get("horodatage"),
                         r.get("etat_prise_type_2"), r.get("etat_prise_type_combo_ccs"),
                         r.get("etat_prise_type_chademo"), now))
    con.executemany(
        """INSERT INTO dyn VALUES(?,?,?,?,?,?,?,?)
           ON CONFLICT(id_pdc) DO UPDATE SET etat=excluded.etat, occupation=excluded.occupation,
             horodatage=excluded.horodatage, etat_t2=excluded.etat_t2, etat_ccs=excluded.etat_ccs,
             etat_chademo=excluded.etat_chademo, fetched_at=excluded.fetched_at
           WHERE excluded.horodatage >= COALESCE(dyn.horodatage, '')""",
        rows,
    )
    con.commit()
    return {"pdc": len(rows)}


def import_tariffs(con: sqlite3.Connection, path: Path) -> dict:
    n = 0
    with _open_text(path) as fh:
        for r in _reader(fh):
            con.execute(
                "INSERT OR REPLACE INTO tariff VALUES(?,?,?,?,?,?,?,?,?)",
                (r["tarif_id"], int(r["element_index"]), r.get("restrictions") or "{}",
                 r.get("price_components") or "[]", _fl(r.get("min_price")), _fl(r.get("max_price")),
                 r.get("start_date_time"), r.get("end_date_time"), r.get("horodatage_maj_tarif")),
            )
            n += 1
    con.commit()
    return {"éléments": n}


# ---------------------------------------------------------------- tarifs QualiCharge
# Jeu data.gouv.fr 6818bce2d9af175f6e01a1b2 (Licence Ouverte), fichier « qualicharge-irve-tarifs » : un tarif
# OCPI complet par ligne (colonne `raw`), et la liste des points concernés (`id_pdc_itinerance`, en JSON).
# Mesuré le 7/12/2026 : 6 744 tarifs, surtout Monta, Tesla, Power Dot, Engie Vianeo, Electra, Ionity, Lidl.
QUALICHARGE_DATASET = "6818bce2d9af175f6e01a1b2"
QUALICHARGE_TITLE = "qualicharge-irve-tarifs"


def qualicharge_url(client=None) -> str | None:
    import httpx
    client = client or httpx.Client(timeout=30, follow_redirects=True)
    try:
        d = client.get(f"https://www.data.gouv.fr/api/1/datasets/{QUALICHARGE_DATASET}/").raise_for_status().json()
    except Exception as e:  # noqa: BLE001
        log.warning("jeu QualiCharge injoignable : %s", e)
        return None
    for r in d.get("resources", []):
        if (r.get("title") or "").strip().lower() == QUALICHARGE_TITLE:
            return r.get("url")
    return None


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


def import_qualicharge_tariffs(con: sqlite3.Connection, path: Path, now: datetime | None = None) -> dict:
    """Charge les tarifs en vigueur et les rattache à chaque point de charge (table `pdc_tariff`)."""
    now = now or datetime.now(timezone.utc)
    csv.field_size_limit(10 ** 9)
    best: dict[str, tuple[str, str]] = {}
    n_tariffs = skipped = unsure = 0
    con.execute("DELETE FROM tariff WHERE tarif_id LIKE 'qc:%'")
    with _open_text(path) as fh:
        for r in csv.DictReader(fh):
            try:
                raw = json.loads(r["raw"])
                pdcs = json.loads(r.get("id_pdc_itinerance") or "[]")
            except (ValueError, KeyError):
                skipped += 1
                continue
            start = _when(r.get("start") or raw.get("start_date_time"))
            end = _when(r.get("end") or raw.get("end_date_time"))
            if (end and end <= now) or (start and start > now) or (raw.get("currency") or "EUR") != "EUR":
                skipped += 1
                continue
            tid = "qc:" + str(raw.get("id"))
            sure = True
            for i, el in enumerate(raw.get("elements") or []):
                comps = []
                for c in el.get("price_components") or []:
                    ttc, ok = qc_price_ttc(raw, c)
                    sure &= ok
                    comps.append({**c, "price": round(ttc, 5)})
                mn, mx = raw.get("min_price"), raw.get("max_price")
                mn = (mn.get("incl_vat") or (mn.get("excl_vat") or 0) * 1.2) if isinstance(mn, dict) else mn
                mx = (mx.get("incl_vat") or (mx.get("excl_vat") or 0) * 1.2) if isinstance(mx, dict) else mx
                con.execute("INSERT OR REPLACE INTO tariff VALUES(?,?,?,?,?,?,?,?,?)",
                            (tid, i, json.dumps(el.get("restrictions") or {}), json.dumps(comps), _fl(mn), _fl(mx),
                             start.isoformat() if start else None, end.isoformat() if end else None,
                             raw.get("last_updated")))
            n_tariffs += 1
            unsure += not sure
            key = (start.isoformat() if start else "")
            for pdc in pdcs:
                if pdc not in best or key >= best[pdc][0]:
                    best[pdc] = (key, tid)
    con.execute("DELETE FROM pdc_tariff WHERE source='qualicharge'")
    con.executemany("INSERT OR REPLACE INTO pdc_tariff(id_pdc, tarif_id, source) VALUES(?,?,'qualicharge')",
                    [(pdc, tid) for pdc, (_, tid) in best.items()])
    con.commit()
    known = con.execute("SELECT COUNT(*) FROM pdc_tariff t JOIN pdc p ON p.id_pdc=t.id_pdc").fetchone()[0]
    return {"tarifs": n_tariffs, "points": len(best), "points de notre base": known, "écartés": skipped,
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
        except Exception as e:  # noqa: BLE001
            log.exception("import %s", kind)
            report[kind] = f"erreur : {e}"
    return report


def refresh(con: sqlite3.Connection, data_dir: Path, kinds=("statique", "dynamique", "tarifs"),
            urls: dict | None = None, datasets: list[str] | None = None) -> dict:
    """Téléchargement puis import, d'un bloc (ligne de commande, tests)."""
    return load(con, fetch(data_dir, kinds, urls, datasets))
