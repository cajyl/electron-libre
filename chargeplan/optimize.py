"""Optimiseur de session de charge : jusqu'où charger, et jusqu'à quand rester branché.

Règles, dans l'ordre :
1. ce qu'il te faut vraiment (prochains trajets + marge) est prioritaire ;
2. sinon 80 % : au quotidien ça ménage la batterie, en DC c'est là que la charge s'effondre ;
3. si le prix marginal d'un kWh dépasse un seuil (tarif au temps, tarif de jour...), on s'arrête là
   tant que le besoin est couvert ;
4. on cherche l'heure à partir de laquelle rester branché coûte plus cher (bascule jour/nuit,
   frais d'occupation, pénalité après X heures) : c'est l'heure limite de débranchement.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

from .energy import heure
from .money import eur as euros
from .money import fine
from .pricing import SimplePrice, Tariff, estimate_cost, later, rates_at
from .profiles import VehicleProfile


@dataclass
class Need:
    soc: float
    by: datetime | None = None
    why: str = ""


@dataclass
class Policy:
    daily_target_pct: int = 80
    dc_target_pct: int = 80
    max_target_pct: int = 100
    max_marginal_eur_kwh: float = 0.60
    unplug_margin_min: int = 15


@dataclass
class ChargeAdvice:
    soc_now: float
    target_soc: int
    target_reason: str
    charger_kw: float
    dc: bool
    eta_target: datetime | None
    eta_full: datetime | None
    unplug_by: datetime | None = None
    unplug_reason: str | None = None
    cost_to_target: float | None = None
    eur_kwh_to_target: float | None = None
    soc_at_deadline: float | None = None
    warnings: list[str] = field(default_factory=list)
    marginal: list[tuple[int, float]] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("eta_target", "eta_full", "unplug_by"):
            d[k] = d[k].isoformat(timespec="minutes") if d[k] else None
        return d


def _ceil5(x: float) -> int:
    return int(min(100, math.ceil(x / 5.0) * 5))


def _timeline(profile: VehicleProfile, soc_now: float, charger_kw: float, dc: bool):
    """Minutes cumulées pour atteindre chaque % (pas de 1 %), et tranches détaillées."""
    slices = profile.simulate_charge(soc_now, 100, charger_kw, dc, step_pct=1.0)
    minutes_at = {}
    t = 0.0
    soc = soc_now
    for m, _, _ in slices:
        end = min(100.0, soc + 1.0)
        # un départ à 57,5 % : chaque % entier tombe au milieu d'une tranche (arrondir en sautait un sur deux)
        for n in range(math.floor(soc) + 1, math.floor(end) + 1):
            minutes_at[n] = t + m * (n - soc) / (end - soc)
        t += m
        soc = end
    return slices, minutes_at


def _marginal(profile, slices, soc_now, start, tariff: Tariff | None, simple: SimplePrice | None, plugged: float = 0.0):
    """Prix marginal (EUR/kWh) de chaque tranche de 5 %, au moment où elle serait chargée."""
    out = []
    t = done = 0.0
    soc = soc_now
    i = 0
    while i < len(slices):
        chunk = slices[i:i + 5]
        mins = sum(c[0] for c in chunk)
        kwh = sum(c[1] for c in chunk)
        p = kwh / (mins / 60) if mins else 0
        mid = later(start, t + mins / 2)
        if tariff is not None:
            r = rates_at(tariff, mid, plugged + t + mins / 2, max(1.0, done), p)
            cost = r["eur_kwh"] * kwh + r["eur_h_charging"] * mins / 60
        elif simple is not None and simple.known:
            cost = (simple.energy_eur_kwh or 0) * kwh + (simple.time_eur_min or 0) * mins
        else:
            cost = None
        if kwh > 0 and cost is not None:
            out.append((int(round(soc)), cost / kwh))
        t += mins
        done += kwh
        soc += len(chunk)
        i += 5
    return out


def _deadline(tariff: Tariff | None, start: datetime, eta_target: datetime, horizon_h: float = 24, plugged: float = 0.0):
    """Premier instant où rester branché devient plus cher que maintenant. `plugged` : minutes déjà branchées ; sans
    elles, un surcoût « après 45 min » reculait à chaque relevé (revue du 23/12/2026)."""
    if tariff is None:
        return None, None
    base = rates_at(tariff, start, plugged)
    t = start
    step = timedelta(minutes=5)
    end = start + timedelta(hours=horizon_h)
    while t < end:
        elapsed = plugged + (t - start).total_seconds() / 60
        r = rates_at(tariff, t, elapsed, idle_min=(t - eta_target).total_seconds() / 60)
        charging = t < eta_target
        if charging:
            if r["eur_h_charging"] > base["eur_h_charging"] + 1e-6:
                return t, f"à {heure(t)}, le temps branché passe à {fine(r['eur_h_charging'] / 60)}/min"
            if r["eur_kwh"] > base["eur_kwh"] + 1e-6:
                return t, f"à {heure(t)}, le kWh passe à {fine(r['eur_kwh'])}"
        else:
            if r["eur_h_idle"] > 0:
                return t, (f"charge finie, l'occupation coûte {fine(r['eur_h_idle'] / 60)}/min"
                           + (f" dès {heure(t)}" if t > eta_target + step else ""))
            if r["eur_h_charging"] > base["eur_h_charging"] + 1e-6:
                # beaucoup de bornes facturent le temps branché même charge finie
                return t, f"à {heure(t)}, le temps branché passe à {fine(r['eur_h_charging'] / 60)}/min"
        # pile sur l'heure ronde : un branchement une minute après l'heure ronde donnait une limite une minute trop tard, une fois le tarif changé
        t = (t + step).replace(second=0, microsecond=0)
        t -= timedelta(minutes=t.minute % 5)
    return None, None


def paid_by_the_minute(tariff: Tariff | None, at: datetime) -> bool:
    """La minute branchée se paie autant que la voiture charge ou non (IZIVIA Lyon le jour : 6 €/h, 0,10 €/min
    d'occupation). Couper la charge ne fait alors rien économiser : on paie l'attente pour rien
    (remarque du 7/12/2026, sur une borne de rue IZIVIA de 24 kW avec une limite à 80 %)."""
    if tariff is None:
        return False
    rt = rates_at(tariff, at)
    return rt["eur_h_charging"] > 0 and rt["eur_h_idle"] >= rt["eur_h_charging"] * 0.99 and not rt["eur_kwh"]


def billed_by_time(tariff: Tariff | None, at: datetime) -> bool:
    """La charge se paie au temps, pas au kWh (IZIVIA Lyon le jour, 0,10 €/min). En DC, la borne arrête de compter
    quand la charge s'arrête (facture du 7/12/2026) : couper à 80 % fait donc économiser les minutes de 80 à 100 %,
    mais ces kWh restent bon marché (0,39 € le kWh mesuré) : on charge tant que le kWh reste sous le seuil."""
    if tariff is None:
        return False
    rt = rates_at(tariff, at)
    return rt["eur_h_charging"] > 0 and not rt["eur_kwh"]


def advise(profile: VehicleProfile, charger_kw: float, dc: bool, soc_now: float, now: datetime,
           tariff: Tariff | None = None, simple: SimplePrice | None = None, need: Need | None = None,
           policy: Policy | None = None, car_limit: int | None = None,
           plugged_since: datetime | None = None) -> ChargeAdvice:
    policy = policy or Policy()
    plugged = max(0.0, (now - plugged_since).total_seconds() / 60) if plugged_since else 0.0
    slices, minutes_at = _timeline(profile, soc_now, charger_kw, dc)
    marginal = _marginal(profile, slices, soc_now, now, tariff, simple, plugged)

    # 1-2) objectif de base et besoin
    base = policy.dc_target_pct if dc else policy.daily_target_pct
    reason = ("80 % : au-delà la charge rapide s'effondre" if dc and base == 80
              else f"{base} % au quotidien, ça ménage la batterie")
    by_minute = billed_by_time(tariff, now)
    idle_too = paid_by_the_minute(tariff, now)
    if by_minute:
        # tant que la voiture prend la puissance de la borne, chaque minute payée apporte des kWh ; on ne
        # s'arrête que quand le prix du kWh grimpe (fin de courbe), étape 3
        base = policy.max_target_pct
        reason = ("facturé à la minute, que la voiture charge ou non : autant charger tant que tu es branché"
                  if idle_too else "facturé à la minute pendant la charge : le kWh reste bon marché jusqu'au bout")
    target = base
    need_soc = 0.0
    if need and need.soc > 0:
        need_soc = need.soc
        if _ceil5(need.soc) > target:
            target = _ceil5(need.soc)
            reason = f"{need.why or 'prochain trajet'} : il te faut {need.soc:.0f} %"
    target = int(min(target, policy.max_target_pct))

    # 3) prix marginal trop élevé au-delà du besoin
    expensive_now = None
    for soc, eur in marginal:
        if soc >= max(need_soc, soc_now) and soc < target and eur > policy.max_marginal_eur_kwh:
            capped = max(_ceil5(need_soc), int(soc // 5 * 5), int(math.ceil(soc_now)))
            if capped <= soc_now:
                # cher dès le premier kWh (prise lente facturée au temps, en journée) : tu as branché, on charge,
                # mais on le dit, et on cherche l'heure où la même charge coûterait moins
                expensive_now = eur
            else:
                target = capped
                reason = (f"facturé à la minute : jusqu'à {target} %, au-delà le kWh coûterait "
                          f"{euros(eur)}" if by_minute else
                          f"au-delà de {target} %, chaque kWh te coûterait {euros(eur)} "
                          f"(seuil {euros(policy.max_marginal_eur_kwh)})")
            break

    if target <= soc_now and car_limit and car_limit > soc_now + 0.5:
        # branchée déjà au-dessus de l'objectif : la voiture, elle, ira jusqu'à sa limite (revue du 23/12/2026)
        target, reason = int(min(car_limit, 100)), LIMIT_WHY
    if target <= soc_now:
        adv = ChargeAdvice(soc_now, int(round(soc_now)), "objectif déjà atteint", charger_kw, dc, now, None,
                           marginal=marginal)
        adv.unplug_by, adv.unplug_reason = _deadline(tariff, now, now, plugged=plugged)
        return adv

    m_t = minutes_at.get(target)
    eta_target = later(now, m_t) if m_t is not None else None
    eta_full = later(now, minutes_at[100]) if 100 in minutes_at else None
    adv = ChargeAdvice(soc_now, target, reason, charger_kw, dc, eta_target, eta_full, marginal=marginal)

    sl_target = profile.simulate_charge(soc_now, target, charger_kw, dc)
    cost = estimate_cost(sl_target, now, simple, tariff, "manuel" if tariff else "irve_v3", elapsed=plugged)
    adv.cost_to_target, adv.eur_kwh_to_target = cost.total_eur, cost.eur_per_kwh
    if expensive_now is not None:
        adv.warnings.append(f"cher en ce moment : {euros(cost.eur_per_kwh or expensive_now)} le kWh pour ta voiture")
        cheaper = cheaper_later(sl_target, now, simple, tariff, cost.eur_per_kwh or expensive_now)
        if cheaper:
            adv.warnings.append(f"la même charge à partir de {heure(cheaper[0])} : environ {euros(cheaper[1])} le kWh")

    # 4) heure limite de débranchement
    if eta_target:
        adv.unplug_by, adv.unplug_reason = _deadline(tariff, now, eta_target, plugged=plugged)
        if adv.unplug_by and adv.unplug_by < eta_target:
            reach = max(s for s, m in minutes_at.items() if later(now, m) <= adv.unplug_by) \
                if any(later(now, m) <= adv.unplug_by for m in minutes_at.values()) else soc_now
            adv.soc_at_deadline = reach
            adv.warnings.append(f"tu n'atteindras que {reach:.0f} % avant {heure(adv.unplug_by)}")
    if by_minute and car_limit and car_limit < target and car_limit > soc_now:
        m_l = minutes_at.get(int(car_limit))
        if m_l is not None:
            stop = later(now, m_l)
            adv.warnings.append(f"ta voiture coupera à {car_limit} % (sa limite) vers {heure(stop)}, et tu paieras "
                                f"ensuite la minute sans charger : remonte la limite si tu ne reviens pas d'ici là")
            if adv.unplug_by is None or stop < adv.unplug_by:
                adv.unplug_by = stop
                adv.unplug_reason = f"ta voiture s'arrête à {car_limit} %, l'attente se paie à la minute"
    elif car_limit and need and car_limit < min(100.0, need_soc) - 0.5:
        adv.warnings.append(f"ta voiture s'arrêtera à {car_limit} % (sa limite), et il te faut {min(100.0, need_soc):.0f} % "
                            f"({need.why or 'prochain trajet'}) : remonte la limite")
    if need and need.by and eta_target and eta_target > need.by:
        reach = max((s for s, m in minutes_at.items() if later(now, m) <= need.by), default=soc_now)
        adv.warnings.append(f"objectif atteint après ton départ ({heure(need.by)}) : tu partiras vers {reach:.0f} %")
    if charger_kw <= 0:
        adv.warnings.append("puissance de la borne inconnue")
    return adv


LIMIT_WHY = "ta limite de charge"


def cheaper_later(slices, now: datetime, simple, tariff, current: float, hours: float = 14,
                  gain: float = 0.75) -> tuple[datetime, float] | None:
    """Le meilleur moment (par demi-heure, dans les `hours` heures) pour la même charge, s'il coûte au moins 25 %
    de moins ; le plus tôt parmi ceux à moins de 3 % du meilleur prix."""
    if tariff is None and simple is None:
        return None
    t = now.replace(second=0, microsecond=0) + timedelta(minutes=30 - now.minute % 30)
    found = []
    while t <= now + timedelta(hours=hours):
        c = estimate_cost(slices, t, simple, tariff, "manuel" if tariff else "irve_v3")
        if c.eur_per_kwh is not None:
            found.append((t, c.eur_per_kwh))
        t += timedelta(minutes=30)
    if not found:
        return None
    best = min(e for _, e in found)
    if best >= current * gain:
        return None
    return next((t, e) for t, e in found if e <= best * 1.03)


def summary_fr(adv: ChargeAdvice, station_name: str | None = None) -> tuple[str, str]:
    title = f"En charge à {station_name}" if station_name else "Charge démarrée"
    lines = [f"{adv.soc_now:.0f} %, objectif {adv.target_soc} %"
             + (f" vers {heure(adv.eta_target)}" if adv.eta_target else "") + f" ({adv.target_reason})."]
    if adv.cost_to_target is not None:
        lines.append(f"Environ {euros(adv.cost_to_target)}, soit {euros(adv.eur_kwh_to_target or 0)} le kWh.")
    if adv.unplug_by:
        lines.append(f"À débrancher avant {heure(adv.unplug_by)} : {adv.unplug_reason}.")
    for w in adv.warnings:
        lines.append(f"Attention : {w}.")
    return title, "\n".join(lines)
