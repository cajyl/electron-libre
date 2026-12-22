// La voiture dessinée de l'appli web, en image pour l'iPhone : affichée quand le serveur n'a pas de rendu officiel
// (mode démo, voiture sans photo). Le reflet et le sol sont faits par l'appli (CarPicture).
//   node ios/tools/dessin_voiture.mjs > voiture.svg
//   rsvg-convert -w 1400 voiture.svg -o ios/Assets.xcassets/VoitureDessin.imageset/voiture.png
import { readFileSync } from 'node:fs';
const js = readFileSync(new URL('../../chargeplan/static/app/app.js', import.meta.url), 'utf8');
const from = js.indexOf('function carSvg('), to = js.indexOf('\n}\n', from) + 3;
const svg = new Function(js.slice(from, to) + 'return carSvg("", "c");')();
const paint = { '--p0': '#959ca7', '--p1': '#4b5059', '--p2': '#1d1f24', '--p3': '#0b0c0f' };  // titane, la teinte par défaut
const body = svg.slice(svg.indexOf('<g id="cbody">'), svg.indexOf('<ellipse cx="200"'));
const defs = svg.slice(svg.indexOf('<defs>'), svg.indexOf('</defs>') + 7);
const css = `.roof{fill:none}.hl{fill:none;stroke:rgba(255,255,255,.28);stroke-width:1.1}.seam{fill:none;stroke:rgba(0,0,0,.55);stroke-width:1}
.cabin{opacity:0}.port{fill:#2a2d33}`;
let out = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="14 18 374 134"><style>${css}</style>${defs}${body}</svg>`;
out = out.replace(/var\((--p\d)\)/g, (_, k) => paint[k]).replace(/var\(--cab, #fff\)/g, '#fff');
process.stdout.write(out);
