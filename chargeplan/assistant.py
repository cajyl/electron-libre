"""Ce qu'une IA reliée à l'outil peut lire et noter (23/12/2026, demande d'Augustin : un serveur MCP).

Une IA lit des textes que d'autres ont écrits (une page, un mail, une invitation) et peut s'y laisser prendre. La barrière est
donc ici, pas dans ses consignes : sa clé (`devices.ASSISTANT`) n'ouvre que `PREFIX`, tout le reste du serveur répond 403,
y compris une route ajoutée demain. Derrière ce préfixe :
- aucune commande de la voiture (clim, limite, klaxon, feux), aucun réglage, aucun appareil ni voiture à ajouter ou retirer ;
- ni position exacte, ni plaque, ni numéro de série : un lieu en mots ;
- d'une invitation reçue, ni le titre ni le lieu : n'importe qui peut en envoyer une ;
- rien qui confirme une adresse ou un point qu'elle essaie : tout ce qui dépend des trajets se calcule sous `coarsely`, et ses
  propres mots lui reviennent tels quels ;
- trois choses à noter, un prix payé, un tarif, un trajet, sans jamais remplacer en silence ce qui est déjà noté. Un trajet
  noté par une IA ne lance pas la clim (`comfort.departures`).
Le programme MCP (`mcp_server.py`), sur l'ordinateur où tourne l'IA, ne fait que relayer ces routes."""

from __future__ import annotations

import contextlib
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import chain, comfort, drive, favorites, insights, limits, money, session, weekly
from .energy import heure
from .forms import DAY, HHMM, MONTH, Entry, Line, TariffIn, tariff_rule
from .geo import coarse, haversine_km
from .monthly import MOIS
from .patterns import DAYS_FR, norm
from .service import AI_CLOSE, AI_OPEN, Place, coarsely, from_ai

log = logging.getLogger(__name__)

PREFIX = "/api/v1/assistant"
REFUSED = "cette clé est celle d'une IA : elle lit et note par /api/v1/assistant, et n'ouvre rien d'autre"
MAX_TRIPS = 20   # notés par une IA et encore à venir
PER_MINUTE, WRITES_PER_MINUTE = 60, 10   # une IA qui tourne en boucle ne doit pas inonder les services de cartes
HOME_WORDS = {norm(x) for x in ("maison", "à la maison", "chez moi", "home")}   # `norm` retire « chez » et « à »
CAR_WORDS = {norm(x) for x in ("voiture", "la voiture", "ma voiture", "car")}
INVITATION = "Invitation reçue"


# ---------------------------------------------------------------- ce qu'elle lit
class AiCharge(BaseModel):
    station: str | None = None
    fast: bool | None = None
    started: str | None = None
    status: str | None = Field(None, description="charging, waiting (branchée sans courant), planned, ended, error, silent")
    speed: str | None = Field(None, description="La vitesse de charge en clair, et si elle est normale pour cette borne")
    target_pct: int | None = None
    target_at: str | None = None
    full_at: str | None = None
    unplug_by: str | None = Field(None, description="Heure limite de débranchement, avant que ça coûte")
    unplug_reason: str | None = None
    reminder_at: str | None = None


class AiCar(BaseModel):
    id: int = Field(..., description="Le numéro à donner pour parler de cette voiture")
    name: str
    battery_pct: float | None = None
    range_km: float | None = None
    plugged: bool | None = None
    charging: bool | None = None
    charge: AiCharge | None = Field(None, description="Présent seulement pendant une charge")
    place: str | None = Field(None, description="Où elle est, en mots ; jamais la position exacte")
    reading_age_min: float | None = Field(None, description="Âge du dernier relevé, en minutes")
    mileage_km: float | None = None
    limit_pct: int | None = Field(None, description="Limite de charge réglée dans la voiture")
    limit_advised_pct: int | None = None
    limit_advised_why: str | None = None
    summary: str | None = Field(None, description="La phrase du jour de l'appli")
    climate: str | None = None
    weather: str | None = Field(None, description="Le temps à l'endroit de la voiture")
    driving: str | None = Field(None, description="Présent seulement quand elle roule")
    problem: str | None = Field(None, description="Les relevés de la voiture n'arrivent plus : pourquoi, et quoi faire")


