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
// Une requête finit toujours par répondre : passé le délai, elle est abandonnée (revue du 23/12/2026 : un serveur muet, Tailscale
// éteint par exemple, laissait l'écran vide sans un mot, et plus aucun relevé ne partait ensuite).
async function fetchJSON(path, init = {}, ms = 15000, file = false) {
  const stop = new AbortController(), t = setTimeout(() => stop.abort(), ms);
  try {
    const r = await fetch(path, { ...init, signal: stop.signal });
    return [r, await (file && r.ok ? r.blob() : r.json()).catch(e => { if (stop.signal.aborted) throw e; return null; })];
  } finally { clearTimeout(t); }
}
const postJSON = (path, body) => fetchJSON(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const qs = new URLSearchParams(location.search);
// La clé déjà rangée passe d'abord : un lien `?token=` ne la remplace jamais (revue de sécurité du 16/12/2026 : un simple
// lien suffisait à effacer la clé du navigateur principal). Il ne sert que sur un navigateur qui n'en a pas encore.
let TOKEN = null;
try { TOKEN = localStorage.getItem('cp_token'); } catch (e) { /* navigation privée */ }
const urlToken = qs.get('token');
if (urlToken && !TOKEN) { TOKEN = urlToken; try { localStorage.setItem('cp_token', urlToken); } catch (e) { /* navigation privée */ } }
if (urlToken) history.replaceState(null, '', location.pathname + location.hash);  // la clé ne reste pas dans l'adresse
const H = TOKEN ? { Authorization: 'Bearer ' + TOKEN } : {};
// Plusieurs voitures (23/12/2026) : tout l'écran parle d'une seule, celle-ci. Un lien de notification la désigne ; sinon la
// dernière choisie. En changer recharge la page : aucun reste de l'autre voiture ne peut s'y glisser.
const stored = (s, k) => { try { return s.getItem(k); } catch (e) { return null; } };
const store = (s, k, v) => { try { s.setItem(k, v); } catch (e) { /* navigation privée */ } };
const askedCar = /^\d{1,3}$/.test(qs.get('voiture') || '') ? qs.get('voiture') : null;
const CAR = +(askedCar || stored(sessionStorage, 'car') || stored(localStorage, 'car') || 1);
const chosen = !!(askedCar || stored(sessionStorage, 'car'));   // sinon, à plusieurs, l'appli s'ouvre sur le garage
if (askedCar) { store(sessionStorage, 'car', askedCar); qs.delete('voiture'); qs.delete('token'); history.replaceState(null, '', location.pathname + (qs.size ? '?' + qs : '') + location.hash); }
if (CAR > 1) H['X-Voiture'] = String(CAR);
let cars = [], carsErr = null;   // les voitures du serveur, avec le résumé de chacune
function useCar(id, hash = '#/voiture') {
  store(sessionStorage, 'car', id); store(localStorage, 'car', id);
  if (id === CAR) { if (location.hash === hash) route(); else location.hash = hash; return; }
  history.replaceState(null, '', location.pathname + hash); location.reload();
}
async function loadCars() {
  const r = await api('/api/v1/cars').catch(e => { carsErr = e; return null; });
  if (r) { carsErr = null; cars = r.cars; store(localStorage, 'nCars', cars.length); }
  return cars;
}

// Pas encore de clé sur ce navigateur. Un serveur neuf propose d'en devenir le propriétaire (accueil, 9/12/2026) :
// rien à recopier. Sinon, la clé principale reste possible (secours). Sur iPhone, l'appli posée sur l'écran d'accueil a
// son propre stockage, séparé de Safari : elle ne connaît pas la clé ouverte dans Safari (vu le 7/12/2026).
// C'est un état de l'appli, pas un écran de passage (revue du 23/12/2026) : tant qu'il dure, chaque onglet montre comment se
// relier, et plus rien ne part vers le serveur (des essais ratés en série finissent par le faire attendre).
let unlinked = false, asking = false, keyNote = '';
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
  const [r, j] = await postJSON('/api/v1/pairing/claim', { code, name: deviceName() }).catch(() => { throw new Error('Serveur injoignable : réessaie dans un instant.'); });
  if (r.ok && j?.key) return j.key;
  throw new Error('Ce lien ne marche plus : il est périmé (10 minutes) ou a déjà servi. Demandes-en un nouveau au navigateur principal : Plus, Appareils, « Relier un navigateur ».');
}
// `note` : ce qui vient de se passer (lien refusé, trop d'essais), écrit sous le champ
async function askKey(note = '') {
  const v = view, say = () => { const e = document.getElementById('linkErr'); if (e && keyNote) { e.hidden = false; e.textContent = keyNote; } };
  if (note) keyNote = note;
  if (!unlinked) {   // la clé vient d'être refusée : ce qui était à l'écran s'arrête là
    unlinked = true; home = null;
    if (cleanup) { cleanup(); cleanup = null; }
    closeSheet(0, true); updateBand(); view.className = '';
  }
  if (document.getElementById('linkIn') || document.getElementById('mine')) return say();   // ce qui y est déjà écrit reste
  if (asking) return;
  asking = true;
  const w = await fetchJSON('/api/v1/welcome').then(x => x[1]).catch(() => null);
  asking = false;
  if (w && w.open) {   // même avec une vieille clé refusée : l'accueil la remplace
    v.innerHTML = `<div class="top"><div><h1>Électron libre</h1><p class="where">Ton serveur est prêt.</p></div></div>
      <div class="brief"><h2>Fais-en le tien</h2><p>Ce navigateur devient la télécommande principale du serveur. C'est
      depuis lui que tu relieras ton iPhone, par un QR code. Aucune clé à recopier.</p>
      <button class="btn go wide" id="mine" style="margin-top:16px">C'est mon serveur</button>
      <p class="note" style="margin-top:12px">Proposé une seule fois, pendant ${Number(w.minutes)} minutes après le démarrage, depuis ton réseau.</p></div>`;
    document.getElementById('mine').onclick = async e => {
      e.target.disabled = true;
      // l'adresse par laquelle ce navigateur voit le serveur : le serveur en tire celle du QR code de l'iPhone
      const [r, j] = await postJSON('/api/v1/welcome', { name: deviceName(), origin: location.origin }).catch(() => []);
      if (r?.ok && j?.key) { keep(j.key); history.replaceState(null, '', '#/plus/appareils'); location.reload(); return; }
      TOKEN = null; v.innerHTML = ''; askKey();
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
    <button class="btn go wide" id="keyOk" style="margin-top:12px">Enregistrer</button></details>
    <button class="btn wide ghost" id="again" style="margin-top:10px">Recharger la page</button></div>`;   // l'appli posée sur l'écran d'accueil n'a pas de bouton pour ça
  say();
  document.getElementById('again').onclick = () => location.reload();
  const link = async () => {
    const err = document.getElementById('linkErr'), btn = document.getElementById('linkOk');
    const code = pairCode(document.getElementById('linkIn').value);
    err.hidden = false;
    if (!code) { err.textContent = 'Ce n\'est pas un lien « Relier un navigateur » : copie-le en entier.'; return; }
    btn.disabled = true; err.textContent = 'Un instant…';
    try { keep(await claimCode(code)); location.reload(); }
    catch (e) { btn.disabled = false; err.textContent = e.message; }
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

// Combien de temps attendre : le serveur répond en une seconde ; ce qui interroge la voiture ou My Renault, ou télécharge un
// fichier, en prend parfois bien plus ; un trajet à calculer ou une adresse à trouver passent par des services publics
const patience = (path, method) => /vehicle\/|comfort\/|cars\/|refresh|import|export|fresh=true|free=true/.test(path) ? 75000
  : method !== 'GET' ? 45000 : /plan|geocode|week|brief/.test(path) ? 30000 : 15000;
const refused = msg => Object.assign(new Error(msg), { status: 401 });
async function ask(path, method, body, keepalive, file) {
  if (unlinked) throw refused('Ce navigateur n\'est pas relié au serveur');
  // serveur injoignable (réseau coupé, serveur arrêté ou muet) : une erreur en français, d'état 0, plutôt que « Failed to fetch »
  const [r, j] = await fetchJSON(path, { method, keepalive, headers: { ...H, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined }, patience(path, method), file)
    .catch(e => { throw Object.assign(new Error(e.name === 'AbortError' && method !== 'GET' ? 'Le serveur n\'a pas répondu : vérifie avant de recommencer' : 'Serveur injoignable'), { status: 0 }); });
  const d = j?.detail, why = typeof d === 'string' ? d : d?.[0]?.msg ? `Saisie refusée : ${d[0].msg}` : `erreur ${r.status}`;
  if (r.status === 401) { askKey(); throw refused(why); }
  if (r.status === 429 && /essais de clé/.test(why)) {   // déjà trop d'essais avec une clé refusée : même écran, avec le délai
    askKey('Trop d\'essais avec une clé refusée : le serveur attend quelques minutes avant d\'en accepter un autre. Un lien neuf marche tout de suite.'); throw refused(why);
  }
  if (r.status === 404 && CAR > 1 && /^cette voiture n'est plus suivie/.test(why)) useCar(1, '#/garage');   // retirée depuis
  if (!r.ok) throw Object.assign(new Error(why), { status: r.status });
  return j;
}
// À l'ouverture, la première requête passe seule et les autres l'attendent : avec une clé refusée ou un serveur arrêté, une seule
// part, pas six. Dès qu'elle a répondu, plus personne n'attend.
let scout = null, opened = false;
async function api(path, { method = 'GET', body, keepalive = false, file = false, auto = false } = {}) {
  if (!opened && scout) await scout;
  // une suppression attend encore qu'on l'annule : elle part avant tout le reste, sinon elle emporte ce qu'on vient de ressaisir ;
  // `auto` : l'appli se met à jour d'elle-même, personne n'a rien écrit
  if (method !== 'GET' && !auto && removing && !gone(path)) await removing.go(true);
  const first = !opened && !scout, p = ask(path, method, body, keepalive, file);
  if (first) {
    scout = p.then(() => { opened = true; }, e => { scout = null; if (e.status === 0) throw e; opened = !unlinked; });
    scout.catch(() => {});
  }
  return p;
}
// un fichier à garder : la clé passe dans l'en-tête, jamais dans l'adresse, donc pas de simple lien
async function download(path, name) {
  const b = await api(path, { file: true }).catch(e => { throw e.status === 404 ? new Error('Ce serveur ne sait pas encore exporter : mets-le à jour') : e; });
  if (!b) throw new Error('Le fichier n\'est pas arrivé en entier : réessaie');
  const url = URL.createObjectURL(b), a = Object.assign(document.createElement('a'), { href: url, download: name });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fr = (x, d = 0) => x == null || Number.isNaN(+x) ? '?' : (Math.abs(+x) < 0.5 * 10 ** -d ? 0 : +x).toLocaleString('fr-FR', { minimumFractionDigits: d, maximumFractionDigits: d });
// Prix : le serveur ne donne que du TTC ; hors taxe (Plus, « Prix hors taxe »), on le convertit ici et on le dit. Le
// stationnement n'est pas une recharge : jamais converti.
const prices = () => home?.prices || JSON.parse(localStorage.getItem('prices') || '{}');   // gardé : juste dès l'ouverture
const isHT = () => !!prices().ht;
const vat = () => isHT() ? 1 + prices().vat_rate / 100 : 1;
const net = v => v / vat();
const eurUnit = () => isHT() ? '€\u00a0HT' : '€';
const euros = (v, d = 2) => v == null ? '?' : `${fr(net(v), d)}\u00a0${eurUnit()}`;
const ttcTag = () => isHT() ? ' TTC' : '';   // ce qu'on saisit reste TTC, comme sur la borne : on le dit
// un prix d'une facture : hors taxe, avec le TTC à côté pour le retrouver
const eurosBoth = v => isHT() ? `${euros(v)} (${fr(v, 2)}\u00a0€\u00a0TTC)` : euros(v);
// « 7 h 45 », « 8 h » : l'heure comme on la dit, partout pareil (22/12/2026)
const hm = d => { const x = new Date(d), m = x.getMinutes(); return `${x.getHours()}\u00a0h${m ? `\u00a0${String(m).padStart(2, '0')}` : ''}`; };
const JOURS = ['dim.', 'lun.', 'mar.', 'mer.', 'jeu.', 'ven.', 'sam.'];
function when(d) {
  const x = new Date(d), now = new Date(), tom = new Date(now); tom.setDate(now.getDate() + 1);
  if (x.toDateString() === now.toDateString()) return `aujourd'hui ${hm(x)}`;
  if (x.toDateString() === tom.toDateString()) return `demain ${hm(x)}`;
  // au-delà d'un mois, le jour seul ne dit plus lequel ; l'année si ce n'est pas la nôtre
  if (x - now > 25 * 864e5) return `${JOURS[x.getDay()]} ${x.toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', ...(x.getFullYear() !== now.getFullYear() && x - now > 60 * 864e5 ? { year: 'numeric' } : {}) })}, ${hm(x)}`;
  return `${JOURS[x.getDay()]} ${x.getDate()}, ${hm(x)}`;
}
// un événement « journée entière » ne dit que le jour : l'heure envoyée avec lui est supposée
const whenTrip = t => t.all_day ? `${when(t.depart).replace(hm(t.depart), '').replace(/[\s,]+$/, '')}, heure non précisée` : when(t.depart);
function ago(min) {
  if (min == null) return '';
  if (min < 2) return 'à l\'instant';
  if (min < 60) return `il y a ${min} min`;
  if (min < 48 * 60) return `il y a ${Math.round(min / 60)} h`;
  return `il y a ${Math.round(min / 1440)} j`;
}
const dur = m => m < 60 ? `${Math.round(m)} min` : `${Math.floor(m / 60)} h ${String(Math.round(m % 60)).padStart(2, '0')}`;
const dist = km => km == null ? '' : km < 1 ? `${fr(km * 1000)} m` : `${fr(km, km < 10 ? 1 : 0)} km`;
// « 7 h 45 », « 21 °C », « 50 % » ne se coupent pas en fin de ligne
const nb = t => String(t).replace(/(\d) (?=(?:h|%|km|°C|kW|min|€)(?![a-zà-ÿ]))/g, '$1\u00a0').replace(/(\d\u00a0h) (?=\d\d(?!\d))/g, '$1\u00a0');
// le temps de le lire : un message long ou une erreur reste plus longtemps ; `undo` : un bouton « Annuler »
function toast(msg, { bad = false, undo = null } = {}) {
  const t = document.getElementById('toast'), hide = () => { t.classList.remove('show'); t.querySelector('button')?.remove(); };
  t.textContent = nb(capitalize(String(msg)));
  if (undo) { const b = document.createElement('button'); b.textContent = 'Annuler'; b.onclick = () => { hide(); undo(); }; t.append(b); }
  t.classList.toggle('undo', !!undo); t.classList.add('show');
  clearTimeout(toast.t); toast.t = setTimeout(hide, undo ? UNDO_MS : Math.min(9000, Math.max(bad ? 4000 : 2600, String(msg).length * 70)));
}
const oops = e => { if (e.status !== 401) toast(e.message, { bad: true }); };   // 401 : l'écran pour se relier est déjà là
// Un envoi à la fois : le bouton touché se montre occupé et ne répond plus jusqu'à la réponse (revue du 23/12/2026 : deux touches
// sur « Ajouter ce trajet » en ajoutaient deux). Il garde le focus : `aria-disabled`, pas `disabled`.
const held = new WeakSet();
const run = (fn, ok) => async (...a) => {
  const ev = window.event, b = ev && /^(click|submit)$/.test(ev.type) ? ev.submitter || ev.target.closest?.('button') : null;
  if (b && held.has(b)) return;
  const hold = on => { if (!b) return; held[on ? 'add' : 'delete'](b); b.classList.toggle('busy', on); for (const k of ['aria-busy', 'aria-disabled']) on ? b.setAttribute(k, 'true') : b.removeAttribute(k); };
  hold(true);
  try { const r = await fn(...a); if (ok) toast(typeof ok === 'function' ? ok(r) : ok); return r; } catch (e) { oops(e); } finally { hold(false); }
};
// un interrupteur montre ce que le serveur a accepté : envoi raté, il revient où il était
function flip(x, send, ok) {
  x.onchange = async () => {
    const on = x.checked, had = document.activeElement === x;
    x.disabled = true;
    try { await send(on); toast(ok(on)); } catch (e) { x.checked = !on; oops(e); }
    x.disabled = false;   // la réponse a pu redessiner la liste : le focus suit l'interrupteur
    if (had) (x.isConnected ? x : document.querySelector(x.id ? '#' + x.id : `[data-on="${x.dataset.on}"]`))?.focus({ preventScroll: true });
  };
}
// Copier : le presse-papiers n'existe qu'en https ou sur la machine elle-même. Ailleurs, le texte est à l'écran, on le sélectionne
// et on demande la copie à l'ancienne ; si le navigateur la refuse aussi, il reste sélectionné, à copier à la main.
async function copyText(text, el, ok) {
  try { await navigator.clipboard.writeText(text); return toast(ok); } catch (e) { /* la suite */ }
  if (el.select) { el.focus(); el.select(); el.setSelectionRange(0, text.length); } else getSelection().selectAllChildren(el);
  let done = false;
  try { done = document.execCommand('copy'); } catch (e) { /* refusé */ }
  toast(done ? ok : 'Copie-le à la main : il est sélectionné');
}
// Supprimer se rattrape (revue du 23/12/2026) : la ligne s'en va tout de suite, la demande ne part qu'une fois passé le temps de
// toucher « Annuler », ou dès que l'appli passe à l'arrière-plan.
const UNDO_MS = 6000;
let removing = null;
const gone = path => removing?.path === path;
function removeSoon(msg, path, row, after = () => {}) {   // `after(true)` : supprimé ; `after(false)` : la ligne doit revenir
  removing?.go();
  const back = () => { if (row.isConnected) row.hidden = false; else after(false); };
  const me = removing = { path, async go(early = false) {
    clearTimeout(t); if (gone(path)) removing = null;
    if (early) document.getElementById('toast').classList.remove('show');
    try { await api(path, { method: 'DELETE', keepalive: early }); after(true); } catch (e) { oops(e); back(); }
  } };
  const t = setTimeout(() => me.go(), UNDO_MS);
  row.hidden = true;
  toast(msg, { undo: () => { if (removing !== me) return; clearTimeout(t); removing = null; back(); } });
}
document.addEventListener('visibilitychange', () => { if (document.hidden) removing?.go(true); });
addEventListener('pagehide', () => removing?.go(true));
// un champ à remplir : vide, le curseur s'y place et on dit ce qui manque
const wanted = (el, msg) => { const v = el.value.trim(); if (v) return v; el.focus(); throw new Error(msg); };
// une puce choisie, pour l'œil et pour un lecteur d'écran
const press = (el, on) => { el.classList.toggle('on', on); el.setAttribute('aria-pressed', String(on)); };
const ymd = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
// la même date un mois plus tard, au plus tard le dernier jour du mois (31 janvier, puis 28 février) ; même calcul dans rappel.js
const nextMonth = day => { const [y, m, d] = day.slice(0, 10).split('-').map(Number); return ymd(new Date(y, m, Math.min(d, new Date(y, m + 1, 0).getDate()))); };
const isApple = /iPhone|iPad|Macintosh/.test(navigator.userAgent);
const mapsLink = (lat, lon, walk) => isApple
  ? `https://maps.apple.com/?daddr=${lat},${lon}&dirflg=${walk ? 'w' : 'd'}`
  : `https://www.google.com/maps/dir/?api=1&destination=${lat},${lon}&travelmode=${walk ? 'walking' : 'driving'}`;
// une épingle sur Google Maps (21/12/2026) : lien public, sans clé ni frais ; l'appli Google Maps de l'iPhone s'en charge si elle est là
const gmapsPin = (lat, lon) => `https://www.google.com/maps/search/?api=1&query=${(+lat).toFixed(6)},${(+lon).toFixed(6)}`;

// une adresse ou un numéro venus d'une base ouverte : https et rien d'autre, un « + » et des chiffres et rien d'autre
const webLink = u => { try { return new URL(u).protocol === 'https:' ? u : null; } catch (e) { return null; } };
const telNum = n => { const x = String(n ?? '').replace(/[\s.()-]/g, ''); return /^\+\d{6,15}$/.test(x) ? x : null; };
const telText = n => n.startsWith('+33') && n.length === 12 ? `0${n.slice(3)}`.replace(/\d\d(?=\d)/g, '$&\u00a0') : n;
const I = {
  fan: '<svg viewBox="0 0 24 24"><path d="M12 12c0-3 1.5-7 4.5-7S20 8 17 10.5c-1.6 1.3-3.4 1.5-5 1.5ZM12 12c3 0 7 1.5 7 4.5S16 20 13.5 17c-1.3-1.6-1.5-3.4-1.5-5ZM12 12c0 3-1.5 7-4.5 7S4 16 7 13.5C8.6 12.2 10.4 12 12 12ZM12 12c-3 0-7-1.5-7-4.5S8 4 10.5 7c1.3 1.6 1.5 3.4 1.5 5Z"/></svg>',
  bolt: '<svg viewBox="0 0 24 24"><path d="M13 3 5 14h6l-1 7 8-11h-6l1-7Z"/></svg>',
  boltOff: '<svg viewBox="0 0 24 24"><path d="M13 2 9.6 6.6l6.3 6.3L19 9.5h-6.5L13 2ZM8.2 8.4 4 14h6.5l-1 8 4.9-6.4-6.2-7.2Z"/><path d="M3 3l18 18" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  plugFill: '<svg viewBox="0 0 24 24"><path d="M8 2.5a1.2 1.2 0 0 1 2.4 0V7h3.2V2.5a1.2 1.2 0 0 1 2.4 0V7h1.2c.7 0 1.3.6 1.3 1.3v2.5a6.5 6.5 0 0 1-5.2 6.4v3.6a1.3 1.3 0 0 1-2.6 0v-3.6a6.5 6.5 0 0 1-5.2-6.4V8.3C5.5 7.6 6.1 7 6.8 7H8V2.5Z"/></svg>',
  clockFill: '<svg viewBox="0 0 24 24"><path fill-rule="evenodd" d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm1 4.5v5h3.5a1 1 0 0 1 0 2H12a1 1 0 0 1-1-1v-6a1 1 0 0 1 2 0Z"/></svg>',
  checkFill: '<svg viewBox="0 0 24 24"><path fill-rule="evenodd" d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm4.7 7.7-5.5 6a1 1 0 0 1-1.5 0l-2.5-2.6a1 1 0 1 1 1.5-1.4l1.7 1.8 4.8-5.2a1 1 0 0 1 1.5 1.4Z"/></svg>',
  doubt: '<svg viewBox="0 0 24 24"><path fill-rule="evenodd" d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm0 14.3a1.3 1.3 0 1 1 0 2.6 1.3 1.3 0 0 1 0-2.6Zm-3.9-6.6a3.9 3.9 0 1 1 5.6 3.5c-.5.3-.7.5-.7 1v.3a1 1 0 0 1-2 0v-.4c0-1.3.8-2.2 1.8-2.7A1.9 1.9 0 1 0 10.1 9.7a1 1 0 0 1-2 0Z"/></svg>',
  boltFill: '<svg viewBox="0 0 24 24"><path d="M13 2 4 14h6.5L9.5 22 19 9.5h-6.5L13 2Z"/></svg>',
  pin: '<svg viewBox="0 0 24 24"><path d="M12 21s7-6.1 7-11.5A7 7 0 0 0 5 9.5C5 14.9 12 21 12 21Z"/><circle cx="12" cy="9.5" r="2.5"/></svg>',
  plug: '<svg viewBox="0 0 24 24"><path d="M9 3v5M15 3v5M7 8h10v3a5 5 0 0 1-10 0V8ZM12 16v5"/></svg>',
  refresh: '<svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 0 0-14.6-4.5M4 4v4h4M4 13a8 8 0 0 0 14.6 4.5M20 20v-4h-4"/></svg>',
  check: '<svg viewBox="0 0 24 24"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>',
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
  phone: '<svg class="ico" viewBox="0 0 24 24"><path d="M6.5 4h3l1.5 4-2 1.6a11 11 0 0 0 5.4 5.4l1.6-2 4 1.5v3a1.8 1.8 0 0 1-2 1.8A15 15 0 0 1 4.7 6a1.8 1.8 0 0 1 1.8-2Z"/></svg>',
  star: '<svg class="ico" viewBox="0 0 24 24"><path d="m12 4 2.45 5 5.55.8-4 3.9.95 5.5L12 16.6l-4.95 2.6.95-5.5-4-3.9 5.55-.8L12 4Z"/></svg>',
  save: '<svg class="ico" viewBox="0 0 24 24"><path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 19.5h14"/></svg>',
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
// La voiture sans l'ombre que Renault peint dessous : elle est presque opaque, et la lumière de la charge la remplissait
// entre les roues (22/12/2026). La voiture est opaque, l'ombre jamais tout à fait : on garde ce qui est plein, bord adouci
// d'un pixel. Même calcul que CarArt.cutOut dans l'appli iPhone, fait une fois par page.
let carCut = null;
function cutCar() {
  carCut ||= (async () => {
    const img = new Image();
    img.src = imgUrl('droite');
    await img.decode();
    const c = Object.assign(document.createElement('canvas'), { width: img.naturalWidth, height: img.naturalHeight }), x = c.getContext('2d');
    x.drawImage(img, 0, 0);
    const w = c.width, h = c.height, d = x.getImageData(0, 0, w, h), a = d.data, full = new Uint8Array(w * h);
    for (let i = 0; i < full.length; i++) full[i] = a[i * 4 + 3] > 250 ? 1 : 0;
    for (let y = 0, i = 0; y < h; y++) for (let k = 0; k < w; k++, i++) {
      let n = 0;
      if (full[i]) for (let v = -1; v <= 1; v++) for (let u = -1; u <= 1; u++) n += y + v < 0 || y + v >= h || k + u < 0 || k + u >= w ? 1 : full[i + v * w + u];
      a[i * 4] = a[i * 4 + 1] = a[i * 4 + 2] = 0;  // seule la forme sert : une image toute noire ne pèse rien
      a[i * 4 + 3] = n * 255 / 9;
    }
    x.putImageData(d, 0, 0);
    return c.toDataURL('image/png');  // pas toBlob : le navigateur le remet à plus tard, jusqu'à 3 s dans un onglet au repos
  })().catch(e => { carCut = null; throw e; });
  return carCut;
}
// pose la voiture détourée sur les lumières qui l'attendent ; d'ici là, elles restent éteintes
const lightCar = el => { const l = el.querySelectorAll('.lit.wait'); if (l.length) cutCar().then(u => l.forEach(x => { x.style.setProperty('--art', `url('${u}')`); x.classList.remove('wait'); })).catch(() => {}); };
const imgUrl = (v, car = CAR) => {
  const p = new URLSearchParams({ ...(TOKEN ? { token: TOKEN } : {}), ...(car > 1 ? { voiture: car } : {}) });
  return `/api/vehicle/image/${v}${p.size ? '?' + p : ''}`;
};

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
let sheetY = 0, sheetH = 0, sheetAnim = null;
// feuille ouverte, le reste de la page ne se touche ni ne se lit ; à la fermeture, le focus revient au bouton d'où elle vient
let opener = null;
const behind = on => document.querySelectorAll('#view, #acc, .tabs').forEach(x => { x.inert = on; });
function giveBack() {
  const o = opener; opener = null;
  if (!o || o === document.body) return;
  ((o.isConnected ? o : o.id && document.getElementById(o.id)) || view).focus({ preventScroll: true });
}
function setSheetY(y) {
  sheetY = y;
  sheet.style.transform = `translateY(${Math.max(y, -24)}px)`;
  scrim.style.opacity = String(Math.max(0, Math.min(1, 1 - y / (sheetH || 1))));
}
function openSheet(html, mount) {
  sheetAnim?.stop();
  if (sheet.hidden) opener = document.activeElement;
  sheetBody.innerHTML = html;
  sheet.hidden = false; scrim.hidden = false;
  sheet.scrollTop = 0;
  if (mount) mount(sheetBody);
  sheetH = sheet.offsetHeight;
  setSheetY(sheetH);
  sheetAnim = spring({ from: sheetH, to: 0, response: 0.42, damping: 1, onUpdate: setSheetY });
  sheet.focus({ preventScroll: true });
  behind(true);
}
function hideSheet() {
  sheet.hidden = true; scrim.hidden = true; sheetBody.innerHTML = ''; scrim.style.opacity = '';
  behind(false); giveBack();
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
document.getElementById('sheetX').onclick = () => closeSheet();
document.addEventListener('keydown', e => { if (e.key === 'Escape' && !sheet.hidden) closeSheet(); });

// glisser la feuille : elle suit le doigt, puis on projette l'élan pour décider (fermer ou revenir)
(function dragSheet() {
  let start = null, samples = [], dragging = false;
  const y = e => (e.touches ? e.touches[0] : e).clientY;
  const begin = e => {
    if (sheet.hidden) return;
    const onGrab = e.target.closest('.grab');
    if (!onGrab && sheet.scrollTop > 0) return;
    if (e.target.closest('input, select, textarea, .dial')) return;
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
const routes = { garage: viewGarage, voiture: viewCar, bornes: viewMap, trajets: viewTrips, bilan: viewBilan, plus: viewMore };
const TABS = Object.keys(routes).slice(1);   // le garage est au-dessus des onglets
const isLink = () => /^#\/relier\?c=/.test(location.hash);
function route() {
  if (isLink()) return takeLink();   // un lien « Relier un navigateur » collé dans l'onglet déjà ouvert
  let [path, query = ''] = location.hash.replace(/^#\/?/, '').split('?');
  if (path === 'reglages') {  // ancien onglet Réglages (liens des notifications déjà envoyées)
    history.replaceState(null, '', /parking=1/.test(query) ? '#/plus/stationnement' : '#/plus');
    path = location.hash.slice(2);
  }
  const parts = (path || 'voiture').split('/');
  const name = routes[parts[0]] ? parts[0] : 'voiture';
  document.querySelectorAll('.tabs a').forEach(a => { a.classList.toggle('on', a.dataset.tab === name); if (a.dataset.tab === name) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
  document.querySelector('.tabs').hidden = name === 'garage';
  document.querySelector('.tabs .hilite').style.transform = `translateX(${TABS.indexOf(name) * 100}%)`;
  if (cleanup) { cleanup(); cleanup = null; }
  closeSheet(0, true);
  document.title = `${capitalize(name)} · Électron libre`;
  current = name;
  if (unlinked) return askKey();
  view.className = name === 'bornes' ? 'full' : '';
  window.scrollTo(0, 0);
  updateBand();
  if (!home && name !== 'voiture') firstHome().catch(() => {});  // le bandeau de charge en a besoin partout
  routes[name](parts.slice(1));
}
window.addEventListener('hashchange', route);
// Un écran ou une liste qui n'a pas pu se remplir dit pourquoi et propose de recommencer. Si c'est le serveur qui ne répondait
// pas (`net`), ça repart aussi tout seul dès qu'il est revenu (refreshHome). Ce qui est tapé dans Trajets ou Bornes y reste.
const retryBtn = e => `<button class="btn small" data-retry="${unreachable(e) ? 'net' : ''}">Réessayer</button>`;
const failed = e => e.status === 401 ? '' : `<div class="empty"><p>${esc(capitalize(e.message))}</p>${retryBtn(e)}</div>`;
function retry() {
  // une reprise à la fois : le serveur est peut-être lent, pas absent, et chaque demande de plus jette la réponse d'avant
  view.querySelectorAll('[data-retry]').forEach(b => { b.dataset.retry = ''; b.classList.add('busy'); });
  if (current === 'trajets') fillTrips();
  else if (current === 'bornes' && document.getElementById('drw')) document.dispatchEvent(new Event('favchange'));
  else route();
}
document.addEventListener('click', e => { if (e.target.closest('[data-retry]')) retry(); });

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
  if (h.prices) localStorage.setItem('prices', JSON.stringify(h.prices));
  applyPaint(home.prefs?.paint);
  CAL_ID = home.calendar_id || null;
  updateBand();
  return home;
}
// à l'ouverture sur un autre onglet que Voiture : l'onglet et le bandeau attendent la même réponse
let homeSoon = null;
const firstHome = () => homeSoon ??= loadHome().finally(() => { homeSoon = null; });
// après un changement (limite, rappel, préférences) : redessine ce qui montre la voiture, sans toucher aux autres onglets
function rerender() {
  updateBand();
  if (current === 'voiture') { renderCar(); loadBrief(); loadWeather(); }
}
// L'état est relu chaque minute tant que la page est visible (un appel local, sans réseau extérieur), et dès qu'elle
// revient au premier plan (appli posée sur l'écran d'accueil rouverte le lendemain). Rien n'a changé : seul l'âge du
// relevé avance ; sinon l'onglet Voiture est redessiné (pas pendant qu'une feuille est ouverte).
const homeSig = h => JSON.stringify(h, (k, v) => ['age_min', 'gps_age_min', 'checked_min', '_at'].includes(k) ? undefined : v);
let refreshing = false, carStale = false, dayShown = ymd(new Date());
const waiting = () => view.querySelector('[data-retry=net]');
async function refreshHome() {
  if (document.hidden || refreshing || unlinked || !(home || waiting())) return;
  refreshing = true;
  const sig = home && homeSig(home), wasOff = offlineSince != null;
  try { await loadHome(); }
  catch (e) {
    if (home && current === 'voiture' && sheet.hidden && offlineSince != null) { if (wasOff) ageTick(); else renderCar(); }
    return;
  } finally { refreshing = false; }
  if (waiting()) { if (sheet.hidden) retry(); return; }   // le serveur est revenu : ce qui manquait se remplit
  const newDay = dayShown !== ymd(new Date());   // resté ouvert la nuit : « demain » n'est plus demain
  if (newDay && sheet.hidden) { dayShown = ymd(new Date()); if (current === 'trajets') fillTrips(); }
  if (current !== 'voiture') return;
  carStale ||= newDay || wasOff || homeSig(home) !== sig;
  if (carStale && sheet.hidden) { carStale = false; renderCar(); loadBrief(); loadWeather(); }
  else ageTick();
}
setInterval(refreshHome, 60000);
setInterval(() => { if (waiting()) refreshHome(); }, 10000);   // écran vide faute de serveur : il réessaie plus souvent
addEventListener('online', refreshHome);
document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshHome(); });

// ---------------------------------------------------------------- est-ce que ça charge vraiment ? (22/12/2026)
// Le serveur tranche (`car.speed`) : branchée sans courant, vitesse du moment, et si elle est normale pour cette borne.
// `phase` : la même réponse partout, comme sur l'iPhone. Le bleu et l'éclair seulement si la voiture dit qu'elle charge et
// que la nouvelle est récente ; `silent` : elle chargeait, mais ne donne plus de nouvelles.
const phase = c => {
  if (!c?.plugged && !c?.charging && c?.charge_status !== 'silent') return null;
  const s = c.charge_status;
  if (s === 'waiting') return c.speed?.tone === 'wait' ? 'waiting' : 'stopped';
  if (s === 'error') return 'stopped';
  return s || (c.charging ? 'charging' : 'plugged');
};
const stuck = c => phase(c) === 'stopped';
const PHASE = {
  plugged: { t: 'Branchée', i: 'plugFill' }, waiting: { t: 'Branchée, attend le courant', i: 'plugFill' },
  charging: { t: 'En charge', i: 'boltFill' }, stopped: { t: 'Branchée, mais elle ne charge pas', i: 'boltOff' },
  planned: { t: 'Charge programmée', i: 'clockFill' }, ended: { t: 'Charge terminée', i: 'checkFill' },
  silent: { t: 'Sans nouvelle de la voiture', i: 'doubt' },
};
const phaseIcon = c => I[PHASE[phase(c)]?.i || 'plugFill'];
const seenAt = c => c?.speed?.seen ? hm(c.speed.seen) : null;
const speedNum = c => {
  const v = c?.speed;
  if (stuck(c)) return '0';
  if (phase(c) === 'silent') return '?';   // on n'en sait rien : ni 0, ni la dernière vitesse
  if (v?.kw != null) return fr(v.kw, v.kw < 10 ? 1 : 0);
  if (v?.max_kw != null) return `< ${fr(v.max_kw, 1)}`;
  return c?.charging ? (c.power_kw ? fr(c.power_kw, c.power_kw < 10 ? 1 : 0) : '…') : '0';
};
const speedText = c => { const n = speedNum(c); return n === '…' ? '' : `${n}\u00a0kW`; };
const speedNote = c => stuck(c) ? 'Aucun courant ne passe : change de prise ou de borne.'
  : phase(c) === 'silent' ? `Plus de nouvelles depuis ${seenAt(c) || 'un moment'} : vérifie qu'elle charge encore.`
  : c?.speed?.label ? `${capitalize(c.speed.label.replace(/^[\d,]+\s?kW, /, ''))}.` : '';   // le nombre est déjà écrit en grand juste au-dessus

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
  const a = s.advice || {}, soc = c?.soc ?? s.last_soc;
  const ph = phase(c);
  const line = stuck(c) ? `Aucun courant${s.station_name ? `, ${s.station_name}` : ''}`
    : ph === 'silent' ? `Sans nouvelle depuis ${seenAt(c) || 'un moment'}`
    : ['waiting', 'planned', 'ended'].includes(ph) ? PHASE[ph].t : c?.charging
    ? `${a.eta_target ? `${a.target_soc} % vers ${hm(a.eta_target)}` : 'En charge'}${s.station_name ? `, ${s.station_name}` : ''}`
    : a.unplug_by ? `Débranche avant ${hm(a.unplug_by)}` : `Branchée${s.station_name ? ` sur ${s.station_name}` : ''}, ne charge pas`;
  acc.className = `acc ${ph === 'charging' ? 'on' : `idle ${ph}`}`;
  acc.setAttribute('aria-label', `Batterie à ${fr(soc)} %. ${line}. Voir le détail`);
  acc.innerHTML = `<i class="acc-ico">${phaseIcon(c)}</i>
    <span class="acc-main"><b>${fr(soc)} %</b><small>${esc(line)}</small></span>
    <span class="acc-kw">${(c?.charging || stuck(c)) && speedText(c) ? `${speedNum(c)}<small>kW</small>` : ''}</span>
    <span class="acc-bar" aria-hidden="true"><i style="transform:scaleX(${(soc ?? 0) / 100})"></i></span>`;
}

function liveSheet() {
  const s = home?.session; if (!s) return;
  openSheet(`<h2 id="sheetTitle">${stuck(home.car) ? 'Elle ne charge pas' : phase(home.car) === 'charging' ? 'Charge en cours' : PHASE[phase(home.car) || 'plugged'].t}</h2>${liveBlock(s, home.car)}`, b => {
    b.querySelectorAll('[data-remind]').forEach(x => x.onclick = remindSheet);
    b.querySelectorAll('[data-limit]').forEach(x => x.onclick = chargeSheet);
    loadCurve();
  });
}

// ---------------------------------------------------------------- onglet Voiture
const carName = n => (n || 'Ma voiture').replace(/^Renault\s+(?!\d)/i, '').replace(/\s+\d+\s*kWh$/i, '').replace(/E-Tech/g, 'E\u2011Tech');   // « E-Tech » ne se coupe pas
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
      ? 'Vérifie qu\'il tourne et que cet appareil le joint (Tailscale est-il actif ?). Dès qu\'il répond, la voiture revient ici.' : esc(capitalize(e.message))}</p>
      <div style="margin-top:16px">${retryBtn(e)}</div></div>`;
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
  if (stuck(c)) return ['Branchée, mais elle ne charge pas', 'bad'];
  if (phase(c) === 'silent') return [`Sans nouvelle depuis ${seenAt(c) || 'un moment'}`, 'warn'];
  if (['waiting', 'planned', 'ended'].includes(phase(c))) return [PHASE[phase(c)].t, ''];
  if (c.charging) return [`En charge${speedText(c) ? `, ${speedText(c)}` : ''}${adv.eta_target ? `, ${adv.target_soc} % vers ${hm(adv.eta_target)}` : ''}`, 'ok'];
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
    if (age >= 60 && age - k >= 30 && ago(age) !== ago(k)) return `, vue par Renault ${ago(age)}, vérifié ${ago(k)}`;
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
    (stuck(c) ? `Branchée${s?.station_name ? ` sur ${s.station_name}` : ''}, mais elle ne charge pas` : c.plugged && s?.station_name && s.id_station !== 'maison' ? `${c.charging ? 'En charge' : 'Branchée'} sur ${s.station_name}`
      : `${c.plugged ? (c.charging ? 'En charge' : 'Branchée') : 'Garée'} ${c.place || ''}`.trim())
      + (c.away && c.home_km ? `, à ${fr(c.home_km)}\u00a0km` : ''),
  ].filter(Boolean).join(', ');
  const photo = h.prefs?.visual !== 'dessin' && (h.vehicle?.views || []).includes('droite');
  const limit = h.limit || s?.advice?.target_soc || null;
  const [st, stCls] = stateLine(c, s);
  const soc = c?.soc;
  const hv = climOn(c) ? climateKind(c) : '';
  const lvl = soc == null ? '' : soc < 20 ? 'crit' : '';  // sous 20 % : rouge, comme l'iPhone (plus d'étape orange)
  const focused = view.contains(document.activeElement) ? document.activeElement.id : '';   // redessiné, l'écran garde le focus où il était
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
  <div class="stage ${flowing(c) ? 'charging' : lvl ? 'low' : ''} ${intro ? 'intro' : ''}">
    <div class="carbox ${photo ? 'photo' : ''}">
      ${photo ? `<div class="pic-wrap ${c?.plugged ? 'plugged' : ''} ${flowing(c) ? 'charging' : ''}"><img class="pic" src="${imgUrl('droite')}" alt="Ta voiture"><img class="pic refl" src="${imgUrl('droite')}" alt="">${flowing(c) ? carLight() : ''}<i class="port"></i></div>`
        : `<div class="draw">${carSvg(`${c?.plugged ? 'plugged' : ''} ${flowing(c) ? 'charging' : ''} ${hv ? 'hvac-' + hv : ''}`)}${flowing(c) ? carLight(CAR_MASK) : ''}</div>`}
      ${s && phase(c) ? `<span class="kwpill glass ${phase(c)}">${phaseIcon(c)}${['charging', 'stopped'].includes(phase(c)) ? speedText(c) || 'En charge' : { waiting: 'Branchée', plugged: 'Branchée', planned: 'Programmée', ended: 'Terminée', silent: 'Sans nouvelle' }[phase(c)]}</span>` : ''}
    </div>
    <div class="readout">
      <div class="soc"><span id="socN">${soc != null ? (intro ? 0 : Math.round(soc)) : '?'}</span><sup>%</sup></div>
      <div class="range"><b>${c?.range_km != null ? fr(c.range_km) : '?'}<small>km</small></b><span>autonomie annoncée</span></div>
    </div>
    <div class="gauge ${flowing(c) ? 'charging' : lvl}" role="meter" aria-label="Batterie" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${soc ?? 0}">
      <div class="track"></div><div class="fill" style="transform:scaleX(${intro ? 0 : (soc ?? 0) / 100})"></div>
      ${limit && limit < 100 ? `<div class="limit" style="left:${limit}%"></div>` : ''}
    </div>
    ${s ? '' : `<p class="status ${stCls}"><span class="led"></span>${esc(st)}</p>`}
  </div>
  ${s ? chargeCard(s, c) : briefHtml}
  <div class="controls">
    ${ctl('cClimat', I.fan, 'Clim', climDetail(h, c), hv, !h.can.hvac)}
    ${ctl('cCharge', I.bolt, 'Charge', limit ? `limite ${limit}\u00a0%` : '', flowing(c) ? 'on' : '')}
    ${ctl('cFind', I.pin, 'Retrouver', c?.gps_age_min != null ? `vue ${ago(c.gps_age_min)}` : '', '', !(c?.lat || h.can.horn))}
  </div>
  ${carRows(h)}`;
  placeLight();
  lightCar(view);
  document.getElementById('refresh').onclick = refreshCar;
  document.getElementById('nm').onclick = () => cars.length > 1 ? switchSheet() : carSheet();
  document.getElementById('cClimat').onclick = climateSheet;
  document.getElementById('cCharge').onclick = chargeSheet;
  document.getElementById('cFind').onclick = () => findSheet(c, h.can.horn);
  view.querySelector('[data-row=fiche]')?.addEventListener('click', carSheet);
  document.getElementById('live')?.addEventListener('click', liveSheet);
  if (focused) document.getElementById(focused)?.focus({ preventScroll: true });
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

// La voiture se remplit de lumière jusqu'à son %, à l'aplomb de la jauge, et une onde la parcourt : seulement quand le
// courant passe vraiment (22/12/2026, « très visuel, on sait que ça charge »). Même effet que l'appli iPhone.
const flowing = c => phase(c) === 'charging';
const CAR_MASK = `url("data:image/svg+xml,${encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 214"><path d="M38 128L30 126C24 124 22 118 22 110L22 92C22 84 24 78 28 72L46 46C50 40 56 36 64 34C90 29 140 26 196 26L232 27C244 28 252 31 260 37L298 64C322 68 346 74 362 80C372 85 378 92 379 102L380 116C380 124 376 128 368 129Z"/><circle cx="92" cy="119" r="31"/><circle cx="308" cy="119" r="31"/></svg>')}")`;
const carLight = mask => `<span class="lit ${mask ? '' : 'wait'}" aria-hidden="true" ${mask ? `style="${esc(`--art:${mask}`)}"` : ''}><i class="tint"></i><i class="glow"></i><i class="wave"></i><i class="edge"></i></span>`;
function placeLight() {
  const l = view.querySelector('.lit'), g = view.querySelector('.gauge');
  if (!l || !g) return;
  const a = l.closest('.carbox').getBoundingClientRect(), b = g.getBoundingClientRect(), soc = Math.max(0, Math.min(100, home?.car?.soc ?? 0));
  if (a.width) l.style.setProperty('--lv', `${Math.max(0, Math.min(a.width, b.left - a.left + b.width * soc / 100)).toFixed(1)}px`);
}
addEventListener('resize', placeLight);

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
const KIND_TXT = { rapide: 'rapide', '24 kW': 'rapide 24 kW', lente: 'lente', 'avortée': 'interrompue' };
function chargeRow(c) {
  const cost = c.paid_eur != null ? euros(c.paid_eur) : c.est_eur != null ? `≈ ${euros(c.est_eur)}` : `${fr(c.kwh, 1)} kWh`;
  const sub = c.paid_eur != null ? 'payés' : c.est_eur != null ? `${fr(c.kwh, 1)} kWh` : '';
  const where = capitalize(c.station_name) || `Borne inconnue, ${KIND_TXT[c.kind] || c.kind}`;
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
      <dt>Coût estimé</dt><dd>${c.est_eur != null ? `${eurosBoth(c.est_eur)}, ${c.est_source === 'réseau' ? 'prix habituel du réseau' : c.est_source === 'qualicharge' ? 'prix publié' : 'tarif de la borne'}` : 'borne inconnue'}</dd>
      ${c.paid_eur != null ? `<dt>Payé</dt><dd>${eurosBoth(c.paid_eur)}</dd>` : ''}
    </dl>
    ${c.note ? `<p class="note">${esc(c.note)}</p>` : ''}
    <label class="label">C'était où ?</label>
    <div class="chips" id="where">${opts.map(o => `<button class="chip ${o.id === c.id_station ? 'on' : ''}" data-id="${esc(o.id)}">${esc(o.name)}</button>`).join('')}${c.id_station ? '<button class="chip" data-id="">Je ne sais pas</button>' : ''}</div>
    <p class="note">Tes bornes favorites. Une autre borne : mets-la en favorite depuis sa fiche.</p>
    <label class="label" for="paid">Prix payé${ttcTag()} (€), d'après ta facture</label>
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
  cars: '<svg viewBox="0 0 24 24"><path d="M6 8.5 7.3 6A1.8 1.8 0 0 1 9 5h6a1.8 1.8 0 0 1 1.7 1L18 8.5M3.5 17v-3l1.9-3.6A2 2 0 0 1 7.2 9.3h9.6a2 2 0 0 1 1.8 1.1l1.9 3.6v3M3.5 17h17M3.5 17v2H6v-2M18 17v2h2.5v-2M7.5 13.8h9"/></svg>',
  percent: '<svg viewBox="0 0 24 24"><path d="M18 6 6 18"/><circle cx="7.5" cy="7.5" r="2.5"/><circle cx="16.5" cy="16.5" r="2.5"/></svg>',
  euro: '<svg viewBox="0 0 24 24"><path d="M17.5 6.8A6.3 6.3 0 1 0 17.5 17.2M4.5 10.5h9M4.5 13.5h9"/></svg>',
  pin: '<svg viewBox="0 0 24 24"><path d="M12 21s7-6.1 7-11.5A7 7 0 0 0 5 9.5C5 14.9 12 21 12 21Z"/><circle cx="12" cy="9.5" r="2.5"/></svg>',
  batterie: '<svg viewBox="0 0 24 24"><rect x="3" y="7.5" width="16" height="9" rx="2.2"/><path d="M21.5 10.5v3M6.5 10.5v3M9.5 10.5v3"/></svg>',
  charge: '<svg viewBox="0 0 24 24"><path d="M13 3 5 14h6l-1 7 8-11h-6l1-7Z"/></svg>',
  voiture: '<svg viewBox="0 0 24 24"><path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15L6 16ZM10 20.5a2.2 2.2 0 0 0 4 0"/></svg>',
  park: '<svg viewBox="0 0 24 24"><path d="M9 18V6h4.5a3.5 3.5 0 0 1 0 7H9"/></svg>',
  cal: '<svg viewBox="0 0 24 24"><rect x="4" y="5.5" width="16" height="14" rx="2.5"/><path d="M4 10h16M8.5 3.5v4M15.5 3.5v4"/></svg>',
  book: '<svg viewBox="0 0 24 24"><path d="M5 5.5A1.5 1.5 0 0 1 6.5 4H19v13H6.5A1.5 1.5 0 0 0 5 18.5v-13ZM5 18.5A1.5 1.5 0 0 0 6.5 20H19v-3M9 8h6"/></svg>',
  phone: '<svg viewBox="0 0 24 24"><rect x="7" y="3" width="10" height="18" rx="2.5"/><path d="M10.5 18h3"/></svg>',
  browser: '<svg viewBox="0 0 24 24"><rect x="4.5" y="5" width="15" height="10.5" rx="1.8"/><path d="M2.5 18.5h19"/></svg>',
  watch: '<svg viewBox="0 0 24 24"><rect x="7" y="6.5" width="10" height="11" rx="3"/><path d="M9.2 6.5 9.8 3h4.4l.6 3.5M9.2 17.5l.6 3.5h4.4l.6-3.5"/></svg>',
  ai: '<svg viewBox="0 0 24 24"><path d="M11 4.5l1.9 5.1 5.1 1.9-5.1 1.9L11 18.5l-1.9-5.1L4 11.5l5.1-1.9zM18.5 15.5v4M16.5 17.5h4"/></svg>',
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
  box.querySelectorAll('[data-k]').forEach(x => flip(x, on => api('/api/notifications', { method: 'POST', body: { [x.dataset.k]: on } }), on => on ? 'Activée' : 'Coupée'));
}
function parkingSummary(pk) {
  if (!pk?.end) return 'Date de fin de l\'abonnement pas notée';
  if (pk.days_left == null) return 'Abonnement résident';
  return pk.days_left < 0 ? `Abonnement terminé depuis ${fr(-pk.days_left)} j` : `Fin de l'abonnement dans ${fr(pk.days_left)} j`;
}
const tariffText = f => !f ? 'tarif enregistré' : [f.eur_kwh != null ? `${euros(f.eur_kwh)}/kWh` : '', f.eur_min != null ? `${euros(f.eur_min)}/min${f.time_from && f.time_to ? ` de ${f.time_from} à ${f.time_to}` : ''}` : '',
  f.idle_eur_min != null ? `occupation ${euros(f.idle_eur_min)}/min` : ''].filter(Boolean).join(', ');

async function viewMore(sub = []) {
  if (sub[0]) return morePage(sub[0]);
  view.innerHTML = `<div class="top"><div class="toprow"><h1>Plus</h1>${carChip()}</div></div><div id="more"><div class="list" style="margin-top:22px">${skel(5)}</div></div>`;
  const box = document.getElementById('more');
  let err = null;
  const [list, pk, known, tariffs, devs, st] = await Promise.all(
    ['/api/notifications', '/api/parking', '/api/places', '/api/my-tariffs', '/api/v1/devices', '/api/v1/settings'].map(p => api(p).catch(e => { err ??= e; return null; })));
  if (!home) await firstHome().catch(() => null);
  if (!box.isConnected) return;  // on est passé ailleurs entre-temps
  if (!list) { box.innerHTML = failed(err); return; }
  const places = known?.filter(notGone);
  const byKind = Object.fromEntries(list.map(n => [n.kind, n]));
  const v = home?.vehicle || {};
  const carSub = [home?.prefs?.nickname || carName(home?.profile?.name), v.plate ? fmtPlate(v.plate) : ''].filter(Boolean).join(', ');
  const nT = tariffs?.length || 0;
  box.innerHTML = `
    <section class="block" style="margin-top:22px"><div class="list">
      <button class="row nav" id="mCar">${tile('car', 'veh')}<div class="main"><div class="t">Ma voiture</div><div class="s">${esc(carSub || 'Fiche, teinte, petit nom')}</div></div>${I.chev}</button>
      <a class="row nav" href="#/plus/voitures">${tile('cars', 'veh')}<div class="main"><div class="t">Voitures suivies</div><div class="s">${cars.length > 1 ? esc(cars.map(c => c.name).join(', ')) : 'Une seule ; en ajouter une autre'}</div></div>${I.chev}</a>
      <a class="row nav" href="#/plus/tarifs">${tile('euro')}<div class="main"><div class="t">Mes tarifs</div><div class="s">${nT ? `${nT} borne${nT > 1 ? 's' : ''}` : 'Relevés sur les bornes, prioritaires'}</div></div>${I.chev}</a>
      ${st?.prices ? `<label class="row toggle">${tile('percent')}<div class="main"><div class="t">Prix hors taxe</div><div class="s">Pour une société qui récupère la TVA. Ce que tu saisis reste TTC.</div></div><input type="checkbox" id="mHT" ${st.prices.ht ? 'checked' : ''}></label>` : ''}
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
      <a class="row nav" href="#/plus/sources">${tile('book')}<div class="main"><div class="t">Sources et licences</div><div class="s">D'où viennent les bornes, les prix, la météo et la carte</div></div>${I.chev}</a>
    </div></section>
    ${notifOff() ? '' : '<p class="note">Les rappels que tu demandes toi-même (« rappelle-moi de débrancher ») partent toujours.</p>'}`;
  // proposé seulement une fois l'appli de l'iPhone reliée et à jour : c'est elle qui l'allume (22/12/2026)
  const links = box.querySelector('#mLinks'), ht = box.querySelector('#mHT');
  if (links) flip(links, on => api('/api/v1/settings', { method: 'POST', body: { app_links: on } }), on => on ? 'Dans l\'appli' : 'Dans le navigateur');
  if (ht) flip(ht, async on => {
    await api('/api/v1/settings', { method: 'POST', body: { prices_ht: on } });
    await loadHome().catch(() => null);   // les raisons déjà écrites changent aussi
  }, on => on ? 'Prix hors taxe' : 'Prix TTC');
  box.querySelector('#mCar').onclick = async () => { if (!home) await loadHome().catch(() => null); if (home) carSheet(); };
}

async function morePage(page) {
  const grp = NOTIF_GROUPS.find(g => page === 'notif-' + g[0]);
  if (grp) {
    view.innerHTML = subTop(grp[1], 'Ce que tu veux recevoir, et quand. Tout le reste se tait.') + `<div id="pg"><div class="list" style="margin-top:22px">${skel(3)}</div></div>`;
    const box = document.getElementById('pg');
    const list = await api('/api/notifications').catch(e => ({ error: e }));
    if (list.error) { box.innerHTML = failed(list.error); return; }
    const byKind = Object.fromEntries(list.map(n => [n.kind, n]));
    if (!home) await firstHome().catch(() => null);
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
  if (page === 'voitures') return carsPage();
  if (page === 'sources') return sourcesPage();
  history.replaceState(null, '', '#/plus'); viewMore();
}

// ---- les appareils reliés : un QR code à usage unique remplace la clé à coller (8/12/2026)
// pictogramme d'après le nom : le navigateur (« Chrome sur Mac »), la voiture, la montre, sinon un téléphone
const devKind = d => d.role === 'assistant' ? 'ai' : d.role === 'owner' || / sur |navigateur|chrome|safari|firefox|edge/i.test(d.name) ? 'browser'
  : /voiture|automotive/i.test(d.name) ? 'car' : /watch|montre/i.test(d.name) ? 'watch' : 'phone';
function onDay(ts) {  // « aujourd'hui à 17:26 », « hier à 9:05 », « le 1er décembre à 20:14 »
  const x = new Date(ts), now = new Date(), y = new Date(now); y.setDate(now.getDate() - 1);
  const n = x.getDate();
  const day = x.toDateString() === now.toDateString() ? 'aujourd\'hui' : x.toDateString() === y.toDateString() ? 'hier'
    : `le ${n === 1 ? '1er' : n} ${x.toLocaleDateString('fr-FR', { month: 'long' })}${x.getFullYear() !== now.getFullYear() ? ` ${x.getFullYear()}` : ''}`;
  return `${day} à ${hm(x)}`;
}
function devLine(d) {
  const parts = [`${d.role === 'owner' ? 'navigateur principal, relié' : d.role === 'assistant' ? 'IA qui lit et note, reliée' : 'relié'} ${onDay(d.created_ts)}`];
  if (!d.current && d.last_seen_ts && new Date(d.last_seen_ts) - new Date(d.created_ts) > 120e3)
    parts.push(`${d.role === 'assistant' ? 'utilisée' : 'utilisé'} ${ago(Math.round((Date.now() - new Date(d.last_seen_ts)) / 60e3))}`);
  const s = parts.join(', ');
  return s[0].toUpperCase() + s.slice(1);
}

// Relier et retirer (appareils, voitures) : réservé au navigateur principal ou à la clé principale. Sur la machine du serveur, sans
// clé, l'appli marche mais ne relie rien : elle le dit d'avance (revue du 23/12/2026).
const inCharge = devs => { const me = devs.find(d => d.current); return me ? me.role === 'owner' : !!TOKEN; };
const notInCharge = what => TOKEN ? `Ce navigateur n'est pas le navigateur principal : lui seul ${what}.`
  : `Cette page est ouverte sans clé, sur la machine du serveur. Seul le navigateur principal ${what}.`;

// L'adresse du QR code doit être joignable par l'autre appareil : l'iPhone refuse le http hors de lui-même et des
// adresses Tailscale (ios/Shared/Server.swift), et « localhost » ne mène qu'à l'appareil qui l'ouvre.
function pairWarning(webUrl, web, ai = false) {
  let u;
  try { u = new URL(webUrl); } catch (e) { return null; }
  const h = u.hostname.toLowerCase();
  if (['localhost', '127.0.0.1', '[::1]'].includes(h) || h.endsWith('.localhost'))
    return ai ? 'Cette adresse ne marche que si ton IA tourne sur cette machine. Sinon, ouvre cette page par l\'adresse que son ordinateur peut joindre.'
      : `Cette adresse ne marche que sur cette machine. Ouvre cette page par l'adresse que ${web ? 'l\'autre appareil' : 'l\'iPhone'} peut joindre.`;
  const ts = /^100\.(\d+)\.\d+\.\d+$/.exec(h);
  if (!web && u.protocol === 'http:' && !(ts && +ts[1] >= 64 && +ts[1] <= 127))
    return 'L\'iPhone refusera cette adresse (pas de https). Ouvre cette page par l\'adresse https de ton serveur (tailscale serve).';
  return null;
}

async function devicesPage() {
  view.innerHTML = subTop('Appareils', 'Chaque appareil a sa propre clé, donnée une seule fois par un QR code, un lien ou une commande, jamais tapée.')
    + '<div id="pg"><div class="list" style="margin-top:22px">' + skel(2) + '</div></div>';
  let timer = null;
  const box = document.getElementById('pg');
  const draw = (devs, fresh = null) => {
    if (!document.getElementById('pg')) return;
    clearInterval(timer);
    const owners = devs.filter(d => d.role === 'owner').length, mine = inCharge(devs);
    const rows = devs.map(d => `<div class="row dev${d.id === fresh ? ' just' : ''}">${tile(devKind(d), 'dev-ic')}<div class="main">
      <div class="t-line"><span class="t">${esc(d.name)}</span>${d.current ? '<span class="here">Cet appareil</span>' : ''}</div>
      <div class="s">${esc(devLine(d))}</div></div>
      ${!mine || (d.role === 'owner' && owners < 2) ? '' : `<button class="btn small" data-rm="${d.id}" data-me="${d.current ? 1 : ''}">Retirer</button>`}</div>`).join('');
    box.innerHTML = `<div class="list" style="margin-top:22px">${rows || '<p class="empty">Aucun appareil relié pour l\'instant.</p>'}</div>
      ${mine ? '' : `<p class="note">${notInCharge('relie ou retire un appareil')} Ouvre-y l'appli : Plus, Appareils.</p>`}
      <div id="qr"></div>
      <div id="adds" ${mine ? '' : 'hidden'}><button class="btn go wide" id="addDev" style="margin-top:18px">Relier un iPhone</button>
      <button class="btn wide" id="addWeb" style="margin-top:10px">Relier un navigateur</button>
      <button class="btn wide" id="addAi" style="margin-top:10px">Relier une IA</button></div>
      ${mine ? '<p class="note">Seul le navigateur principal relie ou retire un appareil. Retirer un appareil coupe sa clé tout de suite : téléphone perdu, prêté ou changé.</p>' : ''}`;
    box.querySelectorAll('[data-rm]').forEach(b => b.onclick = run(async () => {
      if (!confirm(b.dataset.me ? 'Retirer ce navigateur ? Il faudra le relier à nouveau.' : 'Retirer cet appareil ? Sa clé ne marchera plus.')) return;
      draw(await api(`/api/v1/devices/${b.dataset.rm}`, { method: 'DELETE' })); toast('Appareil retiré');
    }));
    const close = () => { clearInterval(timer); box.querySelector('#qr').innerHTML = ''; box.querySelector('#adds').hidden = false; };
    // `owner` : le lien relie un navigateur principal de plus (il pourra relier et retirer des appareils), décidé le
    // 16/12/2026 pour ne plus dépendre d'un seul navigateur ; `origin` : l'adresse par laquelle ce navigateur voit le
    // serveur, que le serveur peut reprendre dans le QR code quand api.public_url est vide
    // `ai` (23/12/2026) : pas de QR code, une commande à lancer sur l'ordinateur où tourne l'IA (chargeplan/mcp_server.py)
    const show = (web, owner = false, ai = false) => run(async () => {
      const p = await api('/api/v1/pairing', { method: 'POST', body: { origin: location.origin, owner: !!(web && owner), assistant: ai } });
      const cmd = `chargeplan mcp --relier "${p.url}"`;
      // `warning` du serveur : ce que l'iPhone fera de l'adresse ; pour un navigateur, seul « localhost » pose problème
      const warn = web || ai ? pairWarning(ai ? new URLSearchParams(p.url.split('?')[1]).get('s') : p.web_url, true, ai) : p.warning || pairWarning(p.web_url, false);
      const known = new Set(devs.map(d => d.id)), until = new Date(p.expires);
      const total = Math.max(1, (until - Date.now()) / 1000);
      const steps = ai
        ? ['Sur l\'ordinateur où tourne ton IA, installe le programme <code>chargeplan</code> si ce n\'est pas fait : le README du projet dit comment.',
          'Copie la commande ci-dessus et lance-la dans le terminal de cet ordinateur.',
          'Elle affiche la dernière ligne à donner à ton IA.']
        : web
        ? ['Vise ce code avec l\'appareil photo de l\'autre appareil, ou copie le lien et ouvre-le dans l\'autre navigateur.',
          'Électron libre s\'y ouvre, déjà relié : rien à taper.']
        : ['Ouvre l\'appareil photo de l\'iPhone et vise ce code.',
          'Touche « Ouvrir dans Électron libre ».',
          'Confirme avec « Relier cet iPhone ».'];
      const q = box.querySelector('#qr');
      q.innerHTML = `<section class="pair" aria-labelledby="pairT">
        <div class="pair-head"><h2 id="pairT">${ai ? 'Relier une IA' : web ? 'Relier un navigateur' : 'Relier un iPhone'}</h2>
          <button class="btn small ghost" id="pairX">Annuler</button></div>
        ${web ? `<div class="list"><label class="row toggle"><div class="main"><div class="t">Navigateur principal</div>
          <div class="s">Peut relier et retirer des appareils</div></div><input type="checkbox" id="pairOwner" ${owner ? 'checked' : ''}></label></div>` : ''}
        ${ai ? `<p class="pair-alt">Une IA qui parle MCP, comme Claude, pourra lire la batterie, les trajets, les bornes et les coûts, et noter un trajet, un tarif ou un prix payé. Elle ne commande jamais la voiture. Ce qu'elle lit part chez le fournisseur de cette IA.</p>
        <pre class="pair-cmd" id="pairQr"><code>${esc(cmd)}</code></pre>` : `<div class="pair-qr" id="pairQr">${web ? p.web_svg : p.svg}</div>`}
        <div class="pair-time" aria-hidden="true"><i id="pairBar"></i></div>
        <p class="pair-left" id="pairLeft" aria-live="polite"></p>
        ${warn ? `<div class="list" style="margin-top:12px">${noticeRow('bad', ...splitMsg(warn))}</div>` : ''}
        <ol class="steps">${steps.map(s => `<li><span>${s}</span></li>`).join('')}</ol>
        ${web ? `<input class="field link-out" id="pairLink" readonly value="${esc(p.web_url)}" aria-label="Le lien à ouvrir dans l'autre navigateur">` : ''}
        ${web || ai ? `<button class="btn wide" id="copyLink">${ai ? 'Copier la commande' : 'Copier le lien'}</button>` : ''}
        ${!web && !ai && /iPhone|iPad/.test(navigator.userAgent) ? `<a class="btn wide" id="pairOpen" href="${esc(p.url)}">Relier cet iPhone</a>` : ''}
        ${ai ? '' : `<p class="pair-alt">${web ? (owner ? 'Ce navigateur aura sa propre clé et pourra relier et retirer des appareils, comme celui-ci. Retirable ici.'
            : 'Ce navigateur aura sa propre clé, retirable ici.') + ` Appli posée sur l'écran d'accueil d'un iPhone : copie le lien, ouvre l'appli, colle-le.`
          : 'L\'appli est déjà ouverte ? Plus, Serveur et clé, « Scanner le QR code du serveur ».'}</p>`}
      </section>`;
      q.querySelector('#pairX').onclick = close;
      q.querySelector('#pairOwner')?.addEventListener('change', e => show(true, e.target.checked)());  // un autre code, de l'autre rôle
      q.querySelector('#copyLink')?.addEventListener('click', () => ai ? copyText(cmd, q.querySelector('#pairQr code'), 'Commande copiée, valable une seule fois')
        : copyText(p.web_url, q.querySelector('#pairLink'), 'Lien copié, valable une seule fois'));
      q.querySelector('#pairLink')?.addEventListener('focus', e => e.target.select());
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
          document.querySelectorAll('#copyLink, #pairOpen, #pairLink').forEach(x => x.remove());  // un lien mort ne se copie pas
          el.innerHTML = 'Code périmé. <button class="link" id="pairAgain">Nouveau code</button>';
          document.getElementById('pairAgain').onclick = show(web, owner, ai);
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
    box.querySelector('#addAi').onclick = show(false, false, true);
  };
  const devs = await api('/api/v1/devices').catch(e => ({ error: e }));
  if (devs.error) { box.innerHTML = failed(devs.error); return; }
  draw(devs);
}

// les données viennent de bases ouvertes qui demandent à être citées, avec leur date et leur licence (24/12/2026)
async function sourcesPage() {
  view.innerHTML = subTop('Sources et licences', 'Des données ouvertes et des logiciels libres.') + `<div id="pg"><div class="list" style="margin-top:22px">${skel(5)}</div></div>`;
  const box = document.getElementById('pg');
  const r = await api('/api/v1/sources').catch(e => ({ error: e.status === 404 ? new Error('Pour voir cette page, mets ton serveur à jour') : e }));
  if (!box.isConnected) return;
  if (r.error) { box.innerHTML = failed(r.error); return; }
  const link = (u, t, cls = '') => webLink(u) ? `<a ${cls ? `class="${cls}"` : ''} href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(t)}</a>` : esc(t);
  const day = d => new Date(d).toLocaleDateString('fr-FR', { day: 'numeric', month: 'long' }).replace(/^1 /, '1er ');
  box.innerHTML = `<div class="list" style="margin-top:22px">${r.sources.map(s => `<div class="row"><div class="main"><div class="t wrap">${link(s.url, s.name)}</div>
    <div class="s">${esc(s.what)}${s.updated ? `, relevé le ${day(s.updated)}` : ''}</div><div class="s">${link(s.licence_url, s.licence, 'lic')}</div></div></div>`).join('')}</div>`;
}

async function parkingPage() {
  view.innerHTML = subTop('Stationnement', 'Le rappel de fin de l\'abonnement résident.') + `<div id="pg"><div class="list" style="margin-top:22px">${skel(3)}</div></div>`;
  const box = document.getElementById('pg');
  let list, pk;
  try { [list, pk] = await Promise.all([api('/api/notifications'), api('/api/parking')]); } catch (e) { box.innerHTML = failed(e); return; }
  if (!box.isConnected) return;
  const n = list.find(x => x.kind === 'stationnement');
  const st = pk.settings || {};
  const endLocal = pk.end ? pk.end.slice(0, 10) : '';
  const nextEnd = pk.end ? nextMonth(pk.end) : '';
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
        <div class="chips">${[1, 2, 3, 5].map(d => `<button class="chip ${st.lead_days === d ? 'on' : ''}" data-lead="${d}" aria-pressed="${st.lead_days === d}" aria-label="${d} jour${d > 1 ? 's' : ''} avant">${d} j</button>`).join('')}</div></div>
      <div class="row"><div class="main"><div class="t">À quelle heure</div></div><input class="field" type="time" id="pkH" value="${esc(st.hour || '19:00')}" style="width:auto" aria-label="Heure du rappel"></div>
      <label class="row toggle"><div class="main"><div class="t wrap">Tous les jours jusqu'au renouvellement</div><div class="s">Même après la fin, tant que la nouvelle date n'est pas notée.</div></div><input type="checkbox" id="pkD" ${st.daily ? 'checked' : ''}></label>
    </div></section>`;
  wireToggles(box);
  const save = body => api('/api/parking/settings', { method: 'POST', body });
  box.querySelectorAll('[data-lead]').forEach(x => x.onclick = run(async () => {
    await save({ lead_days: +x.dataset.lead }); box.querySelectorAll('[data-lead]').forEach(y => press(y, y === x));
  }, 'Réglage enregistré'));
  const at = box.querySelector('#pkH'); let hour = at.value;
  at.onchange = run(async () => {
    try { if (!at.value) throw new Error('Indique une heure'); await save({ hour: at.value }); hour = at.value; } catch (e) { at.value = hour; throw e; }
  }, 'Réglage enregistré');
  flip(box.querySelector('#pkD'), on => save({ daily: on }), on => on ? 'Tous les jours jusqu\'au renouvellement' : 'Un seul rappel');
  box.querySelector('#pkRenew')?.addEventListener('click', () => { box.querySelector('#pkEnd').value = nextEnd; box.querySelector('#pkEnd').focus(); toast('Vérifie la date de fin, puis Enregistrer'); });
  box.querySelector('#pkPause')?.addEventListener('click', run(async () => { await api('/api/parking/pause', { method: 'POST' }); parkingPage(); }, 'Rappels en pause'));
  box.querySelector('#pkResume')?.addEventListener('click', run(async () => { await api('/api/parking/resume', { method: 'POST' }); parkingPage(); }, 'Rappels relancés'));
  box.querySelector('#pkGo').onclick = run(async () => {
    const v = box.querySelector('#pkEnd').value;
    await api('/api/parking', { method: 'POST', body: { end: v ? v + endTime : '' } });
    parkingPage();
  }, 'Date de fin enregistrée');
}

// ---- plusieurs voitures (23/12/2026) : un premier écran qui les montre toutes, puis une seule à la fois
const carChip = () => `<span class="chip-slot" data-chip>${chipHtml()}</span>`;   // rempli quand les voitures sont connues
const chipHtml = () => cars.length > 1 ? `<button class="chip carchip" data-switch aria-label="Voiture affichée : ${esc(cars.find(c => c.id === CAR)?.name || '')}. Changer de voiture"><span>${esc(cars.find(c => c.id === CAR)?.name || 'Voiture')}</span>${I.down}</button>` : '';
document.addEventListener('click', e => { if (e.target.closest('[data-switch]')) { e.stopPropagation(); switchSheet(); } }, true);

// l'état d'une voiture en une ligne, à partir du résumé que lisent les widgets
function glanceLine(g) {
  const c = g.car, ch = g.charge, p = phase({ ...c, charge_status: ch?.status, speed: { tone: ch?.speed_tone } });
  if (c.soc == null) return [g.health?.text || 'Pas encore de relevé', null];
  if (p === 'charging') return [['En charge', ch?.speed_label, ch?.eta_target && ch?.target_pct ? `${ch.target_pct} % vers ${hm(ch.eta_target)}` : ''].filter(Boolean).join(', '), p];
  if (p) return [PHASE[p].t, p];
  return [`Garée ${c.place || ''}`.trim(), null];
}
function garageCard(x) {
  const g = x.glance, c = g.car, [line, p] = glanceLine(g), soc = c.soc;
  return `<button class="gcar" data-car="${x.id}" style="${paintVars(x.paint)}" aria-label="${esc(`${x.name}, ${soc == null ? 'batterie inconnue' : Math.round(soc) + ' %'}. ${line}`)}">
    <span class="gpic ${x.photo ? 'photo' : ''}">${x.photo ? `<img src="${imgUrl('droite', x.id)}" alt="">` : carSvg('', 'g' + x.id)}</span>
    <span class="ghead"><b>${esc(x.name)}</b><span>${p ? I[PHASE[p].i] : ''}${esc(line)}</span></span>
    <span class="gsoc"><b>${soc == null ? '?' : Math.round(soc)}<sup>%</sup></b><span>${c.range_km != null ? `${fr(c.range_km)}\u00a0km` : ''}</span></span>
    <span class="gauge ${p === 'charging' ? 'charging' : soc != null && soc < 20 ? 'crit' : ''}"><i class="track"></i><i class="fill" style="transform:scaleX(${(soc ?? 0) / 100})"></i></span>
    ${g.brief?.title && soc != null ? `<span class="gbrief">${esc(g.brief.title)}</span>` : ''}</button>`;
}
function drawGarage() {
  view.innerHTML = `<div class="top"><div class="toprow"><h1>Garage</h1></div></div>
    <div class="garage">${cars.length ? cars.map(garageCard).join('') : carsErr ? failed(carsErr) : skel(3)}</div>`;
  view.querySelectorAll('[data-car]').forEach(b => b.onclick = () => useCar(+b.dataset.car));
}
async function viewGarage() {
  drawGarage();
  const tick = async () => { if (!document.hidden) { await loadCars(); if (current === 'garage') drawGarage(); } };
  const t = setInterval(tick, 60e3);
  cleanup = () => clearInterval(t);
  await tick();
  if (current === 'garage' && cars.length === 1) location.hash = '#/voiture';
}
function switchSheet() {
  openSheet(`<h2 id="sheetTitle">Changer de voiture</h2>
    <div class="list" style="margin-top:14px">${cars.map(x => `<button class="row" data-car="${x.id}" ${x.id === CAR ? 'aria-current="true"' : ''}><div class="main"><div class="t">${esc(x.name)}</div><div class="s">${esc(glanceLine(x.glance)[0])}</div></div>
      <div class="end"><b>${x.glance.car.soc == null ? '?' : `${Math.round(x.glance.car.soc)}\u00a0%`}</b></div><span class="tick">${x.id === CAR ? I.check : ''}</span></button>`).join('')}</div>
    <div class="list" style="margin-top:14px"><a class="row nav" href="#/garage"><div class="main"><div class="t">Toutes les voitures</div></div>${I.chev}</a></div>`, b => {
    b.querySelectorAll('[data-car]').forEach(x => x.onclick = async () => { await closeSheet(); useCar(+x.dataset.car, current === 'plus' ? '#/plus' : '#/' + current); });
  });
  loadCars();
}
async function carsPage() {
  view.innerHTML = subTop('Voitures suivies', 'Chacune garde ses trajets, ses recharges, ses rappels et ses réglages. Les bornes, tes tarifs et tes lieux servent à toutes.') + `<div id="pg"><div class="list" style="margin-top:22px">${skel(2)}</div></div>`;
  const pg = document.getElementById('pg');
  const [, devs] = await Promise.all([loadCars(), api('/api/v1/devices').catch(() => null)]);
  if (!pg.isConnected) return;
  if (!cars.length) { pg.innerHTML = failed(carsErr || new Error('Aucune voiture suivie')); return; }
  const mine = !devs || inCharge(devs);
  pg.innerHTML = `<div class="list" style="margin-top:22px">${cars.map(x => `<div class="row"><button class="main" data-car="${x.id}"><div class="t">${esc(x.name)}</div><div class="s">${esc(glanceLine(x.glance)[0])}</div></button>
      ${mine && x.id > 1 ? `<button class="btn small ghost" data-rm="${x.id}" aria-label="Ne plus suivre ${esc(x.name)}">${I.trash}</button>` : ''}</div>`).join('')}</div>
    ${mine ? '<button class="btn wide" style="margin-top:14px" id="more1">Ajouter une voiture</button><div id="found"></div>' : `<p class="note">${notInCharge('ajoute ou retire une voiture')}</p>`}
    <p class="note">La première voiture porte les données communes : elle ne se retire pas.</p>`;
  pg.querySelectorAll('[data-car]').forEach(b => b.onclick = () => useCar(+b.dataset.car));
  pg.querySelectorAll('[data-rm]').forEach(b => b.onclick = () => {
    const x = cars.find(c => c.id === +b.dataset.rm);
    openSheet(`<h2 id="sheetTitle">Ne plus suivre ${esc(x.name)} ?</h2><p class="sub">Plus de relevés, de messages ni de rappels pour elle. Ses données restent sur ton serveur.</p>
      <button class="btn primary wide" id="rmOk" style="margin-top:18px">Ne plus la suivre</button><button class="btn wide ghost" id="rmNo" style="margin-top:6px">Annuler</button>`, s => {
      s.querySelector('#rmNo').onclick = () => closeSheet();
      s.querySelector('#rmOk').onclick = run(async () => { await api('/api/v1/cars/' + x.id, { method: 'DELETE' }); await closeSheet(); if (x.id === CAR) useCar(1, '#/plus/voitures'); else carsPage(); }, 'Voiture retirée');
    });
  });
  if (mine) pg.querySelector('#more1').onclick = run(async () => {
    const f = pg.querySelector('#found');
    f.innerHTML = `<div class="list" style="margin-top:14px">${skel(1)}</div>`;
    const list = await api('/api/v1/cars/available').catch(e => { f.innerHTML = ''; throw e; });
    f.innerHTML = `${list.length ? `<div class="list" style="margin-top:14px">${list.map(x => `<div class="row"><div class="main"><div class="t">${esc(x.model)}</div><div class="s">Numéro de série …${esc(x.vin_end)}</div></div><button class="btn small" data-add="${x.ref}">Ajouter</button></div>`).join('')}</div>`
      : '<p class="note" style="margin-top:14px">Aucune autre voiture sur ton compte My Renault.</p>'}
      <p class="note">Une voiture sur un autre compte Renault ou Dacia s'ajoute sur le serveur, où son conducteur saisit lui-même son mot de passe : ${cmd(`${DC} voitures --ajouter autre-compte`)}</p>`;
    f.querySelectorAll('[data-add]').forEach(b => b.onclick = run(async () => { cars = (await api('/api/v1/cars', { method: 'POST', body: { ref: b.dataset.add } })).cars; carsPage(); }, 'Voiture ajoutée'));
  });
}

const notGone = p => !gone('/api/places/' + encodeURIComponent(p.name));   // supprimé à l'instant, encore rattrapable
async function placesPage() {
  view.innerHTML = subTop('Mes lieux', 'Les endroits où tu vas souvent : un nom suffit ensuite pour un trajet.') + `<div id="pg"><div class="list" style="margin-top:22px">${skel(2)}</div></div>`;
  const pl = document.getElementById('pg');
  const all = await api('/api/places').catch(e => ({ error: e }));
  if (all.error) { pl.innerHTML = failed(all.error); return; }
  const places = all.filter(notGone);
  pl.innerHTML = `<div class="list" style="margin-top:22px">${places.length ? places.map(p => `<div class="row"><div class="main"><div class="t">${esc(p.name)}</div><div class="s">${esc(p.address || '')}</div></div>
      <button class="btn small ghost" data-x="${esc(p.name)}" aria-label="Supprimer ${esc(p.name)}">${I.trash}</button></div>`).join('') : '<div class="empty">Aucun lieu enregistré.</div>'}</div>
    <section class="block"><header><h2>Ajouter un lieu</h2></header>
      <div class="inline"><input class="field" id="pn" placeholder="Nom (Chalet)" aria-label="Nom du lieu"><input class="field" id="pa" placeholder="Adresse" aria-label="Adresse"></div>
      <button class="btn wide" style="margin-top:8px" id="pGo">Enregistrer ce lieu</button></section>`;
  pl.querySelectorAll('[data-x]').forEach(b => b.onclick = () => removeSoon(`${b.dataset.x} supprimé`, '/api/places/' + encodeURIComponent(b.dataset.x), b.closest('.row'),
    done => { if (!done && document.getElementById('pGo')) placesPage(); }));
  pl.querySelector('#pGo').onclick = run(async () => {
    const name = wanted(pl.querySelector('#pn'), 'Indique un nom'), address = wanted(pl.querySelector('#pa'), 'Indique une adresse');
    await api('/api/places', { method: 'POST', body: { name, address } }); placesPage();
  }, 'Lieu enregistré');
}

async function tariffsPage() {
  view.innerHTML = subTop('Mes tarifs', 'Les prix que tu as relevés sur une borne ou dans son appli. Ils passent avant tout le reste.') + `<div id="pg"><div class="list" style="margin-top:22px">${skel(2)}</div></div>`;
  const box = document.getElementById('pg');
  const ts = await api('/api/my-tariffs').catch(e => ({ error: e }));
  if (ts.error) { box.innerHTML = failed(ts.error); return; }
  box.innerHTML = `<div class="list" style="margin-top:22px">${ts.length ? ts.map(t => `<button class="row" data-id="${esc(t.id_station)}"><div class="main"><div class="t">${esc(t.name)}</div><div class="s">${esc(tariffText(t.form))}</div></div>${I.chev}</button>`).join('')
    : '<div class="empty"><b>Aucun tarif relevé.</b>Sur la fiche d\'une borne, « Mon tarif » : recopie ce qu\'elle affiche.</div>'}</div>`;
  box.querySelectorAll('[data-id]').forEach(b => b.onclick = () => { const t = ts.find(x => x.id_station === b.dataset.id); tariffSheet({ id_station: t.id_station, name: t.name }, tariffsPage); });
}

// ---------------------------------------------------------------- mes bornes favorites, en direct
const rankTxt = n => n === 1 ? '1re' : `${n}e`;

// Une borne est-elle disponible ? Comme un accessoire de l'app Maison (22/12/2026, le vert et le rouge refusés : « ça fait
// iOS d'il y a dix ans ») : allumée (disque blanc), une prise est libre ; éteinte et barrée, aucune ; éteinte, état non
// publié ; ambre avec un point d'exclamation, à vérifier. Mêmes dessins que l'appli iPhone (PlugBadge, PlugLine).
const PUMP = '<path fill-rule="evenodd" d="M6 4.3h6.3A1.7 1.7 0 0 1 14 6v12.6h.5a.8.8 0 0 1 0 1.6H3.8a.8.8 0 0 1 0-1.6h.5V6A1.7 1.7 0 0 1 6 4.3Zm.6 2.1a.5.5 0 0 0-.5.5v3.3c0 .3.2.5.5.5h5.1c.3 0 .5-.2.5-.5V6.9a.5.5 0 0 0-.5-.5H6.6Z"/><path d="M16.8 8.6h4v1.7a2 2 0 0 1-4 0Z"/><path fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" d="M17.8 6.8v1.6M19.8 6.8v1.6M18.8 12v4.2a1.3 1.3 0 0 1-2.6 0v-2a1 1 0 0 0-1-1H14"/>';
const SLASH = '<path fill="none" stroke="var(--unlit)" stroke-width="4.2" d="m4 3.4 16.6 17.4"/><path fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" d="m4 3.4 16.6 17.4"/>';
const MARKS = {
  libre: PUMP, sans_etat: PUMP, occupe: PUMP + SLASH, hs: PUMP + SLASH,
  douteux: `<g transform="translate(-2.6 0)">${PUMP}</g><path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" d="M22.2 7v7.2M22.2 18.4v.1"/>`,
  fermee: '<path d="M18.6 14.8A7.3 7.3 0 0 1 9.2 5.4a7.3 7.3 0 1 0 9.4 9.4Z"/>',
};
const OFF = ['occupe', 'hs', 'fermee'];  // rien à y prendre : toute la ligne s'éteint
const plugBadge = (m, svg) => `<i class="sig ${m}">${svg || `<svg viewBox="0 0 24 24" aria-hidden="true">${MARKS[m]}</svg>`}</i>`;
// sur la carte, une borne libre n'a pas besoin de signe : elle est allumée ; les autres disent pourquoi elles sont éteintes
const SIGNS = { occupe: 'm7 7 10 10M17 7 7 17', hs: 'm7 7 10 10M17 7 7 17', douteux: 'M12 5.5V13M12 17.8v.2', sans_etat: 'M8.8 9.3A3.2 3.2 0 1 1 13.6 12c-1 .6-1.6 1.2-1.6 2.3M12 18v.2' };
const pinSign = m => SIGNS[m] ? `<svg class="mk" viewBox="0 0 24 24" aria-hidden="true"><path d="${SIGNS[m]}"/></svg>` : '';
const kwTxt = p => esc(p.text.split(' ').slice(0, 2).join('\u00a0'));
const plugKw = p => `${p.dc ? I.boltFill : I.plugFill}${kwTxt(p)}`;
const plugSpoken = p => esc([p.text, p.label, p.note].filter(Boolean).join(', '));
// le sous-titre : les prises libres en blanc avec leur nombre, les autres en gris (borne fermée : tout en gris)
const plugLines = (groups, closed) => (groups || []).map(p => `<span class="pl ${p.free && !closed ? 'on' : ''}" role="img" aria-label="${plugSpoken(p)}">${plugKw(p)}${p.free && !closed ? `<b>${p.free}\u00a0libre${p.free > 1 ? 's' : ''}</b>` : ''}</span>`).join('');
// la fiche d'une borne : une ligne par type de prise, son état en toutes lettres
const plugDetails = groups => (groups || []).map(p => {
  const [verdict, ...why] = [...p.label.split(', '), p.note].filter(Boolean);
  return `<div class="pd-row ${OFF.includes(p.state) ? 'dim' : ''}" role="img" aria-label="${plugSpoken(p)}">${plugBadge(p.state, p.dc ? I.boltFill : I.plugFill)}
  <div class="kw"><span class="${p.free ? 'on' : ''}">${kwTxt(p)}</span><small>${p.dc ? 'rapide' : 'avec ton câble'}</small></div>
  <div class="end"><span class="${p.free ? 'on' : ''}">${esc(capitalize(verdict))}</span>${why.length ? `<small>${esc(why.join(', '))}</small>` : ''}</div></div>`;
}).join('');
const plugState = e => ['libre', 'occupe', 'douteux', 'hs'].find(x => (e.groups || []).some(g => g.state === x)) || 'sans_etat';
const bestPlug = e => (e.groups || []).find(g => g.state === 'libre') || (e.groups || [])[0];

// le dernier état publié par l'opérateur date : sa ligne le dit (champ `state_age_min`, absent d'un vieux serveur)
const oldState = e => e.state_age_min >= 30 && e.groups?.some(g => g.state !== 'sans_etat') ? `<div class="s">État publié ${ago(Math.round(e.state_age_min))}</div>` : '';
function favRow(e) {
  return `<button class="row fav ${OFF.includes(plugState(e)) ? 'dim' : ''}" data-st="${esc(e.id_station)}">${plugBadge(plugState(e))}
    <div class="main"><div class="fh"><div class="t">${esc(e.name)}</div><div class="end"><b>${priceCell(e)}</b><div class="s">${dist(e.distance_km)}</div></div></div>
    <div class="pls">${plugLines(e.groups)}</div>${oldState(e)}</div></button>`;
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
  const labels = fc.days.map(d => {
    const mid = new Date(d.date + 'T12:00:00');
    return { x: Math.max(X(t0) + 12, Math.min(W - R - 8, X(+mid))), now: mid.toDateString() === today, text: d.label.split(' ')[0] };
  });
  // le soir, « auj. » est collé à demain : le point blanc du départ suffit à dire maintenant
  const days = labels.filter((l, i) => !(l.now && labels[i + 1] && labels[i + 1].x - l.x < 30))
    .map(l => `<text class="ax ${l.now ? 'today' : ''}" x="${l.x.toFixed(1)}" y="${Hh - 6}" text-anchor="middle">${l.now ? 'auj.' : esc(l.text)}</text>`).join('');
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
const over = c => ['ended', 'stopped'].includes(phase(c));   // terminée, ou plus aucun courant : ni fin, ni coût, ni courbe à venir
function chargeCard(s, c) {
  const a = s.advice || {}, off = stuck(c);
  return `<button class="live mini ${off ? 'stuck' : ''}" id="live" aria-label="Détail de la charge">
    <div class="mini-top">
      <div class="kw">${speedNum(c)}<small>kW</small></div>
      <div class="mini-eta"><b>${fr(c?.soc ?? s.last_soc)}${over(c) ? '' : ` → ${a.target_soc ?? '?'}`}\u00a0%</b><span>${off ? 'elle ne charge pas' : phase(c) === 'silent' ? 'à vérifier' : phase(c) === 'waiting' ? 'attend le courant' : phase(c) === 'ended' ? 'terminée' : phase(c) === 'planned' ? 'programmée' : c?.charging ? (a.eta_target ? `vers ${hm(a.eta_target)}` : 'fin pas encore connue') : 'ne charge pas'}</span></div>
      ${I.chev}
    </div>
    <p>${esc(capitalize(s.station_name || 'borne inconnue'))}${!over(c) && a.cost_to_target != null ? `, ${euros(a.cost_to_target)} prévus` : ''}</p>
    ${off || (c?.speed?.tone && c.speed.tone !== 'ok') ? `<p class="${off || c.speed.tone === 'bad' ? 'alert' : 'warn'}">${esc(speedNote(c))}</p>` : c?.charging && c?.speed?.kw != null ? '<p>Vitesse normale pour cette borne.</p>' : ''}
    ${a.unplug_by ? `<p class="warn">Débranche avant ${hm(a.unplug_by)}</p>` : ''}
  </button>`;
}

function liveBlock(s, c) {
  const a = s.advice || {}, src = c?.speed?.source;
  const remind = s.remind === 'off' ? 'Pas de rappel de débranchement.'
    : s.remind === 'target' ? `Je te préviens vers ${a.eta_target ? hm(a.eta_target) : '?'}.`
    : s.remind === 'time' ? 'Rappel de débranchement programmé.' : '';
  return `<section class="live" id="live">
    <div class="kw">${speedNum(c)}<small>kW</small></div>
    <p class="${stuck(c) || c?.speed?.tone === 'bad' ? 'alert' : phase(c) === 'silent' ? 'warn' : 'src'}">${esc(speedNote(c) || (c?.charging ? 'Vitesse connue dans quelques minutes.' : ''))}</p>
    ${seenAt(c) ? `<p class="src">Dernière nouvelle de la voiture à ${seenAt(c)}.</p>` : ''}
    ${src && src !== 'mesurée' && !stuck(c) ? `<p class="src">Estimée d'après ${{ 'voiture': 'le temps restant annoncé par la voiture', '% immobile': 'le % qui ne monte pas', 'montée du %': 'la montée du %' }[src] || src} : la voiture n'envoie pas sa puissance.</p>` : ''}
    <div class="row3">
      <div><b>${fr(c?.soc ?? s.last_soc)}${over(c) ? '' : ` → ${a.target_soc ?? '?'}`} %</b><span>batterie</span></div>
      ${over(c) ? `<div><b>${a.target_soc ?? '?'} %</b><span>visés</span></div>` : `<div><b>${a.eta_target ? hm(a.eta_target) : '?'}</b><span>fin prévue</span></div>
      <div><b>${euros(a.cost_to_target)}</b><span>coût prévu</span></div>`}
    </div>
    <p>${esc(capitalize(s.station_name || 'borne inconnue'))}${s.dc ? ', charge rapide' : ''}.${a.target_reason ? ` ${esc(capitalize(a.target_reason))}.` : ''}</p>
    ${a.unplug_by ? `<p class="warn">Débranche avant ${hm(a.unplug_by)} : ${esc(a.unplug_reason)}.</p>` : ''}
    ${(a.warnings || []).map(w => `<p class="warn">${esc(w)}.</p>`).join('')}
    <div id="curve"></div>
    ${remind ? `<p>${remind}</p>` : ''}
    <div class="acts"><button class="btn small" data-remind>Me rappeler de débrancher</button><button class="btn small" data-limit>Limite</button></div>
  </section>`;
}

async function loadCurve() {
  const el = document.getElementById('curve');
  if (!el || over(home?.car)) return;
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
  if (f.classList.contains('busy')) return;
  f.classList.add('busy');
  try { await api('/api/vehicle/poll', { method: 'POST' }); await loadHome(); rerender(); toast('État de la voiture à jour'); }
  catch (e) {
    // 502 : le serveur dit pourquoi (compte Renault à relier, Renault en panne...), 429 : relevé demandé il y a moins de
    // 30 s ; leur texte se montre tel quel. L'état relu porte le bandeau qui explique (champ `health`).
    if (e.status === 502) { await loadHome().catch(() => null); rerender(); }
    oops([0, 401, 429, 502].includes(e.status) ? e : new Error('La voiture ne répond pas : ' + e.message));
  }
  finally { document.getElementById('fresh')?.classList.remove('busy'); }
}

const VERDICT = { retour: ['Retour', ''], prevoir: ['À prévoir', ''], arret: ['Un arrêt', 'warn'], ok: ['Sans arrêt', 'ok'], en_charge: ['Prête au départ', 'ok'], charge_home: ['Charger avant', 'warn'],
  stop: ['Un arrêt', 'warn'], charge_before: ['Charger avant', 'bad'], inconnu: ['?', ''] };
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
// ce qu'elle aura au départ (trajets d'avant compris), ce que le trajet prend (pâle), ce qu'il en reste ; s'il en manque, un
// contour montre jusqu'où il faut recharger
function tripBattery(t) {
  if (t.soc_before == null) return '';
  const b = t.soc_before, a = t.soc_after, n = t.soc_needed;
  return `<div class="tbat${a == null ? ' short' : a < 20 ? ' low' : ''}"><div class="tb">
      ${a == null ? (n > b ? `<i class="need" style="width:${n}%"></i>` : '') : `<i class="use" style="width:${b}%"></i>`}<i class="left" style="width:${Math.max(2, a ?? b)}%"></i></div>
    <div class="tl2"><span>Départ ${fr(Math.round(b))} %</span><span>${a == null ? `Il en faut ${fr(Math.round(n))} %` : `${t.round_trip ? 'Au retour' : 'Arrivée'} ${fr(Math.round(a))} %`}</span></div></div>`;
}
// la barre donne déjà les chiffres : la phrase dit ce qu'ils comptent
function tripLine(t) {
  const h = t.soc_after != null && t.verdict === 'ok' ? `Batterie suffisante${t.counted?.length ? `, même après ${t.counted.join(' et ')}` : ''}.` : t.headline;
  return h ? `<div class="s">${esc(nb(h))}</div>` : '';
}
// trajet serré : ce que chaque geste rapporte, replié sous le trajet (tight.py ; chiffres au plus bas des mesures). Un point = 1 % de
// batterie, au dixième comme sur l'iPhone : arrondis à l'unité, « +6 » et « +2 » donnaient « +9 ».
function tightBox(x, open) {
  if (!x?.gestures?.length) return '';
  return `<details class="tight"${open ? ' open' : ''}><summary><span>Si tu es juste</span><b>+${fr(Math.round(x.gestures.reduce((n, g) => n + g.points, 0)))} points</b>${I.chev}</summary>
    ${x.gestures.map(g => `<div class="tg"><div><b>${esc(nb(g.title))}</b><small>${esc(nb([g.detail, g.minutes ? `${g.minutes} min de plus` : ''].filter(Boolean).join(', ')))}</small></div><span>+${fr(g.points, 1)}</span></div>`).join('')}
    <p>${esc(nb(x.text))}</p></details>`;
}
function tripRow(t, del) {
  const v = t.needs_place && !t.verdict ? ['À préciser', 'warn'] : VERDICT[t.verdict] || VERDICT.inconnu;
  const toCal = del && t.source === 'semaine' && CAL?.connected;
  const legTxt = t.leg === 'aller' ? `, aller (${t.stay.nights} nuit${t.stay.nights > 1 ? 's' : ''} sur place)` : t.leg === 'retour' ? ', retour' : '';
  const ask = del && t.needs_place && !asked.has(t.uid);
  if (ask) asked.add(t.uid);
  return `<div class="row trip"><div class="fh"><div class="t">${esc(t.title)}${legTxt}</div><span class="pill ${v[1]}">${v[0]}</span></div>
    <div class="s">${whenTrip(t)}${t.distance_km ? `, ${fr(t.distance_km * (t.round_trip ? 2 : 1))} km${t.round_trip ? ' aller-retour' : ''}` : ''}${t.source === 'agenda' ? ', dans ton calendrier' : t.by_ai ? ', noté par ton IA' : ''}</div>
    ${tripBattery(t)}
    ${tripLine(t)}
    ${tightBox(t.tight ?? t.plan?.tight)}
    ${ask ? `<div class="ask"><div class="s">Où exactement ? J'ai supposé « ${esc(t.guess || t.where)} ».</div>
      <div class="inline" style="margin-top:8px"><input class="field" data-addr="${esc(t.uid)}" placeholder="Adresse précise, si tu veux"><button class="btn small" data-place="${esc(t.uid)}">OK</button></div>
      <div class="chips" style="margin-top:8px"><button class="chip" data-keep="${esc(t.uid)}" data-guess="${esc(t.guess || t.where)}">Garder « ${esc(t.guess || t.where)} »</button><button class="chip" data-ignore="${esc(t.uid)}">Pas un trajet</button></div></div>` : ''}
    ${toCal ? `<a class="btn small" style="margin-top:8px" target="_blank" rel="noopener" href="${esc(gcalLink(t, CAL.id))}">Ajouter au calendrier</a>` : ''}
    ${del && t.pid ? `<button class="btn small ghost" style="margin-top:8px" data-del="${t.pid}" data-t="${esc(t.title)}" aria-label="${esc(`Supprimer ${t.title}, ${when(t.depart)}`)}">${I.trash}</button>` : ''}</div>`;
}

// prix au kWh pour ta voiture, ou à défaut le prix affiché de la borne
const priceCell = e => { const p = kwhPrice(e); return p === '?' || p === FREE ? p : `${p}<small>/kWh</small>`; };
const FREE = 'Gratuite';   // la charge simulée ne coûte rien : l'opérateur l'annonce, « 0,00 € » se lisait comme un champ vide
const kwhPrice = e => e.eur_kwh === 0 ? FREE : euros(e.eur_kwh ?? e.price?.eur_kwh_affiche);
// charge simulée : jusqu'à 80 %, ou 20 points de plus si la batterie est déjà haute
const socTo = soc => Math.min(100, Math.max(80, Math.round((soc ?? 20) + 20)));
const relCls = e => e.open === false ? 'off' : !e.reliability.usable ? 'bad' : e.reliability.score >= 70 ? 'ok' : e.reliability.score >= 40 ? 'warn' : 'bad';

function stationRow(e) {
  const rt = e.realtime;
  const m = e.open === false ? 'fermee' : plugState(e);
  if (e.groups?.length) return `<button class="row plugs ${OFF.includes(m) ? 'dim' : ''}" data-st="${esc(e.id_station)}">${plugBadge(m)}
    <div class="main"><div class="fh"><div class="t">${esc(e.name)}</div><div class="end"><b>${priceCell(e)}</b><div class="s">${dist(e.distance_km)}</div></div></div>
    <div class="pls">${plugLines(e.groups, e.open === false)}</div>${e.open === false ? '<div class="s">Fermée</div>' : oldState(e)}</div></button>`;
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
    b.querySelectorAll('[data-copy]').forEach(x => x.onclick = () => copyText(x.dataset.copy, x.previousElementSibling.lastElementChild, 'Copié'));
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
    <button class="btn wide ghost" id="depProg" hidden>Souvent à cette heure ? En faire un programme</button>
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
      flip(box.querySelector('#auto'), async on => showPlan(await api('/api/v1/climate/auto', { method: 'POST', body: { on } })),
        on => on ? 'Mode auto : la voiture sera prête avant chaque départ connu' : 'Mode auto coupé');
    };
    api('/api/v1/climate').then(showPlan).catch(() => {});
    api('/api/v1/programs').then(d => {
      const x = b.querySelector('#depProg');
      if (!x || d.items.length >= d.max) return;
      x.hidden = false;
      x.onclick = () => { const time = b.querySelector('#dep').value || '07:45'; closeSheet(0, true); programSheet(d, null, { time, temperature: t }); };
    }).catch(() => {});
    b.querySelector('#depGo').onclick = run(async () => {
      const r = await api('/api/v1/climate/departure', { method: 'POST', body: { at: wanted(b.querySelector('#dep'), 'Indique une heure'), temperature: t } });
      showPlan(r.plan); return r;
    }, r => r.detail);
  });
}

// La limite de charge, réglée sur la voiture : la lumière va jusqu'où elle ira (idée de l'écran « Battery settings » de My
// Renault, 22/12/2026), avec les km et l'heure de chaque palier, et la limite conseillée d'après les vrais trajets.
function limitDial(h, soc) {
  const photo = h.prefs?.visual !== 'dessin' && (h.vehicle?.views || []).includes('droite');
  const light = cls => `<span class="lit ${cls} ${photo ? 'wait' : ''}" aria-hidden="true" ${photo ? '' : `style="${esc(`--art:${CAR_MASK}`)}"`}><i class="tint"></i><i class="glow"></i><i class="edge"></i></span>`;
  return `<div class="dial" id="dial">
      <div class="carbox ${photo ? 'photo' : ''}">${photo ? `<div class="pic-wrap"><img class="pic" src="${imgUrl('droite')}" alt=""><img class="pic refl" src="${imgUrl('droite')}" alt="">${light('aim')}${soc != null ? light('now') : ''}</div>`
        : `<div class="draw">${carSvg('', 'l')}${light('aim')}${soc != null ? light('now') : ''}</div>`}</div>
      <div class="gauge"><div class="track"></div><div class="fill" style="transform:scaleX(${(soc ?? 0) / 100})"></div>
        <i class="mark"></i><input type="range" id="lim" min="55" max="100" step="5" aria-label="Limite de charge"><i class="knob"></i></div>
      <div class="zones" aria-hidden="true"><span data-z="day">Quotidien</span><span data-z="trip">Trajet</span></div>
    </div>`;
}

function chargeSheet() {
  const h = home, c = h.car || {}, s = h.session, soc = c.soc;
  const paintRange = r => r.style.setProperty('--v', `${(r.value - r.min) / (r.max - r.min) * 100}%`);
  // en attendant le serveur : le réglage marche déjà, sans km ni heure
  let info = { limit: h.limit, min: 55, max: 100, step: 5, daily: 80, options: [], advised: { pct: 80, why: '80 % au quotidien, ça ménage la batterie' } };
  let lim = h.limit || 80, touched = false;
  // Renault en panne, compte à relier ou à reconnecter : le niveau s'écrit à la main, le relevé suivant le remplace
  const typed = !h.can.poll || ['login', 'auth', 'down'].includes(h.health?.vehicle);
  openSheet(`
    <h2 id="sheetTitle">${h.can.limit ? 'Limite de charge' : 'Charge'}</h2>
    <p class="sub" id="limNow">${esc(stateLine(c, s)[0])}${soc != null ? `, ${fr(soc)} %` : ''}</p>
    ${typed ? `<label class="label" for="soc">Niveau de batterie (saisie à la main)</label>
      <input class="slide" type="range" id="soc" min="0" max="100" step="1" value="${Math.round(c.soc ?? 50)}"><button class="btn primary wide" id="socGo">Enregistrer ${Math.round(c.soc ?? 50)} %</button>` : ''}
    ${h.can.limit ? `${limitDial(h, soc)}
      <div class="limread"><div class="soc"><span id="limV"></span><sup>%</sup></div><div class="range"><b id="limKm"></b><span id="limAt"></span></div></div>
      <p class="limnote" id="limNote" hidden></p>
      <button class="row advice" id="limAdv"><div class="main"><div class="t" id="advT"></div><div class="s wrap" id="advS"></div></div><span id="advI"></span></button>
      <button class="btn primary wide" id="limGo"></button>
      <p class="note">La voiture s'arrête d'elle-même, et garde ce réglage pour les prochaines charges.</p>` : ''}
    ${s ? `<button class="btn wide" style="margin-top:12px" data-remind>Rappel pour débrancher</button>` : ''}
    <a class="btn wide ghost" style="margin-top:8px" href="#/bilan">Historique des charges</a>`, b => {
    if (h.can.limit) {
      const $ = q => b.querySelector(q), dial = $('#dial'), box = dial.querySelector('.carbox'), g = dial.querySelector('.gauge'), r = $('#lim');
      lightCar(dial);
      const level = (el, pct) => {   // la lumière de la voiture, à l'aplomb de la jauge
        const p = box.getBoundingClientRect(), q = g.getBoundingClientRect();
        if (el && p.width) el.style.setProperty('--lv', `${Math.max(0, Math.min(p.width, q.left - p.left + q.width * pct / 100)).toFixed(1)}px`);
      };
      const draw = () => {
        const o = info.options.find(x => x.pct === lim) || {}, adv = info.advised, same = lim === adv.pct, set = lim === info.limit;
        dial.style.setProperty('--p', `${lim}%`); r.value = lim; r.setAttribute('aria-valuetext', `${lim} %`);
        level(dial.querySelector('.aim'), soc != null ? Math.max(lim, soc) : lim); level(dial.querySelector('.now'), soc ?? 0);
        dial.querySelector('.zones').style.cssText = `--a:${info.min}%;--b:${info.daily}%`;
        dial.querySelectorAll('[data-z]').forEach(z => z.classList.toggle('on', (z.dataset.z === 'day') === (lim <= info.daily)));
        $('#limV').textContent = lim;
        $('#limKm').textContent = o.km != null ? `${fr(o.km)}\u00a0km` : '';
        $('#limAt').textContent = o.at ? `vers ${hm(o.at)}` : '';
        const n = lim < adv.pct && adv.pct > info.daily ? 'Trop peu pour ton prochain trajet.'
          : info.charging && o.reached ? 'Elle y est déjà : la charge s\'arrêtera.'
          : o.late && info.unplug_by ? `Elle finirait après ${hm(info.unplug_by)}, ton heure limite pour débrancher.` : '';
        $('#limNote').hidden = !n; $('#limNote').textContent = n;
        $('#advT').textContent = nb(`Conseillé : ${adv.pct} %`); $('#advS').textContent = nb(`${adv.why[0].toUpperCase()}${adv.why.slice(1)}.`);
        $('#advI').innerHTML = same ? '<svg viewBox="0 0 24 24" aria-label="Choisi"><path d="m5 12.5 4.5 4.5L19 7.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>' : ''; $('#limAdv').disabled = same;
        $('#limGo').textContent = nb(set ? `Déjà réglée à ${lim} %` : lim >= 100 ? 'Charger jusqu\'à 100 %' : `S'arrêter à ${lim} %`); $('#limGo').disabled = set;
      };
      const pick = v => { touched = true; const to = Math.min(info.max, Math.max(info.min, Math.round(v / info.step) * info.step)); if (to !== lim) { lim = to; draw(); } };
      const take = x => { if (!b.contains(dial)) return; info = x; if (!touched) lim = x.limit || x.advised.pct; if (x.limit) home.limit = x.limit;
        $('#limNow').textContent = nb(`${stateLine(c, s)[0]}${soc != null ? `, ${fr(soc)} %` : ''}${x.limit ? `, limite réglée à ${x.limit} %` : ''}.`); draw(); };
      const at = e => { const q = g.getBoundingClientRect(); pick((e.clientX - q.left) / q.width * 100); };
      let from = null, side = false;   // le doigt règle n'importe où sur la voiture, dès qu'il part de côté
      dial.onpointerdown = e => { from = e.clientX; side = false; dial.setPointerCapture(e.pointerId); };
      dial.onpointermove = e => { if (from == null) return; if (!side && Math.abs(e.clientX - from) > 5) side = true; if (side) at(e); };
      dial.onpointerup = e => { if (from != null && !side) at(e); from = null; };
      dial.onpointercancel = () => { from = null; };
      r.oninput = () => pick(+r.value);
      $('#limAdv').onclick = () => pick(info.advised.pct);
      $('#limGo').onclick = run(async () => { const x = await api(`/api/vehicle/limit?soc=${lim}`, { method: 'POST' }); home.limit = x.limit; await closeSheet(); await loadHome().catch(() => {}); rerender(); return x; }, x => `Limite réglée à ${x.limit} %`);
      draw(); requestAnimationFrame(draw);
      // ce que sait le serveur, puis la limite relue dans la voiture (elle se change aussi au combiné et dans My Renault)
      api('/api/v1/charge/limit').then(take).then(() => api('/api/v1/charge/limit?fresh=true')).then(take).catch(() => {});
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
    <h2 id="sheetTitle">Rappel de débranchement</h2>
    <p class="sub">${esc(capitalize(s.station_name || ''))}${a.unplug_by ? `, avant ${hm(a.unplug_by)} au plus tard` : ''}${a.unplug_reason ? ` (${esc(a.unplug_reason)})` : ''}</p>
    ${ms.suggestion ? `<button class="btn primary wide" style="margin:6px 0 4px" id="sugR">${esc(ms.suggestion.label)}</button>` : ''}
    ${(ms.steps || []).length ? `<label class="label">Quand elle sera à</label>
      <div class="list">${ms.steps.map(x => `<button class="row" data-soc="${x.soc}"><div class="main"><div class="t">${x.soc} %</div></div><div class="end"><b>vers ${hm(x.at)}</b></div>${I.chev}</button>`).join('')}</div>
      <p class="note">Au rythme constaté (≈ ${fr(ms.kw, 0)} kW), courbe de la voiture pour la fin.${ms.car ? ` La voiture, elle, annonce ${ms.car.soc} % vers ${hm(ms.car.at)}.` : ''}</p>` : ''}
    <label class="label">Ou dans</label>
    <div class="chips">${[[30, '30 min'], [60, '1 h'], [120, '2 h'], [180, '3 h']].map(([m, l]) => `<button class="chip" data-m="${m}">${l}</button>`).join('')}</div>
    <label class="label" for="atT">Ou à l'heure de ton choix</label>
    <div class="inline"><input class="field" type="time" id="atT" value="${later.toTimeString().slice(0, 5)}"><button class="btn" id="atGo">Me prévenir</button></div>
    <button class="btn wide ghost" style="margin-top:16px" id="offR">Non merci</button>
    <p class="note">Les heures limites (frais d'occupation, fermeture de la station) restent surveillées.</p>`, b => {
    b.querySelector('#sugR')?.addEventListener('click', choose(ms.suggestion?.query));
    b.querySelectorAll('[data-soc]').forEach(x => x.onclick = choose('soc=' + x.dataset.soc));
    b.querySelectorAll('[data-m]').forEach(x => x.onclick = choose('minutes=' + x.dataset.m));
    b.querySelector('#atGo').onclick = () => {
      const f = b.querySelector('#atT');
      if (!f.value) { f.focus(); return toast('Indique une heure'); }
      const [hh, mm] = f.value.split(':').map(Number);
      const d = new Date(); d.setHours(hh, mm, 0, 0); if (d < new Date()) d.setDate(d.getDate() + 1);
      const iso = new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
      choose('until=' + encodeURIComponent(iso))();
    };
    b.querySelector('#offR').onclick = choose('off=1');
  });
}

// ---------------------------------------------------------------- fiche d'une borne (carte et listes)
// les offres qui changent le prix (nuit, abonnement, promotion) : la phrase du serveur telle quelle, pleine à l'heure où elle vaut
const offerRows = e => (e.offers || []).filter(o => o?.text).map(o => {
  const u = webLink(o.url), body = `${o.label ? `<b>${esc(o.label)}</b>` : ''}<span>${esc(nb(o.text))}</span>`, cls = `offer ${o.now ? '' : 'dim'}`;
  return u ? `<a class="${cls}" href="${esc(u)}" target="_blank" rel="noopener noreferrer">${body}</a>` : `<div class="${cls}">${body}</div>`;
}).join('');
function stationLinks(e) {
  const tel = telNum(e.phone), rev = webLink(e.reviews_url), said = e.phone_label || '';
  if (!tel && !rev) return '';
  // le libellé du serveur est le numéro écrit pour être lu, ou le nom du service : dans ce cas le numéro le suit
  return `<div class="list links">${tel ? `<a class="row" href="tel:${tel}">${I.phone}<div class="main"><div class="t">Appeler l'assistance</div><div class="s">${esc(/\d{2}/.test(said) ? said : [said, telText(tel)].filter(Boolean).join(', '))}</div></div></a>` : ''}
    ${rev ? `<a class="row" href="${esc(rev)}" target="_blank" rel="noopener noreferrer">${I.star}<div class="main"><div class="t">Voir les avis</div><div class="s">Google Maps</div></div>${I.chev}</a>` : ''}</div>`;
}
const seenText = min => min < 1.5 ? 'relevé à l\'instant' : `relevé ${ago(Math.round(min))}`;
// « Vérifier maintenant » : l'état relu à la source, à une minute près, avant de se déplacer (28/12/2026)
async function recheck(btn) {
  if (btn.getAttribute('aria-busy') === 'true') return false;
  btn.setAttribute('aria-busy', 'true');
  try { await api('/api/v1/chargers/refresh', { method: 'POST' }); return true; }
  catch (x) { toast(x.message); return false; }
  finally { btn.removeAttribute('aria-busy'); }
}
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
      ${rt.total && !e.groups?.length ? `<span class="pill ${rt.free ? 'ok' : 'warn'}">${rt.free}/${rt.total} libre${rt.free > 1 ? 's' : ''}</span>` : ''}
      ${e.open === false ? '<span class="pill warn">fermée</span>' : ''}
    </div>
    ${e.groups?.length ? `<div class="sheet-pls"><div id="pls">${plugDetails(e.groups)}</div><button class="recheck" id="chk">${I.refresh}<span>Vérifier maintenant</span></button></div>` : ''}
    <dl class="kv">
      <dt>Pour ta voiture</dt><dd>${e.minutes != null ? dur(e.minutes) : '?'}, de ${fr(e.soc_from)} à ${fr(e.soc_to)} %</dd>
      ${e.hours && !/^\s*24\/7\s*$/.test(e.hours) ? `<dt>Horaires</dt><dd>${esc(e.hours)}</dd>` : ''}
      <dt>Coût</dt><dd>${e.eur_kwh === 0 ? FREE : e.eur != null ? `${euros(e.eur)}, ${euros(e.eur_kwh)}/kWh` : e.price?.eur_kwh_affiche != null ? `${euros(e.price.eur_kwh_affiche)}/kWh` : 'prix non publié'}</dd>
    </dl>${offerRows(e)}
    ${(p.notes || []).length ? `<ul class="reasons">${p.notes.map(n => `<li>${esc(n)}</li>`).join('')}</ul>` : ''}
    <ul class="reasons">${r.reasons.map(x => `<li>${esc(x)}</li>`).join('')}</ul>
    <div class="inline" style="margin-top:18px"><a class="btn primary" style="flex:1" href="${mapsLink(e.lat, e.lon, false)}">Y aller</a><button class="btn" style="flex:1" id="myT">Mon tarif</button></div>
    ${stationLinks(e)}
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
    const chk = b.querySelector('#chk');
    if (chk) chk.onclick = async () => {
      if (!await recheck(chk)) return;
      // la même borne, relue : ses prises seulement, le reste de la fiche n'a pas bougé
      const near = await api(`/api/chargers/near?lat=${e.lat}&lon=${e.lon}&radius_km=0.3&limit=50&sort=proche`).catch(() => []);
      const now = near.find(x => x.id_station === e.id_station);
      if (now?.groups && chk.isConnected) { b.querySelector('#pls').innerHTML = plugDetails(now.groups); chk.querySelector('span').textContent = 'Vérifié à l\'instant'; }
      document.dispatchEvent(new Event('favchange'));
    };
    b.querySelector('#myT').onclick = () => tariffSheet(e);
  });
}

async function tariffSheet(e, onDone) {
  const cur = await api(`/api/my-tariff/${encodeURIComponent(e.id_station)}`).catch(() => null) || {};
  const v = k => cur[k] != null ? esc(String(cur[k]).replace('.', ',')) : '';
  openSheet(`
    <h2 id="sheetTitle">Mon tarif</h2>
    <p class="sub">${esc(e.name)} : recopie ce qu'affiche la borne ou son appli. Il passera avant tout le reste.</p>
    <label class="label" for="k">Prix du kWh${ttcTag()} (€)</label><input class="field" id="k" inputmode="decimal" value="${v('eur_kwh')}" placeholder="0,35">
    <label class="label" for="m">Prix à la minute${ttcTag()} (€), si la borne en facture</label><input class="field" id="m" inputmode="decimal" value="${v('eur_min')}" placeholder="0,02">
    <div class="inline" style="margin-top:8px"><input class="field" type="time" id="mf" value="${esc(cur.time_from)}" aria-label="à partir de"><input class="field" type="time" id="mt" value="${esc(cur.time_to)}" aria-label="jusqu'à"></div>
    <label class="label" for="o">Frais d'occupation une fois chargée${ttcTag()} (€/min)</label><input class="field" id="o" inputmode="decimal" value="${v('idle_eur_min')}" placeholder="0,10">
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
// La carte (Leaflet) vient de cdnjs, à l'ouverture de Bornes seulement (revue du 23/12/2026 : chargée avec la page, un cdnjs muet
// laissait toute l'appli noire). Sans elle, les favorites et les bornes autour restent là, et la carte se redemande.
const LEAFLET = 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.';
let leaflet = null;
function loadLeaflet() {
  return leaflet ??= (async () => {
    const tags = [Object.assign(document.createElement('link'), { rel: 'stylesheet', href: LEAFLET + 'css', integrity: 'sha512-h9FcoyWjHcOcmEVkxOfTLnmZFWIH0iZhZT1H2TbOq55xssQGEJHEaIm+PgoUaZbRvQTNTluNOEfb1ZRy6D3BOw==' }),
      Object.assign(document.createElement('script'), { src: LEAFLET + 'js', integrity: 'sha512-puJW3E/qXDqYp9IfhAI54BJEaWIfloJ7JWs7OeD5i6ruC9JZL1gERT1wjtwXFlh7CjE7ZJ+/vcRZRkIYIb6p4g==' })];
    let t;
    try {
      await Promise.race([new Promise((ok, no) => { t = setTimeout(no, 8000); }), Promise.all(tags.map(x => new Promise((ok, no) => {
        x.crossOrigin = 'anonymous'; x.referrerPolicy = 'no-referrer'; x.onload = ok; x.onerror = no;
        document.querySelector('link[href$="app.css"]').before(x);   // avant app.css, qui reprend quelques-uns de ses styles
      })))]);
    } catch (e) { tags.forEach(x => x.remove()); leaflet = null; throw new Error('cdnjs'); } finally { clearTimeout(t); }
  })();
}
// les filtres de la recherche (22/12/2026 : « où est-ce qu'il y a du 24 kW en continu, à tel prix, disponible dans le coin »)
const POWERS = [['', 'Toutes les puissances', 'Puissance', 'auto', 0], ['ac', "Alternatif, jusqu'à 22 kW", 'Alternatif', 'ac', 3],
  ['dc', 'Continu, 24 kW et plus', '24 kW et +', 'dc', 20], ['dc50', 'Continu, 50 kW et plus', '50 kW et +', 'dc', 47], ['dc100', 'Continu, 100 kW et plus', '100 kW et +', 'dc', 95]];
// une puce qui ouvre le choix du téléphone : un vrai menu, sans rien réinventer
const pickChip = (id, label, opts) => `<label class="chip pick"><span id="${id}T">${label}</span>${I.down}<select id="${id}" aria-label="${label}">${opts.map(([v, t]) => `<option value="${v}">${esc(t)}</option>`).join('')}</select></label>`;
async function viewMap() {
  view.innerHTML = `<div class="map-wrap" id="mw"><div id="map"></div>
    <div class="map-top">
      <form class="search glass" id="srch">${I.search}<input class="field" id="q" placeholder="Ville, adresse…" autocomplete="off" enterkeyhint="search" aria-label="Chercher un lieu"></form>
      <div class="chips" id="flt"><button class="chip" data-f="libres" aria-pressed="false">Libres</button>${pickChip('pw', 'Puissance', POWERS.map(x => [x[0], x[1]]))}${pickChip('pr', 'Prix', [['', 'Tous les prix'], ...[.35, .45, .60].map(v => [v, `Jusqu'à ${fr(v, 2)} ${eurUnit()} le kWh`])])}<button class="chip" data-f="fiables" aria-pressed="false">Fiables</button><button class="chip" data-f="portee" aria-pressed="false">Portée</button></div>
      <div class="map-msg glass" id="mmsg" role="status" hidden></div>
    </div></div>
  <section class="drawer" id="drw" aria-label="Mes bornes et celles autour de la voiture">
    <button class="map-fab glass" id="me" aria-label="Revenir à la voiture">${I.locate}</button>
    <div class="drawer-head" id="dh"><div class="grab" aria-hidden="true"></div>
      <div class="dh-row"><h2><button id="dhB" aria-expanded="true" aria-controls="db"><span id="dhT">Mes bornes</span></button></h2><button class="age" id="favAge" hidden></button>${carChip()}</div></div>
    <div class="drawer-body" id="db">
      <div class="list" id="favs">${skel(2)}</div>
      <section class="block" id="nearBlock" hidden><header><h2 id="nearT">Autour de la voiture</h2><select class="hlink" id="nearS" aria-label="Ordre"><option value="proche">Les plus proches</option><option value="prix">Les moins chères</option><option value="mieux">Les meilleures</option></select></header>
        <button class="hlink" id="clr" hidden>Effacer la recherche</button><div class="list" id="nearby"></div></section>
    </div>
  </section>`;
  // Le tiroir et ses listes d'abord ; la carte vient ensuite, quand elle vient (`map` reste vide sans elle)
  let c = home?.car, map = null, layer = null, rings = null;
  let reliable = false, reach = false, timer = null, seq = 0, nseq = 0, around = null;
  const q = { free: false, pw: POWERS[0], price: '', sort: 'proche' };
  const filtered = () => q.free || q.pw[0] || q.price || reliable;
  const params = () => `&mode=${q.pw[3]}&free=${q.free}&min_score=${reliable ? 60 : 0}${q.price ? `&max_eur_kwh=${(q.price * vat()).toFixed(4)}` : ''}`;
  const msg = document.getElementById('mmsg');
  const say = t => { msg.hidden = !t; msg.textContent = t || ''; };

  // ---- le tiroir
  const drw = document.getElementById('drw'), db = document.getElementById('db'), mw = document.getElementById('mw'), fab = document.getElementById('me');
  let y = 0, H = 0, stops = [], anim = null;
  const under = () => innerHeight - (acc.hidden ? document.querySelector('.tabs') : acc).getBoundingClientRect().top + 8;
  function measure() {
    H = drw.offsetHeight;
    const u = under();
    db.style.paddingBottom = db.style.scrollPaddingBottom = `${u + 16}px`;
    const small = H - (u + 132), mid = Math.min(small - 80, H - innerHeight * 0.52);
    stops = [0, Math.max(0, mid), Math.max(0, small)];
  }
  function setY(v) {
    y = v;
    drw.style.transform = `translateY(${v}px)`;
    drw.classList.toggle('large', v <= 1);
    document.getElementById('dhB')?.setAttribute('aria-expanded', String(v < stops[2] - 1));
    mw.style.setProperty('--dv', `${Math.max(0, H - v)}px`);   // compté, pas relu : avec le mouvement réduit, la relecture rendait l'ancienne place
    fab.style.opacity = String(Math.max(0, Math.min(1, (v - stops[1] + 60) / 60)));
  }
  const snap = (to, velocity = 0) => { anim?.stop(); anim = spring({ from: y, to, velocity, response: 0.38, damping: Math.abs(velocity) > 400 ? 0.86 : 1, onUpdate: setY }); return anim.done; };
  const rubber = v => v < 0 ? -(Math.abs(v) * 80 * .55) / (80 + .55 * Math.abs(v)) : v > stops[2] ? stops[2] + ((v - stops[2]) * 80 * .55) / (80 + .55 * (v - stops[2])) : v;
  measure(); setY(stops[1]);
  // centre la carte sur un point, dans la partie visible entre le haut de l'écran et le tiroir
  function focus(lat, lon, z = map?.getZoom(), animate = true) {
    if (!map) return;
    const topUI = document.querySelector('.map-top').getBoundingClientRect().bottom;
    const visMid = (topUI + innerHeight - H + y) / 2;
    const p = map.project([lat, lon], z).add([0, innerHeight / 2 - visMid]);
    const ll = map.unproject(p, z);
    if (animate && !REDUCED) map.flyTo(ll, z, { duration: .7 }); else map.setView(ll, z);
  }

  (function drag() {
    let st = null, samples = [], dragging = false;
    const py = e => (e.touches ? e.touches[0] : e).clientY;
    const begin = e => {
      if (e.target.closest('#me, [data-switch]')) return;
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
      if (e.target.closest('[data-switch]')) return;
      begin(e); let moved = false;
      const mm = ev => { moved = true; move(ev); };
      const mu = () => { removeEventListener('mousemove', mm); removeEventListener('mouseup', mu); if (moved && dragging) end(); else { st = null; toggle(); } };
      addEventListener('mousemove', mm); addEventListener('mouseup', mu);
    });
    document.getElementById('dhB').onclick = e => { if (!e.detail) toggle(); };   // au clavier ; au doigt et à la souris, c'est tout l'en-tête
    // au clavier, ce qui est choisi doit se voir : sous la barre d'onglets, le tiroir s'ouvre en grand
    db.addEventListener('focusin', e => {
      if (y > 1 && e.target.matches(':focus-visible') && e.target.getBoundingClientRect().bottom > innerHeight - under()) snap(stops[0]).then(() => e.target.scrollIntoView({ block: 'nearest' }));
    });
    // un appui sur l'en-tête : moitié <-> bas (et du haut vers la moitié)
    let tapStart = null;
    dh.addEventListener('touchstart', e => { if (!e.target.closest('[data-switch]')) tapStart = { y: py(e), t: performance.now() }; }, { passive: true });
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
  const pick = e => { stationSheet(e); if (e?.lat) focus(e.lat, e.lon, Math.max(map?.getZoom() || 0, 15)); };
  const noMap = () => toast('La carte n\'est pas chargée : c\'est elle qui montre ça.');
  const el = document.getElementById('favs');
  const ageB = document.getElementById('favAge');
  const setAge = t => { ageB.hidden = !t; ageB.innerHTML = t ? `${esc(t)}${I.refresh}` : ''; ageB.setAttribute('aria-label', `Vérifier l'état des bornes maintenant, ${t}`); };
  ageB.onclick = async () => { if (await recheck(ageB)) { loadFavs(); loadNear(); load(); } };
  let shown = false;   // des favorites déjà à l'écran y restent si la suite échoue, avec la mention
  async function loadFavs(refresh = false) {
    let f;
    try { f = await api(refresh ? '/api/favorites/refresh' : '/api/favorites', refresh ? { method: 'POST', auto: true } : {}); }
    catch (e) { if (!refresh && el.isConnected) { if (shown) setAge('pas à jour'); else el.innerHTML = failed(e); } return; }
    if (!el.isConnected) return;
    shown = true;
    const far = f.far.map(x => `<button class="row" data-far="${esc(x.id_station)}"><span class="rank dim">${x.rank}</span>
      <div class="main"><div class="t">${esc(x.name)}</div><div class="s">à ${dist(x.distance_km)} de la voiture</div></div>${I.chev}</button>`).join('');
    const gone = (f.gone || []).map(x => `<div class="row gone"><span class="rank dim">${esc(x.rank)}</span>
      <div class="main"><div class="t wrap">${esc(x.name)}</div><div class="s">N'est plus dans la base nationale</div></div><button class="btn small" data-gone="${esc(x.id_station)}" aria-label="Retirer ${esc(x.name)} des favorites">Retirer</button></div>`).join('');
    el.innerHTML = f.items.map(favRow).join('') + far + gone
      || `<div class="row"><div class="main"><div class="t">Choisis tes bornes préférées</div><div class="s">Depuis la fiche d'une borne, 1re, 2e, 3e : je te montre ici, en direct, si elles sont libres.</div></div></div>`;
    el.querySelectorAll('[data-st]').forEach(b => b.onclick = () => pick(f.items.find(x => x.id_station === b.dataset.st)));
    el.querySelectorAll('[data-far]').forEach(b => b.onclick = () => { const x = f.far.find(z => z.id_station === b.dataset.far); if (!map) return noMap(); snap(stops[2]).then(() => focus(x.lat, x.lon, 15)); });
    el.querySelectorAll('[data-gone]').forEach(b => b.onclick = run(async () => {
      const fav = await api('/api/favorites/' + encodeURIComponent(b.dataset.gone), { method: 'DELETE' });
      if (home) home.favorites = fav;
      loadFavs();
    }, 'Retirée des favorites'));
    // l'âge du fichier national, pas celui de l'état de chaque borne (sur sa ligne quand il est vieux, et dans sa fiche)
    setAge(f.dyn_age_min == null ? '' : seenText(f.dyn_age_min));
    if (f.stale && !refresh) loadFavs(true);
  }
  // autour de la voiture, ou du lieu cherché ; avec un filtre, tes favorites y sont aussi, si elles y répondent
  async function loadNear() {
    const at = around || (c?.lat ? { lat: c.lat, lon: c.lon } : null), my = ++nseq;
    const el = document.getElementById('nearby'); if (!at || !el) return;
    document.getElementById('nearBlock').hidden = false;
    // une recherche en cours : ses réponses seules (tes favorites y sont si elles y répondent)
    const asked = !!(filtered() || around);
    drw.classList.toggle('found', asked);
    document.getElementById('dhT').textContent = asked ? 'Bornes trouvées' : 'Mes bornes';
    document.getElementById('clr').hidden = !asked;
    document.getElementById('nearT').textContent = around ? `Autour de ${around.label}` : 'Autour de la voiture';
    let res;
    try {
      res = await api(`/api/chargers/near?lat=${at.lat}&lon=${at.lon}&radius_km=${filtered() ? 15 : 5}&limit=${reliable ? 50 : filtered() ? 15 : 12}&min_kw=${q.pw[4] || 3}&soc_to=${socTo(c?.soc)}&sort=${q.sort}${params()}`);
    } catch (e) { if (my === nseq && el.isConnected) el.innerHTML = failed(e); return; }
    if (my !== nseq || !el.isConnected) return;
    if (reliable) res = res.filter(e => e.reliability.score >= 60).slice(0, 15);   // le même seuil que sur la carte
    if (!filtered() && !around) { const favIds = new Set(Object.keys(home?.favorites || {})); res = res.filter(e => !favIds.has(e.id_station)).slice(0, 8); }
    el.innerHTML = res.length ? res.map(stationRow).join('') : `<div class="empty">${noBase() ? BASE_MSG
      : filtered() ? '<b>Aucune borne ne répond à ces critères.</b>À moins de 15 km. Enlève un filtre pour en voir plus.' : 'Aucune borne fiable à moins de 5 km.'}</div>`;
    el.querySelectorAll('[data-st]').forEach(b => b.onclick = () => pick(res.find(x => x.id_station === b.dataset.st)));
  }
  loadFavs();
  const favTimer = setInterval(() => { if (!document.hidden) loadFavs(); }, 120000);
  const onFav = async () => { if (!c) await locate(); loadFavs(); loadNear(); load(); };
  document.addEventListener('favchange', onFav);
  // posé tout de suite : l'onglet peut se quitter avant que la voiture ou la carte ne soient arrivées
  cleanup = () => { clearInterval(favTimer); clearTimeout(timer); removeEventListener('resize', onResize); document.removeEventListener('favchange', onFav); anim?.stop(); map?.remove(); map = null; };

  // ---- la carte
  async function load() {
    if (!map) return;
    const b = map.getBounds(), my = ++seq, z = map.getZoom();
    const bbox = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map(x => x.toFixed(4)).join(',');
    if (!reach) say('Chargement des bornes…');
    try {
      const fc = await api(`/api/chargers?bbox=${bbox}&soc_to=${socTo(home?.car?.soc)}&min_kw=${q.pw[4]}${params()}`);
      if (my !== seq || !map) return;
      layer.clearLayers();
      if (noBase() && !fc.features?.length) return say(BASE_MSG);
      if (fc.too_large) return say(reach ? portee() : 'Zoome pour voir les bornes');
      fc.features.forEach(f => {
        const e = f.properties, cls = e.open === false ? 'sans_etat' : plugState(e), price = kwhPrice(e), bp = bestPlug(e);
        const dc = bp ? bp.dc : e.mode === 'DC';
        const label = price !== '?' ? price.replace(/\s€.*/, '') : `${fr(e.announced_kw)} kW`;
        const fav = home?.favorites?.[e.id_station];
        const html = dc ? `<span class="pin ${cls} ${fav ? 'fav' : ''}">${pinSign(cls)}${label}${I.boltFill}</span>`
          : z >= 15 || fav ? `<span class="pin ac ${cls} ${fav ? 'fav' : ''}">${pinSign(cls)}${label}</span>` : `<div class="pdot"><i class="pd ${cls}"></i></div>`;
        // au clavier, la liste donne les mêmes bornes : pas des dizaines d'arrêts sur la carte
        L.marker([e.lat, e.lon], { icon: L.divIcon({ className: '', html }), keyboard: false, zIndexOffset: fav ? 900 : dc ? 500 : 0 })
          .on('click', () => stationSheet(e)).addTo(layer);
      });
      say(reach ? portee() : fc.truncated ? 'Zoome pour voir toutes les bornes' : fc.features.length ? '' : filtered() ? 'Aucune borne ici avec ces filtres' : 'Aucune borne ici');
    } catch (e) { if (my === seq && map) say(e.status === 401 ? '' : e.message); }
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
  // la voiture, puis la carte autour d'elle ; chacune peut manquer sans gêner le reste
  async function locate() { if (!home) await firstHome().catch(() => null); c = home?.car; }
  async function openMap() {
    say('La carte se charge…');
    try { await loadLeaflet(); }
    catch (e) {
      if (!mw.isConnected) return;
      say('La carte ne répond pas : elle vient de cdnjs.cloudflare.com. La liste des bornes marche sans elle.');
      const b = document.createElement('button'); b.className = 'btn small'; b.textContent = 'Réessayer'; b.onclick = openMap; msg.append(b);
      return;
    }
    if (!mw.isConnected || map) return;
    map = L.map('map', { zoomControl: false, attributionControl: true, zoomSnap: 0.25 }).setView(c?.lat ? [c.lat, c.lon] : [46.6, 2.5], c?.lat ? 14 : 6);
    // OpenStreetMap demande de savoir quel site affiche ses tuiles ; le reste de l'appli n'envoie rien (security.py)
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, referrerPolicy: 'strict-origin-when-cross-origin',
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>' }).addTo(map);
    if (c?.lat) L.marker([c.lat, c.lon], { icon: L.divIcon({ className: '', html: `<div class="me" title="Ta voiture">${CAR_SIDE}</div>` }), interactive: false, keyboard: false, zIndexOffset: 1000 }).addTo(map);
    layer = L.layerGroup().addTo(map); rings = L.layerGroup().addTo(map);
    const at = around || (c?.lat ? c : null);
    if (at) focus(at.lat, at.lon, 14, false);
    map.on('moveend', () => { clearTimeout(timer); timer = setTimeout(load, 250); });
    load();
  }
  document.getElementById('flt').onclick = ev => {
    const b = ev.target.closest('.chip'); if (!b) return;
    if (!b.dataset.f) return;
    if (b.dataset.f === 'libres') { q.free = !q.free; press(b, q.free); loadNear(); }
    if (b.dataset.f === 'fiables') { reliable = !reliable; press(b, reliable); loadNear(); }
    if (b.dataset.f === 'portee') {
      if (!map) return noMap();
      if (!c?.range_km) return toast('Autonomie inconnue : actualise la voiture');
      reach = !reach; press(b, reach); drawRings();
      if (!reach) { focus(c.lat, c.lon, 14); say(''); }
      return;
    }
    load();
  };
  const chip = (id, text, on) => { document.getElementById(id + 'T').textContent = text; document.getElementById(id).parentElement.classList.toggle('on', on); };
  document.getElementById('pw').onchange = ev => { q.pw = POWERS.find(x => x[0] === ev.target.value); chip('pw', q.pw[2], !!q.pw[0]); load(); loadNear(); };
  document.getElementById('pr').onchange = ev => { q.price = ev.target.value; chip('pr', q.price ? `≤ ${fr(+q.price, 2)} ${eurUnit()}` : 'Prix', !!q.price); load(); loadNear(); };
  document.getElementById('clr').onclick = () => {
    around = null; document.getElementById('q').value = ''; Object.assign(q, { free: false, pw: POWERS[0], price: '' });
    reliable = false;
    document.querySelectorAll('#flt [data-f=libres], #flt [data-f=fiables]').forEach(b => press(b, false));
    document.getElementById('pw').value = document.getElementById('pr').value = '';
    chip('pw', 'Puissance', false); chip('pr', 'Prix', false);
    if (c?.lat) focus(c.lat, c.lon, 14);
    load(); loadNear();
  };
  document.getElementById('nearS').onchange = ev => { q.sort = ev.target.value; loadNear(); };
  fab.onclick = () => { if (around) { around = null; document.getElementById('q').value = ''; loadNear(); } if (c?.lat) focus(c.lat, c.lon, 15); };
  document.getElementById('srch').onsubmit = run(async ev => {
    ev.preventDefault();
    const text = document.getElementById('q').value.trim(); if (!text) return document.getElementById('q').focus();
    const g = await api('/api/geocode?q=' + encodeURIComponent(text));
    document.getElementById('q').blur();
    around = { lat: g.lat, lon: g.lon, label: text }; loadNear();
    await snap(stops[1]); focus(g.lat, g.lon, 14);
  });
  await locate();
  if (!mw.isConnected) return;
  loadNear(); openMap();
}

// ---------------------------------------------------------------- onglet Trajets
// Où tu vas, ce qui est prévu, et la batterie sur la semaine. Ajouter un trajet ouvre une feuille ; les lieux
// se gèrent dans Plus, les départs (préchauffage) dans la feuille Climat de l'onglet Voiture.
async function viewTrips() {
  view.innerHTML = `<div class="top"><div class="toprow"><h1>Trajets</h1>${carChip()}</div><p class="where">Dis-moi où tu vas, je m'occupe de la batterie.</p></div>
  <section class="block" style="margin-top:22px">
    <form id="plan"><div class="list form">
      <label class="row">${I.flag}<input class="field bare" id="to" placeholder="Où vas-tu ?" autocomplete="off" enterkeyhint="go" aria-label="Destination"></label>
      <label class="row"><span class="main">Départ</span><input class="field when" type="datetime-local" id="dt" aria-label="Départ"></label></div>
    <button class="btn primary wide" style="margin-top:12px">Calculer</button></form>
    <div id="planRes"></div></section>
  <section class="block"><header><h2>À venir</h2><button class="hlink" id="addT">Ajouter</button></header><div class="list" id="trips">${skel(2)}</div>
    <p class="note" id="wk"></p></section>
  <section class="block" id="pgBlock" hidden><header><h2>Programmes</h2></header><div class="list" id="progs"></div><p class="note" id="pgNote"></p></section>
  <section class="block" id="fcBlock" hidden><header><h2>Batterie prévue</h2><small id="fcRate"></small></header><div class="forecast" id="fc"></div></section>
  <p class="note" id="calNote"></p>`;
  const dt = new Date(Date.now() + 10 * 60000); dt.setSeconds(0, 0);
  const local = new Date(dt.getTime() - dt.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  document.getElementById('dt').value = local;
  document.getElementById('plan').addEventListener('submit', ev => ev.preventDefault());
  document.getElementById('plan').addEventListener('submit', run(async () => {
    const to = document.getElementById('to').value.trim(); if (!to) return document.getElementById('to').focus();
    const out = document.getElementById('planRes');
    out.innerHTML = `<div class="list" style="margin-top:12px">${skel(3)}</div>`;
    try {
      const p = await api(`/api/plan?to=${encodeURIComponent(to)}&depart=${encodeURIComponent(document.getElementById('dt').value)}`);
      const v = VERDICT[p.verdict] || VERDICT.inconnu;
      out.innerHTML = `<div class="list" style="margin-top:12px"><div class="verdict">
        <span class="pill ${v[1]}">${v[0]}</span><h3>${esc(nb(p.headline))}</h3>
        <div class="row3 stats" style="background:none;box-shadow:none;margin:10px -14px 0">
          <div><b>${fr(p.distance_km)}</b><span>km, ${dur(p.duration_min)}</span></div>
          <div><b>${fr(p.soc_target)} %</b><span>au départ</span></div>
          <div><b>${p.temp_c != null ? fr(p.temp_c) + '°' : '?'}</b><span>météo</span></div></div>${tightBox(p.tight, true)}</div>
        ${(p.stops.length ? p.stops : p.nearby_now).map(stationRow).join('')}</div>
        <ul class="reasons">${[...p.energy.explanation, ...p.advice].map(x => `<li>${esc(x)}</li>`).join('')}</ul>`;
      const all = [...p.stops, ...p.nearby_now];
      out.querySelectorAll('[data-st]').forEach(b => b.onclick = () => stationSheet(all.find(x => x.id_station === b.dataset.st)));
    } catch (e) { out.innerHTML = `<p class="note" role="alert">${esc(capitalize(e.message))}</p>`; }
  }));
  fillTrips();
  document.getElementById('addT').onclick = addTrip;
}
// « Ajouter » répond dès l'ouverture : il attend la semaine si elle n'est pas encore là, et la redemande si elle a échoué
const addTrip = run(async () => addTripSheet(await week.catch(() => { loadWeek(); return week; })));
function fillTrips() { loadWeek(); loadBrief(); loadPrograms(); }

// ---- les programmes (22/12/2026, d'après « Prépare ton départ » de My Renault) : une heure, des jours, la clim et la
// batterie voulues ; présentés comme les alarmes d'iOS. Rien n'est écrit dans la voiture.
const DAYS = ['lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi', 'dimanche'];
const clock = t => { const [h, m] = t.split(':').map(Number); return `${h} h${m ? ' ' + String(m).padStart(2, '0') : ''}`; };
function daysText(days) {
  const d = [...days].sort((a, b) => a - b), z = d[d.length - 1];
  if (!d.length) return 'Choisis au moins un jour.';
  if (d.length === 7) return 'Tous les jours';
  if (d.length === 2 && d[0] === 5 && z === 6) return 'Le week-end';
  if (d.length === 1) return `Le ${DAYS[z]}`;
  if (d.length > 2 && z - d[0] === d.length - 1) return `Du ${DAYS[d[0]]} au ${DAYS[z]}`;
  return capitalize(d.slice(0, -1).map(k => DAYS[k]).join(', ') + ` et ${DAYS[z]}`);
}

async function loadPrograms() {
  try { showPrograms(await api('/api/v1/programs')); } catch { /* la liste reste cachée */ }
}

function showPrograms(d) {
  const box = document.getElementById('progs');
  if (!box) return;
  document.getElementById('pgBlock').hidden = false;
  box.innerHTML = d.items.map(p => `<div class="row prog ${p.enabled ? '' : 'off'}"><button class="main" data-edit="${p.id}">
      <div class="big">${clock(p.time)}</div><div class="t wrap">${esc(p.title ? `${p.title}, ${p.days_text}` : capitalize(p.days_text))}</div>
      ${p.enabled && p.climate_note ? `<div class="s wrap">${esc(nb(p.climate_note))}</div>` : ''}
      ${p.enabled && p.soc ? `<div class="s wrap ${p.soc_ok === false ? 'bad' : ''}">${esc(nb(`${fr(p.soc)} % voulus. ${p.soc_note || ''}`))}</div>` : ''}</button>
      <label class="toggle"><input type="checkbox" data-on="${p.id}" ${p.enabled ? 'checked' : ''} aria-label="${esc(p.label)}"></label></div>`).join('')
    + (d.items.length < d.max ? `<button class="row" id="pgAdd"><div class="main"><div class="t">${d.items.length ? 'Ajouter un programme' : 'Créer un programme'}</div></div>${I.chev}</button>` : '');
  document.getElementById('pgNote').textContent = d.items.length ? ''
    : 'Une heure et des jours, par exemple 7 h 45 du lundi au vendredi : la voiture est à bonne température, avec la batterie que tu veux.';
  box.querySelectorAll('[data-edit]').forEach(b => b.onclick = () => programSheet(d, d.items.find(p => p.id === +b.dataset.edit)));
  box.querySelectorAll('[data-on]').forEach(i => flip(i, async on => showPrograms(await api(`/api/v1/programs/${i.dataset.on}`, { method: 'PUT', body: { enabled: on } })),
    on => on ? 'Programme activé' : 'Programme en pause'));
  document.getElementById('pgAdd')?.addEventListener('click', () => programSheet(d));
}

function programSheet(d, p = null, start = {}) {
  const s = p ? { ...p, days: new Set(p.days), temperature: p.temperature ?? d.target_temp_c, wants: p.soc != null, soc: p.soc ?? 50 }
    : { title: '', time: '07:45', days: new Set([0, 1, 2, 3, 4]), climate: d.climate_available, temperature: d.target_temp_c, wants: false, soc: 50, ...start };
  openSheet(`<h2 id="sheetTitle">${p ? 'Programme' : 'Nouveau programme'}</h2><p class="sub">La voiture prête à l'heure, les jours que tu choisis.</p><div id="pg"></div>`, b => {
    const box = b.querySelector('#pg');
    const draw = () => {
      const step = (id, text) => `<div class="row"><div class="main"><div class="t">${text}</div></div><span class="pm"><button data-dn="${id}" aria-label="Moins">−</button><button data-up="${id}" aria-label="Plus">+</button></span></div>`;
      const what = [
        s.climate && d.climate_available ? ['La clim part 10 à 30 min avant', `Selon le temps : seulement sous ${fr(d.heat_below_c)} °C ou au-dessus de ${fr(d.cool_above_c)} °C dehors.${d.notice_min ? ` Je te l'annonce ${d.notice_min} min avant, avec « Pas cette fois ».` : ''}`] : null,
        s.wants ? [`La recharge vise au moins ${fr(s.soc)} %`, `Si la batterie n'y est pas et que la voiture n'est pas branchée, ${d.evening_at ? `je te le rappelle la veille à ${clock(d.evening_at)}` : 'tu le vois ici'}.${d.limit && s.soc > d.limit ? ` La limite de charge est réglée à ${fr(d.limit)} % : monte-la avant de brancher.` : ''}`] : null].filter(Boolean);
      box.innerHTML = `
        <div class="list"><label class="row"><span class="main">Heure du départ</span><input class="field when" type="time" id="pt" value="${s.time}"></label></div>
        <div class="week" role="group" aria-label="Jours">${DAYS.map((n, k) => `<button data-k="${k}" class="${s.days.has(k) ? 'on' : ''}" aria-pressed="${s.days.has(k)}" aria-label="${n}">${n[0].toUpperCase()}</button>`).join('')}</div>
        <p class="note" style="margin-top:0">${daysText(s.days)}</p>
        <div class="list">
          ${d.climate_available ? `<label class="row toggle"><span class="main">Habitacle à bonne température</span><input type="checkbox" id="pc" ${s.climate ? 'checked' : ''}></label>${s.climate ? step('temperature', `${fr(s.temperature)} °C`) : ''}` : ''}
          <label class="row toggle"><span class="main">Batterie voulue</span><input type="checkbox" id="pb" ${s.wants ? 'checked' : ''}></label>${s.wants ? step('soc', `Au moins ${fr(s.soc)} %`) : ''}</div>
        <input class="field" id="pn" maxlength="60" placeholder="Nom, si tu veux (Travail, École)" aria-label="Nom" autocomplete="off" style="margin-top:14px" value="${esc(s.title)}">
        ${what.length ? `<label class="label">Ce qui se passe</label><div class="list">${what.map(([t, x]) => `<div class="row"><div class="main"><div class="t wrap">${nb(t)}</div><div class="s wrap">${nb(x)}</div></div></div>`).join('')}</div>` : ''}
        <p class="note">Une charge n'est jamais retardée. Rien n'est enregistré dans la voiture, et les programmes de My Renault restent à part.</p>
        <button class="btn primary wide" id="pgo" ${s.days.size && (s.climate || s.wants) ? '' : 'disabled'}>${p ? 'Enregistrer' : 'Ajouter ce programme'}</button>
        ${p?.climate_key ? `<button class="btn wide" id="psk" style="margin-top:10px">Pas de clim ${esc(p.next_text || 'cette fois')}</button>` : ''}
        ${p ? '<button class="btn wide ghost danger" id="pdel" style="margin-top:10px">Supprimer ce programme</button>' : ''}`;
      const keep = () => { s.title = box.querySelector('#pn').value; s.time = box.querySelector('#pt').value || s.time; };
      // redessiné, l'écran garde le focus où il était (clavier, lecteur d'écran)
      const spot = () => { const a = document.activeElement; if (!box.contains(a)) return null; const k = ['k', 'up', 'dn'].find(x => a.dataset[x]); return a.id ? '#' + a.id : k ? `[data-${k}="${a.dataset[k]}"]` : null; };
      const redraw = () => { keep(); const at = spot(); draw(); if (at) box.querySelector(at)?.focus({ preventScroll: true }); };
      box.querySelectorAll('[data-k]').forEach(x => x.onclick = () => { const k = +x.dataset.k; s.days.has(k) ? s.days.delete(k) : s.days.add(k); redraw(); });
      const pc = box.querySelector('#pc'); if (pc) pc.onchange = () => { s.climate = pc.checked; redraw(); };
      box.querySelector('#pb').onchange = e => { s.wants = e.target.checked; redraw(); };
      const lim = { temperature: [16, 26, 1], soc: [10, 100, 5] };
      const move = (id, k) => { const [lo, hi, st] = lim[id]; s[id] = Math.min(hi, Math.max(lo, s[id] + k * st)); redraw(); };
      box.querySelectorAll('[data-up]').forEach(x => x.onclick = () => move(x.dataset.up, 1));
      box.querySelectorAll('[data-dn]').forEach(x => x.onclick = () => move(x.dataset.dn, -1));
      box.querySelector('#pgo').onclick = run(async () => {
        keep();
        const r = await api('/api/v1/programs' + (p ? `/${p.id}` : ''), { method: p ? 'PUT' : 'POST', body: {
          title: s.title.trim(), time: s.time, days: [...s.days], climate: !!(s.climate && d.climate_available), temperature: s.temperature, soc: s.wants ? s.soc : null } });
        closeSheet(); showPrograms(r); return r;
      }, r => r.detail);
      const sk = box.querySelector('#psk');
      if (sk) sk.onclick = run(async () => { await api('/api/v1/climate/skip', { method: 'POST', body: { key: p.climate_key } }); closeSheet(); loadPrograms(); }, 'Pas cette fois. Le programme reprend au départ suivant.');
      const del = box.querySelector('#pdel');
      if (del) del.onclick = run(async () => { const r = await api(`/api/v1/programs/${p.id}`, { method: 'DELETE' }); closeSheet(); showPrograms(r); }, 'Programme supprimé');
    };
    draw();
  });
}

let week = null;   // la dernière lecture de la semaine, en cours ou finie
async function loadWeek() {
  asked.clear();
  let w;
  const my = week = api('/api/week');
  try { w = await my; } catch (e) { if (my !== week) return; const el = document.getElementById('trips'); if (el) el.innerHTML = failed(e); return; }
  const tl = document.getElementById('trips');
  if (!tl || my !== week) return;   // relue depuis : la dernière réponse seule compte
  const typed = [...tl.querySelectorAll('[data-addr]')].map(x => [x.dataset.addr, x.value, x === document.activeElement]);
  w.trips = w.trips.filter(t => !gone('/api/planned/' + t.pid));   // on vient de le supprimer, encore rattrapable
  CAL = w.calendar || null;
  const eveAt = w.trips.length && w.alerts?.eve_at ? w.alerts.eve_at.replace(/:00$/, ' h').replace(':', ' h ') : '';
  document.getElementById('calNote').textContent = (eveAt ? `${w.trips.every(t => t.reminded) ? 'Chaque trajet' : 'Un trajet noté ici'} t'est rappelé la veille à ${eveAt}, même si la batterie suffit. ` : '') + (CAL?.connected ? 'Ton calendrier « Charge Voiture » est relu toutes les 5 min : un trajet ajouté, déplacé ou supprimé dans Google Agenda se retrouve ici.' : '');
  const st = w.status || {};
  document.getElementById('wk').textContent = st.status === 'none' ? 'Rien de prévu cette semaine, c\'est noté.'
    : st.status === 'answered' ? 'Semaine renseignée.' : w.snooze_until ? `Question de la semaine reportée ${when(w.snooze_until)}.` : '';
  tl.innerHTML = w.trips.length ? w.trips.map(t => tripRow(t, true)).join('')
    : `<div class="empty"><b>Aucun grand trajet prévu.</b>Ajoute-le, ou dis-moi que la semaine est calme.${st.status ? '' : '<br><button class="btn small" id="none" style="margin-top:10px">Rien de prévu cette semaine</button>'}</div>`;
  for (const [uid, v, had] of typed) {   // une adresse en cours de frappe survit à la relecture
    const x = tl.querySelector(`[data-addr="${CSS.escape(uid)}"]`);
    if (x && v) x.value = v;
    if (x && had) x.focus();
  }
  tl.querySelectorAll('[data-del]').forEach(b => b.onclick = () => removeSoon(`Trajet « ${b.dataset.t} » supprimé`, '/api/planned/' + b.dataset.del, b.closest('.row'), () => { if (document.getElementById('trips')) { loadWeek(); loadBrief(); } }));
  const placeSet = (uid, body, msg) => run(async () => { await api('/api/agenda/place', { method: 'POST', body: { uid, ...body } }); asked.clear(); loadWeek(); }, msg)();
  tl.querySelectorAll('[data-place]').forEach(b => b.onclick = () => {
    const x = tl.querySelector(`[data-addr="${CSS.escape(b.dataset.place)}"]`), v = x.value.trim();
    if (v) placeSet(b.dataset.place, { where: v }, 'Adresse enregistrée'); else x.focus();
  });
  tl.querySelectorAll('[data-keep]').forEach(b => b.onclick = () => placeSet(b.dataset.keep, { where: b.dataset.guess }, 'C\'est noté'));
  tl.querySelectorAll('[data-ignore]').forEach(b => b.onclick = () => placeSet(b.dataset.ignore, { ignore: true }, 'Ignoré : ce n\'est pas un trajet'));
  document.getElementById('none')?.addEventListener('click', run(async () => { await api('/api/week/none', { method: 'POST' }); loadWeek(); }, 'Noté, bonne semaine'));
}

// ce qui se passe pour un trajet noté, dans tous les cas : seulement ce que le serveur enverra vraiment
function tripPromises(a, day, clim) {
  const rows = [['Noté dans Trajets', 'Il y reste jusqu\'au départ.']];
  if (clim?.auto && clim.available) rows.push(['Clim lancée avant le départ', `Mode auto : seulement sous ${fr(clim.heat_below_c)} °C ou au-dessus de ${fr(clim.cool_above_c)} °C dehors.`]);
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

// ajout d'un trajet : lieu, jour, moment, aller-retour. Rien ne se redessine sous le doigt : seules les puces, la date et ce qui
// est promis changent. Un lieu coché ou une adresse tapée, jamais les deux (revue du 23/12/2026 : le lieu coché l'emportait en
// silence sur l'adresse tapée ensuite).
function addTripSheet(w) {
  const sel = { where: null, day: w.days[0].date, slot: 'matin', rt: false };
  const last = new Date(); last.setDate(last.getDate() + 364);
  let clim = null;
  const pick = (k, list) => `<div class="chips">${list.map(([v, t]) => `<button class="chip" data-${k}="${esc(v)}" aria-pressed="false">${esc(t)}</button>`).join('')}</div>`;
  openSheet(`<h2 id="sheetTitle">Ajouter un grand trajet</h2><p class="sub">Je prépare la batterie.</p><div id="add">
      ${w.places.length ? pick('p', w.places.map(p => [p.name, p.name])) : ''}
      <input class="field" id="wh" placeholder="${w.places.length ? 'ou une adresse, une ville…' : 'Adresse, ville…'}" style="margin-top:10px" autocomplete="off" aria-label="Destination">
      <label class="label">Quel jour</label>${pick('d', w.days.map(d => [d.date, d.label]))}
      <label class="label" for="far">ou une date plus lointaine, jusqu'à un an</label>
      <input class="field" type="date" id="far" min="${w.days[0].date}" max="${ymd(last)}">
      <label class="label">Départ</label>${pick('s', w.slots.map(s => [s, s]))}
      <label class="toggle"><span>Aller-retour dans la journée, sans recharge sur place</span><input type="checkbox" id="rt"></label>
      <div id="sure"></div>
      <button class="btn primary wide" id="addGo" style="margin-top:18px">Ajouter ce trajet</button></div>`, b => {
    const add = b.querySelector('#add'), wh = add.querySelector('#wh'), far = add.querySelector('#far');
    const show = () => {
      add.querySelectorAll('[data-p]').forEach(x => press(x, x.dataset.p === sel.where));
      add.querySelectorAll('[data-d]').forEach(x => press(x, x.dataset.d === sel.day));
      add.querySelectorAll('[data-s]').forEach(x => press(x, x.dataset.s === sel.slot));
      const soon = w.days.some(d => d.date === sel.day);
      if (soon) far.value = ''; else if (far.value !== sel.day) far.value = sel.day;
      add.querySelector('#sure').innerHTML = tripPromises(w.alerts, sel.day, clim);
    };
    show();
    // la clim n'est promise que si le mode auto la lance vraiment
    api('/api/v1/climate').then(c => { clim = c; if (add.isConnected && add.querySelector('#sure')) show(); }).catch(() => {});
    add.querySelectorAll('[data-p]').forEach(x => x.onclick = () => { sel.where = sel.where === x.dataset.p ? null : x.dataset.p; if (sel.where) wh.value = ''; show(); });
    wh.oninput = () => { if (sel.where && wh.value.trim()) { sel.where = null; show(); } };
    add.querySelectorAll('[data-d]').forEach(x => x.onclick = () => { sel.day = x.dataset.d; show(); });
    add.querySelectorAll('[data-s]').forEach(x => x.onclick = () => { sel.slot = x.dataset.s; show(); });
    add.querySelector('#rt').onchange = e => { sel.rt = e.target.checked; };
    far.onchange = () => { sel.day = far.value || w.days[0].date; show(); };
    add.querySelector('#addGo').onclick = run(async () => {
      const typed = sel.where ? '' : wanted(wh, 'Choisis un lieu, ou écris une adresse');
      await api('/api/planned', { method: 'POST', body: { where: sel.where || typed, day: sel.day, slot: sel.slot, round_trip: sel.rt } });
      loadWeek(); loadBrief();
      if (!add.isConnected) return;
      if (!typed) { closeSheet(); return; }
      // une adresse tapée : lui donner un nom pour la prochaine fois
      add.innerHTML = `<label class="label" for="nm2">Donner un nom à ce lieu pour la prochaine fois ?</label>
        <div class="inline"><input class="field" id="nm2" placeholder="Chalet, chez Camille…"><button class="btn" id="nmGo">Enregistrer</button></div>
        <button class="btn wide ghost" style="margin-top:10px" id="nmNo">Plus tard</button>`;
      sheet.focus({ preventScroll: true });
      add.querySelector('#nmNo').onclick = () => closeSheet();
      add.querySelector('#nmGo').onclick = run(async () => {
        await api('/api/places', { method: 'POST', body: { name: wanted(add.querySelector('#nm2'), 'Indique un nom'), address: typed } });
        closeSheet();
      }, 'Lieu enregistré');
    }, 'Trajet ajouté');
  });
}

// ---------------------------------------------------------------- onglet Bilan
const MOIS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre'];
const thisMonth = () => ymd(new Date()).slice(0, 7);
let month = /^20\d\d-(0[1-9]|1[0-2])$/.test(qs.get('m') || '') && qs.get('m') <= thisMonth() ? qs.get('m') : thisMonth();
function shift(m, k) { let [y, mo] = m.split('-').map(Number); mo += k; if (mo < 1) { mo = 12; y--; } if (mo > 12) { mo = 1; y++; } return `${y}-${String(mo).padStart(2, '0')}`; }

async function viewBilan() {
  const [y, mo] = month.split('-').map(Number);
  view.innerHTML = `<div class="top"><div class="toprow"><h1>Bilan</h1>
      <div class="month"><button id="prev" aria-label="Mois précédent">${I.left}</button><button id="next" aria-label="Mois suivant" ${month >= thisMonth() ? 'disabled' : ''}>${I.right}</button></div></div>
    <div class="toprow"><p class="where mname">${MOIS[mo - 1]} ${y}</p>${carChip()}</div></div>
    <div id="bil"><div class="list" style="margin-top:26px">${skel(4)}</div></div>`;
  const go = (k, id) => { month = shift(month, k); viewBilan(); const b = document.getElementById(id); (b.disabled ? document.getElementById('prev') : b).focus({ preventScroll: true }); };
  document.getElementById('prev').onclick = () => go(-1, 'prev');
  document.getElementById('next').onclick = () => go(1, 'next');
  const box = document.getElementById('bil'), m = month;
  let r, rows;
  if (!home) await firstHome().catch(() => null);   // TTC ou hors taxe
  try {
    r = await api('/api/bilan?m=' + m);
    // les recharges du mois, choisies par le serveur ; un serveur d'avant le 24/12/2026 ne les donne pas : l'historique, à l'heure d'ici
    rows = r.charges || (await api('/api/charges/history?days=400')).filter(c => ymd(new Date(c.start_ts)).startsWith(m));
  } catch (e) { box.innerHTML = failed(e); return; }
  if (!box.isConnected) return;   // un autre mois, ou un autre onglet, a été demandé entre-temps
  const temps = r.by_temperature.filter(b => b.kwh_100 != null);
  const maxT = Math.max(...temps.map(b => b.kwh_100), 1);
  // tous les chiffres viennent du serveur : ce sont ceux de l'iPhone et du message du 1er, rien n'est recompté ici
  const eur = r.eur || (r.charges ? r.eur : null), n = r.sessions || 0, fast = rows.filter(c => c.fast).length, s = k => k > 1 ? 's' : '';
  const hero = eur != null ? `<b>${fr(net(eur), 0)}<small>${eurUnit()}</small></b><span>de recharge en ${MOIS[mo - 1]}${r.eur_kwh ? `, ${euros(r.eur_kwh)} le kWh à la borne` : ''}${r.unpriced ? `, hors ${r.unpriced} charge${s(r.unpriced)} au prix inconnu` : ''}${isHT() ? `<br>${fr(eur, 2)}\u00a0€\u00a0TTC, dont ${fr(eur - net(eur), 2)}\u00a0€ de TVA` : ''}</span>`
    : `<b>${fr(r.kwh_charged || 0)}<small>kWh</small></b><span>rechargés en ${MOIS[mo - 1]}, ${n} charge${s(n)} dont ${fast} rapide${s(fast)}</span>`;
  // ce qu'aurait coûté la même route en thermique : les deux phrases du serveur
  const fuel = r.fuel?.text ? `<section class="block"><div class="list"><div class="row"><div class="main"><div class="t wrap">${esc(nb(r.fuel.text))}</div>${r.fuel.mine ? `<div class="s">${esc(nb(r.fuel.mine))}</div>` : ''}</div></div></div></section>` : '';
  // seulement ce qu'on sait : un mois vide affichait « 0 kWh » et trois points d'interrogation (24/12/2026)
  const cells = [r.km && [fr(r.km), 'km relevés'], r.kwh_100 != null && [fr(r.kwh_100, 1), 'kWh/100 km'], r.eur_100km != null && [euros(r.eur_100km), 'aux 100 km']].filter(Boolean);
  box.innerHTML = `
    ${n || eur != null ? `<div class="hero-num">${hero}</div>` : ''}
    ${cells.length ? `<section class="block" style="margin-top:22px"><div class="stats">${cells.map(([v, k]) => `<div><b>${v}</b><span>${k}</span></div>`).join('')}</div></section>` : ''}${fuel}
    <section class="block"><header><h2>Recharges</h2><small>vues par la voiture</small></header>
      <div class="list" id="monthCharges">${rows.length ? rows.slice(0, 4).map(chargeRow).join('')
        + (rows.length > 4 ? `<button class="row" id="allCh"><div class="main"><div class="t">Les ${rows.length} recharges du mois</div></div>${I.down}</button>` : '')
        : `<div class="empty"><b>Aucune recharge connue ce mois-ci.</b><button class="btn small" id="imp" style="margin-top:10px">Importer l'historique de la voiture</button></div>`}</div></section>
    ${temps.length ? `<section class="block"><header><h2>Conso selon la température</h2><small>kWh aux 100 km</small></header><div class="bars">${temps.map(b => `<div class="bar"><span>${esc(b.label)}</span><i><b style="width:${b.kwh_100 / maxT * 100}%"></b></i><span>${fr(b.kwh_100, 1)}</span></div>`).join('')}</div></section>` : ''}
    ${r.good.length ? `<section class="block"><header><h2>Ce qui va bien</h2></header><div class="list">${r.good.map(g => `<div class="row"><span class="dot ok"></span><div class="main"><div class="t wrap">${esc(g)}</div></div></div>`).join('')}</div></section>` : ''}
    ${r.bad.length ? `<section class="block"><header><h2>À corriger</h2></header><div class="list">${r.bad.map(b => `<div class="row"><span class="dot warn"></span><div class="main"><div class="t wrap">${esc(b.what)}</div></div>${b.eur ? `<div class="end"><b>≈ ${euros(b.eur)}</b></div>` : ''}</div>`).join('')}</div></section>` : ''}
    ${r.calibration?.note ? `<p class="note">${esc(r.calibration.note)}</p>` : ''}
    <section class="block"><div class="list"><button class="row" id="csvCh"><div class="main"><div class="t">Exporter les recharges</div></div>${I.save}</button>
      <button class="row" id="csvTr"><div class="main"><div class="t">Exporter les trajets</div></div>${I.save}</button></div>
      <p class="note">Deux fichiers CSV, à ouvrir dans un tableur.</p></section>`;
  for (const [id, name] of [['csvCh', 'recharges.csv'], ['csvTr', 'trajets.csv']]) document.getElementById(id).onclick = run(() => download('/api/v1/export/' + name, 'electron-libre-' + name));   // le nom que lui donne le serveur
  document.getElementById('imp')?.addEventListener('click', run(async () => { const x = await api('/api/charges/import', { method: 'POST' }); viewBilan(); return x; }, x => `${x.imported} recharges importées`));
  const wire = () => document.querySelectorAll('#monthCharges [data-ts]').forEach(b => b.onclick = () => chargeSheet2(rows.find(x => x.start_ts === b.dataset.ts), viewBilan));
  wire();
  document.getElementById('allCh')?.addEventListener('click', () => { document.getElementById('monthCharges').innerHTML = rows.map(chargeRow).join(''); wire(); });
}

// un lien « Relier un navigateur » (#/relier?c=...) : la clé de ce navigateur, puis l'appli (9/12/2026) ; à l'ouverture de la page
// comme dans un onglet déjà ouvert, où le navigateur ne recharge rien (revue du 23/12/2026)
async function takeLink() {
  const code = pairCode(location.hash);
  history.replaceState(null, '', location.pathname);  // le code ne reste pas dans l'adresse
  // Ce navigateur a déjà une clé qui marche : le lien ne la remplace pas (le navigateur principal y perdrait son rôle,
  // même règle que `?token=`), et le code reste bon pour l'appareil à qui il était destiné.
  const works = () => api('/api/v1/devices').then(() => true, e => { if (e.status === 401) return false; throw e; });
  let why = 'Ce lien est incomplet : copie-le en entier.';
  try {
    if (TOKEN && await works()) { route(); return toast('Ce navigateur est déjà relié : ouvre ce lien dans l\'autre navigateur.'); }
    if (code) try { keep(await claimCode(code)); location.reload(); return; } catch (e) { why = e.message; }
    if (await works()) { route(); return toast(why, { bad: true }); }   // sur la machine du serveur, l'appli marche sans clé
  } catch (e) { route(); return oops(e); }
  askKey(why);
}
(async () => {
  if (isLink()) return takeLink();
  // à plusieurs voitures, l'appli s'ouvre sur le garage ; pas si un lien ou un rechargement vise déjà un écran
  const open = !chosen && /^(#\/?(voiture)?)?$/.test(location.hash);
  if (open && +stored(localStorage, 'nCars') > 1) { history.replaceState(null, '', '#/garage'); return route(); }
  route();
  await loadCars();
  if (cars.length > 1 && open && current === 'voiture') location.hash = '#/garage';
  else view.querySelectorAll('[data-chip]').forEach(x => { x.innerHTML = chipHtml(); });   // le bouton de la voiture, une fois son nom connu
})();
