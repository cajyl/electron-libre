"""Prix réel d'une recharge pour TA voiture.

Trois sources, de la plus fiable à la moins fiable :
1. tes surcharges (`networks.yaml`) : prix vérifiés à la main ou relevés sur place ;
2. les tarifs structurés IRVE v3 (modèle OCPI, colonne `tarif_ids`) ;
3. le champ texte libre `tarification` de l'IRVE v2 ("0,40€ / kwh", "6€/h", ...).

Le point clé : un prix au temps se convertit en EUR/kWh avec la puissance que TA
voiture prend vraiment sur cette borne. 6 EUR/h à 7 kW = 0,86 EUR/kWh.
"""

from __future__ import annotations

import json
import functools
import math
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone

from .money import eur as euros
from .money import fine

# --------------------------------------------------------------------------
# Modèle commun
# --------------------------------------------------------------------------


@dataclass
class SimplePrice:
    """Prix simplifié : énergie + temps + forfait session (TTC)."""

    energy_eur_kwh: float | None = None
    time_eur_min: float | None = None
    session_eur: float = 0.0
    free: bool = False
    flat: bool = False      # forfait tout compris (« 15€ la session entre 18h et 6h »)
    source: str = "inconnu"
    confidence: float = 0.0  # 0..1
    raw: str = ""
    energy_range: tuple[float, float] | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def known(self) -> bool:
        return self.free or self.flat or self.energy_eur_kwh is not None or self.time_eur_min is not None


@dataclass
class CostEstimate:
    total_eur: float | None
    energy_kwh: float
    minutes: float
    eur_per_kwh: float | None
    source: str
    confidence: float
    detail: str


# --------------------------------------------------------------------------
# 1) Parsing du texte libre v2
# --------------------------------------------------------------------------

_NUM = r"(?<!\d)(\d{1,5}(?:[.,]\d{1,8})?)"   # bornés : 300 chiffres de suite prenaient 24 ms par borne (revue du 23/12/2026)
_EUR = r"(?:€|\x80|eur(?:os?)?|e\b)"  # \x80 : le symbole euro mal encodé (Windows-1252), fréquent dans la base
_CTS = r"(?:cts?|centimes?|c€|cents?)"
_TTC = r"(?:\s*(?:ttc|ht))?"
_HT = re.compile(r"\bh\.?t\b|kwh\s*ht\b", re.I)


def _f(s: str) -> float:
    return float(s.replace(",", "."))


_PATTERNS = [
    # énergie
    ("energy", re.compile(_NUM + r"\s*" + _EUR + _TTC + r"\s*(?:/|par|le|du)?\s*kwh", re.I), 1.0),
    ("energy", re.compile(r"kwh\s*(?::|=|à|a)\s*" + _NUM + r"\s*" + _EUR, re.I), 1.0),
    ("energy", re.compile(_NUM + r"\s*" + _CTS + _TTC + r"\s*(?:/|par|le|du)?\s*kwh", re.I), 0.01),
    # temps
    ("minute", re.compile(_NUM + r"\s*" + _EUR + _TTC + r"\s*(?:/|par|la)\s*(?:min\b|minute)", re.I), 1.0),
    ("minute", re.compile(_NUM + r"\s*" + _CTS + _TTC + r"\s*(?:/|par|la)\s*(?:min\b|minute)", re.I), 0.01),
    ("hour", re.compile(_NUM + r"\s*" + _EUR + _TTC + r"\s*(?:/|par|de\s+l'|l')\s*(?:h\b|heure)", re.I), 1.0),
    # forfait
    ("session", re.compile(_NUM + r"\s*" + _EUR + r"\s*\+", re.I), 1.0),  # « 2€ + 0.59€ / kWh »
    ("session", re.compile(_NUM + r"\s*" + _EUR + _TTC + r"\s*(?:/|par|la)\s*(?:session|charge|recharge|connexion)", re.I), 1.0),
    ("session", re.compile(r"(?:frais|forfait)\s*(?:de\s*)?(?:connexion|session|d[ée]marrage|acc[eè]s)?\s*(?::|de)?\s*" + _NUM + r"\s*" + _EUR, re.I), 1.0),
]


# Un prix public au kWh hors de cette fourchette est une erreur de saisie (« 6ct », « 2€/kWh »...)
PLAUSIBLE_EUR_KWH = (0.05, 1.5)