class AiCars(BaseModel):
    now: str
    today: str = Field(..., description="« mercredi 23 décembre 2026 »")
    cars: list[AiCar]
    prices_shown: str = Field(..., description="TTC ou HT : ce qu'affiche l'appli ; les champs _ttc d'ici sont toujours TTC")
    vat_rate: float


class AiTrip(BaseModel):
    title: str
    origin: str = Field(..., description="appli (noté dans l'appli), IA (noté par une IA), calendrier, ou invitation (titre et "
                                         "lieu non transmis)")
    depart: str | None = None
    time_unknown: bool = Field(False, description="L'événement ne dit que le jour : l'heure de `depart` est supposée, ne pas la donner")
    address: str | None = None
    distance_km: float | None = Field(None, description="Distance d'un aller, au kilomètre")
    round_trip: bool = False
    leg: str | None = Field(None, description="aller ou retour d'un séjour")
    nights: int | None = None
    battery_needed_pct: float | None = Field(None, description="Ce qu'il faut au départ, réserve comprise")
    battery_expected_pct: float | None = Field(None, description="Ce que la voiture devrait avoir au départ, trajets d'avant et "
                                                                 "usage habituel retirés ; absent : on ne sait pas")
    battery_on_arrival_pct: float | None = Field(None, description="À l'arrivée, ou au retour d'un aller-retour")
    after: list[str] = Field([], description="Les trajets déjà retirés de la batterie prévue")
    verdict: str | None = Field(None, description="ok, en_charge (ça tient à la charge en cours), charge_home, charge_before, "
                                                  "stop ou arret (arrêt en route), prevoir et retour (trop tôt pour trancher)")
    headline: str | None = Field(None, description="Le verdict en clair, à reprendre tel quel")
    needs_place: bool = Field(False, description="Lieu deviné : à préciser dans l'appli")


class AiTrips(BaseModel):
    now: str
    today: str
    trips: list[AiTrip]
    usual_pct_per_day: float | None = Field(None, description="Ce que la voiture use un jour ordinaire")
    low_at: str | None = Field(None, description="Quand la batterie passera sous le seuil, sans recharger")
    low_pct: float | None = None
    charge_advised_at: str | None = None


class AiStop(BaseModel):
    name: str
    address: str | None = None
    at_km: float | None = None
    detour_min: float | None = None
    battery_on_arrival_pct: float | None = None
    minutes: float | None = None
    max_kw: float | None = None
    eur_ttc: float | None = None
    reliability: str | None = None


class AiWhatIf(BaseModel):
    now: str
    today: str
    trip: AiTrip
    minutes: float | None = Field(None, description="Durée d'un aller, sans arrêt")
    energy_kwh: float | None = None
    temperature_c: float | None = None
    stops: list[AiStop] = Field([], description="Les arrêts possibles, le meilleur d'abord (un seul suffit)")
    advice: list[str] = []
    leaves_from: str = Field(..., description="D'où part ce trajet dans le calcul : là où les trajets d'avant laissent la voiture")
    conflicts: list[str] = Field([], description="Les trajets déjà prévus au même moment : la voiture ne peut pas faire les deux")
    then: list[AiTrip] = Field([], description="Les trajets déjà notés de la semaine d'après, si celui-ci se fait")


class AiStation(BaseModel):
    id_station: str
    name: str
    address: str | None = None
    operator: str | None = None
    distance_km: float | None = Field(None, description="À vol d'oiseau ; approchée (au kilomètre) depuis la voiture, la maison ou un lieu enregistré")
    fast: bool = Field(False, description="Charge rapide (courant continu)")
    max_kw: float | None = None
    plugs: list[str] = Field([], description="« 24 kW continu : 1 libre sur 2 »")
    eur_kwh_ttc: float | None = Field(None, description="Prix pour cette voiture, maintenant")
    eur_ttc: float | None = Field(None, description="Coût de la charge jusqu'à 80 %")
    minutes: int | None = Field(None, description="Durée de la charge jusqu'à 80 %")
    reliability: int | None = Field(None, description="Fiabilité de 0 à 100")
    reliability_label: str | None = None
    reasons: list[str] = []
    open: bool | None = None
    hours: str | None = None
    favorite: int | None = Field(None, description="Son rang parmi les bornes favorites")


class AiStations(BaseModel):
    now: str
    around: str
    stations: list[AiStation]
    state_age_min: float | None = Field(None, description="Âge de l'état des prises, en minutes")


