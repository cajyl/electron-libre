# API v1 : le contrat des applis

Pour l'appli iPhone et ses widgets, l'Apple Watch, CarPlay et l'appli de la voiture (Android Automotive). Créée le
7 décembre 2026. Le code est dans `chargeplan/api_v1.py`.

## La promesse

- Dans `/api/v1`, un champ ne change jamais de nom ni de sens. On peut en ajouter ; en retirer ou en changer le
  sens oblige à ouvrir `/api/v2`.
- Les routes sans version (`/api/...`) servent l'appli web et peuvent bouger sans prévenir : une appli native ne
  s'en sert pas. Exception depuis le 22/12/2026 : celles que l'iPhone utilise pour tout faire sans navigateur sont
  promises sous `/api/v1` (voir « Tout faire dans l'appli »).
- Toutes les routes exigent une clé, en-tête `Authorization: Bearer <clé>` : la clé de l'appareil (donnée par
  `POST /api/v1/pairing/claim` contre le code du QR code ou du lien, ou par `chargeplan device-key`), ou la clé
  principale du serveur. Seuls les navigateurs principaux et la clé principale relient ou retirent des appareils.
- Accueil d'un serveur neuf (9/12/2026, règle du 16/12/2026), sans clé : `GET /api/v1/welcome` (`open`, `reason` :
  `owner`, `late` ou `network`, `seconds_left`, `minutes`) et `POST /api/v1/welcome`
  `{"name": "Safari sur Mac", "origin": "https://..."}`, qui rend la clé du navigateur principal (rôle `owner`), une
  seule fois. `origin` (facultatif) est le `location.origin` du navigateur : l'adresse par laquelle il voit le
  serveur ; en https et sans `api.public_url` réglé, le serveur la retient comme son adresse publique (QR code,
  boutons des notifications). L'accueil n'existe que sur un serveur vierge : aucun navigateur ne l'a pris, aucun
  appareil n'a été relié (même retiré depuis), la clé principale n'a jamais servi ; sinon `reason` vaut `owner`.
  `chargeplan welcome --reopen` puis un redémarrage le rouvre (dans les 15 minutes qui suivent ce démarrage, 24 h au
  plus) et retire l'ancien navigateur principal (les autres appareils restent reliés).
- `POST /api/v1/pairing` `{"origin": "https://...", "owner": false}` (corps facultatif) : un code d'appairage. Il rend
  `url` et `svg` (le QR code pour l'iPhone), `web_url` (`<serveur>/#/relier?c=<code>`) et `web_svg` pour relier un
  autre navigateur, `expires`, et `warning` quand l'adresse du QR code ne marchera pas sur un iPhone (pas de https,
  ou adresse de cette machine) : à afficher sous le QR code. Adresse du QR code : `api.public_url`, sinon `origin`
  (si son nom est bien celui de la requête), sinon l'adresse de la requête. `owner: true` relie un navigateur
  principal de plus (Plus › Appareils › Relier un navigateur, « Navigateur principal »), pour ne pas tout perdre
  avec un seul navigateur.
- `?token=` dans l'adresse ne vaut que pour lire (GET). Trop d'essais ratés : 429 pendant quelques minutes. Une même
  commande de la voiture (klaxon, feux, clim, limite) au plus toutes les 20 s (429 sinon). Corps de requête : 64 Ko
  au plus.
- La description complète (`/openapi.json`, pour générer le code des applis) et ses pages lisibles (`/docs`) ne sont
  servies qu'avec `api.docs: true` dans `config.yaml` (les pages chargent leur code depuis un CDN) : un serveur ne
  se fait pas reconnaître d'une requête.
- Les commandes `chargeplan …` citées ici se lancent sur le serveur : avec Docker,
  `docker compose exec chargeplan chargeplan …` dans le dossier de `docker-compose.yml`.