# « entre 6h et 18h », « de 22 h à 7 h » : le texte libre a des créneaux, qu'on ne sait pas rattacher à un prix
_SLOT = re.compile(r"\b(?:entre|de)\s*(\d{1,2})\s*h(\d{2})?\s*(?:et|à|a)\s*(\d{1,2})\s*h(\d{2})?", re.I)
_IDLE_BEFORE = re.compile(r"sans charger|apr[eè]s (?:la |une )?(?:re)?charge|hors charge|charge termin[ée]e", re.I)
_IDLE = re.compile(r"apr[eè]s|stationnement|occupation|au-del[aà]|fin de (?:la )?charge|idle", re.I)


def _part_at(raw: str, at: datetime) -> str:
    """« 0,35€/kWh entre 6h et 18h, 15€ la session entre 18h et 6h » : la partie qui vaut à cette heure. Tout le texte si une partie
    n'a pas son créneau, ou si l'heure tombe dans un seul trou : dans le doute, rien n'est écarté."""
    parts = [(p, _SLOT.findall(p)) for p in re.split(r"[,;]\s+", raw)]
    if len(parts) < 2 or any(len(s) != 1 for _, s in parts):
        return raw
    now, good = at.hour * 60 + at.minute, []
    for p, [(h1, m1, h2, m2)] in parts:
        a, b = int(h1) * 60 + int(m1 or 0), int(h2) * 60 + int(m2 or 0)
        if a <= now < b if a < b else now >= a or now < b:
            good.append(p)
    return good[0] if len(good) == 1 else raw


def parse_tarification(text: str | None, gratuit: bool | None = None, at: datetime | None = None) -> SimplePrice:
    """`at` : l'heure du branchement, pour un texte qui donne un prix par créneau."""
    # borné : un texte de plusieurs milliers de caractères (« frais » suivi d'espaces) faisait tourner les motifs plus
    # d'une minute et gelait le serveur (revue de sécurité du 16/12/2026)
    raw = re.sub(r"\s+", " ", (text or "").strip())[:300]
    if gratuit is True:
        return SimplePrice(energy_eur_kwh=0.0, free=True, source="irve_v2", confidence=0.6, raw=raw)
    if not raw:
        return SimplePrice(raw=raw)
    low = raw.lower()
    if re.fullmatch(r"\s*(gratuit|free|0\s*€?)\s*", low):
        return SimplePrice(energy_eur_kwh=0.0, free=True, source="irve_v2", confidence=0.6, raw=raw)
    whole, raw = raw, _part_at(raw, at) if at else raw

    found: dict[str, list[float]] = {"energy": [], "minute": [], "hour": [], "session": []}
    spans: list[tuple[int, int]] = []
    idle: list[float] = []
    notes: list[str] = []
    for kind, rx, mult in _PATTERNS:
        for m in rx.finditer(raw):
            if any(m.start() < e and m.end() > s for s, e in spans):
                continue
            spans.append((m.start(), m.end()))
            after = raw[m.end():m.end() + 40].lower()
            before = re.split(r"[,;.]\s|\+", raw[max(0, m.start() - 40):m.start()])[-1]
            num = _f(m.group(1))
            # « 0,35cts/kWh » : ce sont des euros, pas 0,0035 €
            val = num * (1.0 if mult == 0.01 and num < 1 and kind == "energy" else mult)
            if _HT.search(m.group(0) + raw[m.end():m.end() + 4]) and "ttc" not in m.group(0).lower():
                val *= 1.2
                if "prix HT convertis en TTC (+20 %)" not in notes:
                    notes.append("prix HT convertis en TTC (+20 %)")
            if kind in ("minute", "hour") and (_IDLE.search(after) or _IDLE_BEFORE.search(before)):
                idle.append(val / (60.0 if kind == "hour" else 1.0))
                continue
            found[kind].append(val)
    if not any(found.values()):
        bare = re.fullmatch(r"\s*" + _NUM + r"\s*(?:€|\x80)?\s*", raw)
        if bare and 0.1 <= _f(bare.group(1)) <= 1.0:
            # « 0.4916 » tout seul : presque toujours un prix au kWh
            found["energy"].append(_f(bare.group(1)))
            notes.append("prix sans unité, supposé au kWh")

    p = SimplePrice(source="irve_v2", raw=whole, notes=notes)
    if found["energy"]:
        vals = [v for v in found["energy"] if PLAUSIBLE_EUR_KWH[0] <= v <= PLAUSIBLE_EUR_KWH[1]]
        if len(vals) < len(found["energy"]):
            p.notes.append("prix au kWh incohérent ignoré")
        if vals:
            p.energy_eur_kwh = max(vals)  # prudent : on retient le plus cher
            p.energy_range = (min(vals), max(vals))
    mins = list(found["minute"]) + [v / 60.0 for v in found["hour"]]
    if mins:
        p.time_eur_min = max(mins)
    if found["session"]:
        p.session_eur = max(found["session"])
        p.flat = raw != whole and not found["energy"] and not mins
    if idle:
        p.notes.append(f"frais d'occupation après la charge : {fine(max(idle))}/min, débranche à temps")
    if _SLOT.search(raw) and (mins or found["session"]) or raw != whole:
        p.notes.append("prix selon l'heure, à lire sur place")
    n = int(p.energy_eur_kwh is not None) + sum(bool(found[k]) for k in ("minute", "hour", "session"))
    if n:
        p.confidence = 0.5 if len(raw) < 60 else 0.35
        if p.energy_range and p.energy_range[0] != p.energy_range[1]:
            p.notes.append("plusieurs prix selon l'horaire : on retient le plus élevé")
    else:
        # "voir tarif gireve", "selon application"...
        p.notes.append("texte de tarif non exploitable")
    return p