class AiPastCharge(BaseModel):
    start: str = Field(..., description="À renvoyer tel quel pour noter le prix payé")
    end: str | None = None
    station: str | None = None
    id_station: str | None = None
    kind: str | None = None
    from_pct: float | None = None
    to_pct: float | None = None
    kwh: float | None = None
    minutes: float | None = None
    eur_ttc: float | None = None
    paid: bool = Field(False, description="Vrai : le prix payé. Faux : une estimation")


class AiMonth(BaseModel):
    month: str
    eur_ttc: float | None = None
    eur_kwh_ttc: float | None = None
    kwh: float = 0
    km: float | None = None
    kwh_100: float | None = None
    unpriced: int = Field(0, description="Recharges au prix inconnu, hors du coût")
    charges: list[AiPastCharge] = []
    good: list[str] = []
    to_improve: list[str] = []


# ---------------------------------------------------------------- ce qu'elle note
class AiPaidIn(Entry):
    start: str = Field(..., max_length=40)
    eur_ttc: float = Field(..., ge=0, le=500)
    replace: bool = False


class AiTariffIn(TariffIn):
    id_station: str = Field(..., max_length=100)
    replace: bool = False


class AiTripIn(Entry):
    where: Line = Field(..., min_length=1, max_length=200)
    day: str = Field(..., pattern=DAY + "$")
    time: str = Field(..., pattern=HHMM)
    round_trip: bool = False
    title: Line | None = Field(None, max_length=120)


class AiDone(BaseModel):
    ok: bool = True
    detail: str
    trip: AiTrip | None = None


# ---------------------------------------------------------------- mise en forme
def _today(d: datetime) -> str:
    return f"{DAYS_FR[d.weekday()]} {d.day}{'er' if d.day == 1 else ''} {MOIS[d.month - 1]} {d.year}"


def _ttc(v: float) -> str:
    return f"{v:.2f}".replace(".", ",") + " € TTC"


def _stamp(svc) -> dict:
    now = datetime.now(svc.tz)
    return {"now": now.isoformat(timespec="minutes"), "today": _today(now)}


def _here(svc, ts: str | None) -> str | None:
    """L'heure d'ici : une IA lit « 18:10+00:00 » et annonce 18 h 10 (essai du 23/12/2026)."""
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(svc.tz).isoformat(timespec="seconds") if ts else None


def _origin(t: dict) -> str:
    if t.get("invited"):
        return "invitation"
    return "calendrier" if t.get("source") == "agenda" else "IA" if t.get("by_ai") else "appli"


def _is_home(svc, lat, lon) -> bool:
    home = svc.home_place()
    return bool(home and lat is not None and lon is not None and haversine_km(lat, lon, home.lat, home.lon) < 0.3)


def _km(d: float | None) -> float | None:
    return None if d is None else max(1, round(d))


def _pct(v: float | None) -> int | None:
    """Le % entier des applis ; une décimale en dirait plus long sur la distance que le kilomètre."""
    return None if v is None else chain.whole(v)


_AI_TEXT = re.compile(f"{AI_OPEN}([^{AI_OPEN}{AI_CLOSE}]*){AI_CLOSE}")


def _no_home(svc, out):
    """L'adresse de la maison ne part jamais chez le fournisseur d'une IA : « maison » suffit. Une adresse sans numéro ni
    code postal (« Grenoble ») n'en est pas une : la remplacer abîmerait les autres trajets. `out` : toute une réponse. Ce que
    l'IA a écrit elle-même (entre les marques de `from_ai`) lui revient tel quel."""
    home, masks = svc.home_place(), []
    ours = [r["address"] for r in svc.con.execute("SELECT address, lat, lon FROM place") if _is_home(svc, r["lat"], r["lon"])]
    full = [a.strip() for a in (svc.cfg["home"].get("address"), home.label if home else None, *ours) if a]
    for a in [*full, *(a.split(",")[0] for a in full)]:   # entière, puis la rue seule
        if re.search(r"\d", a) and re.search(r"[^\W\d]", a):
            masks.append(re.compile(r"[\s,]+".join(map(re.escape, re.split(r"[\s,]+", a))), re.I))

    def clean(x):
        if isinstance(x, str):
            bits = _AI_TEXT.split(x)   # un morceau sur deux est d'elle
            for m in masks:
                bits[::2] = [m.sub("maison", b) for b in bits[::2]]
            return "".join(bits).replace(AI_OPEN, "").replace(AI_CLOSE, "")
        return {k: clean(v) for k, v in x.items()} if isinstance(x, dict) else [clean(v) for v in x] if isinstance(x, list) else x
    return clean(out)


