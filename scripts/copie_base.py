#!/usr/bin/env python3
"""Copie les sauvegardes de la base sur une autre machine que le serveur.

Le serveur garde ses copies de nuit à côté de la base : un disque perdu les emporte toutes. Ce programme se lance sur
une autre machine (un Mac, un NAS), va les chercher par SSH, vérifie que chacune s'ouvre et contient des relevés, puis
range 14 jours et 8 dimanches. Il n'efface rien sur le serveur et ne demande que Python et `scp`.

    python3 scripts/copie_base.py serveur:/chemin/electron-libre/data/backups ~/copies-electron-libre [--prevenir]

`--prevenir` affiche une notification macOS quand une copie manque ou ne s'ouvre pas. Code de sortie 1 dans ce cas.
Une copie contient les positions de la voiture : la garder sur un disque chiffré.
"""

from __future__ import annotations

import gzip
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

NAME = re.compile(r"^electron-libre-(\d{4}-\d{2}-\d{2})\.sqlite\.gz$")
KEEP_DAYS, KEEP_WEEKS = 14, 8
LATE_DAYS = 3  # sans copie plus récente, on le dit
SSH = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=20"]


@dataclass
class Result:
    new: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    last: date | None = None


def _remote(source: str) -> tuple[str, str] | None:
    host, sep, path = source.partition(":")
    return (host, path) if sep and "/" not in host else None


def _day(name: str) -> date | None:
    m = NAME.match(name)
    try:
        return date.fromisoformat(m[1]) if m else None
    except ValueError:
        return None


def _names(source: str) -> list[str]:
    far = _remote(source)
    if not far:
        return [p.name for p in Path(source).iterdir()]
    out = subprocess.run(["ssh", *SSH, far[0], "ls", "-1", f"'{far[1]}'"], capture_output=True, text=True, timeout=60)
    if out.returncode:
        raise OSError(out.stderr.strip().splitlines()[-1] if out.stderr.strip() else "ssh a échoué")
    return out.stdout.splitlines()


def _fetch(source: str, name: str, to: Path) -> None:
    far = _remote(source)
    if not far:
        shutil.copyfile(Path(source) / name, to)
        return
    out = subprocess.run(["scp", "-q", *SSH, f"{far[0]}:{far[1]}/{name}", str(to)], capture_output=True, text=True,
                         timeout=600)
    if out.returncode:
        raise OSError(out.stderr.strip() or "scp a échoué")


def check(path: Path) -> None:
    """Ouvre vraiment la copie : une archive tronquée ou une base vide ne vaut rien le jour où on en a besoin."""
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        raw = Path(tmp) / "base.sqlite"
        with gzip.open(path, "rb") as f, open(raw, "wb") as g:
            shutil.copyfileobj(f, g)
        con = sqlite3.connect(raw)  # copie jetable : en lecture seule, une base WAL ne s'ouvre pas partout
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("base abîmée")
            if not con.execute("SELECT COUNT(*) FROM vehicle_state").fetchone()[0]:
                raise ValueError("aucun relevé dans la base")
        finally:
            con.close()


def _kept(day: date, last: date) -> bool:
    age = (last - day).days
    return age < KEEP_DAYS or (day.weekday() == 6 and age < KEEP_WEEKS * 7)


def run(source: str, dest: Path, today: date) -> Result:
    res = Result()
    dest = Path(dest).expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    dest.chmod(0o700)
    here = {d for p in dest.iterdir() if (d := _day(p.name))}
    try:
        there = {d for n in _names(source) if (d := _day(n)) and d <= today + timedelta(days=1)}
    except (OSError, subprocess.SubprocessError) as e:
        there = set()
        res.errors.append(f"serveur injoignable : {e}")
    last = max(here | there, default=None)
    for day in sorted(there - here):
        if not _kept(day, last):
            continue
        name = f"electron-libre-{day.isoformat()}.sqlite.gz"
        part = dest / f".{name}.partiel"
        try:
            _fetch(source, name, part)
            check(part)
            part.chmod(0o600)
            part.replace(dest / name)
            here.add(day)
            res.new.append(name)
        except (OSError, EOFError, ValueError, sqlite3.Error, subprocess.SubprocessError) as e:
            res.errors.append(f"copie du {day.isoformat()} refusée : {e}")
        finally:
            part.unlink(missing_ok=True)
    # le ménage compte depuis la dernière copie présente ici, pas depuis aujourd'hui
    res.last = max(here, default=None)
    for day in sorted(here):
        if not _kept(day, res.last):
            p = dest / f"electron-libre-{day.isoformat()}.sqlite.gz"
            p.unlink()
            res.removed.append(p.name)
    if res.last and today - res.last > timedelta(days=LATE_DAYS):
        res.errors.insert(0, f"dernière copie du {res.last:%d/%m/%Y}")
    return res


def main(argv: list[str]) -> int:
    args = [a for a in argv if a != "--prevenir"]
    if len(args) != 2:
        print(__doc__)
        return 2
    res = run(args[0], Path(args[1]), date.today())
    print(f"{date.today().isoformat()} : {len(res.new)} copie(s) de plus, {len(res.removed)} retirée(s), "
          f"dernière du {res.last or 'jamais'}" + "".join(f"\n  {e}" for e in res.errors))
    if res.errors and "--prevenir" in argv:
        text = f"Copie de la base : {res.errors[0]}".replace("\\", " ").replace('"', "'")[:180]
        subprocess.run(["osascript", "-e", f'display notification "{text}" with title "Électron libre"'], check=False)
    return 1 if res.errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