# --------------------------------------------------------------------------
# 1 bis) Texte « structuré » : un tarif OCPI mis en phrases par l'opérateur
# --------------------------------------------------------------------------
# Environ 3 900 stations (EASYCHARGE, Citeos...) publient en v2 un texte généré à partir de leur tarif :
#   « entre 08:00 et 20:00 : 0.309€ par kwh de charge, 3.75€ par heure d'occupation hors charge,
#     entre 20:00 et 08:00 : 0.309€ par kwh de charge, par défaut : 0.309€ par kwh de charge »
# Chaque « entre A et B : » ou « par défaut : » ouvre un élément ; les composants qui suivent sans
# préfixe appartiennent au même élément. On le retraduit en tarif OCPI : les frais d'occupation et
# les créneaux deviennent exploitables pour l'heure limite de débranchement.

_STRUCT_HINT = re.compile(r"par (?:kwh de charge|heure de charge|heure d'occupation)", re.I)
_STRUCT_HEAD = re.compile(r"^\s*(?:entre\s+(\d{1,2}:\d{2})\s+et\s+(\d{1,2}:\d{2})|par d[ée]faut)\s*:\s*", re.I)
_STRUCT_COMP = [
    (re.compile(_NUM + r"\s*(?:€|\x80)\s*par\s+kwh\s+de\s+charge", re.I), "ENERGY"),
    (re.compile(_NUM + r"\s*(?:€|\x80)\s*par\s+heure\s+de\s+charge", re.I), "TIME"),
    (re.compile(_NUM + r"\s*(?:€|\x80)\s*par\s+heure\s+d'occupation", re.I), "PARKING_TIME"),
    (re.compile(_NUM + r"\s*(?:€|\x80)\s*par\s+(?:session|recharge)", re.I), "FLAT"),
]


def parse_structured(text: str | None, vat: float = 1.0) -> "Tariff | None":
    """`vat` : 1,2 quand l'opérateur écrit ses prix hors taxe."""
    text = (text or "")[:400]   # borné, comme parse_tarification
    if not text or not _STRUCT_HINT.search(text):
        return None
    part = text.split(" | ")[0]  # plusieurs tarifs accolés : le premier
    els: list[TariffElement] = []
    cur: TariffElement | None = None
    for seg in part.split(","):
        seg = seg.strip()
        if not seg:
            continue
        head = _STRUCT_HEAD.match(seg)
        if head:
            restr = {"start_time": head.group(1), "end_time": head.group(2)} if head.group(1) else {}
            cur = TariffElement(len(els), restr, [])
            els.append(cur)
            seg = seg[head.end():]
        elif cur is None:
            cur = TariffElement(len(els), {}, [])
            els.append(cur)
        for rx, ctype in _STRUCT_COMP:
            m = rx.search(seg)
            if m:
                price = _f(m.group(1))
                if ctype == "ENERGY" and not (PLAUSIBLE_EUR_KWH[0] <= price <= PLAUSIBLE_EUR_KWH[1]):
                    return None
                cur.components.append({"type": ctype, "price": round(price * vat, 5)})
                break
        else:
            return None  # segment inconnu : on ne devine pas
    els = [e for e in els if e.components]
    if not els or not any(c["type"] == "ENERGY" for e in els for c in e.components):
        return None
    return Tariff("texte:" + part[:40], els)


# --------------------------------------------------------------------------
# 2) Tarifs structurés IRVE v3 (OCPI TariffElement)
# --------------------------------------------------------------------------


@dataclass
class TariffElement:
    index: int
    restrictions: dict
    components: list[dict]


