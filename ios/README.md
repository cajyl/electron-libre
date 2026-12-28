# Électron libre pour iPhone et Apple Watch

Appli native SwiftUI (iOS 26 et plus, watchOS 11 et plus) qui affiche et commande, rien de plus : ton serveur reste
le cerveau, par l'API v1 (`docs/API.md`). Aucune donnée de la voiture n'est calculée sur le téléphone.

Elle s'installe par [TestFlight](https://testflight.apple.com/join/ByDgMtbc), l'essai public d'Apple, ou se compile (voir « Construire » : un Mac avec
Xcode 26). Dans les deux cas : un iPhone sous iOS 26, et Tailscale (ou une adresse https) entre l'iPhone et le serveur.

## Ce qu'elle fait

Cinq onglets, comme l'appli web : un sujet par onglet, et un dernier onglet **Plus** plutôt qu'un menu caché.

- **Voiture** (un seul écran) : la météo à la voiture, la voiture, gros %, autonomie, ligne de lumière avec la limite
  de charge, mot du jour ou, pendant une charge, sa carte (cible, heure, puissance, heure limite de débranchement et sa
  raison) ; commandes Clim, Limite (un cadran, sur la voiture) et Retrouver (position, Google Maps, feux et klaxon, ces deux
  derniers jamais essayés sur une vraie voiture), **chacune avec son état dessous** (« 12 °C dedans », « 80 % »,
  « vue il y a 38 min ») ; puis ta borne, le prochain trajet, le mois et le compteur. Une information ne s'affiche
  qu'à un endroit (22/12/2026) : l'état de la charge, la limite et la température étaient écrits deux ou trois fois. Si le serveur ne relève plus la voiture (compte Renault pas encore relié, connexion à refaire
  environ tous les 30 jours, Renault qui limite ou ne répond plus), un bandeau le dit, avec quoi faire.
- **Limite de charge** (bouton Limite, 22/12/2026, `LimitSheet.swift`) : elle se règle sur la voiture, le doigt n'importe où dessus. Pleine lumière :
  ce qu'elle a ; plus sourde : ce qu'elle prendra. Dessous, les zones Quotidien et Trajet, les km et l'heure du palier, et la limite conseillée.
  Rien ne part avant le bouton. Avec un serveur d'avant, le réglage marche sans l'heure.
- **Bornes** : carte Apple Plans **plein écran et tiroir à trois crans**, comme Plans (22/12/2026) : tes favorites,
  puis celles d'à côté, de la plus proche à la plus loin ; filtres Libres, Puissance (24, 50, 100 kW et plus), Prix et
  Ordre (22/12/2026). **Une pastille devant chaque borne : allumée, une prise est libre ; éteinte, aucune**
  (voir « Le style », `PlugBadge`) ; le détail est dans la fiche. « Chercher ici » quand tu déplaces la carte (rayon de
  ce qu'elle montre), puis la flèche pour revenir à la voiture ; une fiche par borne (fiabilité et raisons, durée et
  coût jusqu'à 80 %, horaires, **Y aller** dans Plans, rang de favorite, **Mon tarif**, « Tu es devant ? » pour dire
  son état). La liste se relit seule toutes les 2 min. **L'âge de l'état des prises est dit** (24/12/2026) : en tête du tiroir et dans
  la fiche (« vues il y a 12 min ») ; passé une heure, la prise n'est plus dite libre ni occupée (« état d'il y a 3 h »), et la fiche fait
  relire l'état à son ouverture s'il a plus de 5 min. La fiche donne aussi, quand le serveur les connaît, les **offres sous condition**
  (allumées si elles valent maintenant, le prix affiché ne change pas), **Appeler l'assistance** et **Voir les avis**.
- **Trajets** : les grands trajets à venir et leur verdict (« Sans arrêt », « Prête au départ », « Un arrêt », « Charger avant »), puis la
  batterie prévue sur sept jours et le moment de recharger. **+** note un trajet (adresse proposée pendant la frappe,
  lieux gardés, jour et heure jusqu'à un an à l'avance, aller-retour) ; toucher un trajet le modifie, ou précise le lieu
  d'un événement du calendrier. **Ajouter au calendrier** (à la création ou après, facultatif) pose l'événement directement dans
  le calendrier relié au serveur, retrouvé par son nom (`CalendarBook`) : iOS ne laisse choisir un calendrier d'avance
  qu'avec l'accès complet, demandé à la première case cochée ; l'appli n'en lit que la liste. Sans cet accès, la fiche
  d'événement d'iOS s'ouvre, déjà remplie (`CalendarEditor`), et le calendrier se choisit dedans. Dans « Charge
  Voiture », l'événement fait ensuite foi : le serveur le reconnaît à sa note et ne compte pas le trajet deux fois.
  L'écran dit ce qui se passe **dans tous les cas** (noté, rappel la veille avec sa date, alerte de batterie :
  `TripPromises`, d'après `alerts` du serveur, donc jamais une promesse fausse), puis le calendrier **en plus**.
