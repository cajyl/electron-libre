"""API HTTP + carte. Les routes sont `async` pour sérialiser l'accès à SQLite avec les tâches de fond."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import (api_v1, comfort, db, devices, favorites, insights, monthly, notify, nudges, security, session, stats,
               weekly)
from .chargers import ChargeRequest, evaluate_station, price_window
from .jobs import run_jobs
from .service import Service

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"


class PlaceIn(BaseModel):
    name: str
    address: str | None = None
    lat: float | None = None
    lon: float | None = None
    aliases: list[str] = []


HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"   # « 08:00 » : rien d'autre n'entre dans une heure (ni dans la page)
DAY = r"^\d{4}-\d{2}-\d{2}"


class TripIn(BaseModel):
    where: str = Field(..., max_length=200)
    day: str = Field(..., max_length=10)  # AAAA-MM-JJ
    slot: str = "matin"
    time: str | None = Field(None, pattern=HHMM)   # l'heure exacte ; sinon celle du créneau
    round_trip: bool = False
    title: str | None = Field(None, max_length=120)
    # un lieu déjà choisi sur la carte ou dans une liste : `where` est alors son nom, rien n'est géocodé
    address: str | None = Field(None, max_length=200)
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)

    def args(self) -> tuple:
        return (self.where, self.day, self.slot, self.round_trip, self.title, self.time, self.address, self.lat, self.lon)


class TariffIn(BaseModel):
    eur_kwh: float | None = Field(None, ge=0, le=10)
    eur_min: float | None = Field(None, ge=0, le=10)
    time_from: str | None = Field(None, pattern=HHMM)   # le prix à la minute ne s'applique qu'entre time_from et time_to
    time_to: str | None = Field(None, pattern=HHMM)
    idle_eur_min: float | None = Field(None, ge=0, le=10)
    idle_from: str | None = Field(None, pattern=HHMM)
    idle_to: str | None = Field(None, pattern=HHMM)
    session_eur: float | None = Field(None, ge=0, le=100)
    note: str | None = Field(None, max_length=300)


def tariff_rule(t: TariffIn) -> dict:
    base = {"eur_kwh": t.eur_kwh}
    rule: dict = {"label": "mon tarif", "note": t.note or "saisi depuis la carte"}
    if t.eur_min and t.time_from and t.time_to:
        rule["windows"] = [{"from": t.time_from, "to": t.time_to, "eur_min": t.eur_min}]
    elif t.eur_min:
        base["eur_min"] = t.eur_min
    if t.idle_eur_min:
        idle = {"eur_min": t.idle_eur_min}
        if t.idle_from and t.idle_to:
            idle.update({"from": t.idle_from, "to": t.idle_to})
        rule["idle"] = [idle]
    if t.session_eur:
        rule["session_eur"] = t.session_eur
    rule["ac"] = dict(base)
    rule["dc"] = dict(base)
    rule["form"] = t.model_dump()
    return rule


class AnnotateIn(BaseModel):
    start_ts: str
    id_station: str | None = None
    clear_station: bool = False
    paid_eur: float | None = None
    note: str | None = None


class ParkingSettingsIn(BaseModel):
    lead_days: int | None = Field(None, ge=0, le=60)
    hour: str | None = Field(None, pattern=HHMM)
    daily: bool | None = None


class ParkingIn(BaseModel):
    end: str | None = Field(None, pattern=DAY, max_length=40)
    zone: str | None = Field(None, max_length=80)
    price_eur: float | None = None


class AgendaPlaceIn(BaseModel):
    uid: str
    where: str | None = Field(None, max_length=200)     # une adresse, ou « lat,lon » d'un lieu choisi
    address: str | None = Field(None, max_length=200)   # ce qu'on affiche quand `where` est un point
    ignore: bool = False


class FavoriteIn(BaseModel):
    id_station: str
    rank: int = Field(1, ge=1, le=6)


class PrefsIn(BaseModel):
    nickname: str | None = None
    paint: str | None = None
    visual: str | None = None
    owned_since: str | None = None
    owned_km: float | None = None


class CheckinIn(BaseModel):
    id_station: str
    status: str  # ok | ko | degrade | absent
    observed_kw: float | None = None
    price_seen: str | None = None
    note: str | None = None
    id_pdc: str | None = None  # une seule prise de la station


APP_ROUTES = ("/api/planned", "/api/places", "/api/agenda/place", "/api/my-tariff", "/api/parking", "/api/prefs",
              "/api/vehicle/info", "/api/charges/annotate", "/api/favorites", "/api/checkins", "/api/reminders",
              "/api/session/")


def create_app(svc: Service, with_jobs: bool = True) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(run_jobs(svc)) if with_jobs else None
        yield
        if task:
            task.cancel()

    a = svc.cfg["api"]
    # /docs et /redoc chargent leur code depuis un CDN : coupés, sauf api.docs: true
    # /openapi.json aussi, sans api.docs : un serveur exposé ne se reconnaît pas d'une requête (16/12/2026)
    app = FastAPI(title="Électron libre", lifespan=lifespan, docs_url="/docs" if a.get("docs") else None,
                  redoc_url=None, openapi_url="/openapi.json" if a.get("docs") else None)
    configured_public = a.get("public_url") if not a.get("_public_url_auto") else None   # écrite par l'utilisateur
    if not a.get("public_url") and db.get_meta(svc.con, "public_url:auto"):
        # l'adresse https apprise du navigateur principal (voir api_v1.learn_origin)
        a["public_url"], a["_public_url_auto"] = db.get_meta(svc.con, "public_url:auto"), True
    a["_app_links"] = notify.app_links(svc.con)   # les boutons des notifications ouvrent-ils l'appli de l'iPhone ?
    app.add_middleware(security.BodyLimit)
    local_ok = bool(a.get("local_without_key"))
    local_names = security.LOCAL_NAMES | {str(x).lower() for x in (a.get("local_names") or [])}
    # « local_peers » ne sert qu'aux tests (le client de test de Starlette s'appelle « testclient »)
    local_peers = security.LOOPBACK | {str(x).lower() for x in (a.get("local_peers") or [])}
    # fermé par défaut : sans clé configurée, une clé est créée (data/api_token), sauf si l'on a choisi le mode
    # « cette machine sans clé » (poste de développement), où rien d'autre que la machine elle-même ne répond
    # une clé configurée passe toujours par le contrôle de longueur
    token = security.ensure_api_token(svc.cfg) if (a.get("token") or not local_ok) else None
    if not token:
        log.warning("pas de clé principale : l'API ne répond qu'à cette machine (api.local_without_key)")
    failures = security.FailedAuth()
    n = svc.cfg["notify"]
    if n.get("topic") and not n.get("token") and len(n["topic"]) < 20:
        log.warning("sujet ntfy de %d caractères sans jeton : n'importe qui peut le deviner et lire tes alertes ; "
                    "prends un nom long et imprévisible, ou ton propre ntfy avec un jeton", len(n["topic"]))

    master_seen: list[bool] = []   # la clé principale a-t-elle servi depuis le démarrage ?

    async def auth(request: Request):
        # async : dans la boucle principale, comme les routes. En fil à part (fonction simple), la vérification
        # touchait la connexion SQLite en même temps qu'elles : « bad parameter or other API misuse » quand l'iPhone
        # envoie plusieurs requêtes à la fois (10/12/2026)
        src = failures.source(request)
        got = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not got and request.method in ("GET", "HEAD"):
            # la clé dans l'adresse : seulement pour lire (photos de la voiture dans une balise <img>, premier
            # lancement de l'appli web) ; jamais pour une commande
            got = request.query_params.get("token") or ""
        # un appareil relié par QR code : sa propre clé, valable même sans clé principale (8/12/2026) ; il ne peut ni
        # relier un autre appareil ni en retirer (sinon une clé volée se fabriquerait une remplaçante)
        if got.startswith("el_"):
            row = devices.lookup(svc.con, got)
            if row:
                request.state.principal = f"device:{row['id']}"
                request.state.owner = row["role"] == "owner"   # le navigateur principal relie et retire les autres
                return
        if token and got and hmac.compare_digest(got.encode(), token.encode()):
            request.state.principal = "master"
            if not master_seen:
                # la clé principale a servi : le serveur n'est plus vierge, l'accueil se ferme (16/12/2026)
                master_seen.append(True)
                devices.close_welcome(svc.con)
            return
        # bouton de notification : signature propre à ce chemin, ces paramètres et cette méthode, à usage unique
        if token and notify.check_signed(token, request.url.path, list(request.query_params.multi_items()),
                                         method=request.method, con=svc.con):
            request.state.principal = "signed"
            return
        if not token and not got and security.is_local_request(request, local_names, local_peers):
            request.state.principal = "local"
            return
        # une bonne clé est passée plus haut ; seuls les essais ratés comptent, et une source qui en accumule attend
        if failures.blocked(src):
            raise HTTPException(429, "trop d'essais de clé ratés : réessaie dans quelques minutes")
        if got or "sig" in request.query_params:
            failures.failed(src)
        raise HTTPException(401, "clé requise" if not got else "clé refusée")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for k, v in security.SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        if request.url.path.startswith(("/docs", "/redoc")):
            response.headers["Content-Security-Policy"] = security.CSP_DOCS
        return response

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    app.include_router(api_v1.router(svc, auth))  # contrat des applis : voir chargeplan/api_v1.py

    # ---- accueil d'un serveur neuf (9/12/2026) : le premier navigateur en devient le propriétaire, sans clé à
    # recopier ; seulement tant que personne ne l'a fait, dans les minutes qui suivent le démarrage, et depuis le
    # réseau de la maison ou le tailnet (voir security.is_private_request et SECURITY.md)
    started = time.monotonic()
    welcome_s = float(a.get("welcome_minutes", security.WELCOME_MINUTES)) * 60   # 0 : pas d'accueil
    # seulement l'adresse écrite dans config.yaml : une adresse apprise du navigateur ne devient jamais un nom de
    # confiance pour l'accueil (revue automatique du 16/12/2026)
    public_host = urlsplit(str(configured_public or "")).hostname
    trusted_names = local_names | ({public_host.lower()} if public_host else set())

    def welcome_state(request: Request) -> tuple[str | None, int]:
        """(raison du refus ou None, secondes restantes)."""
        if devices.welcome_used(svc.con):
            return "owner", 0
        left = int(welcome_s - (time.monotonic() - started))
        if left <= 0:
            return "late", 0
        if not security.is_private_request(request, local_peers, trusted_names):
            return "network", 0
        return None, left

    @app.get("/api/v1/welcome", tags=["v1"], response_model=api_v1.WelcomeOut,
             summary="Ce serveur est-il neuf ? (le premier navigateur peut en devenir le propriétaire)")
    async def welcome_get(request: Request):
        why, left = welcome_state(request)
        return api_v1.WelcomeOut(open=why is None, reason=why, seconds_left=left,
                                 minutes=int(welcome_s // 60))

    @app.post("/api/v1/welcome", tags=["v1"], response_model=api_v1.ClaimOut,
              summary="Devenir le propriétaire d'un serveur neuf : la clé de ce navigateur, rendue une seule fois")
    async def welcome_post(body: api_v1.WelcomeIn, request: Request):
        why, _ = welcome_state(request)
        if why:
            raise HTTPException(403, api_v1.WELCOME_REFUSED[why].format(m=int(welcome_s // 60)))
        key = devices.claim_owner(svc.con, body.name)
        if not key:
            raise HTTPException(409, api_v1.WELCOME_REFUSED["owner"])
        api_v1.learn_origin(svc, request, body.origin)
        name = (body.name or "Navigateur")[:60]
        log.warning("accueil : %s est maintenant le propriétaire de ce serveur", name)
        await asyncio.to_thread(notify.send, svc.cfg["notify"], "Ton serveur a un propriétaire",
                                f"{name} vient d'en prendre la main. Pas toi ? Retire-le dans Plus, Appareils.",
                                4, ["key"])
        return api_v1.ClaimOut(key=key)

    @app.post("/api/v1/pairing/claim", tags=["v1"], response_model=api_v1.ClaimOut,
              summary="Échanger un code d'appairage (QR code) contre la clé de cet appareil ; sans clé, le code suffit")
    async def pairing_claim(body: api_v1.ClaimIn):
        key = devices.claim(svc.con, body.code, body.name)
        if not key:
            raise HTTPException(403, "code d'appairage faux, périmé ou déjà utilisé : affiche un nouveau QR code")
        log.info("appareil relié : %s", (body.name or "Appareil")[:60])
        return api_v1.ClaimOut(key=key)

    @app.middleware("http")
    async def revalidate_static(request: Request, call_next):
        # l'appli change souvent : le navigateur revalide (ETag) au lieu de garder une vieille version
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "app" / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.webmanifest")
    async def manifest():
        return FileResponse(STATIC / "app" / "manifest.webmanifest", media_type="application/manifest+json")

    # anciennes adresses (liens des notifications déjà envoyées) : vers les onglets de l'appli
    def _to(tab: str, request: Request):
        q = request.url.query
        return RedirectResponse(f"/{'?' + q if q else ''}#/{tab}", status_code=307)

    @app.get("/semaine")
    async def semaine_page(request: Request):
        return _to("trajets", request)

    @app.get("/bilan")
    async def bilan_page(request: Request):
        return _to("bilan", request)

    @app.get("/carte")
    async def carte_page(request: Request):
        return _to("bornes", request)

    @app.get("/api/home", dependencies=[Depends(auth)])
    async def home():
        return svc.home_summary()

    @app.get("/api/brief", dependencies=[Depends(auth)])
    async def brief():
        return insights.brief(svc)

    @app.get("/api/session/curve", dependencies=[Depends(auth)])
    async def session_curve():
        c = insights.charge_curve(svc)
        if c is None:
            raise HTTPException(404, "pas de charge en cours")
        return c

    @app.get("/api/favorites", dependencies=[Depends(auth)])
    async def favorites_list(lat: float | None = None, lon: float | None = None,
                             radius_km: float = Query(favorites.RADIUS_KM, gt=0, le=200)):
        return favorites.items(svc, lat, lon, radius_km)

    @app.post("/api/favorites/refresh", dependencies=[Depends(auth)])
    async def favorites_refresh(lat: float | None = None, lon: float | None = None):
        done = await favorites.refresh_if_stale_async(svc)
        return {"refreshed": done, **favorites.items(svc, lat, lon)}

    @app.post("/api/favorites", dependencies=[Depends(auth)])
    async def favorites_set(f: FavoriteIn):
        try:
            return favorites.set_rank(svc.con, f.id_station, f.rank)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e

    @app.delete("/api/favorites/{id_station}", dependencies=[Depends(auth)])
    async def favorites_del(id_station: str):
        return favorites.set_rank(svc.con, id_station, None)

    @app.get("/api/parking", dependencies=[Depends(auth)])
    async def parking():
        return svc.parking()

    @app.post("/api/parking", dependencies=[Depends(auth)])
    async def parking_set(p: ParkingIn):
        if p.end:
            try:
                datetime.fromisoformat(p.end)
            except ValueError as e:
                raise HTTPException(400, "date invalide") from e
        return svc.set_parking(p.end, p.zone, p.price_eur)

    # rappel du renouvellement (20/12/2026) : « pas payé, rappelle-moi dans X jours », pause, reprise ; paramètres
    # dans l'adresse, pour que le bouton signé de la notification puisse les porter
    @app.post("/api/parking/snooze", dependencies=[Depends(auth)])
    async def parking_snooze(days: int | None = Query(None, ge=1, le=62),
                             until: str | None = Query(None, pattern=DAY, max_length=10)):
        try:
            return svc.snooze_parking(days, until)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/parking/pause", dependencies=[Depends(auth)])
    async def parking_pause():
        return svc.pause_parking(True)

    @app.post("/api/parking/resume", dependencies=[Depends(auth)])
    async def parking_resume():
        return svc.pause_parking(False)

    @app.post("/api/parking/settings", dependencies=[Depends(auth)])
    async def parking_settings(p: ParkingSettingsIn):
        try:
            return svc.set_parking_settings(p.lead_days, p.hour, p.daily)
        except (ValueError, TypeError) as e:
            raise HTTPException(400, "réglage invalide") from e

    @app.post("/api/agenda/place", dependencies=[Depends(auth)])
    async def agenda_place(a: AgendaPlaceIn):
        try:
            return svc.set_agenda_override(a.uid, a.where, a.ignore, a.address)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/weather", dependencies=[Depends(auth)])
    async def weather():
        return svc.weather() or {}

    @app.post("/api/charges/annotate", dependencies=[Depends(auth)])
    async def charges_annotate(a: AnnotateIn):
        try:
            return svc.annotate_charge(a.start_ts, a.id_station, a.paid_eur, a.note, a.clear_station)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/vehicle/info", dependencies=[Depends(auth)])
    async def vehicle_info():
        return svc.vehicle_info() or {}

    @app.post("/api/vehicle/info/refresh", dependencies=[Depends(auth)])
    async def vehicle_info_refresh():
        if svc.cooldown.wait("fiche", seconds=600):
            raise HTTPException(429, "fiche déjà relue il y a moins de 10 min")
        try:
            return await svc.refresh_vehicle_details()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"fiche du véhicule indisponible : {e}") from e

    @app.get("/api/vehicle/image/{view}", dependencies=[Depends(auth)])
    async def vehicle_image(view: str):
        if view not in ("droite", "gauche", "avant", "dessus", "trois_quarts"):
            raise HTTPException(404, "vue inconnue")
        f = svc.cfg.data_dir / "voiture" / f"{view}.png"
        if not f.exists():
            raise HTTPException(404, "photo pas encore récupérée")
        return FileResponse(f, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/notifications", dependencies=[Depends(auth)])
    async def notif_list():
        from . import notify
        on = insights.notif_prefs(svc.con)
        return [{"kind": k, "title": t, "help": h, "on": on[k]} for k, (t, h, _) in notify.KINDS.items()]

    @app.post("/api/notifications", dependencies=[Depends(auth)])
    async def notif_set(changes: dict[str, bool]):
        try:
            return insights.set_notif_prefs(svc.con, changes)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/session/milestones", dependencies=[Depends(auth)])
    async def session_milestones():
        return insights.milestones(svc) or {}

    @app.get("/api/prefs", dependencies=[Depends(auth)])
    async def get_prefs():
        return insights.get_prefs(svc.con)

    @app.post("/api/prefs", dependencies=[Depends(auth)])
    async def set_prefs(p: PrefsIn):
        try:
            return insights.set_prefs(svc.con, p.nickname, p.paint, p.visual, p.owned_since, p.owned_km)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/vehicle/limit", dependencies=[Depends(auth)])
    async def get_limit():
        prov = svc.provider()
        if not getattr(prov, "supports_limit", False):
            raise HTTPException(400, "non disponible")
        known = db.get_meta(svc.con, "vehicle:limit")
        if known and svc.cooldown.wait("limite:lue", seconds=60):
            return {"limit": float(known)}  # relue il y a moins d'une minute : pas un appel de plus à Renault
        try:
            t = await prov.get_limit()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"la voiture ne répond pas : {e}") from e
        if t:
            db.set_meta(svc.con, "vehicle:limit", str(t))
        return {"limit": t}

    @app.post("/api/charges/import", dependencies=[Depends(auth)])
    async def charges_import():
        if svc.cooldown.wait("historique", seconds=600):
            raise HTTPException(429, "historique déjà importé il y a moins de 10 min")
        try:
            return {"imported": await svc.import_charge_history()}
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"historique indisponible : {e}") from e

    @app.get("/api/charges/history", dependencies=[Depends(auth)])
    async def charges_history(days: int = 180):
        return svc.charge_history(days)

    @app.get("/rappel")
    async def rappel_page():
        return FileResponse(STATIC / "rappel.html")

    # ---- rappels : plus tard, pas ce soir, rappel de débranchement --------------------
    def _iso_or_422(v: str) -> datetime:
        try:
            return datetime.fromisoformat(v)
        except ValueError as e:
            raise HTTPException(422, "date attendue au format ISO (2026-12-16T08:10)") from e

    def _when(minutes: float | None, until: str | None):
        if until:
            w = _iso_or_422(until)
            return None, (w if w.tzinfo else w.replace(tzinfo=svc.tz))
        return minutes or 60, None

    @app.get("/api/reminders", dependencies=[Depends(auth)])
    async def reminder_context(key: str):
        try:
            return nudges.context(svc, key)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/reminders/snooze", dependencies=[Depends(auth)])
    async def reminder_snooze(key: str, minutes: float | None = None, until: str | None = None):
        m, u = _when(minutes, until)
        try:
            due = nudges.snooze(svc, key, m, u)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        return {"at": due.astimezone(svc.tz).isoformat(timespec="minutes")}

    @app.post("/api/reminders/off", dependencies=[Depends(auth)])
    async def reminder_off(key: str):
        nudges.turn_off(svc, key)
        return {"ok": True}

    @app.post("/api/session/remind", dependencies=[Depends(auth)])
    async def session_remind(sid: int, at: str | None = None, minutes: float | None = None,
                             until: str | None = None, off: bool = False,
                             soc: float | None = Query(None, ge=1, le=100)):
        m, u = _when(minutes, until) if (minutes or until) else (None, None)
        try:
            return nudges.remind_unplug(svc, sid, at=at, minutes=m, until=u, off=off, soc=soc)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/bilan", dependencies=[Depends(auth)])
    async def bilan(m: str | None = Query(None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")):
        now = datetime.now(svc.tz)
        y, mo = (map(int, m.split("-")) if m else (now.year, now.month))
        return monthly.report(svc, y, mo)

    @app.get("/api/stats", dependencies=[Depends(auth)])
    async def conso():
        stats.extract_drives(svc.con, svc.profile.usable_kwh, svc.temp_fn)
        return {"totals": stats.totals(svc.con), "by_temperature": stats.by_temperature(svc.con),
                "by_road": stats.by_road(svc.con), "calibration": stats.calibration_dict(svc.apply_calibration())}

    @app.get("/api/comfort", dependencies=[Depends(auth)])
    async def comfort_list():
        now = datetime.now(svc.tz)
        return {"available": bool(getattr(svc.provider(), "supports_hvac", False) or svc.cfg["comfort"]["dry_run"]),
                "enabled": svc.cfg["comfort"]["enabled"],
                "departures": [{**d, "depart": d["depart"].isoformat(timespec="minutes")}
                               for d in comfort.departures(svc, now)],
                "actions": comfort.upcoming(svc)}

    @app.post("/api/departure", dependencies=[Depends(auth)])
    async def departure(at: str, title: str | None = None):
        try:
            when = comfort.next_occurrence(svc, at) if len(at) <= 5 else datetime.fromisoformat(at)
        except ValueError as e:
            raise HTTPException(422, "heure attendue sous la forme 08:10 ou une date ISO") from e
        if when.tzinfo is None:
            when = when.replace(tzinfo=svc.tz)
        return comfort.add_departure(svc, when, title)

    @app.delete("/api/departure/{did}", dependencies=[Depends(auth)])
    async def del_departure(did: int):
        svc.con.execute("DELETE FROM departure WHERE id=?", (did,))
        svc.con.execute("UPDATE scheduled_action SET status='skipped' WHERE key LIKE ? AND status='pending'",
                        (f"hvac:dep{did}:%",))
        svc.con.commit()
        return {"ok": True}

    @app.post("/api/comfort/skip", dependencies=[Depends(auth)])
    async def comfort_skip(key: str):
        comfort.skip(svc, key)
        return {"ok": True}

    @app.post("/api/comfort/start", dependencies=[Depends(auth)])
    async def comfort_start(key: str | None = None, temperature: float | None = Query(None, ge=16, le=26)):
        if svc.cooldown.wait("clim:start"):
            raise HTTPException(429, "déjà demandé à l'instant")
        try:
            return {"status": await comfort.start_now(svc, key, temperature)}
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, str(e)) from e

    @app.post("/api/comfort/stop", dependencies=[Depends(auth)])
    async def comfort_stop():
        if svc.cooldown.wait("clim:stop"):
            raise HTTPException(429, "déjà demandé à l'instant")
        prov = svc.provider()
        if not getattr(prov, "supports_hvac", False):
            raise HTTPException(400, "non disponible")
        try:
            await prov.hvac_stop()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"la voiture refuse l'arrêt à distance : {e}") from e
        comfort.note_command(svc, "stop")
        return {"ok": True}

    @app.get("/api/my-tariffs", dependencies=[Depends(auth)])
    async def my_tariffs():
        """Les tarifs relevés à la main (onglet Plus, « Mes tarifs »), avec le nom de la borne."""
        import json
        rows = svc.con.execute("SELECT t.id_station, t.rule, t.updated_ts, s.name, s.address FROM my_tariff t "
                               "LEFT JOIN station s ON s.id_station=t.id_station ORDER BY s.name").fetchall()
        return [{"id_station": r["id_station"], "name": r["name"] or r["id_station"], "address": r["address"],
                 "form": json.loads(r["rule"]).get("form"), "updated_ts": r["updated_ts"]} for r in rows]

    @app.get("/api/my-tariff/{id_station}", dependencies=[Depends(auth)])
    async def get_my_tariff(id_station: str):
        import json
        r = svc.con.execute("SELECT rule FROM my_tariff WHERE id_station=?", (id_station,)).fetchone()
        return json.loads(r["rule"]).get("form") if r else None

    @app.post("/api/my-tariff/{id_station}", dependencies=[Depends(auth)])
    async def set_my_tariff(id_station: str, t: TariffIn):
        if t.eur_kwh is None and t.eur_min is None:
            raise HTTPException(422, "indique au moins un prix au kWh ou à la minute")
        svc.save_my_tariff(id_station, tariff_rule(t))
        return {"ok": True}

    @app.delete("/api/my-tariff/{id_station}", dependencies=[Depends(auth)])
    async def del_my_tariff(id_station: str):
        svc.con.execute("DELETE FROM my_tariff WHERE id_station=?", (id_station,))
        svc.con.commit()
        svc.rules = svc.load_rules()
        return {"ok": True}

    @app.get("/api/session", dependencies=[Depends(auth)])
    async def current_session():
        return session.current(svc)

    @app.post("/api/vehicle/limit", dependencies=[Depends(auth)])
    async def set_limit(soc: float = Query(..., ge=50, le=100)):
        if svc.cooldown.wait("limite"):
            raise HTTPException(429, "déjà demandé à l'instant")
        try:
            return {"limit": await svc.set_limit(soc)}
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/week", dependencies=[Depends(auth)])
    async def week():
        v = weekly.week_view(svc)
        a = svc.cfg["agenda"]
        v["calendar"] = {"id": a.get("calendar_id"), "dedicated": bool(a.get("dedicated")),
                         "connected": bool(a.get("ical_url"))}
        for t in v["trips"]:
            p = t.pop("plan", None)
            if p:
                t["verdict"], t["headline"] = p.verdict, p.headline
        return v

    @app.post("/api/week/ask", dependencies=[Depends(auth)])
    async def week_ask():
        return {"ok": weekly.ask(svc, datetime.now(svc.tz))}

    @app.post("/api/ping", dependencies=[Depends(auth)])
    async def ping_post():
        """Bouton d'essai des notifications : prouve que le téléphone joint l'API avec un bouton signé."""
        ts = datetime.now().astimezone().isoformat(timespec="seconds")
        db.set_meta(svc.con, "notify:ping", ts)
        return {"ok": True, "ts": ts}

    @app.get("/api/ping", dependencies=[Depends(auth)])
    async def ping_get():
        return {"last": db.get_meta(svc.con, "notify:ping")}

    @app.post("/api/week/none", dependencies=[Depends(auth)])
    async def week_none(mode: str = "semaine"):
        weekly.answer_none(svc, mode=mode if mode in weekly.MODES else "semaine")
        return {"ok": True}

    @app.post("/api/week/snooze", dependencies=[Depends(auth)])
    async def week_snooze(minutes: int | None = None, until: str | None = None, mode: str = "semaine"):
        if until:
            when = _iso_or_422(until)
            when = when if when.tzinfo else when.replace(tzinfo=svc.tz)
        else:
            from datetime import timedelta
            when = datetime.now(svc.tz) + timedelta(minutes=minutes or 180)
        weekly.snooze(svc, when, mode=mode if mode in weekly.MODES else "semaine")
        return {"until": when.isoformat(timespec="minutes")}

    @app.get("/api/places", dependencies=[Depends(auth)])
    async def places():
        return [dict(r) for r in svc.con.execute("SELECT * FROM place ORDER BY name")]

    @app.post("/api/places", dependencies=[Depends(auth)])
    async def add_place(p: PlaceIn):
        svc.invalidate_trips()
        try:
            return weekly.save_place(svc, p.name, p.address, p.lat, p.lon, p.aliases)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e

    @app.delete("/api/places/{name}", dependencies=[Depends(auth)])
    async def del_place(name: str):
        svc.invalidate_trips()
        svc.con.execute("DELETE FROM place WHERE name=?", (name,))
        svc.con.commit()
        return {"ok": True}

    @app.post("/api/planned", dependencies=[Depends(auth)])
    async def add_planned(t: TripIn):
        try:
            return weekly.add_trip(svc, *t.args())
        except weekly.BadTrip as e:
            raise HTTPException(422, str(e)) from e
        except ValueError as e:
            raise HTTPException(404, str(e)) from e

    @app.put("/api/planned/{pid}", dependencies=[Depends(auth)])
    async def change_planned(pid: int, t: TripIn):
        try:
            r = weekly.update_trip(svc, pid, *t.args())
        except weekly.BadTrip as e:
            raise HTTPException(422, str(e)) from e
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        if r is None:
            raise HTTPException(404, "ce trajet n'existe plus")
        return r

    @app.delete("/api/planned/{pid}", dependencies=[Depends(auth)])
    async def del_planned(pid: int):
        svc.invalidate_trips()
        svc.con.execute("DELETE FROM planned_trip WHERE id=?", (pid,))
        svc.con.commit()
        return {"ok": True}

    @app.get("/api/vehicle", dependencies=[Depends(auth)])
    async def vehicle():
        soc, st = svc.soc_now()
        return {"state": asdict(st) if st else None, "profile": svc.profile.name,
                "usable_kwh": svc.profile.usable_kwh, "observed_kwh_100": svc.observed_kwh_100(),
                "reference_kwh_100": svc.profile.consumption.reference_kwh_100}

    @app.post("/api/vehicle/poll", dependencies=[Depends(auth)])
    async def poll():
        # un relevé chez Renault au plus toutes les 30 s ; entre-temps, on le dit (avant : l'ancien état, présenté
        # comme « à jour »). Un échec rend un texte qui dit quoi faire (compte à relier, Renault en panne : 16/12/2026)
        if svc.cooldown.wait("releve", seconds=30):
            raise HTTPException(429, "Relevé demandé il y a moins de 30 s : réessaie dans un instant.")
        try:
            st = await svc.poll_vehicle()
        except Exception as e:  # noqa: BLE001
            text = None
            try:
                text = svc.health().get("text")
            except Exception:  # noqa: BLE001
                pass
            log.warning("relevé demandé : %s", security.safe(e))
            raise HTTPException(502, text or f"La voiture ne répond pas : {security.safe(e)}") from e
        return asdict(st) if st else None

    @app.post("/api/vehicle/soc", dependencies=[Depends(auth)])
    async def set_soc(soc: float = Query(..., ge=0, le=100)):
        return asdict(svc.set_soc(soc))

    @app.get("/api/chargers", dependencies=[Depends(auth)])
    async def chargers(bbox: str, soc_from: float | None = None, soc_to: float = 80, mode: str = "auto",
                       min_kw: float = 0, min_score: int = 0):
        try:
            min_lon, min_lat, max_lon, max_lat = map(float, bbox.split(","))
        except ValueError as e:
            raise HTTPException(422, "bbox attendu : ouest,sud,est,nord") from e
        if (max_lon - min_lon) * (max_lat - min_lat) > 1.5:
            return {"type": "FeatureCollection", "features": [], "too_large": True}
        if soc_from is None:
            soc_from = svc.soc_now()[0] or 20
        req = ChargeRequest(*price_window(soc_from, soc_to), datetime.now(svc.tz), mode)
        feats = []
        for r in db.stations_in_bbox(svc.con, min_lon, min_lat, max_lon, max_lat, limit=3000):
            if (r["max_kw"] or 0) < min_kw:
                continue
            ev = evaluate_station(svc.con, r, svc.profile, svc.rules, req)
            if not ev["compatible"] or ev["reliability"]["score"] < min_score:
                continue
            feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
                          "properties": ev})
        return {"type": "FeatureCollection", "features": feats}

    @app.get("/api/chargers/near", dependencies=[Depends(auth)])
    async def chargers_near(where: str | None = Query(None, max_length=200),
                            lat: float | None = Query(None, ge=-90, le=90), lon: float | None = Query(None, ge=-180, le=180),
                            radius_km: float = Query(15, gt=0, le=100), soc_from: float | None = Query(None, ge=0, le=100),
                            soc_to: float = Query(80, ge=0, le=100), mode: str = Query("auto", pattern="^(auto|ac|dc)$"),
                            min_kw: float = Query(0, ge=0, le=1000), limit: int = Query(15, ge=1, le=50)):
        target = (lat, lon) if lat is not None and lon is not None else (where or "voiture")
        try:
            return svc.nearby(target, radius_km, soc_from, soc_to, mode, min_kw, limit)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/plan", dependencies=[Depends(auth)])
    async def plan(to: str, origin: str | None = None, depart: str | None = None, soc: float | None = None):
        try:
            p = svc.plan(to, datetime.fromisoformat(depart) if depart else None, origin, soc)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        return p.to_dict()

    @app.get("/api/trips", dependencies=[Depends(auth)])
    async def trips():
        return [{**{k: v for k, v in t.items() if k != "plan"}, "plan": p.to_dict()} for t, p in svc.agenda_plans()]

    @app.post("/api/checkins", dependencies=[Depends(auth)])
    async def checkin(c: CheckinIn):
        if c.status not in ("ok", "ko", "degrade", "absent"):
            raise HTTPException(422, "status : ok | ko | degrade | absent")
        svc.checkin(c.id_station, c.status, c.observed_kw, c.price_seen, c.note, id_pdc=c.id_pdc)
        return {"ok": True}

    @app.get("/api/geocode", dependencies=[Depends(auth)])
    async def geocode(q: str):
        g = svc.geocode_fn(q)
        if not g:
            raise HTTPException(404, "introuvable")
        return {"lat": g[0], "lon": g[1], "label": g[2]}

    @app.post("/api/refresh", dependencies=[Depends(auth)])
    async def refresh(kind: str = Query("dynamique", pattern="^(dynamique|statique|tarifs|all)$")):
        # le fichier national se télécharge (130 Mo pour la base complète) : pas plus souvent qu'il ne change
        heavy = kind != "dynamique"  # statique, tarifs, all : un seul compte, on ne les enchaîne pas
        if svc.cooldown.wait("refresh:lourd" if heavy else "refresh:dynamique", seconds=1800 if heavy else 120):
            raise HTTPException(429, "bornes déjà mises à jour à l'instant")
        kinds = ("statique", "dynamique", "tarifs") if kind == "all" else (kind,)
        return await svc.refresh_chargers_async(kinds)

    # ---- le contrat des applis (22/12/2026 : « je veux tout faire dans l'app ») : ces routes de l'appli web sont
    # promises telles quelles sous /api/v1 (docs/API.md), pour que l'iPhone n'ouvre plus le navigateur
    known = {(r.path, m) for r in app.routes for m in getattr(r, "methods", None) or ()}
    for r in [r for r in app.routes if getattr(r, "path", "").startswith(APP_ROUTES)]:
        if any(("/api/v1" + r.path[4:], m) in known for m in r.methods):
            continue   # déjà dans le contrat, sous sa propre forme (GET /api/v1/favorites)
        app.add_api_route("/api/v1" + r.path[4:], r.endpoint, methods=list(r.methods), dependencies=r.dependencies,
                          tags=["v1"], name="v1_" + r.name)
    return app
