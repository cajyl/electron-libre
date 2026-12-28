"""Les trajets à la suite : chacun part de ce que laissent les précédents.

« On sait ce qu'on va faire avant » (Augustin, 23/12/2026) : un aller-retour mercredi, puis un départ en week-end jeudi
sans recharger entre les deux. Chaque trajet était jugé seul, avec le % du moment (« tu as 100 % ») : ici on suit la voiture, d'un trajet à
l'autre, avec ce qu'elle use les jours ordinaires, la charge en cours, l'endroit où elle dort et le retour à la maison.
Un trajet qui demande de recharger d'abord rend la suite inconnue (jusqu'où ira cette recharge ?) : on dit alors ce
qu'il faudra au départ, sans inventer un %."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from . import security
from .energy import whole
from .geo import haversine_km
from .vehicle import latest_state

log = logging.getLogger(__name__)

NEAR_H = 48          # au-delà, la météo et la batterie bougent encore : ce qu'il faudra au départ, pas un verdict ferme
PROJECT_DAYS = 7     # la batterie se prévoit sur la semaine, comme la courbe
BACK_KM = 150        # garée plus loin que ça de la maison, elle ne rentre pas forcément ce soir
LEFT_H = 3           # en plus d'une fois et demie la route : au-delà, si la voiture n'a pas bougé, le trajet ne se fait pas
THERE_KM = 3         # garée à moins que ça de la destination : arrivée
HOME_MIN = 20        # rentrée depuis plus longtemps que ça après un départ : le trajet ne se fait plus
WAIT_LOST = 5         # points perdus sans avoir bougé (la clim, le froid) : au-delà, elle est sans doute en route


def _time(s: str, tz) -> datetime:
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=tz)


class Battery:
    """La batterie prévue, d'un trajet à l'autre. `soc` à None : on ne sait plus."""

    def __init__(self, svc, now: datetime):
        from . import insights
        self.days_between = insights.ordinary_days
        st = latest_state(svc.con)
        self.svc, self.t = svc, now
        self.soc = float(st.soc) if st and st.soc is not None else None
        self.now_soc = self.soc
        self.heard = _time(st.data_ts or st.ts, timezone.utc) if st else None
        rate = insights.daily_rate(svc.con, now)
        self.rate = rate["pct_day"] if rate else 0.0
        self.counted: list[str] = []   # les trajets déjà retirés
        self.spent = 0.0
        self.home_first = False        # le retour à la maison de ce soir est compté
        self.days: set = set()

    def at(self, when: datetime) -> float | None:
        if self.soc is None or when > self.t + timedelta(days=PROJECT_DAYS):
            return None
        end = None if self.counted or self.home_first else self.svc.charge_end()
        if end:  # en charge : le % qu'elle aura, puis le rythme ordinaire une fois la charge finie
            soc = self.svc.projected_soc(when)[0]
            return max(0.0, soc - self.rate * self.days_between(end, when, self.svc.tz))
        return max(0.0, self.soc - self.rate * self.days_between(self.t, when, self.svc.tz))

    def spend(self, when: datetime, before: float, used: float) -> float:
        """Un trajet prend la place d'une journée ordinaire (déjà dans le rythme), une seule fois par jour."""
        off = 0.0 if when.date() in self.days else self.rate
        self.days.add(when.date())
        used = max(0.0, used - off)
        self.soc, self.t, self.spent = max(0.0, before - used), max(when, self.t), self.spent + used
        return self.soc

    def lose(self) -> None:
        self.soc = None

    def why(self) -> str | None:
        """Ce qui est déjà retiré, à mettre entre parenthèses."""
        if len(self.counted) == 1:
            return f"après {self.counted[0]}"
        if self.counted:
            return f"après tes {len(self.counted)} trajets d'ici là"
        return "retour à la maison compris" if self.home_first else None


def plan_all(svc, trips: list[dict], now: datetime) -> None:
    """Remplit chaque trajet : plan, distance, % à avoir au départ, % prévus au départ et à l'arrivée."""
    trips.sort(key=lambda t: _time(t["depart"], svc.tz))
    b = Battery(svc, now)
    mine = [t for t in trips if not t.get("invited")]   # une invitation reçue ne compte pas : un inconnu peut en envoyer
    here = _just_left(svc, b, now, mine)
    outs = {t["uid"] for t in mine if t.get("leg") == "aller"}
    staying = any(t.get("leg") == "retour" and t.get("uid") not in outs for t in mine)  # déjà en séjour
    for t in trips:
        try:
            after = next((x for x in mine[mine.index(t) + 1:]), None) if t in mine else None
            here = _one(svc, t, b, here, now, staying, after)
        except Exception as e:  # noqa: BLE001
            # ni le titre de l'événement ni les adresses appelées dans le journal (revue de sécurité)
            log.warning("un trajet (%s) ignoré : %s", t["source"], security.safe(e))


