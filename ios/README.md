# Électron libre pour iPhone et Apple Watch

Appli native SwiftUI (iOS 18 et plus, watchOS 11 et plus) qui affiche et commande, rien de plus : ton serveur reste
le cerveau, par l'API v1 (`docs/API.md`). Aucune donnée de la voiture n'est calculée sur le téléphone.

## Ce qu'elle fait

Cinq onglets, comme l'appli web : un sujet par onglet, et un dernier onglet **Plus** plutôt qu'un menu caché.

- **Voiture** (un seul écran) : la voiture, gros %, autonomie, ligne de lumière avec la limite de charge, mot du
  jour ou, pendant une charge, sa carte (cible, heure, puissance, heure limite de débranchement et sa raison) ;
  commandes Clim, Limite (80, 90, 100 %) et Retrouver (feux, klaxon) ; mesures en grand (dedans, dehors par la
  météo à la voiture, compteur) ; puis ta borne, le prochain trajet et le mois, qui ouvrent leur onglet.
- **Bornes** : carte Apple Plans autour de la voiture, tes favorites puis les meilleures autour ; une fiche par
  borne (fiabilité et raisons, durée et coût jusqu'à 80 %, horaires, **Y aller** dans Plans).
- **Trajets** : les grands trajets à venir et leur verdict (« Ça passe », « Un arrêt », « Charger avant »), puis la
  batterie prévue sur sept jours et le moment de recharger.
- **Bilan** : un mois, coût, km, conso, recharges, conso selon la température, ce qui a marché et ce qui est à
  corriger.
- **Plus** (à la manière des Réglages d'iOS) : serveur, notifications par thème, Face ID ; ce qui se règle rarement
  ouvre l'appli web.
- **Bandeau de charge** au-dessus des onglets pendant une charge (le bandeau natif d'iOS 26.1, comme le mini-lecteur
  de Musique).
- **Widgets** (écran d'accueil et écran verrouillé) et **charge en direct** (écran verrouillé, Dynamic Island).
- **La clim ne part jamais d'un seul toucher** : une feuille avec la température, « Lancer », « Arrêter », et
  « Prépare-la pour un départ » (« je pars à 8 h 10 »). Le *mode auto* la prépare avant chaque départ connu.
  L'état affiché est celui qu'on peut affirmer : la voiture ne dit l'état de sa clim qu'à ses moments.
- **Mode démo** (« Essayer avec des données d'exemple ») : une charge en cours, données fictives, aucun appel réseau.

## La montre

- Elle passe **par l'iPhone** (WatchConnectivity) : pas de réseau privé à configurer sur la montre, rien d'exposé
  sur Internet. L'iPhone lui envoie chaque nouveau résumé et transmet ses commandes au serveur.
- Gros %, ligne de lumière, autonomie, ce qui compte maintenant ; Clim (avec confirmation), Limite, Retrouver.
- Complications : cercle, rectangle, ligne et coin du cadran.
- iPhone loin ou éteint : la montre garde le dernier état et ne commande rien.

## Relier l'iPhone à ton serveur

1. Ouvre l'appli web de ton serveur dans un navigateur. Serveur neuf : elle te propose d'en faire le tien (**C'est
   mon serveur**, dans les 15 minutes après son démarrage), sans clé à recopier. Puis **Plus › Appareils › Relier un
   iPhone** (secours : `chargeplan pair` dans un terminal). Un QR code s'affiche, valable 10 minutes, une seule fois.
   L'appli web ouverte sur l'iPhone lui-même propose « Cet iPhone : ouvrir dans l'appli », sans QR code.
2. Vise-le avec l'appareil photo de l'iPhone (ou « Scanner le QR code » dans l'appli). L'appli demande de confirmer
   l'adresse du serveur, puis reçoit **sa propre clé**, rangée dans le trousseau de l'iPhone.
3. C'est tout. L'appareil apparaît dans **Plus › Appareils**, d'où il se retire d'un geste.

Le serveur doit être joignable par l'iPhone : le plus simple et le plus sûr est [Tailscale](https://tailscale.com)
sur le serveur et sur l'iPhone. L'appli n'accepte que HTTPS, sauf vers le Mac lui-même pendant le développement.

## Construire

Il faut un Mac avec Xcode 26 ou plus et un compte développeur Apple (l'équipe gratuite permet d'essayer sur ton
propre iPhone, avec ses limites : l'appli est à réinstaller au bout de 7 jours).

```bash
brew install xcodegen   # une fois
cd ios
cp Config/Signing.local.xcconfig.example Config/Signing.local.xcconfig   # puis y mettre ton équipe et ton préfixe
xcodegen generate
open ElectronLibre.xcodeproj
```

`ElectronLibre.xcodeproj`, `Config/Generated/` et `Config/Signing.local.xcconfig` ne sont pas versionnés. Avec ta
propre équipe, choisis aussi ton identifiant dans `Signing.local.xcconfig` (`EL_BUNDLE_ID`, unique chez Apple) :
les widgets, la montre, le groupe d'applis et le trousseau en dérivent tout seuls.

En ligne de commande :

```bash
xcodebuild -project ElectronLibre.xcodeproj -scheme ElectronLibre -configuration Debug \
  -destination 'id=IDENTIFIANT_IPHONE' -derivedDataPath build/DerivedData \
  -allowProvisioningUpdates -allowProvisioningDeviceRegistration build
xcrun devicectl device install app --device IDENTIFIANT_IPHONE build/DerivedData/Build/Products/Debug-iphoneos/ElectronLibre.app
xcrun devicectl device install app --device IDENTIFIANT_MONTRE build/DerivedData/Build/Products/Debug-iphoneos/ElectronLibre.app/Watch/ElectronLibreWatch.app
```

Identifiants des appareils : `xcrun devicectl list devices`.

## Le style

Fond noir, blanc et gris pour tout, **une seule couleur, le bleu électrique** (`Look.charge`), toujours allumé
(`.glow()`, `Neon`, `NeonDisc`, `GlowButton` dans `Shared/Look.swift`), jamais en aplat. Icônes blanches. Le rouge
ne dit que le danger (batterie sous 20 %, trajet impossible sans recharger). La jauge est un tube du même bleu sur
toute sa longueur, avec une floraison de lumière au niveau du %.