@dataclass
class Tariff:
    tarif_id: str
    elements: list[TariffElement]
    min_price: float | None = None
    max_price: float | None = None
    start: datetime | None = None
    end: datetime | None = None
    updated: str | None = None   # dernière mise à jour dite par l'opérateur


# au-delà, une erreur de saisie : 1,50 €/kWh, 120 €/h, 100 € de forfait
PRICE_MAX = {"ENERGY": 1.5, "TIME": 120.0, "PARKING_TIME": 120.0, "FLAT": 100.0}
ELEMENTS_MAX, COMPONENTS_MAX = 200, 20   # créneaux d'un tarif, prix d'un créneau : relus à chaque minute d'une charge simulée


def _finite(v, top: float) -> bool:
    try:
        return 0 <= float(v) <= top   # faux aussi pour « pas un nombre »
    except (TypeError, ValueError, OverflowError):
        return False


def check_element(restr, comps) -> None:
    """Lève ValueError si un élément de tarif ne peut pas être calculé. Le fichier est public et rempli à la main : une heure écrite
    « 8h » ou un prix en toutes lettres faisait échouer toute la recherche autour de la borne (revue du 23/12/2026)."""
    if (not isinstance(restr, dict) or not isinstance(comps, list) or len(comps) > COMPONENTS_MAX
            or not all(isinstance(c, dict) for c in comps)):
        raise ValueError("élément illisible")
    for k in ("start_time", "end_time"):
        if k in restr and not re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", str(restr[k])):
            raise ValueError(f"heure illisible : {restr[k]!r}")
    for k in ("min_kwh", "max_kwh", "min_power", "max_power", "min_duration", "max_duration"):
        if k in restr and not _finite(restr[k], 1e9):
            raise ValueError(f"seuil illisible : {k}")
    if not isinstance(restr.get("day_of_week") or [], list):
        raise ValueError("jours illisibles")
    for c in comps:
        price = c.get("price")
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not 0 <= price <= PRICE_MAX.get(c.get("type"), 120.0):
            raise ValueError("prix impossible")
        if c.get("grace_min") is not None and not _finite(c["grace_min"], 1440):
            raise ValueError("délai illisible")


def tariff_from_rows(rows: list[dict]) -> Tariff:
    if len(rows) > ELEMENTS_MAX:
        raise ValueError("trop d'éléments")
    rows = sorted(rows, key=lambda r: int(r["element_index"]))
    els = []
    for r in rows:
        restr = r["restrictions"]
        comps = r["price_components"]
        restr = json.loads(restr) if isinstance(restr, str) and restr else (restr or {})
        comps = json.loads(comps) if isinstance(comps, str) and comps else (comps or [])
        check_element(restr, comps)
        els.append(TariffElement(int(r["element_index"]), restr, comps))
    r0 = rows[0]

    def num(x):
        try:
            return float(x) if x not in (None, "") else None
        except ValueError:
            return None

    return Tariff(r0["tarif_id"], els, num(r0.get("min_price")), num(r0.get("max_price")), updated=r0.get("updated"))


def for_power(tariff: Tariff, kw: float | None) -> Tariff:
    """Le tarif d'une borne de cette puissance. Lidl écrit « jusqu'à 49 kW : 0,29, à partir de 50 : 0,39 » pour distinguer ses bornes
    lentes des rapides ; appliqué à la puissance prise à chaque minute, la fin de charge passait à 0,29 (revue du 23/12/2026)."""
    if not any("min_power" in e.restrictions or "max_power" in e.restrictions for e in tariff.elements):
        return tariff
    kw = float(kw or 0)

    def keep(at):
        return [e for e in tariff.elements if float(e.restrictions.get("min_power") or 0) <= at
                and not ("max_power" in e.restrictions and at > float(e.restrictions["max_power"]))]

    def energy(els):
        return any(c.get("type") == "ENERGY" for e in els for c in e.components)
    els = keep(kw)
    if not energy(els):   # entre deux paliers (49 et 50 kW) : le palier du dessus, jamais un kWh gratuit
        above = sorted({float(e.restrictions["min_power"]) for e in tariff.elements if float(e.restrictions.get("min_power") or 0) > kw})
        els = next((k for k in map(keep, above) if energy(k)), els)
    els = [TariffElement(e.index, {k: v for k, v in e.restrictions.items() if k not in ("min_power", "max_power")}, e.components)
           for e in els]
    return replace(tariff, elements=els)


