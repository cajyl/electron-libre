// chargeplan : appli web d'une seule page, sans outil de compilation.
// Onglets : Voiture, Bornes, Trajets, Bilan, Plus (découpage du 7/12/2026 : un sujet par onglet, plus de page
// qui défile sans fin ; le reste rangé dans Plus, à la manière des Réglages d'iOS). Pendant une charge, un bandeau
// au-dessus des onglets la suit partout. Les commandes ouvrent des feuilles en bas de l'écran, mues par un ressort
// (on les attrape, on les lance, elles suivent le doigt).

const view = document.getElementById('view');
const sheet = document.getElementById('sheet');
const sheetBody = document.getElementById('sheetBody');
const scrim = document.getElementById('scrim');
const REDUCED = matchMedia('(prefers-reduced-motion: reduce)').matches;

// ---------------------------------------------------------------- outils
const qs = new URLSearchParams(location.search);
// La clé déjà rangée passe d'abord : un lien `?token=` ne la remplace jamais (revue de sécurité du 16/12/2026 : un simple
// lien suffisait à effacer la clé du navigateur principal). Il ne sert que sur un navigateur qui n'en a pas encore.
let TOKEN = null;
try { TOKEN = localStorage.getItem('cp_token'); } catch (e) { /* navigation privée */ }
const urlToken = qs.get('token');
if (urlToken && !TOKEN) { TOKEN = urlToken; try { localStorage.setItem('cp_token', urlToken); } catch (e) { /* navigation privée */ } }
if (urlToken) history.replaceState(null, '', location.pathname + location.hash);  // la clé ne reste pas dans l'adresse
const H = TOKEN ? { Authorization: 'Bearer ' + TOKEN } : {};

// Pas encore de clé sur ce navigateur. Un serveur neuf propose d'en devenir le propriétaire (accueil, 9/12/2026) :
// rien à recopier. Sinon, la clé principale reste possible (secours). Sur iPhone, l'appli posée sur l'écran d'accueil a
// son propre stockage, séparé de Safari : elle ne connaît pas la clé ouverte dans Safari (vu le 7/12/2026).
let keyAsked = false;
function deviceName() {
  const u = navigator.userAgent;
  const b = /Edg\//.test(u) ? 'Edge' : /Firefox\//.test(u) ? 'Firefox' : /Chrome\//.test(u) ? 'Chrome' : /Safari\//.test(u) ? 'Safari' : 'Navigateur';
  const o = /iPhone/.test(u) ? 'iPhone' : /iPad/.test(u) ? 'iPad' : /Android/.test(u) ? 'Android' : /Mac OS X/.test(u) ? 'Mac' : /Windows/.test(u) ? 'Windows' : /Linux/.test(u) ? 'Linux' : '';
  return o ? `${b} sur ${o}` : b;
}
const keep = k => { try { localStorage.setItem('cp_token', k); } catch (e) { /* navigation privée */ } };
// Les commandes à taper sur le serveur, telles qu'un utilisateur de Docker les tape (revue d'usage du 16/12/2026)
const DC = 'docker compose exec chargeplan chargeplan';
const cmd = s => `<code>${esc(s)}</code>`;
// Pourquoi l'accueil n'est pas proposé : du HTML écrit ici, rien n'y vient du serveur qu'un nombre
const WHY = {
  owner: m => `Ce serveur a déjà un navigateur principal. Pour relier celui-ci, ouvre l'appli sur le navigateur
    principal : Plus, Appareils, « Relier un navigateur ».<br><br>Tu as perdu le navigateur principal ? Sur le serveur :
    ${cmd(DC + ' welcome --reopen')}, puis ${cmd('docker compose restart')}, et recharge cette page dans les ${m} minutes.`,
  late: m => `L'accueil n'est proposé que ${m} minutes après le démarrage du serveur. Redémarre-le, puis recharge cette page.`,
  network: () => `L'accueil n'est proposé que depuis ton réseau, à la maison ou par Tailscale, jamais depuis Internet.
    Derrière ton propre nom de domaine : écris-le dans ${cmd('api.public_url')}, ou utilise la clé principale.`,
};
// le code d'un lien « Relier un navigateur » (…/#/relier?c=<code>), ou le code seul
const pairCode = t => (String(t).match(/[?&#]c=([\w-]{10,100})/) || String(t).trim().match(/^([\w-]{10,100})$/) || [])[1] || null;
async function claimCode(code) {
  const r = await fetch('/api/v1/pairing/claim', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code, name: deviceName() }) }).catch(() => null);
  const j = r ? await r.json().catch(() => null) : null;
  return r && r.ok && j && j.key ? j.key : null;
}
async function askKey() {
  if (keyAsked) return;
  keyAsked = true;
  const v = document.getElementById('view');
  const w = await fetch('/api/v1/welcome').then(r => r.json()).catch(() => null);
  if (w && w.open) {   // même avec une vieille clé refusée : l'accueil la remplace
    v.innerHTML = `<div class="top"><div><h1>Électron libre</h1><p class="where">Ton serveur est prêt.</p></div></div>
      <div class="brief"><h2>Fais-en le tien</h2><p>Ce navigateur devient la télécommande principale du serveur. C'est
      depuis lui que tu relieras ton iPhone, par un QR code. Aucune clé à recopier.</p>
      <button class="btn go wide" id="mine" style="margin-top:16px">C'est mon serveur</button>
      <p class="note" style="margin-top:12px">Proposé une seule fois, pendant ${Number(w.minutes)} minutes après le démarrage, depuis ton réseau.</p></div>`;
    document.getElementById('mine').onclick = async e => {
      e.target.disabled = true;
      // l'adresse par laquelle ce navigateur voit le serveur : le serveur en tire celle du QR code de l'iPhone
      const r = await fetch('/api/v1/welcome', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: deviceName(), origin: location.origin }) }).catch(() => null);
      const j = r ? await r.json().catch(() => null) : null;
      if (r && r.ok && j && j.key) { keep(j.key); location.hash = '#/plus/appareils'; location.reload(); return; }
      keyAsked = false; TOKEN = null; askKey();
    };
    return;
  }
  const why = w && WHY[w.reason] ? WHY[w.reason](Number(w.minutes) || 15) : '';
  // L'appli posée sur l'écran d'accueil d'un iPhone n'a pas de barre d'adresse pour ouvrir le lien « Relier un
  // navigateur » : on le colle ici (revue d'usage du 16/12/2026, C12). La clé principale reste le secours.
  v.innerHTML = `<div class="top"><div><h1>Électron libre</h1><p class="where">${TOKEN ? 'Cette clé est refusée par le serveur.' : 'Ce navigateur n\'est pas encore relié.'}</p></div></div>
    <div class="brief"><h2>Relier ce navigateur</h2>${why ? `<p>${why}</p>` : ''}
    <label class="label" for="linkIn">Colle ici le lien reçu (« Relier un navigateur »)</label>
    <div class="inline"><input class="field" id="linkIn" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="https://…/#/relier?c=…" enterkeyhint="go">
    <button class="btn" id="linkOk">Relier</button></div>
    <p class="note" id="linkErr" role="status" hidden></p>
    <details style="margin-top:14px"><summary class="note">J'ai la clé principale du serveur</summary>
    <p class="note">Elle s'affiche sur le serveur avec ${cmd(DC + ' key')}. Elle reste sur cet appareil.</p>
    <input class="field" id="keyIn" type="password" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Clé principale" style="margin-top:10px">
    <button class="btn go wide" id="keyOk" style="margin-top:12px">Enregistrer</button></details></div>`;
  const link = async () => {
    const err = document.getElementById('linkErr'), btn = document.getElementById('linkOk');
    const code = pairCode(document.getElementById('linkIn').value);
    err.hidden = false;
    if (!code) { err.textContent = 'Ce n\'est pas un lien « Relier un navigateur » : copie-le en entier.'; return; }
    btn.disabled = true; err.textContent = 'Un instant…';
    const key = await claimCode(code);
    if (key) { keep(key); location.reload(); return; }
    btn.disabled = false;
    err.textContent = 'Lien refusé : il est périmé (10 minutes) ou a déjà servi. Demandes-en un nouveau au navigateur principal.';
  };
  document.getElementById('linkOk').onclick = link;
  document.getElementById('linkIn').onkeydown = e => { if (e.key === 'Enter') link(); };
  const save = () => {
    const k = document.getElementById('keyIn').value.trim();
    if (!k) return;
    keep(k);            // remplace une clé refusée : c'est un geste de l'utilisateur
    location.reload();  // la clé ne passe plus par l'adresse (elle finirait dans les journaux d'un relais placé devant)
  };
  document.getElementById('keyOk').onclick = save;
  document.getElementById('keyIn').onkeydown = e => { if (e.key === 'Enter') save(); };
}

async function api(path, { method = 'GET', body } = {}) {
  // serveur injoignable (réseau coupé, serveur arrêté) : une erreur en français, d'état 0, plutôt que « Failed to fetch »
  const r = await fetch(path, { method, headers: { ...H, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined })
    .catch(() => { throw Object.assign(new Error('Serveur injoignable'), { status: 0 }); });
  const j = await r.json().catch(() => null);
  if (r.status === 401) askKey();
  if (!r.ok) throw Object.assign(new Error((j && j.detail) || `erreur ${r.status}`), { status: r.status });
  return j;
}
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fr = (x, d = 0) => x == null || Number.isNaN(+x) ? '?' : (Math.abs(+x) < 0.5 * 10 ** -d ? 0 : +x).toLocaleString('fr-FR', { minimumFractionDigits: d, maximumFractionDigits: d });
const hm = d => new Date(d).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
const JOURS = ['dim.', 'lun.', 'mar.', 'mer.', 'jeu.', 'ven.', 'sam.'];
function when(d) {
  const x = new Date(d), now = new Date(), tom = new Date(now); tom.setDate(now.getDate() + 1);
  if (x.toDateString() === now.toDateString()) return `aujourd'hui ${hm(x)}`;
  if (x.toDateString() === tom.toDateString()) return `demain ${hm(x)}`;
  // au-delà d'un mois, le jour seul ne dit plus lequel ; l'année si ce n'est pas la nôtre
  if (x - now > 25 * 864e5) return `${JOURS[x.getDay()]} ${x.toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', ...(x.getFullYear() !== now.getFullYear() && x - now > 60 * 864e5 ? { year: 'numeric' } : {}) })}, ${hm(x)}`;
  return `${JOURS[x.getDay()]} ${x.getDate()}, ${hm(x)}`;
}
function ago(min) {
  if (min == null) return '';
  if (min < 2) return 'à l\'instant';
  if (min < 60) return `il y a ${min} min`;
  if (min < 48 * 60) return `il y a ${Math.round(min / 60)} h`;
  return `il y a ${Math.round(min / 1440)} j`;
}
const dur = m => m < 60 ? `${Math.round(m)} min` : `${Math.floor(m / 60)} h ${String(Math.round(m % 60)).padStart(2, '0')}`;
const dist = km => km == null ? '' : km < 1 ? `${fr(km * 1000)} m` : `${fr(km, km < 10 ? 1 : 0)} km`;
function toast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg; t.classList.add('show');
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove('show'), 2600);
}
const run = (fn, ok) => async (...a) => { try { const r = await fn(...a); if (ok) toast(typeof ok === 'function' ? ok(r) : ok); return r; } catch (e) { toast(e.message); } };
const isApple = /iPhone|iPad|Macintosh/.test(navigator.userAgent);
const mapsLink = (lat, lon, walk) => isApple
  ? `https://maps.apple.com/?daddr=${lat},${lon}&dirflg=${walk ? 'w' : 'd'}`
  : `https://www.google.com/maps/dir/?api=1&destination=${lat},${lon}&travelmode=${walk ? 'walking' : 'driving'}`;
// une épingle sur Google Maps (21/12/2026) : lien public, sans clé ni frais ; l'appli Google Maps de l'iPhone s'en charge si elle est là
const gmapsPin = (lat, lon) => `https://www.google.com/maps/search/?api=1&query=${(+lat).toFixed(6)},${(+lon).toFixed(6)}`;

const I = {
  fan: '<svg viewBox="0 0 24 24"><path d="M12 12c0-3 1.5-7 4.5-7S20 8 17 10.5c-1.6 1.3-3.4 1.5-5 1.5ZM12 12c3 0 7 1.5 7 4.5S16 20 13.5 17c-1.3-1.6-1.5-3.4-1.5-5ZM12 12c0 3-1.5 7-4.5 7S4 16 7 13.5C8.6 12.2 10.4 12 12 12ZM12 12c-3 0-7-1.5-7-4.5S8 4 10.5 7c1.3 1.6 1.5 3.4 1.5 5Z"/></svg>',
  bolt: '<svg viewBox="0 0 24 24"><path d="M13 3 5 14h6l-1 7 8-11h-6l1-7Z"/></svg>',
  boltFill: '<svg viewBox="0 0 24 24"><path d="M13 2 4 14h6.5L9.5 22 19 9.5h-6.5L13 2Z"/></svg>',
  pin: '<svg viewBox="0 0 24 24"><path d="M12 21s7-6.1 7-11.5A7 7 0 0 0 5 9.5C5 14.9 12 21 12 21Z"/><circle cx="12" cy="9.5" r="2.5"/></svg>',
  plug: '<svg viewBox="0 0 24 24"><path d="M9 3v5M15 3v5M7 8h10v3a5 5 0 0 1-10 0V8ZM12 16v5"/></svg>',
  refresh: '<svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 0 0-14.6-4.5M4 4v4h4M4 13a8 8 0 0 0 14.6 4.5M20 20v-4h-4"/></svg>',
  trash: '<svg viewBox="0 0 24 24"><path d="M5 7h14M10 7V5h4v2M7 7l1 13h8l1-13"/></svg>',
  chev: '<svg class="chev ico" viewBox="0 0 8 13"><path d="m1.5 1.5 5 5-5 5"/></svg>',
  down: '<svg class="ico" viewBox="0 0 16 16"><path d="m4 6 4 4 4-4"/></svg>',
  left: '<svg class="ico" viewBox="0 0 16 16"><path d="m10 3-5 5 5 5"/></svg>',
  right: '<svg class="ico" viewBox="0 0 16 16"><path d="m6 3 5 5-5 5"/></svg>',
  snow: '<svg viewBox="0 0 16 16"><path d="M8 1.5v13M2.4 4.75l11.2 6.5M2.4 11.25l11.2-6.5M6 2.8 8 4.6l2-1.8M6 13.2l2-1.8 2 1.8"/></svg>',
  search: '<svg class="ico" viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5"/><path d="m20 20-4.2-4.2"/></svg>',
  locate: '<svg class="ico" viewBox="0 0 24 24"><path d="M20 4 4 11l7 2 2 7 7-16Z"/></svg>',
  flag: '<svg class="ico" viewBox="0 0 24 24"><path d="M6 21V4M6 4h11l-2 4 2 4H6"/></svg>',
  bell: '<svg viewBox="0 0 24 24"><path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15L6 16ZM10 20.5a2.2 2.2 0 0 0 4 0"/></svg>',
  copy: '<svg class="ico" viewBox="0 0 24 24"><rect x="8" y="8" width="11" height="12" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h8"/></svg>',
};
// pictogrammes météo (dessins originaux, trait fin)
const WX = {
  clair: '<circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.6 1.6M17.1 17.1l1.6 1.6M5.3 18.7l1.6-1.6M17.1 6.9l1.6-1.6"/>',
  lune: '<path d="M19 14.5A7.5 7.5 0 0 1 9.5 5a7.5 7.5 0 1 0 9.5 9.5Z"/>',
  'nuage-soleil': '<path d="M8 4.5v1.3M3.6 8.8h1.3M4.9 5.6l.9.9M11.2 5.6l-.9.9"/><path d="M5.6 11.5A3.2 3.2 0 0 1 11 8.6"/><path d="M8.5 19h9a3.5 3.5 0 0 0 .3-7 5 5 0 0 0-9.6 1A3 3 0 0 0 8.5 19Z"/>',
  nuage: '<path d="M7 18.5h10.5a4 4 0 0 0 .4-8 5.6 5.6 0 0 0-10.8 1.3A3.4 3.4 0 0 0 7 18.5Z"/>',
  brouillard: '<path d="M7 13h10.5a3.6 3.6 0 0 0 .3-7.2 5 5 0 0 0-9.7 1.2A3 3 0 0 0 7 13ZM4 16.5h16M6 20h12"/>',
  pluie: '<path d="M7 14.5h10.5a3.8 3.8 0 0 0 .4-7.6 5.3 5.3 0 0 0-10.3 1.2A3.2 3.2 0 0 0 7 14.5ZM8.5 17.5l-1 2.5M12.5 17.5l-1 2.5M16.5 17.5l-1 2.5"/>',
  neige: '<path d="M7 14h10.5a3.8 3.8 0 0 0 .4-7.6 5.3 5.3 0 0 0-10.3 1.2A3.2 3.2 0 0 0 7 14ZM8.5 18h.01M12 20h.01M15.5 18h.01M12 17h.01"/>',
  orage: '<path d="M7 13.5h10.5a3.8 3.8 0 0 0 .4-7.6 5.3 5.3 0 0 0-10.3 1.2A3.2 3.2 0 0 0 7 13.5ZM12.5 14.5l-2 3.5h3l-2 3.5"/>',
};
const wxIcon = k => `<svg class="wxi" viewBox="0 0 24 24">${WX[k] || WX.nuage}</svg>`;
// plaque française au format SIV : AB-123-CD
const fmtPlate = p => { const x = String(p || '').toUpperCase().replace(/[^A-Z0-9]/g, ''); return /^[A-Z]{2}\d{3}[A-Z]{2}$/.test(x) ? `${x.slice(0, 2)}-${x.slice(2, 5)}-${x.slice(5)}` : x; };
const plateHtml = p => `<span class="plate" title="Immatriculation"><i>F</i>${esc(fmtPlate(p))}</span>`;
const imgUrl = v => `/api/vehicle/image/${v}${TOKEN ? '?token=' + encodeURIComponent(TOKEN) : ''}`;

// ---------------------------------------------------------------- la teinte de la voiture
const PAINTS = {  // nom, quatre tons du haut vers le bas de la caisse, toit et montants (facultatif)
  schiste: ['Schiste', '#8d9399', '#5c6167', '#2b2e32', '#111214', '#0b0c0e'],
  titane: ['Titane', '#959ca7', '#4b5059', '#1d1f24', '#0b0c0f'],
  minuit: ['Minuit', '#4a4d55', '#1c1e23', '#0c0d10', '#050506'],
  perle: ['Perle', '#ffffff', '#cfd3d9', '#7e848d', '#2a2d33'],
  abysse: ['Abysse', '#5f82b8', '#25406a', '#0f1b30', '#060a12'],
  braise: ['Braise', '#d8574a', '#86221c', '#3d0e0c', '#120404'],
  sauge: ['Sauge', '#a3b8aa', '#5b6f62', '#27312b', '#0c100e'],
};
const paintVars = p => { const c = PAINTS[p] || PAINTS.titane; return `--p0:${c[1]};--p1:${c[2]};--p2:${c[3]};--p3:${c[4]};--roof:${c[5] || 'none'}`; };
const swatchBg = c => (c[5] ? `linear-gradient(180deg, ${c[5]} 0 34%, transparent 34%), ` : '') + `radial-gradient(circle at 35% 30%, ${c[1]}, ${c[2]} 45%, ${c[4]})`;
function applyPaint(p) { document.documentElement.style.cssText = paintVars(p); }