def _km(a, b) -> float:
    return haversine_km(a["lat"], a["lon"], b["lat"], b["lon"]) if None not in (a["lat"], b["lat"]) else 0.0


def _parked_again(a, b) -> bool:
    return (None not in (a["mileage_km"], b["mileage_km"]) and b["mileage_km"] - a["mileage_km"] >= 1) or _km(a, b) > 1


def _since(svc, dep: datetime, where: str, rt: bool = False) -> tuple[float, bool, datetime | None]:
    """Depuis un départ : le % parti depuis le dernier endroit où elle s'est garée, si c'est ailleurs qu'au départ, et depuis quand.

    En route elle envoie son %, mais sa position et son kilométrage n'avancent qu'une fois garée : « elle est à la
    maison » ne veut alors rien dire (revue du 23/12/2026 : « Pour rentrer (0 km) » pendant tout un trajet)."""
    lo = (dep - timedelta(minutes=45)).astimezone(timezone.utc).isoformat()   # partie un peu en avance
    q = "SELECT soc, mileage_km, lat, lon, COALESCE(data_ts, ts) AS at FROM vehicle_state WHERE soc IS NOT NULL AND COALESCE(data_ts, ts) "
    old = svc.con.execute(q + "<= ? ORDER BY ts DESC LIMIT 1", (lo,)).fetchall()
    rows = old + svc.con.execute(q + "> ? ORDER BY ts", (lo,)).fetchall()
    if not rows:
        return 0.0, False, None
    dest, home, seen = svc.place(where), svc.home_place(), False

    def near(r, p) -> bool:
        return bool(p and r["lat"] is not None and haversine_km(r["lat"], r["lon"], p.lat, p.lon) < THERE_KM)

    first = parked = 0   # d'où part la route, et le dernier endroit où elle s'est garée
    for i in range(1, len(rows)):
        if not _parked_again(rows[i - 1], rows[i]):
            continue
        parked = i
        # garée à l'heure du départ, la route n'a pas commencé : on repart de là, d'où qu'elle arrive (sauf déjà à destination)
        a, b = rows[first], rows[i]
        seen = seen or near(b, dest)
        before = _time(b["at"], svc.tz) <= dep and not near(b, dest)
        # une course après l'heure, revenue au même endroit en moins de route qu'il n'en faut pour y aller
        loop = (dest and None not in (a["lat"], a["mileage_km"], b["mileage_km"]) and _km(a, b) < THERE_KM
                and b["mileage_km"] - a["mileage_km"] < (1.6 if rt else 0.8) * haversine_km(a["lat"], a["lon"], dest.lat, dest.lon))
        # rentrée d'ailleurs sans être passée par la destination : la route n'a pas commencé non plus
        back = near(b, home) and not near(a, home) and not seen
        if before or loop or back:
            first = i
    since = rows[parked:]
    return max(0.0, max(r["soc"] for r in since) - rows[-1]["soc"]), parked > first, _time(rows[parked]["at"], svc.tz)


def _there(svc, where: str) -> bool:
    car, dest = svc.car_place(), svc.place(where)
    return bool(car and dest and haversine_km(car.lat, car.lon, dest.lat, dest.lon) < THERE_KM)


def waiting(svc, dep: datetime, where: str, now: datetime) -> bool:
    """Un trajet du jour dont l'heure n'est pas dite : la voiture est-elle encore là d'où elle doit partir ?

    Ni arrivée, ni garée en chemin, ni en train de rouler. Un doute (plus rien reçu depuis quelques points perdus) compte
    comme un départ : redemander la charge de tout l'aller à une voiture en route ferait une fausse alerte."""
    from . import drive
    if now.astimezone(svc.tz).date() != dep.astimezone(svc.tz).date() or _there(svc, where):
        return False
    lost, moved, _ = _since(svc, dep, where)
    return not moved and lost < WAIT_LOST and not drive.rolling(svc, now.astimezone(timezone.utc))