- **Programmes** (dans Trajets, 22/12/2026, `ProgramsView.swift`) : les départs réguliers, présentés comme les alarmes d'iOS (grande heure, jours,
  interrupteur). La feuille dit ce qui se passera vraiment, réglages du serveur compris. Absents avec un serveur d'avant : la section ne s'affiche pas.
  Aussi depuis la clim : « Souvent à cette heure ? En faire un programme ».
- **Bilan** : un mois, coût, km, conso, coût aux 100 km (seulement ce qui est connu), recharges, conso selon la température, ce qui a marché et ce qui est à
  corriger. Toucher une recharge : où c'était, et ce que tu as payé. Les mêmes kilomètres avec une voiture à essence, et
  **Exporter** (recharges ou trajets, en CSV) par la feuille de partage d'iOS ; le fichier est effacé quand elle se ferme (24/12/2026).
- **Plus** (à la manière des Réglages d'iOS) : serveur, ma voiture, mes lieux, mes tarifs, notifications par thème,
  stationnement, Face ID, et **Sources et licences** (la liste que donne le serveur : d'où viennent les données, sous quelle licence).
- **Tout se fait dans l'appli** (22/12/2026), y compris répondre à un rappel : les notifications ouvrent l'appli
  (`electronlibre://open?path=...`, réglage « Ouvrir les rappels dans l'appli » de Plus ;
  appli verrouillée par Face ID : le lien attend le déverrouillage). Restent dehors : Plans et
  Google Maps pour conduire, et relier un appareil, réservé au navigateur principal.
- **Bandeau de charge** au-dessus des onglets pendant une charge (le bandeau natif d'iOS 26.1, comme le mini-lecteur
  de Musique).
- **Est-ce que ça charge vraiment ?** (22/12/2026) : la voiture se remplit de lumière jusqu'à son %, à l'aplomb de la
  jauge, et une onde la parcourt, seulement quand le courant passe ; en haut à droite, la vitesse du moment (« 6,8 kW »).
  Branchée sans courant : la voiture reste éteinte, « 0 kW » et un éclair rouge barré. La même chose dans le bandeau,
  la feuille de charge, les widgets, l'activité en direct et la montre.
- **Sûr que ça charge** (22/12/2026) : un seul endroit décide (`Shared/ChargePhase.swift`), tous les écrans le suivent.
  La voiture en bleu et l'éclair ne s'allument que si elle dit qu'elle charge et que la nouvelle est récente (la jauge
  de la batterie, elle, reste bleue : c'est un niveau).

  | État | Signe | Couleur |
  |---|---|---|
  | Branchée, attend le courant | prise | blanc |
  | En charge | éclair, vitesse, voiture qui se remplit | bleu |
  | Ne charge pas | éclair barré, « 0 kW » | rouge |
  | Sans nouvelle de la voiture | point d'interrogation | orange |
  | Programmée, terminée | horloge, coche | blanc |

- **Mes bornes** sur l'écran Voiture et en widget (moyen, grand, bouton pour relire) : ce qui est libre, d'un coup d'œil.
- **Widgets** (écran d'accueil et écran verrouillé) et **charge en direct** (écran verrouillé, Dynamic Island). Le widget
  Batterie se cerne de bleu pendant une charge ; un appui long sur l'icône de l'appli la remplace par lui.
- **La clim ne part jamais d'un seul toucher** : une feuille avec la température, « Lancer », « Arrêter », et
  « Prépare-la pour un départ » (« je pars à 8 h 10 »). Le *mode auto*, éteint tant que tu ne l'allumes pas, la
  prépare avant chaque départ connu (une invitation reçue dans un agenda de tous les jours ne la lance jamais).
  L'état affiché est celui qu'on peut affirmer : la voiture ne dit l'état de sa clim qu'à ses moments.
- **Alarme pour débrancher** (23/12/2026, `App/UnplugAlarm.swift`, AlarmKit d'iOS 26) : éteinte tant qu'on ne l'allume pas
  (feuille de la charge, ou Plus › Notifications), avec la question d'iOS. Elle sonne à l'heure du rappel ou de la limite,
  même en silencieux et avec un mode Concentration, avec « Dans 10 min ». **Voiture débranchée avant : elle ne sonne pas**, et
  l'appli l'écrit sous l'interrupteur. L'annulation passe par l'extension `Messages/` (`com.cajyl.electronlibre.messages`), qu'iOS
  lance à chaque message reçu, appli fermée comprise : le message « Débranchée » se termine alors par « L'alarme de 7 h 45 est
  annulée. » Les messages de l'appli doivent être autorisés. Un réveil discret ne suffit pas : iOS le retient (mesuré
  le 23/12/2026). `xcrun simctl push` ne lance pas l'extension : essayer avec un vrai envoi d'Apple.
- **Alarme pour aller charger** (Plus, 23/12/2026) : éteinte tant qu'on ne l'allume pas. Le soir, à l'heure choisie (20 h par
  défaut), si la voiture n'est pas branchée et qu'elle devrait l'être, le message du serveur porte `el.ring` et
  l'extension pose une alarme d'iOS qui sonne deux secondes plus tard, en silencieux et appli fermée comprises
  (`Alarme/ChargeAlarm.swift`). Un seul bouton, « Arrêter » ; « Dans 1 h » est sur la notification. « Essayer l'alarme » passe
  par le même chemin.
- **Plusieurs voitures** (23/12/2026, `GarageView.swift`) : à partir de deux, l'appli s'ouvre sur le **garage**, une carte par
  voiture ; un toucher et toute l'appli ne parle que d'elle. Le bouton aux deux voitures, sur chaque onglet, passe à une
  autre sans changer d'écran ou revient au garage. **« Ma voiture »** (Plus › Voitures suivies) est celle des widgets, de
  l'îlot, de la pastille, des alarmes, de Siri et de la montre ; regarder l'autre ne les change pas. Un message nomme sa
  voiture et l'ouvre directement. Avec une seule voiture, rien de tout cela n'apparaît. Ajouter ou retirer une voiture se
  fait dans l'appli web, sur le navigateur principal. Essai : mode démo avec `demoDuo` (voir « Essais », plus bas).
- **Prix hors taxe** (Plus, 23/12/2026) : pour une société qui récupère la TVA. Le réglage vit sur le serveur, le même partout ;
  tout prix passe par `Fmt.eur` (`Prices`, dans `Shared/Look.swift`) et dit « HT ». Ce qu'on saisit reste TTC et le dit.
- **Mode démo** (« Essayer avec des données d'exemple ») : une charge en cours, données fictives, aucun appel réseau. Ton serveur et sa
  clé sont gardés de côté : « Quitter la démo » y revient, sans rien relier de nouveau (24/12/2026).
- **Un chiffre a une heure** (24/12/2026) : l'écran ouvert se relève toutes les 60 s, 30 s pendant une charge, 20 s après un échec. Sans
  réponse, le dernier relevé reste, daté (« Sans nouvelle depuis hier 15 h 26 »), éteint, et l'échec est dit en haut de l'écran.

## La montre

- Elle passe **par l'iPhone** (WatchConnectivity) : pas de réseau privé à configurer sur la montre, rien d'exposé
  sur Internet. L'iPhone lui envoie chaque nouveau résumé et transmet ses commandes au serveur.
- Gros %, ligne de lumière, autonomie, ce qui compte maintenant ; Clim (avec confirmation), Limite, Retrouver.
- Complications : cercle, rectangle, ligne et coin du cadran.
- iPhone loin ou éteint : la montre garde le dernier état et ne commande rien.
- L'iPhone change de serveur : la montre oublie la voiture d'avant et garde l'heure de cet oubli (`WatchMail`) ; un résumé
  plus ancien, encore en route, n'y revient pas (24/12/2026).

## Relier l'iPhone à ton serveur

1. Ouvre l'appli web de ton serveur dans un navigateur, **par son adresse https** (`tailscale serve`, voir le README
   principal). Serveur neuf : elle te propose d'en faire le tien (**C'est mon serveur**, dans les 15 minutes après
   son démarrage), sans clé à recopier. Puis **Plus › Appareils › Relier un iPhone** (secours, sur le serveur :
   `docker compose exec chargeplan chargeplan pair`, ou `chargeplan pair` hors Docker). Un QR code s'affiche, valable
   10 minutes, une seule fois. L'appli web ouverte sur l'iPhone lui-même propose « Cet iPhone : ouvrir dans
   l'appli », sans QR code.
2. Vise-le avec l'appareil photo de l'iPhone (ou « Scanner le QR code » dans l'appli). L'appli demande de confirmer
   l'adresse du serveur, puis reçoit **sa propre clé**, rangée dans le trousseau de l'iPhone.
3. C'est tout. L'appareil apparaît dans **Plus › Appareils**, d'où il se retire d'un geste.

La clé est rangée avec l'adresse du serveur qui l'a donnée (protocole, nom, port) : l'appli ne l'envoie à aucun autre
(`Server.Secret`, 24/12/2026). Relier un autre serveur fait d'abord taire l'ancien : il n'écrit plus à cet iPhone. Une réponse
encore en route quand la clé ou l'adresse change est jetée à l'arrivée (`API.isCurrent`, contrôlé dans `API.send`) ; tout ce qui
s'écrit après une attente (cache, montre, alarmes, photo) se contrôle de nouveau juste avant d'écrire.

Le serveur doit être joignable par l'iPhone : le plus simple et le plus sûr est [Tailscale](https://tailscale.com)
sur le serveur et sur l'iPhone. L'appli n'accepte que le HTTPS, sauf vers une adresse Tailscale en chiffres
(100.x.y.z, déjà chiffrée par Tailscale) et vers la machine elle-même (simulateur, pendant le développement) ; côté iOS, c'est
l'exception `100.64.0.0/10` de `project.yml`, sans quoi il refuse l'adresse avant même que l'appli l'essaie.
Rien de ce que répond le serveur n'est écrit sur l'iPhone en dehors du dernier résumé (session sans cache, `Net.session`).
L'adresse du QR code est celle par laquelle tu as ouvert l'appli web (le serveur la retient) : si l'iPhone la
refuse (« adresse pas chiffrée »), écris l'adresse https de ton serveur dans `api.public_url` de `config.yaml`, puis
`docker compose restart`.

## Construire

Il faut un Mac avec Xcode 26 ou plus, un iPhone sous iOS 26 ou plus, et un compte Apple dans Xcode (Settings,
Accounts) : une équipe gratuite suffit pour l'essayer sur ton iPhone.

```bash
brew install xcodegen   # une fois
cd ios
cp Config/Signing.local.xcconfig.example Config/Signing.local.xcconfig
```

Puis, dans `Config/Signing.local.xcconfig`, les trois lignes de l'exemple :

1. `DEVELOPMENT_TEAM` : l'identifiant de ton équipe Apple (Xcode, Settings, Accounts ; ou developer.apple.com,
   Membership).
2. `EL_BUNDLE_ID` : **obligatoire**, un identifiant d'appli à toi, par exemple `com.tonnom.electronlibre`
   (`com.cajyl.electronlibre` appartient déjà à une autre équipe : Xcode le refuserait). Les widgets, la montre, le
   groupe d'applis et le trousseau en dérivent tout seuls.
3. `EL_PUSH_VARIANT = -sans-push` : l'appli sans les notifications d'Apple. Obligatoire avec une équipe gratuite
   (elle n'a pas le droit « Push Notifications »), conseillé pour commencer. Retire cette ligne seulement avec une
   équipe payante et une clé APNs posée sur ton serveur (voir « Sans ouvrir l'appli »).

```bash
xcodegen generate
open ElectronLibre.xcodeproj
```

Avec une équipe gratuite : l'appli est à réinstaller tous les 7 jours, pas de pastille ni d'activités tenues à jour
appli fermée ; tout le reste marche (pas encore essayé avec une équipe gratuite : ouvre une issue si quelque chose
coince).

`ElectronLibre.xcodeproj`, `Config/Generated/` et `Config/Signing.local.xcconfig` ne sont pas versionnés.

En ligne de commande :

```bash
xcodebuild -project ElectronLibre.xcodeproj -scheme ElectronLibre -configuration Debug SWIFT_OPTIMIZATION_LEVEL=-O \
  -destination 'id=IDENTIFIANT_IPHONE' -derivedDataPath build/DerivedData \
  -allowProvisioningUpdates -allowProvisioningDeviceRegistration build
xcrun devicectl device install app --device IDENTIFIANT_IPHONE build/DerivedData/Build/Products/Debug-iphoneos/ElectronLibre.app
xcrun devicectl device install app --device IDENTIFIANT_MONTRE build/DerivedData/Build/Products/Debug-iphoneos/ElectronLibre.app/Watch/ElectronLibreWatch.app
```

Identifiants des appareils : `xcrun devicectl list devices`.

### Envoyer à TestFlight (équipe payante)

Pour installer l'appli par TestFlight plutôt que de la recompiler : une fiche d'appli dans App Store Connect (même
identifiant que `EL_BUNDLE_ID`), une clé de l'API App Store Connect au rôle **App Manager**, et le certificat
« Apple Distribution » de l'équipe dans le trousseau du Mac. Apple refuse à une clé App Manager la signature « en
nuage » d'Xcode (« Cloud signing permission error ») : l'export se fait donc en signature manuelle, avec un profil
App Store par cible, que le premier script crée par l'API et installe pour Xcode (valables un an).

```bash
export EL_ASC_KEY_ID=XXXXXXXXXX EL_ASC_ISSUER=identifiant-de-l-emetteur EL_ASC_KEY=/chemin/AuthKey_XXXXXXXXXX.p8
python tools/profils_appstore.py   # une fois par an : profils App Store des quatre cibles
tools/testflight.sh                # archive, signe et envoie ; --sans-archive renvoie la dernière archive
```

Le numéro de build est le nombre de commits du dépôt (toujours croissant, comme Apple l'exige). Une version
envoyée à TestFlight reçoit les notifications d'Apple de production : le serveur a besoin de la clé APNs
`apns.production` de la même équipe.

## Le style

Depuis le 10/12/2026, **le standard d'iOS 26, sans rien réinventer**, et depuis le 16/12/2026 la finition des applis
des grandes marques (demande d'Augustin : « que tout utilisateur
d'iPhone se sente dans un environnement connu », comme les applis d'Apple et de Tesla) :

- **Une seule lumière : l'électricité** (passe sur la forme du 16/12/2026, retour d'Augustin sur un bleu
  trop plat ; viser les applis des grandes marques, Tesla en tête). Dans `Shared/Look.swift` :
  - **blanc** pour ce qui se touche (`Look.accent` : liens, boutons, onglet choisi), comme les applis de Tesla,
    Porsche ou Lucid ; le bouton principal est une capsule blanche, texte noir (`GlowButton`) ;
  - **l'énergie** est la seule couleur : un bleu électrique en Display P3 (`Look.charge`, plus profond et plus
    lumineux que le bleu d'iOS), posé en **matière** et jamais en aplat : `Look.energy` (cobalt au départ, bleu glacier
    au bord du niveau) pour les jauges et les barres, `Look.energyGlyph` pour les pictogrammes (éclair, prise,
    ventilateur), une perle de verre éclairée pour la pastille de la charge (`NeonDisc`) ; les interrupteurs allumés
    prennent la même lumière (`Look.toggle`, plus de vert) ;
  - le **rouge** pour le danger, dans la même matière ; le texte et les fonds sont ceux du système ;
  - les étiquettes (« Sans arrêt », « 2/4 libres ») sont blanches, leur couleur en petit point devant (`Pill`) ;
  - **plus aucun halo** : `.glow()` ne fait rien.
- **Le verre d'iOS 26 (Liquid Glass)** pour ce qui se touche seulement (`App/Glass.swift`) : commandes rondes de
  l'accueil (traversées par la lumière de l'énergie quand elles sont actives), boutons secondaires, bulles des bornes
  sur la carte, barres d'onglets et d'outils (celles du système). Le contenu se pose sur les cartes des listes
  groupées (`panel()`), arrondi de 26 points.
- **Les chiffres** : grands et fins (`Look.display` : 72 points, graisse fine, approche resserrée), comme les compteurs
  des applis des grandes marques ; pictogrammes des lignes et des commandes en graisse fine.
- **Les composants du système** : grand titre et sous-titre de la barre de navigation sur chaque onglet (plus de
  titre maison), boutons des barres d'outils (« + » des trajets, flèches du mois), feuilles d'iOS sans fond imposé.
  **Bornes, Trajets, Bilan et Plus sont de vraies listes groupées d'iOS** (`List`, sections, en-têtes et pieds de
  section du système, `SectionHeader` quand une précision s'aligne à droite) : plus de cartes maison.
- **Borne disponible ou non : allumée ou éteinte, comme dans l'app Maison** (`PlugMark`, `PlugBadge`, `PlugLine`, 22/12/2026 au
  soir). Devant le nom, une seule réponse pour la borne : **disque blanc, borne noire**, une prise est libre ; **disque éteint,
  borne barrée**, aucune (toutes prises ou en panne), et toute la ligne s'éteint ; éteint sans barre, état non publié ; ambre
  avec « ! », à vérifier (muette, ou plus utilisée depuis des jours) ; lune, fermée. Dessous, ses prises : en blanc avec leur
  nombre quand il y en a de libres (« 24 kW 1 libre »), en gris sinon ; éclair, rapide ; prise, avec ton câble. La fiche a une
  ligne par type de prise, allumée ou éteinte, son état en toutes lettres et la raison en petit. Sur un écran d'accueil teinté,
  le dessin se découpe dans le disque plein. Mêmes signes partout : accueil, liste, fiche, carte, widgets et appli web
  (`plugBadge`, `plugLines`). VoiceOver lit la phrase entière (`Plug.spoken`). **Essais refusés par Augustin, à ne pas
  refaire** : une case bleue cochée par prise (« plus clair encore »), puis des disques verts et rouges (« j'aime pas le vert et
  rouge, ça fait iOS d'il y a dix ans »).
- **Les repères de la carte des bornes** (`Pin`, `CarMark`) : le prix du kWh en noir sur une capsule blanche quand une place est
  libre, sans aucun signe ; sinon une capsule éteinte, avec une croix (aucune place), « ? » (état non publié) ou « ! » ambre (à
  vérifier) ; la voiture est un disque noir cerclé de blanc. La carte est éteinte par un voile gris posé dessous
  (`MapPolygon`) : `.saturation(0)` sur la carte grisait aussi les repères. La carte s'ouvre sur la voiture et tes favorites, même quand iOS
  rouvre l'appli sur cet onglet avant d'avoir la voiture (jamais `.automatic` : il cadrait le voile, donc le monde entier) ;
  vue de loin (plus de 14 km), les autres bornes deviennent des points, blancs ou éteints, sinon les prix se couvraient.
- **Le tiroir** (`Drawer`) suit le doigt, part dans le sens du geste et résiste au bout ; tiré tout en haut, la liste
  défile, et se referme en tirant depuis son début.
- **L'onglet Voiture, comme l'appli Tesla** : la voiture, la batterie, le mot du jour, les commandes rondes en verre,
  puis des lignes simples posées sur le fond (`InfoRows` : charge en cours, ma borne, prochain trajet, le mois, le
  compteur), pictogramme blanc à gauche, précision grise, valeur et chevron à droite,
  filet fin qui commence au texte.
- **La jauge de la batterie** (`LightLine`) : une piste sombre et un tube de lumière jusqu'au niveau, un reflet fin sur
  le dessus ; pendant une charge, une lueur la parcourt lentement (coupée avec « Réduire les animations ») ; le trait
  de la limite de charge.
- **La lumière de la charge s'arrête au bord de la voiture** (`CarArt.cut`, 22/12/2026, « pas bleu entre les roues ») :
  l'image de Renault porte aussi l'ombre au sol, presque opaque ; seuls les pixels tout à fait opaques prennent la
  lumière (même calcul sur le web, `cutCar`). Vaut pour l'accueil, le reflet, la carte de la charge en direct et l'écran
  de la limite.
- **La météo reste en place** quand on tire l'écran pour actualiser (`PinnedWeather`, 22/12/2026) : elle est posée sous
  le titre, pas dans la page ; elle s'efface quand on fait défiler vers le bas.
- **La voiture** : le rendu officiel posé sur un sol éclairé comme un plateau de showroom (projecteur neutre, dégradé
  elliptique), une ombre de contact sous les pneus et un reflet net près du sol qui s'efface (45 % de sa hauteur,
  62 % d'opacité au départ). Avant, le reflet d'une voiture sombre se perdait dans le noir. En mode démo, ou si le
  serveur n'a pas de rendu, c'est la voiture dessinée de l'appli web (`Assets.xcassets/VoitureDessin.imageset`, refaite
  par `tools/dessin_voiture.mjs`), jamais quand le serveur est seulement injoignable.
