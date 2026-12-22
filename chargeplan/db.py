"""Stockage SQLite (un seul fichier, index spatial R*Tree intégré)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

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
    "reminder": {"condition": "TEXT", "kind": "TEXT"},
    "charge_session": {"remind": "TEXT"},
    "departure": {"temp_c": "REAL"},
    "drive": {"highway_share": "REAL"},  # part d'autoroute (22/12/2026), pour ne pas la compter deux fois
    "charge_history": {"id_station": "TEXT", "station_source": "TEXT", "paid_eur": "REAL", "note": "TEXT"},
    "checkin": {"id_pdc": "TEXT"},
    "device": {"role": "TEXT"},   # 'owner' : le navigateur principal (accueil d'un serveur neuf, 9/12/2026)
    "pairing": {"role": "TEXT"},  # 'owner' : le code relie un navigateur principal de plus (16/12/2026)
}


def connect(path: str | Path) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    for table, cols in MIGRATIONS.items():
        have = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
        for col, typ in cols.items():
            if col not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    con.commit()
    return con


def set_meta(con, key: str, value: str) -> None:
    con.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value))
    con.commit()


def get_meta(con, key: str, default: str | None = None) -> str | None:
    r = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def stations_in_bbox(con, min_lon, min_lat, max_lon, max_lat, limit=5000):
    return con.execute(
        """SELECT s.* FROM station s JOIN station_rtree r ON r.id = s.id
           WHERE r.min_lon <= ? AND r.max_lon >= ? AND r.min_lat <= ? AND r.max_lat >= ?
           LIMIT ?""",
        (max_lon, min_lon, max_lat, min_lat, limit),
    ).fetchall()
