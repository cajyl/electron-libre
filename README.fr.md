<img src="docs/public/icone.png" width="96" alt="L'icône de l'appli : un colibri plié dans du papier blanc, sur fond bleu">

# Électron libre

[![Tests](https://github.com/cajyl/electron-libre/actions/workflows/tests.yml/badge.svg)](https://github.com/cajyl/electron-libre/actions/workflows/tests.yml)

**Ta voiture électrique, ton serveur, tes règles.** Un compagnon auto-hébergé qui anticipe la recharge au lieu de
te la faire subir : batterie et autonomie, trajets à venir, bornes en qui on peut avoir confiance (avec le vrai prix
pour *ta* voiture), sessions de charge, clim avant de partir, bilan du mois. Appli web, iPhone, Apple Watch et appli
dans la voiture (expérimentale) comprises.

*[English version](README.md)*

![L'appli iPhone : la voiture en charge, les bornes autour avec le vrai prix, les trajets à venir avec la batterie prévue, le bilan du mois](docs/public/apercu.png)

> **Version bêta.** Elle tourne tous les jours sur une seule voiture, un Scénic E-Tech 87 kWh, et nulle part
> ailleurs pour l'instant : attends-toi à des aspérités, et [dis-nous](https://github.com/cajyl/electron-libre/issues)
> ce qui casse chez toi. Renault et Dacia d'abord. Une autre marque t'intéresse ? Voir la
> [feuille de route](#feuille-de-route) : on la construit ensemble. L'appli iPhone est sur
> [TestFlight](https://testflight.apple.com/join/ByDgMtbc).

## Comment c'est né

Un samedi soir de décembre. 16 % de batterie, en famille à la campagne, à 100 km de la maison. La base nationale
annonce des bornes rapides au fast-food d'à côté : elles ont été démontées depuis des mois. La borne lente d'en face
démarre, puis délivre... 0 kW. L'appli officielle connaissait le % de batterie. Personne ne savait le reste.

Alors on a construit le reste. En 48 heures : un serveur complet qui surveille la voiture, lit l'agenda, note toutes
les bornes de France, transforme un tarif à la minute en vrai prix au kWh pour ta voiture, prévient la veille et dit
quand débrancher. Puis une appli web, une appli iPhone avec widgets et charge en direct, une appli Apple Watch, et
une appli Android Automotive pour l'écran de la voiture (expérimentale). Avec un binôme IA (Claude Code), assumé :
c'est aussi une vitrine de ce qu'une petite équipe peut livrer.

## Ce que ça fait

- **Être sûr que ça charge** : un signe par état, branchée, en charge avec les kW, ou « 0 kW ». Si le courant ne passe
  pas, ou s'arrête, tu es prévenu en quelques minutes, pas au petit matin.
- **L'heure limite de débranchement** : la borne est reconnue, l'objectif réglé (80 %, plus si un trajet l'exige), et
  tu sais quand venir avant les frais d'occupation ou les heures plus chères. Sur iPhone, une alarme peut sonner même
  en silencieux ; elle s'annule si la voiture est débranchée avant.
- **Batterie, autonomie, où est la voiture**, relevées toutes les 30 minutes (10 en charge), avec la météo à la
  voiture. Si la voiture n'est plus relevée (compte Renault pas encore relié, connexion à refaire environ tous les
  30 jours, Renault qui ne répond plus), l'appli le dit, avec quoi faire.
- **Les trajets à venir** : un [calendrier dédié](#le-calendrier-facultatif) (« Charge Voiture ») et deux questions
  discrètes, le *mode week-end* le vendredi matin et le *mode semaine* le dimanche soir, seulement sous 50 % et si
  rien n'est prévu. Ou note un trajet dans l'appli, jusqu'à un an à l'avance, et copie-le dans ton calendrier si tu
  veux. L'énergie de chaque trajet tient compte du froid, de la chaleur et de l'autoroute. Chaque trajet t'est rappelé
  la veille à 18 h, même si la batterie suffit ; si elle ne suffit pas, tu es prévenu, avec la solution. Les trajets
  s'enchaînent : chacun part de ce que laissent les précédents. Sur un trajet serré, « Si tu es juste » dit ce que
  rapporte chaque geste (rouler à 110, couper le chauffage), en points de batterie.
- **Des bornes fiables** : la base nationale ouverte (IRVE) avec l'état en direct, une note de fiabilité sur 100 avec
  ses raisons, les horaires, et **le prix pour ta voiture** (un tarif à 6 €/h à 7,4 kW, c'est 0,81 €/kWh, et c'est
  ce chiffre-là qui s'affiche). Tes bornes favorites en direct. Ton serveur garde l'histoire des pannes de chaque
  borne, dit les offres à conditions (nuit, appli, abonnement) et donne le numéro de l'assistance.
- **La limite de charge**, réglée du doigt sur la voiture, avec les km et l'heure de chaque palier, et celle qu'on te
  conseille d'après tes trajets.
- **La clim avant de partir** : « je pars à 8 h 10 », ou le *mode auto*, éteint tant que tu ne l'allumes pas dans
  l'appli, qui prépare la voiture avant chaque départ connu (seulement s'il fait assez froid ou chaud). Une invitation
  reçue dans ton agenda de tous les jours ne la lance jamais, et un événement annulé n'est plus un trajet. Jamais
  lancée d'un seul toucher. Des *programmes* pour les départs réguliers : une heure, des jours, la clim, la batterie
  voulue.
- **Retrouver la voiture** : sa position sur Google Maps, l'itinéraire à pied, les feux et le klaxon (pas encore
  essayés sur une vraie voiture).
- **Le bilan du mois** : ce que la recharge a vraiment coûté, la conso selon la température, ce qu'une voiture à
  essence aurait coûté, ce qui est à corriger. Prix TTC ou hors taxe. Tes recharges et tes trajets s'exportent en CSV.
- **Plusieurs voitures** sur un même serveur (8 au plus), essayé avec des voitures fictives seulement.
- **Les applis** : appli web (installable), iPhone (widgets, charge en direct, Face ID), Apple Watch
  (complications), Android Automotive (expérimentale : l'écran de la voiture, qui lit la batterie dans la voiture
  elle-même). Un téléphone se relie en scannant un QR code.
- **En direct, appli fermée** : les relevés se resserrent quand la voiture est éveillée ou roule (toutes les 5 min,
  30 min garée) ; trajet en direct sur l'écran verrouillé, la Dynamic Island, la montre et CarPlay, avec la seule
  ligne utile (arrivée avec combien de %, arrêt conseillé, borne fiable la plus proche, de quoi rentrer). Avec ta
  propre clé APNs (facultatif, `apns` dans `config.example.yaml`) : % de batterie en pastille sur l'icône, widgets et
  activités en direct poussés par le serveur. Commandes du Centre de contrôle et raccourcis Siri aussi. Chacun se
  coupe dans l'appli (Plus).

## Comment ça marche

```
 ta voiture ──(cloud Renault, API non officielle)──▶ ton serveur ◀──(API v1)── appli web, iPhone, montre, voiture
                                                         │
          données ouvertes : bornes (data.gouv.fr), état en direct, tarifs (QualiCharge),
          météo (Open-Meteo), adresses et itinéraires (IGN, OSRM), notifications (ntfy)
```

Un petit serveur (Python, FastAPI, SQLite) tourne chez toi, dans Docker : c'est le cerveau. Les applis ne font
qu'afficher et commander par son API (`docs/API.md`). Pas de cloud à nous : tes données restent sur ton serveur.

**Pourquoi un serveur, quand des applis s'installent en une minute ?** Pour que la connexion à ton compte Renault et les
positions de ta voiture restent chez toi, que les alertes partent même quand ton téléphone dort, et que tout le code
puisse se lire. Si tu n'as pas de machine à y consacrer, une appli toute faite te conviendra mieux.

## Démarrage rapide

Il te faut :

- une petite machine toujours allumée avec Docker (un NAS, un mini PC, un Raspberry Pi) ;
- [Tailscale](https://tailscale.com) sur cette machine et sur ton téléphone : c'est lui qui donne au serveur une
  adresse https, nécessaire à l'appli iPhone, qui n'accepte que le https (ton propre proxy HTTPS marche aussi) ;
- pour l'appli iPhone, un iPhone sous iOS 26 : rejoins la bêta publique sur [TestFlight](https://testflight.apple.com/join/ByDgMtbc), ou compile-la
  toi-même avec un Mac et Xcode 26 ([ios/README.md](ios/README.md)).

```bash
git clone https://github.com/cajyl/electron-libre && cd electron-libre
cp config.example.yaml config.yaml        # écris ton adresse dans home.address (obligatoire)
mkdir -m 700 data                         # avant Docker : sinon il crée data au nom de root et le serveur ne démarre pas
printf 'PUID=%s\nPGID=%s\n' "$(id -u)" "$(id -g)" > .env && chmod 600 .env   # le serveur tourne sous ton utilisateur
docker compose up -d --build
tailscale serve --bg 8080                 # https://<ta-machine>.<ton-tailnet>.ts.net, pour tes appareils seulement
```

Pas envie de la construire ? Une image pour amd64 et arm64 (Raspberry Pi, la plupart des NAS) est publiée à chaque
version : dans `docker-compose.yml`, remplace `build: .` par `image: ghcr.io/cajyl/electron-libre:latest`, puis lance
`docker compose up -d` sans `--build` (plus tard, `docker compose pull && docker compose up -d` pour mettre à jour).

<img src="docs/public/accueil.png" width="240" align="right" alt="Premier lancement de l'appli iPhone : scanner le QR code du serveur, ou essayer avec des données d'exemple">

Puis, dans cet ordre :

1. **Prends ton serveur.** Ouvre `https://<ta-machine>.<ton-tailnet>.ts.net` dans les 15 minutes qui suivent le
   démarrage et touche **C'est mon serveur** : ce navigateur devient le navigateur principal, sans clé à recopier,
   comme au premier lancement de Home Assistant. Le premier démarrage télécharge la base nationale des bornes
   (environ 130 Mo) en tâche de fond : l'onglet Bornes se remplit quelques minutes plus tard. Passé les 15 minutes,
   et tant que rien n'est relié : `docker compose restart`, puis recharge la page. Fais-le avant d'ouvrir un port
   ou de passer par un proxy : derrière eux, comme sur Docker Desktop ou un Synology, le serveur ne distingue pas
   Internet du réseau de la maison.
2. **Relie ta voiture** : `docker compose exec chargeplan chargeplan renault-login` (tes identifiants My Renault,
   puis le code reçu par e-mail ; ton mot de passe n'est jamais gardé). Si ton compte a plusieurs voitures, la commande
   demande laquelle ; ajoute les autres ensuite : `chargeplan voitures --ajouter compte`. La connexion est à refaire environ tous les 30 jours : l'appli te le dit.
3. **Règle les [notifications](#notifications)** : sans elles, aucun rappel ni alerte ne part.
4. **Relie ton iPhone** : **Plus › Appareils › Relier un iPhone**, puis vise le QR code avec l'appareil photo de
   l'iPhone : le téléphone reçoit sa propre clé, tu ne la tapes jamais. Un autre navigateur (un second ordinateur, le
   téléphone d'un proche) se relie par un lien à usage unique : **Relier un navigateur** ; allume « Navigateur
   principal » pour en avoir un second qui puisse lui aussi relier et retirer des appareils. Pas d'appli
   iPhone ? L'appli web s'installe sur l'écran d'accueil (Safari, Partager, « Sur l'écran d'accueil ») : copie le
   lien de **Relier un navigateur**, ouvre l'appli posée sur l'écran d'accueil et colle-le. Rien à régler pour
   l'adresse : le serveur retient celle par laquelle tu as ouvert l'appli web. Si l'iPhone refuse le QR code
   (« adresse pas chiffrée »), écris l'adresse https de ton serveur dans `api.public_url` de `config.yaml`, puis
   `docker compose restart`.
5. **Vérifie** : `docker compose exec chargeplan chargeplan doctor` contrôle tout et dit quoi régler.

Pas encore de voiture, ou simple curiosité ? Mets `vehicle.provider: demo` dans `config.yaml` : une Renault 5
d'exemple qui roule, se branche et charge toute seule, sans rien envoyer nulle part. Pas encore de serveur ? L'appli
iPhone a un mode démo avec des données d'exemple. Pas de Tailscale ? Remplace `127.0.0.1:8080:8080` par `8080:8080`
dans `docker-compose.yml` et ouvre `http://<adresse-de-la-machine>:8080` depuis la maison : l'appli web marche,
l'appli iPhone non (elle veut du https).

Les commandes de ce README se lancent dans le dossier du projet, sur le serveur. Hors Docker, la même commande sans
`docker compose exec chargeplan` (par exemple `chargeplan doctor`).

## Notifications

Sans ce réglage, **aucune notification ne part** : ni rappel du soir, ni heure limite de débranchement, ni alerte
quand il faut se reconnecter à Renault. Elles passent par [ntfy](https://ntfy.sh), libre et auto-hébergeable.

1. Installe l'appli ntfy sur ton téléphone (App Store, Google Play, F-Droid).
2. Choisis un nom de sujet long et imprévisible : `openssl rand -hex 16`.
3. Ajoute-le au fichier `.env`, à côté de `docker-compose.yml` : `CHARGEPLAN_NTFY_TOPIC=el-<le nom>`, puis
   `docker compose up -d`.
4. Dans l'appli ntfy, « S'abonner à un sujet », colle le même nom (`el-<le nom>`).
5. `docker compose exec chargeplan chargeplan doctor --notif` : une notification d'essai arrive, avec un bouton.

Les boutons des notifications (« Limiter à 80 % », « Pas cette fois »...) renvoient vers l'adresse https du serveur,
apprise quand tu ouvres l'appli web par cette adresse (sinon `api.public_url`) : ils portent une signature à usage
unique, jamais ta clé.

Sur ntfy.sh, le contenu des alertes passe chez eux et qui devine le sujet les lit : d'où le nom long. Mieux : ton
propre ntfy, fermé par un jeton (service `ntfy` en commentaire dans `docker-compose.yml`, réglages dans la
[documentation de ntfy](https://docs.ntfy.sh/config/)) ; dans `config.yaml`, `notify.ntfy_url: http://ntfy`, et dans
`.env`, `CHARGEPLAN_NTFY_TOKEN`. Pour que l'iPhone reçoive tout de suite les alertes de ton ntfy, règle-le avec
`upstream-base-url: https://ntfy.sh` : seul un identifiant de message passe par ntfy.sh, jamais le contenu.

Avec l'appli iPhone **et ta propre clé APNs** (équipe Apple payante, appli construite par toi : bloc `apns` de
`config.example.yaml`, [ios/README.md](ios/README.md)), les alertes écrites arrivent dans l'appli, avec des boutons qui
répondent sans l'ouvrir, et ntfy se tait. Les notifications d'Apple portent aussi la pastille de l'icône (le %), les
widgets et les activités en direct, tenus à jour appli fermée. La version TestFlight n'en reçoit pas de ton serveur (seul
un serveur qui a la clé de l'éditeur pourrait en envoyer) : garde ntfy pour tes alertes, l'appli se met à jour à
l'ouverture et en arrière-plan.

## Le calendrier (facultatif)

Un calendrier réservé à la voiture rend les trajets fiables : chaque événement est un trajet, même sans lieu (le lieu
se devine alors d'après le titre, sinon l'appli te le demande).

1. Dans Google Agenda (ou tout agenda qui donne une adresse iCal), crée un calendrier « Charge Voiture ».
2. Dans ses paramètres, « Intégrer l'agenda » : copie l'« Adresse secrète au format iCal » dans `.env`
   (`CHARGEPLAN_ICAL_URL=...`), et l'« ID de l'agenda » dans `agenda.calendar_id` de `config.yaml` (il sert au lien
   « Ajouter au calendrier » de l'appli web).
3. Garde `agenda.dedicated: true` (déjà dans l'exemple), puis `docker compose up -d`.

Ton agenda de tous les jours peut servir à la place, avec `agenda.dedicated: false` : seuls les événements avec un
lieu comptent, un événement annulé n'est pas un trajet, et une invitation reçue ne lance jamais la clim (qui connaît
ton adresse mail peut t'en envoyer).

## Poser la question à une IA (facultatif)

Une IA qui parle MCP (Claude, par exemple) peut répondre à « je peux aller à Chamrousse samedi ? » d'après ta vraie batterie, tes
trajets, les bornes et les prix. Elle tourne sur **ton** ordinateur : rien à ouvrir sur Internet.

1. Sur l'ordinateur où tourne ton IA, avec [uv](https://docs.astral.sh/uv/) :

   ```bash
   uv tool install "chargeplan[mcp] @ git+https://github.com/cajyl/electron-libre"
   ```

2. Dans l'appli web : *Plus › Appareils › Relier une IA*. Copie la commande et lance-la sur cet ordinateur.
3. Elle affiche ce qu'il faut donner à ton IA : une ligne pour Claude Code, quelques lignes de configuration pour Claude
   sur ordinateur.

Elle lit la batterie, les trajets, les bornes et les coûts du mois, et note trois choses : un trajet, le tarif d'une
borne, le prix que tu as payé. Elle ne peut **jamais** commander la voiture ni changer un réglage : sa clé n'ouvre rien
d'autre. Elle se retire au même endroit, d'un geste. Ce qu'elle lit part chez le fournisseur de cette IA.

## Itinéraires (OSRM, facultatif)

Les distances, durées et parts d'autoroute des trajets viennent d'[OSRM](https://project-osrm.org). Par défaut, son
serveur de démonstration public (`router.project-osrm.org`) : sans garantie, suffisant pour commencer (`doctor` le
signale). Pour ton propre OSRM, une fois, dans le dossier du projet (la préparation de la carte de France demande
beaucoup de mémoire et de disque, pas encore mesurés de notre côté) :

```bash
mkdir osrm && cd osrm
curl -LO https://download.geofabrik.de/europe/france-latest.osm.pbf
docker run --rm -t -v "$PWD:/data" ghcr.io/project-osrm/osrm-backend osrm-extract -p /opt/car.lua /data/france-latest.osm.pbf
docker run --rm -t -v "$PWD:/data" ghcr.io/project-osrm/osrm-backend osrm-partition /data/france-latest.osrm
docker run --rm -t -v "$PWD:/data" ghcr.io/project-osrm/osrm-backend osrm-customize /data/france-latest.osrm
cd ..
```

Puis décommente le service `osrm` de `docker-compose.yml`, écris `services.osrm_url: http://osrm:5000` dans
`config.yaml`, et `docker compose up -d`.

## Vérifier, mettre à jour, sauvegarder

- **Vérifier** : `docker compose exec chargeplan chargeplan doctor` contrôle tout (voiture, bornes, agenda,
  notifications, sauvegarde) et dit quoi régler. `--notif` envoie une notification d'essai, `--poll` relève la
  voiture pour de vrai.
- **Mettre à jour** : `git pull && docker compose up -d --build` ; la base se met à niveau toute seule.
  L'appli iPhone, elle, se met à jour par TestFlight : si elle dit que ton serveur est plus ancien, c'est cette commande.
- **Sauvegarde** : une copie vérifiée de la base chaque nuit dans `data/backups/` (14 jours et 8 dimanches), sans les
  bornes, que le serveur retélécharge. Elle est sur le même disque : `scripts/copie_base.py`, lancé chaque jour sur une
  autre machine, va la chercher et contrôle qu'elle s'ouvre. Garde aussi ailleurs `config.yaml`, `.env`,
  `data/renault.json` et `data/api_token`, et `mes_prix.yaml` si tu en as fait un. À plusieurs voitures, chacune a ses
  copies dans `data/voitures/<n>/backups/` : lance le programme une fois par voiture, chacune vers son dossier.
- **Restaurer** : `docker compose down`, puis
  `(umask 077; gunzip -c data/backups/electron-libre-AAAA-MM-JJ.sqlite.gz > data/chargeplan.sqlite)`, supprime
  `data/chargeplan.sqlite-wal` et `data/chargeplan.sqlite-shm`, puis `docker compose up -d` : les bornes reviennent en
  quelques minutes. Une autre voiture : pareil, de `data/voitures/<n>/backups/` vers `data/voitures/<n>/chargeplan.sqlite`.
- **Tailscale** : par défaut, la clé d'une machine expire au bout de 180 jours, et ce jour-là le serveur ne se joint
  plus. Dans la console de Tailscale, menu de cette machine, *Disable key expiry*.
- **Compte Renault** : la connexion est à refaire environ tous les 30 jours
  (`docker compose exec chargeplan chargeplan renault-login`) ; l'appli te le dit, et une notification aussi.
- **Navigateur principal perdu** (données du navigateur effacées) : depuis un autre navigateur principal, relies-en
  un nouveau ; sinon, sur le serveur, `docker compose exec chargeplan chargeplan welcome --reopen`, puis
  `docker compose restart`, et ouvre l'appli web dans les 15 minutes. L'ancien navigateur principal est retiré, les
  iPhone restent reliés.

## Si Renault coupe l'accès

C'est arrivé plusieurs fois en 2026, à toutes les applis de ce genre. Les bornes, les prix, les trajets, les rappels et
le bilan continuent. Il manque le % : écris-le toi-même dans l'appli web (onglet Voiture, bouton de l'éclair ;
le champ apparaît après trois relevés ratés), ou par
`docker compose exec chargeplan chargeplan set-soc 62`. Si la coupure dure, mets `vehicle.provider: manual` dans
`config.yaml`. Tu peux aussi demander à Renault les données de ta voiture (règlement européen sur les données, *Data
Act*) : un fichier, sans commandes à distance.

## Partir

Tes données sont à toi : exporte-les (Bilan, *Exporter*), ou garde `data/`, une base SQLite ouverte. Rien n'est effacé
tout seul : les positions de la voiture restent tant que tu gardes la base. Pour tout effacer : `docker compose down`,
puis supprime le dossier du projet (`data/`, `config.yaml`, `.env`) et ses copies. Pense à changer l'adresse secrète de
ton calendrier, à te désabonner du sujet ntfy, et à changer ton mot de passe My Renault si tu veux fermer la connexion.

## Sécurité et vie privée

- **Fermé par défaut.** Le serveur crée une clé longue et aléatoire au premier lancement, et toutes les routes
  exigent une clé. Le conteneur n'écoute que la machine elle-même : on le joint par Tailscale (ou WireGuard, ou un
  proxy HTTPS). L'ouvrir au réseau de la maison tient en une ligne de `docker-compose.yml`, à toi de voir.
- **Premier lancement sans clé à recopier**, sur un serveur vierge seulement (aucun navigateur ni appareil relié, clé
  principale jamais servie) : le premier navigateur qui l'ouvre en devient le propriétaire, dans les 15 minutes après
  le démarrage, et depuis un réseau privé (maison ou Tailscale ; ce qu'un tunnel ou Tailscale Funnel relaie depuis
  Internet est refusé). Ensuite, l'accueil est fermé pour de bon. Derrière un proxy, ou sur un Docker qui masque
  l'adresse des appelants (Docker Desktop, Synology), le serveur ne distingue pas Internet du réseau local : ouvre
  l'appli web avant d'exposer quoi que ce soit.
- **Chaque appareil a sa clé**, donnée une seule fois par un QR code ou un lien à usage unique (10 minutes), rangée
  dans le trousseau de l'iPhone, retirée d'un geste. Seuls les navigateurs principaux (ou la clé principale du
  serveur) relient ou retirent des appareils. Le serveur n'en garde que l'empreinte. L'appli iPhone refuse d'envoyer
  une clé en clair, sauf vers une adresse Tailscale.
- **Les boutons des notifications** portent une signature pour ce seul geste, valable 36 heures et une seule fois ;
  jamais la clé. Sur ntfy.sh public, prends un sujet long et imprévisible, ou mieux, ton propre ntfy avec un jeton.
- **Ton mot de passe Renault n'est jamais gardé** : il est échangé contre un jeton, rangé dans un fichier que seul
  le serveur peut lire.
- **Garde-fous** : les essais de clé ratés sont freinés, les commandes de la voiture (klaxon, feux, clim) espacées
  de 20 s, la taille des requêtes bornée, et les dépendances figées avec leurs empreintes dans l'image Docker.
- **Aucune donnée ne part chez l'éditeur** : ni compte, ni statistiques, ni rapports de plantage. Ce qui va où,
  service par service : [PRIVACY.md](PRIVACY.md).
- **Une IA a sa propre clé**, qui n'ouvre qu'une vue faite pour elle : ni commande de la voiture, ni réglage, ni adresse
  de la maison, ni position exacte, ni plaque, ni numéro de série, et le texte des invitations reçues n'est pas transmis.
- Une faille ? Voir [SECURITY.md](SECURITY.md).

## Limites, en toute franchise

- **Renault et Dacia seulement pour l'instant**, par [renault-api](https://github.com/hacf-fr/renault-api), une
  bibliothèque non officielle. Profils pour la Zoe, la Twingo, la Mégane, le Scénic, les R5 et R4 et la Spring, chaque
  valeur sourcée dans [docs/PROFILS-SOURCES.md](docs/PROFILS-SOURCES.md), choisis tout seuls d'après le modèle de la
  voiture et la batterie mesurée sur son historique de charges ; les boutons suivent ce que Renault accepte pour chaque
  modèle. Seul le Scénic E-Tech 87 kWh a été essayé sur une vraie voiture : **testeurs bienvenus** pour les autres
  (ouvre une issue). Renault a modifié son API privée plusieurs fois en 2026 : elle peut casser du jour au lendemain, et
  s'en servir est ton choix et ta responsabilité au regard des conditions de My Renault (usage personnel et non
  commercial). Aucun lien avec Renault.
- **Plusieurs voitures** (`chargeplan voitures`) : essayé avec des voitures fictives seulement ; l'appli de la voiture
  ne connaît que la première.
- **L'appli de la voiture (Android Automotive) est expérimentale** : essayée dans l'émulateur seulement, jamais dans
  une vraie voiture, et il lui faut une adresse du serveur joignable hors de Tailscale. **Feux et klaxon** : boutons
  faits d'après la table de renault-api, pas encore essayés sur une voiture.
- **CarPlay** : pas d'appli CarPlay ; iOS 26 y affiche de lui-même les activités en direct de l'appli iPhone (pas
  encore vu dans une voiture).
- **Données centrées sur la France** (base nationale des bornes, tarifs, interface en français).
- **Appli iPhone en bêta publique** sur [TestFlight](https://testflight.apple.com/join/ByDgMtbc), pas encore sur l'App Store ; ou à compiler soi-même
  avec un Mac et Xcode 26 ([ios/README.md](ios/README.md)). Dans les deux cas, il lui faut un iPhone sous iOS 26 et
  Tailscale (ou une adresse https) entre l'iPhone et le serveur. L'appli de la voiture n'est pas encore sur Google
  Play : à compiler soi-même ([android/README.md](android/README.md)).
- **Pas encore d'appli Android pour le téléphone** : l'appli web s'installe sur Android depuis Chrome (*Ajouter à
  l'écran d'accueil*), avec les notifications par l'appli ntfy. Une appli Android native est à venir, comme l'appli
  de la voiture sur Google Play.

## Feuille de route

- L'App Store ; l'appli de la voiture par une piste de test Google Play ; CarPlay.
- Une appli Android pour le téléphone, avec ses widgets.
- **D'autres marques** : si tu roules en autre chose et que tu veux qu'elle soit prise en charge, ouvre une issue.
  Je suis partant pour la construire avec toi : il me faudra tes retours et quelques essais sur ta voiture.
- L'interface en anglais.
- Apprendre tes heures de départ habituelles, pour que la voiture soit prête sans rien demander.
- **Tes retours font les prochaines versions** : issues et idées bienvenues, toutes sont lues.

## Crédits

Construit par **Augustin** ([cajyl](https://github.com/cajyl)), édité par **Cape Pebble**, dans le cadre du lab
cajyl : des projets offerts pour montrer ce qu'on sait construire.

Merci à [renault-api](https://github.com/hacf-fr/renault-api), [data.gouv.fr](https://www.data.gouv.fr) (IRVE),
QualiCharge, OpenStreetMap, Open-Meteo, IGN Géoplateforme, OSRM, [data.economie.gouv.fr](https://data.economie.gouv.fr)
(prix des carburants) et ntfy. Licences et dates des données : *Plus › Sources et licences*.

Sous [licence MIT](LICENSE). Renault et Scénic sont des marques de Renault ; ce projet n'a aucun lien avec Renault,
qui ne l'a ni approuvé ni soutenu.