- **L'icône** (`AppIcon.icon`) : un colibri plié dans du papier blanc, sur fond bleu le jour, presque noir la nuit (28/12/2026). Il
  doit toujours prévoir sa prochaine recharge. Elle remplace l'éclair blanc sur noir.

## La mise en page

Une règle pour tous les écrans (10/12/2026), tenue par `Shared/Look.swift` : on ne règle pas un écran à part.

1. **Une marge** : 20 points de chaque côté (`Look.margin`), comme les listes groupées d'iOS.
2. **Le titre d'un onglet** : celui de la barre de navigation d'iOS (`.navigationTitle`, grand titre qui se replie
   au défilement), un sous-titre au besoin (`.navigationSubtitle`), les boutons dans la barre (`.toolbar`).
3. **Un grand chiffre** (`DisplayNumber`, `Look.display`) : la batterie, le coût du mois, la charge, la température
   de la clim. Graisse fine, 72 points, son unité en plus petit sur la même ligne de base ; un chiffre secondaire
   (l'autonomie) à droite, sur la même ligne de base.
4. **Une rangée de cases égales** (`StatCell`) : tout est centré, pictogramme gris, valeur et libellé.
5. **Une ligne de liste** : le symbole en blanc, sans cadre (`RowBadge`, 28 points), le texte à gauche, la valeur à
   droite en chiffres à chasse fixe, le chevron tout à droite. Retrait de 16 points dans une carte (`Look.inset`).
6. **Les pictogrammes** : SF Symbols, graisse normale, en blanc : le bleu est réservé à l'énergie.
7. **Le titre d'une section** : celui des listes d'iOS (`SectionHeader`), une précision grise à droite au besoin.
8. **Les barres** (recharges, conso par température) : toute la largeur de la ligne, la même échelle pour toutes.
9. **Le texte venu du serveur** passe par `.unbreakable` : un nombre ne se sépare jamais de son unité en fin de ligne.
10. **Les heures** s'écrivent « 7 h 45 », « 8 h » partout (`Fmt.clock`, `energy.heure` sur le serveur), widgets et
    montre compris ; une durée, « 4 h 50 ».
11. **Le très grand texte** : une ligne passe sa valeur dessous au lieu de la couper, les commandes rondes se mettent
    l'une sous l'autre, les repères de la carte s'arrêtent à `xLarge`.

L'icône s'ouvre avec Icon Composer (Xcode 26 ou plus) : l'animal de jour, l'animal de nuit, son ombre et le fond. Le papier garde sa
propre lumière, sans verre ni ombre du système. Le même fichier sert à l'iPhone et à la montre ; les formats du site, de l'appli de
la voiture et du README en sont tirés par `zsh ios/tools/icones.sh`.

## Sans ouvrir l'appli (10/12/2026)

Plus, « Sans ouvrir l'appli », chaque chose se coupe :

- **Trajet en direct** (allumé) : en roulant, le % et une seule ligne, la plus utile, choisie par le serveur
  (« Arrivée à Chamrousse vers 18 h 40 avec 42 % », l'arrêt conseillé, la borne fiable la plus proche, de quoi rentrer).
  Écran verrouillé, Dynamic Island ; la petite taille (`supplementalActivityFamilies`) sert à la montre (Smart Stack)
  et à CarPlay sur iOS 26 (pas encore vu dans une voiture). `Widgets/TripLiveActivity.swift`,
  `Shared/TripActivity.swift`. **Une voiture qui roule peut se taire longtemps** : relevé vieux de plus de 20 min (`measured`), ou plus rien
  du serveur, l'activité s'éteint et l'heure du relevé remplace l'arrivée prévue ; un arrêt conseillé reste écrit (24/12/2026).
- **Charge en direct** (allumée) : dès le branchement, avant même le courant, avec la voiture qui se remplit de bleu
  jusqu'au % (`Shared/CarLight.swift` ; ta voiture si l'appli l'a déjà affichée, sinon le dessin `VoitureActivite`). Le
  serveur confirme toutes les 12 min pendant la charge ; sans confirmation, l'activité passe seule à « sans nouvelle ».
  iOS la retire de la Dynamic Island au bout de 8 h, et une mise à jour de l'appli la ferme : le serveur la rouvre.
  Elle se ferme toujours tout de suite (`Push.close`) : avec le réglage d'origine d'Apple, sa carte restait jusqu'à 4 h sur
  l'écran verrouillé, figée, et l'appli la prenait pour celle en cours, sans en ouvrir de neuve au rebranchement
  (22/12/2026). `Push.sweep` ne rend que les activités vivantes et retire les cartes mortes.
- **Batterie sur l'icône** (éteinte) : le % dans la pastille (un nombre seul). iOS demande la permission des pastilles.
- **Relevé serré en roulant** (réglage du serveur) : toutes les 5 min quand la voiture est éveillée, sinon 30.

Qui tient tout ça à jour : l'appli quand elle relève (ouverture, relevé en arrière-plan d'iOS au plus tôt toutes les
20 min), et **le serveur, appli fermée, par les notifications d'Apple** (`App/Push.swift` donne au serveur le jeton de
l'appareil, ceux des activités et celui des widgets, `Widgets/Controls.swift`, `WidgetPush`). Les notifications
d'Apple portent la pastille, les widgets, les activités en direct et, depuis le 22/12/2026, **les alertes écrites**
(rappel du soir, heure limite de débranchement, reconnexion à Renault), avec leurs boutons, qui répondent sans ouvrir
l'appli. Réglage « Notifications de l'appli » de Plus. Quand Apple accepte le message, ntfy se tait ; sinon, ou sans clé
APNs, ntfy prend le relais (README principal, section Notifications).

Pour les allumer, il faut une équipe Apple payante :

1. Retire la ligne `EL_PUSH_VARIANT = -sans-push` de `Config/Signing.local.xcconfig`, puis `xcodegen generate`.
   L'autorisation « Push Notifications » est ajoutée à l'identifiant de l'appli par Xcode s'il est connecté au compte
   de l'équipe ; sinon, des profils de développement faits sur developer.apple.com (avec « Push Notifications » sur
   l'identifiant de l'appli et des widgets) et `EL_APP_SIGN_STYLE = Manual`, `EL_APP_PROFILE`,
   `EL_WIDGETS_SIGN_STYLE`, `EL_WIDGETS_PROFILE` dans ce même fichier (la montre reste en automatique).
