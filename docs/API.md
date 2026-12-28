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
- **Plusieurs voitures** (23/12/2026) : l'en-tête `X-Voiture: 2` (ou `?voiture=2`, prioritaire) dit de laquelle on parle ;
  sans lui, la première, comme avant. Une voiture inconnue répond 404, jamais les données d'une autre. Les liens signés
  des notifications portent leur voiture dans l'adresse.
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
| `GET /api/v1/charge` | La charge en cours, ou `null`. Depuis le 22/12/2026 : `status` (`charging`, `waiting` : branchée sans courant, `planned`, `ended`, `error`, `silent` : elle chargeait, la voiture ne donne plus de nouvelles), `speed_kw` ou `speed_max_kw` (le % ne bouge pas : pas plus vite que ça), `expected_kw`, `speed_label` prêt à afficher, `speed_tone` (`ok`, `warn`, `bad`, `wait` : les quatre premières minutes sans courant, rien d'anormal), `speed_source`, `seen` (heure de la dernière nouvelle de la voiture), `since` (depuis quand elle est dans cet état), et `remind_suggestion` (l'heure de rappel qui a du sens : `at`, `label`, `query` à passer à `/session/remind`) |
| `GET /api/v1/favorites` | Les bornes favorites à proximité, avec les points libres et le prix au kWh pour la voiture, et leurs coordonnées (`lat`, `lon`, ajoutées le 7/12/2026) ; `plugs` : une ligne par type de prise (« 24 kW continu », « 1 libre sur 2 », note « une autre muette depuis le 23/11 »), avec `state` : `libre`, `occupe`, `douteux`, `hs`, `sans_etat` (22/12/2026) |
| `GET /api/v1/chargers/near` | Les bornes autour d'un point (`lat`, `lon` ; la voiture par défaut), les favorites à portée d'abord, puis les meilleures autres pour cette voiture (moins de 3 kW annoncés : écartées, `min_kw`) : coordonnées, rapide ou non, points libres, prix au kWh et coût de la charge jusqu'à 80 %, fiabilité de 0 à 100 avec deux raisons, rang de favorite, ouverte ou non (ajoutée le 7/12/2026 pour l'appli de la voiture) ; filtres du 22/12/2026 : `kind` (`ac`, `dc`), `min_kw`, `free` (libre maintenant), `max_eur_kwh`, `sort` (`mieux`, `proche`, `prix`), et `plugs` par borne. Depuis le 24/12/2026 : `state_age_min` (âge de l'état des prises, en minutes), `offers` (prix sous condition : `label`, `text` prêt à afficher, `now` : vaut pour une charge qui commence maintenant, `url` ; jamais comptés dans le prix ni le classement), `phone` et `phone_label` (assistance de l'opérateur), `reviews_url` (les avis, chez Google Maps) ; les mêmes champs dans `/favorites`. Depuis le 28/12/2026, l'état a 5 min au plus : au-delà, le serveur le retélécharge avant de répondre (4 s mesurées, 8 s d'attente au plus) ; une prise signalée en panne n'est plus comptée libre, `note` le dit (« une signalée en panne le 23/12 »), jusqu'à ce qu'une voiture y charge un quart d'heure ou que l'opérateur annonce sa réparation |
| `POST /api/v1/chargers/refresh` | « Vérifier maintenant », avant de se déplacer (28/12/2026) : relit l'état de toutes les bornes dans le fichier national s'il a plus d'une minute. Réponse : `refreshed` (faux : relu à l'instant), `age_min`. 503 et une phrase prête à afficher si la base nationale ne répond pas en 15 s |
| `GET /api/v1/favorites/live`, `POST /api/v1/favorites/refresh` | Les favorites comme les montre l'appli web : `items`, `far` (trop loin), `gone` (sorties de la base nationale : `id_station`, `rank`, `name`), âge de l'état ; relire l'état en direct (fichier national, à une minute près pour `live`, le bouton de l'iPhone et du widget ; 5 min pour `refresh`, que l'appli web appelle d'elle-même) |
| `GET /api/v1/trips` | Les grands trajets à venir (calendrier « Charge Voiture » et question de la semaine) avec leur verdict et leur phrase, et la batterie prévue sur sept jours (rythme constaté en % par jour, seuil, moment de passer sous le seuil, moment conseillé pour brancher, points de la courbe) ; `calendar_name` : le nom du calendrier relié, pour le retrouver sur le téléphone (22/12/2026) ; `alerts` : ce qui partira vraiment pour un trajet, réglages compris (`ready`, `eve_at` : heure du rappel la veille ou rien, `battery`), et `reminded` par trajet (22/12/2026) ; onglet Trajets de l'iPhone (ajoutée le 7/12/2026) Depuis le 23/12/2026, chaque trajet part de ce que laissent les précédents : `soc_before` (batterie prévue au départ), `soc_after` (à l'arrivée ; vide quand une recharge avant rend la suite inconnue) et `counted` (les trajets déjà comptés) `all_day` : l'événement ne dit que le jour, l'heure de `depart` est supposée et ne s'affiche pas (aussi dans `next_trip` du résumé). |
| `GET /api/v1/month?m=AAAA-MM` | Le bilan d'un mois (le mois en cours par défaut) : coût connu (payé, sinon estimé), prix moyen du kWh à la borne, énergie, recharges vues par la voiture, km et conso, coût aux 100 km (`eur_100km`), conso selon la température, ce qui a bien marché et ce qui a coûté ; même calcul que l'onglet Bilan de l'appli web (ajoutée le 7/12/2026). `eur` et `eur_kwh` sont vides quand aucune recharge n'a de prix, `unpriced` compte celles qui n'en ont pas. `fuel` (24/12/2026) : les mêmes kilomètres à l'essence (`eur`, `saved_eur`, `text`, et `mine` : la même route avec la tienne et l'écart, prêt à afficher), ou `null` |
| `GET /api/v1/export/recharges.csv`, `GET /api/v1/export/trajets.csv` | Toutes les recharges, tous les trajets, pour un tableur (24/12/2026) : points-virgules, virgule décimale, heure d'ici, montants TTC. Route `/api/v1/export/{what}.csv`, 422 pour un autre nom |
| `GET /api/v1/sources` | D'où viennent les données (24/12/2026) : `name`, `what`, `licence`, `licence_url`, `url`, `updated` (dernier import, quand il y en a un) ; à montrer dans une page « Sources et licences » |
| `GET /api/v1/notifications` | Les notifications, rangées par thème (`group` : `batterie`, `charge`, `stationnement`, `voiture`), avec leur état (ajoutée le 7/12/2026) |
| `POST /api/v1/notifications` | Activer ou couper des notifications (`{"fin_charge": false}`) ; renvoie la liste à jour |
| `POST /api/v1/vehicle/readings` | Un relevé envoyé par une appli (`source` : `voiture`, `telephone`, `montre`). L'appli de la voiture lit le % en direct : plus d'heure de retard du cloud. Un relevé plus ancien que le dernier connu est ignoré. `gps_ts` (24/12/2026) : l'heure de la position, quand elle n'est pas celle du relevé ; un relevé branché ouvre la session de charge comme un relevé du cloud |
| `POST /api/v1/vehicle/check` | « Est-ce que ça charge ? » (22/12/2026) : demande tout de suite l'état de la batterie à la voiture, puis répond une phrase qui ne dit oui que si la voiture le confirme. Une fois toutes les 30 s au plus, et jamais quand Renault a demandé de ralentir : la réponse vient alors du dernier état connu. Pour Siri et les raccourcis |
| `GET /api/v1/charge/limit` | De quoi choisir la limite de charge (22/12/2026) : `limit` (réglée dans la voiture), `min`, `max`, `step`, `daily` (jusqu'où va le quotidien), `soc`, `charging`, `advised` (`pct` et `why` : 80 %, ou ce que demande le prochain trajet), `unplug_by`, et chaque palier dans `options` (`km`, `at` : heure prévue pendant une charge, `reached`, `late` : après l'heure limite de débranchement). `?fresh=true` relit la limite dans la voiture, une fois par minute au plus ; sans réponse, la dernière connue. 409 si la voiture ne se règle pas à distance. Le résumé `glance` porte le conseil (`limit_advice`) |
| `POST /api/v1/charge/limit` | Régler la limite de charge de la voiture (`{"pct": 80}`, entre `min` et `max` de la route précédente : 55 à 100 par pas de 5 sur le Scénic) |
| `POST /api/v1/climate/start` | Lancer la clim : la voiture chauffe ou refroidit l'habitacle jusqu'à la température (`{"temperature": 21}` facultatif). Les applis ne la lancent jamais d'un seul toucher : une feuille ou une question la confirme |
| `GET /api/v1/climate` | La clim avant les départs (8/12/2026) : le mode auto (`auto`), les seuils (`heat_below_c`, `cool_above_c`), les lancements prévus (`planned` : titre, départ, heure de lancement, raison, température, noté à la main ou non) et les départs notés à la main |
| `POST /api/v1/climate/auto` | `{"on": true}` : préparer la voiture avant chaque départ connu (calendrier, trajets) ; coupé, les lancements prévus pour eux sont annulés, les départs notés à la main restent |
| `POST /api/v1/climate/departure` | `{"at": "08:10", "temperature": 21}` : « Je pars à », toujours préparé si le temps le demande ; répond une phrase (« Clim lancée à 7 h 50 pour ton départ de 8 h 10 (2 °C dehors), 21 °C visés ») et le plan. Départ trop proche pour le temps voulu (5 à 20 min) : lancée tout de suite (22/12/2026) |
| `DELETE /api/v1/climate/departure/{id}` | Retirer un départ noté |
| `POST /api/v1/climate/skip` | `{"key": "..."}` : « Pas cette fois » pour un lancement prévu |
| `GET /api/v1/programs` | Les programmes (22/12/2026) : départs réguliers. Chacun : heure (`time`, « 07:45 »), jours (`days`, 0 = lundi ; `days_text` en clair), clim (`climate`, `temperature`), batterie voulue (`soc`, ou rien), en pause ou non (`enabled`), prochain départ (`next`, `next_text`), ce qui est prévu pour la clim (`climate_note`, `climate_key` pour « Pas cette fois », `skipped`) et pour la batterie (`soc_then`, `soc_ok`, `soc_note`). Avec le nombre maximum (`max`), la limite de charge connue (`limit`), et ce qui partira vraiment : `notice_min` (annonce de la clim) et `evening_at` (rappel du soir), vides si coupés |
| `POST /api/v1/programs` | En ajouter un : `{"time": "07:45", "days": [0,1,2,3,4], "climate": true, "temperature": 21, "soc": 50, "title": "Travail"}` ; répond la liste et une phrase (`detail`). 422 si aucun jour, ou ni clim ni batterie |
| `PUT /api/v1/programs/{id}` | En changer les champs envoyés seulement ; `{"enabled": false}` le met en pause, `{"soc": null}` retire la batterie voulue |
| `DELETE /api/v1/programs/{id}` | Le retirer, avec la clim déjà prévue pour lui |
| `POST /api/v1/vehicle/horn`, `POST /api/v1/vehicle/lights` | Klaxon et feux, pour retrouver la voiture. « Demandé » veut dire que Renault a accepté, pas que la voiture a répondu ; 409 si le modèle ne sait pas faire. **Pas encore essayés sur une voiture** |
| `GET /api/v1/devices`, `DELETE /api/v1/devices/{did}` | Les appareils reliés (nom, rôle, dernière visite), en retirer un. Navigateur principal ou clé principale seulement |
| `POST /api/v1/climate/stop` | Arrêter la clim (ajouté le 8/12/2026 ; 409 si le fournisseur ne sait pas, 502 si la voiture refuse) |
| `GET /api/v1/glance` → `health` | La voiture est-elle bien relevée ? (16/12/2026) `{"vehicle": ..., "text": ..., "checked_min": ...}`. `vehicle` : `ok`, `login` (compte Renault pas encore relié), `auth` (Renault demande de se reconnecter, environ tous les 30 jours), `quota` (Renault limite les demandes : relevés ralentis une heure), `down` (Renault ne répond plus depuis plusieurs essais). `text` : la phrase à afficher, avec la commande à lancer s'il y en a une (`renault-login`). `checked_min` : minutes depuis le dernier relevé réussi (pas l'âge des données de la voiture, qui peut dormir des jours). Absent d'un serveur plus ancien Sans Renault (`vehicle.provider: manual`, ou une panne), le % s'écrit par `POST /api/vehicle/soc?soc=62` : la position et le kilométrage du dernier relevé sont gardés. |
| `GET /api/v1/glance` → `prices` | Comment écrire les prix (23/12/2026) : `{"ht": false, "vat_rate": 20.0}`. **Tous les montants de l'API restent TTC** ; quand `ht` est vrai, l'appli divise par 1 + `vat_rate` / 100 et écrit « € HT ». Les phrases toutes faites du serveur (raison de débranchement, notes, bilan, messages) sont déjà converties. Ce qu'on envoie (tarif, prix payé, `max_eur_kwh`) est TTC. Le stationnement n'est jamais converti. Absent d'un serveur plus ancien |
| `GET /api/v1/glance` → `charge.alarms` | Les heures où sonner si la voiture est encore branchée (23/12/2026) : liste de `{"at": ..., "why": "rappel" ou "limite"}`, vide quand il n'y a rien à faire. `charge` disparaît une fois la voiture débranchée : l'appli annule alors ses alarmes. Chaque message d'Apple porte `mutable-content` et, une fois débranchée, `el.unplugged: true` : l'extension de l'iPhone annule l'alarme sans que l'appli s'ouvre |
| `GET /api/v1/glance` → `drive` | Présent seulement quand la voiture roule (10/12/2026) : `line`, la ligne la plus utile pour qui conduit, choisie par le serveur dans cet ordre (arrivée prévue d'un trajet connu, sinon l'arrêt conseillé ; batterie basse : la borne fiable la plus proche ; loin de la maison : de quoi rentrer ; sinon l'autonomie), `sub` (km faits, conso du trajet), `tone` (`ok`, `warn`, `bad`), `dest`, `arrive_soc`, `eta`, `km`, `kwh_100`, `source` (`voiture` : appli de la voiture, en direct ; `cloud` : Renault) |
| `GET /api/v1/push` | Les notifications d'Apple (10/12/2026) : `ready` (le serveur a sa clé APNs), ce que reçoit cet appareil (`prefs`), dernier envoi réussi ou raté |
| `POST /api/v1/push` | Ce qu'une appli iPhone envoie à chaque lancement, champ absent inchangé : `bundle`, `env` (`sandbox` ou `production`), `device_token` (pastille, réveil discret), `widgets_token` (iOS 26), `start_tokens` (`charge`, `trip` : le serveur ouvre l'activité tout seul), `prefs` (`badge`, éteint par défaut ; `live_charge`, `live_trip`, allumés par défaut). Les jetons partent avec l'appareil quand il est retiré. `activities` (activités ouvertes) et `install` (change à chaque installation de l'appli, 22/12/2026) : une activité fermée par une mise à jour, ou par iOS au bout de 8 h, est rouverte par le serveur, comme une ouverture que l'iPhone n'a jamais vue arriver au bout de 3 min (une seule fois). `activities` porte aussi un diagnostic : `charge_vue` et `charge_age_min` (ce que montrait l'écran avant le réveil), `charge_serveur` (activité ouverte par le serveur), `depart_charge` et `depart_trajet` (iOS donne-t-il un jeton d'ouverture ?), `widgets` (widgets posés), `economie` (mode économie d'énergie) |
| `POST /api/v1/push/activity` | `{"kind": "trip", "activity_id": "...", "token": "..."}` : le jeton d'une activité en cours, pour la tenir à jour ; sans `token`, elle s'est terminée sur l'iPhone |
| `GET /api/v1/settings`, `POST /api/v1/settings` | Le rythme des relevés (10/12/2026) : `poll_driving` (relevé serré quand la voiture est éveillée, réglable), les rythmes (`repos` 30 min, `branchee` 10, `eveillee` 5, `maintenant` ; entre deux relevés complets, une question légère sur la batterie seule, `peek_minutes`), `awake`, `moving`, `quota_hits` (refus de Renault pour excès de demandes) `evening_time` (« 20:00 », de 16 h à 23 h) : l'heure du rappel du soir et de l'alarme pour aller charger, la même pour toutes les voitures |
| `GET /api/v1/cars` | Les voitures suivies (23/12/2026) : `id`, `name`, `photo`, `paint` et le `glance` de chacune ; de quoi dessiner le garage en un appel |
| `GET /api/v1/cars/available`, `POST /api/v1/cars` `{"ref": "..."}`, `DELETE /api/v1/cars/{id}` | Les autres voitures du compte My Renault, en suivre une, cesser d'en suivre une (ses données restent sur le serveur ; la première ne se retire pas : 409). **Navigateur principal ou clé principale seulement** (403 sinon) |
| `POST /api/v1/push/alarm-test` | Fait sonner l'alarme du soir sur cet iPhone, par le vrai chemin (message d'Apple, extension, alarme d'iOS) |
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
| `/api/v1/session/remind`, `/milestones`, `/curve` | Le rappel de débranchement (à l'objectif, dans un moment, à une heure, aucun ; il rend son heure à la seconde, la même que dans `charge.alarms`) et la courbe de la charge |
| `/api/v1/vehicle/info`, `POST /api/v1/vehicle/info/refresh`, `/api/v1/prefs` | La fiche de la voiture (plaque et numéro de série : jamais ailleurs que sur ton serveur), la relire chez Renault, son petit nom, depuis quand elle est à toi |
| `POST /api/v1/charges/annotate` | Où s'est passée une recharge et ce que tu as payé |

Champs ajoutés le même jour : `trips[]` (`id`, `uid`, `guess`, `place`, `address`, `lat`, `lon`, `needs_place`),
`charge` (`id`, `remind`, `remind_at`), `month.charges[]` (`id_station`, `station_source`, `est_eur`), et dans
`settings`, `app_links` : les boutons et le toucher des notifications ouvrent l'appli de l'iPhone
(`electronlibre://open?path=<chemin de la page web>`) plutôt que le navigateur. `null` : jamais choisi, donc le
navigateur ; l'appli l'allume à son premier lancement, et Plus › Notifications permet de revenir en arrière.

`settings`, `prices_ht` (23/12/2026) : écrire les prix hors taxe, partout (applis, messages, bilan) ; `prices` dans la réponse, comme dans
`glance`. Le taux est celui du serveur (`prices.vat_rate` de `config.yaml`, 20 par défaut).
`trips[].distance_km` est la distance d'**un aller**, même quand `round_trip` est vrai. `glance.favorite` saute une
borne que tu as dite en panne ou démontée.

Relier ou retirer un appareil reste réservé à l'appli web (navigateur principal).

Hors v1, pour l'appli web seulement (peut bouger) : `POST /api/vehicle/poll` (bouton Actualiser) relève la voiture
tout de suite ; si Renault refuse ou ne répond pas, 502 avec la phrase à afficher (la même que `health.text`) ; une
seconde demande dans les 30 s, 429 (« Relevé demandé il y a moins de 30 s ») au lieu de l'ancien état.

### Une IA reliée (23/12/2026, `chargeplan/assistant.py`, `chargeplan/mcp_server.py`)

`POST /api/v1/pairing {"assistant": true}` donne un lien `electronlibre://ia?s=<serveur>&c=<code>` (dans `url` et `web_url`),
que `chargeplan mcp --relier "<lien>"` échange contre une clé au rôle `assistant`. `POST /api/v1/pairing/claim` accepte
`role: "assistant"` : un code d'iPhone est alors refusé sans être consommé. Cette clé reçoit 403 partout ailleurs que dans
sa vue, 60 appels par minute, dont 10 pour écrire. Vingt trajets notés par une IA à venir au plus (429
ensuite). Lieux et distances au kilomètre : tout ce qui dépend des trajets (verdicts, objectif et heures d'une charge, limite
conseillée) se calcule depuis des points arrondis, et peut donc différer d'un ou deux points de batterie de ce que montre
l'appli (jusqu'à 5 pour un objectif, qui va de 5 en 5). Heures à l'heure du serveur, montants toujours TTC (`_ttc`).

| Route | Pour quoi |
|---|---|
| `GET /api/v1/assistant/cars` | Chaque voiture : batterie, charge, lieu en mots, météo, phrase du jour ; la date, TTC ou HT |
| `GET /api/v1/assistant/trips` | Les trajets à venir et leur verdict ; une invitation reçue y est sans titre ni lieu |
| `GET /api/v1/assistant/trips/what-if` | `where`, `day`, `time`, `round_trip` : un trajet supposé, sans le noter, et son effet sur les suivants ; d'où il part (`leaves_from`) et les trajets déjà prévus au même moment (`conflicts`) |
| `GET /api/v1/assistant/stations`, `/stations/favorites` | Les bornes autour d'un lieu (`near`, `radius_km`, `kind`, `min_kw`, `free`, `max_eur_kwh_ttc`, `sort`, `limit`), les favorites |
| `GET /api/v1/assistant/month?m=AAAA-MM` | Le bilan d'un mois et ses recharges |
| `POST /api/v1/assistant/charges/paid`, `/tariffs`, `/trips` | Noter un prix payé, un tarif, un trajet ; 409 si la valeur existe déjà, sauf `replace: true` |

`trips[].by_ai` : trajet noté par une IA. Il compte comme un autre (batterie, alertes), mais la clim ne part pas toute seule
pour lui tant qu'il n'a pas été enregistré dans l'appli.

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
- **widgets** : `{"aps": {"content-changed": true}}` (type `widgets`, sujet `<appli>.push-type.widgets`, iOS 26), quand le
  % ou l'état change ; iOS ne donne le jeton que si un widget de l'appli est posé ;
- **réveil discret** : `{"aps": {"content-available": 1}}` (type `background`), dès que l'état change (branchée, en
  charge, sans courant, débranchée, en route), sinon au plus tous les quarts d'heure quand le % a bougé : l'appli relève,
  passe la voiture à la montre et remet d'aplomb son activité en direct (une diffusion perdue ne se répète pas) ;
