"""La copie de la base hors du serveur (scripts/copie_base.py) : ce qui arrive est lisible, et rien de bon ne se perd."""

import gzip
import importlib.util
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "copie_base.py"
spec = importlib.util.spec_from_file_location("copie_base", SCRIPT)
copie = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = copie
spec.loader.exec_module(copie)


def backup(folder: Path, day: date, rows: int = 3) -> Path:
    raw = folder / "tmp.sqlite"
    raw.unlink(missing_ok=True)
    con = sqlite3.connect(raw)
    con.execute("PRAGMA journal_mode=WAL")  # comme la vraie base : elle ne s'ouvre pas partout en lecture seule
    con.execute("CREATE TABLE vehicle_state(ts TEXT)")
    con.executemany("INSERT INTO vehicle_state VALUES(?)", [(str(i),) for i in range(rows)])
    con.commit()
    con.close()
    out = folder / f"electron-libre-{day.isoformat()}.sqlite.gz"
    out.write_bytes(gzip.compress(raw.read_bytes()))
    raw.unlink()
    return out


@pytest.fixture
def lieux(tmp_path):
    src, dst = tmp_path / "serveur", tmp_path / "ailleurs"
    src.mkdir()
    return src, dst


def test_copie_puis_ne_refait_rien(lieux):
    src, dst = lieux
    for i in range(3):
        backup(src, date(2027, 1, 10) - timedelta(days=i))
    r = copie.run(str(src), dst, today=date(2027, 1, 10))
    assert len(r.new) == 3 and not r.errors and r.last == date(2027, 1, 10)
    assert oct(dst.stat().st_mode)[-3:] == "700"
    assert all(oct(p.stat().st_mode)[-3:] == "600" for p in dst.iterdir())
    assert copie.run(str(src), dst, today=date(2027, 1, 10)).new == []


def test_une_copie_abimee_n_entre_pas_et_se_dit(lieux):
    src, dst = lieux
    backup(src, date(2027, 1, 9))
    bad = backup(src, date(2027, 1, 10))
    bad.write_bytes(bad.read_bytes()[:-200])
    r = copie.run(str(src), dst, today=date(2027, 1, 10))
    assert [p.name for p in dst.iterdir()] == ["electron-libre-2027-01-09.sqlite.gz"]
    assert len(r.errors) == 1 and "2027-01-10" in r.errors[0]


def test_une_base_sans_releve_n_entre_pas(lieux):
    src, dst = lieux
    backup(src, date(2027, 1, 10), rows=0)
    r = copie.run(str(src), dst, today=date(2027, 1, 10))
    assert r.errors and list(dst.iterdir()) == []


def test_serveur_arrete_les_copies_restent(lieux):
    """Le ménage compte depuis la dernière copie, jamais depuis aujourd'hui : un serveur muet ne vide pas le Mac."""
    src, dst = lieux
    for i in range(5):
        backup(src, date(2027, 1, 10) - timedelta(days=i))
    copie.run(str(src), dst, today=date(2027, 1, 10))
    for p in src.iterdir():
        p.unlink()
    r = copie.run(str(src), dst, today=date(2027, 6, 1))
    assert len(list(dst.iterdir())) == 5
    assert r.errors and "10/01/2027" in r.errors[0]


def test_quatorze_jours_et_huit_dimanches(lieux):
    src, dst = lieux
    last = date(2027, 3, 10)  # un mercredi
    for i in range(90):
        backup(src, last - timedelta(days=i))
    copie.run(str(src), dst, today=last)
    days = sorted(date.fromisoformat(p.name[15:25]) for p in dst.iterdir())
    assert len([d for d in days if (last - d).days < 14]) == 14
    old = [d for d in days if (last - d).days >= 14]
    assert old and all(d.weekday() == 6 and (last - d).days < 56 for d in old)


def test_serveur_injoignable(tmp_path):
    r = copie.run(str(tmp_path / "absent"), tmp_path / "ailleurs", today=date(2027, 1, 10))
    assert r.errors and r.new == []


def test_une_date_impossible_ne_vide_rien(lieux):
    """Une horloge folle sur le serveur nommerait une copie en 2099 : les vraies ne doivent pas y passer."""
    src, dst = lieux
    for i in range(3):
        backup(src, date(2027, 1, 10) - timedelta(days=i))
    backup(src, date(2099, 1, 1))
    r = copie.run(str(src), dst, today=date(2027, 1, 10))
    assert len(list(dst.iterdir())) == 3 and r.last == date(2027, 1, 10)