def with_grace(tariff: Tariff, minutes: float | None) -> Tariff:
    """Le délai connu du réseau avant les frais d'attente, quand le tarif publié ne le dit pas."""
    if not minutes or not any(c.get("type") == "PARKING_TIME" and c.get("price") for e in tariff.elements for c in e.components):
        return tariff
    return replace(tariff, elements=[TariffElement(e.index, e.restrictions, [
        {**c, "grace_min": c.get("grace_min") or minutes} if c.get("type") == "PARKING_TIME" else c for c in e.components])
        for e in tariff.elements])


def idle_note(tariff: Tariff) -> str | None:
    """« après la charge : 0,075 €/min de 8 h à 20 h, au bout de 30 min » : ce qu'on n'apprenait qu'une fois branché."""
    best = max(((float(c["price"]), e, c) for e in tariff.elements for c in e.components
                if c.get("type") == "PARKING_TIME" and float(c.get("price") or 0) > 0), key=lambda x: x[0], default=None)
    if not best:
        return None
    price, e, c = best
    r = e.restrictions
    hours = f" de {_h(r.get('start_time'))} à {_h(r.get('end_time'))}" if r.get("start_time") or r.get("end_time") else ""
    grace = f", au bout de {float(c['grace_min']):.0f} min" if c.get("grace_min") else ""
    return f"après la charge : {fine(price / 60)}/min{hours}{grace}"


def congestion_note(tariff: Tariff) -> str | None:
    """Les frais d'affluence de Tesla : ils dépendent du monde sur place, donc dits, jamais comptés."""
    best = max(((float(c["price"]), e.restrictions) for e in tariff.elements for c in e.components
                if c.get("type") == "CONGESTION_TIME" and float(c.get("price") or 0) > 0), key=lambda x: x[0], default=None)
    if not best:
        return None
    price, r = best
    soc = r.get("min_vehicle_soc")   # rempli à la main dans un fichier public : illisible, on dit le reste
    above = f" et de batterie au-dessus de {float(soc):.0f} %" if soc and soc is not True and _finite(soc, 100) else ""
    return f"en cas d'affluence{above} : jusqu'à {fine(price / 60)}/min en plus"


def _h(s: str | None) -> str:
    m = _hhmm(s or "00:00") % 1440
    return "minuit" if m == 0 else f"{m // 60} h" + (f" {m % 60:02d}" if m % 60 else "")


@functools.lru_cache(maxsize=512)   # les mêmes heures relues à chaque minute simulée de chaque borne
def _hhmm(s: str) -> int:
    h, m = s.split(":")[:2]
    return int(h) * 60 + int(m)


_DOW = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]


def _restriction_ok(r: dict, now: datetime, elapsed_s: float, kwh: float, power_kw: float) -> bool:
    if not r:
        return True
    tod = now.hour * 60 + now.minute
    if "start_time" in r or "end_time" in r:
        st = _hhmm(r.get("start_time", "00:00"))
        en = _hhmm(r.get("end_time", "00:00"))
        if en == 0:
            en = 24 * 60
        inside = st <= tod < en if st < en else (tod >= st or tod < en)
        if not inside:
            return False
    if "day_of_week" in r and r["day_of_week"]:
        if _DOW[now.weekday()] not in r["day_of_week"]:
            return False
    if "min_kwh" in r and kwh < float(r["min_kwh"]):
        return False
    if "max_kwh" in r and kwh >= float(r["max_kwh"]):
        return False
    if "min_power" in r and power_kw < float(r["min_power"]):
        return False
    if "max_power" in r and power_kw >= float(r["max_power"]):
        return False
    if "min_duration" in r and elapsed_s < float(r["min_duration"]):
        return False
    if "max_duration" in r and elapsed_s >= float(r["max_duration"]):
        return False
    return True


def _active(tariff: Tariff, ctype: str, now: datetime, elapsed_min: float, kwh: float, p: float):
    for el in tariff.elements:
        for c in el.components:   # le type d'abord : la plupart des créneaux n'ont ni forfait ni prix à la minute
            if c.get("type") == ctype:
                if _restriction_ok(el.restrictions, now, elapsed_min * 60, kwh, p):
                    return c
                break
    return None


def rates_at(tariff: Tariff, now: datetime, elapsed_min: float = 0.0, kwh: float = 1.0,
             power_kw: float = 7.0, idle_min: float = math.inf) -> dict:
    """Prix en vigueur à un instant : EUR/kWh, EUR/h en charge, EUR/h d'occupation (après la charge).

    `kwh` : 1 par défaut, la charge a commencé (Plenitude pose ses frais d'attente « à partir de 0,1 kWh ») ; `idle_min` : minutes
    d'attente depuis la fin de la charge, pour les réseaux qui laissent un délai."""
    e = _active(tariff, "ENERGY", now, elapsed_min, kwh, power_kw)
    t = _active(tariff, "TIME", now, elapsed_min, kwh, power_kw)
    pk = _active(tariff, "PARKING_TIME", now, elapsed_min, kwh, 0.0)
    if pk and idle_min < float(pk.get("grace_min") or 0):
        pk = None
    return {"eur_kwh": float(e["price"]) if e else 0.0,
            "eur_h_charging": float(t["price"]) if t else 0.0,
            "eur_h_idle": float(pk["price"]) if pk else 0.0}


