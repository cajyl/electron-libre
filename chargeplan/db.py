"""Stockage SQLite (un fichier par voiture, index spatial R*Tree intégré).

La base de la première voiture porte aussi ce qui est commun à toutes (`SHARED`) ; celle d'une autre voiture ne garde que
ce qui lui est propre et ouvre la première à côté, sous le nom `commun` : SQLite y trouve seul les tables qui manquent."""

from __future__ import annotations

import logging
import re
import math
import sqlite3
from pathlib import Path

log = logging.getLogger(__name__)

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS station (
    id INTEGER PRIMARY KEY,
    id_station TEXT UNIQUE NOT NULL,
    name TEXT, address TEXT, operator TEXT, enseigne TEXT,
    lat REAL NOT NULL, lon REAL NOT NULL,
    max_kw REAL, max_ac_kw REAL, max_dc_kw REAL,
    has_ac INTEGER, has_dc INTEGER, has_t2 INTEGER, has_ccs INTEGER, has_chademo INTEGER,
    n_pdc INTEGER, access TEXT, hours TEXT, payment_cb INTEGER, free INTEGER,
    tariff_text TEXT, tarif_ids TEXT,
    static_updated TEXT, commissioned TEXT, source TEXT, import_run TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS station_rtree USING rtree(id, min_lon, max_lon, min_lat, max_lat);

CREATE TABLE IF NOT EXISTS pdc (
    id_pdc TEXT PRIMARY KEY,
    id_station TEXT NOT NULL,
    power_kw REAL, ac INTEGER, dc INTEGER, t2 INTEGER, ccs INTEGER, chademo INTEGER, ef INTEGER,
    cable_t2 INTEGER, tarif_ids TEXT, tariff_text TEXT
);
CREATE INDEX IF NOT EXISTS pdc_station ON pdc(id_station);

CREATE TABLE IF NOT EXISTS dyn (
    id_pdc TEXT PRIMARY KEY,
    etat TEXT, occupation TEXT, horodatage TEXT,
    etat_t2 TEXT, etat_ccs TEXT, etat_chademo TEXT, fetched_at TEXT
);

-- observatoire (observatory.py) : seulement les changements d'état, et l'affluence des bornes qui te concernent
CREATE TABLE IF NOT EXISTS pdc_event (id_pdc TEXT NOT NULL, at TEXT NOT NULL, etat TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS pdc_event_pdc ON pdc_event(id_pdc, at);
CREATE TABLE IF NOT EXISTS station_busy (
    id_station TEXT, slot INTEGER, seen INTEGER NOT NULL, free INTEGER NOT NULL, last_hour TEXT,
    PRIMARY KEY (id_station, slot)
);

CREATE TABLE IF NOT EXISTS tariff (
    tarif_id TEXT, element_index INTEGER,
    restrictions TEXT, components TEXT, min_price REAL, max_price REAL,
    start_dt TEXT, end_dt TEXT, updated TEXT,
    PRIMARY KEY (tarif_id, element_index)
);

CREATE TABLE IF NOT EXISTS checkin (
    id INTEGER PRIMARY KEY,
    id_station TEXT NOT NULL,
    ts TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'ko', 'degrade', 'absent')),
    observed_kw REAL, price_seen TEXT, note TEXT, source TEXT DEFAULT 'moi'
);
CREATE INDEX IF NOT EXISTS checkin_station ON checkin(id_station, ts);

CREATE TABLE IF NOT EXISTS vehicle_state (
    ts TEXT PRIMARY KEY,
    soc REAL, autonomy_km REAL, available_kwh REAL,
    plug INTEGER, charge_state REAL, power_kw REAL, battery_temp REAL,
    mileage_km REAL, lat REAL, lon REAL, data_ts TEXT,
    outside_temp REAL, inside_temp REAL, hvac_status TEXT, charge_remaining_min REAL, gps_ts TEXT
);

CREATE TABLE IF NOT EXISTS alert_sent (key TEXT PRIMARY KEY, ts TEXT);

