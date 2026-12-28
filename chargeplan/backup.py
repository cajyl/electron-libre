"""Sauvegarde de la base : une copie chaque nuit, prise d'un bloc même pendant l'écriture, vérifiée, compressée, rangée dans
`data/backups/`. On garde les 14 dernières nuits et un dimanche par semaine sur 8 semaines.

La base porte tout ce qui ne se retrouve nulle part ailleurs : historique des relevés et des charges, sessions, retours sur les
bornes, réglages, papiers de la voiture. Les bornes du pays n'y sont pas, sauf celles que tu utilises : elles se retéléchargent
toutes seules au démarrage, et la copie pèse quelques dizaines de Ko au lieu de 15 Mo (revue du 23/12/2026).
"""

from __future__ import annotations

import contextlib
import gzip
import logging
import re
import shutil
import sqlite3
from datetime import date, datetime
from pathlib import Path

from . import db

log = logging.getLogger(__name__)
PREFIX = "electron-libre-"
KEEP_DAYS = 14
KEEP_WEEKS = 8
HOUR = 3  # la nuit, quand rien ne bouge
NEEDED = 200 * 1024 * 1024   # sous cette place libre, on renonce : la copie elle-même remplissait le disque
# le fichier national : les états des prises et les tarifs publiés, et les bornes que rien d'à toi ne cite
NATIONAL = {"dyn", "pdc", "pdc_tariff", "tariff"}
MINE = ("favorite", "checkin", "my_tariff", "charge_session", "charge_history")


class Damaged(RuntimeError):
    """La base ne se relit pas en entier."""


def folder(data_dir: Path) -> Path:
    return Path(data_dir) / "backups"


def free_bytes(p: Path) -> int:
    return shutil.disk_usage(p).free


def check(con: sqlite3.Connection) -> str | None:
    """Rien si la base se relit bien, sinon ce qui ne va pas."""
    try:
        r = con.execute("PRAGMA main.quick_check(1)").fetchone()[0]
    except sqlite3.DatabaseError as e:
        return str(e)
    return None if r == "ok" else str(r).splitlines()[-1]


def _copy(con: sqlite3.Connection, out: Path) -> None:
    if con.in_transaction:
        con.commit()
    con.execute("ATTACH DATABASE ? AS copie", (str(out),))
    try:
        con.execute("BEGIN")   # une seule lecture : la copie est celle d'un instant
        tables = {r[0]: r[1] for r in con.execute("SELECT name, sql FROM main.sqlite_master WHERE type='table'")
                  if not r[0].startswith(("sqlite_", "station_rtree"))}
        for name, sql in tables.items():
            con.execute(re.sub(r"^CREATE TABLE\s+", "CREATE TABLE copie.", sql, count=1))
            if name in NATIONAL:
                continue
            only = ""
            if name == "station":
                only = " WHERE id_station IN (" + " UNION ".join(f"SELECT id_station FROM main.{t}" for t in MINE if t in tables) + ")"
            con.execute(f'INSERT INTO copie."{name}" SELECT * FROM main."{name}"{only}')
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.execute("DETACH DATABASE copie")


def _reads(path: Path) -> str | None:
    """Ce qui empêche de relire la copie ; rien si elle est bonne. La base pouvait être saine et la copie non."""
    try:
        with contextlib.closing(sqlite3.connect(path)) as c:
            return check(c)
    except sqlite3.Error as e:
        return str(e)


def make(con: sqlite3.Connection, data_dir: Path, day: date) -> Path:
    out = folder(data_dir)
    out.mkdir(parents=True, exist_ok=True)
    if free_bytes(out) < NEEDED:
        raise OSError(f"moins de {NEEDED // 1024 ** 2} Mo libres sur le disque")
    if bad := check(con):
        raise Damaged(bad)
    gz = out / f"{PREFIX}{day.isoformat()}.sqlite.gz"
    raw, part = out / f".{day.isoformat()}.sqlite", out / f".{day.isoformat()}.gz"
    for p in (raw, part):
        p.unlink(missing_ok=True)
    try:
        _copy(con, raw)
        if bad := _reads(raw):
            raise OSError(f"la copie ne se relit pas ({bad})")
        with open(raw, "rb") as f, gzip.open(part, "wb", compresslevel=6) as g:
            shutil.copyfileobj(f, g)
        part.chmod(0o600)
        part.replace(gz)
    except sqlite3.DatabaseError as e:
        if isinstance(e, sqlite3.OperationalError):
            raise
        raise Damaged(str(e)) from e
    finally:
        for p in (raw, part, raw.with_name(raw.name + "-journal")):
            p.unlink(missing_ok=True)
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
    try:
        path = make(svc.con, svc.cfg.data_dir, today)
    except Exception as e:   # les bonnes copies restent : le ménage ne passe qu'après une copie réussie
        _tell(svc, today, e)
        raise
    removed = prune(svc.cfg.data_dir, today)
    db.set_meta(svc.con, "backup:last_day", today.isoformat())
    db.set_meta(svc.con, "backup:last", now.isoformat(timespec="seconds"))
    return f"{path.name} ({path.stat().st_size // 1024} Ko), {len(removed)} ancienne(s) retirée(s)"


def _tell(svc, today: date, e: Exception) -> None:
    """Un message par jour, pas un par essai (toutes les 30 min)."""
    from . import notify
    last = max((p.name[len(PREFIX):len(PREFIX) + 10] for p in folder(svc.cfg.data_dir).glob(f"{PREFIX}*.sqlite.gz")), default=None)
    if isinstance(e, Damaged):
        title, text = "La base de données est abîmée", (
            f"Arrête le serveur et restaure la sauvegarde du {last[8:]}/{last[5:7]}." if last else "Aucune sauvegarde à restaurer.")
    else:
        title, text = "Sauvegarde impossible", f"{e}. " + (f"La dernière date du {last[8:]}/{last[5:7]}." if last else "Aucune copie à ce jour.")
    notify.deliver(svc.con, svc.cfg["notify"], f"backup-fail:{today.isoformat()}", title, text, 4, ["warning"], kind="systeme")


def last_age_hours(svc, now: datetime | None = None) -> float | None:
    v = db.get_meta(svc.con, "backup:last")
    if not v:
        return None
    now = now or datetime.now(svc.tz)
    return (now - datetime.fromisoformat(v)).total_seconds() / 3600
