"""Plusieurs voitures sur le même serveur (23/12/2026, demande d'Augustin : « un couple peut avoir 2 voitures électriques,
il faut juste pouvoir switcher entre 1 et 2, voire 3, 4, 5 »).

Une voiture, un `Service`, une base à elle : relevés, charges, trajets, programmes, rappels, réglages. Le reste (bornes,
tarifs, favorites, lieux, appareils reliés) vit une seule fois, dans la base de la première voiture, que les autres
ouvrent à côté de la leur (voir `db.connect`) : le même code et les mêmes requêtes servent toutes les voitures.

La requête dit de quelle voiture elle parle (en-tête `X-Voiture`, ou `voiture=2` dans l'adresse) ; sans rien, la première,
comme avant. Une voiture inconnue est refusée, jamais remplacée par une autre : une commande ne doit pas se tromper de
voiture. `CAR` porte la voiture de la requête ou de la tâche en cours."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
from contextvars import ContextVar
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode

log = logging.getLogger(__name__)

CAR: ContextVar = ContextVar("voiture", default=None)   # le Service de la voiture en cours
MAX = 8   # un foyer ; chaque voiture de plus est relevée par son constructeur aux mêmes rythmes que la première


def titled(title: str) -> str:
    """Le titre d'un message, avec le nom de la voiture quand il y en a plusieurs."""
    s = CAR.get()
    g = getattr(s, "garage", None)
    return f"{g.name(s)} : {title}" if g and len(g.cars) > 1 else title


def with_car(path: str) -> str:
    """Un chemin de l'appli ou de l'API qui garde la voiture en cours. Seule sur le serveur, elle n'est pas nommée ; à
    plusieurs, la première l'est aussi : sans cela, son message ouvrirait la dernière voiture regardée."""
    svc = CAR.get()
    cid = getattr(svc, "car_id", 1)
    if cid == 1 and (svc is None or len(svc.all_cars()) < 2):
        return path
    rest, _, frag = path.partition("#")
    base, _, query = rest.partition("?")
    params = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if k != "voiture"] + [("voiture", str(cid))]
    return f"{base}?{urlencode(params)}" + (f"#{frag}" if frag else "")


@contextlib.contextmanager
def using(svc):
    """Parler de cette voiture le temps d'un bloc."""
    tok = CAR.set(svc)
    try:
        yield svc
    finally:
        CAR.reset(tok)


class CarGone(LookupError):
    """La voiture demandée vient d'être retirée."""


class Selected:
    """Se fait passer pour le `Service` : chaque accès va à la voiture de la requête en cours (la première par défaut)."""
    __slots__ = ("_garage",)

    def __init__(self, garage):
        object.__setattr__(self, "_garage", garage)

    def __getattr__(self, name):
        return getattr(self._garage.here(), name)

    def __setattr__(self, name, value):
        setattr(self._garage.here(), name, value)