def _where(svc, t: dict) -> str | None:
    """L'adresse d'un trajet ; « maison » dès que c'est là, quelle que soit la façon de l'écrire. Sauf pour un lieu donné par
    l'IA : elle essaierait des points jusqu'à voir « maison » s'allumer. Un lieu enregistré se dit par son nom : ses
    coordonnées sont à nous, l'IA ne les choisit pas."""
    saved = weekly.find_place(svc, t.get("place") or "")
    if saved:
        return "maison" if _is_home(svc, saved["lat"], saved["lon"]) else saved["name"]
    if t.get("source") == "suppose":
        return from_ai(t.get("address"))
    if t.get("by_ai"):   # ses mots à elle : l'adresse peut venir d'un lieu enregistré, retiré depuis
        return from_ai(t.get("place"))
    lat, lon = t.get("lat"), t.get("lon")
    if lat is None and t.get("where"):
        with contextlib.suppress(Exception):   # géocodage en panne : reste la comparaison du texte
            spot = svc.place(t["where"])
            lat, lon = (spot.lat, spot.lon) if spot else (None, None)
    return "maison" if _is_home(svc, lat, lon) else t.get("address")


def _trip(svc, t: dict) -> AiTrip:
    p, origin = t.get("plan"), _origin(t)
    known = origin != "invitation"
    where = _where(svc, t) if known and not t.get("needs_place") else None
    return AiTrip(title=(t.get("title") or "Trajet") if known else INVITATION, origin=origin, depart=_here(svc, t.get("depart")),
                  time_unknown=bool(t.get("all_day")), address=where, distance_km=_km(t.get("distance_km")), round_trip=bool(t.get("round_trip")), leg=t.get("leg"),
                  nights=(t.get("stay") or {}).get("nights"), battery_needed_pct=_pct(t.get("soc_needed")),
                  battery_expected_pct=_pct(t.get("soc_before")), battery_on_arrival_pct=_pct(t.get("soc_after")),
                  after=t.get("counted") or [], verdict=getattr(p, "verdict", None), headline=getattr(p, "headline", None),
                  needs_place=bool(t.get("needs_place")))


def _driving(svc, line: str | None) -> str | None:
    """La ligne du trajet en cours. Vers une invitation reçue, elle cite son titre, écrit par un inconnu : redite sans lui."""
    with coarsely():
        now = drive.live(svc) if line else None
    if not now or not now.get("invited"):
        return now.get("line") if now else None
    return ("En route vers une invitation reçue" + (f", arrivée vers {heure(datetime.fromisoformat(now['eta']))}" if now.get("eta") else "")
            + (f" avec {now['arrive_soc']} %" if now.get("arrive_soc") is not None else ""))


def _car(svc) -> AiCar:
    from . import api_v1
    g = api_v1.glance(svc)
    c, h, w = g.car, g.charge, g.weather
    with coarsely():   # ce qui dépend des trajets : une IA en note vers des points choisis, puis lit ce qui change
        brief, advice = insights.brief(svc), limits.advice(svc) if g.limit_advice else {}
        goal = (session.current(svc) or {}).get("advice") or {} if h else {}
        v = session.speed(svc) if h else {}   # « finie » ou « coupée avant » se juge sur l'objectif : arrondi lui aussi
    charge = None
    if h:
        on = v["status"] in (None, "charging")   # sans courant, aucune heure d'arrivée à annoncer
        at = _here(svc, goal.get("eta_target")) if on else None
        charge = AiCharge(station=h.station, fast=h.dc, started=_here(svc, h.started), status=v["status"], speed=v["label"],
                          target_pct=goal.get("target_soc"), target_at=at, full_at=_here(svc, goal.get("eta_full")) if on else None,
                          unplug_by=_here(svc, goal.get("unplug_by")), unplug_reason=goal.get("unplug_reason"),
                          reminder_at=at if h.remind == "target" else _here(svc, h.remind_at))   # réglé « à l'objectif », il le suit
    sky = ", ".join(x for x in (f"{w.temp:.0f} °C".replace("-", "\u2212") if w.temp is not None else None, w.label, w.trend)
                    if x) if w else None
    return AiCar(id=svc.car_id, name=svc.garage.name(svc), battery_pct=c.soc, range_km=c.range_km, plugged=c.plugged,
                 charging=c.charging, charge=charge, place=c.place, reading_age_min=c.age_min, mileage_km=c.mileage_km,
                 limit_pct=g.limit_pct, limit_advised_pct=advice.get("pct"), limit_advised_why=advice.get("why"),
                 summary=" ".join(x for x in (brief.get("title"), brief.get("detail")) if x) or None, climate=c.hvac_label, weather=sky or None,
                 driving=_driving(svc, g.drive.line if g.drive else None), problem=g.health.text if g.health else None)


