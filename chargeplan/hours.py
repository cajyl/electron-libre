"""Horaires d'ouverture des stations (champ `horaires` de l'IRVE).

84 % des stations sont « 24/7 », mais les autres comptent : le 6/12/2026, la borne Freshmile de
un village de Saône-et-Loire (« Sa 14:00-17:00, We,Tu,Fr,Th 14:00-18:00, ... 08:00-12:00 ») était
proposée un dimanche matin alors qu'elle était fermée.

Formats rencontrés dans la base réelle : syntaxe OpenStreetMap (« Mo-Fr 08:00-12:00,Mo-Fr 14:00-18:00 »),
listes de jours (« We,Tu,Fr,Th 14:00-18:00 »), jours en français (« Lun-Ven : 08:00-18:00 »,
« Lu- Ve 08:30-17:00 »), « Mo-Su 00:00-23:57 », « 00:00-00:00 ». Ce qu'on ne sait pas lire
est traité comme inconnu (None) : on ne ferme jamais une borne sur un doute.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from functools import lru_cache

_DAYS = {
    "mo": 0, "mon": 0, "lu": 0, "lun": 0, "lundi": 0,
    "tu": 1, "tue": 1, "ma": 1, "mar": 1, "mardi": 1,
    "we": 2, "wed": 2, "me": 2, "mer": 2, "mercredi": 2,
    "th": 3, "thu": 3, "je": 3, "jeu": 3, "jeudi": 3,
    "fr": 4, "fri": 4, "ve": 4, "ven": 4, "vendredi": 4,
    "sa": 5, "sat": 5, "sam": 5, "samedi": 5,
    "su": 6, "sun": 6, "di": 6, "dim": 6, "dimanche": 6,
}
_TOKEN = re.compile(r"(?P<time>\d{1,2}\s*[:hH]\s*\d{2}\s*-\s*\d{1,2}\s*[:hH]\s*\d{2})"
                    r"|(?P<day>[a-zéû]+)\.?|(?P<sep>[-,;:/])|(?P<space>\s+)")
_TIME = re.compile(r"(\d{1,2})\s*[:hH]\s*(\d{2})\s*-\s*(\d{1,2})\s*[:hH]\s*(\d{2})")
DAY = 24 * 60

Schedule = tuple[tuple[tuple[int, int], ...], ...]  # 7 jours x intervalles (minute début, minute fin)


@lru_cache(maxsize=4096)
def parse(text: str | None) -> Schedule | None:
    """7 listes d'intervalles en minutes depuis minuit, ou None si inconnu / illisible."""
    if text is None:
        return None
    t = text.replace("\xa0", " ").replace("\u2013", "-").replace("\u2014", "-").strip().lower()
    # jours numérotés (« 1: 06:00-23:59, ... 7: ... », 1 = lundi)
    t = re.sub(r"(?<![\d:])([1-7])\s*:\s*(?=\d{1,2}\s*[:h]\s*\d)",
               lambda m: ["mo", "tu", "we", "th", "fr", "sa", "su"][int(m.group(1)) - 1] + " ", t)
    if not t or t in ("24/7", "24h/24", "24h/24 7j/7", "24/24", "7j/7 24h/24", "h24", "24h"):
        return None if not t else _ALWAYS
    if "24/7" in t and not re.search(r"\d{1,2}[:h]\d{2}", t):
        return _ALWAYS
    days: list[set[tuple[int, int]]] = [set() for _ in range(7)]
    acc: list[int] = []
    pending_range = False
    after_time = False
    pos = 0
    while pos < len(t):
        m = _TOKEN.match(t, pos)
        if not m:
            return None
        pos = m.end()
        if m.group("space"):
            continue
        if m.group("sep"):
            if m.group("sep") == "-" and acc and not after_time:
                pending_range = True
            continue
        if m.group("day"):
            word = m.group("day")
            if word in ("off", "closed", "fermé", "ferme"):
                for d in acc:
                    days[d].clear()
                after_time = True
                continue
            if word in ("ph", "sh", "et", "and", "au", "à", "a"):
                if word in ("au", "à", "a") and acc:
                    pending_range = True
                continue
            if word not in _DAYS:
                return None
            d = _DAYS[word]
            if after_time:
                acc, after_time = [], False
            if pending_range and acc:
                start = acc[-1]
                k = (start + 1) % 7
                while True:
                    acc.append(k)
                    if k == d:
                        break
                    k = (k + 1) % 7
                pending_range = False
            else:
                acc.append(d)
            continue
        tm = _TIME.match(m.group("time"))
        h1, m1, h2, m2 = (int(x) for x in tm.groups())
        a, b = h1 * 60 + m1, h2 * 60 + m2
        if a > DAY or b > DAY:
            return None
        targets = acc or list(range(7))
        for d in targets:
            if b == 0 and a == 0 or b >= DAY - 5 and a == 0:
                days[d].add((0, DAY))
            elif b > a:
                days[d].add((a, DAY if b >= DAY - 3 else b))
            else:  # passe minuit
                days[d].add((a, DAY))
                days[(d + 1) % 7].add((0, b))
        after_time = True
        pending_range = False
    if not any(days):
        return None
    return tuple(tuple(sorted(x)) for x in days)


_ALWAYS: Schedule = tuple(((0, DAY),) for _ in range(7))


def always_open(text: str | None) -> bool:
    s = parse(text)
    return s is None or s == _ALWAYS


def is_open(text: str | None, at: datetime) -> bool | None:
    """True / False, ou None si les horaires sont inconnus ou illisibles."""
    s = parse(text)
    if s is None:
        return None
    minute = at.hour * 60 + at.minute
    return any(a <= minute < b for a, b in s[at.weekday()])


def closes_at(text: str | None, at: datetime, horizon_h: float = 24) -> datetime | None:
    """Prochaine fermeture après `at` si la station est ouverte à `at` (None : ouverte en continu ou inconnu)."""
    s = parse(text)
    if s is None or s == _ALWAYS or not is_open(text, at):
        return None
    t = at.replace(second=0, microsecond=0)
    end = at + timedelta(hours=horizon_h)
    while t < end:
        t += timedelta(minutes=5)
        if not is_open(text, t):
            # on recule à la minute exacte de fermeture
            for back in range(5):
                c = t - timedelta(minutes=4 - back)
                if not is_open(text, c):
                    return c
            return t
    return None


def opens_at(text: str | None, at: datetime, horizon_h: float = 72) -> datetime | None:
    """Prochaine ouverture si la station est fermée à `at`."""
    s = parse(text)
    if s is None or is_open(text, at):
        return None
    t = at.replace(second=0, microsecond=0)
    end = at + timedelta(hours=horizon_h)
    while t < end:
        t += timedelta(minutes=5)
        if is_open(text, t):
            for back in range(5):
                c = t - timedelta(minutes=4 - back)
                if is_open(text, c):
                    return c
            return t
    return None