CREATE TABLE IF NOT EXISTS charge_session (
    id INTEGER PRIMARY KEY,
    start_ts TEXT NOT NULL, end_ts TEXT,
    id_station TEXT, station_name TEXT, lat REAL, lon REAL, dc INTEGER,
    start_soc REAL, last_soc REAL, last_ts TEXT, target_soc REAL,
    advice TEXT, target_notified INTEGER DEFAULT 0, full_notified INTEGER DEFAULT 0,
    kwh REAL, cost REAL, remind TEXT
);

CREATE TABLE IF NOT EXISTS reminder (
    key TEXT PRIMARY KEY, due_ts TEXT NOT NULL, title TEXT, body TEXT, priority INTEGER DEFAULT 3,
    tags TEXT, actions TEXT, sent_ts TEXT, cancelled INTEGER DEFAULT 0, condition TEXT
);

CREATE TABLE IF NOT EXISTS scheduled_action (
    key TEXT PRIMARY KEY, due_ts TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT,
    status TEXT DEFAULT 'pending', created_ts TEXT, result TEXT
);

CREATE TABLE IF NOT EXISTS departure (
    id INTEGER PRIMARY KEY, depart_ts TEXT NOT NULL, title TEXT, created_ts TEXT
);

-- les programmes : une heure, des jours (JSON, 0 = lundi), la clim et la batterie voulues (22/12/2026)
CREATE TABLE IF NOT EXISTS program (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, at TEXT NOT NULL, days TEXT NOT NULL, climate INTEGER NOT NULL DEFAULT 1,
    temp_c REAL, soc REAL, enabled INTEGER NOT NULL DEFAULT 1, created_ts TEXT
);

CREATE TABLE IF NOT EXISTS drive (
    start_ts TEXT PRIMARY KEY, end_ts TEXT, km REAL, kwh REAL, soc_start REAL, soc_end REAL,
    avg_kmh REAL, temp_c REAL, temp_source TEXT
);

CREATE TABLE IF NOT EXISTS my_tariff (
    id_station TEXT PRIMARY KEY, rule TEXT NOT NULL, updated_ts TEXT
);

CREATE TABLE IF NOT EXISTS pdc_tariff (
    id_pdc TEXT PRIMARY KEY, tarif_id TEXT NOT NULL, source TEXT
);

CREATE TABLE IF NOT EXISTS favorite (
    id_station TEXT PRIMARY KEY, rank INTEGER NOT NULL, added_ts TEXT
);

CREATE TABLE IF NOT EXISTS place (
    name TEXT PRIMARY KEY, aliases TEXT, address TEXT, lat REAL, lon REAL, created_ts TEXT
);