def _station(s, near: bool) -> AiStation:
    """`near` : mesurée depuis un lieu qu'on ne donne pas, donc au kilomètre."""
    return AiStation(id_station=s.id_station, name=s.name, address=s.address, operator=s.operator,
                     distance_km=_km(s.distance_km) if near else s.distance_km,
                     fast=s.dc, max_kw=s.max_kw, plugs=[f"{p.text} : {p.label}" for p in s.plugs], eur_kwh_ttc=s.eur_kwh,
                     eur_ttc=s.eur, minutes=s.minutes, reliability=s.reliability, reliability_label=s.reliability_label,
                     reasons=s.reasons, open=s.open, hours=s.hours, favorite=s.favorite_rank)


def _stop(s: dict) -> AiStop:
    return AiStop(name=s.get("name") or s["id_station"], address=s.get("address"), at_km=_km(s.get("along_km")),
                  detour_min=s.get("detour_min"), battery_on_arrival_pct=s.get("soc_arrival"), minutes=s.get("minutes"),
                  max_kw=s.get("announced_kw"), eur_ttc=s.get("eur"), reliability=(s.get("reliability") or {}).get("label"))


def _place_and_day(svc, where: str, day: str, at: str) -> dict:
    """Le lieu et l'heure, vérifiés comme pour un trajet noté dans l'appli (déjà passé, trop loin, introuvable)."""
    home = svc.home_place() if norm(where) in HOME_WORDS else None   # « Maison » est aussi un nom de lieu ailleurs en France
    try:
        if home:
            return weekly._trip_fields(svc, "maison", day, "matin", at, None, "maison", home.lat, home.lon)
        return weekly._trip_fields(svc, where, day, "matin", at, None, None, None, None)
    except weekly.BadTrip as e:
        raise HTTPException(422, str(e)) from e
    except ValueError as e:
        raise HTTPException(404, str(e)) from e


def _leaves_from(svc, mine: dict, trips: list[dict]) -> str:
    """En mots, jamais en coordonnées."""
    origin = mine.get("origin")
    before = next((t for t in trips if t is not mine and t.get("where") == origin), None) if origin not in (None, "maison") else None
    if before:
        return _where(svc, before) or before["title"]
    spot = svc.car_place()
    return "maison" if origin == "maison" or (spot and _is_home(svc, spot.lat, spot.lon)) else "là où est la voiture"


def _conflicts(svc, mine: dict, trips: list[dict]) -> list[str]:
    """Les trajets dont la route chevauche celle-ci. Le temps passé sur place n'est pas connu : seule la route compte."""
    def road(t):
        start, p = datetime.fromisoformat(t["depart"]), t.get("plan")
        return start, start + timedelta(minutes=max(1, (p.duration_min or 0) * (2 if t.get("round_trip") else 1) if p else 1))
    a, b = road(mine)
    out = []
    for t in trips:
        if t is mine or t.get("invited"):
            continue
        start, end = road(t)
        if start < b and a < end:
            at = start.astimezone(svc.tz)
            out.append(f"{t['title']}, départ {_today(at)}" + (f" à {heure(at)}" if not t.get("all_day") else ""))
    return out