class Garage:
    def __init__(self, main):
        self.main = main
        self.cars = {1: main}
        main.car_id, main.garage = 1, self
        self.sync()
        self._hooks()

    # ---- qui est là
    def here(self):
        """La voiture désignée ; la première si aucune ne l'est. Jamais une autre à la place de celle qu'on vient de retirer :
        sa commande irait à la mauvaise voiture (revue du 23/12/2026)."""
        s = CAR.get()
        if s is None or getattr(s, "garage", None) is not self:
            return self.main
        if self.cars.get(s.car_id) is not s:
            raise CarGone("cette voiture n'est plus suivie")
        return s

    def get(self, cid) -> object | None:
        """La voiture demandée ; None si elle n'est pas (ou plus) là."""
        try:
            return self.cars.get(int(cid))
        except (TypeError, ValueError):
            return None

    def name(self, svc) -> str:
        """Son petit nom, sinon son modèle ; un numéro si une autre s'appelle pareil."""
        names = {i: s.car_name() for i, s in self.cars.items()}
        mine = names.get(svc.car_id) or svc.car_name()
        same = [i for i, n in sorted(names.items()) if n == mine]
        rank = same.index(svc.car_id) if svc.car_id in same else 0
        return f"{mine} ({rank + 1})" if rank else mine

    def _hooks(self) -> None:
        """Les réglages de notifications sont ceux de la voiture dont on parle."""
        from . import notify, push
        notify.set_policy(lambda kind: self.here().notif_allowed(kind))
        notify.set_apple(lambda *a: push.alert(self.here(), *a), lambda: bool(push.alert_devices(self.here())))

    def settle(self) -> None:
        """Rien d'écrit à moitié ne reste entre deux tâches : une voiture bloquerait les autres sur la base commune."""
        if len(self.cars) > 1:
            for s in self.cars.values():
                if s.con.in_transaction:
                    s.con.commit()

    # ---- ajouter, retirer
    def folder(self, cid: int):
        return self.main.cfg.data_dir / "voitures" / str(cid)

    def _config(self, row):
        from .config import DEFAULTS, Config
        mine = json.loads(row["config"] or "{}")
        raw = dict(self.main.cfg.raw)   # le reste (serveur, notifications, domicile) est partagé, le même objet
        raw["data_dir"] = str(self.folder(row["id"]))
        raw["vehicle"] = {**copy.deepcopy(DEFAULTS["vehicle"]), "profile": "auto", "ac_effective_kw": None, **(mine.get("vehicle") or {})}
        raw["vehicle"]["renault"] = {**self.main.cfg["vehicle"]["renault"], "vin": None}
        raw["agenda"] = {**self.main.cfg["agenda"], "ical_url": None, **(mine.get("agenda") or {})}
        return Config(raw, self.main.cfg.base_dir)

    def sync(self) -> bool:
        """La liste de la base fait foi (une voiture a pu être ajoutée par la ligne de commande). Vrai si elle a changé."""
        from .service import Service
        rows = {r["id"]: r for r in self.main.con.execute("SELECT * FROM car WHERE removed_ts IS NULL ORDER BY id")}
        changed = False
        for cid in [c for c in self.cars if c != 1 and c not in rows]:
            self.cars.pop(cid)   # sa base reste sur le disque, et ses tâches s'arrêtent (jobs.run_jobs)
            changed = True
        for cid, row in rows.items():
            if cid in self.cars:
                continue
            try:
                s = Service(self._config(row), main=self.main)
            except Exception:  # noqa: BLE001  (une voiture illisible n'empêche pas les autres)
                log.exception("voiture %s", cid)
                continue
            s.car_id, s.garage = cid, self
            self.cars[cid] = s
            changed = True
        return changed

    def next_id(self) -> int:
        """Jamais un numéro déjà servi : un iPhone suit une voiture par son numéro."""
        return max(1, self.main.con.execute("SELECT COALESCE(MAX(id), 1) FROM car").fetchone()[0]) + 1

    def add(self, vehicle: dict, cred: dict | None = None, cid: int | None = None):
        """Une voiture de plus. `vehicle` : comme dans config.yaml (« provider »...) ; `cred` : sa connexion."""
        from .vehicle import _write_secret
        if len(self.cars) >= MAX:
            raise ValueError(f"{MAX} voitures au plus sur un serveur")
        cid = cid or self.next_id()
        folder = self.folder(cid)
        folder.mkdir(parents=True, exist_ok=True)
        for d in (folder.parent, folder):
            os.chmod(d, 0o700)
        if cred:
            _write_secret(folder / "renault.json", cred)
        self.main.con.execute("INSERT INTO car(id, config, created_ts) VALUES(?,?,?)",
                              (cid, json.dumps({"vehicle": vehicle}), _now()))
        self.main.con.commit()
        self.sync()
        return self.cars[cid]

    def remove(self, cid: int) -> bool:
        """Ne plus suivre une voiture. Rien n'est effacé : son dossier reste dans data/voitures/."""
        cur = self.main.con.execute("UPDATE car SET removed_ts=? WHERE id=? AND removed_ts IS NULL", (_now(), cid))
        self.main.con.execute("UPDATE push_device SET car_id=1 WHERE car_id=?", (cid,))   # leurs iPhone suivent la première
        self.main.con.commit()
        self.sync()
        return cur.rowcount == 1

    def revoke_device(self, did: int) -> bool:
        """Retirer un appareil : sa clé, ses jetons, et les canaux de toutes les voitures (il a pu en suivre plusieurs)."""
        from . import devices, push
        if not devices.revoke(self.main.con, did):
            return False
        for s in self.cars.values():
            push.rotate_channels(s.con)
        return True

    # ---- les autres voitures du même compte My Renault : pas de nouvelle connexion à faire
    async def available(self) -> list[dict]:
        """Les voitures des comptes déjà reliés que le serveur ne suit pas encore."""
        from .vehicle import RenaultProvider
        have, out = set(), {}
        provs = {cid: p for cid, s in self.cars.items() if isinstance(p := s.provider(), RenaultProvider) and p.linked()}
        for p in provs.values():
            have.add(p.credentials()["vin"])
        for cid, p in provs.items():
            if p.borrowed():
                continue   # même compte qu'une autre
            for c in await p.account_cars():
                if c.get("vin") and c["vin"] not in have:
                    out.setdefault(c["vin"], {**c, "account_of": cid})
        return [{"ref": _ref(c["vin"]), "model": c.get("model") or c.get("model_code") or "Voiture", "vin_end": c["vin"][-4:],
                 "_car": c} for c in out.values()]

    async def add_from_account(self, ref: str):
        hit = next((c["_car"] for c in await self.available() if c["ref"] == ref), None)
        if hit is None:
            raise ValueError("cette voiture n'est plus sur le compte My Renault, ou elle est déjà suivie")
        owner = self.cars[hit["account_of"]]
        cid = self.next_id()
        account = os.path.relpath(owner.cfg.data_dir / "renault.json", self.folder(cid))
        return self.add({"provider": "renault"}, cid=cid, cred={
            "account_file": account, "account_id": hit["account_id"], "vin": hit["vin"], "model": hit.get("model"),
            "model_code": hit.get("model_code"), "login_ts": _now()})


def model_name(profile_name: str | None) -> str:
    """« Renault Scénic E-Tech 87 kWh » : « Scénic E-Tech » ; « Renault 5 E-Tech » garde sa marque, « 5 » seul ne dit rien."""
    return re.sub(r"\s+\d+\s*kWh$", "", re.sub(r"^Renault\s+(?!\d)", "", profile_name or "Ma voiture", flags=re.I), flags=re.I)


_SALT = secrets.token_bytes(16)


def _ref(vin: str) -> str:
    """Un nom de passage pour une voiture du compte, valable jusqu'au redémarrage. Avec un secret : sans lui, l'empreinte d'un
    numéro de série dont on connaît la fin et le modèle se retrouve par essais."""
    return hmac.new(_SALT, vin.encode(), hashlib.sha256).hexdigest()[:16]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
