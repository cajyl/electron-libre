#!/bin/zsh
# Construit l'appli iPhone (avec la montre et les widgets) pour l'App Store et l'envoie à TestFlight.
#
#   EL_ASC_KEY_ID=XXXXXXXXXX EL_ASC_ISSUER=<uuid> EL_ASC_KEY=/chemin/AuthKey.p8 ios/tools/testflight.sh [--sans-archive]
#
# Il faut une clé de l'API App Store Connect (rôle App Manager), le certificat « Apple Distribution » de l'équipe dans
# le trousseau et les profils App Store des quatre cibles : Apple refuse la signature « en nuage » à une clé App
# Manager, d'où l'export en signature manuelle. Les profils se créent et s'installent par
# `python ios/tools/profils_appstore.py` (mêmes variables), valables un an. Rien de secret dans ce fichier.
# --sans-archive : renvoie l'archive déjà faite (build/testflight/ElectronLibre.xcarchive).
# Le numéro de version vient de project.yml (MARKETING_VERSION), le numéro de build du nombre de commits (toujours
# croissant, comme Apple l'exige).
set -euo pipefail
cd "$(dirname "$0")/.."
: "${EL_ASC_KEY_ID:?clé de l'API App Store Connect : EL_ASC_KEY_ID}"
: "${EL_ASC_ISSUER:?identifiant de l'émetteur (Issuer ID) : EL_ASC_ISSUER}"
: "${EL_ASC_KEY:?chemin du fichier .p8 : EL_ASC_KEY}"
TEAM=${EL_TEAM:-$(grep -E '^DEVELOPMENT_TEAM' Config/Signing.local.xcconfig 2>/dev/null | sed 's/.*= *//' || true)}
: "${TEAM:?équipe Apple : DEVELOPMENT_TEAM dans Config/Signing.local.xcconfig, ou EL_TEAM}"
BASE=${EL_BUNDLE_ID:-$(grep -E '^EL_BUNDLE_ID' Config/Signing.local.xcconfig 2>/dev/null | sed 's/.*= *//;s/ *\/\/.*//' || true)}
BASE=${BASE:-com.cajyl.electronlibre}
BUILD=$(git rev-list --count HEAD)
OUT=build/testflight
ARCHIVE=true
[[ ${1:-} == --sans-archive ]] && ARCHIVE=false
AUTH=(-allowProvisioningUpdates -authenticationKeyPath "$EL_ASC_KEY" -authenticationKeyID "$EL_ASC_KEY_ID"
      -authenticationKeyIssuerID "$EL_ASC_ISSUER")

if $ARCHIVE; then
rm -rf "$OUT" && mkdir -p "$OUT"
command -v xcodegen >/dev/null && xcodegen generate --quiet
echo "Archive (build $BUILD)…"
xcodebuild archive -project ElectronLibre.xcodeproj -scheme ElectronLibre -configuration Release \
  -destination 'generic/platform=iOS' -archivePath "$OUT/ElectronLibre.xcarchive" -derivedDataPath build/DerivedDataRelease \
  DEVELOPMENT_TEAM="$TEAM" CURRENT_PROJECT_VERSION="$BUILD" EL_PUSH_VARIANT= \
  EL_APP_SIGN_STYLE=Automatic EL_APP_PROFILE= EL_WIDGETS_SIGN_STYLE=Automatic EL_WIDGETS_PROFILE= EL_MESSAGES_SIGN_STYLE=Automatic EL_MESSAGES_PROFILE= \
  "${AUTH[@]}" -quiet
fi
BUILD=$(/usr/libexec/PlistBuddy -c 'Print :ApplicationProperties:CFBundleVersion' "$OUT/ElectronLibre.xcarchive/Info.plist")
rm -rf "$OUT/export"

cat > "$OUT/ExportOptions.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>method</key><string>app-store-connect</string>
  <key>destination</key><string>${EL_DESTINATION:-upload}</string>
  <key>teamID</key><string>$TEAM</string>
  <key>signingStyle</key><string>manual</string>
  <key>signingCertificate</key><string>Apple Distribution</string>
  <key>provisioningProfiles</key><dict>
    <key>$BASE</key><string>Electron libre App Store</string>
    <key>$BASE.widgets</key><string>Electron libre Widgets App Store</string>
    <key>$BASE.messages</key><string>Electron libre Messages App Store</string>
    <key>$BASE.watchkitapp</key><string>Electron libre Watch App Store</string>
    <key>$BASE.watchkitapp.widgets</key><string>Electron libre Watch Widgets App Store</string>
  </dict>
  <key>uploadSymbols</key><true/>
  <key>manageAppVersionAndBuildNumber</key><false/>
</dict></plist>
PLIST
echo "Export et envoi à App Store Connect…"
xcodebuild -exportArchive -archivePath "$OUT/ElectronLibre.xcarchive" -exportPath "$OUT/export" \
  -exportOptionsPlist "$OUT/ExportOptions.plist" "${AUTH[@]}"
echo "Envoyé : version $(grep -E 'MARKETING_VERSION' project.yml | head -1 | sed 's/.*: *//;s/\"//g') ($BUILD). Apple la traite en quelques minutes, puis elle apparaît dans TestFlight."