2. Sur developer.apple.com, une clé APNs (Keys, « Apple Push Notifications service ») réservée à l'identifiant de
   ton appli, pour l'environnement « Sandbox » (appli installée depuis Xcode).
3. Sur le serveur : le fichier `.p8` dans `data/apns-sandbox.p8` (droits 600) et le bloc `apns` de
   `config.example.yaml` recopié dans `config.yaml` (`team_id`, `sandbox: {key_id: ...}`), puis
   `docker compose restart`.
4. Contrôle : `docker compose exec chargeplan chargeplan doctor --push` (hors Docker : `chargeplan doctor --push`)
   envoie la pastille et les widgets à chaque iPhone enregistré.

Ailleurs dans iOS :

- **Centre de contrôle, écran verrouillé, bouton Action** : les commandes « Batterie » (le %, ouvre l'appli),
  « Clim », « Feux » (`Widgets/Controls.swift`). Les commandes demandent un iPhone déverrouillé.
- **Siri et Raccourcis** (`Shared/Intents.swift`, `App/Shortcuts.swift`) : « Est-ce que ça charge avec Électron libre »
  (le serveur redemande à la voiture avant de répondre), « Batterie de la voiture avec Électron
  libre », « Lance la clim avec Électron libre », « Arrête la clim... », « Retrouve la voiture... » (feux, jamais le
  klaxon), « Je prends la voiture avec Électron libre » : le serveur relève de près pendant 30 min. À poser dans une
  automatisation de Raccourcis « quand CarPlay se connecte » pour que le trajet en direct démarre plus tôt.

iOS 26 au minimum depuis le 10/12/2026 (widgets tenus à jour par le serveur, barre d'onglets d'iOS 26).

**Essais** dans le simulateur : mode démo (adresse `demo`), et ces réglages du **groupe d'applis** : `demoTrajet` (`1`, ou `perime` :
l'activité se périme : 10 s demandées, environ deux minutes en pratique), `demoCharge` (`waiting`, `stopped`, `silent`, `planned`, `ended`,
`lente`, `pleine`, `perime`), `demoDuo` (deux voitures). Un argument de lancement ne les change pas : ils s'écrivent avec
`xcrun simctl spawn APPAREIL defaults write DOSSIER_DU_GROUPE/Library/Preferences/group.IDENTIFIANT demoDuo 1`. Montre : lancée avec
`-demoCharge stopped`.