// ---------------------------------------------------------------- la voiture (dessin original de crossover, de profil)
// Sol à y = 150 ; dessous, le reflet. `k` préfixe les identifiants quand deux voitures sont à l'écran.
function carSvg(cls = '', k = 'c') {
  const wheel = x => `<g transform="translate(${x} 119)">
      <circle r="31" fill="#0a0b0d"/><circle r="29.6" fill="none" stroke="rgba(255,255,255,.08)"/>
      <circle r="26.2" fill="none" stroke="rgba(255,255,255,.035)" stroke-width="3"/>
      <circle r="22.4" fill="url(#${k}barrel)"/><circle r="12.5" fill="#33363c"/><circle r="12.5" fill="none" stroke="rgba(0,0,0,.6)" stroke-width="2"/>
      ${[0, 72, 144, 216, 288].flatMap(a => [a - 7, a + 7]).map(a => `<path d="M-1.7 -5.2L-1.15 -21.6L1.15 -21.6L1.7 -5.2Z" transform="rotate(${a})" fill="url(#${k}spoke)"/>`).join('')}
      <circle r="21.9" fill="none" stroke="url(#${k}lip)" stroke-width="1.5"/>
      <circle r="5.4" fill="#17191d" stroke="rgba(255,255,255,.32)" stroke-width=".7"/></g>`;
  return `<svg class="car ${cls}" viewBox="0 0 400 214" role="img" aria-label="Ta voiture">
  <defs>
    <linearGradient id="${k}paint" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" style="stop-color:var(--p0)"/><stop offset=".33" style="stop-color:var(--p1)"/>
      <stop offset=".7" style="stop-color:var(--p2)"/><stop offset="1" style="stop-color:var(--p3)"/>
    </linearGradient>
    <linearGradient id="${k}glass" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#3a4452"/><stop offset=".38" stop-color="#0c0f13"/><stop offset=".5" stop-color="#202833"/>
      <stop offset=".56" stop-color="#0a0c10"/><stop offset="1" stop-color="#050608"/>
    </linearGradient>
    <radialGradient id="${k}cabin" cx=".55" cy=".7" r=".7">
      <stop offset="0" style="stop-color:var(--cab, #fff);stop-opacity:.55"/><stop offset="1" style="stop-color:var(--cab, #fff);stop-opacity:0"/>
    </radialGradient>
    <radialGradient id="${k}barrel" cx=".5" cy=".5" r=".5">
      <stop offset="0" stop-color="#202328"/><stop offset=".8" stop-color="#121417"/><stop offset="1" stop-color="#2b2e34"/>
    </radialGradient>
    <linearGradient id="${k}spoke" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="#5e646d"/><stop offset=".5" stop-color="#e9ecf0"/><stop offset="1" stop-color="#6b717a"/>
    </linearGradient>
    <linearGradient id="${k}lip" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#f2f4f7"/><stop offset=".5" stop-color="#6f757e"/><stop offset="1" stop-color="#c9cdd3"/>
    </linearGradient>
    <linearGradient id="${k}sill" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#fff" stop-opacity=".09"/>
    </linearGradient>
    <radialGradient id="${k}shadow" cx=".5" cy=".5" r=".5">
      <stop offset="0" stop-color="#000" stop-opacity=".95"/><stop offset="1" stop-color="#000" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="${k}fade" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#fff" stop-opacity=".9"/><stop offset=".7" stop-color="#fff" stop-opacity="0"/>
    </linearGradient>
    <mask id="${k}mask" maskUnits="userSpaceOnUse" x="-40" y="150" width="480" height="64">
      <rect x="-40" y="150" width="480" height="64" fill="url(#${k}fade)"/>
    </mask>
  </defs>
  <g id="${k}body">
    <path class="paint" fill="url(#${k}paint)" d="M38 128L30 126C24 124 22 118 22 110L22 92C22 84 24 78 28 72L46 46C50 40 56 36 64 34C90 29 140 26 196 26L232 27C244 28 252 31 260 37L298 64C322 68 346 74 362 80C372 85 378 92 379 102L380 116C380 124 376 128 368 129L343.6 129A37 37 0 1 0 272.4 129L127.6 129A37 37 0 1 0 56.4 129Z"/>
    <path d="M128 104C180 102 230 102 274 104L272 129L128 129Z" fill="rgba(0,0,0,.22)"/>
    <path class="roof" d="M28 72L46 46C50 40 56 36 64 34C90 29 140 26 196 26L232 27C244 28 252 31 260 37L296 65L287 72Z"/>
    <path d="M64 34C90 29 140 26 196 26L232 27C244 28 252 31 260 37" fill="none" stroke="rgba(255,255,255,.32)" stroke-width="1.1"/>
    <path class="glass" fill="url(#${k}glass)" d="M64 70C66 60 72 50 80 45C100 38 140 35 196 34L228 35C238 36 246 39 253 44L284 70C210 71 130 71 64 70Z"/>
    <path class="cabin" fill="url(#${k}cabin)" d="M64 70C66 60 72 50 80 45C100 38 140 35 196 34L228 35C238 36 246 39 253 44L284 70C210 71 130 71 64 70Z"/>
    <path d="M175 34.5L182 34.3L183.5 71L176.5 71Z" fill="#050608"/>
    <path d="M104 37.5L111 37L114 71L107 71Z" fill="#050608"/>
    <path d="M262 58C266 54 274 54 278 57L279 62C274 63 266 63 263 62Z" fill="url(#${k}paint)" stroke="rgba(0,0,0,.5)" stroke-width=".8"/>
    <path class="hl" d="M28 84C120 80 260 78 356 82"/>
    <path d="M64 71.5L284 70.5" stroke="rgba(255,255,255,.16)" stroke-width=".9" fill="none"/>
    <path class="seam" d="M263 72C259 92 257 108 260 122M180 72L181 127M120 72C124 90 127 102 130 114"/>
    <rect x="222" y="86" width="18" height="3" rx="1.5" fill="rgba(0,0,0,.55)"/><rect x="222" y="85.4" width="18" height="1" rx=".5" fill="rgba(255,255,255,.18)"/>
    <rect x="140" y="87" width="18" height="3" rx="1.5" fill="rgba(0,0,0,.55)"/><rect x="140" y="86.4" width="18" height="1" rx=".5" fill="rgba(255,255,255,.18)"/>
    <path d="M54.3 129A39 39 0 1 1 129.7 129M270.3 129A39 39 0 1 1 345.7 129" fill="none" stroke="#0a0b0d" stroke-width="5"/>
    <path d="M130 112L270 112L270 123L130 123Z" fill="url(#${k}sill)"/>
    <rect x="128" y="124" width="144" height="6" rx="3" fill="#0a0b0d"/><path d="M131 124.2L269 124.2" stroke="rgba(255,255,255,.12)" stroke-width=".8"/>
    <path d="M367 108L378 110" stroke="#050608" stroke-width="3" stroke-linecap="round"/>
    <path d="M24 128.5L56 129M346 129L368 129.5" stroke="#0a0b0d" stroke-width="3" stroke-linecap="round"/>
    <path d="M354 82C362 84 370 87 377 93" fill="none" stroke="#f4f7ff" stroke-width="2.2" stroke-linecap="round"/>
    <path d="M24 86C25 80 27 76 30 71" fill="none" stroke="#ff3b30" stroke-width="2.4" stroke-linecap="round"/>
    <path d="M24 112L29 112.6" stroke="#7a1712" stroke-width="2" stroke-linecap="round"/>
    <rect class="port" x="339.5" y="88.5" width="8" height="5.5" rx="2"/>
    ${wheel(92)}${wheel(308)}
  </g>
  <ellipse cx="200" cy="150" rx="186" ry="9" fill="url(#${k}shadow)"/>
  <ellipse cx="92" cy="150" rx="34" ry="3.5" fill="#000"/><ellipse cx="308" cy="150" rx="34" ry="3.5" fill="#000"/>
  <g class="reflection-wrap" mask="url(#${k}mask)"><use href="#${k}body" class="reflection" transform="matrix(1 0 0 -1 0 300)"/></g>
  <path class="cable" d="M343.5 92C356 99 370 110 381 126C389 138 396 148 426 151"/>
  <path class="cable-hi" d="M343.5 91C356 98 370 109 381 125C389 137 396 147 426 150"/>
</svg>`;
}

// ---------------------------------------------------------------- ressort (amortissement critique par défaut)
// raideur = (2π / réponse)², amortissement = 4π · ζ / réponse : les deux réglages de l'interface d'Apple.
function spring({ from, to, velocity = 0, response = 0.36, damping = 1, onUpdate }) {
  const k = (2 * Math.PI / response) ** 2, c = 4 * Math.PI * damping / response;
  let x = from - to, v = velocity, last = performance.now(), id = 0, stopped = false;
  const done = new Promise(res => {
    if (REDUCED || document.hidden) { onUpdate(to); res(); return; }  // onglet caché : pas d'images, on pose
    const step = now => {
      if (stopped) return res();
      const dt = Math.min(1 / 30, (now - last) / 1000); last = now;
      for (let i = 0; i < 4; i++) { const h = dt / 4; v += (-k * x - c * v) * h; x += v * h; }
      onUpdate(to + x);
      if (Math.abs(x) < 0.3 && Math.abs(v) < 6) { onUpdate(to); res(); return; }
      id = requestAnimationFrame(step);
    };
    id = requestAnimationFrame(step);
  });
  return { done, stop: () => { stopped = true; cancelAnimationFrame(id); } };
}
const project = (v, d = 0.998) => (v / 1000) * d / (1 - d);  // où le geste emmène la feuille si on la lâche

// ---------------------------------------------------------------- feuille du bas
let sheetClose = null, sheetY = 0, sheetH = 0, sheetAnim = null;
function setSheetY(y) {
  sheetY = y;
  sheet.style.transform = `translateY(${Math.max(y, -24)}px)`;
  scrim.style.opacity = String(Math.max(0, Math.min(1, 1 - y / (sheetH || 1))));
}
function openSheet(html, mount) {
  sheetAnim?.stop();
  sheetBody.innerHTML = html;
  sheet.hidden = false; scrim.hidden = false;
  sheet.scrollTop = 0;
  if (mount) mount(sheetBody);
  sheetH = sheet.offsetHeight;
  setSheetY(sheetH);
  sheetAnim = spring({ from: sheetH, to: 0, response: 0.42, damping: 1, onUpdate: setSheetY });
  sheet.focus({ preventScroll: true });
}
function hideSheet() {
  sheet.hidden = true; scrim.hidden = true; sheetBody.innerHTML = ''; scrim.style.opacity = '';
  if (sheetClose) { const f = sheetClose; sheetClose = null; f(); }
}
function closeSheet(velocity = 0, instant = false) {
  if (sheet.hidden) return Promise.resolve();
  sheetAnim?.stop();
  if (instant) { hideSheet(); return Promise.resolve(); }
  sheetH = sheet.offsetHeight;
  sheetAnim = spring({ from: sheetY, to: sheetH + 20, velocity, response: 0.34, damping: 1, onUpdate: setSheetY });
  return sheetAnim.done.then(() => { if (sheetY >= sheetH) hideSheet(); });
}
scrim.addEventListener('click', () => closeSheet());
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !sheet.hidden) closeSheet(); });

// glisser la feuille : elle suit le doigt, puis on projette l'élan pour décider (fermer ou revenir)
(function dragSheet() {
  let start = null, samples = [], dragging = false;
  const y = e => (e.touches ? e.touches[0] : e).clientY;
  const begin = e => {
    if (sheet.hidden) return;
    const onGrab = e.target.closest('.grab');
    if (!onGrab && sheet.scrollTop > 0) return;
    if (e.target.closest('input, select, textarea, input[type=range]')) return;
    sheetAnim?.stop();
    start = { y: y(e), base: sheetY, grab: !!onGrab }; samples = [{ t: performance.now(), y: sheetY }]; dragging = !!onGrab;
  };
  const move = e => {
    if (!start) return;
    const dy = y(e) - start.y;
    if (!dragging) { if (dy > 8 && sheet.scrollTop <= 0) dragging = true; else if (dy < -4) { start = null; return; } else return; }
    if (e.cancelable) e.preventDefault();
    const raw = start.base + dy;
    const val = raw < 0 ? -(Math.abs(raw) * 60 * .55) / (60 + .55 * Math.abs(raw)) : raw;  // élastique vers le haut
    setSheetY(val);
    samples.push({ t: performance.now(), y: val }); if (samples.length > 6) samples.shift();
  };
  const end = () => {
    if (!start) return;
    const wasDragging = dragging; start = null; dragging = false;
    if (!wasDragging) return;
    const a = samples[0], b = samples[samples.length - 1];
    const v = b && a && b.t > a.t ? (b.y - a.y) / ((b.t - a.t) / 1000) : 0;
    if (sheetY + project(v) > sheetH * 0.45) closeSheet(v);
    else sheetAnim = spring({ from: sheetY, to: 0, velocity: v, response: 0.36, damping: 0.86, onUpdate: setSheetY });
  };
  sheet.addEventListener('touchstart', begin, { passive: true });
  sheet.addEventListener('touchmove', move, { passive: false });
  sheet.addEventListener('touchend', end);
  sheet.addEventListener('touchcancel', end);
  sheet.addEventListener('mousedown', e => { if (e.target.closest('.grab')) { begin(e); const mm = ev => move(ev), mu = () => { end(); removeEventListener('mousemove', mm); removeEventListener('mouseup', mu); }; addEventListener('mousemove', mm); addEventListener('mouseup', mu); } });
})();