def later(t: datetime, minutes: float) -> datetime:
    """`minutes` plus tard pour de vrai : la nuit du changement d'heure, ajouter à l'heure locale se trompe d'une heure."""
    if t.tzinfo is None:
        return t + timedelta(minutes=minutes)
    return (t.astimezone(timezone.utc) + timedelta(minutes=minutes)).astimezone(t.tzinfo)


def evaluate_tariff(tariff: Tariff, start: datetime, slices: list[tuple[float, float, float]],
                    idle_minutes: float = 0.0, elapsed: float = 0.0) -> tuple[float, str]:
    """Coût d'une session décrite par des tranches (minutes, kWh réseau, kW).

    Sémantique OCPI : pour chaque type de composant, le premier élément dont les
    restrictions sont satisfaites s'applique. ENERGY en EUR/kWh, TIME et PARKING_TIME
    en EUR/h, FLAT une fois. `idle_minutes` : temps branché après la fin de la charge ; `elapsed` : déjà branché
    avant `start` (les tarifs à la durée comptent depuis le branchement).
    """
    energy_cost = time_cost = parking_cost = flat = 0.0
    kwh_tot = 0.0
    t = elapsed
    now = start
    flat_done = False
    p = 0.0

    for minutes, kwh, p in slices:
        # sous-découpage à la minute pour suivre les changements d'horaire / durée
        n = max(1, math.ceil(minutes))
        dm, dk = minutes / n, kwh / n
        for _ in range(n):
            if not flat_done:
                # forfait compté une fois, dès qu'un élément qui en porte un s'applique (prudent : une charge
                # branchée à 19 h 30 qui court sur la nuit paie aussi le forfait de connexion de nuit)
                c = _active(tariff, "FLAT", now, t, kwh_tot, p)
                if c:
                    flat = float(c["price"])
                    flat_done = True
            c = _active(tariff, "ENERGY", now, t, kwh_tot, p)
            if c:
                energy_cost += float(c["price"]) * dk
            c = _active(tariff, "TIME", now, t, kwh_tot, p)
            if c:
                time_cost += float(c["price"]) * dm / 60.0
            t += dm
            kwh_tot += dk
            now = later(start, t - elapsed)

    n_idle, waited = int(math.ceil(idle_minutes)), 0.0
    for _ in range(n_idle):
        dm = min(1.0, idle_minutes)
        c = _active(tariff, "PARKING_TIME", now, t, kwh_tot, 0.0)
        if c and waited >= float(c.get("grace_min") or 0):
            parking_cost += float(c["price"]) * dm / 60.0
        waited += dm
        t += dm
        idle_minutes -= dm
        now = later(start, t - elapsed)

    total = energy_cost + time_cost + parking_cost + flat
    if tariff.min_price is not None:
        total = max(total, tariff.min_price)
    if tariff.max_price is not None:
        total = min(total, tariff.max_price)
    detail = f"énergie {euros(energy_cost)} + temps {euros(time_cost)} + forfait {euros(flat)}"
    if parking_cost:
        detail += f" + occupation {euros(parking_cost)}"
    return total, detail


def tariff_to_simple(tariff: Tariff, at: datetime) -> SimplePrice:
    """Résumé lisible (prix kWh / minute à une heure donnée) pour l'affichage."""
    sp = SimplePrice(source="irve_v3", confidence=0.85)
    for ctype in ("ENERGY", "TIME", "FLAT"):
        # au début de la charge : un prix à la minute qui ne court qu'après une heure n'est pas « 0,50 €/min » dès le branchement
        c = _active(tariff, ctype, at, 0, 1.0, 0)
        if c and ctype == "ENERGY":
            sp.energy_eur_kwh = float(c["price"])
        elif c and ctype == "TIME":
            sp.time_eur_min = float(c["price"]) / 60.0 or None
        elif c:
            sp.session_eur = float(c["price"])
    return sp


# --------------------------------------------------------------------------
# 3) Surcharges manuelles par réseau / station
# --------------------------------------------------------------------------