def what_if(svc, where: str, day: str, at: str, round_trip: bool) -> AiWhatIf:
    """« Je peux aller à Valmont samedi ? » : le trajet supposé, mis à sa place parmi ceux qui sont déjà prévus."""
    f = _place_and_day(svc, where, day, at)
    now, dep = datetime.now(svc.tz), datetime.fromisoformat(f["depart_ts"])
    end = dep + timedelta(days=chain.PROJECT_DAYS)
    saved = weekly.find_place(svc, f["place"])
    mine = {"source": "suppose", "id": "suppose", "title": f["title"] if saved else from_ai(f["title"]), "where": f"{f['lat']},{f['lon']}", "place": f["place"],
            "address": f["address"], "depart": f["depart_ts"], "round_trip": round_trip, "arrive_by": False}
    with coarsely():
        trips = [*svc.upcoming_trip_list((end - now).total_seconds() / 3600, with_plan=False), mine]
        chain.plan_all(svc, trips, now)
    p = mine.get("plan")
    if p is None:
        raise HTTPException(502, "ce trajet n'a pas pu être calculé (service d'itinéraire ou de météo injoignable) : réessaie")
    later = sorted((t for t in trips if t is not mine and datetime.fromisoformat(t["depart"]) > dep), key=lambda t: t["depart"])
    return AiWhatIf(**_stamp(svc), trip=_trip(svc, mine), minutes=p.duration_min, energy_kwh=round(p.energy.energy_kwh, 1),
                    temperature_c=round(p.temp_c, 1) if p.temp_c is not None else None, stops=[_stop(s) for s in p.stops[:2]],
                    advice=list(p.advice), leaves_from=_leaves_from(svc, mine, trips), conflicts=_conflicts(svc, mine, trips), then=[_trip(svc, t) for t in later[:4]])


class Pace:
    """Tant d'appels par minute et par clé."""

    def __init__(self):
        self.seen: dict[tuple, list[float]] = {}

    def take(self, who: tuple, most: int) -> None:
        now = time.monotonic()
        recent = [t for t in self.seen.get(who, []) if now - t < 60]
        if len(recent) >= most:
            self.seen[who] = recent
            raise HTTPException(429, "trop de demandes en une minute : attends un peu avant de recommencer")
        self.seen[who] = [*recent, now]