// ---------------------------------------------------------------- navigation
let home = null;       // dernier /api/home
let cleanup = null;    // nettoyage de l'onglet courant (carte)
let introDone = false; // l'entrée en scène n'a lieu qu'une fois
let current = null;    // onglet affiché
const routes = { voiture: viewCar, bornes: viewMap, trajets: viewTrips, bilan: viewBilan, plus: viewMore };
const TABS = Object.keys(routes);
function route() {
  let [path, query = ''] = location.hash.replace(/^#\/?/, '').split('?');
  if (path === 'reglages') {  // ancien onglet Réglages (liens des notifications déjà envoyées)
    history.replaceState(null, '', /parking=1/.test(query) ? '#/plus/stationnement' : '#/plus');
    path = location.hash.slice(2);
  }
  const parts = (path || 'voiture').split('/');
  const name = routes[parts[0]] ? parts[0] : 'voiture';
  document.querySelectorAll('.tabs a').forEach(a => { a.classList.toggle('on', a.dataset.tab === name); if (a.dataset.tab === name) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
  document.querySelector('.tabs .hilite').style.transform = `translateX(${TABS.indexOf(name) * 100}%)`;
  if (cleanup) { cleanup(); cleanup = null; }
  closeSheet(0, true);
  view.className = name === 'bornes' ? 'full' : '';
  window.scrollTo(0, 0);
  current = name;
  updateBand();
  if (!home && name !== 'voiture') loadHome().catch(() => {});  // le bandeau de charge en a besoin partout
  routes[name](parts.slice(1));
}
window.addEventListener('hashchange', route);

// ---------------------------------------------------------------- l'état de la voiture, partagé par les onglets
// `home._at` : l'heure où l'état a été reçu, pour que « relevé il y a 2 min » vieillisse avec l'écran ouvert (revue
// d'usage du 16/12/2026, C8 : six minutes après l'arrêt du serveur, l'écran disait encore « il y a 2 min »).
let offlineSince = null;  // serveur injoignable : l'heure du dernier état reçu ; null quand il répond
const unreachable = e => e?.status === 0 || e?.status >= 502;
async function loadHome() {
  let h;
  try { h = await api('/api/home'); }
  catch (e) { if (home && unreachable(e)) offlineSince ??= home._at; throw e; }
  h._at = Date.now();
  home = h; offlineSince = null;
  applyPaint(home.prefs?.paint);
  CAL_ID = home.calendar_id || null;
  updateBand();
  return home;
}
// après un changement (limite, rappel, préférences) : redessine ce qui montre la voiture, sans toucher aux autres onglets
function rerender() {
  updateBand();
  if (current === 'voiture') { renderCar(); loadBrief(); loadWeather(); }
}
// L'état est relu chaque minute tant que la page est visible (un appel local, sans réseau extérieur), et dès qu'elle
// revient au premier plan (appli posée sur l'écran d'accueil rouverte le lendemain). Rien n'a changé : seul l'âge du
// relevé avance ; sinon l'onglet Voiture est redessiné (pas pendant qu'une feuille est ouverte).
const homeSig = h => JSON.stringify(h, (k, v) => ['age_min', 'gps_age_min', 'checked_min', '_at'].includes(k) ? undefined : v);
let refreshing = false, carStale = false;
async function refreshHome() {
  if (document.hidden || refreshing || !home) return;
  refreshing = true;
  const sig = homeSig(home), wasOff = offlineSince != null;
  try { await loadHome(); }
  catch (e) {
    if (current === 'voiture' && sheet.hidden && offlineSince != null) { if (wasOff) ageTick(); else renderCar(); }
    return;
  } finally { refreshing = false; }
  if (current !== 'voiture') return;
  carStale ||= wasOff || homeSig(home) !== sig;
  if (carStale && sheet.hidden) { carStale = false; renderCar(); loadBrief(); loadWeather(); }
  else ageTick();
}
setInterval(refreshHome, 60000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshHome(); });

// ---------------------------------------------------------------- le bandeau de charge, au-dessus des onglets
// Comme le mini-lecteur de l'appli Musique : présent sur tous les onglets pendant une session de charge, sauf sur
// Voiture qui montre déjà la charge ; un appui ouvre le détail.
const acc = document.getElementById('acc');
acc.onclick = () => liveSheet();
function updateBand() {
  const s = home?.session, c = home?.car;
  const show = !!s && current !== 'voiture';
  acc.hidden = !show;
  document.body.classList.toggle('has-acc', show);
  if (!show) return;
  const a = s.advice || {}, soc = c?.soc ?? s.last_soc, kw = c?.power_kw;
  const line = c?.charging
    ? `${a.eta_target ? `${a.target_soc} % vers ${hm(a.eta_target)}` : 'En charge'}${s.station_name ? `, ${s.station_name}` : ''}`
    : a.unplug_by ? `Débranche avant ${hm(a.unplug_by)}` : `Branchée${s.station_name ? ` sur ${s.station_name}` : ''}, ne charge pas`;
  acc.className = `acc ${c?.charging ? 'on' : 'idle'}`;
  acc.innerHTML = `<i class="acc-ico">${I.boltFill}</i>
    <span class="acc-main"><b>${fr(soc)} %</b><small>${esc(line)}</small></span>
    <span class="acc-kw">${c?.charging && kw ? `${c.power_source === 'voiture' ? '' : '≈ '}${fr(kw, kw < 10 ? 1 : 0)}<small>kW</small>` : ''}</span>
    <span class="acc-bar" aria-hidden="true"><i style="transform:scaleX(${(soc ?? 0) / 100})"></i></span>`;
}

function liveSheet() {
  const s = home?.session; if (!s) return;
  openSheet(`<h2 id="sheetTitle">${home.car?.charging ? 'Charge en cours' : 'Branchée'}</h2>${liveBlock(s, home.car)}`, b => {
    b.querySelectorAll('[data-remind]').forEach(x => x.onclick = remindSheet);
    b.querySelectorAll('[data-limit]').forEach(x => x.onclick = chargeSheet);
    loadCurve();
  });
}

// ---------------------------------------------------------------- onglet Voiture
const carName = n => (n || 'Ma voiture').replace(/^Renault\s+/i, '').replace(/\s+\d+\s*kWh$/i, '');
const displayName = h => h?.prefs?.nickname || carName(h?.profile?.name);

async function viewCar() {
  if (!home) {
    view.innerHTML = `<div class="top"><div><h1>&nbsp;</h1><p class="where">&nbsp;</p></div></div>
      <div class="stage"><div class="carbox">${carSvg('')}</div></div>`;
  } else renderCar();
  try { await loadHome(); } catch (e) {
    if (e.status === 401) return;  // la demande de clé est déjà à l'écran
    if (current !== 'voiture') return;
    if (home && offlineSince != null) { renderCar(); return; }  // l'écran reste, avec la ligne « Serveur injoignable »
    view.innerHTML = `<div class="top"><div><h1>Électron libre</h1></div></div><div class="brief bad"><h2>Le serveur ne répond pas.</h2><p>${e.status === 0
      ? 'Vérifie que le serveur tourne et que cet appareil le joint (Tailscale est-il actif ?), puis recharge la page.' : esc(e.message)}</p></div>`;
    return;
  }
  if (current !== 'voiture') return;  // on a changé d'onglet entre-temps
  renderCar();
  loadBrief();
  loadWeather();
}

function stateLine(c, s) {
  if (!c) return ['Pas encore de relevé de la voiture.', 'warn'];
  const adv = s?.advice || {};
  if (c.charging) return [`En charge${c.power_kw ? `, ${c.power_source === 'voiture' ? '' : '≈ '}${fr(c.power_kw, c.power_kw < 10 ? 1 : 0)} kW` : ''}${adv.eta_target ? `, ${adv.target_soc} % vers ${hm(adv.eta_target)}` : ''}`, 'ok'];
  if (c.plugged) return s ? ['Branchée, ne charge pas', 'warn'] : ['Branchée', ''];
  if (c.soc != null && c.soc < 20) return ['Batterie basse', 'bad'];
  return ['Débranchée', ''];
}

// climat : chaud si dehors il fait frais, sinon frais
const climateKind = c => (c?.outside_temp ?? c?.inside_temp ?? 10) < 18 ? 'warm' : 'cold';
// la clim telle qu'on peut l'affirmer (8/12/2026) : la voiture ne remonte son état qu'à ses moments, parfois jamais
const climOn = c => c?.hvac_state ? ['on', 'starting'].includes(c.hvac_state) : c?.hvac === 'on';
const climStoppable = c => c?.hvac_state ? ['on', 'on_stale', 'starting', 'stopping'].includes(c.hvac_state) : c?.hvac === 'on';

// L'âge du relevé, qui avance avec l'écran ouvert. Quand le serveur a interrogé Renault bien après la dernière
// nouvelle de la voiture (elle dort), on dit les deux : la voiture n'a rien envoyé, mais le serveur a bien regardé.
function ageText(h) {
  const c = h?.car;
  if (!c || c.age_min == null) return '';
  const el = (Date.now() - (h._at || Date.now())) / 60000;
  const age = Math.round(c.age_min + el), chk = h.health?.checked_min;
  if (chk != null) {
    const k = Math.round(chk + el);
    if (age >= 60 && age - k >= 30) return `, vue par Renault ${ago(age)}, vérifié ${ago(k)}`;
  }
  return `, relevé ${ago(age)}`;
}
// Sous le titre de l'onglet Voiture, ce qui empêche l'appli de suivre la voiture, avec quoi faire : serveur injoignable,
// compte Renault pas relié ou à reconnecter, Renault en panne ou qui limite (champ `health` de /api/home), adresse de
// la maison absente (`home_set`). Un vieux serveur sans ces champs : rien de plus. Une liste groupée d'iOS, un point
// rouge quand il faut agir, un rond gris quand il n'y a qu'à attendre.
const offlineText = () => `Ce que tu vois date de la dernière connexion, ${ago(Math.round((Date.now() - offlineSince) / 60000))}.`;
// une ligne d'alerte : la première phrase (ou ce qui précède les deux-points) en titre, la suite en gris dessous
function splitMsg(m) {
  const s = String(m).trim(), x = /\.\s/.exec(s) || /\s:\s/.exec(s);
  if (!x || !x.index) return [s.replace(/\.$/, ''), ''];
  const rest = s.slice(x.index + x[0].length);
  return [s.slice(0, x.index), rest[0].toUpperCase() + rest.slice(1) + (/[.!?»]$/.test(rest) ? '' : '.')];
}
// `tiled` : dans une liste à pictogrammes (Plus), le point prend la place d'un pictogramme, pour que les textes s'alignent
const noticeRow = (cls, t, s, id, tiled) => `<div class="row"${id ? ` id="${id}"` : ''}>${tiled ? `<span class="tile"><span class="dot ${cls}"></span></span>` : `<span class="dot ${cls}"></span>`}
  <div class="main"><div class="t wrap">${esc(t)}</div>${s ? `<div class="s">${esc(s)}</div>` : ''}</div></div>`;
function notices(h) {
  const out = [];
  if (offlineSince != null) out.push(noticeRow('bad', 'Serveur injoignable', offlineText(), 'offline'));
  const hl = h.health;
  if (hl && hl.vehicle && hl.vehicle !== 'ok' && hl.text) out.push(noticeRow(['login', 'auth'].includes(hl.vehicle) ? 'bad' : 'warn', ...splitMsg(hl.text)));
  if (h.home_set === false) out.push(noticeRow('warn', 'Adresse de la maison inconnue', 'Indique ton adresse dans config.yaml (home.address), puis redémarre.'));
  return out.length ? `<div class="list" id="notices" style="margin-top:14px">${out.join('')}</div>` : '';
}
// sans redessiner l'écran : l'âge du relevé et celui de la dernière connexion
function ageTick() {
  const a = document.getElementById('age');
  if (a && home) a.textContent = ageText(home);
  const o = document.querySelector('#offline .s');
  if (o && offlineSince != null) o.textContent = offlineText();
}

function renderCar() {
  const h = home, c = h.car, s = h.session;
  carStale = false;
  // le mot du jour et la météo déjà affichés restent en place pendant qu'on les relit (pas de clignotement)
  const oldBrief = document.getElementById('brief'), oldWx = document.getElementById('wx');
  const briefHtml = oldBrief && !oldBrief.classList.contains('skel') ? oldBrief.outerHTML
    : '<div class="brief skel" id="brief"><h2>&nbsp;</h2><p>&nbsp;</p></div>';
  const intro = !introDone && !REDUCED && !document.hidden;
  const where = !c ? 'Pas encore de relevé' : [
    (c.plugged && s?.station_name && s.id_station !== 'maison' ? `${c.charging ? 'En charge' : 'Branchée'} sur ${s.station_name}`
      : `${c.plugged ? (c.charging ? 'En charge' : 'Branchée') : 'Garée'} ${c.place || ''}`.trim())
      + (c.away && c.home_km ? `, à ${fr(c.home_km)}\u00a0km` : ''),
  ].filter(Boolean).join(', ');
  const photo = h.prefs?.visual !== 'dessin' && (h.vehicle?.views || []).includes('droite');
  const limit = h.limit || s?.advice?.target_soc || null;
  const [st, stCls] = stateLine(c, s);
  const soc = c?.soc;
  const hv = climOn(c) ? climateKind(c) : '';
  const lvl = soc == null ? '' : soc < 20 ? 'crit' : '';  // sous 20 % : rouge, comme l'iPhone (plus d'étape orange)
  view.innerHTML = `
  <div class="top">
    <div class="toprow"><button class="name" id="nm"><h1>${esc(displayName(h))}</h1>${I.down}</button>
      <div class="fresh" id="fresh"><button id="refresh" aria-label="Actualiser l'état de la voiture">${I.refresh}</button></div></div>
    <p class="where">${esc(where)}<span class="age" id="age">${esc(ageText(h))}</span></p>
    ${h.can?.demo ? '<p class="demo-note">Voiture de démonstration : rien ne part vers une vraie voiture.</p>' : ''}
    <div class="idline">${h.vehicle?.plate ? plateHtml(h.vehicle.plate) : ''}<span class="wx" id="wx">${oldWx?.querySelector('.wxi') ? oldWx.innerHTML
      : c?.outside_temp != null ? `${fr(c.outside_temp)}\u00a0°C` : ''}</span></div>
    ${notices(h)}
  </div>
  <div class="stage ${c?.charging ? 'charging' : lvl ? 'low' : ''} ${intro ? 'intro' : ''}">
    <div class="carbox ${photo ? 'photo' : ''}">
      ${photo ? `<div class="pic-wrap ${c?.plugged ? 'plugged' : ''} ${c?.charging ? 'charging' : ''}"><img class="pic" src="${imgUrl('droite')}" alt="Ta voiture"><img class="pic refl" src="${imgUrl('droite')}" alt=""><i class="port"></i></div>`
        : carSvg(`${c?.plugged ? 'plugged' : ''} ${c?.charging ? 'charging' : ''} ${hv ? 'hvac-' + hv : ''}`)}
    </div>
    <div class="readout">
      <div class="soc"><span id="socN">${soc != null ? (intro ? 0 : Math.round(soc)) : '?'}</span><sup>%</sup></div>
      <div class="range"><b>${c?.range_km != null ? fr(c.range_km) : '?'}<small>km</small></b><span>autonomie annoncée</span></div>
    </div>
    <div class="gauge ${c?.charging ? 'charging' : lvl}" role="meter" aria-label="Batterie" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${soc ?? 0}">
      <div class="track"></div><div class="fill" style="transform:scaleX(${intro ? 0 : (soc ?? 0) / 100})"></div>
      ${limit && limit < 100 ? `<div class="limit" style="left:${limit}%"></div>` : ''}
    </div>
    ${s ? '' : `<p class="status ${stCls}"><span class="led"></span>${esc(st)}</p>`}
  </div>
  ${s ? chargeCard(s, c) : briefHtml}
  <div class="controls">
    ${ctl('cClimat', I.fan, 'Clim', climDetail(h, c), hv, !h.can.hvac)}
    ${ctl('cCharge', I.bolt, 'Charge', limit ? `limite ${limit}\u00a0%` : '', c?.charging ? 'on' : '')}
    ${ctl('cFind', I.pin, 'Retrouver', c?.gps_age_min != null ? `vue ${ago(c.gps_age_min)}` : '', '', !(c?.lat || h.can.horn))}
  </div>
  ${carRows(h)}`;
  document.getElementById('refresh').onclick = refreshCar;
  document.getElementById('nm').onclick = carSheet;
  document.getElementById('cClimat').onclick = climateSheet;
  document.getElementById('cCharge').onclick = chargeSheet;
  document.getElementById('cFind').onclick = () => findSheet(c, h.can.horn);
  view.querySelector('[data-row=fiche]')?.addEventListener('click', carSheet);
  document.getElementById('live')?.addEventListener('click', liveSheet);
  if (intro && soc != null) {
    introDone = true;
    const g = view.querySelector('.gauge'), n = document.getElementById('socN');
    requestAnimationFrame(() => setTimeout(() => {
      if (!g.isConnected) return;  // redessiné entre-temps (nouveau relevé) : ne pas écrire l'ancien % dans le nouvel écran
      g.querySelector('.fill').style.transform = `scaleX(${soc / 100})`;
      countUp(n, Math.round(soc), 1150);
    }, 350));
  } else introDone = true;
}

// la silhouette de la voiture, de profil, pour la carte (dessin original)
const CAR_SIDE = '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M2.2 15.6v-2.7c0-1 .6-1.8 1.5-2.1l1.6-.5 2.2-2.6c.6-.7 1.4-1.1 2.3-1.1h4c.8 0 1.6.3 2.2.9l2.6 2.6 2 .5c.8.2 1.4 1 1.4 1.8v3.2c0 .5-.4.8-.8.8h-.8a2.4 2.4 0 0 0-4.8 0H9a2.4 2.4 0 0 0-4.8 0H3c-.5 0-.8-.3-.8-.8Z"/><circle cx="6.6" cy="16.6" r="1.7" fill="currentColor"/><circle cx="18" cy="16.6" r="1.7" fill="currentColor"/></svg>';

// une commande ronde : son nom, et où ça en est (22/12/2026 : l'état était répété dans une ligne juste dessous)
const ctl = (id, ico, t, detail, cls = '', off = false) => `<button class="ctl ${cls}" id="${id}" ${off ? 'disabled' : ''}><i>${ico}</i><b>${esc(t)}</b>${detail ? `<span>${esc(detail)}</span>` : ''}</button>`;

// la clim : son état quand elle tourne ou qu'un ordre est en route, le préchauffage prévu, sinon l'habitacle
function climDetail(h, c) {
  if (!h.can?.hvac) return h.health?.vehicle === 'login' ? 'Renault à relier' : 'pas disponible';
  if (climStoppable(c)) return c?.hvac_label || 'en marche';
  const due = h.comfort?.next?.due;
  return due ? `prévue ${when(due)}` : c?.inside_temp != null ? `${fr(c.inside_temp)}\u00a0°C dedans` : '';
}

// sous la voiture, comme dans l'appli Tesla : des lignes posées sur le fond (pictogramme, titre, précision grise,
// chevron), un filet fin qui part du texte ; seulement ce que rien d'autre ne dit à l'écran (22/12/2026)
function carRows(h) {
  const m = h.month || {};
  const month = [m.km != null ? `${fr(m.km)}\u00a0km` : '', m.charges ? `${m.charges} recharge${m.charges > 1 ? 's' : ''}` : 'aucune recharge'].filter(Boolean).join(', ');
  const row = (ico, t, sub, attrs, tag = 'button') => `<${tag} class="row" ${attrs}>
    <span class="tile" aria-hidden="true">${ico}</span><div class="main"><div class="t">${esc(t)}</div><div class="s">${esc(sub)}</div></div>${I.chev}</${tag}>`;
  return `<nav class="tl" aria-label="La voiture">
    ${row(G.cal, 'Ce mois-ci', month, 'href="#/bilan"', 'a')}
    ${row(G.car, 'Ma voiture', 'Nom, teinte, fiche Renault', 'data-row="fiche"')}
  </nav>`;
}

function countUp(el, to, ms) {
  const t0 = performance.now();
  const step = now => {
    if (!el.isConnected) return;  // l'écran a été redessiné entre-temps
    const p = Math.min(1, (now - t0) / ms), e = 1 - Math.pow(1 - p, 3);
    el.textContent = Math.round(to * e);
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
const skel = n => Array.from({ length: n }, () => '<div class="skel-row"></div>').join('');

// ---------------------------------------------------------------- météo à la voiture
async function loadWeather() {
  const w = await api('/api/weather').catch(() => null);
  const el = document.getElementById('wx');
  if (!w || w.temp == null || !el) return;
  el.innerHTML = `${wxIcon(w.icon)}<b>${fr(w.temp)}\u00a0°C</b> ${esc(w.label)}${w.trend ? `, ${esc(w.trend)}` : ''}`;
}

// ---------------------------------------------------------------- historique des charges
const KIND_TXT = { rapide: 'rapide', '24 kW': 'rapide 24 kW', lente: 'lente', 'avortée': 'avortée' };
function chargeRow(c) {
  const cost = c.paid_eur != null ? `${fr(c.paid_eur, 2)} €` : c.est_eur != null ? `≈ ${fr(c.est_eur, 2)} €` : `${fr(c.kwh, 1)} kWh`;
  const sub = c.paid_eur != null ? 'payés' : c.est_eur != null ? `${fr(c.kwh, 1)} kWh` : '';
  const where = c.station_name || `borne inconnue, ${KIND_TXT[c.kind] || c.kind}`;
  return `<button class="row ch" data-ts="${esc(c.start_ts)}"><div class="main">
    <div class="t">${when(c.start_ts)}</div>
    <div class="s">${esc(where)}</div>
    <div class="s">${fr(c.soc_start)} → ${fr(c.soc_end)} %, ${c.minutes != null ? dur(c.minutes) : '?'}${c.avg_kw && c.kind !== 'avortée' ? `, ${fr(c.avg_kw, 1)} kW` : ''}</div>
    <div class="seg"><i class="${c.fast ? 'fast' : ''}" style="left:${c.soc_start}%;width:${Math.max(1, c.soc_end - c.soc_start)}%"></i></div></div>
    <div class="end"><b>${cost}</b><div class="s">${sub}</div></div></button>`;
}
async function chargeSheet2(c, onDone) {
  if (!c) return;
  const favs = await api('/api/favorites?radius_km=200').catch(() => ({ items: [], far: [] }));
  const opts = [...favs.items, ...favs.far].map(f => ({ id: f.id_station, name: f.name }));
  openSheet(`
    <h2 id="sheetTitle">Charge du ${new Date(c.start_ts).toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' })}</h2>
    <p class="sub">${hm(c.start_ts)}${c.end_ts ? ` → ${hm(c.end_ts)}` : ''}, ${esc(c.station_name || 'borne inconnue')}${c.station_source ? ` (${esc(c.station_source)})` : ''}</p>
    <div class="seg" style="height:8px;margin:4px 0 14px"><i class="${c.fast ? 'fast' : ''}" style="left:${c.soc_start}%;width:${Math.max(1, c.soc_end - c.soc_start)}%"></i></div>
    <dl class="kv">
      <dt>Batterie</dt><dd>${fr(c.soc_start)} → ${fr(c.soc_end)} %</dd>
      <dt>Énergie</dt><dd>${fr(c.kwh, 1)} kWh</dd>
      <dt>Durée</dt><dd>${c.minutes != null ? dur(c.minutes) : '?'}</dd>
      <dt>Puissance moyenne</dt><dd>${c.avg_kw ? fr(c.avg_kw, 1) + ' kW' : '?'} (${esc(KIND_TXT[c.kind] || c.kind)})</dd>
      <dt>Coût estimé</dt><dd>${c.est_eur != null ? `${fr(c.est_eur, 2)} € (${c.est_source === 'réseau' ? 'prix habituel du réseau' : c.est_source === 'qualicharge' ? 'prix publié' : 'tarif de la borne'})` : 'borne inconnue'}</dd>
      ${c.paid_eur != null ? `<dt>Payé</dt><dd>${fr(c.paid_eur, 2)} €</dd>` : ''}
    </dl>
    ${c.note ? `<p class="note">${esc(c.note)}</p>` : ''}
    <label class="label">C'était où ?</label>
    <div class="chips" id="where">${opts.map(o => `<button class="chip ${o.id === c.id_station ? 'on' : ''}" data-id="${esc(o.id)}">${esc(o.name)}</button>`).join('')}${c.id_station ? '<button class="chip" data-id="">Je ne sais pas</button>' : ''}</div>
    <p class="note">Tes bornes favorites. Une autre borne : mets-la en favorite depuis sa fiche.</p>
    <label class="label" for="paid">Prix payé (€), d'après ta facture</label>
    <div class="inline"><input class="field" id="paid" inputmode="decimal" value="${c.paid_eur != null ? esc(String(c.paid_eur).replace('.', ',')) : ''}" placeholder="${c.est_eur != null ? fr(c.est_eur, 2) : '0,00'}"><button class="btn" id="paidGo">Enregistrer</button></div>`, b => {
    const save = body => run(async () => {
      const r = await api('/api/charges/annotate', { method: 'POST', body: { start_ts: c.start_ts, ...body } });
      Object.assign(c, r); await closeSheet(); if (onDone) onDone(); return r;
    }, 'C\'est noté')();
    b.querySelectorAll('[data-id]').forEach(x => x.onclick = () => save(x.dataset.id ? { id_station: x.dataset.id } : { clear_station: true }));
    b.querySelector('#paidGo').onclick = () => { const v = b.querySelector('#paid').value.trim().replace(',', '.'); save({ paid_eur: v ? parseFloat(v) : -1 }); };
  });
}

// ---------------------------------------------------------------- onglet Plus
// Ce qui se règle une fois et ne sert pas tous les jours, rangé comme les Réglages d'iOS : une liste, chaque ligne
// ouvre une page courte. Notifications rangées par thème (demande du 7/12/2026 : « trop de choses dans la cloche »).
const NOTIF_GROUPS = [
  ['batterie', 'Batterie et trajets', ['veille', 'trajet', 'soir_dehors', 'soir_maison', 'weekend', 'semaine', 'batterie_basse']],
  ['charge', 'Pendant la charge', ['branchement', 'heure_limite', 'fin_charge', 'anomalie']],
  ['voiture', 'Voiture et outil', ['prechauffage', 'bilan', 'systeme']],
];
const G = {  // pictogrammes des lignes de Plus (dessins originaux, trait fin)
  car: '<svg viewBox="0 0 24 24"><path d="M4 15.5V12l2.2-4.4A2 2 0 0 1 8 6.5h8a2 2 0 0 1 1.8 1.1L20 12v3.5M4 15.5h16M4 15.5v2h2.5v-2M17.5 15.5v2H20v-2M7 12h10"/></svg>',
  euro: '<svg viewBox="0 0 24 24"><path d="M17.5 6.8A6.3 6.3 0 1 0 17.5 17.2M4.5 10.5h9M4.5 13.5h9"/></svg>',
  pin: '<svg viewBox="0 0 24 24"><path d="M12 21s7-6.1 7-11.5A7 7 0 0 0 5 9.5C5 14.9 12 21 12 21Z"/><circle cx="12" cy="9.5" r="2.5"/></svg>',
  batterie: '<svg viewBox="0 0 24 24"><rect x="3" y="7.5" width="16" height="9" rx="2.2"/><path d="M21.5 10.5v3M6.5 10.5v3M9.5 10.5v3"/></svg>',
  charge: '<svg viewBox="0 0 24 24"><path d="M13 3 5 14h6l-1 7 8-11h-6l1-7Z"/></svg>',
  voiture: '<svg viewBox="0 0 24 24"><path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15L6 16ZM10 20.5a2.2 2.2 0 0 0 4 0"/></svg>',
  park: '<svg viewBox="0 0 24 24"><path d="M9 18V6h4.5a3.5 3.5 0 0 1 0 7H9"/></svg>',
  cal: '<svg viewBox="0 0 24 24"><rect x="4" y="5.5" width="16" height="14" rx="2.5"/><path d="M4 10h16M8.5 3.5v4M15.5 3.5v4"/></svg>',
  phone: '<svg viewBox="0 0 24 24"><rect x="7" y="3" width="10" height="18" rx="2.5"/><path d="M10.5 18h3"/></svg>',
  browser: '<svg viewBox="0 0 24 24"><rect x="4.5" y="5" width="15" height="10.5" rx="1.8"/><path d="M2.5 18.5h19"/></svg>',
  watch: '<svg viewBox="0 0 24 24"><rect x="7" y="6.5" width="10" height="11" rx="3"/><path d="M9.2 6.5 9.8 3h4.4l.6 3.5M9.2 17.5l.6 3.5h4.4l.6-3.5"/></svg>',
};
const tile = (k, cls = k) => `<span class="tile ${cls}" aria-hidden="true">${G[k]}</span>`;
const hashPath = () => location.hash.replace(/^#\/?/, '').split('?')[0] || 'voiture';
const subTop = (title, sub) => `<div class="top"><a class="back" href="#/plus">${I.left}Plus</a><h1>${esc(title)}</h1>${sub ? `<p class="where">${esc(sub)}</p>` : ''}</div>`;
const notifToggle = n => `<label class="row toggle"><div class="main"><div class="t wrap">${esc(n.title)}</div><div class="s">${esc(n.help)}</div></div><input type="checkbox" data-k="${n.kind}" ${n.on ? 'checked' : ''}></label>`;
// ntfy pas réglé : rien ne part, et l'appli le dit au lieu d'afficher « Toutes activées » (revue d'usage du 16/12/2026,
// C1). Champ `notify` de /api/home ; un vieux serveur ne l'envoie pas : rien de plus.
const notifOff = () => home?.notify?.configured === false;
function notifAlert(tiled = true) {
  const n = home?.notify;
  if (n?.configured === false) return noticeRow('bad', 'Aucune notification ne peut partir', 'Règle ntfy : README, section Notifications.', null, tiled);
  if (n?.configured && n.buttons === false) return noticeRow('warn', 'Les boutons des notifications sont coupés',
    'Règle api.public_url dans config.yaml (l\'adresse https de ton serveur), puis redémarre.', null, tiled);
  return '';
}
function wireToggles(box) {
  box.querySelectorAll('[data-k]').forEach(x => x.onchange = run(async () => {
    await api('/api/notifications', { method: 'POST', body: { [x.dataset.k]: x.checked } }); return x.checked;
  }, on => on ? 'Activée' : 'Coupée'));
}
function parkingSummary(pk) {
  if (!pk?.end) return 'Date de fin de l\'abonnement pas notée';
  if (pk.days_left == null) return 'Abonnement résident';
  return pk.days_left < 0 ? `Abonnement terminé depuis ${fr(-pk.days_left)} j` : `Fin de l'abonnement dans ${fr(pk.days_left)} j`;
}
const tariffText = f => !f ? 'tarif enregistré' : [f.eur_kwh != null ? `${fr(f.eur_kwh, 2)} €/kWh` : '', f.eur_min != null ? `${fr(f.eur_min, 2)} €/min${f.time_from && f.time_to ? ` de ${f.time_from} à ${f.time_to}` : ''}` : '',
  f.idle_eur_min != null ? `occupation ${fr(f.idle_eur_min, 2)} €/min` : ''].filter(Boolean).join(', ');

async function viewMore(sub = []) {
  if (sub[0]) return morePage(sub[0]);
  view.innerHTML = `<div class="top"><div class="toprow"><h1>Plus</h1></div></div><div id="more"><div class="list" style="margin-top:22px">${skel(5)}</div></div>`;
  const [list, pk, places, tariffs, devs, st] = await Promise.all(
    ['/api/notifications', '/api/parking', '/api/places', '/api/my-tariffs', '/api/v1/devices', '/api/v1/settings'].map(p => api(p).catch(() => null)));
  if (!home) await loadHome().catch(() => null);
  if (hashPath() !== 'plus') return;  // on est passé ailleurs entre-temps
  const box = document.getElementById('more');
  if (!list) { box.innerHTML = '<p class="empty">Le serveur ne répond pas.</p>'; return; }
  const byKind = Object.fromEntries(list.map(n => [n.kind, n]));
  const v = home?.vehicle || {};
  const carSub = [home?.prefs?.nickname || carName(home?.profile?.name), v.plate ? fmtPlate(v.plate) : ''].filter(Boolean).join(', ');
  const nT = tariffs?.length || 0;
  box.innerHTML = `
    <section class="block" style="margin-top:22px"><div class="list">
      <button class="row nav" id="mCar">${tile('car', 'veh')}<div class="main"><div class="t">Ma voiture</div><div class="s">${esc(carSub || 'Fiche, teinte, petit nom')}</div></div>${I.chev}</button>
      <a class="row nav" href="#/plus/tarifs">${tile('euro')}<div class="main"><div class="t">Mes tarifs</div><div class="s">${nT ? `${nT} borne${nT > 1 ? 's' : ''}` : 'Relevés sur les bornes, prioritaires'}</div></div>${I.chev}</a>
      <a class="row nav" href="#/plus/lieux">${tile('pin', 'lieu')}<div class="main"><div class="t">Mes lieux</div><div class="s">${places?.length ? esc(places.map(p => p.name).join(', ')) : 'Aucun lieu enregistré'}</div></div>${I.chev}</a>
      <a class="row nav" href="#/plus/appareils">${tile('phone')}<div class="main"><div class="t">Appareils</div><div class="s">${devs?.length ? esc(devs.map(d => d.name).join(', ')) : 'Relier un iPhone par QR code'}</div></div>${I.chev}</a>
    </div></section>
    <section class="block"><header><h2>Notifications</h2></header><div class="list">
      ${notifAlert()}
      ${NOTIF_GROUPS.map(([k, title, kinds]) => {
        const ks = kinds.filter(x => byKind[x]), on = ks.filter(x => byKind[x].on).length;
        const sub = notifOff() ? 'Rien ne partira : ntfy n\'est pas réglé' : on === ks.length ? 'Toutes activées' : on ? `${on} sur ${ks.length} activées` : 'Toutes coupées';
        return `<a class="row nav" href="#/plus/notif-${k}">${tile(k)}<div class="main"><div class="t">${esc(title)}</div><div class="s">${sub}</div></div>${I.chev}</a>`;
      }).join('')}
      <a class="row nav" href="#/plus/stationnement">${tile('park')}<div class="main"><div class="t">Stationnement</div><div class="s">${esc(parkingSummary(pk))}${byKind.stationnement && !byKind.stationnement.on ? ', rappel coupé' : ''}</div></div>${I.chev}</a>
      ${st?.app_links == null ? '' : `<label class="row toggle">${tile('phone')}<div class="main"><div class="t wrap">Ouvrir les rappels dans l'appli de l'iPhone</div><div class="s">Sinon, leurs boutons ouvrent ce site.</div></div><input type="checkbox" id="mLinks" ${st.app_links ? 'checked' : ''}></label>`}
    </div></section>
    <section class="block"><div class="list">
      <div class="row">${tile('cal')}<div class="main"><div class="t">Calendrier « Charge Voiture »</div><div class="s">${home?.calendar_connected ?? CAL_ID
        ? 'Branché, relu toutes les 5 min. Un événement = un trajet ; un séjour = un aller et un retour.'
        : 'Pas encore branché. Copie l\'adresse secrète iCal du calendrier (Google Agenda, Paramètres, « Intégrer l\'agenda ») dans CHARGEPLAN_ICAL_URL, fichier .env, puis redémarre.'}</div></div></div>
    </div></section>
    ${notifOff() ? '' : '<p class="note">Les rappels que tu demandes toi-même (« rappelle-moi de débrancher ») partent toujours.</p>'}`;
  // proposé seulement une fois l'appli de l'iPhone reliée et à jour : c'est elle qui l'allume (22/12/2026)
  box.querySelector('#mLinks')?.addEventListener('change', e => run(async () => {
    await api('/api/v1/settings', { method: 'POST', body: { app_links: e.target.checked } }); return e.target.checked;
  }, on => on ? 'Dans l\'appli' : 'Dans le navigateur')());
  box.querySelector('#mCar').onclick = async () => { if (!home) await loadHome().catch(() => null); if (home) carSheet(); };
}

async function morePage(page) {
  const grp = NOTIF_GROUPS.find(g => page === 'notif-' + g[0]);
  if (grp) {
    view.innerHTML = subTop(grp[1], 'Ce que tu veux recevoir, et quand. Tout le reste se tait.') + `<div id="pg"><div class="list" style="margin-top:22px">${skel(3)}</div></div>`;
    const list = await api('/api/notifications').catch(e => ({ error: e.message }));
    const box = document.getElementById('pg');
    if (!box) return;
    if (list.error) { box.innerHTML = `<p class="empty">${esc(list.error)}</p>`; return; }
    const byKind = Object.fromEntries(list.map(n => [n.kind, n]));
    if (!home) await loadHome().catch(() => null);
    const alert = notifAlert(false);
    box.innerHTML = `${alert ? `<div class="list" style="margin-top:22px">${alert}</div>` : ''}
      <div class="list" style="margin-top:22px">${grp[2].filter(k => byKind[k]).map(k => notifToggle(byKind[k])).join('')}</div>`;
    wireToggles(box);
    return;
  }
  if (page === 'stationnement') return parkingPage();
  if (page === 'lieux') return placesPage();
  if (page === 'tarifs') return tariffsPage();
  if (page === 'appareils') return devicesPage();
  history.replaceState(null, '', '#/plus'); viewMore();
}

// ---- les appareils reliés : un QR code à usage unique remplace la clé à coller (8/12/2026)
// pictogramme d'après le nom : le navigateur (« Chrome sur Mac »), la voiture, la montre, sinon un téléphone
const devKind = d => d.role === 'owner' || / sur |navigateur|chrome|safari|firefox|edge/i.test(d.name) ? 'browser'
  : /voiture|automotive/i.test(d.name) ? 'car' : /watch|montre/i.test(d.name) ? 'watch' : 'phone';
function onDay(ts) {  // « aujourd'hui à 17:26 », « hier à 9:05 », « le 1er décembre à 20:14 »
  const x = new Date(ts), now = new Date(), y = new Date(now); y.setDate(now.getDate() - 1);
  const n = x.getDate();
  const day = x.toDateString() === now.toDateString() ? 'aujourd\'hui' : x.toDateString() === y.toDateString() ? 'hier'
    : `le ${n === 1 ? '1er' : n} ${x.toLocaleDateString('fr-FR', { month: 'long' })}${x.getFullYear() !== now.getFullYear() ? ` ${x.getFullYear()}` : ''}`;
  return `${day} à ${hm(x)}`;
}
function devLine(d) {
  const parts = [`${d.role === 'owner' ? 'navigateur principal, relié' : 'relié'} ${onDay(d.created_ts)}`];
  if (!d.current && d.last_seen_ts && new Date(d.last_seen_ts) - new Date(d.created_ts) > 120e3)
    parts.push(`utilisé ${ago(Math.round((Date.now() - new Date(d.last_seen_ts)) / 60e3))}`);
  const s = parts.join(', ');
  return s[0].toUpperCase() + s.slice(1);
}

// L'adresse du QR code doit être joignable par l'autre appareil : l'iPhone refuse le http hors de lui-même et des
// adresses Tailscale (ios/Shared/Server.swift), et « localhost » ne mène qu'à l'appareil qui l'ouvre.
function pairWarning(webUrl, web) {
  let u;
  try { u = new URL(webUrl); } catch (e) { return null; }
  const h = u.hostname.toLowerCase();
  if (['localhost', '127.0.0.1', '[::1]'].includes(h) || h.endsWith('.localhost'))
    return `Cette adresse ne marche que sur cette machine. Ouvre cette page par l'adresse que ${web ? 'l\'autre appareil' : 'l\'iPhone'} peut joindre.`;
  const ts = /^100\.(\d+)\.\d+\.\d+$/.exec(h);
  if (!web && u.protocol === 'http:' && !(ts && +ts[1] >= 64 && +ts[1] <= 127))
    return 'L\'iPhone refusera cette adresse (pas de https). Ouvre cette page par l\'adresse https de ton serveur (tailscale serve).';
  return null;
}

async function devicesPage() {
  view.innerHTML = subTop('Appareils', 'Chaque appareil a sa propre clé, donnée une seule fois par un QR code ou un lien, jamais tapée.')
    + '<div id="pg"><div class="list" style="margin-top:22px">' + skel(2) + '</div></div>';
  let timer = null;
  const box = document.getElementById('pg');
  const draw = (devs, fresh = null) => {
    if (!document.getElementById('pg')) return;
    clearInterval(timer);
    const owners = devs.filter(d => d.role === 'owner').length;
    const rows = devs.map(d => `<div class="row dev${d.id === fresh ? ' just' : ''}">${tile(devKind(d), 'dev-ic')}<div class="main">
      <div class="t-line"><span class="t">${esc(d.name)}</span>${d.current ? '<span class="here">Cet appareil</span>' : ''}</div>
      <div class="s">${esc(devLine(d))}</div></div>
      ${d.role === 'owner' && owners < 2 ? '' : `<button class="btn small" data-rm="${d.id}" data-me="${d.current ? 1 : ''}">Retirer</button>`}</div>`).join('');
    box.innerHTML = `<div class="list" style="margin-top:22px">${rows || '<p class="empty">Aucun appareil relié pour l\'instant.</p>'}</div>
      <div id="qr"></div>
      <div id="adds"><button class="btn go wide" id="addDev" style="margin-top:18px">Relier un iPhone</button>
      <button class="btn wide" id="addWeb" style="margin-top:10px">Relier un navigateur</button></div>
      <p class="note">Seul le navigateur principal relie ou retire un appareil. Retirer un appareil coupe sa clé tout de suite : téléphone perdu, prêté ou changé.</p>`;
    box.querySelectorAll('[data-rm]').forEach(b => b.onclick = run(async () => {
      if (!confirm(b.dataset.me ? 'Retirer ce navigateur ? Il faudra le relier à nouveau.' : 'Retirer cet appareil ? Sa clé ne marchera plus.')) return;
      draw(await api(`/api/v1/devices/${b.dataset.rm}`, { method: 'DELETE' }));
    }, 'Appareil retiré'));
    const close = () => { clearInterval(timer); box.querySelector('#qr').innerHTML = ''; box.querySelector('#adds').hidden = false; };
    // `owner` : le lien relie un navigateur principal de plus (il pourra relier et retirer des appareils), décidé le
    // 16/12/2026 pour ne plus dépendre d'un seul navigateur ; `origin` : l'adresse par laquelle ce navigateur voit le
    // serveur, que le serveur peut reprendre dans le QR code quand api.public_url est vide
    const show = (web, owner = false) => run(async () => {
      const p = await api('/api/v1/pairing', { method: 'POST', body: { origin: location.origin, owner: !!(web && owner) } });
      // `warning` du serveur : ce que l'iPhone fera de l'adresse ; pour un navigateur, seul « localhost » pose problème
      const warn = web ? pairWarning(p.web_url, true) : p.warning || pairWarning(p.web_url, false);
      const known = new Set(devs.map(d => d.id)), until = new Date(p.expires);
      const total = Math.max(1, (until - Date.now()) / 1000);
      const steps = web
        ? ['Vise ce code avec l\'appareil photo de l\'autre appareil, ou copie le lien et ouvre-le dans l\'autre navigateur.',
          'Électron libre s\'y ouvre, déjà relié : rien à taper.']
        : ['Ouvre l\'appareil photo de l\'iPhone et vise ce code.',
          'Touche « Ouvrir dans Électron libre ».',
          'Confirme avec « Relier cet iPhone ».'];
      const q = box.querySelector('#qr');
      q.innerHTML = `<section class="pair" aria-labelledby="pairT">
        <div class="pair-head"><h2 id="pairT">${web ? 'Relier un navigateur' : 'Relier un iPhone'}</h2>
          <button class="btn small ghost" id="pairX">Annuler</button></div>
        ${web ? `<div class="list"><label class="row toggle"><div class="main"><div class="t">Navigateur principal</div>
          <div class="s">Peut relier et retirer des appareils</div></div><input type="checkbox" id="pairOwner" ${owner ? 'checked' : ''}></label></div>` : ''}
        <div class="pair-qr" id="pairQr">${web ? p.web_svg : p.svg}</div>
        <div class="pair-time" aria-hidden="true"><i id="pairBar"></i></div>
        <p class="pair-left" id="pairLeft" aria-live="polite"></p>
        ${warn ? `<div class="list" style="margin-top:12px">${noticeRow('bad', ...splitMsg(warn))}</div>` : ''}
        <ol class="steps">${steps.map(s => `<li>${s}</li>`).join('')}</ol>
        ${web ? '<button class="btn wide" id="copyLink">Copier le lien</button>' : ''}
        ${!web && /iPhone|iPad/.test(navigator.userAgent) ? `<a class="btn wide" id="pairOpen" href="${esc(p.url)}">Relier cet iPhone</a>` : ''}
        <p class="pair-alt">${web ? (owner ? 'Ce navigateur aura sa propre clé et pourra relier et retirer des appareils, comme celui-ci. Retirable ici.'
            : 'Ce navigateur aura sa propre clé, retirable ici.') + ` Appli posée sur l'écran d'accueil d'un iPhone : copie le lien, ouvre l'appli, colle-le.`
          : 'L\'appli est déjà ouverte ? Plus, Serveur et clé, « Scanner le QR code du serveur ».'}</p>
      </section>`;
      q.querySelector('#pairX').onclick = close;
      q.querySelector('#pairOwner')?.addEventListener('change', e => show(true, e.target.checked)());  // un autre code, de l'autre rôle
      q.querySelector('#copyLink')?.addEventListener('click', run(async () => { await navigator.clipboard.writeText(p.web_url); }, 'Lien copié, valable une seule fois'));
      box.querySelector('#adds').hidden = true;
      q.querySelector('.pair').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      const tick = async () => {
        const left = Math.max(0, Math.round((until - Date.now()) / 1000));
        const el = document.getElementById('pairLeft');
        if (!el) return clearInterval(timer);
        document.getElementById('pairBar').style.transform = `scaleX(${left / total})`;
        if (!left) {
          clearInterval(timer);
          document.getElementById('pairQr').classList.add('gone');
          document.querySelectorAll('#copyLink, #pairOpen').forEach(x => x.remove());  // un lien mort ne se copie pas
          el.innerHTML = 'Code périmé. <button class="link" id="pairAgain">Nouveau code</button>';
          document.getElementById('pairAgain').onclick = show(web, owner);
          return;
        }
        el.textContent = `Valable encore ${Math.floor(left / 60)} min ${String(left % 60).padStart(2, '0')} s, une seule fois.`;
        if (left % 3 === 0) {  // un nouvel appareil s'est relié : on l'annonce
          const now = await api('/api/v1/devices').catch(() => null);
          const added = now?.find(d => !known.has(d.id));
          if (added) { draw(now, added.id); toast(`${added.name} vient d'être relié. Pas toi ? Retire-le ici.`); }
        }
      };
      clearInterval(timer);
      timer = setInterval(tick, 1000);
      tick();
    });
    box.querySelector('#addDev').onclick = show(false);
    box.querySelector('#addWeb').onclick = show(true);
  };
  const devs = await api('/api/v1/devices').catch(e => ({ error: e.message }));
  if (devs.error) { box.innerHTML = `<p class="empty">${esc(devs.error)}</p>`; return; }
  draw(devs);
}

async function parkingPage() {
  view.innerHTML = subTop('Stationnement', 'Le rappel de fin de l\'abonnement résident.') + `<div id="pg"><div class="list" style="margin-top:22px">${skel(3)}</div></div>`;
  let list, pk;
  try { [list, pk] = await Promise.all([api('/api/notifications'), api('/api/parking')]); }
  catch (e) { document.getElementById('pg').innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
  const box = document.getElementById('pg');
  if (!box) return;
  const n = list.find(x => x.kind === 'stationnement');
  const st = pk.settings || {};
  const endLocal = pk.end ? pk.end.slice(0, 10) : '';
  const nextEnd = pk.end ? (() => { const d = new Date(pk.end); d.setMonth(d.getMonth() + 1); return d.toISOString().slice(0, 10); })() : '';
  const ev = pk.end ? { title: 'Fin abonnement résident', depart: pk.end } : null;
  // à la même heure que la fin actuelle : les périodes s'enchaînent (fin à 20 h, la suivante aussi)
  const endTime = pk.end ? pk.end.slice(10, 16) : 'T22:00';
  const longDay = d => new Date(d).toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' }) + ' à ' + new Date(d).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
  // état du rappel (20/12/2026) : en pause, reporté (« pas payé, rappelle-moi dans une semaine ») ou prochain rappel
  const snoozed = pk.snooze_until && new Date(pk.snooze_until) > new Date();
  const stateRow = pk.paused
    ? `<div class="row"><div class="main"><div class="t">En pause</div><div class="s wrap">Plus de rappel jusqu'au prochain paiement noté.</div></div><button class="btn small" id="pkResume">Reprendre</button></div>`
    : snoozed
      ? `<div class="row"><div class="main"><div class="t">Reporté</div><div class="s wrap">Prochain rappel ${esc(longDay(pk.snooze_until))}.</div></div><button class="btn small ghost" id="pkResume">Annuler le report</button></div>`
      : pk.next_reminder
        ? `<div class="row"><div class="main"><div class="t">Prochain rappel</div><div class="s wrap">${esc(longDay(pk.next_reminder))}</div></div><button class="btn small ghost" id="pkPause">Mettre en pause</button></div>`
        : '';
  box.innerHTML = `
    ${n ? `<div class="list" style="margin-top:22px">${notifToggle(n)}</div>` : ''}
    <section class="block"><header><h2>Abonnement</h2></header><div class="list">
      <div class="row"><div class="main"><div class="t">Fin de l'abonnement</div><div class="s">${pk.zone ? `Zone ${esc(pk.zone)}` : 'Zone inconnue'}${pk.price_eur ? `, ${fr(pk.price_eur, 0)} € le mois` : ''}${pk.source === 'calendrier' ? ', date lue dans ton calendrier' : ''}${pk.days_left != null ? (pk.days_left < 0 ? `, terminé depuis ${fr(-pk.days_left, 0)} j` : `, dans ${fr(pk.days_left, 0)} j`) : ''}</div></div></div>
      <div class="row"><div class="inline" style="width:100%"><input class="field" type="date" id="pkEnd" value="${esc(endLocal)}" aria-label="Date de fin"><button class="btn" id="pkGo">Enregistrer</button></div></div>
      ${pk.end ? `<div class="row"><button class="btn small" id="pkRenew">J'ai renouvelé</button>${ev && CAL_ID ? `<a class="btn small ghost" target="_blank" rel="noopener" href="${esc(gcalLink(ev, CAL_ID))}">Ajouter au calendrier</a>` : ''}</div>` : ''}
    </div></section>
    <section class="block"><header><h2>Le rappel</h2></header><div class="list">
      ${stateRow}
      <div class="row"><div class="main"><div class="t wrap">Jours avant</div></div>
        <div class="chips">${[1, 2, 3, 5].map(d => `<button class="chip ${st.lead_days === d ? 'on' : ''}" data-lead="${d}">${d} j</button>`).join('')}</div></div>
      <div class="row"><div class="main"><div class="t">À quelle heure</div></div><input class="field" type="time" id="pkH" value="${esc(st.hour || '19:00')}" style="width:auto" aria-label="Heure du rappel"></div>
      <label class="row toggle"><div class="main"><div class="t wrap">Tous les jours jusqu'au renouvellement</div><div class="s">Même après la fin, tant que la nouvelle date n'est pas notée.</div></div><input type="checkbox" id="pkD" ${st.daily ? 'checked' : ''}></label>
    </div></section>`;
  wireToggles(box);
  const save = body => run(async () => { await api('/api/parking/settings', { method: 'POST', body }); }, 'Réglage enregistré')();
  box.querySelectorAll('[data-lead]').forEach(x => x.onclick = () => { box.querySelectorAll('[data-lead]').forEach(y => y.classList.toggle('on', y === x)); save({ lead_days: +x.dataset.lead }); });
  box.querySelector('#pkH').onchange = e => save({ hour: e.target.value });
  box.querySelector('#pkD').onchange = e => save({ daily: e.target.checked });
  box.querySelector('#pkRenew')?.addEventListener('click', () => { box.querySelector('#pkEnd').value = nextEnd; box.querySelector('#pkEnd').focus(); toast('Vérifie la date de fin, puis Enregistrer'); });
  box.querySelector('#pkPause')?.addEventListener('click', run(async () => { await api('/api/parking/pause', { method: 'POST' }); parkingPage(); }, 'Rappels en pause'));
  box.querySelector('#pkResume')?.addEventListener('click', run(async () => { await api('/api/parking/resume', { method: 'POST' }); parkingPage(); }, 'Rappels relancés'));
  box.querySelector('#pkGo').onclick = run(async () => {
    const v = box.querySelector('#pkEnd').value;
    await api('/api/parking', { method: 'POST', body: { end: v ? v + endTime : '' } });
    parkingPage();
  }, 'Date de fin enregistrée');
}

async function placesPage() {
  view.innerHTML = subTop('Mes lieux', 'Les endroits où tu vas souvent : un nom suffit ensuite pour un trajet.') + `<div id="pg"><div class="list" style="margin-top:22px">${skel(2)}</div></div>`;
  const places = await api('/api/places').catch(e => ({ error: e.message }));
  const pl = document.getElementById('pg');
  if (!pl) return;
  if (places.error) { pl.innerHTML = `<p class="empty">${esc(places.error)}</p>`; return; }
  pl.innerHTML = `<div class="list" style="margin-top:22px">${places.length ? places.map(p => `<div class="row"><div class="main"><div class="t">${esc(p.name)}</div><div class="s">${esc(p.address || '')}</div></div>
      <button class="btn small ghost" data-x="${esc(p.name)}" aria-label="Supprimer ${esc(p.name)}">${I.trash}</button></div>`).join('') : '<div class="empty">Aucun lieu enregistré.</div>'}</div>
    <section class="block"><header><h2>Ajouter un lieu</h2></header>
      <div class="inline"><input class="field" id="pn" placeholder="Nom (Chalet)" aria-label="Nom du lieu"><input class="field" id="pa" placeholder="Adresse" aria-label="Adresse"></div>
      <button class="btn wide" style="margin-top:8px" id="pGo">Enregistrer ce lieu</button></section>`;
  pl.querySelectorAll('[data-x]').forEach(b => b.onclick = run(async () => { await api('/api/places/' + encodeURIComponent(b.dataset.x), { method: 'DELETE' }); placesPage(); }, 'Lieu supprimé'));
  pl.querySelector('#pGo').onclick = run(async () => {
    const name = pl.querySelector('#pn').value.trim(), address = pl.querySelector('#pa').value.trim();
    if (!name || !address) throw new Error('Indique un nom et une adresse');
    await api('/api/places', { method: 'POST', body: { name, address } }); placesPage();
  }, 'Lieu enregistré');
}

async function tariffsPage() {
  view.innerHTML = subTop('Mes tarifs', 'Les prix que tu as relevés sur une borne ou dans son appli. Ils passent avant tout le reste.') + `<div id="pg"><div class="list" style="margin-top:22px">${skel(2)}</div></div>`;
  const ts = await api('/api/my-tariffs').catch(e => ({ error: e.message }));
  const box = document.getElementById('pg');
  if (!box) return;
  if (ts.error) { box.innerHTML = `<p class="empty">${esc(ts.error)}</p>`; return; }
  box.innerHTML = `<div class="list" style="margin-top:22px">${ts.length ? ts.map(t => `<button class="row" data-id="${esc(t.id_station)}"><div class="main"><div class="t">${esc(t.name)}</div><div class="s">${esc(tariffText(t.form))}</div></div>${I.chev}</button>`).join('')
    : '<div class="empty"><b>Aucun tarif relevé.</b>Sur la fiche d\'une borne, « Mon tarif » : recopie ce qu\'elle affiche.</div>'}</div>`;
  box.querySelectorAll('[data-id]').forEach(b => b.onclick = () => { const t = ts.find(x => x.id_station === b.dataset.id); tariffSheet({ id_station: t.id_station, name: t.name }, tariffsPage); });
}

// ---------------------------------------------------------------- mes bornes favorites, en direct
function sinceText(iso) {
  if (!iso) return '';
  const d = new Date(iso), now = new Date(), y = new Date(now); y.setDate(now.getDate() - 1);
  if (d.toDateString() === now.toDateString()) return ` depuis ${hm(d)}`;
  if (d.toDateString() === y.toDateString()) return ` depuis hier ${hm(d)}`;
  return ` depuis le ${d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'numeric' })}`;
}
const rankTxt = n => n === 1 ? '1re' : `${n}e`;

function favRow(e) {
  const seen = { true: 0, false: 0 };
  const pts = e.points.map(p => {
    seen[p.dc] += 1;
    const n = e.points.filter(x => x.dc === p.dc).length > 1 ? ` ${seen[p.dc]}` : '';
    return `<span class="pt ${p.tone}"><i></i>${p.dc ? 'Rapide' : 'Lent'}${n}, ${fr(p.kw)} kW : ${esc(p.label)}${p.state === 'inconnu' ? '' : sinceText(p.since)}</span>`;
  }).join('');
  return `<button class="row fav" data-st="${esc(e.id_station)}"><span class="rank">${e.rank}</span>
    <div class="main"><div class="t">${esc(e.name)}</div><div class="pts">${pts || '<span class="pt off"><i></i>pas d\'état publié</span>'}</div></div>
    <div class="end"><b>${priceCell(e)}</b><div class="s">${dist(e.distance_km)}</div></div></button>`;
}

// ---------------------------------------------------------------- le mot du jour et la batterie prévue
async function loadBrief() {
  let b;
  try { b = await api('/api/brief'); } catch (e) { const el = document.getElementById('brief'); if (el) el.remove(); return; }
  const el = document.getElementById('brief');
  if (el) {
    el.className = `brief ${b.tone}`;
    // le texte qui dit quoi faire est déjà dans le bandeau sous le titre (champ `health`) : pas deux fois à l'écran
    const shown = b.detail && home?.health?.vehicle && home.health.vehicle !== 'ok' && b.detail === home.health.text;
    el.innerHTML = `<h2>${esc(b.title)}</h2>${b.detail && !shown ? `<p>${esc(b.detail)}</p>` : ''}
      ${(b.extra || []).map(x => `<div class="extra">${I.snow}<span>${esc(x)}</span></div>`).join('')}`;
  }
  const fc = b.forecast, blk = document.getElementById('fcBlock');
  if (!fc || !blk || (!fc.rate && !fc.trips.length)) return;
  blk.hidden = false;
  document.getElementById('fcRate').textContent = fc.rate ? `${fr(fc.rate.pct_day, 1)} % par jour` : '';
  document.getElementById('fc').innerHTML = forecastSvg(fc) + `<p class="basis">${esc(capitalize(fc.basis))}, plus les grands trajets connus.</p>`;
}
const capitalize = s => s ? s[0].toUpperCase() + s.slice(1) : s;

function forecastSvg(fc) {
  const W = 340, Hh = 156, L = 8, R = 30, T = 14, B = 26;
  const pts = fc.points.map(p => ({ ...p, x: +new Date(p.t) }));
  const t0 = pts[0].x, t1 = pts[pts.length - 1].x;
  const X = t => L + (t - t0) / (t1 - t0 || 1) * (W - L - R);
  const Y = s => T + (1 - Math.max(0, s) / 100) * (Hh - T - B);
  const cb = fc.charge_by ? +new Date(fc.charge_by.t) : null;
  // découpe : ce qui précède le moment de recharger (plein), ce qui suit (pointillé pâle)
  const before = [], after = [];
  for (let i = 0; i < pts.length; i++) {
    const p = pts[i];
    if (cb == null || p.x <= cb) before.push(p);
    if (cb != null && p.x >= cb) after.push(p);
    const n = pts[i + 1];
    if (cb != null && n && p.x < cb && n.x > cb) {
      const f = (cb - p.x) / (n.x - p.x), m = { x: cb, soc: p.soc + (n.soc - p.soc) * f };
      before.push(m); after.unshift(m);
    }
  }
  // après le moment de recharger : en pointillé, jusqu'à 0 % seulement
  const z = after.findIndex(p => p.soc <= 0);
  if (z > 0) { const a = after[z - 1], b = after[z]; after.splice(z, after.length, { x: a.x + (b.x - a.x) * a.soc / ((a.soc - b.soc) || 1), soc: 0 }); }
  const line = a => a.map((p, i) => `${i ? 'L' : 'M'}${X(p.x).toFixed(1)} ${Y(p.soc).toFixed(1)}`).join('');
  const area = before.length > 1 ? `${line(before)}L${X(before[before.length - 1].x).toFixed(1)} ${Y(0)}L${X(before[0].x).toFixed(1)} ${Y(0)}Z` : '';
  const today = new Date().toDateString();
  const days = fc.days.map(d => {
    const mid = new Date(d.date + 'T12:00:00');
    const x = Math.max(X(t0) + 12, Math.min(W - R - 8, X(+mid)));
    const isToday = mid.toDateString() === today;
    return `<text class="ax ${isToday ? 'today' : ''}" x="${x.toFixed(1)}" y="${Hh - 6}" text-anchor="middle">${isToday ? 'auj.' : esc(d.label.split(' ')[0])}</text>`;
  }).join('');
  const sepX = fc.days.slice(0, -1).map(d => X(+new Date(d.date + 'T23:59:00'))).map(x => `<line class="grid" x1="${x.toFixed(1)}" x2="${x.toFixed(1)}" y1="${T}" y2="${Hh - B}"/>`).join('');
  const trips = (fc.trips || []).map(t => { const x = X(+new Date(t.t)), y = Y(t.soc_before); return `<circle class="mk trip" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="4"/><text class="lab" x="${x.toFixed(1)}" y="${(y - 9).toFixed(1)}" text-anchor="middle">${esc(t.title.slice(0, 14))}</text>`; }).join('');
  let mark = '';
  if (cb != null) {
    const m = before[before.length - 1], x = X(m.x), y = Y(m.soc);
    const adv = fc.charge_by.advise ? new Date(fc.charge_by.advise) : null;
    const lab = adv ? `brancher ${adv.toDateString() === today ? 'ce soir' : JOURS[adv.getDay()] + ' soir'}` : 'recharger';
    const anchor = x > W - R - 60 ? 'end' : x < 70 ? 'start' : 'middle';
    mark = `<circle class="mk" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="5"/><text class="lab amber" x="${(anchor === 'middle' ? x : anchor === 'start' ? x - 4 : x + 4).toFixed(1)}" y="${(y + 21).toFixed(1)}" text-anchor="${anchor}">${lab}</text>`;
  }
  return `<svg viewBox="0 0 ${W} ${Hh}" role="img" aria-label="Batterie prévue sur sept jours">
    <defs><linearGradient id="fcArea" x1="0" y1="0" x2="0" y2="1"><stop offset="0" style="stop-color:var(--charge);stop-opacity:.32"/><stop offset="1" style="stop-color:var(--volt-deep);stop-opacity:0"/></linearGradient>
      <linearGradient id="fcLine" gradientUnits="userSpaceOnUse" x1="0" y1="${Y(100)}" x2="0" y2="${Y(0)}"><stop offset="0" style="stop-color:var(--volt-ice)"/><stop offset=".55" style="stop-color:var(--volt)"/><stop offset="1" style="stop-color:var(--volt-deep)"/></linearGradient></defs>
    ${sepX}
    <line class="grid" x1="${L}" x2="${W - R}" y1="${Y(100)}" y2="${Y(100)}"/><line class="grid" x1="${L}" x2="${W - R}" y1="${Y(50)}" y2="${Y(50)}"/>
    <line class="grid" x1="${L}" x2="${W - R}" y1="${Y(0)}" y2="${Y(0)}"/>
    <text class="ax" x="${W - R + 6}" y="${Y(100) + 4}">100</text><text class="ax" x="${W - R + 6}" y="${Y(50) + 4}">50</text>
    <line class="floor" x1="${L}" x2="${W - R}" y1="${Y(fc.floor)}" y2="${Y(fc.floor)}"/><text class="ax" x="${W - R + 6}" y="${Y(fc.floor) + 4}" style="fill:var(--amber)">${fc.floor}</text>
    ${area ? `<path class="area" d="${area}"/>` : ''}
    ${after.length > 1 ? `<path class="line after" d="${line(after)}"/>` : ''}
    <path class="line" d="${line(before)}"/>
    <circle class="mk now" cx="${X(t0).toFixed(1)}" cy="${Y(pts[0].soc).toFixed(1)}" r="4.5"/>
    ${trips}${mark}${days}
  </svg>`;
}

// ---------------------------------------------------------------- la charge en direct
// sur l'onglet Voiture, la carte courte ; le détail (courbe, rappel, limite) s'ouvre en feuille
function chargeCard(s, c) {
  const a = s.advice || {}, kw = c?.power_kw;
  return `<button class="live mini" id="live" aria-label="Détail de la charge">
    <div class="mini-top">
      <div class="kw">${kw && c?.charging ? (c?.power_source === 'voiture' ? '' : '≈ ') + fr(kw, kw < 10 ? 1 : 0) : c?.charging ? '…' : '0'}<small>kW</small></div>
      <div class="mini-eta"><b>${fr(c?.soc ?? s.last_soc)} → ${a.target_soc ?? '?'} %</b><span>${c?.charging ? (a.eta_target ? `fin vers ${hm(a.eta_target)}` : 'fin pas encore connue') : 'ne charge pas'}</span></div>
      ${I.chev}
    </div>
    <p>${esc(s.station_name || 'Borne inconnue')}${a.cost_to_target != null ? `, ${fr(a.cost_to_target, 2)} € prévus` : ''}</p>
    ${a.unplug_by ? `<p class="warn">Débranche avant ${hm(a.unplug_by)}</p>` : ''}
  </button>`;
}

function liveBlock(s, c) {
  const a = s.advice || {};
  const kw = c?.power_kw;
  const remind = s.remind === 'off' ? 'Pas de rappel de débranchement.'
    : s.remind === 'target' ? `Je te préviens vers ${a.eta_target ? hm(a.eta_target) : '?'}.`
    : s.remind === 'time' ? 'Rappel de débranchement programmé.' : '';
  return `<section class="live" id="live">
    <div class="kw">${kw ? (c?.power_source === 'voiture' ? '' : '≈ ') + fr(kw, kw < 10 ? 1 : 0) : c?.charging ? '…' : '0'}<small>kW</small></div>
    <p class="src">${kw ? (c?.power_source && c.power_source !== 'voiture' ? `Estimés d'après ${c.power_source === 'montée du %' ? 'la montée du % depuis le branchement' : 'le temps restant annoncé par la voiture'} : elle n'envoie pas sa puissance.` : 'Puissance envoyée par la voiture.') : c?.charging ? 'Puissance pas encore connue.' : ''}</p>
    <div class="row3">
      <div><b>${fr(c?.soc ?? s.last_soc)} → ${a.target_soc ?? '?'} %</b><span>objectif</span></div>
      <div><b>${a.eta_target ? hm(a.eta_target) : '?'}</b><span>fin prévue</span></div>
      <div><b>${a.cost_to_target != null ? fr(a.cost_to_target, 2) + ' €' : '?'}</b><span>coût prévu</span></div>
    </div>
    <p>${esc(s.station_name || 'Borne inconnue')}${s.dc ? ', charge rapide' : ''}. ${esc(capitalize(a.target_reason || ''))}.</p>
    ${a.unplug_by ? `<p class="warn">Débranche avant ${hm(a.unplug_by)} : ${esc(a.unplug_reason)}.</p>` : ''}
    ${(a.warnings || []).map(w => `<p class="warn">${esc(w)}.</p>`).join('')}
    <div id="curve"></div>
    ${remind ? `<p>${remind}</p>` : ''}
    <div class="acts"><button class="btn small" data-remind>Me rappeler de débrancher</button><button class="btn small" data-limit>Limite</button></div>
  </section>`;
}

async function loadCurve() {
  const el = document.getElementById('curve');
  if (!el) return;
  try { el.innerHTML = curveSvg(await api('/api/session/curve')); } catch (e) { el.innerHTML = ''; }
}

function curveSvg(cv) {
  const W = 340, Hh = 120, L = 4, R = 30, T = 10, B = 20;
  const plan = cv.plan.map(p => ({ ...p, x: +new Date(p.t) }));
  const real = cv.real.map(p => ({ ...p, x: +new Date(p.t) }));
  const tgt = plan.find(p => p.soc >= cv.target) || plan[plan.length - 1];
  const t0 = plan[0].x, t1 = Math.max(tgt.x + (tgt.x - t0) * 0.25, real.length ? real[real.length - 1].x : 0);
  const lo = Math.max(0, Math.floor((cv.soc_start - 5) / 10) * 10);
  const X = t => L + (t - t0) / (t1 - t0 || 1) * (W - L - R);
  const Y = s => T + (1 - (s - lo) / (100 - lo)) * (Hh - T - B);
  const vis = plan.filter(p => p.x <= t1);
  const line = a => a.map((p, i) => `${i ? 'L' : 'M'}${X(p.x).toFixed(1)} ${Y(p.soc).toFixed(1)}`).join('');
  const toT = vis.filter(p => p.x <= tgt.x);
  const area = toT.length > 1 ? `${line(toT)}L${X(tgt.x).toFixed(1)} ${Y(lo)}L${X(t0).toFixed(1)} ${Y(lo)}Z` : '';
  const last = real[real.length - 1];
  return `<svg class="curve" viewBox="0 0 ${W} ${Hh}" role="img" aria-label="Courbe de charge prévue et relevée">
    <defs><linearGradient id="cvArea" x1="0" y1="0" x2="0" y2="1"><stop offset="0" style="stop-color:var(--charge);stop-opacity:.3"/><stop offset="1" style="stop-color:var(--charge);stop-opacity:0"/></linearGradient></defs>
    <line class="tgt" x1="${L}" x2="${W - R}" y1="${Y(cv.target)}" y2="${Y(cv.target)}"/><text x="${W - R + 5}" y="${Y(cv.target) + 4}">${fr(cv.target)}</text>
    <text x="${W - R + 5}" y="${Y(100) + 4}">100</text>
    ${area ? `<path class="area" d="${area}"/>` : ''}
    <path class="plan" d="${line(vis)}"/>
    ${real.length > 1 ? `<path class="done" d="${line(real)}"/>` : ''}
    ${last ? `<circle class="now" cx="${X(last.x).toFixed(1)}" cy="${Y(last.soc).toFixed(1)}" r="5"/>` : ''}
    <text x="${L}" y="${Hh - 4}">${hm(cv.start)}</text>
    <text x="${X(tgt.x).toFixed(1)}" y="${Hh - 4}" text-anchor="middle">${hm(tgt.t)}</text>
  </svg>`;
}

async function refreshCar() {
  const f = document.getElementById('fresh');
  if (!home?.can?.poll) return chargeSheet();
  f.classList.add('busy');
  try { await api('/api/vehicle/poll', { method: 'POST' }); await loadHome(); rerender(); toast('État de la voiture à jour'); }
  catch (e) {
    // 502 : le serveur dit pourquoi (compte Renault à relier, Renault en panne...), 429 : relevé demandé il y a moins de
    // 30 s ; leur texte se montre tel quel. L'état relu porte le bandeau qui explique (champ `health`).
    if (e.status === 502) { await loadHome().catch(() => null); rerender(); }
    toast([0, 429, 502].includes(e.status) ? e.message : 'La voiture ne répond pas : ' + e.message);
  }
  finally { document.getElementById('fresh')?.classList.remove('busy'); }
}

const VERDICT = { retour: ['Retour', ''], prevoir: ['À prévoir', ''], arret: ['Un arrêt', 'warn'], ok: ['Ça passe', 'ok'], en_charge: ['En charge, ça passe', 'ok'], charge_home: ['Charger avant', 'warn'],
  stop: ['Arrêt recharge', 'warn'], charge_before: ['Charger avant', 'bad'], inconnu: ['?', ''] };
// lien « Ajouter à Google Agenda » : l'événement s'ouvre déjà rempli, dans le calendrier « Charge Voiture »
function gcalLink(t, calId) {
  const d = new Date(t.depart), e = new Date(d.getTime() + 60 * 60000);
  const f = x => x.toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '');
  const q = new URLSearchParams({ action: 'TEMPLATE', text: t.title, dates: `${f(d)}/${f(e)}`,
    // le serveur reconnaît cette note (agenda.py) : l'heure est celle du départ, et ce trajet n'est pas compté deux fois
    location: t.address || t.title, details: `Trajet ajouté depuis Électron libre${t.pid ? ` (n° ${t.pid})` : ''}${t.round_trip ? ', aller-retour' : ''}`, ...(calId ? { src: calId } : {}) });
  return 'https://calendar.google.com/calendar/render?' + q.toString();
}
let CAL = null;
let CAL_ID = null;  // calendrier « Charge Voiture », connu dès l'accueil
const asked = new Set();  // une seule question « où exactement ? » par événement (aller et retour partagent la même)
function tripRow(t, del) {
  const v = t.needs_place && !t.verdict ? ['À préciser', 'warn'] : VERDICT[t.verdict] || VERDICT.inconnu;
  const toCal = del && t.source === 'semaine' && CAL?.connected;
  const legTxt = t.leg === 'aller' ? `, aller (${t.stay.nights} nuit${t.stay.nights > 1 ? 's' : ''} sur place)` : t.leg === 'retour' ? ', retour' : '';
  const ask = del && t.needs_place && !asked.has(t.uid);
  if (ask) asked.add(t.uid);
  return `<div class="row"><div class="main"><div class="t">${esc(t.title)}${legTxt}</div>
    <div class="s">${when(t.depart)}${t.distance_km ? `, ${fr(t.distance_km * (t.round_trip ? 2 : 1))} km${t.round_trip ? ' aller-retour' : ''}` : ''}${t.source === 'agenda' ? ', dans ton calendrier' : ''}</div>
    ${t.headline ? `<div class="s">${esc(t.headline)}</div>` : ''}
    ${ask ? `<div class="ask wide"><div class="s">Où exactement ? J'ai supposé « ${esc(t.guess || t.where)} ».</div>
      <div class="inline" style="margin-top:8px"><input class="field" data-addr="${esc(t.uid)}" placeholder="Adresse précise, si tu veux"><button class="btn small" data-place="${esc(t.uid)}">OK</button></div>
      <div class="chips" style="margin-top:8px"><button class="chip" data-keep="${esc(t.uid)}" data-guess="${esc(t.guess || t.where)}">Garder « ${esc(t.guess || t.where)} »</button><button class="chip" data-ignore="${esc(t.uid)}">Pas un trajet</button></div></div>` : ''}
    ${toCal ? `<a class="btn small" style="margin-top:8px" target="_blank" rel="noopener" href="${esc(gcalLink(t, CAL.id))}">Ajouter au calendrier</a>` : ''}</div>
    <div class="end"><span class="pill ${v[1]}">${v[0]}</span>${del && t.pid ? `<br><button class="btn small ghost" style="margin-top:6px" data-del="${t.pid}" aria-label="Supprimer">${I.trash}</button>` : ''}</div></div>`;
}

// prix au kWh pour ta voiture, ou à défaut le prix affiché de la borne
const priceCell = e => { const p = kwhPrice(e); return p === '?' ? p : `${p}<small>/kWh</small>`; };
const kwhPrice = e => e.eur_kwh != null ? `${fr(e.eur_kwh, 2)} €` : e.price?.eur_kwh_affiche != null ? `${fr(e.price.eur_kwh_affiche, 2)} €` : '?';
// charge simulée : jusqu'à 80 %, ou 20 points de plus si la batterie est déjà haute
const socTo = soc => Math.min(100, Math.max(80, Math.round((soc ?? 20) + 20)));
const relCls = e => e.open === false ? 'off' : !e.reliability.usable ? 'bad' : e.reliability.score >= 70 ? 'ok' : e.reliability.score >= 40 ? 'warn' : 'bad';

function stationRow(e) {
  const rt = e.realtime;
  return `<button class="row" data-st="${esc(e.id_station)}"><span class="dot ${relCls(e)}"></span>
    <div class="main"><div class="t">${esc(e.name)}</div>
    <div class="s">${e.mode} ${fr(e.announced_kw)} kW${rt.total ? `, ${rt.free}/${rt.total} libre${rt.free > 1 ? 's' : ''}` : ''}${e.open === false ? ', fermée' : ''}${e.minutes ? `, ${dur(e.minutes)}` : ''}</div></div>
    <div class="end"><b>${priceCell(e)}</b><div class="s">${dist(e.distance_km)}</div></div></button>`;
}

// ---------------------------------------------------------------- feuilles Voiture, Climat et Charge
function carSheet() {
  const p = home.prefs || {}, v = home.vehicle || {};
  let paint = p.paint || 'titane';
  const hasPhoto = (v.views || []).includes('droite');
  let visual = hasPhoto && p.visual !== 'dessin' ? 'photo' : 'dessin';
  const dfr = d => d ? new Date(d).toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric' }) : '?';
  openSheet(`
    <h2 id="sheetTitle">Ma voiture</h2>
    <p class="sub">${esc(carName(home.profile.name))}, batterie de ${fr(home.profile.usable_kwh)} kWh${home.car?.mileage_km ? `, ${fr(home.car.mileage_km)} km au compteur` : ''}.</p>
    <div class="preview" id="pv" style="${paintVars(paint)}"></div>
    ${hasPhoto ? `<div class="chips" id="vis" style="margin:2px 0 6px"><button class="chip" data-v="photo">Photo officielle</button><button class="chip" data-v="dessin">Dessin</button></div>` : ''}
    <div id="paintBox"><label class="label">Teinte du dessin</label>
    <div class="swatches" style="margin-bottom:28px">${Object.entries(PAINTS).map(([k, c]) => `<button class="swatch ${k === paint ? 'on' : ''}" data-p="${k}" aria-label="${c[0]}" style="background:${swatchBg(c)}"><span>${c[0]}</span></button>`).join('')}</div></div>
    ${v.plate || v.vin ? `<div class="list" style="margin-top:14px">
      ${v.plate ? `<div class="row"><div class="main"><div class="s">Immatriculation</div><div style="margin-top:6px">${plateHtml(v.plate)}</div></div><button class="btn small ghost" data-copy="${esc(fmtPlate(v.plate))}" aria-label="Copier l'immatriculation">${I.copy}</button></div>` : ''}
      ${v.vin ? `<div class="row"><div class="main"><div class="s">Numéro de série (VIN)</div><div class="t mono">${esc(v.vin)}</div></div><button class="btn small ghost" data-copy="${esc(v.vin)}" aria-label="Copier le numéro de série">${I.copy}</button></div>` : ''}
      <div class="row"><div class="main"><div class="s">Livrée le ${dfr(v.delivery_date)}, 1re immatriculation le ${dfr(v.first_registration)}</div></div></div>
    </div>` : ''}
    <label class="label" for="own">Elle est à toi depuis le</label>
    <div class="inline"><input class="field" type="date" id="own" value="${esc(p.owned_since || '')}"><input class="field" id="ownKm" inputmode="numeric" placeholder="km ce jour-là" value="${p.owned_km != null ? esc(String(p.owned_km)) : ''}"></div>
    <p class="note" style="margin-top:6px">Ce qui s'est passé avant (un autre conducteur, une autre conduite) ne compte dans aucun calcul.${p.owned_km != null && home.car?.mileage_km ? ` Tu as fait ${fr(home.car.mileage_km - p.owned_km)} km avec elle.` : ''}</p>
    <label class="label" for="nick">Son petit nom</label>
    <input class="field" id="nick" maxlength="30" value="${esc(p.nickname || '')}" placeholder="${esc(carName(home.profile.name))}" autocomplete="off">
    <button class="btn primary wide" style="margin-top:18px" id="save">Enregistrer</button>
    <button class="btn wide ghost" style="margin-top:6px" id="sync">${v.fetched ? 'Mettre à jour depuis My Renault' : 'Récupérer photo et immatriculation depuis My Renault'}</button>
    <p class="note">Immatriculation, numéro de série et photos restent sur ton serveur.</p>`, b => {
    const draw = () => {
      b.querySelector('#pv').innerHTML = visual === 'photo' ? `<img class="pv-pic" src="${imgUrl('droite')}" alt="Ta voiture">` : carSvg('', 'pv');
      b.querySelector('#paintBox').hidden = visual === 'photo';
      b.querySelectorAll('[data-v]').forEach(x => x.classList.toggle('on', x.dataset.v === visual));
    };
    draw();
    b.querySelectorAll('[data-v]').forEach(x => x.onclick = () => { visual = x.dataset.v; draw(); });
    b.querySelectorAll('[data-p]').forEach(x => x.onclick = () => {
      paint = x.dataset.p;
      b.querySelectorAll('[data-p]').forEach(y => y.classList.toggle('on', y === x));
      b.querySelector('#pv').style.cssText = paintVars(paint);
    });
    b.querySelectorAll('[data-copy]').forEach(x => x.onclick = run(async () => { await navigator.clipboard.writeText(x.dataset.copy); }, 'Copié'));
    b.querySelector('#save').onclick = run(async () => {
      const km = b.querySelector('#ownKm').value.trim().replace(/\s/g, '');
      home.prefs = await api('/api/prefs', { method: 'POST', body: { paint, visual, nickname: b.querySelector('#nick').value,
        owned_since: b.querySelector('#own').value || '', owned_km: km ? parseFloat(km) : -1 } });
      applyPaint(home.prefs.paint); await closeSheet(); rerender(); if (current === 'plus') route();
    }, 'C\'est noté');
    b.querySelector('#sync').onclick = run(async () => {
      home.vehicle = await api('/api/vehicle/info/refresh', { method: 'POST' }); await closeSheet(); carSheet();
    }, 'Fiche de la voiture à jour');
  });
}

// retrouver la voiture : la position sur Google Maps, l'itinéraire à pied, les feux, le klaxon (8/12/2026) ; jamais d'un seul toucher
function findSheet(c, horn) {
  const where = [capitalize(c?.place), c?.gps_age_min != null ? `position relevée ${ago(c.gps_age_min)}` : ''].filter(Boolean).join(', ');
  openSheet(`
    <h2 id="sheetTitle">Retrouver la voiture</h2>
    <p class="sub">${where ? esc(where) + '. ' : ''}${horn ? 'La voiture répond en quelques secondes, parfois plus si elle dort.' : ''}</p>
    ${c?.lat ? `<a class="btn go wide" href="${gmapsPin(c.lat, c.lon)}" target="_blank" rel="noopener">Voir sur Google Maps</a>
                <button class="btn wide" id="fWalk" style="margin-top:10px">Itinéraire à pied</button>` : ''}
    ${horn ? `<button class="btn wide" id="fLights" style="margin-top:10px">Faire clignoter les feux</button>
              <button class="btn wide" id="fHorn" style="margin-top:10px">Klaxonner</button>` : ''}`, b => {
    b.querySelector('#fWalk')?.addEventListener('click', () => { location.href = mapsLink(c.lat, c.lon, true); });
    const go = (path, ok) => run(async () => { await api(path, { method: 'POST' }); closeSheet(); }, ok);
    if (horn) {
      b.querySelector('#fLights').onclick = go('/api/v1/vehicle/lights', 'Feux demandés à la voiture');
      b.querySelector('#fHorn').onclick = go('/api/v1/vehicle/horn', 'Klaxon demandé à la voiture');
    }
  });
}

function climateSheet() {
  const c = home.car || {};
  let t = 21;
  const soon = new Date(Date.now() + 60 * 60000);
  const kind = v => v >= 21 ? 'warm' : v <= 19 ? 'cold' : '';
  openSheet(`
    <h2 id="sheetTitle">Climatisation</h2>
    <p class="sub">${c.inside_temp != null ? `${fr(c.inside_temp)} °C dans l'habitacle` : 'Température de l\'habitacle inconnue'}${c.outside_temp != null ? `, ${fr(c.outside_temp)} °C dehors` : ''}.${c.hvac_label ? `<br>Clim : ${esc(c.hvac_label)}.` : (!c.hvac_state && c.hvac === 'on' ? '<br>Clim en marche.' : '')}</p>
    <div class="stepper"><button id="tm" aria-label="Moins chaud">−</button><output id="tv" class="${kind(t)}">21°</output><button id="tp" aria-label="Plus chaud">+</button></div>
    <button class="btn go wide" id="go">Lancer maintenant</button>
    ${climStoppable(c) ? `<button class="btn wide" id="stop" style="margin-top:10px">${c.hvac_state === 'stopping' ? 'Renvoyer l\'arrêt' : 'Arrêter la clim'}</button>` : ''}
    <label class="label" for="dep">Ou prépare-la pour un départ</label>
    <div class="inline"><input class="field" type="time" id="dep" value="${soon.toTimeString().slice(0, 5)}"><button class="btn" id="depGo">Je pars à cette heure</button></div>
    <div id="climPlan"></div>
    <p class="note">La voiture chauffe ou refroidit l'habitacle jusqu'à cette température, selon le temps qu'il fait. Elle puise un peu dans la batterie.</p>`, b => {
    const show = () => { const o = b.querySelector('#tv'); o.textContent = `${t}°`; o.className = kind(t); };
    b.querySelector('#tm').onclick = () => { t = Math.max(16, t - 1); show(); };
    b.querySelector('#tp').onclick = () => { t = Math.min(26, t + 1); show(); };
    b.querySelector('#go').onclick = run(async () => { await api(`/api/comfort/start?temperature=${t}`, { method: 'POST' }); closeSheet(); await loadHome(); rerender(); }, () => `Clim lancée à ${t} °C`);
    const stop = b.querySelector('#stop');
    if (stop) stop.onclick = run(async () => { await api('/api/comfort/stop', { method: 'POST' }); closeSheet(); await loadHome(); rerender(); }, 'Arrêt demandé à la voiture');
    // « Je pars à » (toujours préparé) et le mode auto (calendrier, trajets) : l'esprit du projet, la voiture prête au départ
    const box = b.querySelector('#climPlan');
    const showPlan = p => {
      const rows = p.planned.map(x => `<div class="row"><div class="main"><div class="t wrap">${esc(x.title)}</div>
        <div class="s">Départ ${when(x.depart)} : clim à ${hm(x.start)}${x.temp ? `, ${fr(x.temp)} °C visés` : ''}${x.why ? ` (${esc(x.why)})` : ''}</div></div>
        <button class="btn small" data-k="${esc(x.key)}" data-m="${x.manual ? 1 : 0}">${x.manual ? 'Retirer' : 'Pas cette fois'}</button></div>`).join('');
      box.innerHTML = `${rows ? `<label class="label">Prévu</label><div class="list">${rows}</div>` : ''}
        <div class="list" style="margin-top:14px"><label class="row toggle"><div class="main"><div class="t wrap">Mode auto</div>
        <div class="s">Avant chaque départ connu (ton calendrier « Charge Voiture », tes trajets), la voiture est prête quand tu pars, sans rien demander. Elle ne chauffe que sous ${fr(p.heat_below_c)} °C dehors, ne climatise qu'au-dessus de ${fr(p.cool_above_c)} °C ; une notification arrive avant, pour dire « Pas cette fois ».</div></div>
        <input type="checkbox" id="auto" ${p.auto ? 'checked' : ''}></label></div>`;
      box.querySelectorAll('button[data-k]').forEach(btn => btn.onclick = run(async () => {
        const k = btn.dataset.k;
        showPlan(btn.dataset.m === '1'
          ? await api(`/api/v1/climate/departure/${k.split(':')[1].slice(3)}`, { method: 'DELETE' })
          : await api('/api/v1/climate/skip', { method: 'POST', body: { key: k } }));
      }, btn.dataset.m === '1' ? 'Départ retiré' : 'Pas cette fois'));
      box.querySelector('#auto').onchange = run(async e => {
        showPlan(await api('/api/v1/climate/auto', { method: 'POST', body: { on: e.target.checked } }));
        return e.target.checked;
      }, on => on ? 'Mode auto : la voiture sera prête avant chaque départ connu' : 'Mode auto coupé');
    };
    api('/api/v1/climate').then(showPlan).catch(() => {});
    b.querySelector('#depGo').onclick = run(async () => {
      const r = await api('/api/v1/climate/departure', { method: 'POST', body: { at: b.querySelector('#dep').value, temperature: t } });
      showPlan(r.plan); return r;
    }, r => r.detail);
  });
}

function chargeSheet() {
  const h = home, c = h.car || {}, s = h.session;
  let lim = h.limit || 80;
  const paintRange = r => r.style.setProperty('--v', `${(r.value - r.min) / (r.max - r.min) * 100}%`);
  openSheet(`
    <h2 id="sheetTitle">Charge</h2>
    <p class="sub">${esc(stateLine(c, s)[0])}${c.soc != null ? `, ${fr(c.soc)} %` : ''}</p>
    ${h.can.limit ? `
      <div class="big-out"><span id="limV">${lim}</span><small>%</small></div>
      <p class="note" style="text-align:center;margin-top:0">limite de charge de la voiture</p>
      <input class="slide" type="range" id="lim" min="55" max="100" step="5" value="${lim}" aria-label="Limite de charge">
      <div class="chips" style="justify-content:center;margin:4px 0 16px">${[80, 90, 100].map(v => `<button class="chip ${v === lim ? 'on' : ''}" data-v="${v}">${v} %</button>`).join('')}</div>
      <button class="btn go wide" id="limGo">S'arrêter à ${lim} %</button>
      <p class="note" id="limNow">${h.limit ? `Réglée à ${h.limit} % en ce moment.` : 'Lecture de la limite actuelle…'} La voiture s'arrête d'elle-même. 80 % au quotidien ménage la batterie.</p>` : ''}
    ${s ? `<button class="btn wide" style="margin-top:12px" data-remind>Rappel pour débrancher</button>` : ''}
    ${!h.can.poll ? `<label class="label" for="soc">Niveau de batterie (saisie à la main)</label>
      <input class="slide" type="range" id="soc" min="0" max="100" step="1" value="${Math.round(c.soc ?? 50)}"><button class="btn primary wide" id="socGo">Enregistrer ${Math.round(c.soc ?? 50)} %</button>` : ''}
    <a class="btn wide ghost" style="margin-top:8px" href="#/bilan">Historique des charges</a>`, b => {
    const r = b.querySelector('#lim');
    if (r) {
      const set = v => { lim = +v; r.value = lim; paintRange(r); b.querySelector('#limV').textContent = lim; b.querySelector('#limGo').textContent = `S'arrêter à ${lim} %`; b.querySelectorAll('[data-v]').forEach(x => x.classList.toggle('on', +x.dataset.v === lim)); };
      r.oninput = () => set(r.value); paintRange(r);
      b.querySelectorAll('[data-v]').forEach(x => x.onclick = () => set(x.dataset.v));
      b.querySelector('#limGo').onclick = run(async () => { const x = await api(`/api/vehicle/limit?soc=${lim}`, { method: 'POST' }); home.limit = x.limit; await closeSheet(); rerender(); return x; }, x => `Limite réglée à ${x.limit} %`);
      if (!h.limit) api('/api/vehicle/limit').then(x => { if (x.limit) { home.limit = x.limit; set(x.limit); b.querySelector('#limNow').textContent = `Réglée à ${x.limit} % en ce moment. La voiture s'arrête d'elle-même.`; } }).catch(() => { b.querySelector('#limNow').textContent = 'La voiture n\'a pas répondu, la limite actuelle est inconnue.'; });
    }
    const m = b.querySelector('#soc');
    if (m) {
      paintRange(m);
      m.oninput = () => { paintRange(m); b.querySelector('#socGo').textContent = `Enregistrer ${m.value} %`; };
      b.querySelector('#socGo').onclick = run(async () => { await api(`/api/vehicle/soc?soc=${m.value}`, { method: 'POST' }); closeSheet(); await loadHome(); rerender(); }, 'Niveau enregistré');
    }
    b.querySelectorAll('[data-remind]').forEach(x => x.onclick = remindSheet);
  });
}

async function remindSheet() {
  const s = home.session; if (!s) return;
  const a = s.advice || {};
  const ms = await api('/api/session/milestones').catch(() => ({}));
  const choose = q => run(async () => { const r = await api(`/api/session/remind?sid=${s.id}&${q}`, { method: 'POST' }); await closeSheet(); await loadHome(); rerender(); return r; },
    r => r.remind === 'off' ? 'Pas de rappel' : `Je te le rappelle ${when(r.at)}`);
  const later = new Date(Date.now() + 60 * 60000);
  openSheet(`
    <h2 id="sheetTitle">Viens la débrancher</h2>
    <p class="sub">${esc(s.station_name || '')}${a.unplug_by ? `, avant ${hm(a.unplug_by)} au plus tard` : ''}${a.unplug_reason ? ` (${esc(a.unplug_reason)})` : ''}</p>
    ${(ms.steps || []).length ? `<label class="label">Quand elle sera à</label>
      <div class="list">${ms.steps.map(x => `<button class="row" data-soc="${x.soc}"><div class="main"><div class="t">${x.soc} %</div></div><div class="end"><b>vers ${hm(x.at)}</b></div>${I.chev}</button>`).join('')}</div>
      <p class="note">Au rythme constaté (≈ ${fr(ms.kw, 0)} kW), courbe de la voiture pour la fin.${ms.car ? ` La voiture, elle, annonce ${ms.car.soc} % vers ${hm(ms.car.at)}.` : ''}</p>` : ''}
    <label class="label">Ou dans</label>
    <div class="chips">${[[30, '30 min'], [60, '1 h'], [120, '2 h'], [180, '3 h']].map(([m, l]) => `<button class="chip" data-m="${m}">${l}</button>`).join('')}</div>
    <label class="label" for="atT">Ou à l'heure de ton choix</label>
    <div class="inline"><input class="field" type="time" id="atT" value="${later.toTimeString().slice(0, 5)}"><button class="btn" id="atGo">Me prévenir</button></div>
    <button class="btn wide ghost" style="margin-top:16px" id="offR">Non merci</button>
    <p class="note">Les heures limites (frais d'occupation, fermeture de la station) restent surveillées.</p>`, b => {
    b.querySelectorAll('[data-soc]').forEach(x => x.onclick = choose('soc=' + x.dataset.soc));
    b.querySelectorAll('[data-m]').forEach(x => x.onclick = choose('minutes=' + x.dataset.m));
    b.querySelector('#atGo').onclick = () => {
      const [hh, mm] = b.querySelector('#atT').value.split(':').map(Number);
      const d = new Date(); d.setHours(hh, mm, 0, 0); if (d < new Date()) d.setDate(d.getDate() + 1);
      const iso = new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
      choose('until=' + encodeURIComponent(iso))();
    };
    b.querySelector('#offR').onclick = choose('off=1');
  });
}

// ---------------------------------------------------------------- fiche d'une borne (carte et listes)
function stationSheet(e) {
  if (!e) return;
  const r = e.reliability, rt = e.realtime, p = e.price;
  const cls = relCls(e);
  openSheet(`
    <h2 id="sheetTitle">${esc(e.name)}</h2>
    <p class="sub">${esc(e.address || '')}${e.distance_km != null ? `, à ${dist(e.distance_km)}` : ''}</p>
    <div class="chips" style="margin-bottom:4px">
      <span class="pill ${cls === 'off' ? '' : cls}">${esc(r.label)}, ${r.score}/100</span>
      <span class="pill">${e.mode} ${fr(e.announced_kw)} kW${e.observed_kw ? `, ${fr(e.observed_kw)} kW constatés` : ''}</span>
      ${rt.total ? `<span class="pill ${rt.free ? 'ok' : 'warn'}">${rt.free}/${rt.total} libre${rt.free > 1 ? 's' : ''}</span>` : ''}
      ${e.open === false ? '<span class="pill warn">fermée</span>' : ''}
    </div>
    <dl class="kv">
      <dt>Pour ta voiture</dt><dd>${e.minutes != null ? dur(e.minutes) : '?'}, de ${fr(e.soc_from)} à ${fr(e.soc_to)} %</dd>
      <dt>Coût</dt><dd>${e.eur != null ? `${fr(e.eur, 2)} €, ${fr(e.eur_kwh, 2)} €/kWh` : e.price?.eur_kwh_affiche != null ? `${fr(e.price.eur_kwh_affiche, 2)} €/kWh` : 'prix non publié'}</dd>
      ${e.hours && !/^\s*24\/7\s*$/.test(e.hours) ? `<dt>Horaires</dt><dd>${esc(e.hours)}</dd>` : ''}
    </dl>
    ${(p.notes || []).length ? `<ul class="reasons">${p.notes.map(n => `<li>${esc(n)}</li>`).join('')}</ul>` : ''}
    <ul class="reasons">${r.reasons.map(x => `<li>${esc(x)}</li>`).join('')}</ul>
    <div class="inline" style="margin-top:18px"><a class="btn primary" style="flex:1" href="${mapsLink(e.lat, e.lon, false)}">Y aller</a><button class="btn" style="flex:1" id="myT">Mon tarif</button></div>
    <label class="label">Borne favorite</label>
    <div class="chips" id="favC"></div>
    <label class="label">Ce que tu as constaté sur place</label>
    <div class="chips">
      <button class="chip" data-c="ok">Ça marche</button><button class="chip" data-c="degrade">Puissance faible</button>
      <button class="chip" data-c="ko">En panne</button><button class="chip" data-c="absent">N'existe plus</button>
    </div>
    <div id="kwAsk" hidden><label class="label" for="okw">Puissance constatée (kW)</label><div class="inline"><input class="field" id="okw" inputmode="decimal" placeholder="12"><button class="btn" id="okwGo">Envoyer</button></div></div>`, b => {
    const send = (status, observed_kw = null) => run(async () => {
      await api('/api/checkins', { method: 'POST', body: { id_station: e.id_station, status, observed_kw } });
      closeSheet();
    }, 'Merci, c\'est noté pour la prochaine fois')();
    b.querySelectorAll('[data-c]').forEach(x => x.onclick = () => {
      if (x.dataset.c === 'degrade') { b.querySelector('#kwAsk').hidden = false; b.querySelector('#okw').focus(); return; }
      send(x.dataset.c);
    });
    b.querySelector('#okwGo').onclick = () => { const v = b.querySelector('#okw').value.trim().replace(',', '.'); send('degrade', v ? parseFloat(v) : null); };
    const favC = b.querySelector('#favC');
    const drawFav = () => {
      const rk = home?.favorites?.[e.id_station];
      favC.innerHTML = [1, 2, 3].map(n => `<button class="chip ${rk === n ? 'on' : ''}" data-r="${n}">${rankTxt(n)}</button>`).join('')
        + (rk ? '<button class="chip" data-r="0">Retirer</button>' : '');
      favC.querySelectorAll('[data-r]').forEach(x => x.onclick = run(async () => {
        const r = +x.dataset.r;
        const fav = r ? await api('/api/favorites', { method: 'POST', body: { id_station: e.id_station, rank: r } })
          : await api('/api/favorites/' + encodeURIComponent(e.id_station), { method: 'DELETE' });
        if (home) home.favorites = fav;
        drawFav(); document.dispatchEvent(new Event('favchange'));
        return r;
      }, r => r ? `${e.name} : ta ${rankTxt(r)} borne` : 'Retirée des favorites'));
    };
    drawFav();
    b.querySelector('#myT').onclick = () => tariffSheet(e);
  });
}

async function tariffSheet(e, onDone) {
  const cur = await api(`/api/my-tariff/${encodeURIComponent(e.id_station)}`).catch(() => null) || {};
  const v = k => cur[k] != null ? esc(String(cur[k]).replace('.', ',')) : '';
  openSheet(`
    <h2 id="sheetTitle">Mon tarif</h2>
    <p class="sub">${esc(e.name)} : recopie ce qu'affiche la borne ou son appli. Il passera avant tout le reste.</p>
    <label class="label" for="k">Prix du kWh (€)</label><input class="field" id="k" inputmode="decimal" value="${v('eur_kwh')}" placeholder="0,35">
    <label class="label" for="m">Prix à la minute (€), si la borne en facture</label><input class="field" id="m" inputmode="decimal" value="${v('eur_min')}" placeholder="0,02">
    <div class="inline" style="margin-top:8px"><input class="field" type="time" id="mf" value="${esc(cur.time_from)}" aria-label="à partir de"><input class="field" type="time" id="mt" value="${esc(cur.time_to)}" aria-label="jusqu'à"></div>
    <label class="label" for="o">Frais d'occupation une fois chargée (€/min)</label><input class="field" id="o" inputmode="decimal" value="${v('idle_eur_min')}" placeholder="0,10">
    <button class="btn primary wide" style="margin-top:18px" id="save">Enregistrer</button>
    ${cur.eur_kwh != null || cur.eur_min != null ? '<button class="btn wide ghost" style="margin-top:6px" id="del">Supprimer mon tarif</button>' : ''}`, b => {
    const num = id => { const x = b.querySelector(id).value.trim().replace(',', '.'); return x ? parseFloat(x) : null; };
    b.querySelector('#save').onclick = run(async () => {
      await api(`/api/my-tariff/${encodeURIComponent(e.id_station)}`, { method: 'POST', body: {
        eur_kwh: num('#k'), eur_min: num('#m'), time_from: b.querySelector('#mf').value || null,
        time_to: b.querySelector('#mt').value || null, idle_eur_min: num('#o') } });
      await closeSheet(); onDone?.();
    }, 'Tarif enregistré');
    b.querySelector('#del')?.addEventListener('click', run(async () => {
      await api(`/api/my-tariff/${encodeURIComponent(e.id_station)}`, { method: 'DELETE' });
      await closeSheet(); onDone?.();
    }, 'Tarif supprimé'));
  });
}

// ---------------------------------------------------------------- onglet Bornes
// La carte en plein écran et, par-dessus, un tiroir comme celui de Plans : tes favorites en direct, puis les bornes
// autour de la voiture. Trois crans (bas, moitié, haut) ; on le tire, on le lance, il suit le doigt.
// Base des bornes pas encore téléchargée (serveur neuf, ou premier téléchargement raté) : la carte le dit au lieu de
// « Aucune borne ici » (revue d'usage du 16/12/2026, C6 ; champ `stations` de /api/home, absent d'un vieux serveur)
const BASE_MSG = 'La base des bornes se télécharge (130 Mo), reviens dans quelques minutes.';
const noBase = () => home?.stations === 0;
async function viewMap() {
  view.innerHTML = `<div class="map-wrap" id="mw"><div id="map"></div>
    <div class="map-top">
      <form class="search glass" id="srch">${I.search}<input class="field" id="q" placeholder="Ville, adresse…" autocomplete="off" enterkeyhint="search" aria-label="Chercher un lieu"></form>
      <div class="chips" id="flt"><button class="chip on" data-m="auto">Toutes</button><button class="chip" data-m="dc">Rapides</button><button class="chip" data-f="fiables">Fiables</button><button class="chip" data-f="portee">Portée</button></div>
      <div class="map-msg glass" id="mmsg" hidden></div>
    </div></div>
  <section class="drawer" id="drw" aria-label="Mes bornes et celles autour de la voiture">
    <button class="map-fab glass" id="me" aria-label="Revenir à la voiture">${I.locate}</button>
    <div class="drawer-head" id="dh" role="button" tabindex="0" aria-label="Agrandir ou réduire la liste"><div class="grab" aria-hidden="true"></div>
      <div class="dh-row"><h2>Mes bornes</h2><small id="favAge"></small></div></div>
    <div class="drawer-body" id="db">
      <div class="list" id="favs">${skel(2)}</div>
      <section class="block" id="nearBlock" hidden><header><h2>Autour de la voiture</h2></header><div class="list" id="nearby"></div></section>
    </div>
  </section>`;
  if (!home) home = await loadHome().catch(() => null);
  if (current !== 'bornes') return;
  const c = home?.car;
  const start = c?.lat ? [c.lat, c.lon] : [46.6, 2.5];
  const map = L.map('map', { zoomControl: false, attributionControl: true, zoomSnap: 0.25 }).setView(start, c?.lat ? 14 : 6);
  L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '&copy; OpenStreetMap' }).addTo(map);
  if (c?.lat) L.marker([c.lat, c.lon], { icon: L.divIcon({ className: '', html: `<div class="me" title="Ta voiture">${CAR_SIDE}</div>` }), interactive: false, zIndexOffset: 1000 }).addTo(map);
  const layer = L.layerGroup().addTo(map), rings = L.layerGroup().addTo(map);
  let mode = 'auto', reliable = false, reach = false, timer = null, seq = 0;
  const msg = document.getElementById('mmsg');
  const say = t => { msg.hidden = !t; msg.textContent = t || ''; };

  // ---- le tiroir
  const drw = document.getElementById('drw'), db = document.getElementById('db'), mw = document.getElementById('mw'), fab = document.getElementById('me');
  let y = 0, H = 0, stops = [], anim = null;
  const under = () => innerHeight - (acc.hidden ? document.querySelector('.tabs') : acc).getBoundingClientRect().top + 8;
  function measure() {
    H = drw.offsetHeight;
    const u = under();
    db.style.paddingBottom = `${u + 16}px`;
    const small = H - (u + 132), mid = Math.min(small - 80, H - innerHeight * 0.52);
    stops = [0, Math.max(0, mid), Math.max(0, small)];
  }
  function setY(v) {
    y = v;
    drw.style.transform = `translateY(${v}px)`;
    drw.classList.toggle('large', v <= 1);
    mw.style.setProperty('--dv', `${Math.max(0, innerHeight - drw.getBoundingClientRect().top)}px`);
    fab.style.opacity = String(Math.max(0, Math.min(1, (v - stops[1] + 60) / 60)));
  }
  const snap = (to, velocity = 0) => { anim?.stop(); anim = spring({ from: y, to, velocity, response: 0.38, damping: Math.abs(velocity) > 400 ? 0.86 : 1, onUpdate: setY }); return anim.done; };
  const rubber = v => v < 0 ? -(Math.abs(v) * 80 * .55) / (80 + .55 * Math.abs(v)) : v > stops[2] ? stops[2] + ((v - stops[2]) * 80 * .55) / (80 + .55 * (v - stops[2])) : v;
  measure(); setY(stops[1]);
  // centre la carte sur un point, dans la partie visible entre le haut de l'écran et le tiroir
  function focus(lat, lon, z = map.getZoom(), animate = true) {
    const topUI = document.querySelector('.map-top').getBoundingClientRect().bottom;
    const visMid = (topUI + drw.getBoundingClientRect().top) / 2;
    const p = map.project([lat, lon], z).add([0, innerHeight / 2 - visMid]);
    const ll = map.unproject(p, z);
    if (animate && !REDUCED) map.flyTo(ll, z, { duration: .7 }); else map.setView(ll, z);
  }
  if (c?.lat) focus(c.lat, c.lon, 14, false);

  (function drag() {
    let st = null, samples = [], dragging = false;
    const py = e => (e.touches ? e.touches[0] : e).clientY;
    const begin = e => {
      if (e.target.closest('#me')) return;
      const inBody = !!e.target.closest('#db');
      if (inBody && y <= 1 && db.scrollTop > 0) return;  // au cran haut, le contenu défile
      anim?.stop();
      st = { y0: py(e), base: y, inBody }; samples = [{ t: performance.now(), y }]; dragging = false;
    };
    const move = e => {
      if (!st) return;
      const dy = py(e) - st.y0;
      if (!dragging) {
        if (Math.abs(dy) < 6) return;
        if (st.inBody && y <= 1 && dy < 0) { st = null; return; }  // vers le haut au cran haut : on fait défiler
        dragging = true;
      }
      if (e.cancelable) e.preventDefault();
      setY(rubber(st.base + dy));
      samples.push({ t: performance.now(), y }); if (samples.length > 6) samples.shift();
    };
    const end = () => {
      if (!st) return;
      const was = dragging; st = null; dragging = false;
      if (!was) return;
      const a = samples[0], b = samples[samples.length - 1];
      const raw = b && a && b.t > a.t ? (b.y - a.y) / ((b.t - a.t) / 1000) : 0;
      const v = Math.max(-4000, Math.min(4000, raw));  // un doigt dépasse rarement 4 000 px/s : au-delà, c'est un saut
      const aim = y + project(v);
      snap(stops.reduce((best, s) => Math.abs(s - aim) < Math.abs(best - aim) ? s : best, stops[0]), v);
    };
    drw.addEventListener('touchstart', begin, { passive: true });
    drw.addEventListener('touchmove', move, { passive: false });
    drw.addEventListener('touchend', end); drw.addEventListener('touchcancel', end);
    const dh = document.getElementById('dh');
    dh.addEventListener('mousedown', e => {
      begin(e); let moved = false;
      const mm = ev => { moved = true; move(ev); };
      const mu = () => { removeEventListener('mousemove', mm); removeEventListener('mouseup', mu); if (moved && dragging) end(); else { st = null; toggle(); } };
      addEventListener('mousemove', mm); addEventListener('mouseup', mu);
    });
    dh.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); } });
    // un appui sur l'en-tête : moitié <-> bas (et du haut vers la moitié)
    let tapStart = null;
    dh.addEventListener('touchstart', e => { tapStart = { y: py(e), t: performance.now() }; }, { passive: true });
    dh.addEventListener('touchend', e => { if (tapStart && performance.now() - tapStart.t < 300 && Math.abs(e.changedTouches[0].clientY - tapStart.y) < 6) toggle(); tapStart = null; });
    // à la souris ou au pavé tactile : la molette ouvre le tiroir en grand, ou le redescend
    db.addEventListener('wheel', e => {
      if (y > 1 && e.deltaY > 0) { e.preventDefault(); snap(stops[0]); }
      else if (y <= 1 && db.scrollTop <= 0 && e.deltaY < -12) { e.preventDefault(); snap(stops[1]); }
    }, { passive: false });
  })();
  function toggle() { snap(y > stops[1] + 1 ? stops[1] : y <= 1 ? stops[1] : stops[2]); }
  const onResize = () => { const r = y <= 1 ? 0 : y >= stops[2] - 1 ? 2 : 1; measure(); setY(stops[r]); };
  addEventListener('resize', onResize);

  // ---- le contenu du tiroir : favorites en direct, puis les bornes autour de la voiture
  const pick = e => { stationSheet(e); if (e?.lat) focus(e.lat, e.lon, Math.max(map.getZoom(), 15)); };
  async function loadFavs(refresh = false) {
    let f;
    try { f = await api(refresh ? '/api/favorites/refresh' : '/api/favorites', refresh ? { method: 'POST' } : {}); } catch (e) { return; }
    const el = document.getElementById('favs'); if (!el) return;
    const far = f.far.map(x => `<button class="row" data-far="${esc(x.id_station)}"><span class="rank dim">${x.rank}</span>
      <div class="main"><div class="t">${esc(x.name)}</div><div class="s">à ${dist(x.distance_km)} de la voiture</div></div>${I.chev}</button>`).join('');
    el.innerHTML = f.items.map(favRow).join('') + far
      || `<div class="row"><div class="main"><div class="t">Choisis tes bornes préférées</div><div class="s">Depuis la fiche d'une borne, 1re, 2e, 3e : je te montre ici, en direct, si elles sont libres.</div></div></div>`;
    el.querySelectorAll('[data-st]').forEach(b => b.onclick = () => pick(f.items.find(x => x.id_station === b.dataset.st)));
    el.querySelectorAll('[data-far]').forEach(b => b.onclick = () => { const x = f.far.find(z => z.id_station === b.dataset.far); snap(stops[2]).then(() => focus(x.lat, x.lon, 15)); });
    document.getElementById('favAge').textContent = !f.items.length || f.dyn_age_min == null ? '' : f.dyn_age_min < 1.5 ? 'état à l\'instant' : `état il y a ${Math.round(f.dyn_age_min)} min`;
    if (f.stale && !refresh) loadFavs(true);
  }
  async function loadNear() {
    if (!c?.lat) return;
    let res;
    try { res = await api(`/api/chargers/near?lat=${c.lat}&lon=${c.lon}&radius_km=5&limit=10&min_kw=3&soc_to=${socTo(c.soc)}`); } catch (e) { return; }
    const favIds = new Set(Object.keys(home?.favorites || {}));
    res = res.filter(e => !favIds.has(e.id_station)).slice(0, 8);
    const el = document.getElementById('nearby'); if (!el) return;
    document.getElementById('nearBlock').hidden = false;
    el.innerHTML = res.length ? res.map(stationRow).join('') : `<div class="empty">${noBase() ? BASE_MSG : 'Aucune borne fiable à moins de 5 km.'}</div>`;
    el.querySelectorAll('[data-st]').forEach(b => b.onclick = () => pick(res.find(x => x.id_station === b.dataset.st)));
  }
  loadFavs(); loadNear();
  const favTimer = setInterval(() => { if (!document.hidden) loadFavs(); }, 120000);
  const onFav = () => { loadFavs(); loadNear(); };
  document.addEventListener('favchange', onFav);

  // ---- la carte
  async function load() {
    const b = map.getBounds(), my = ++seq, z = map.getZoom();
    const bbox = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map(x => x.toFixed(4)).join(',');
    if (!reach) say('Chargement des bornes…');
    try {
      const fc = await api(`/api/chargers?bbox=${bbox}&mode=${mode}&soc_to=${socTo(home?.car?.soc)}&min_score=${reliable ? 60 : 0}`);
      if (my !== seq) return;
      layer.clearLayers();
      if (noBase() && !fc.features?.length) return say(BASE_MSG);
      if (fc.too_large) return say(reach ? portee() : 'Zoome pour voir les bornes');
      fc.features.forEach(f => {
        const e = f.properties, cls = relCls(e), price = kwhPrice(e);
        const dc = e.mode === 'DC';
        const label = price !== '?' ? price.replace(' €', '') : `${fr(e.announced_kw)} kW`;
        const fav = home?.favorites?.[e.id_station];
        const html = dc ? `<span class="pin ${cls} ${fav ? 'fav' : ''}"><i></i>${I.boltFill}${label}</span>`
          : z >= 15 || fav ? `<span class="pin ac ${cls} ${fav ? 'fav' : ''}"><i></i>${label}</span>` : `<div class="pdot ${cls}"></div>`;
        L.marker([e.lat, e.lon], { icon: L.divIcon({ className: '', html }), zIndexOffset: fav ? 900 : dc ? 500 : 0 })
          .on('click', () => stationSheet(e)).addTo(layer);
      });
      say(reach ? portee() : fc.features.length ? '' : 'Aucune borne ici');
    } catch (e) { say(e.message); }
  }
  // portée : un cercle « aller simple », un « aller-retour », à vol d'oiseau (les routes font environ 30 % de plus)
  const portee = () => `Portée à vol d'oiseau, d'après les ${fr(home.car.range_km)} km annoncés`;
  function drawRings() {
    rings.clearLayers();
    if (!reach || !c?.lat || !c.range_km) return;
    const one = c.range_km / 1.3 * 1000, two = one / 2;
    const style = { color: '#fff', weight: 1.2, opacity: .55, dashArray: '4 6', fillColor: '#fff', fillOpacity: .035, interactive: false };
    const big = L.circle([c.lat, c.lon], { radius: one, ...style }).addTo(rings);
    L.circle([c.lat, c.lon], { radius: two, ...style, color: '#1a8cff', fillColor: '#1a8cff', fillOpacity: .05, opacity: .8 }).addTo(rings);
    const lab = (r, text, cls) => L.marker([c.lat + r / 111320, c.lon], { icon: L.divIcon({ className: '', html: `<span class="ring-label ${cls}">${text}</span>` }), interactive: false }).addTo(rings);
    lab(one, `aller simple, ≈ ${fr(one / 1000)} km`, '');
    lab(two, `aller-retour, ≈ ${fr(two / 1000)} km`, 'rt');
    snap(stops[2]).then(() => map.fitBounds(big.getBounds(), { paddingTopLeft: [16, document.querySelector('.map-top').getBoundingClientRect().bottom + 8], paddingBottomRight: [16, innerHeight - drw.getBoundingClientRect().top + 8] }));
  }
  map.on('moveend', () => { clearTimeout(timer); timer = setTimeout(load, 250); });
  document.getElementById('flt').onclick = ev => {
    const b = ev.target.closest('.chip'); if (!b) return;
    if (b.dataset.m) { mode = b.dataset.m; document.querySelectorAll('#flt [data-m]').forEach(x => x.classList.toggle('on', x === b)); }
    if (b.dataset.f === 'fiables') { reliable = !reliable; b.classList.toggle('on', reliable); }
    if (b.dataset.f === 'portee') {
      if (!c?.range_km) return toast('Autonomie inconnue : actualise la voiture');
      reach = !reach; b.classList.toggle('on', reach); drawRings();
      if (!reach) { focus(c.lat, c.lon, 14); say(''); }
      return;
    }
    load();
  };
  fab.onclick = () => { if (c?.lat) focus(c.lat, c.lon, 15); };
  document.getElementById('srch').onsubmit = run(async ev => {
    ev.preventDefault();
    const q = document.getElementById('q').value.trim(); if (!q) return;
    const g = await api('/api/geocode?q=' + encodeURIComponent(q));
    document.getElementById('q').blur();
    await snap(stops[2]); focus(g.lat, g.lon, 14);
  });
  load();
  cleanup = () => { clearInterval(favTimer); removeEventListener('resize', onResize); document.removeEventListener('favchange', onFav); anim?.stop(); map.remove(); };
}