@dataclass
class NetworkRule:
    match: dict  # {"operator": "...", "enseigne": "...", "name": "...", "id_station": "..."} regex, casse ignorée
    ac: SimplePrice | None
    dc: SimplePrice | None
    by_hour: list[dict]
    note: str = ""
    windows: list[dict] = field(default_factory=list)
    idle: list[dict] = field(default_factory=list)
    session_eur: float = 0.0
    label: str = ""
    # Prix habituel du réseau, utilisé seulement si la borne ne publie aucun prix exploitable
    # (réseaux dont le prix varie d'une station à l'autre : Electra, Power Dot, Tesla...).
    fallback: bool = False
    confidence: float = 0.95
    verified: str = ""       # AAAA-MM-JJ : le jour où ce prix a été lu
    source: str = ""
    personal: bool = False  # ton tarif (« Mon tarif », mes_prix.yaml) : passe avant tout, même les prix publiés

    def has_schedule(self) -> bool:
        return bool(self.windows or self.idle or self.by_hour)


def load_network_rules(data: dict | None) -> list[NetworkRule]:
    rules = []
    for item in (data or {}).get("networks", []):
        def sp(d):
            if d is None:
                return None
            return SimplePrice(energy_eur_kwh=d.get("eur_kwh"), time_eur_min=d.get("eur_min"),
                               session_eur=d.get("session_eur", item.get("session_eur", 0.0)) or 0.0,
                               source="réseau" if item.get("fallback") else "manuel",
                               confidence=float(d.get("confidence", item.get("confidence",
                                                                          0.5 if item.get("fallback") else 0.95))),
                               raw=item.get("note", ""))
        idle = item.get("idle") or []
        if isinstance(idle, dict):
            idle = [idle]
        rules.append(NetworkRule(item.get("match", {}), sp(item.get("ac")), sp(item.get("dc")),
                                 item.get("by_hour", []), item.get("note", ""), item.get("windows", []), idle,
                                 float(item.get("session_eur", 0.0) or 0.0), item.get("label", ""),
                                 bool(item.get("fallback", False)),
                                 float(item.get("confidence", 0.5 if item.get("fallback") else 0.95)),
                                 verified=str(item.get("verified") or ""), source=str(item.get("source") or ""),
                                 personal=bool(item.get("personal", False))))
    return rules


MATCH_FIELDS = ("name", "operator", "enseigne", "address", "id_station")
# conditions chiffrées : `max_dc_kw: 24` = la règle ne vaut que pour les stations dont le DC ne dépasse pas 24 kW ;
# `min_dc_kw: 50` = seulement celles qui en ont au moins 50 (les hubs rapides de Lyon, 8/12/2026)
NUMERIC_MATCH = {"max_dc_kw": "max_dc_kw"}
NUMERIC_MIN = {"min_dc_kw": "max_dc_kw", "min_ac_kw": "max_ac_kw"}


def _field(station: dict, key: str) -> str:
    if key == "any":  # tous les champs : l'enseigne d'un McDo de l'Ain est « 1261 », son nom dit IZIVIA FAST
        return " ".join(str(station.get(k) or "") for k in MATCH_FIELDS)
    return str(station.get(key) or "")


def match_rule(rules: list[NetworkRule], station: dict, dc: bool, fallback: bool = False) -> NetworkRule | None:
    """Première règle qui correspond. `fallback=True` : seulement les prix de repli des réseaux."""
    for r in rules:
        if r.fallback != fallback:
            continue
        conds = {k: v for k, v in r.match.items() if k not in NUMERIC_MATCH and k not in NUMERIC_MIN}
        if any(float(station.get(f) or 0) > float(r.match[k]) for k, f in NUMERIC_MATCH.items() if k in r.match):
            continue
        if any(float(station.get(f) or 0) < float(r.match[k]) for k, f in NUMERIC_MIN.items() if k in r.match):
            continue
        if all(re.search(pat, _field(station, key), re.I) for key, pat in conds.items()):
            if (r.dc if dc else r.ac) is not None:
                return r
    return None