def next_quarter(now: datetime, tz) -> datetime:
    d = now.astimezone(tz).replace(second=0, microsecond=0)
    return d + timedelta(minutes=15 - d.minute % 15)


def _just_left(svc, b: Battery, now: datetime, mine: list[dict]) -> str | None:
    """Un trajet parti il y a peu, sorti de la liste : ce qu'il lui reste à prendre se retire quand même.

    Un trajet noté, ou l'aller d'un séjour du calendrier (il ne reste que son retour dans la liste)."""
    if b.soc is None or not b.heard:
        return None
    gone = []
    outs = {t["uid"] for t in mine if t.get("leg") == "aller"}
    for t in mine:
        if t.get("leg") == "retour" and t["uid"] not in outs:
            gone.append((_time(t["stay"]["start"], svc.tz), t["title"], t["where"], False, bool(t.get("all_day"))))
    r = svc.con.execute("SELECT * FROM planned_trip WHERE depart_ts >= ? AND depart_ts < ? ORDER BY depart_ts DESC LIMIT 1",
                        ((now - timedelta(hours=24)).isoformat(), now.isoformat())).fetchone()
    from .service import calendar_copy
    # porté par le calendrier : il est déjà dans la liste, où qu'il y ait été déplacé (ou c'est l'aller d'un séjour)
    if r and not calendar_copy([t for t in mine if t["source"] == "agenda"], r):
        gone.append((_time(r["depart_ts"], svc.tz), r["title"], f"{r['lat']},{r['lon']}", bool(r["round_trip"]), False))
    gone = [g for g in gone if now - timedelta(hours=24) <= g[0] <= now]
    if not gone:
        return None
    dep, title, where, rt, all_day = max(gone, key=lambda g: g[0])
    try:
        lost, moved, at = _since(svc, dep, where, rt)
        if moved:
            if rt or not svc.car_place() or _there(svc, where):
                return None   # arrivée : le % relevé dit tout
            if lost < 2 and now - at > timedelta(minutes=HOME_MIN) and svc.home_place() and _there(svc, "maison"):
                return None   # demi-tour : rentrée, l'aller n'est plus à faire ; deux points de moins, elle est repartie
        p = svc.plan(where, dep, soc=100, round_trip=rt)
    except Exception:  # noqa: BLE001
        return None
    if all_day:   # parti à une heure que personne n'a dite : l'aller compte jusqu'au soir
        if now.astimezone(svc.tz).date() != dep.astimezone(svc.tz).date():
            return None
    elif now > dep + timedelta(minutes=1.5 * p.duration_min * (2 if rt else 1), hours=LEFT_H):
        return None
    end = svc.charge_end()   # une recharge en route : on repart avec ce qu'elle aura donné
    b.spend(now, svc.projected_soc(end)[0] if end else b.soc, max(0.0, p.energy.soc_used_pct - lost))
    b.counted.append(title)
    return "maison" if rt and svc.home_place() else where


def _comes_home(svc, dep: datetime, now: datetime) -> bool:
    """La voiture dort dehors en ce moment, et le trajet part un autre jour : elle sera rentrée d'ici là."""
    car, home = svc.car_place(), svc.home_place()
    if not car or not home or dep.astimezone(svc.tz).date() <= now.astimezone(svc.tz).date():
        return False
    return 0.3 < haversine_km(car.lat, car.lon, home.lat, home.lon) < BACK_KM


def _to_home(svc, where: str) -> bool:
    d, home = svc.place(where), svc.home_place()
    return bool(d and home and haversine_km(d.lat, d.lon, home.lat, home.lon) < 1)


