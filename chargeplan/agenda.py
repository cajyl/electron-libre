"""Lecture de l'agenda (Google Agenda via son "adresse secrète au format iCal").

Google Agenda > Paramètres de l'agenda > Intégrer l'agenda > Adresse secrète au format iCal.
"""

from __future__ import annotations

import functools
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import icalendar
import recurring_ical_events

from . import net
from .security import safe

log = logging.getLogger(__name__)


@dataclass
class AgendaTrip:
    uid: str
    title: str
    start: datetime
    location: str
    end: datetime | None = None
    all_day: bool = False
    base_uid: str = ""          # identifiant de l'événement chez Google : stable quand tu déplaces les dates
    has_location: bool = True   # lieu renseigné dans l'événement (sinon deviné d'après le titre)
    invited: bool = False       # l'événement a des invités (ATTENDEE) : peut venir d'un inconnu
    # ajouté depuis nos applis : son heure est celle du départ (un événement ordinaire donne l'heure du rendez-vous)
    departs: bool = False
    round_trip: bool = False
    noted_id: int | None = None  # le trajet noté dans l'appli dont il est la copie

    @property
    def stay(self) -> bool:
        """Un séjour (plusieurs jours, ou plus de 12 h) : un aller au début, un retour à la fin."""
        if not self.end:
            return False
        return (self.end - self.start) >= (timedelta(days=2) if self.all_day else timedelta(hours=12))


# Calendrier dédié à la voiture (« Charge Voiture ») : un événement = un trajet, même sans lieu (le titre sert de
# destination : « Aix-en-Provence », « Départ Aix-en-Provence »). Les événements qui parlent d'abonnement, de
# stationnement ou d'entretien sont des notes, pas des trajets.
NOTE_WORDS = ("abonnement", "stationnement", "easypark", "parking", "rappel", "entretien", "révision", "pneus")
_PREFIX = re.compile(r"^\s*(?:d[ée]part|aller|trajet|route|s[ée]jour|week-?end|we|vacances)\b\s*"
                     r"(?:(?:pour|vers|à|a|au|en|chez)\b|:)?\s*", re.I)
# La note que nos applis écrivent dans l'événement (gcalLink de l'appli web, CalendarEditor de l'iPhone).
_FROM_APP = re.compile(r"ajouté depuis Électron libre(?: \(n° ?(\d{1,9})\))?", re.I)
NEAR_DAYS = 45   # au-delà, un événement qui se répète n'est montré qu'une fois : il remplirait la liste d'une année
_CACHE: dict[str, tuple[float, str]] = {}
_FAILED: dict[str, tuple[float, Exception]] = {}
RETRY_S = 60     # agenda injoignable : pas de nouvel essai avant une minute, chaque écran attendait le sien
PATIENT_S = 300  # cinq minutes quand une copie sert en attendant : tout le serveur attend la réponse avec lui


def _fetch(url: str, max_age_s: float = 300) -> str:
    """Le flux iCal, gardé 5 min (l'appli l'interroge à chaque écran). Injoignable : la dernière copie sert encore, sinon les
    trajets disparaissaient de l'écran et des rappels le temps de la panne (revue du 23/12/2026)."""
    hit, bad = _CACHE.get(url), _FAILED.get(url)
    if hit and time.time() - hit[0] < max_age_s:
        return hit[1]
    if bad is None or time.time() - bad[0] >= (PATIENT_S if hit else RETRY_S):
        try:
            text = httpx.get(url, timeout=net.TIMEOUT_S, follow_redirects=True).raise_for_status().text
            if "BEGIN:VCALENDAR" not in text[:1000]:
                raise ValueError("ce n'est pas un calendrier (page de connexion ou d'erreur ?)")
            _CACHE[url] = (time.time(), text)
            _FAILED.pop(url, None)
            return text
        except Exception as e:  # noqa: BLE001
            bad = _FAILED[url] = (time.time(), e)
            if hit:
                log.warning("agenda injoignable, dernière copie gardée : %s", safe(e))
    if hit:
        return hit[1]
    raise bad[1]


@functools.lru_cache(maxsize=4)
def _parsed(text: str):
    """Le calendrier lu une fois par version du flux. Une répétition plus fine que le jour (à la minute, à la seconde) est
    ramenée à sa première fois : déplier un an de minutes figeait le serveur (revue du 23/12/2026)."""
    cal = icalendar.Calendar.from_ical(text)
    for ev in cal.walk("VEVENT"):
        rules = ev.get("RRULE")
        for r in rules if isinstance(rules, list) else [rules] if rules else []:
            if (str((r.get("FREQ") or [""])[0]).upper() in ("HOURLY", "MINUTELY", "SECONDLY")
                    or any(r.get(k) for k in ("BYHOUR", "BYMINUTE", "BYSECOND"))):
                del ev["RRULE"]
                break
    return cal


def _guest(ev, owner: str | None = None) -> bool:
    """Peut venir d'un inconnu : il y a des invités, ou un organisateur qui n'est pas, à coup sûr, le propriétaire du calendrier
    (`owner`, vide quand on ne sait pas à qui il est)."""
    by = str(ev.get("ORGANIZER") or "").lower().removeprefix("mailto:")
    return ev.get("ATTENDEE") is not None or bool(by and by != owner)