def rule_tariff(r: NetworkRule, dc: bool) -> Tariff:
    """Traduit une règle manuelle (fenêtres jour/nuit, occupation) en tarif OCPI évaluable minute par minute."""
    base = r.dc if dc else r.ac
    els: list[TariffElement] = []
    wins = [dict(w) for w in r.windows] + [
        {"from": b["from"], "to": b["to"], "eur_kwh": b["eur_kwh"], "dc": b.get("dc", dc)} for b in r.by_hour]
    for w in wins:
        if "dc" in w and bool(w["dc"]) != dc:
            continue
        if "ac" in w and bool(w["ac"]) == dc:
            continue
        restr = {"start_time": w["from"], "end_time": w["to"]}
        if w.get("days"):
            restr["day_of_week"] = [d.upper() for d in w["days"]]
        if w.get("after_min"):
            restr["min_duration"] = float(w["after_min"]) * 60
        if w.get("after_kwh"):  # « à partir de 20 kWh, supplément de 0,38 € par kWh » (IZIVIA Lyon)
            restr["min_kwh"] = float(w["after_kwh"])
        comps = []
        if w.get("eur_kwh") is not None:
            comps.append({"type": "ENERGY", "price": w["eur_kwh"], "step_size": 1})
        if w.get("eur_min") is not None:
            comps.append({"type": "TIME", "price": w["eur_min"] * 60, "step_size": 60})
        if w.get("session_eur") is not None:  # forfait de connexion selon l'heure du branchement
            comps.append({"type": "FLAT", "price": w["session_eur"]})
        els.append(TariffElement(len(els), restr, comps))
    for i in r.idle:
        if "dc" in i and bool(i["dc"]) != dc:
            continue
        restr = {}
        if i.get("from"):
            restr = {"start_time": i["from"], "end_time": i.get("to", "00:00")}
        if i.get("after_min"):
            restr["min_duration"] = float(i["after_min"]) * 60
        els.append(TariffElement(len(els), restr, [{"type": "PARKING_TIME", "price": i["eur_min"] * 60, "step_size": 60,
                                                    **({"grace_min": i["grace_min"]} if i.get("grace_min") else {})}]))
    comps = []
    if base.energy_eur_kwh is not None:
        comps.append({"type": "ENERGY", "price": base.energy_eur_kwh, "step_size": 1})
    if base.time_eur_min:
        comps.append({"type": "TIME", "price": base.time_eur_min * 60, "step_size": 60})
    if base.session_eur:
        comps.append({"type": "FLAT", "price": base.session_eur})
    els.append(TariffElement(len(els), {}, comps))
    return Tariff(f"{'réseau' if r.fallback else 'manuel'}:{r.label or r.match}", els)


def rule_price(r: NetworkRule, dc: bool, at: datetime) -> SimplePrice:
    base = r.dc if dc else r.ac
    price = replace(base, notes=list(base.notes))
    if r.has_schedule():
        rt = rates_at(rule_tariff(r, dc), at)
        price.energy_eur_kwh = rt["eur_kwh"] or price.energy_eur_kwh
        price.time_eur_min = (rt["eur_h_charging"] / 60) or price.time_eur_min
    if r.note:
        price.notes.append(r.note)
    return price


def match_network(rules: list[NetworkRule], station: dict, dc: bool, at: datetime) -> SimplePrice | None:
    r = match_rule(rules, station, dc)
    return rule_price(r, dc, at) if r else None


# --------------------------------------------------------------------------
# Coût d'une session pour une voiture donnée
# --------------------------------------------------------------------------


def estimate_cost(slices: list[tuple[float, float, float]], start: datetime,
                  simple: SimplePrice | None = None, tariff: Tariff | None = None,
                  tariff_source: str = "irve_v3", idle_minutes: float = 0.0,
                  confidence: float | None = None, elapsed: float = 0.0) -> CostEstimate:
    kwh = sum(s[1] for s in slices)
    minutes = sum(s[0] for s in slices)
    if kwh <= 0:
        return CostEstimate(None, 0.0, 0.0, None, "aucune", 0.0, "pas de charge possible")
    if tariff is not None:
        total, detail = evaluate_tariff(tariff, start, slices, idle_minutes, elapsed)
        conf = confidence if confidence is not None else 0.95 if tariff_source == "manuel" else 0.85
        return CostEstimate(total, kwh, minutes, total / kwh, tariff_source, conf, detail)
    if simple is None or not simple.known:
        return CostEstimate(None, kwh, minutes, None, "inconnu", 0.0, "prix non publié")
    if simple.free:
        return CostEstimate(0.0, kwh, minutes, 0.0, simple.source, simple.confidence, "gratuit (annoncé)")
    e = (simple.energy_eur_kwh or 0.0) * kwh
    t = (simple.time_eur_min or 0.0) * minutes
    total = e + t + (simple.session_eur or 0.0)
    detail = f"énergie {euros(e)} + temps {euros(t)} + forfait {euros(simple.session_eur or 0)}"
    if simple.time_eur_min and minutes:
        avg_kw = kwh / (minutes / 60)
        detail += f" (temps facturé à {avg_kw:.1f} kW moyens pour ta voiture)".replace(".", ",")
    return CostEstimate(total, kwh, minutes, total / kwh, simple.source, simple.confidence, detail)