// ---------------------------------------------------------------- onglet Trajets
// Où tu vas, ce qui est prévu, et la batterie sur la semaine. Ajouter un trajet ouvre une feuille ; les lieux
// se gèrent dans Plus, les départs (préchauffage) dans la feuille Climat de l'onglet Voiture.
async function viewTrips() {
  view.innerHTML = `<div class="top"><div><h1>Trajets</h1><p class="where">Dis-moi où tu vas, je m'occupe de la batterie.</p></div></div>
  <section class="block" style="margin-top:22px">
    <form id="plan"><div class="list form">
      <label class="row">${I.flag}<input class="field bare" id="to" placeholder="Où vas-tu ?" autocomplete="off" enterkeyhint="go" aria-label="Destination"></label>
      <label class="row"><span class="main">Départ</span><input class="field when" type="datetime-local" id="dt" aria-label="Départ"></label></div>
    <button class="btn primary wide" style="margin-top:12px">Calculer</button></form>
    <div id="planRes"></div></section>
  <section class="block"><header><h2>À venir</h2><button class="hlink" id="addT">Ajouter</button></header><div class="list" id="trips">${skel(2)}</div>
    <p class="note" id="wk"></p></section>
  <section class="block" id="fcBlock" hidden><header><h2>Batterie prévue</h2><small id="fcRate"></small></header><div class="forecast" id="fc"></div></section>
  <p class="note" id="calNote"></p>`;
  const dt = new Date(Date.now() + 10 * 60000); dt.setSeconds(0, 0);
  const local = new Date(dt.getTime() - dt.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  document.getElementById('dt').value = local;
  document.getElementById('plan').onsubmit = async ev => {
    ev.preventDefault();
    const to = document.getElementById('to').value.trim(); if (!to) return;
    const out = document.getElementById('planRes');
    out.innerHTML = `<div class="list" style="margin-top:12px">${skel(3)}</div>`;
    try {
      const p = await api(`/api/plan?to=${encodeURIComponent(to)}&depart=${encodeURIComponent(document.getElementById('dt').value)}`);
      const v = VERDICT[p.verdict] || VERDICT.inconnu;
      out.innerHTML = `<div class="list" style="margin-top:12px"><div class="verdict">
        <span class="pill ${v[1]}">${v[0]}</span><h3>${esc(p.headline)}</h3>
        <div class="row3 stats" style="background:none;box-shadow:none;margin:10px -14px 0">
          <div><b>${fr(p.distance_km)}</b><span>km, ${dur(p.duration_min)}</span></div>
          <div><b>${fr(p.soc_target)} %</b><span>au départ</span></div>
          <div><b>${p.temp_c != null ? fr(p.temp_c) + '°' : '?'}</b><span>météo</span></div></div></div>
        ${(p.stops.length ? p.stops : p.nearby_now).map(stationRow).join('')}</div>
        <ul class="reasons">${[...p.energy.explanation, ...p.advice].map(x => `<li>${esc(x)}</li>`).join('')}</ul>`;
      const all = [...p.stops, ...p.nearby_now];
      out.querySelectorAll('[data-st]').forEach(b => b.onclick = () => stationSheet(all.find(x => x.id_station === b.dataset.st)));
    } catch (e) { out.innerHTML = `<p class="note">${esc(e.message)}</p>`; }
  };
  loadWeek();
  loadBrief();
}

async function loadWeek() {
  asked.clear();
  let w;
  try { w = await api('/api/week'); } catch (e) { const el = document.getElementById('trips'); if (el) el.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  const tl = document.getElementById('trips');
  if (!tl) return;
  CAL = w.calendar || null;
  const eveAt = w.trips.length && w.alerts?.eve_at ? w.alerts.eve_at.replace(/:00$/, ' h').replace(':', ' h ') : '';
  document.getElementById('calNote').textContent = (eveAt ? `${w.trips.every(t => t.reminded) ? 'Chaque trajet' : 'Un trajet noté ici'} t'est rappelé la veille à ${eveAt}, même si la batterie suffit. ` : '') + (CAL?.connected ? 'Ton calendrier « Charge Voiture » est relu toutes les 5 min : un trajet ajouté, déplacé ou supprimé dans Google Agenda se retrouve ici.' : '');
  const st = w.status || {};
  document.getElementById('wk').textContent = st.status === 'none' ? 'Rien de prévu cette semaine, c\'est noté.'
    : st.status === 'answered' ? 'Semaine renseignée.' : w.snooze_until ? `Question de la semaine reportée ${when(w.snooze_until)}.` : '';
  tl.innerHTML = w.trips.length ? w.trips.map(t => tripRow(t, true)).join('')
    : `<div class="empty"><b>Aucun grand trajet prévu.</b>Ajoute-le, ou dis-moi que la semaine est calme.${st.status ? '' : '<br><button class="btn small" id="none" style="margin-top:10px">Rien de prévu cette semaine</button>'}</div>`;
  tl.querySelectorAll('[data-del]').forEach(b => b.onclick = run(async () => { await api('/api/planned/' + b.dataset.del, { method: 'DELETE' }); loadWeek(); }, 'Trajet supprimé'));
  const placeSet = (uid, body, msg) => run(async () => { await api('/api/agenda/place', { method: 'POST', body: { uid, ...body } }); asked.clear(); loadWeek(); }, msg)();
  tl.querySelectorAll('[data-place]').forEach(b => b.onclick = () => {
    const v = tl.querySelector(`[data-addr="${CSS.escape(b.dataset.place)}"]`).value.trim();
    if (v) placeSet(b.dataset.place, { where: v }, 'Adresse enregistrée');
  });
  tl.querySelectorAll('[data-keep]').forEach(b => b.onclick = () => placeSet(b.dataset.keep, { where: b.dataset.guess }, 'C\'est noté'));
  tl.querySelectorAll('[data-ignore]').forEach(b => b.onclick = () => placeSet(b.dataset.ignore, { ignore: true }, 'Ignoré : ce n\'est pas un trajet'));
  document.getElementById('none')?.addEventListener('click', run(async () => { await api('/api/week/none', { method: 'POST' }); loadWeek(); }, 'Noté, bonne semaine'));
  document.getElementById('addT').onclick = () => addTripSheet(w);
}

// ce qui se passe pour un trajet noté, dans tous les cas : seulement ce que le serveur enverra vraiment
function tripPromises(a, day) {
  const rows = [['Noté dans Trajets', 'Il y reste jusqu\'au départ.']];
  if (a && !a.ready) rows.push(['Aucun rappel', 'Les notifications ne sont pas réglées sur ton serveur.']);
  else if (a) {
    const [h, m] = (a.eve_at || '').split(':').map(Number);
    const eve = new Date(day + 'T00:00'); eve.setDate(eve.getDate() - 1); eve.setHours(h || 0, m || 0);
    const at = m ? `${h} h ${String(m).padStart(2, '0')}` : `${h} h`;
    const today = eve.toDateString() === new Date().toDateString();
    const name = today ? 'Aujourd\'hui' : eve.toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' }).replace(/^./, c => c.toUpperCase());
    rows.push(!a.eve_at ? ['Pas de rappel la veille', 'Tu l\'as coupé dans Plus, Batterie et trajets.']
      : eve > new Date() ? ['Rappel la veille', `${name} à ${at}, même si la batterie suffit.`]
        : ['Pas de rappel la veille', `C'est trop tard : il part la veille à ${at}.`]);
    rows.push(a.battery ? ['Alerte si la batterie ne suffit pas', 'De la veille au départ.'] : ['Pas d\'alerte de batterie', 'Tu l\'as coupée dans Plus, Batterie et trajets.']);
  }
  return `<div class="label">Dans tous les cas</div><div class="list">${rows.map(([t, s]) => `<div class="row"><div class="main"><div class="t">${esc(t)}</div><div class="s">${esc(s)}</div></div></div>`).join('')}</div>
    ${CAL?.id ? '<p class="note">Ton calendrier, c\'est en plus, si tu veux : « Ajouter au calendrier » sous le trajet, une fois noté. Sans ça, tu ne perds rien.</p>' : ''}`;
}

// ajout d'un trajet : lieu, jour, moment, aller-retour
function addTripSheet(w) {
  const sel = { where: null, day: w.days[0].date, slot: 'matin', rt: false };
  const last = new Date(); last.setDate(last.getDate() + 364);
  const lastDay = `${last.getFullYear()}-${String(last.getMonth() + 1).padStart(2, '0')}-${String(last.getDate()).padStart(2, '0')}`;
  openSheet(`<h2 id="sheetTitle">Ajouter un grand trajet</h2><p class="sub">Je prépare la batterie et le préchauffage.</p><div id="add"></div>`, b => {
    const add = b.querySelector('#add');
    const draw = () => {
      const typedNow = add.querySelector('#wh')?.value || '';
      add.innerHTML = `
        ${w.places.length ? `<div class="chips">${w.places.map(p => `<button class="chip ${sel.where === p.name ? 'on' : ''}" data-p="${esc(p.name)}">${esc(p.name)}</button>`).join('')}</div>` : ''}
        <input class="field" id="wh" placeholder="${w.places.length ? 'ou une adresse, une ville…' : 'Adresse, ville…'}" style="margin-top:10px" autocomplete="off" aria-label="Destination" value="${esc(typedNow)}">
        <label class="label">Quel jour</label>
        <div class="chips">${w.days.map(d => `<button class="chip ${sel.day === d.date ? 'on' : ''}" data-d="${d.date}">${esc(d.label)}</button>`).join('')}</div>
        <label class="label" for="far">ou une date plus lointaine, jusqu'à un an</label>
        <input class="field" type="date" id="far" min="${w.days[0].date}" max="${lastDay}" value="${w.days.some(d => d.date === sel.day) ? '' : esc(sel.day)}">
        <label class="label">Départ</label>
        <div class="chips">${w.slots.map(s => `<button class="chip ${sel.slot === s ? 'on' : ''}" data-s="${esc(s)}">${esc(s)}</button>`).join('')}</div>
        <label class="toggle"><span>Aller-retour dans la journée, sans recharge sur place</span><input type="checkbox" id="rt" ${sel.rt ? 'checked' : ''}></label>
        ${tripPromises(w.alerts, sel.day)}
        <button class="btn primary wide" id="addGo" style="margin-top:18px">Ajouter ce trajet</button>`;
      add.querySelectorAll('[data-p]').forEach(x => x.onclick = () => { sel.where = sel.where === x.dataset.p ? null : x.dataset.p; draw(); });
      add.querySelectorAll('[data-d]').forEach(x => x.onclick = () => { sel.day = x.dataset.d; draw(); });
      add.querySelectorAll('[data-s]').forEach(x => x.onclick = () => { sel.slot = x.dataset.s; draw(); });
      add.querySelector('#rt').onchange = e => { sel.rt = e.target.checked; };
      add.querySelector('#far').onchange = e => { sel.day = e.target.value || w.days[0].date; draw(); };
      add.querySelector('#addGo').onclick = async () => {
        const typed = add.querySelector('#wh').value.trim();
        const where = sel.where || typed;
        if (!where) return toast('Choisis un lieu');
        try {
          await api('/api/planned', { method: 'POST', body: { where, day: sel.day, slot: sel.slot, round_trip: sel.rt } });
          toast('Trajet ajouté');
          loadWeek(); loadBrief();
          if (typed && !sel.where) {  // une adresse tapée : lui donner un nom pour la prochaine fois
            add.innerHTML = `<label class="label" for="nm2">Donner un nom à ce lieu pour la prochaine fois ?</label>
              <div class="inline"><input class="field" id="nm2" placeholder="Chalet, chez Camille…"><button class="btn" id="nmGo">Enregistrer</button></div>
              <button class="btn wide ghost" style="margin-top:10px" id="nmNo">Plus tard</button>`;
            add.querySelector('#nmNo').onclick = () => closeSheet();
            add.querySelector('#nmGo').onclick = run(async () => {
              const name = add.querySelector('#nm2').value.trim(); if (!name) return;
              await api('/api/places', { method: 'POST', body: { name, address: typed } });
              closeSheet();
            }, 'Lieu enregistré');
          } else closeSheet();
        } catch (e) { toast(e.message); }
      };
    };
    draw();
  });
}

// ---------------------------------------------------------------- onglet Bilan
const MOIS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre'];
let month = qs.get('m') || (() => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`; })();
function shift(m, k) { let [y, mo] = m.split('-').map(Number); mo += k; if (mo < 1) { mo = 12; y--; } if (mo > 12) { mo = 1; y++; } return `${y}-${String(mo).padStart(2, '0')}`; }

async function viewBilan() {
  const [y, mo] = month.split('-').map(Number);
  view.innerHTML = `<div class="top"><div class="toprow"><h1>Bilan</h1>
      <div class="month"><button id="prev" aria-label="Mois précédent">${I.left}</button><button id="next" aria-label="Mois suivant">${I.right}</button></div></div>
    <p class="where mname">${MOIS[mo - 1]} ${y}</p></div>
    <div id="bil"><div class="list" style="margin-top:26px">${skel(4)}</div></div>`;
  document.getElementById('prev').onclick = () => { month = shift(month, -1); viewBilan(); };
  document.getElementById('next').onclick = () => { month = shift(month, 1); viewBilan(); };
  let r, hist;
  try { [r, hist] = await Promise.all([api('/api/bilan?m=' + month), api('/api/charges/history?days=400')]); }
  catch (e) { document.getElementById('bil').innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
  const inMonth = hist.filter(c => c.start_ts.startsWith(month));
  const kwhCar = inMonth.reduce((a, c) => a + (c.kwh || 0), 0);
  const fast = inMonth.filter(c => c.fast).length;
  const temps = r.by_temperature.filter(b => b.kwh_100 != null);
  const maxT = Math.max(...temps.map(b => b.kwh_100), 1);
  // coût du mois tiré de toutes les charges vues par la voiture : prix payé, sinon estimé (pas seulement les
  // charges suivies par chargeplan : une facture du 5/12 manquait au total, vu le 7/12/2026)
  const priced = inMonth.filter(c => (c.paid_eur ?? c.est_eur) != null);
  const eur = priced.reduce((a, c) => a + (c.paid_eur ?? c.est_eur), 0);
  const gridKwh = priced.reduce((a, c) => a + (c.kwh_grid ?? c.kwh ?? 0), 0);  // énergie au compteur, estimée
  const eurKwh = eur && gridKwh ? eur / gridKwh : null;
  const unpriced = inMonth.length - priced.length;
  const hero = eur ? `<b>${fr(eur, 0)}<small>€</small></b><span>de recharge en ${MOIS[mo - 1]}${eurKwh ? `, ${fr(eurKwh, 2)} € le kWh à la borne` : ''}${unpriced ? `, hors ${unpriced} charge${unpriced > 1 ? 's' : ''} au prix inconnu` : ''}</span>`
    : `<b>${fr(kwhCar)}<small>kWh</small></b><span>rechargés en ${MOIS[mo - 1]}, ${inMonth.length} charge${inMonth.length > 1 ? 's' : ''} dont ${fast} rapide${fast > 1 ? 's' : ''}</span>`;
  document.getElementById('bil').innerHTML = `
    <div class="hero-num">${hero}</div>
    <section class="block" style="margin-top:22px"><div class="stats">
      <div><b>${r.km ? fr(r.km) : '?'}</b><span>km relevés</span></div>
      <div><b>${r.kwh_100 != null ? fr(r.kwh_100, 1) : '?'}</b><span>kWh/100 km</span></div>
      <div><b>${eur ? fr(eur, 0) + ' €' : '?'}</b><span>coût connu</span></div>
    </div></section>
    <section class="block"><header><h2>Recharges</h2><small>vues par la voiture</small></header>
      <div class="list" id="monthCharges">${inMonth.length ? inMonth.slice(0, 4).map(chargeRow).join('')
        + (inMonth.length > 4 ? `<button class="row" id="allCh"><div class="main"><div class="t">Les ${inMonth.length} recharges du mois</div></div>${I.down}</button>` : '')
        : `<div class="empty"><b>Aucune recharge connue ce mois-ci.</b><button class="btn small" id="imp" style="margin-top:10px">Importer l'historique de la voiture</button></div>`}</div></section>
    ${temps.length ? `<section class="block"><header><h2>Conso selon la température</h2><small>kWh aux 100 km</small></header><div class="bars">${temps.map(b => `<div class="bar"><span>${esc(b.label)}</span><i><b style="width:${b.kwh_100 / maxT * 100}%"></b></i><span>${fr(b.kwh_100, 1)}</span></div>`).join('')}</div></section>` : ''}
    ${r.good.length ? `<section class="block"><header><h2>Bien joué</h2></header><div class="list">${r.good.map(g => `<div class="row"><span class="dot ok"></span><div class="main"><div class="t wrap">${esc(g)}</div></div></div>`).join('')}</div></section>` : ''}
    ${r.bad.length ? `<section class="block"><header><h2>À corriger</h2></header><div class="list">${r.bad.map(b => `<div class="row"><span class="dot warn"></span><div class="main"><div class="t wrap">${esc(b.what)}</div></div>${b.eur ? `<div class="end"><b>≈ ${fr(b.eur, 2)} €</b></div>` : ''}</div>`).join('')}</div></section>` : ''}
    ${r.calibration?.note ? `<p class="note">${esc(r.calibration.note)}</p>` : ''}`;
  document.getElementById('imp')?.addEventListener('click', run(async () => { const x = await api('/api/charges/import', { method: 'POST' }); viewBilan(); return x; }, x => `${x.imported} recharges importées`));
  const wire = () => document.querySelectorAll('#monthCharges [data-ts]').forEach(b => b.onclick = () => chargeSheet2(hist.find(x => x.start_ts === b.dataset.ts), viewBilan));
  wire();
  document.getElementById('allCh')?.addEventListener('click', () => { document.getElementById('monthCharges').innerHTML = inMonth.map(chargeRow).join(''); wire(); });
}

// un lien « Relier un navigateur » (#/relier?c=...) : la clé de ce navigateur, puis l'appli (9/12/2026)
(async () => {
  const m = location.hash.match(/^#\/relier\?c=([\w-]{10,100})$/);
  if (!m) return route();
  history.replaceState(null, '', location.pathname);  // le code ne reste pas dans l'adresse
  // Ce navigateur a déjà une clé qui marche : le lien ne la remplace pas (le navigateur principal y perdrait son rôle,
  // même règle que `?token=`), et le code reste bon pour l'appareil à qui il était destiné.
  if (TOKEN && (await fetch('/api/v1/devices', { headers: H }).catch(() => null))?.ok) {
    route(); toast('Ce navigateur est déjà relié : ouvre ce lien dans l\'autre navigateur.'); return;
  }
  const key = await claimCode(m[1]);
  if (key) { keep(key); location.reload(); return; }
  keyAsked = true;
  document.getElementById('view').innerHTML = `<div class="top"><div><h1>Électron libre</h1><p class="where">Lien refusé.</p></div></div>
    <div class="brief"><h2>Ce lien ne marche plus</h2><p>Il est périmé (10 minutes) ou a déjà servi. Demandes-en un nouveau au
    navigateur principal : Plus, Appareils, « Relier un navigateur ».</p></div>`;
})();