- Accès : l'adresse de ton serveur, de préférence sur ton réseau privé (Tailscale, WireGuard). La voiture n'étant
  pas sur ce réseau, son appli demandera une adresse joignable de l'extérieur, protégée par sa clé.

## Les routes

| Route | Pour quoi |
|---|---|
| `GET /api/v1/glance` | Tout ce qu'un widget, une complication ou l'écran CarPlay affiche, en un appel : batterie, autonomie, branchée, en charge, limite, charge en cours (objectif, heures prévues, heure limite de débranchement), mot du jour, prochain trajet dans les 48 h, meilleure borne favorite à proximité (libre de préférence), météo à la voiture (`weather` : température, libellé, pictogramme, tendance, mini et maxi des 12 h ; ajoutée le 8/12/2026, la voiture ne renvoyant pas la température extérieure). La clim : `car.hvac` est le dernier état brut remonté par la voiture, souvent périmé ; `car.hvac_state` (`on` si l'état a moins de 10 min, `on_stale`, `starting`, `stopping` pour une commande pas encore confirmée, `off`, absent si on ne sait rien), `car.hvac_label` (le même en clair) et `car.hvac_ts` disent ce qu'on peut affirmer (8/12/2026) |
| `GET /api/v1/vehicle` | Dernier état connu de la voiture (dont sa dernière position, `lat` et `lon`, ajoutées le 7/12/2026 pour la carte de l'iPhone ; aussi dans `glance.car`, avec `gps_age_min`, l'âge de la position en minutes, ajouté le 21/12/2026 : la voiture l'envoie surtout en se garant) |
| `GET /api/v1/charge` | La charge en cours, ou `null` |
| `GET /api/v1/favorites` | Les bornes favorites à proximité, avec les points libres et le prix au kWh pour la voiture, et leurs coordonnées (`lat`, `lon`, ajoutées le 7/12/2026) |
| `GET /api/v1/chargers/near` | Les bornes autour d'un point (`lat`, `lon` ; la voiture par défaut), les favorites à portée d'abord, puis les meilleures autres pour cette voiture (moins de 3 kW annoncés : écartées, `min_kw`) : coordonnées, rapide ou non, points libres, prix au kWh et coût de la charge jusqu'à 80 %, fiabilité de 0 à 100 avec deux raisons, rang de favorite, ouverte ou non (ajoutée le 7/12/2026 pour l'appli de la voiture) |
| `GET /api/v1/trips` | Les grands trajets à venir (calendrier « Charge Voiture » et question de la semaine) avec leur verdict et leur phrase, et la batterie prévue sur sept jours (rythme constaté en % par jour, seuil, moment de passer sous le seuil, moment conseillé pour brancher, points de la courbe) ; `calendar_name` : le nom du calendrier relié, pour le retrouver sur le téléphone (22/12/2026) ; `alerts` : ce qui partira vraiment pour un trajet, réglages compris (`ready`, `eve_at` : heure du rappel la veille ou rien, `battery`), et `reminded` par trajet (22/12/2026) ; onglet Trajets de l'iPhone (ajoutée le 7/12/2026) |
| `GET /api/v1/month?m=AAAA-MM` | Le bilan d'un mois (le mois en cours par défaut) : coût connu (payé, sinon estimé), prix moyen du kWh à la borne, énergie, recharges vues par la voiture, km et conso, conso selon la température, ce qui a bien marché et ce qui a coûté ; même calcul que l'onglet Bilan de l'appli web (ajoutée le 7/12/2026) |
| `GET /api/v1/notifications` | Les notifications, rangées par thème (`group` : `batterie`, `charge`, `stationnement`, `voiture`), avec leur état (ajoutée le 7/12/2026) |
| `POST /api/v1/notifications` | Activer ou couper des notifications (`{"fin_charge": false}`) ; renvoie la liste à jour |
| `POST /api/v1/vehicle/readings` | Un relevé envoyé par une appli (`source` : `voiture`, `telephone`, `montre`). L'appli de la voiture lit le % en direct : plus d'heure de retard du cloud. Un relevé plus ancien que le dernier connu est ignoré ; un relevé branché ouvre la session de charge comme un relevé du cloud |
| `POST /api/v1/charge/limit` | Régler la limite de charge de la voiture (`{"pct": 80}`, de 50 à 100) |
| `POST /api/v1/climate/start` | Lancer la clim : la voiture chauffe ou refroidit l'habitacle jusqu'à la température (`{"temperature": 21}` facultatif). Les applis ne la lancent jamais d'un seul toucher : une feuille ou une question la confirme |
| `GET /api/v1/climate` | La clim avant les départs (8/12/2026) : le mode auto (`auto`), les seuils (`heat_below_c`, `cool_above_c`), les lancements prévus (`planned` : titre, départ, heure de lancement, raison, température, noté à la main ou non) et les départs notés à la main |
| `POST /api/v1/climate/auto` | `{"on": true}` : préparer la voiture avant chaque départ connu (calendrier, trajets) ; coupé, les lancements prévus pour eux sont annulés, les départs notés à la main restent |
| `POST /api/v1/climate/departure` | `{"at": "08:10", "temperature": 21}` : « Je pars à », toujours préparé si le temps le demande ; répond une phrase (« Clim lancée à 7 h 50 pour ton départ de 8 h 10 (2 °C dehors), 21 °C visés ») et le plan. Départ trop proche pour le temps voulu (5 à 20 min) : lancée tout de suite (22/12/2026) |
| `DELETE /api/v1/climate/departure/{id}` | Retirer un départ noté |
| `POST /api/v1/climate/skip` | `{"key": "..."}` : « Pas cette fois » pour un lancement prévu |
| `POST /api/v1/climate/stop` | Arrêter la clim (ajouté le 8/12/2026 ; 409 si le fournisseur ne sait pas, 502 si la voiture refuse) |
| `GET /api/v1/glance` → `health` | La voiture est-elle bien relevée ? (16/12/2026) `{"vehicle": ..., "text": ..., "checked_min": ...}`. `vehicle` : `ok`, `login` (compte Renault pas encore relié), `auth` (Renault demande de se reconnecter, environ tous les 30 jours), `quota` (Renault limite les demandes : relevés ralentis une heure), `down` (Renault ne répond plus depuis plusieurs essais). `text` : la phrase à afficher, avec la commande à lancer s'il y en a une (`renault-login`). `checked_min` : minutes depuis le dernier relevé réussi (pas l'âge des données de la voiture, qui peut dormir des jours). Absent d'un serveur plus ancien |
| `GET /api/v1/glance` → `drive` | Présent seulement quand la voiture roule (10/12/2026) : `line`, la ligne la plus utile pour qui conduit, choisie par le serveur dans cet ordre (arrivée prévue d'un trajet connu, sinon l'arrêt conseillé ; batterie basse : la borne fiable la plus proche ; loin de la maison : de quoi rentrer ; sinon l'autonomie), `sub` (km faits, conso du trajet), `tone` (`ok`, `warn`, `bad`), `dest`, `arrive_soc`, `eta`, `km`, `kwh_100`, `source` (`voiture` : appli de la voiture, en direct ; `cloud` : Renault) |
| `GET /api/v1/push` | Les notifications d'Apple (10/12/2026) : `ready` (le serveur a sa clé APNs), ce que reçoit cet appareil (`prefs`), dernier envoi réussi ou raté |
| `POST /api/v1/push` | Ce qu'une appli iPhone envoie à chaque lancement, champ absent inchangé : `bundle`, `env` (`sandbox` ou `production`), `device_token` (pastille, réveil discret), `widgets_token` (iOS 26), `start_tokens` (`charge`, `trip` : le serveur ouvre l'activité tout seul), `prefs` (`badge`, éteint par défaut ; `live_charge`, `live_trip`, allumés par défaut). Les jetons partent avec l'appareil quand il est retiré |
| `POST /api/v1/push/activity` | `{"kind": "trip", "activity_id": "...", "token": "..."}` : le jeton d'une activité en cours, pour la tenir à jour ; sans `token`, elle s'est terminée sur l'iPhone |
| `GET /api/v1/settings`, `POST /api/v1/settings` | Le rythme des relevés (10/12/2026) : `poll_driving` (relevé serré quand la voiture est éveillée, réglable), les rythmes (`repos` 30 min, `branchee` 10, `eveillee` 5, `maintenant`), `awake`, `moving`, `quota_hits` (refus de Renault pour excès de demandes) |
| `POST /api/v1/vehicle/awake` | `{"minutes": 30}` : « Je prends la voiture », relevés toutes les 5 min pendant ce temps (raccourci de l'iPhone, automatisation « quand CarPlay se connecte ») |

### Tout faire dans l'appli (22/12/2026)

Les mêmes routes que l'appli web, à la même forme, sous `/api/v1` (liste `APP_ROUTES` de `chargeplan/api.py`) :

| Route | Pour quoi |
|---|---|
| `POST /api/v1/planned`, `PUT` et `DELETE /api/v1/planned/{id}` | Noter, changer, retirer un trajet : `{"where": "Ski", "day": "2026-12-23", "time": "08:30", "round_trip": true}`. Avec `lat`, `lon` et `address` (un lieu choisi dans une liste), rien n'est cherché ; sans eux, `where` est cherché (404 si introuvable). Un jour passé ou à plus d'un an : 422 avec la phrase à afficher. Rend le trajet avec son `id`. Pour le copier dans le calendrier suivi, écrire dans la description de l'événement « Trajet ajouté depuis Électron libre (n° `id`) », suivi de « , aller-retour » s'il y a lieu : l'heure est alors celle du départ, et le trajet n'est compté qu'une fois |
| `POST /api/v1/agenda/place` | Le lieu d'un événement du calendrier (`uid`, `where` : une adresse ou « lat,lon », `address` : ce qui s'affiche) ; `ignore` pour ne plus en faire un trajet |
| `GET` et `POST /api/v1/places`, `DELETE /api/v1/places/{nom}` | Mes lieux |
| `GET /api/v1/my-tariffs`, `GET`, `POST` et `DELETE /api/v1/my-tariff/{id_station}` | Le tarif lu sur une borne : lire, enregistrer, effacer |
| `POST /api/v1/favorites`, `DELETE /api/v1/favorites/{id_station}`, `POST /api/v1/checkins` | Le rang d'une borne favorite ; « tu es devant ? » : elle marche, puissance faible, en panne, n'existe plus |
| `/api/v1/parking` (`/snooze`, `/pause`, `/resume`, `/settings`), `/api/v1/reminders` (`/snooze`, `/off`) | Le stationnement et le report d'un rappel |
| `/api/v1/session/remind`, `/milestones`, `/curve` | Le rappel de débranchement (à l'objectif, dans un moment, à une heure, aucun) et la courbe de la charge |
| `/api/v1/vehicle/info`, `/api/v1/prefs` | La fiche de la voiture (plaque et numéro de série : jamais ailleurs que sur ton serveur), son petit nom, depuis quand elle est à toi |
| `POST /api/v1/charges/annotate` | Où s'est passée une recharge et ce que tu as payé |

Champs ajoutés le même jour : `trips[]` (`id`, `uid`, `guess`, `place`, `address`, `lat`, `lon`, `needs_place`),
`charge` (`id`, `remind`, `remind_at`), `month.charges[]` (`id_station`, `station_source`, `est_eur`), et dans
`settings`, `app_links` : les boutons et le toucher des notifications ouvrent l'appli de l'iPhone
(`electronlibre://open?path=<chemin de la page web>`) plutôt que le navigateur. `null` : jamais choisi, donc le
navigateur ; l'appli l'allume à son premier lancement, et Plus › Notifications permet de revenir en arrière.
`trips[].distance_km` est la distance d'**un aller**, même quand `round_trip` est vrai. `glance.favorite` saute une
borne que tu as dite en panne ou démontée.

Relier ou retirer un appareil reste réservé à l'appli web (navigateur principal).

Hors v1, pour l'appli web seulement (peut bouger) : `POST /api/vehicle/poll` (bouton Actualiser) relève la voiture
tout de suite ; si Renault refuse ou ne répond pas, 502 avec la phrase à afficher (la même que `health.text`) ; une
seconde demande dans les 30 s, 429 (« Relevé demandé il y a moins de 30 s ») au lieu de l'ancien état.

## Exemple

```
GET /api/v1/glance
{
  "v": 1,
  "updated_at": "2026-12-07T13:40:00+00:00",
  "name": "Scénic E-Tech",
  "car": {"soc": 100, "range_km": 401, "plugged": false, "charging": false, "place": "à la maison", "age_min": 7, ...},
  "health": {"vehicle": "ok", "text": null, "checked_min": 4},
  "limit_pct": 100,
  "charge": null,
  "brief": {"title": "Tranquille jusqu'à samedi soir.", "detail": "...", "tone": "ok"},
  "next_trip": null,
  "favorite": {"id_station": "FRXXXE500", "name": "Rue de la Gare", "rank": 1, "free": 1, "total": 4, "eur_kwh": 0.37},
  "weather": {"temp": 3.0, "label": "couvert", "icon": "nuage", "trend": "pluie vers 18 h", "min": 1.0, "max": 5.0}
}
```

## Les envois du serveur vers l'iPhone (10/12/2026, `chargeplan/push.py`)

Après chaque relevé, si le serveur a la clé APNs de l'environnement de l'iPhone visé (`apns.team_id`, `apns.sandbox` et `apns.production`, fichiers `data/apns-sandbox.p8` et `data/apns-production.p8` ; ou une seule clé `apns.key_id`, `data/apns.p8`) :

- **pastille** : `{"aps": {"badge": 84}}` (type `alert`, sujet l'identifiant de l'appli), seulement si le % arrondi a
  changé et si l'appareil l'a allumée ;
- **widgets** : `{"aps": {"content-changed": true}}` (type `widgets`, sujet `<appli>.push-type.widgets`, iOS 26) ;
- **réveil discret** : `{"aps": {"content-available": 1}}` (type `background`), au plus tous les quarts d'heure :
  l'appli relève et passe la voiture à la montre ;
- **activités en direct** (type `liveactivity`, sujet `<appli>.push-type.liveactivity`) : `start` sur chaque iPhone
  (une fois par charge ou par trajet, avec `attributes-type` `ChargeAttributes` ou `TripAttributes` et
  `input-push-channel`), puis `update` et `end` **diffusés une seule fois sur le canal** (iOS 18,
  `/4/broadcasts/apps/<appli>`) : aucun jeton n'est attendu de l'iPhone, qui n'en donnait pas de façon fiable
  (mesuré le 10/12/2026). Un canal par type d'activité, par appli et par environnement ; les identifiants sont rendus
  à l'appli (`channels` de `POST /api/v1/push`) pour qu'elle y abonne aussi les activités qu'elle ouvre elle-même.
  Sans canal, repli sur les jetons d'activité. Les dates de `content-state` sont en secondes depuis le 1er janvier 2001
  (format de décodage d'ActivityKit), celles d'`aps` en secondes Unix.

Un jeton refusé par Apple (410, `BadDeviceToken`, `Unregistered`) est oublié. `chargeplan doctor --push` (avec
Docker : `docker compose exec chargeplan chargeplan doctor --push`) envoie la pastille et les widgets tout de suite à
chaque iPhone enregistré.

## Ensuite

- Les commandes de la montre en direct (elle passe aujourd'hui par l'iPhone).
- Historique et bilan en v1 quand les écrans natifs en auront besoin.