def _one(svc, t: dict, b: Battery, here: str | None, now: datetime, staying: bool, after: dict | None) -> str | None:
    """Un trajet ; renvoie l'endroit où sera la voiture ensuite (None : là où elle est maintenant)."""
    dep = _time(t["depart"], svc.tz)
    counts, retour = not t.get("invited"), t.get("leg") == "retour"
    if counts and not retour and dep < now - timedelta(minutes=5) and b.heard and b.heard > dep and svc.home_place():
        return _under_way(svc, t, b, now, dep, after)
    if counts and not retour and here is None and not staying and _comes_home(svc, dep, now):
        if b.soc is not None:
            back = svc.plan("maison", now + timedelta(minutes=10), soc=100)
            t["back_used"] = round(back.energy.soc_used_pct, 1)
            b.spend(now, b.soc, back.energy.soc_used_pct)
            b.home_first = True
        here = "maison"
    origin = t["origin"] = t["where"] if retour else here
    lost = b.soc is None and b.now_soc is not None
    if retour or dep > now + timedelta(hours=NEAR_H) or lost:
        p, before = _ahead(svc, t, b, dep, origin, retour)
    else:
        p, before = _soon(svc, t, b, dep, origin)
    used = p.energy.soc_used_pct
    t["plan"], t["distance_km"], t["soc_needed"] = p, p.distance_km, min(100.0, p.soc_target)
    if before is not None:
        t["soc_before"] = round(before, 1)
        t["counted"] = list(b.counted)
        t["drain"] = round((b.now_soc or before) - before, 1)
    if not counts:
        return here
    where = here
    if t.get("leg") == "aller":
        where = t["where"]
    elif retour:
        where = "maison"
    elif not t["round_trip"]:
        # aller simple : le trajet suivant est peut-être le retour, déjà noté ; sinon il faudra bien rentrer
        if after and _to_home(svc, after["where"]):
            where = t["where"]
        elif svc.home_place():
            used, where = used * 2, "maison"
    t["spent"] = used
    if before is None or p.soc_target > 100 or before < p.soc_target - 0.5:
        b.lose()   # il faudra recharger d'abord : on ne sait pas jusqu'où
    else:
        t["soc_after"] = round(max(0.0, before - p.energy.soc_used_pct), 1)
        b.spend(dep, before, used)
        t["soc_left"] = round(b.soc, 1)
        b.counted.append(t["title"])
    return where


def _under_way(svc, t: dict, b: Battery, now: datetime, dep: datetime, after: dict | None) -> str:
    """Parti, et la voiture a donné des nouvelles : encore en route, sur place (il reste à rentrer), ou déjà rentrée."""
    lost, moved, _ = _since(svc, dep, t["where"], bool(t.get("round_trip")))
    if not moved and not _there(svc, t["where"]):
        return _rolling(svc, t, b, dep, lost, after)
    p = svc.plan("maison", now + timedelta(minutes=10))
    full = svc.plan(t["where"], now, origin="maison", soc=100)
    if p.distance_km < 1 and b.soc is not None:
        p.headline = f"De retour à la maison, avec {whole(b.soc)} %."
    else:
        p.headline = f"Pour rentrer ({p.distance_km:.0f} km) : {p.headline[:1].lower()}{p.headline[1:]}"
    t["plan"], t["distance_km"], t["soc_needed"] = p, full.distance_km, min(100.0, p.soc_target)
    t["spent"] = p.energy.soc_used_pct
    if b.soc is not None:
        t["soc_before"], t["counted"], t["drain"] = round(b.soc, 1), [], 0.0
        if p.distance_km < 1:
            t["soc_after"] = t["soc_left"] = round(b.soc, 1)
        elif b.soc < p.soc_target - 0.5:
            b.lose()
        else:   # ce que dit la phrase ; la suite de la semaine, elle, compte la journée ordinaire à part
            t["soc_after"] = round(max(0.0, b.soc - p.energy.soc_used_pct), 1)
            t["soc_left"] = round(b.spend(now, b.soc, p.energy.soc_used_pct), 1)
            b.counted.append(t["title"])
    return "maison"


def _rolling(svc, t: dict, b: Battery, dep: datetime, lost: float, after: dict | None) -> str:
    """En route : le trajet entier, jugé avec la batterie du départ, moins ce qui est déjà parti."""
    now_soc = b.soc
    p = svc.plan(t["where"], dep, soc=None if now_soc is None else now_soc + lost, round_trip=t["round_trip"])
    used = p.energy.soc_used_pct
    total = used if t["round_trip"] or (after and _to_home(svc, after["where"])) else used * 2
    t["plan"], t["distance_km"], t["soc_needed"] = p, p.distance_km, min(100.0, max(0.0, p.soc_target - lost))
    t["spent"] = max(0.0, total - lost)
    if now_soc is None:
        return "maison"
    there = max(0.0, now_soc - max(0.0, used - lost))
    if p.verdict == "ok":
        p.headline = (f"En route : il t'en restera environ {whole(there)} % au retour." if t["round_trip"]
                      else f"En route : tu arriveras avec environ {whole(there)} %.")
    else:
        p.headline = f"En route : {p.headline[:1].lower()}{p.headline[1:]}"
    p.soc_now = now_soc
    t["soc_before"], t["counted"], t["drain"], t["soc_after"] = round(now_soc, 1), [], 0.0, round(there, 1)
    if p.verdict != "ok":
        b.lose()
        return "maison"
    t["soc_left"] = round(b.spend(dep, now_soc, t["spent"]), 1)
    b.counted.append(t["title"])
    return "maison" if total != used or t["round_trip"] else t["where"]