- **activités en direct** (type `liveactivity`, sujet `<appli>.push-type.liveactivity`) : `start` sur chaque iPhone
  (une fois par charge ou par trajet, avec `attributes-type` `ChargeAttributes` ou `TripAttributes` et
  `input-push-channel`), puis `update` et `end` **diffusés une seule fois sur le canal** (iOS 18,
  `/4/broadcasts/apps/<appli>`) : aucun jeton n'est attendu de l'iPhone, qui n'en donnait pas de façon fiable
  (mesuré le 10/12/2026). Un canal par type d'activité, par appli et par environnement ; les identifiants sont rendus
  à l'appli (`channels` de `POST /api/v1/push`) pour qu'elle y abonne aussi les activités qu'elle ouvre elle-même.
  Sans canal, repli sur les jetons d'activité. Les dates de `content-state` sont en secondes depuis le 1er janvier 2001
  (format de décodage d'ActivityKit), celles d'`aps` en secondes Unix.

- **messages** (type `alert`, `mutable-content`) : `el` porte `car` (la voiture dont on parle), `unplugged` (débranchée :
  l'extension annule l'alarme ; toujours faux pour un iPhone qui suit une autre voiture) et `ring` (l'extension pose une
  alarme qui sonne même en silencieux, seulement chez qui l'a allumée). Réglages de l'appareil dans `POST /api/v1/push` :
  `evening_alarm` (éteinte par défaut) et `other_cars` (messages des voitures qu'il ne suit pas).

Un jeton refusé par Apple (410, `BadDeviceToken`, `Unregistered`) est oublié. `chargeplan doctor --push` (avec
Docker : `docker compose exec chargeplan chargeplan doctor --push`) envoie la pastille et les widgets tout de suite à
chaque iPhone enregistré.

## Ensuite

- Les commandes de la montre en direct (elle passe aujourd'hui par l'iPhone).
