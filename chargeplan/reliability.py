"""Score de fiabilité d'une station (0 à 100), avec les raisons en clair.

Idée : ne jamais faire confiance à la base nationale seule. On croise
- la présence et la fraîcheur des données dynamiques (une station "muette" est suspecte) ;
- l'état déclaré des points de charge ;
- l'âge de la fiche statique ;
- tes retours terrain (et ceux de ta famille si tu partages l'instance), qui pèsent le plus.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class Reliability:
    score: int
    label: str
    reasons: list[str] = field(default_factory=list)
    observed_kw: float | None = None  # puissance réellement constatée sur place, si connue
    usable: bool = True  # False si un retour récent dit que la borne n'existe plus / est HS


def _parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            d = datetime.strptime(s[:10], "%Y-%m-%d")
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d


KNOWN = ("en_service", "hors_service")


def _age_h(now: datetime, ts: str | None) -> float | None:
    t = _parse_ts(ts)
    return None if t is None else max(0.0, (now - t).total_seconds() / 3600)


def _points(k: int, n: int, kind: str | None, one: str, many: str) -> str:
    """« 1 point rapide sur 2 libre », « aucun point lent libre », « le seul point est libre »."""
    adj = f" {kind}" if kind else ""
    sing = adj.removesuffix("s")
    if k == 0:
        return f"aucun point{sing} {one}"
    if n == 1:
        return f"le seul point{sing} est {one}"
    return f"{k} points{adj} sur {n} {many}" if k > 1 else f"1 point{sing} sur {n} {one}"


def _fmt_date(ts: str | None) -> str:
    t = _parse_ts(ts)
    return t.strftime("%d/%m") if t else "?"


def _dead_points(k: int, n: int, kind: str | None, last: str) -> str:
    adj = f" {kind}" if kind else ""
    if k > 1:
        return f"{k} points{adj} sur {n} ne démarrent pas, signalés le {_fmt_date(last)}"
    who = f"le seul point{adj.removesuffix('s')}" if n == 1 else f"1 point{adj.removesuffix('s')} sur {n}"
    return f"{who} ne démarre pas, signalé le {_fmt_date(last)}"


def score_station(station: dict, dyn_rows: list[dict], checkins: list[dict],
                  price_known: bool, now: datetime | None = None, want_dc: bool | None = None) -> Reliability:
    """Score 0 à 100.

    `dyn_rows` : états temps réel des points de charge, avec `pdc_dc` (1 si point DC). Quand
    `want_dc` est connu, on ne juge que les points du type voulu : dans un McDo de l'Ain, le
    5/12/2026, les 2 points AC répondaient (« en service, libre ») mais les 4 points rapides
    étaient muets depuis le 30/10. La moyenne des deux disait « fiable » ; les points rapides
    seuls disent « démontés ou en panne ».
    """
    # un retour terrain sur une seule prise (« la prise rapide de la borne B ne démarre pas ») ne juge pas la
    # station entière : il s'affiche sur la prise (favorites), sans toucher au score
    checkins = [c for c in checkins if not c.get("id_pdc")]
    now = now or datetime.now(timezone.utc)
    s = 50.0
    why: list[str] = []
    usable = True
    observed_kw = None
    silent_type = False  # points du type voulu muets alors que les autres répondent

    # ---- données dynamiques ------------------------------------------------
    relevant, siblings = dyn_rows, []
    kind = None
    if want_dc is not None and any(d.get("pdc_dc") is not None for d in dyn_rows):
        relevant = [d for d in dyn_rows if bool(d.get("pdc_dc")) == want_dc]
        siblings = [d for d in dyn_rows if bool(d.get("pdc_dc")) != want_dc]
        kind = "rapides" if want_dc else "lents"
    if relevant:
        s += 10
        ages = [a for a in (_age_h(now, d.get("horodatage")) for d in relevant) if a is not None]
        known = [d for d in relevant if d.get("published", d.get("etat")) in KNOWN]
        known_ages = [a for a in (_age_h(now, d.get("horodatage")) for d in known) if a is not None]
        fresh_h = min(known_ages) if known_ages else None
        if fresh_h is not None and fresh_h < 2:
            s += 15
            why.append("état temps réel à jour")
        elif fresh_h is not None and fresh_h < 48:
            s += 5
            why.append(f"état temps réel vieux de {fresh_h:.0f} h")
        elif fresh_h is not None and fresh_h > 24 * 7:
            s -= 15
            why.append(f"état temps réel figé depuis {fresh_h / 24:.0f} jours")
        elif fresh_h is None:
            s -= 15
            last = max((d.get("horodatage") or "" for d in relevant), default="")
            why.append(f"état des points{' ' + kind if kind else ''} inconnu"
                       + (f" depuis le {_fmt_date(last)}" if last and ages and min(ages) > 48 else ""))
        n = len(relevant)
        ok = sum(1 for d in relevant if d.get("etat") == "en_service")
        hs = sum(1 for d in relevant if d.get("etat") == "hors_service")
        free = sum(1 for d in relevant if d.get("occupation") == "libre" and d.get("etat") == "en_service")
        dead = [d["reported"] for d in relevant if d.get("reported")]   # signalées en panne, même dites libres par l'opérateur
        s += 20 * ok / n - 35 * (hs + len(dead)) / n
        if hs:
            why.append(_points(hs, n, kind, "déclaré", "déclarés") + " hors service")
        alike = max([n, *(d.get("alike", 0) for d in relevant)])   # une prise qui ne publie rien reste une chance
        if dead:
            why.append(_dead_points(len(dead), alike, kind, max(dead)))
        if ok:
            why.append(_points(free, n, kind, "libre", "libres") + " au dernier relevé")
        if hs == n or hs + len(dead) == alike:
            usable = False
        # points du type voulu muets depuis plus d'une semaine alors que leurs voisins répondent
        sib_alive = [d for d in siblings if d.get("etat") in KNOWN
                     and (a := _age_h(now, d.get("horodatage"))) is not None and a < 48]
        if sib_alive and (fresh_h is None or fresh_h > 24 * 7):
            silent_type = True
            last = max((d.get("horodatage") or "" for d in relevant), default="")
            s -= 30
            why.insert(0, f"points {kind} muets depuis le {_fmt_date(last)} alors que les points "
                          f"{'lents' if want_dc else 'rapides'} répondent : probablement en panne ou démontés")
    elif dyn_rows and kind:
        s -= 15
        why.append(f"aucune donnée temps réel pour les points {kind}")
    else:
        # pas de donnée n'est pas une panne : orange (« à vérifier »), le rouge est réservé aux indices de panne
        s -= 5
        why.append("aucune donnée temps réel publiée par l'opérateur")

    # ---- fiche statique ----------------------------------------------------
    upd = _parse_ts(station.get("static_updated"))
    if upd:
        age_d = (now - upd).days
        if age_d > 730:
            s -= 10
            why.append(f"fiche non mise à jour depuis {age_d // 365} ans")
        elif age_d < 180:
            s += 5
    if not price_known:
        s -= 5
        why.append("prix non publié")

    # ---- retours terrain (le plus important) --------------------------------
    seen: list[str] = []
    for c in sorted(checkins, key=lambda c: c["ts"], reverse=True)[:10]:
        t = _parse_ts(c["ts"])
        if not t:
            continue
        age_d = max(0.0, (now - t).total_seconds() / 86400)
        w = 1.0 if age_d < 30 else 0.6 if age_d < 90 else 0.3 if age_d < 365 else 0.1
        st = c["status"]
        when = "aujourd'hui" if age_d < 1 else f"il y a {age_d:.0f} j"
        if st == "ok":
            s += 15 * w
            seen.append(f"retour terrain : fonctionnait ({when})")
        elif st == "ko":
            s -= 30 * w
            seen.append(f"retour terrain : en panne ({when})")
            if age_d < 3:
                usable = False
        elif st == "absent":
            s -= 60 * w
            seen.append(f"retour terrain : borne introuvable ou démontée ({when})")
            if age_d < 180:
                usable = False
        elif st == "degrade":
            s -= 15 * w
            kw = c.get("observed_kw")
            seen.append(f"retour terrain : puissance réduite{f' ({kw:g} kW constatés)' if kw else ''} ({when})")
        if c.get("observed_kw") and observed_kw is None and age_d < 180:
            observed_kw = float(c["observed_kw"])
    why = seen[:1] + why + seen[1:]  # le dernier avis en premier : les applis ne montrent que deux raisons

    latest = max(checkins, key=lambda c: c["ts"], default=None)
    latest_age = (now - _parse_ts(latest["ts"])).total_seconds() / 86400 if latest and _parse_ts(latest["ts"]) else None
    if silent_type and not (latest and latest["status"] == "ok" and latest_age is not None and latest_age < 60):
        usable = False  # un retour terrain « ça marche » récent l'emporte sur le silence des données

    score = int(max(0, min(100, round(s))))
    label = "fiable" if score >= 70 else "à vérifier" if score >= 40 else "douteuse"
    if not usable:
        label = "à éviter"
        score = min(score, 15)
    return Reliability(score, label, why, observed_kw, usable)