def _soon(svc, t: dict, b: Battery, dep: datetime, origin: str | None):
    """Dans les deux jours : un verdict, avec la batterie prévue au départ."""
    before, why = b.at(dep), b.why()
    kw = {"origin": origin, "round_trip": t["round_trip"], "leaving": before}
    # rien à retirer d'ici là : le % de maintenant, tel que l'écran le montre
    if before is not None and (why or (svc.charge_end() is None and round(before) < round(b.now_soc) - 1)):
        kw |= {"soc": before, "after": why or "au rythme habituel"}
    p = svc.plan(t["where"], dep, **kw)
    if t["arrive_by"]:
        p = svc.plan(t["where"], dep - timedelta(minutes=p.duration_min + 10), **kw)
    if "soc" in kw:
        stale = svc._stale_note(latest_state(svc.con))
        if stale:
            p.advice.insert(0, stale)
        if p.verdict == "ok" and svc.charge_end() and b.now_soc - b.spent < p.soc_target:
            p.verdict = "en_charge"   # ça tient à la charge en cours
    else:
        svc._covered_by_charge(p)
    t["depart"] = p.depart
    return p, before


def _ahead(svc, t: dict, b: Battery, dep: datetime, origin: str | None, retour: bool):
    """Plus tard, ou le retour d'un séjour : ce qu'il faudra au départ, et ce qu'il devrait rester à ce moment-là."""
    from .service import km_text
    before = b.at(dep)
    p = svc.plan("maison" if retour else t["where"], dep, origin=origin, soc=100,
                 round_trip=False if retour else t["round_trip"])
    stop, dist = p.stops[0] if p.stops else None, km_text(p.distance_km, t["round_trip"])
    if p.soc_target <= 100 and not stop:
        p.verdict = "retour" if retour else "prevoir"
        p.headline = f"{'Pour rentrer, il' if retour else 'Il'} te faudra {p.soc_target:.0f} % au départ ({dist})"
    else:
        p.verdict = "arret"
        p.headline = (f"{dist}{' pour rentrer' if retour else ''} : "
                      f"{'au moins deux arrêts' if p.two_stops else 'un arrêt'} en route, même en partant plein"
                      + (f" ({'le premier : ' if p.two_stops else ''}{stop['name']}, environ {stop['minutes']:.0f} min)" if stop else ""))
    if p.temp_c is not None:
        seasonal = any("normale de saison" in x for x in [*p.advice, *p.energy.explanation])
        p.headline += (f", {p.temp_c:.0f} °C (normale de saison)" if seasonal
                       else f", {p.temp_c:.0f} °C prévus").replace("-", "\u2212")
    if before is not None:
        short = before < min(99.0, p.soc_target) - 0.5
        if short:
            p.headline += (f". Tu en aurais environ {whole(before)} % : "
                           + ("prévois une recharge sur place." if retour else "recharge avant."))
            if p.verdict != "arret":
                p.verdict = "charge_before"
        elif p.soc_target <= 100:
            p.headline += f". Tu en aurais environ {whole(before)} %, sans recharger d'ici là."
    return p, before


def need(svc, trips: list[dict]) -> tuple[float, dict, list[str], dict] | None:
    """Ce qu'il faut avoir en débranchant : (%, trajet qui le demande, trajets d'avant, premier à partir).

    Le total de ce qui se fait sans recharger entre deux : le second trajet demande 61 %, plus ce qu'aura pris le premier.
    Arrivé à un séjour, on recharge sur place : ce qui suit n'entre pas dans le compte."""
    best, first, before, carried = None, None, [], 0.0
    for t in trips:
        if t.get("invited") or not t.get("soc_needed"):
            continue
        first = first or t
        total = min(100.0, float(t["soc_needed"]) + carried)
        if best is None or total > best[0]:
            best = (total, t, list(before), first)
        if t.get("leg") == "aller":
            break
        carried += t.get("spent") or 0.0   # le retour compris, sauf s'il est noté à part
        before.append(t["title"])
    return best
