# Électron libre dans la voiture (Android Automotive)

> **Expérimentale** : essayée dans l'émulateur Android Automotive seulement, jamais dans une vraie voiture. Il lui
> faut aussi une adresse du serveur joignable hors de Tailscale, en HTTPS.
>
> **Un APK construit avec `electron.key` contient ta clé : ne le donne à personne, ne l'envoie pas sur Google Play.**
> Qui a l'APK peut lire ta voiture et la commander (clim, klaxon, limite de charge).

L'icône est celle de l'iPhone, tirée par `ios/tools/icones.sh` : à relancer si elle change, jamais retouchée ici.

Appli de la catégorie **lieux** (POI, qui remplace « recharge ») de la Car App Library 1.7.0 : elle s'affiche dans l'hôte de gabarits de Google
de l'écran openR link, lit la voiture en direct et parle au serveur par l'API v1 (`docs/API.md`). Rien n'est
calculé dans la voiture.

## Ce qu'elle fait (v0.1, 7/12/2026)

- **Accueil** (carte et liste) : en tête la batterie (`64 %, 262 km`, « en charge » s'il y a lieu) et le mot du
  jour, qui ouvrent l'écran de la voiture ; puis les bornes favorites à portée (★1, ★2, ★3), puis les meilleures
  autres pour la voiture. Repère bleu si un point est libre, neutre sinon ; l'état est écrit en mots, « état inconnu »
  quand la borne ne le publie pas ; la distance est affichée par la voiture
  elle-même, dans ses unités. Bouton Actualiser.
- **Fiche d'une borne** : points libres, puissance et distance, prix au kWh pour la voiture et coût jusqu'à 80 %,
  fiabilité sur 100 avec ses raisons, adresse et horaires ; **Y aller** confie l'itinéraire à l'appli de
  navigation de la voiture.
- **Écran de la voiture** : % et autonomie lus dans la voiture (ou le dernier relevé du serveur), heure du dernier
  envoi, limite de charge ; pendant une charge, objectif et heure, puissance, borne, heure limite de débranchement
  et sa raison ; sinon le mot du jour et le prochain trajet. Mis à jour chaque minute.
- **Relevés** : le % (niveau d'énergie), l'autonomie, la prise branchée (quand la voiture le dit) et la position
  partent au serveur (`POST /api/v1/vehicle/readings`, source `voiture`) à chaque point de % gagné ou perdu, ou
  toutes les 5 minutes : plus d'heure de retard du cloud Renault. Un envoi raté repart au passage suivant ; la position
  porte son heure, et le serveur ignore celle qui a plus de 10 minutes.
- **Une seule voiture** : l'appli parle toujours de la première voiture du serveur. Dans une seconde voiture, ses relevés
  iraient dans l'historique de la première : ne l'y installe pas.

## Serveur et clé

La voiture n'a pas d'appareil photo pour lire un QR code : sa clé se crée sur le serveur, **une clé d'appareil à
elle**, jamais la clé principale :

```bash
docker compose exec chargeplan chargeplan device-key "Voiture"
```

Puis, dans `android/electron.properties` (jamais versionné) :

```properties
electron.url=https://adresse-du-serveur
electron.key=el_la-clé-affichée
```

La clé est inscrite dans l'appli compilée : qui mettrait la main sur l'APK l'aurait. C'est pourquoi c'est une clé
d'appareil : elle ne peut ni relier ni retirer d'autres appareils, et se retire d'un geste (Plus › Appareils, ou
`docker compose exec chargeplan chargeplan unpair <numéro>`, le numéro étant donné par
`docker compose exec chargeplan chargeplan devices`). Elle commande pourtant la voiture : garde l'APK pour toi. Sans
ce fichier : `http://10.0.2.2:8080`, le serveur de développement vu depuis l'émulateur, en mode « cette machine sans
clé » (`api.local_without_key` et `api.local_names: [10.0.2.2]` dans `config.yaml`). Le texte en clair n'est permis
que vers `10.0.2.2` et `localhost`. **La voiture n'est pas sur Tailscale** : il lui faut une adresse joignable de
l'extérieur, en HTTPS.

## Construire et essayer

```bash
cd android
export JAVA_HOME=/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home   # JDK 21 de Homebrew, sur un Mac
./gradlew :automotive:assembleDebug
~/Library/Android/sdk/emulator/emulator -avd Electron_Voiture -no-boot-anim -no-snapshot-save -no-audio &
adb install -r automotive/build/outputs/apk/debug/automotive-debug.apk
adb shell am start -n com.cajyl.electronlibre/androidx.car.app.activity.CarAppActivity
```

Il faut le JDK 21, le SDK Android et une image d'émulateur Android Automotive (Android Studio). Le `JAVA_HOME`
ci-dessus est celui d'un Mac avec Homebrew (`brew install openjdk@21`) : ailleurs, celui de ton JDK 21 (sur Linux,
souvent `/usr/lib/jvm/java-21-openjdk-amd64`). Les chemins de l'émulateur sont ceux du SDK installé par Android
Studio sur un Mac ; `Electron_Voiture` est le nom donné à l'appareil virtuel Android Automotive créé dans Android
Studio. Le serveur de développement doit tourner, depuis les sources et hors Docker (`pip install -e .`, puis
`chargeplan serve --no-jobs`).

## Appris en l'essayant (mesuré le 7/12/2026 dans l'émulateur Android Automotive 14)

- La liste sur carte exige la permission `androidx.car.app.MAP_TEMPLATES` dans le manifeste, sinon l'hôte refuse
  l'écran et l'appli s'arrête.
- Chaque ligne de lieu qui n'ouvre pas une liste doit porter sa distance (`DistanceSpan`) ; la ligne de la
  batterie, qui ouvre un écran, est marquée « à parcourir » et n'a pas de lieu.
- Lire le niveau d'énergie exige aussi `android.car.permission.READ_CAR_DISPLAY_UNITS`.
- L'émulateur tourne sous l'utilisateur conducteur (10) : `pm grant --user current ...` ; sa localisation est
  coupée au départ (`cmd location set-location-enabled true --user 10`, puis `adb emu geo fix <lon> <lat>`).
- Voiture simulée : batterie de 150 kWh, niveau à 100 % **en lecture seule** ; l'autonomie se règle
  (`cmd car_service set-property-value 0x11600308 0 <mètres>`).
- Pas d'appli de cartes dans cette image : « Y aller » affiche « Pas d'appli de navigation dans la voiture ».

**Vérifié** : accueil avec favorites en tête et distances depuis la position de la voiture, fiche d'une borne,
« Y aller », écran de la voiture, relevé accepté par le serveur. **Pas vérifié** : la vraie voiture (installation
par la piste de test interne de Google Play, vraies valeurs du %, prise branchée, Google Maps), l'écran pendant
une vraie charge.