CREATE TABLE IF NOT EXISTS planned_trip (
    id INTEGER PRIMARY KEY, title TEXT, place TEXT, address TEXT, lat REAL, lon REAL,
    depart_ts TEXT NOT NULL, round_trip INTEGER DEFAULT 0, source TEXT DEFAULT 'semaine', created_ts TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

-- appareils reliés (8/12/2026) : seules les empreintes des clés et des codes d'appairage sont gardées
CREATE TABLE IF NOT EXISTS device (
    id INTEGER PRIMARY KEY, name TEXT, key_hash TEXT UNIQUE NOT NULL, created_ts TEXT, last_seen_ts TEXT,
    revoked_ts TEXT
);
CREATE TABLE IF NOT EXISTS pairing (
    code_hash TEXT PRIMARY KEY, created_ts TEXT, expires_ts TEXT NOT NULL, used_ts TEXT
);

-- notifications d'Apple (10/12/2026) : ce que veut chaque appareil relié (0 : clé principale ou Mac sans clé), et
-- ses jetons (appareil, widgets, démarrage d'une activité, activité en cours) ; effacés avec l'appareil
CREATE TABLE IF NOT EXISTS push_device (
    device_id INTEGER PRIMARY KEY, bundle TEXT NOT NULL, env TEXT NOT NULL, prefs TEXT, updated_ts TEXT
);
CREATE TABLE IF NOT EXISTS push_token (
    device_id INTEGER NOT NULL, kind TEXT NOT NULL, token TEXT NOT NULL, ref TEXT, updated_ts TEXT,
    PRIMARY KEY (device_id, kind)
);

-- boutons de notification déjà utilisés (une signature ne sert qu'une fois), purgés à expiration
CREATE TABLE IF NOT EXISTS used_sig (sig TEXT PRIMARY KEY, exp INTEGER NOT NULL);

-- les voitures de plus (23/12/2026) : la première, n° 1, n'y est pas ; retirée, sa ligne et son dossier restent
CREATE TABLE IF NOT EXISTS car (id INTEGER PRIMARY KEY, config TEXT, created_ts TEXT, removed_ts TEXT);

CREATE TABLE IF NOT EXISTS charge_history (
    start_ts TEXT PRIMARY KEY, end_ts TEXT, soc_start REAL, soc_end REAL, kwh REAL, minutes REAL,
    status TEXT, source TEXT DEFAULT 'renault'
);
"""


# colonnes ajoutées après coup : migrées à l'ouverture d'une base existante
MIGRATIONS = {
    "vehicle_state": {"outside_temp": "REAL", "inside_temp": "REAL", "hvac_status": "TEXT", "hvac_ts": "TEXT",
                      "charge_remaining_min": "REAL", "gps_ts": "TEXT", "source": "TEXT"},
    "pdc": {"tariff_text": "TEXT"},
    "station": {"phone": "TEXT"},     # l'assistance de l'opérateur (24/12/2026)
    "favorite": {"name": "TEXT"},     # son nom, pour le jour où la borne quitte la base nationale (24/12/2026)
    "reminder": {"condition": "TEXT", "kind": "TEXT", "expires_ts": "TEXT"},
    "charge_session": {"remind": "TEXT",
                       "charge_start_ts": "TEXT"},  # quand le courant est vraiment arrivé (22/12/2026)
    "departure": {"temp_c": "REAL"},
    "drive": {"highway_share": "REAL", "doubtful": "INTEGER DEFAULT 0"},  # part d'autoroute (22/12/2026), pour ne pas la compter deux fois
    "charge_history": {"id_station": "TEXT", "station_source": "TEXT", "paid_eur": "REAL", "note": "TEXT"},
    "checkin": {"id_pdc": "TEXT"},
    "device": {"role": "TEXT"},   # 'owner' : le navigateur principal (accueil d'un serveur neuf, 9/12/2026)
    "pairing": {"role": "TEXT"},  # 'owner' : le code relie un navigateur principal de plus (16/12/2026)
    "push_device": {"car_id": "INTEGER DEFAULT 1"},   # la voiture que suit cet iPhone (23/12/2026)
}

# commun à toutes les voitures : gardé une fois, dans la base de la première
SHARED = {"station", "station_rtree", "pdc", "dyn", "pdc_event", "station_busy", "tariff", "pdc_tariff", "checkin", "my_tariff",
          "favorite", "place", "device", "pairing", "push_device", "push_token", "used_sig", "car"}
SHARED_META = ("notify:app_links", "public_url:", "welcome", "favorites:last_refresh", "evening_time",
               "dyn:", "imported:", "vehicle:quota")   # Renault freine un compte, pas une voiture


class Connection(sqlite3.Connection):
    commun = False   # vrai : la base de la première voiture est ouverte à côté, sous ce nom

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.said: set = set()   # ce qui est parti sans pouvoir être noté ici, voir notify.once

    def execute(self, *a):
        return self._try(super().execute, a)

    def executemany(self, *a):
        return self._try(super().executemany, a)

    def _try(self, run, a):
        """Une écriture refusée (base verrouillée, valeur que SQLite ne sait pas écrire) laisse sa transaction ouverte : la lecture
        suivante la figeait sur un état dépassé, et plus rien ne s'écrivait jusqu'au redémarrage. Ouverte pour elle, elle se
        referme avec elle."""
        idle = not self.in_transaction
        try:
            return run(*a)
        except Exception:
            if idle and self.in_transaction:
                self.rollback()
            raise


def _own_schema() -> str:
    """Le schéma sans les tables communes, instruction par instruction."""
    out, buf = [], ""
    for line in SCHEMA.splitlines(keepends=True):
        buf += line
        if not sqlite3.complete_statement(buf):
            continue
        m = re.search(r"CREATE (?:VIRTUAL )?TABLE IF NOT EXISTS (\w+)|CREATE INDEX IF NOT EXISTS \w+ ON (\w+)", buf)
        if not (m and (m[1] or m[2]) in SHARED):
            out.append(buf)
        buf = ""
    return "".join(out)


def connect(path: str | Path, shared: str | Path | None = None) -> Connection:
    """`shared` : la base de la première voiture, pour une voiture de plus."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    if Path(path).is_file() and not Path(path).stat().st_size:
        log.warning("%s est vide : une base neuve la remplace. Pour retrouver la tienne, restaure la dernière copie de backups/.", path)
    con = sqlite3.connect(str(path), check_same_thread=False, timeout=30, factory=Connection)
    con.row_factory = sqlite3.Row
    con.executescript(_own_schema() if shared else SCHEMA)
    if shared:
        con.execute("ATTACH DATABASE ? AS commun", (str(shared),))
        con.commun = True
        if con.execute("SELECT 1 FROM main.sqlite_master WHERE name='favorite'").fetchone():
            # créée ici par erreur jusqu'au 23/12/2026, elle masquait la vraie : ses bornes rejoignent les communes
            con.execute("INSERT OR IGNORE INTO commun.favorite(id_station, rank, added_ts) SELECT id_station, rank, added_ts FROM main.favorite")
            con.execute("DROP TABLE main.favorite")
    for table, cols in MIGRATIONS.items():
        if shared and table in SHARED:
            continue
        have = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
        for col, typ in cols.items():
            if col not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    if not shared:
        con.execute("UPDATE favorite SET name=(SELECT name FROM station s WHERE s.id_station=favorite.id_station) WHERE name IS NULL")
    con.commit()
    return con


def _meta(con, key: str) -> str:
    return "commun.meta" if getattr(con, "commun", False) and key.startswith(SHARED_META) else "meta"


def set_meta(con, key: str, value: str) -> None:
    con.execute(f"INSERT INTO {_meta(con, key)}(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value))
    con.commit()


def get_meta(con, key: str, default: str | None = None) -> str | None:
    r = con.execute(f"SELECT value FROM {_meta(con, key)} WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def stations_in_bbox(con, min_lon, min_lat, max_lon, max_lat, limit=5000, min_kw=0.0, kind="auto"):
    """Les stations d'un cadre, de la plus proche du centre à la plus lointaine : la limite n'écarte que les plus loin (autour de
    Paris, 28 des 30 plus proches manquaient, revue du 23/12/2026)."""
    lat, lon = (min_lat + max_lat) / 2, (min_lon + max_lon) / 2
    squeeze = math.cos(math.radians(lat)) ** 2
    only = {"dc": " AND s.has_dc AND s.max_dc_kw >= ?", "ac": " AND s.has_t2 AND s.max_kw >= ?"}.get(kind, " AND COALESCE(s.max_kw, 0) >= ?")
    return con.execute(
        f"""SELECT s.* FROM station s JOIN station_rtree r ON r.id = s.id
           WHERE r.min_lon <= ? AND r.max_lon >= ? AND r.min_lat <= ? AND r.max_lat >= ?{only}
           ORDER BY (s.lat - ?) * (s.lat - ?) + (s.lon - ?) * (s.lon - ?) * ? LIMIT ?""",
        (max_lon, min_lon, max_lat, min_lat, min_kw, lat, lat, lon, lon, squeeze, limit),
    ).fetchall()