def router(svc, auth) -> APIRouter:
    pace = Pace()

    async def paced(request: Request):
        who = getattr(request.state, "principal", None)
        pace.take((who, "tout"), PER_MINUTE)
        if request.method != "GET":
            pace.take((who, "notes"), WRITES_PER_MINUTE)

    class Masked(JSONResponse):
        """Toute réponse passe par ici, celles des routes ajoutées demain comprises."""

        def render(self, content) -> bytes:
            return super().render(_no_home(svc, content))

    r = APIRouter(prefix=PREFIX, default_response_class=Masked, dependencies=[Depends(auth), Depends(paced)], tags=["assistant"])

    @r.get("/cars", response_model=AiCars, summary="Chaque voiture : batterie, charge en cours, lieu en mots, phrase du jour")
    async def cars():
        from .garage import using
        out = []
        for one in svc.garage.cars.values():
            with using(one):
                out.append(_car(one))
        m = money.view()
        return AiCars(**_stamp(svc), cars=out, prices_shown="HT" if m["ht"] else "TTC", vat_rate=m["vat_rate"])

    @r.get("/trips", response_model=AiTrips, summary="Les trajets à venir, avec la batterie prévue pour chacun")
    async def trips():
        with coarsely():
            f = (insights.brief(svc) or {}).get("forecast") or {}
            found = svc.upcoming_trip_list(hours=weekly.HORIZON_DAYS * 24)
        cb = f.get("charge_by") or {}
        return AiTrips(**_stamp(svc), trips=[_trip(svc, t) for t in found],
                       usual_pct_per_day=(f.get("rate") or {}).get("pct_day"), low_at=_here(svc, cb.get("t")), low_pct=f.get("floor"),
                       charge_advised_at=_here(svc, cb.get("advise")))

    @r.get("/trips/what-if", response_model=AiWhatIf, summary="Un trajet supposé, sans le noter : batterie, arrêt, effet sur la suite")
    async def suppose(where: str = Query(..., min_length=1, max_length=200), day: str = Query(..., pattern=DAY + "$"),
                      time: str = Query(..., pattern=HHMM), round_trip: bool = False):
        return what_if(svc, where, day, time, round_trip)

    @r.get("/stations", response_model=AiStations, summary="Les bornes autour d'un lieu, classées pour cette voiture")
    async def stations(near: str = Query("voiture", min_length=1, max_length=200), radius_km: float = Query(15, gt=0, le=50),
                       kind: str = Query("auto", pattern="^(auto|dc|ac)$"), min_kw: float = Query(3, ge=0, le=1000),
                       free: bool = False, max_eur_kwh_ttc: float | None = Query(None, gt=0, le=5),
                       sort: str = Query("mieux", pattern="^(mieux|proche|prix)$"), limit: int = Query(8, ge=1, le=20)):
        from . import api_v1
        named, q = weekly.find_place(svc, near), norm(near)
        # la voiture et la maison se demandent par leur nom. Une adresse, elle, est cherchée sans jamais dire que c'est la nôtre :
        # l'IA essaierait les numéros de la rue (28/12/2026)
        spot = None if named else (svc.place("voiture") if not q or q in CAR_WORDS else svc.home_place() if q in HOME_WORDS else None)
        ours = None if not spot else "la voiture" if spot == svc.car_place() else "la maison"
        if not named and not spot and q and q not in CAR_WORDS | HOME_WORDS:
            spot = Place(*point) if (point := svc.geocode_fn(near)) else None
        if not named and not spot:
            raise HTTPException(404, f"lieu introuvable : {near}")
        at = (named["lat"], named["lon"]) if named else (spot.lat, spot.lon)
        around, private = named["name"] if named else ours or from_ai(spot.label), bool(named or ours)
        if private:
            at = coarse(*at)
        if free:
            with contextlib.suppress(Exception):   # data.gouv.fr en panne : l'état d'avant, avec son âge
                await favorites.refresh_if_stale_async(svc, always=True)
        found = svc.nearby(at, radius_km, None, 80, kind, min_kw, limit, free=free, max_eur_kwh=max_eur_kwh_ttc, sort=sort)
        ranks, now = favorites.ranks(svc.con), datetime.now(timezone.utc)
        age = favorites.dyn_age_min(svc.con, now)
        return AiStations(now=_stamp(svc)["now"], around=around, state_age_min=None if age is None else round(age, 1), stations=[
            _station(api_v1.station(x, ranks, favorites.groups(favorites.points(svc.con, x["id_station"], now))), private) for x in found])

    @r.get("/stations/favorites", response_model=AiStations, summary="Les bornes favorites proches de la voiture, avec leur état")
    async def mine():
        from . import api_v1
        with contextlib.suppress(Exception):
            await favorites.refresh_if_stale_async(svc)
        spot = svc.place("voiture")
        f = favorites.items(svc, *(coarse(spot.lat, spot.lon) if spot else (None, None)))
        ranks = favorites.ranks(svc.con)
        return AiStations(now=_stamp(svc)["now"], around="la voiture", state_age_min=f.get("dyn_age_min"), stations=[
            _station(api_v1.station(x, ranks, x.get("groups")), True) for x in f.get("items") or [] if x.get("lat") is not None])

    @r.get("/month", response_model=AiMonth, summary="Le bilan d'un mois : coût, conso, recharges")
    async def month(m: str | None = Query(None, pattern=MONTH)):
        from . import api_v1
        b = api_v1.month(svc, m or datetime.now(svc.tz).strftime("%Y-%m"))
        return AiMonth(month=b.month, eur_ttc=b.eur, eur_kwh_ttc=b.eur_kwh, kwh=b.kwh, km=b.km, kwh_100=b.kwh_100,
                       unpriced=b.unpriced, good=b.good,
                       to_improve=[x.what + (f" ({_ttc(x.eur)})" if x.eur else "") for x in b.bad],
                       charges=[AiPastCharge(start=_here(svc, c.start), end=_here(svc, c.end), station=c.station, id_station=c.id_station, kind=c.kind,
                                             from_pct=c.soc_start, to_pct=c.soc_end, kwh=c.kwh, minutes=c.minutes,
                                             eur_ttc=c.eur, paid=c.paid) for c in b.charges])

    @r.post("/charges/paid", response_model=AiDone, summary="Noter le prix payé d'une recharge")
    async def paid(b: AiPaidIn):
        row = svc.con.execute("SELECT start_ts, paid_eur FROM charge_history WHERE datetime(start_ts)=datetime(?)", (b.start,)).fetchone()
        if not row:
            raise HTTPException(404, "recharge inconnue : prends son `start` dans le bilan du mois")
        if row["paid_eur"] is not None and not b.replace:
            raise HTTPException(409, f"un prix payé est déjà noté pour cette recharge : {_ttc(row['paid_eur'])}. Pour le "
                                     "remplacer, redemande avec `replace` (outil MCP : `remplacer`), après accord de la personne")
        svc.annotate_charge(row["start_ts"], paid_eur=b.eur_ttc)
        log.info("prix payé noté par une IA")
        when = datetime.fromisoformat(_here(svc, row["start_ts"]))
        return AiDone(detail=f"{_ttc(b.eur_ttc)} notés pour la recharge du {_today(when)} à {heure(when)}")

    @r.post("/tariffs", response_model=AiDone, summary="Noter le tarif d'une borne, prioritaire sur les autres sources")
    async def tariff(b: AiTariffIn):
        if b.eur_kwh is None and b.eur_min is None:
            raise HTTPException(422, "indique au moins un prix au kWh ou à la minute")
        st = svc.con.execute("SELECT name FROM station WHERE id_station=?", (b.id_station,)).fetchone()
        if not st:
            raise HTTPException(404, "borne inconnue : prends son `id_station` dans une recherche de bornes")
        old = svc.con.execute("SELECT rule FROM my_tariff WHERE id_station=?", (b.id_station,)).fetchone()
        if old and not b.replace:
            f = json.loads(old["rule"]).get("form") or {}
            said = " et ".join(x for x in (f"{_ttc(f['eur_kwh'])} par kWh" if f.get("eur_kwh") is not None else None,
                                           f"{_ttc(f['eur_min'])} par minute" if f.get("eur_min") is not None else None) if x)
            raise HTTPException(409, f"un tarif est déjà noté pour cette borne{' : ' + said if said else ''}. Pour le remplacer, "
                                     "redemande avec `replace` (outil MCP : `remplacer`), après accord de la personne")
        form = TariffIn(**b.model_dump(exclude={"id_station", "replace"}))
        form.note = form.note or "noté par une IA"
        svc.save_my_tariff(b.id_station, tariff_rule(form))
        log.info("tarif noté par une IA")
        return AiDone(detail=f"Tarif noté pour {st['name'] or b.id_station} ; il se change ou se retire dans Plus, Mes tarifs")

    @r.post("/trips", response_model=AiDone, summary="Noter un trajet à venir")
    async def trip(b: AiTripIn):
        f = _place_and_day(svc, b.where, b.day, b.time)
        if svc.con.execute("SELECT 1 FROM planned_trip WHERE depart_ts=? AND abs(lat-?)<0.01 AND abs(lon-?)<0.01",
                           (f["depart_ts"], f["lat"], f["lon"])).fetchone():
            raise HTTPException(409, "ce trajet est déjà noté, au même endroit et à la même heure")
        if svc.con.execute("SELECT count(*) FROM planned_trip WHERE source=? AND datetime(depart_ts) > datetime('now')",
                           (weekly.BY_AI,)).fetchone()[0] >= MAX_TRIPS:
            raise HTTPException(429, f"{MAX_TRIPS} trajets notés par une IA sont déjà à venir : la personne en retire d'abord dans "
                                     "l'onglet Trajets de l'appli")
        row = weekly.add_trip(svc, f["place"], b.day, "matin", b.round_trip, b.title, b.time, f["address"], f["lat"], f["lon"], by_ai=True)
        log.info("trajet noté par une IA")
        hours = (datetime.fromisoformat(row["depart_ts"]) - datetime.now(svc.tz)).total_seconds() / 3600 + 1
        with coarsely():
            t = next(({**t, "source": "suppose"} for t in svc.upcoming_trip_list(hours) if t.get("pid") == row["id"]), None)
        dep, found = datetime.fromisoformat(row["depart_ts"]), _where(svc, {**row, "source": "suppose"})   # le lieu trouvé : c'est là que se voit une erreur
        title = row["title"] if weekly.find_place(svc, row["place"]) and not b.title else from_ai(row["title"])
        said = f"Trajet noté : {title}" + (f" ({found})" if found and found != title else "")
        said += f", {_today(dep)} à {heure(dep)}. Il se change ou se retire dans l'onglet Trajets de l'appli."
        if comfort.auto_on(svc):
            said += " La clim ne partira pas toute seule pour lui, sauf si tu l'enregistres toi-même dans l'appli iPhone."
        return AiDone(detail=said, trip=_trip(svc, t) if t else None)

    return r
