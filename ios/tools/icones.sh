#!/bin/zsh
# Les formats de l'icône pour le site, l'appli de la voiture et le README, tirés de ios/AppIcon.icon (la même que l'iPhone et la montre).
# Rien n'est redessiné : le fond, l'ombre et l'animal, assemblés. À relancer quand AppIcon.icon change. Demande ImageMagick, exiftool et Xcode 26 ou plus.
#   zsh ios/tools/icones.sh
set -e
cd "${0:A:h}/../.."
A=ios/AppIcon.icon/Assets; WEB=chargeplan/static/app; ANDROID=android/automotive/src/main/res/mipmap-xxxhdpi
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p $ANDROID
# les notes du rendu (dates, durées) s'en vont ; ni les pixels ni le profil de couleur ne changent
exiftool -q -q -overwrite_original -all= -tagsfromfile @ -icc_profile $A/*.png
fond() { magick -size $1x$1 -define gradient:direction=SouthEast "gradient:#3573F4-#0A55C7" $2; }   # les couleurs d'icon.json
fond 1024 $T/fond.png
magick $A/ombre.png $A/animal-jour.png -composite PNG32:$T/oiseau.png
# le carré plein : le système arrondit lui-même
magick $T/fond.png $T/oiseau.png -composite -alpha off $T/carre.png
for n in 180 192 512; do magick $T/carre.png -filter Lanczos -resize ${n}x${n} -strip -depth 8 PNG24:$WEB/icon-$n.png; done
# « maskable » : Android peut n'en garder qu'un rond de 80 % ; l'oiseau y tient à 78 % de sa taille
magick $T/fond.png \( $T/oiseau.png -resize 78% \) -gravity center -composite -alpha off -filter Lanczos -resize 512x512 -strip -depth 8 PNG24:$WEB/icon-maskable.png
# l'onglet du navigateur : l'oiseau plus grand, coins arrondis
magick $T/fond.png \( $T/oiseau.png -resize 112% \) -gravity center -composite \( -size 1024x1024 xc:black -fill white -draw "roundrectangle 0,0 1023,1023 230,230" \) -alpha off -compose CopyOpacity -composite -filter Lanczos -resize 64x64 -strip -depth 8 PNG32:$WEB/favicon.png
# Android : 108 points dont 66 sûrs, soit 432 pixels et l'oiseau à 60 % ; une couleur : la transparence seule compte
magick $T/oiseau.png -resize 60% -gravity center -background none -extent 1024x1024 -filter Lanczos -resize 432x432 -strip -depth 8 PNG32:$ANDROID/ic_launcher_foreground.png
magick $A/animal-jour.png -strip -alpha extract $T/forme.png
magick $A/animal-jour.png -strip -alpha off -colorspace Gray -level "12%,88%" -fx "u<0.06?0:0.28+0.72*u" $T/tons.png
magick $T/tons.png $T/forme.png -compose Multiply -composite -compose Over -resize 60% -gravity center -background black -extent 1024x1024 -filter Lanczos -resize 432x432 $T/masque.png
magick $T/masque.png -background white -alpha shape -strip -depth 8 PNG32:$ANDROID/ic_launcher_monochrome.png
# le README : l'icône telle qu'iOS la montre
"$(xcode-select -p)/../Applications/Icon Composer.app/Contents/Executables/ictool" ios/AppIcon.icon --export-image --output-file $T/ios.png --platform iOS --rendition Default --width 1024 --height 1024 --scale 1 >/dev/null
sips -m "/System/Library/ColorSync/Profiles/sRGB Profile.icc" $T/ios.png >/dev/null
magick $T/ios.png -filter Lanczos -resize 256x256 -strip -depth 8 PNG32:docs/public/icone.png
