"""Sauvegarde de la base : une copie chaque nuit, cohérente même pendant l'écriture (API de sauvegarde de SQLite),
compressée, rangée dans `data/backups/`. On garde les 14 dernières nuits et un dimanche par semaine sur 8 semaines.

La base porte tout ce qui ne se retrouve nulle part ailleurs : historique des relevés et des charges, sessions,
retours sur les bornes, réglages, papiers de la voiture. Les bornes, elles, se réimportent des données ouvertes.
"""

from __future__ import annotations

import gzip
import shutil
import sqlite3
from datetime import date, datetime
from pathlib import Path

from . import db

PREFIX = "electron-libre-"
KEEP_DAYS = 14
KEEP_WEEKS = 8
HOUR = 3  # la nuit, quand rien ne bouge


def folder(data_dir: Path) -> Path:
    return Path(data_dir) / "backups"


def make(con: sqlite3.Connection, data_dir: Path, day: date) -> Path:
    out = folder(data_dir)
    out.mkdir(parents=True, exist_ok=True)
    raw = out / f"{PREFIX}{day.isoformat()}.sqlite"
    dest = sqlite3.connect(raw)
    try:
        con.backup(dest)
    finally:
        dest.close()
    gz = raw.with_suffix(".sqlite.gz")
    with open(raw, "rb") as f, gzip.open(gz, "wb", compresslevel=6) as g:
        shutil.copyfileobj(f, g)
    raw.unlink()
    gz.chmod(0o600)
    return gz


def prune(data_dir: Path, today: date) -> list[str]:
    """Garde les KEEP_DAYS derniers jours, et les dimanches des KEEP_WEEKS dernières semaines."""
    removed = []
    for p in sorted(folder(data_dir).glob(f"{PREFIX}*.sqlite.gz")):
        try:
            d = date.fromisoformat(p.name[len(PREFIX):len(PREFIX) + 10])
        except ValueError:
            continue
        age = (today - d).days
        if age < KEEP_DAYS or (d.weekday() == 6 and age < KEEP_WEEKS * 7):
            continue
        p.unlink()
        removed.append(p.name)
    return removed


def tick(svc, now: datetime | None = None) -> str:
    """Appelée souvent ; ne fait la sauvegarde qu'une fois par nuit, après HOUR heures."""
    now = now or datetime.now(svc.tz)
    today = now.date()
    if now.hour < HOUR or db.get_meta(svc.con, "backup:last_day") == today.isoformat():
        return "rien"
    path = make(svc.con, svc.cfg.data_dir, today)
    removed = prune(svc.cfg.data_dir, today)
    db.set_meta(svc.con, "backup:last_day", today.isoformat())
    db.set_meta(svc.con, "backup:last", now.isoformat(timespec="seconds"))
    return f"{path.name} ({path.stat().st_size // 1024} Ko), {len(removed)} ancienne(s) retirée(s)"


def last_age_hours(svc, now: datetime | None = None) -> float | None:
    v = db.get_meta(svc.con, "backup:last")
    if not v:
        return None
    now = now or datetime.now(svc.tz)
    return (now - datetime.fromisoformat(v)).total_seconds() / 3600


__all__ = ["tick", "make", "prune", "last_age_hours"]
