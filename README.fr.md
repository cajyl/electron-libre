# Électron libre

**Ta voiture électrique, ton serveur, tes règles.** Un compagnon auto-hébergé qui anticipe la recharge au lieu de
te la faire subir : batterie et autonomie, trajets à venir, bornes en qui on peut avoir confiance (avec le vrai prix
pour *ta* voiture), sessions de charge, clim avant de partir, bilan du mois. Appli web, iPhone, Apple Watch et appli
dans la voiture comprises.

*[English version](README.md)*

![L'appli iPhone : la voiture en charge, les bornes autour avec le vrai prix, les trajets à venir avec la batterie prévue, le bilan du mois](docs/public/apercu.png)

> Renault d'abord (construit et essayé sur un Scénic E-Tech 87 kWh). Une autre marque t'intéresse ? Voir la
> [feuille de route](#feuille-de-route) : on la construit ensemble.

## Comment c'est né

Un samedi soir de décembre. 16 % de batterie, en famille à la campagne, à 100 km de la maison. La base nationale
annonce des bornes rapides au fast-food d'à côté : elles ont été démontées depuis des mois. La borne lente d'en face
démarre, puis délivre... 0 kW. L'appli officielle connaissait le % de batterie. Personne ne savait le reste.

Alors on a construit le reste. En 48 heures : un serveur complet qui surveille la voiture, lit l'agenda, note toutes
les bornes de France, transforme un tarif à la minute en vrai prix au kWh pour ta voiture, prévient la veille et dit
quand débrancher. Puis une appli web, une appli iPhone avec widgets et charge en direct, une appli Apple Watch, et
une appli Android Automotive qui tourne sur l'écran de la voiture. Avec un binôme IA (Claude Code), assumé : c'est
aussi une vitrine de ce qu'une petite équipe peut livrer.

## Ce que ça fait

- **Batterie, autonomie, où est la voiture**, relevées toutes les 30 minutes (10 en charge), avec la météo à la
  voiture.
- **Les trajets à venir** : un calendrier dédié (« Charge Voiture ») et deux questions discrètes, le *mode week-end*
  le vendredi matin et le *mode semaine* le dimanche soir, seulement sous 50 % et si rien n'est prévu. L'énergie de
  chaque trajet tient compte du froid, de la chaleur et de l'autoroute ; tu es prévenu la veille, avec la solution.
- **Des bornes fiables** : la base nationale ouverte (IRVE) avec l'état en direct, une note de fiabilité sur 100 avec
  ses raisons, les horaires, et **le prix pour ta voiture** (un tarif à 6 €/h à 7,4 kW, c'est 0,81 €/kWh, et c'est
  ce chiffre-là qui s'affiche). Tes bornes favorites en direct. Quel pass sortir, et où.
- **Les sessions de charge** : la borne est reconnue, l'objectif réglé (80 %, plus si un trajet l'exige), et tu as
  **l'heure limite de débranchement** avant les frais d'occupation ou les heures plus chères.
- **La clim avant de partir** : le *mode auto* prépare la voiture avant chaque départ connu (seulement s'il fait
  assez froid ou chaud), ou « je pars à 8 h 10 ». Jamais lancée d'un seul toucher.
- **Retrouver la voiture** : feux, klaxon, itinéraire à pied. La limite de charge depuis le poignet.
- **Le bilan du mois** : ce que la recharge a vraiment coûté, la conso selon la température, ce qui a marché, ce
  qui est à corriger.
- **Les applis** : appli web (installable), iPhone (widgets, charge en direct, Face ID), Apple Watch
  (complications), Android Automotive (l'écran de la voiture, qui lit la batterie dans la voiture elle-même). Un
  téléphone se relie en scannant un QR code.
- **En direct, appli fermée** : les relevés se resserrent quand la voiture est éveillée ou roule (toutes les 5 min,
  30 min garée) ; trajet en direct sur l'écran verrouillé, la Dynamic Island, la montre et CarPlay, avec la seule
  ligne utile (arrivée avec combien de %, arrêt conseillé, borne fiable la plus proche, de quoi rentrer). Avec ta
  propre clé APNs (facultatif, `apns` dans `config.example.yaml`) : % de batterie en pastille sur l'icône, widgets et
  activités en direct poussés par le serveur. Commandes du Centre de contrôle et raccourcis Siri aussi. Chaque
  réglage se coupe dans les réglages de l'iPhone.

## Comment ça marche

```
 ta voiture ──(cloud Renault, API non officielle)──▶ ton serveur ◀──(API v1)── appli web, iPhone, montre, voiture
                                                         │
          données ouvertes : bornes (data.gouv.fr), état en direct, tarifs (QualiCharge),
          météo (Open-Meteo), adresses et itinéraires (IGN, OSRM), notifications (ntfy)
```

Un petit serveur (Python, FastAPI, SQLite) tourne chez toi, dans Docker : c'est le cerveau. Les applis ne font
qu'afficher et commander par son API (`docs/API.md`). Pas de cloud à nous : tes données restent sur ton serveur.

## Démarrage rapide

Il te faut une petite machine toujours allumée avec Docker (un NAS, un mini PC, un Raspberry Pi) et, idéalement,
[Tailscale](https://tailscale.com) dessus et sur ton téléphone.

```bash
git clone https://github.com/cajyl/electron-libre && cd electron-libre
cp config.example.yaml config.yaml        # ta maison, la puissance AC de ta voiture
docker compose up -d
docker compose exec chargeplan chargeplan renault-login   # code par e-mail ; ton mot de passe n'est jamais gardé
tailscale serve --bg 8080                                 # https://<machine>.<tailnet>.ts.net, pour tes appareils seulement
```

<img src="docs/public/accueil.png" width="240" align="right" alt="Premier lancement de l'appli iPhone : scanner le QR code du serveur, ou essayer avec des données d'exemple">

Ouvre cette adresse dans les 15 minutes qui suivent le démarrage du serveur : il te propose d'en faire le tien
(**C'est mon serveur**), sans clé à recopier, comme au premier lancement de Home Assistant. Puis **Plus › Appareils ›
Relier un iPhone**, et vise le QR code avec l'appareil photo de l'iPhone : le téléphone reçoit sa propre clé, tu ne la
tapes jamais. Un autre navigateur (un second ordinateur, le téléphone d'un proche) se relie par un lien à usage
unique : **Relier un navigateur**. Passé les 15 minutes ? Redémarre le conteneur. Pas encore de voiture, ou simple curiosité ? Mets `vehicle.provider: demo` dans `config.yaml` : une Renault 5
d'exemple qui roule, se branche et charge toute seule, sans rien envoyer nulle part. La base nationale des bornes se
télécharge d'elle-même au premier démarrage. Pas encore de serveur ? L'appli iPhone a
un mode démo avec des données d'exemple. Les notifications passent par
[ntfy](https://ntfy.sh) (auto-hébergeable).

## Sécurité et vie privée

- **Fermé par défaut.** Le serveur crée une clé longue et aléatoire au premier lancement, et toutes les routes
  exigent une clé. Le conteneur n'écoute que la machine elle-même : on le joint par Tailscale (ou WireGuard, ou un
  proxy HTTPS). L'ouvrir au réseau de la maison tient en une ligne de `docker-compose.yml`, à toi de voir.
- **Premier lancement sans clé à recopier** : le premier navigateur qui ouvre un serveur neuf en devient le
  propriétaire, seulement dans les 15 minutes après le démarrage, une seule fois, et depuis un réseau privé (maison ou
  Tailscale ; ce qu'un tunnel ou Tailscale Funnel relaie depuis Internet est refusé). Fais-le avant d'exposer quoi
  que ce soit.
- **Chaque appareil a sa clé**, donnée une seule fois par un QR code ou un lien à usage unique (10 minutes), rangée
  dans le trousseau de l'iPhone, retirée d'un geste. Seul le navigateur principal (ou la clé principale du serveur)
  relie ou retire des appareils. Le
  serveur n'en garde que l'empreinte. L'appli iPhone refuse d'envoyer une clé en clair, sauf vers une adresse
  Tailscale.
- **Les boutons des notifications** portent une signature pour ce seul geste, valable 36 heures et une seule fois ;
  jamais la clé. Sur ntfy.sh public, prends un sujet long et imprévisible, ou mieux, ton propre ntfy avec un jeton.
- **Ton mot de passe Renault n'est jamais gardé** : il est échangé contre un jeton, rangé dans un fichier que seul
  le serveur peut lire.
- **Garde-fous** : les essais de clé ratés sont freinés, les commandes de la voiture (klaxon, feux, clim) espacées
  de 20 s, la taille des requêtes bornée, et les dépendances figées avec leurs empreintes dans l'image Docker.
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
- **Données centrées sur la France** (base nationale des bornes, tarifs, interface en français).
- Les applis iPhone et voiture ne sont pas encore sur les boutiques : à compiler soi-même pour l'instant
  (`ios/README.md`, `android/README.md`).
- **Pas encore d'appli Android pour le téléphone** : l'appli web s'installe sur Android depuis Chrome (*Ajouter à
  l'écran d'accueil*), avec les notifications par l'appli ntfy. Une appli Android native est à venir, comme l'appli
  de la voiture sur Google Play.

## Feuille de route

- TestFlight puis l'App Store ; l'appli de la voiture par une piste de test Google Play ; CarPlay.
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
QualiCharge, OpenStreetMap, Open-Meteo, IGN Géoplateforme, OSRM et ntfy.

Sous [licence MIT](LICENSE). Renault et Scénic sont des marques de Renault ; ce projet n'a aucun lien avec Renault,
qui ne l'a ni approuvé ni soutenu.