def _owner(cal) -> str | None:
    """Google nomme un calendrier principal par l'adresse de son propriétaire ; sinon on ne sait pas à qui il est."""
    name = str(cal.get("X-WR-CALNAME") or "").strip().lower()
    return name if re.fullmatch(r"[^\s@]+@[^\s@]+", name) else None


def noted_copies(ical_url: str, own_calendar: bool) -> set[int]:
    """Les trajets notés dans l'appli dont le calendrier porte la copie, à n'importe quelle date : déplacée au-delà de la
    période regardée, elle laissait ressortir le trajet, son rappel et sa clim à l'ancien jour (revue du 23/12/2026)."""
    out = set()
    cal = _parsed(_fetch(ical_url))
    for ev in cal.walk("VEVENT"):
        if str(ev.get("STATUS") or "").upper() == "CANCELLED" or (_guest(ev, _owner(cal)) and not own_calendar):
            continue
        app = _FROM_APP.search(str(ev.get("DESCRIPTION") or "")[:2000])
        if app and app[1]:
            out.add(int(app[1]))
    return out


def calendar_name(ical_url: str) -> str | None:
    """Le nom du calendrier, tel que Google le publie : l'iPhone le retrouve ainsi tout seul parmi les siens.
    Lu dans le flux déjà gardé : un agenda injoignable ne fait pas attendre une seconde fois."""
    head = re.sub(r"\r?\n[ \t]", "", _CACHE.get(ical_url, (0, ""))[1][:5000])  # une ligne iCal longue continue sur la suivante
    m = re.search(r"^X-WR-CALNAME[^:\r\n]*:([^\r\n]*)", head, re.M)
    return (re.sub(r"\\(.)", r"\1", m[1]).strip()[:80] or None) if m else None


def destination(summary: str, location: str) -> str:
    return location or _PREFIX.sub("", summary).strip()


def is_note(summary: str) -> bool:
    return any(w in summary.lower() for w in NOTE_WORDS)


def upcoming_trips(ical_url: str, horizon_h: float, ignore_keywords: list[str], tz: str = "Europe/Paris",
                   now: datetime | None = None, text: str | None = None, dedicated: bool = False) -> list[AgendaTrip]:
    now = now or datetime.now(timezone.utc)
    if text is None:
        text = _fetch(ical_url)
    cal = _parsed(text)
    end = now + timedelta(hours=horizon_h)
    out = []
    for ev in recurring_ical_events.of(cal).between(now, end):
        if str(ev.get("STATUS") or "").upper() == "CANCELLED":
            continue   # événement annulé : plus un trajet
        summary = str(ev.get("SUMMARY") or "").strip()
        loc = str(ev.get("LOCATION") or "").strip()
        if dedicated:
            if is_note(summary):
                continue
            loc = destination(summary, loc)
        if not loc or any(k.lower() in loc.lower() for k in ignore_keywords):
            continue
        start = ev.decoded("DTSTART")
        end = ev.decoded("DTEND") if ev.get("DTEND") is not None else None
        all_day = not isinstance(start, datetime)
        if all_day:  # événement "journée entière" : départ le matin ; DTEND est le lendemain du dernier jour
            start = datetime.combine(start, datetime.min.time()).replace(hour=9)
            if end is not None and not isinstance(end, datetime):
                end = datetime.combine(end, datetime.min.time())
        if start.tzinfo is None:
            start = start.replace(tzinfo=ZoneInfo(tz))
        if end is not None and end.tzinfo is None:
            end = end.replace(tzinfo=ZoneInfo(tz))
        uid = f"{ev.get('UID')}@{start.isoformat()}"
        note = str(ev.get("DESCRIPTION") or "")[:2000]
        app = _FROM_APP.search(note)
        out.append(AgendaTrip(uid, str(ev.get("SUMMARY") or "Événement"), start, loc, end, all_day,
                              str(ev.get("UID") or uid), bool(str(ev.get("LOCATION") or "").strip()),
                              _guest(ev, _owner(cal)), departs=bool(app),
                              round_trip=bool(app) and "aller-retour" in note.lower(),
                              noted_id=int(app[1]) if app and app[1] else None))
    out.sort(key=lambda t: t.start)
    near, seen, kept = now + timedelta(days=NEAR_DAYS), set(), []
    for t in out:
        if t.start <= near or t.base_uid not in seen:
            kept.append(t)
        seen.add(t.base_uid)
    return kept


def upcoming_notes(ical_url: str, horizon_h: float, now: datetime | None = None, text: str | None = None,
                   tz: str = "Europe/Paris") -> list[AgendaTrip]:
    """Les notes du calendrier dédié (« Fin abonnement résident »...), pas des trajets."""
    now = now or datetime.now(timezone.utc)
    if text is None:
        text = _fetch(ical_url)
    cal = _parsed(text)
    out = []
    for ev in recurring_ical_events.of(cal).between(now - timedelta(days=1), now + timedelta(hours=horizon_h)):
        summary = str(ev.get("SUMMARY") or "").strip()
        if not is_note(summary):
            continue
        start = ev.decoded("DTSTART")
        if not isinstance(start, datetime):
            start = datetime.combine(start, datetime.min.time()).replace(hour=9)
        if start.tzinfo is None:
            start = start.replace(tzinfo=ZoneInfo(tz))
        out.append(AgendaTrip(f"{ev.get('UID')}@{start.isoformat()}", summary, start, ""))
    out.sort(key=lambda t: t.start)
    return out
