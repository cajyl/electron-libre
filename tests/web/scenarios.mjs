// Scénarios de l'appli web, joués dans un vrai navigateur sans fenêtre (revue du 23/12/2026, constats 6.1 à 6.8, puis ce que
// le serveur donne de plus depuis : offres et téléphone d'une borne, favorite disparue, bilan, fichiers à exporter).
//
//   node tests/web/scenarios.mjs                  tout jouer (une à trois minutes)
//   node tests/web/scenarios.mjs 6.4 trajet       seulement ceux dont le titre contient un de ces mots
//   CODE=/autre/copie node tests/web/scenarios.mjs    les mêmes, contre le code d'un autre dossier
//   CAPTURES=/un/dossier node tests/web/scenarios.mjs     garder une image de chaque scénario à sa dernière étape
//
// Ce qu'il faut, rien de plus que ce qui est déjà sur la machine (ce n'est pas une dépendance du projet) :
//   Node 20, `playwright-core` (PLAYWRIGHT=/chemin/du/paquet, sinon cherché dans node_modules et le cache de npx),
//   un Chrome (CHROME=/chemin, sinon celui de Playwright, sinon celui installé), et le Python du projet
//   (PYTHON=/chemin, sinon .venv/bin/python).
//
// Chaque passage démarre ses propres serveurs, avec la voiture de démonstration et des bases neuves dans un dossier
// temporaire, effacées à la fin. Ces serveurs n'ont pas accès à Internet : les adresses, les bornes et la carte sont des
// réponses inventées ici. `pytest` ne ramasse pas ce fichier (il ne prend que les `test_*.py`).
import { createRequire } from 'node:module';
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:net';
import { homedir, tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = resolve(dirname(fileURLToPath(import.meta.url)), '../..');
const CODE = resolve(process.env.CODE || HERE);
const WAIT = 25000;   // large : la machine peut être très chargée

// ---------------------------------------------------------------- le navigateur
function playwright() {
  const req = createRequire(import.meta.url), npx = join(homedir(), '.npm/_npx');
  const tries = [process.env.PLAYWRIGHT, 'playwright-core', 'playwright',
    ...(existsSync(npx) ? readdirSync(npx).map(d => join(npx, d, 'node_modules/playwright-core')) : [])].filter(Boolean);
  for (const t of tries) try { return req(t); } catch { /* le suivant */ }
  console.error('playwright-core introuvable : indique son dossier dans PLAYWRIGHT.'); process.exit(2);
}
function chrome() {
  if (process.env.CHROME) return { executablePath: process.env.CHROME };
  for (const base of [join(homedir(), 'Library/Caches/ms-playwright'), join(homedir(), '.cache/ms-playwright')]) {
    if (!existsSync(base)) continue;
    for (const d of readdirSync(base).filter(x => x.startsWith('chromium_headless_shell-')).sort().reverse())
      for (const sub of readdirSync(join(base, d)))
        for (const exe of ['chrome-headless-shell', 'headless_shell'])
          if (existsSync(join(base, d, sub, exe))) return { executablePath: join(base, d, sub, exe) };
  }
  return { channel: 'chrome' };
}

// ---------------------------------------------------------------- les serveurs d'essai
const TMP = mkdtempSync(join(tmpdir(), 'electron-libre-web-'));
const running = [];
const freePort = () => new Promise(ok => { const s = createServer(); s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => ok(port)); }); });
async function serve(name, withKey) {
  const port = await freePort(), dir = join(TMP, name), base = `http://127.0.0.1:${port}`;
  mkdirSync(dir);
  writeFileSync(join(dir, 'config.yaml'), `data_dir: ${join(dir, 'data')}
timezone: Europe/Paris
vehicle: {provider: demo}
home: {address: "12 rue de la Gare, 38000 Grenoble", lat: 45.1885, lon: 5.7245}
api: {host: 127.0.0.1, port: ${port}, local_without_key: ${!withKey}}
`);
  const py = process.env.PYTHON || [CODE, HERE].map(d => join(d, '.venv/bin/python')).find(existsSync) || 'python3';
  const p = spawn(py, ['-m', 'chargeplan.cli', '-c', join(dir, 'config.yaml'), 'serve', '--no-jobs'], { cwd: dir, stdio: ['ignore', 'pipe', 'pipe'],
    // un relais qui n'existe pas : aucun appel de ces serveurs ne sort de la machine
    env: { ...process.env, PYTHONPATH: CODE, PYTHONDONTWRITEBYTECODE: '1', HTTPS_PROXY: 'http://127.0.0.1:9', HTTP_PROXY: 'http://127.0.0.1:9', NO_PROXY: '127.0.0.1,localhost' } });
  let log = '';
  p.stdout.on('data', d => { log += d; }); p.stderr.on('data', d => { log += d; });
  running.push(p);
  for (let i = 0; i < 240; i++) {
    if (p.exitCode != null) break;
    if (await fetch(base + '/').then(r => r.ok).catch(() => false)) return base;
    await new Promise(r => setTimeout(r, 250));
  }
  throw new Error(`le serveur d'essai « ${name} » n'a pas démarré :\n${log.slice(-1500)}`);
}
const post = async (base, path, body, key) => {
  const r = await fetch(base + path, { method: 'POST', headers: { 'Content-Type': 'application/json', ...(key ? { Authorization: 'Bearer ' + key } : {}) }, body: JSON.stringify(body || {}) });
  if (!r.ok) throw new Error(`${path} : ${r.status} ${(await r.text()).slice(0, 200)}`);
  return r.json();
};
const read = (base, path) => fetch(base + path).then(r => r.json());

// ---------------------------------------------------------------- les outils des scénarios
const until = async (what, fn, ms = WAIT) => {
  const t0 = Date.now(); let last;
  while (Date.now() - t0 < ms) { try { last = await fn(); if (last) return last; } catch (e) { last = e.message; } await new Promise(r => setTimeout(r, 150)); }
  throw new Error(`${what} : toujours pas après ${Math.round(ms / 1000)} s`);
};
const must = (ok, what) => { if (!ok) throw new Error(what); };
const json = (body, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) });
const words = p => p.locator('#view').innerText().then(t => t.replace(/\s+/g, ' ').trim());
const battery = p => until('la batterie à l\'écran', () => p.locator('#socN').innerText({ timeout: 500 }).then(t => /^\d+$/.test(t)));
// deux bornes inventées, avec ce que l'appli lit d'une borne
const stationAt = (id, name, km) => ({ id_station: id, name, address: '1 place du Marché, Valmont', lat: 45.19, lon: 5.73, distance_km: km, mode: 'DC', announced_kw: 50, minutes: 40,
  open: true, eur: 12, eur_kwh: 0.4, soc_from: 40, soc_to: 80, hours: '24/7', price: { eur_kwh_affiche: 0.4, notes: [] }, realtime: { total: 1, free: 1 },
  reliability: { score: 80, label: 'fiable', usable: true, reasons: [] }, groups: [{ dc: true, state: 'libre', free: 1, text: '50 kW continu', label: 'libre', note: null }] });
const FAVS = { items: [{ ...stationAt('ESSAI1', 'Les Granges', 0.4), rank: 1 }], far: [], dyn_age_min: 1, stale: false };
const NEAR = [stationAt('ESSAI2', 'Valmont, parking de la halle', 0.8)];
const withStations = async p => { await p.route('**/api/favorites', r => r.fulfill(json(FAVS))); await p.route('**/api/chargers/near**', r => r.fulfill(json(NEAR))); };

// ---------------------------------------------------------------- les scénarios
// `open(clé, options)` : une page neuve, comme un téléphone ; `free` : serveur « cette machine sans clé » ; `locked` : avec clé
const SCENARIOS = [
  ['6.1 Rappel de la seconde voiture : tout part vers elle, et la page dit laquelle', async ({ open, free }) => {
    const p = await open(), sent = [];
    const inTwo = new Date(Date.now() + 2 * 36e5).toISOString();
    await p.route('**/api/**', r => {
      const q = r.request(), path = new URL(q.url()).pathname;
      if (path !== '/api/v1/cars') sent.push([q.method(), path, q.headers()['x-voiture'] || 'aucune']);
      if (path === '/api/v1/cars') return r.fulfill(json({ max: 6, cars: [{ id: 1, name: 'Citadine' }, { id: 2, name: 'Break' }] }));
      if (path === '/api/reminders') return r.fulfill(json({ key: 'sess1:ask', title: 'Ça charge', body: 'Borne de Valmont', due: inTwo, kind: 'session', sid: 1, open: true, eta_target: inTwo, target_soc: 80, can_limit: true }));
      return r.fulfill(json(path === '/api/vehicle/limit' ? { limit: 80 } : { at: inTwo }));
    });
    await p.goto(free + '/rappel?key=sess1%3Aask&voiture=2');
    await p.locator('#limit').click({ timeout: WAIT });
    await until('la limite envoyée', () => sent.some(x => x[1] === '/api/vehicle/limit'));
    await until('le nom de la voiture en tête', () => p.locator('body').innerText().then(t => t.includes('Break')), 5000);
    await p.locator('.slot').first().click();
    await until('le rappel envoyé', () => sent.some(x => x[1] === '/api/session/remind'));
    const lost = sent.filter(x => x[2] !== '2');
    must(!lost.length, `parti vers la mauvaise voiture : ${lost.map(x => x.slice(0, 2).join(' ')).join(', ')}`);
  }],

  ['6.2 Clé refusée : l\'écran pour se relier reste, d\'un onglet à l\'autre', async ({ open, locked }) => {
    const p = await open('el_cle-qui-a-ete-retiree'), refused = [];
    p.on('response', r => { if (r.url().includes('/api/') && [401, 429].includes(r.status())) refused.push(r.url()); });
    await p.goto(locked + '/');
    await p.locator('#linkIn').waitFor({ timeout: WAIT });
    must(refused.length <= 2, `${refused.length} requêtes refusées à l'ouverture`);
    const before = refused.length;
    for (const tab of ['trajets', 'bilan', 'plus', 'bornes', 'voiture']) {
      await p.locator(`.tabs a[data-tab=${tab}]`).click(); await p.waitForTimeout(700);
      must(await p.locator('#linkIn').isVisible(), `onglet ${tab} : l'écran pour se relier a disparu (« ${(await words(p)).slice(0, 80)} »)`);
    }
    must(refused.length === before, `${refused.length - before} requêtes de plus avec une clé déjà refusée`);
  }],

  ['6.2 bis Trop d\'essais ratés : le même écran, avec le délai', async ({ open, locked }) => {
    const p = await open('el_cle-qui-a-ete-retiree');
    await p.route('**/api/**', r => r.request().url().endsWith('/welcome') ? r.continue() : r.fulfill(json({ detail: 'trop d\'essais de clé ratés : réessaie dans quelques minutes' }, 429)));
    await p.goto(locked + '/#/plus');
    await p.locator('#linkIn').waitFor({ timeout: WAIT });
    must(/quelques minutes/.test(await words(p)), 'le délai n\'est pas dit');
  }],

  ['6.3 cdnjs muet : la batterie s\'affiche, Bornes garde ses listes et dit que la carte manque', async ({ open, free }) => {
    const p = await open(null, { cdn: () => {} });   // jamais de réponse
    await withStations(p);
    await p.goto(free + '/', { waitUntil: 'commit' });
    await battery(p);
    await p.evaluate(() => { location.hash = '#/bornes'; });
    await until('la favorite', () => p.locator('#favs').innerText().then(t => t.includes('Les Granges')));
    await until('les bornes autour', () => p.locator('#nearby').innerText().then(t => t.includes('Valmont')));
    await until('le mot sur la carte', () => p.locator('#mmsg').innerText().then(t => /carte/i.test(t) && /répond pas/.test(t)));
    await p.locator('#favs [data-st]').click();
    await until('la fiche de la borne', () => p.locator('#sheetTitle').innerText().then(t => t.includes('Les Granges')));
  }],

  ['6.3 bis cdnjs refusé : Bornes sans erreur, et la carte se redemande', async ({ open, free }) => {
    let asked = 0;
    const p = await open(null, { cdn: r => { asked++; return r.abort(); } });
    await withStations(p);
    await p.goto(free + '/#/bornes');
    await until('la favorite', () => p.locator('#favs').innerText().then(t => t.includes('Les Granges')));
    await until('le mot sur la carte', () => p.locator('#mmsg').innerText().then(t => /carte/i.test(t)));
    const n = asked;
    await p.locator('#mmsg button').click();
    await until('une nouvelle demande', () => asked > n);
    must(!p.crashes.length, `erreurs : ${p.crashes.join(' | ')}`);
  }],

  ['6.4 Serveur arrêté à l\'ouverture, puis revenu : la batterie arrive sans rien toucher', async ({ open, free }) => {
    const p = await open(); let down = true;
    await p.route('**/api/**', r => down ? r.abort('connectionrefused') : r.continue());
    await p.goto(free + '/');
    await until('le mot « ne répond pas »', () => words(p).then(t => /ne répond pas|injoignable/i.test(t)));
    down = false;
    await battery(p);
  }],

  ['6.4 bis Serveur muet : l\'appli le dit, et « Réessayer » suffit', async ({ open, free }) => {
    const p = await open(); let mute = true;
    await p.route('**/api/**', r => mute ? undefined : r.continue());
    await p.goto(free + '/');
    await until('le mot « ne répond pas »', () => words(p).then(t => /ne répond pas|injoignable/i.test(t)), 30000);
    mute = false;
    await p.getByRole('button', { name: 'Réessayer' }).click({ timeout: 3000 });
    await battery(p);
  }],

  ['6.4 ter Une requête restée muette ne bloque pas les suivantes', async ({ open, free }) => {
    const p = await open(); let mute = false, asked = 0;
    await p.clock.install();
    await p.route('**/api/home', r => { asked++; return mute ? undefined : r.continue(); });
    await p.goto(free + '/');
    await battery(p);
    mute = true; const before = asked;
    await p.clock.fastForward(61000);
    await until('le relevé suivant', () => asked > before);
    mute = false; const stuckAt = asked;
    for (let i = 0; i < 4 && asked === stuckAt; i++) { await p.clock.fastForward(61000); await p.waitForTimeout(500); }
    must(asked > stuckAt, 'plus aucun relevé après une requête muette');
  }],

  ['6.5 Lien « Relier un navigateur » collé dans l\'onglet déjà ouvert', async ({ open, locked, owner }) => {
    const pair = await post(locked, '/api/v1/pairing', { origin: locked }, owner);
    const p = await open();
    await p.goto(locked + '/');
    await p.locator('#linkIn').waitFor({ timeout: WAIT });
    await p.evaluate(h => { location.hash = h; }, new URL(pair.web_url).hash);   // comme coller l'adresse dans la barre
    await until('la clé de ce navigateur', () => p.evaluate(() => !!localStorage.getItem('cp_token')));
    await until('l\'appli reliée', () => p.locator('.tabs').isVisible().then(async v => v && !(await p.locator('#linkIn').isVisible())));
    must(!(await p.evaluate(() => location.href)).includes('relier'), 'le code est resté dans l\'adresse');
  }],

  ['6.6 Deux touches sur « Ajouter ce trajet » : un seul trajet', async ({ open, free }) => {
    const p = await open(), sent = [];
    await p.route('**/api/planned', async r => { sent.push(r.request().postDataJSON()); await new Promise(ok => setTimeout(ok, 1200)); await r.fulfill(json({ id: 1 })).catch(() => {}); });
    await p.goto(free + '/#/trajets');
    await p.locator('#addT').click({ timeout: WAIT });
    await p.locator('#add [data-p="Chalet"]').click();
    await p.evaluate(() => { const b = document.getElementById('addGo'); b.click(); b.click(); });
    await p.locator('#addGo').click({ timeout: 800, force: true }).catch(() => {});
    await until('la feuille refermée', () => p.locator('#sheet').isHidden());
    must(sent.length === 1, `${sent.length} trajets envoyés`);
  }],

  ['6.6 bis Trajet déjà noté : le serveur le dit, la feuille reste ouverte', async ({ open, free }) => {
    const p = await open(), detail = 'Ce trajet est déjà noté';
    await p.route('**/api/planned', r => r.fulfill(json({ detail }, 409)));
    await p.goto(free + '/#/trajets');
    await p.locator('#addT').click({ timeout: WAIT });
    await p.locator('#add [data-p="Chalet"]').click();
    await p.locator('#addGo').click();
    await until('le message', () => p.locator('#toast.show').innerText({ timeout: 500 }).then(t => t.includes(detail)));
    must(await p.locator('#addGo').isEnabled() && await p.locator('#sheet').isVisible(), 'la feuille s\'est fermée ou le bouton est resté bloqué');
  }],

  ['6.7 Un lieu coché, puis une adresse tapée : c\'est l\'adresse qui part', async ({ open, free }) => {
    const p = await open(), sent = [];
    await p.route('**/api/planned', r => { sent.push(r.request().postDataJSON()); return r.fulfill(json({ id: 1 })); });
    await p.goto(free + '/#/trajets');
    await p.locator('#addT').click({ timeout: WAIT });
    const chip = p.locator('#add [data-p="Chalet"]'), field = p.locator('#wh');
    await chip.click(); await field.fill('Valmont');
    must(!(await chip.getAttribute('class')).includes('on'), 'le lieu reste coché pendant qu\'on tape une adresse');
    await p.locator('#addGo').click();
    await until('l\'envoi', () => sent.length);
    must(sent[0].where === 'Valmont', `envoyé vers « ${sent[0].where} »`);
  }],

  ['6.7 bis Une adresse tapée, puis un lieu coché : le champ se vide', async ({ open, free }) => {
    const p = await open();
    await p.goto(free + '/#/trajets');
    await p.locator('#addT').click({ timeout: WAIT });
    await p.locator('#wh').fill('Valmont'); await p.locator('#add [data-p="Chalet"]').click();
    must(await p.locator('#wh').inputValue() === '', 'l\'adresse reste écrite à côté du lieu coché');
  }],

  ['6.8 Serveur ouvert en http : le lien à copier se lit, et aucun message en anglais', async ({ open, locked, owner }) => {
    const p = await open(owner), base = locked.replace('127.0.0.1', 'maison.test');   // hors https : pas de presse-papiers
    await p.goto(base + '/#/plus/appareils');
    await p.locator('#addWeb').click({ timeout: WAIT });
    await p.locator('#copyLink').waitFor({ timeout: WAIT });
    must(await p.evaluate(() => !navigator.clipboard), 'le presse-papiers existe : l\'essai ne prouve rien');
    const seen = () => p.evaluate(() => [...document.querySelectorAll('#qr input, #qr textarea')].some(x => /#\/relier\?c=[\w-]{10,}/.test(x.value) && x.offsetWidth > 100));
    must(await seen(), 'le lien n\'est écrit nulle part');
    await p.locator('#copyLink').click();
    const said = await until('un message', () => p.locator('#toast.show').innerText({ timeout: 500 }));
    must(!/undefined|Cannot|clipboard/i.test(said), `message : « ${said} »`);
  }],

  ['7.1 Fiche d\'une borne : offres, assistance et avis, jamais une adresse douteuse', async ({ open, free }) => {
    const p = await open(), night = '0,29 €/kWh de 22 h à 8 h par l\'appli de Valmont, jusqu\'au 31/12/2026';
    const good = { ...stationAt('ESSAI1', 'Les Granges', 0.4), rank: 1, phone: '+33123456789', phone_label: '01 23 45 67 89', reviews_url: 'https://www.google.com/maps/search/?api=1&query=45.19,5.73',
      offers: [{ label: 'Nuit', text: night, now: false, url: null }, { label: 'Abonnés', text: '0,25 €/kWh avec l\'abonnement', now: true, url: 'https://exemple.test/offre' }] };
    const bad = { ...stationAt('ESSAI2', 'Valmont, parking de la halle', 0.8), phone: '+33;ext=1<b>', reviews_url: 'javascript:alert(1)', offers: [{ label: 'Piège', text: 'texte seul', now: true, url: 'http://exemple.test/' }] };
    await p.route('**/api/favorites', r => r.fulfill(json({ ...FAVS, items: [good] })));
    await p.route('**/api/chargers/near**', r => r.fulfill(json([bad, stationAt('ESSAI3', 'Les Granges, mairie', 0.9), { ...stationAt('ESSAI4', 'Les Granges, école', 1), eur: 0, eur_kwh: 0 }])));
    await p.goto(free + '/#/bornes');
    const sheet = p.locator('#sheet'), flat = async () => (await sheet.innerText()).replace(/\s+/g, ' ');
    const show = async sel => { await p.locator(sel).evaluate(b => b.click()); await sheet.locator('#sheetTitle').waitFor(); return flat(); };
    const t = await show('#favs [data-st]');
    must(t.includes(night) && t.includes('avec l\'abonnement'), `offres absentes : « ${t.slice(0, 200)} »`);
    must(await sheet.locator('.offer.dim').count() === 1, 'l\'offre qui ne vaut pas maintenant n\'est pas atténuée');
    must(await sheet.locator('a[href="tel:+33123456789"]').count() === 1 && t.includes('Appeler l\'assistance') && t.includes('01 23 45 67 89'), 'numéro absent');
    const rev = sheet.locator('a', { hasText: 'Voir les avis' });
    must(await rev.getAttribute('target') === '_blank' && await rev.getAttribute('rel') === 'noopener noreferrer', 'avis : lien mal protégé');
    if (process.env.CAPTURES) await p.screenshot({ path: join(process.env.CAPTURES, '7.1-offres.png') });
    await p.locator('#sheetX').click(); await until('la fiche fermée', () => sheet.isHidden());
    const u = await show('#nearby [data-st=ESSAI2]');
    must(u.includes('texte seul') && !await sheet.locator('a[href^="tel:"], a[href^="javascript:"], a[href^="http:"]').count(), 'une adresse douteuse est devenue un lien');
    await p.locator('#sheetX').click(); await until('la fiche fermée', () => sheet.isHidden());
    must(!/assistance|avis|undefined/.test(await show('#nearby [data-st=ESSAI3]')), 'une borne sans ces champs montre des lignes vides');
    await p.locator('#sheetX').click(); await until('la fiche fermée', () => sheet.isHidden());
    must((await p.locator('#nearby [data-st=ESSAI4]').innerText()).includes('Gratuite'), 'liste : une borne gratuite affiche 0,00 €/kWh');
    const g = await show('#nearby [data-st=ESSAI4]');
    must(g.includes('Gratuite') && !g.includes('0,00'), `fiche d'une borne gratuite : « ${g.slice(0, 200)} »`);
  }],

  ['7.8 Vérifier maintenant : la fiche et la liste relisent la borne, une panne se dit', async ({ open, free }) => {
    const p = await open(); let asked = 0, down = false, taken = false;
    const now = s => ({ ...s, groups: [{ dc: true, state: taken ? 'occupe' : 'libre', free: taken ? 0 : 1, text: '50 kW continu', label: taken ? 'occupée' : 'libre', note: null }] });
    await p.route('**/api/favorites', r => r.fulfill(json({ ...FAVS, items: FAVS.items.map(now), dyn_age_min: asked && !down ? 0 : 4 })));
    await p.route('**/api/chargers/near**', r => r.fulfill(json([...FAVS.items, ...NEAR].map(now))));
    await p.route('**/api/v1/chargers/refresh', r => {
      asked++;
      if (down) return r.fulfill(json({ detail: 'La base nationale des bornes ne répond pas : l\'état affiché date d\'il y a 4 min.' }, 503));
      taken = true; return r.fulfill(json({ refreshed: true, age_min: 0 }));
    });
    await p.goto(free + '/#/bornes');
    const age = p.locator('#favAge'), sheet = p.locator('#sheet');
    await until('l\'âge de l\'état', () => age.innerText().then(t => t.includes('il y a 4 min')));
    must((await age.boundingBox()).height >= 44, 'le bouton fait moins de 44 points');
    await p.locator('#favs [data-st]').evaluate(b => b.click());
    await until('la borne libre', () => sheet.innerText().then(t => /libre/i.test(t)));
    await sheet.getByRole('button', { name: 'Vérifier maintenant' }).click();
    await until('la fiche à jour', () => sheet.innerText().then(t => /occupée/i.test(t) && t.includes('Vérifié à l\'instant')));
    must(asked === 1, `${asked} relectures pour un appui`);
    if (process.env.CAPTURES) await p.screenshot({ path: join(process.env.CAPTURES, '7.8-fiche.png') });
    await p.locator('#sheetX').click(); await until('la fiche fermée', () => sheet.isHidden());
    await until('la liste à jour', () => p.locator('#favs').innerText().then(t => t.includes('Les Granges') && !/libre/i.test(t)));
    await until('à l\'instant', () => age.innerText().then(t => t.includes('à l\'instant')));
    down = true; await age.click();
    await until('la panne dite', () => p.locator('body').innerText().then(t => t.includes('ne répond pas')));
    await until('le bouton de nouveau prêt', async () => await age.getAttribute('aria-busy') === null, 5000);
    must(asked === 2, `${asked} relectures pour deux appuis`);
  }],

  ['7.2 Favorite sortie de la base nationale : dite, et retirée d\'un appui', async ({ open, free }) => {
    const p = await open(), sent = []; let gone = [{ id_station: 'PERDUE/1', rank: 2, name: 'Valmont, ancienne gare' }];
    await p.route('**/api/favorites**', r => {
      if (r.request().method() !== 'DELETE') return r.fulfill(json({ ...FAVS, gone }));
      sent.push(new URL(r.request().url()).pathname); gone = []; return r.fulfill(json({ ESSAI1: 1 }));
    });
    await p.goto(free + '/#/bornes');
    await until('la ligne', () => p.locator('#favs').innerText().then(t => t.includes('ancienne gare') && t.includes('N\'est plus dans la base nationale')));
    await p.locator('#favs').getByRole('button', { name: 'Retirer' }).click();
    await until('la ligne partie', () => p.locator('#favs').innerText().then(t => !t.includes('ancienne gare') && t.includes('Les Granges')));
    must(sent.join() === '/api/favorites/PERDUE%2F1', `envoyé : ${sent.join()}`);
  }],

  ['7.3 Bilan : les chiffres du serveur, tels quels', async ({ open, free }) => {
    const p = await open(), asked = [];
    const charge = (start_ts, kwh, paid_eur, station_name) => ({ start_ts, end_ts: start_ts, soc_start: 30, soc_end: 60, kwh, minutes: 60, avg_kw: kwh, kind: 'lente', fast: false, station_name, paid_eur, est_eur: null });
    // la première est du 1er décembre à 0 h 30 ici, donc du 30 novembre en heure universelle
    const charges = [charge('2026-12-08T18:00:00+00:00', 20, 5, 'Les Granges'), charge('2026-11-30T23:30:00+00:00', 10, null, 'Valmont')];
    await p.route('**/api/charges/history**', r => { asked.push('historique'); return r.fulfill(json([])); });
    await p.route('**/api/bilan**', r => r.fulfill(json({ month: '2026-12', km: 1234, kwh_100: 17.8, sessions: 7, kwh_charged: 160.4, eur: 43.21, eur_kwh: 0.27, unpriced: 2, eur_100km: 3.5, charges,
      fuel: { eur: 90, saved_eur: 46.79, text: 'La même route aurait coûté environ 90 € d\'essence', mine: 'La tienne : 43 €, soit 47 € de moins' }, by_temperature: [], good: [], bad: [], calibration: null })));
    await p.goto(free + '/?m=2026-12#/bilan');
    const t = await until('le coût du mois', () => words(p).then(t => t.includes('de recharge en décembre') && t));
    for (const x of ['43€', '0,27 € le kWh', 'hors 2 charges au prix inconnu', '1 234', '17,8', '3,50 €', 'aux 100 km', 'mar. 1, 0 h 30', 'Valmont', 'La même route aurait coûté environ 90 € d\'essence', 'La tienne : 43 €, soit 47 € de moins'])
      must(t.replace(/\s/g, '').includes(x.replace(/\s/g, '')), `« ${x} » n'est pas à l'écran : ${t.slice(0, 420)}`);
    must(!asked.length, 'la page recompte à partir de l\'historique');
  }],

  ['7.5 Bilan : un mois sans rien ne montre ni zéro ni point d\'interrogation', async ({ open, free }) => {
    const p = await open(); let km = 0;
    await p.route('**/api/bilan**', r => r.fulfill(json({ month: '2026-01', km, kwh_100: null, sessions: 0, kwh_charged: 0, eur: null, eur_kwh: null, unpriced: 0, eur_100km: null, charges: [], fuel: null, by_temperature: [], good: [], bad: [], calibration: null })));
    await p.goto(free + '/?m=2026-01#/bilan');
    let t = await until('le mois vide', () => words(p).then(t => t.includes('Aucune recharge connue ce mois-ci') && t));
    must(!t.includes('?') && !t.includes('0 kWh') && !t.includes('km relevés'), `du vide chiffré : ${t.slice(0, 300)}`);
    km = 412;   // de la route, sans recharge : le seul chiffre connu, seul
    await p.reload();
    t = await until('les kilomètres', () => words(p).then(t => t.includes('km relevés') && t));
    must(t.includes('412') && !t.includes('?') && !t.includes('kWh/100'), `des cases vides : ${t.slice(0, 300)}`);
  }],

  ['7.6 Trajet serré : la liste dit ce que chaque geste rapporte', async ({ open, free }) => {
    const p = await open(), tomorrow = new Date(Date.now() + 864e5), day = new Date(tomorrow - tomorrow.getTimezoneOffset() * 6e4).toISOString().slice(0, 10);
    const { soc } = (await read(free, '/api/home')).car;
    const km = (soc - 17) * 1.92;   // à vol d'oiseau : de quoi arriver vers 17 % avec la voiture de démonstration, en hiver
    await post(free, '/api/places', { name: 'Refuge', address: 'Les Granges', lat: 45.1885 + km / 111, lon: 5.7245 });
    const { id } = await post(free, '/api/planned', { where: 'Refuge', day, time: '09:00' });
    try {
      await p.goto(free + '/#/trajets');
      await p.locator('#trips details.tight summary').first().click({ timeout: WAIT });
      const t = await words(p);
      must(/Si tu es juste \+\d+ points/.test(t) && t.includes('110 km/h') && t.includes('au lieu de'), `à l'écran : « ${t.slice(0, 500)} »`);
    } finally { await fetch(free + '/api/planned/' + id, { method: 'DELETE' }).catch(() => {}); }
  }],

  ['7.7 Événement sans heure : la liste dit le jour, jamais une heure supposée', async ({ open, free }) => {
    const p = await open(), day = new Date(Date.now() + 3 * 864e5);
    day.setHours(9, 0, 0, 0);
    await p.route('**/api/week*', async r => {
      const res = await r.fetch(), w = await res.json();
      w.trips = [{ source: 'agenda', uid: 'j1', id: 'j1:aller', title: 'Séjour aux Granges', leg: 'aller', stay: { nights: 3 }, all_day: true, depart: day.toISOString(),
        distance_km: 140, round_trip: false, verdict: 'ok', headline: 'Batterie suffisante.', soc_before: 85, soc_after: 43, soc_needed: 58, counted: [] }];
      await r.fulfill({ response: res, json: w });
    });
    await p.goto(free + '/#/trajets');
    await p.locator('#trips .row.trip').first().waitFor({ timeout: WAIT });
    const t = await p.locator('#trips .row.trip').first().innerText();
    must(t.includes('heure non précisée') && !/9\s?h/.test(t), `à l'écran : « ${t} »`);
  }],

  ['7.4 Exporter : le fichier arrive, la clé dans l\'en-tête et pas dans l\'adresse', async ({ open, locked, owner }) => {
    const p = await open(owner), seen = []; let known = true;
    await p.route('**/api/v1/export/**', r => { seen.push([r.request().url(), r.request().headers().authorization || '']); return known ? r.fulfill({ status: 200, contentType: 'text/csv; charset=utf-8', body: 'date;kWh\n08/12/2026;20,0\n' }) : r.fulfill(json({ detail: 'Not Found' }, 404)); });
    await p.goto(locked + '/#/bilan');
    for (const [name, file] of [['Exporter les recharges', 'electron-libre-recharges.csv'], ['Exporter les trajets', 'electron-libre-trajets.csv']]) {
      const got = p.waitForEvent('download', { timeout: WAIT }).catch(() => null);
      await p.getByRole('button', { name }).click({ timeout: WAIT });
      must((await got)?.suggestedFilename() === file, `${file} n'est pas arrivé`);
    }
    must(seen.length === 2 && seen.every(([u, a]) => a.startsWith('Bearer ') && !u.includes('?')), 'la clé manque, ou est passée dans l\'adresse');
    known = false;
    await p.getByRole('button', { name: 'Exporter les trajets' }).click();
    await until('le mot d\'un serveur plus ancien', () => p.locator('#toast.show').innerText({ timeout: 500 }).then(t => t.includes('mets-le à jour')));
  }],

  ['10.6 Sources et licences : chaque source avec sa licence, ouverte à part', async ({ open, free }) => {
    const p = await open();
    await p.goto(free + '/#/plus');
    await p.getByText('Sources et licences').click();
    await p.getByRole('heading', { name: 'Sources et licences' }).waitFor();
    await p.locator('#pg a').first().waitFor();
    for (const n of ['OpenStreetMap', 'Open-Meteo', 'QualiCharge', 'renault-api']) must(await p.getByRole('link', { name: n, exact: true }).count() === 1, `${n} manque`);
    const out = await p.locator('#pg a').evaluateAll(l => l.map(a => [a.protocol, a.target, a.rel]));
    must(out.length >= 20 && out.every(([x, t, r]) => x === 'https:' && t === '_blank' && r.includes('noopener')), 'un lien mal ouvert');
    await p.route('**/api/v1/sources', r => r.fulfill({ status: 404, contentType: 'application/json', body: '{"detail":"Not Found"}' }));
    await p.goto(free + '/#/plus'); await p.getByText('Sources et licences').click();
    await p.getByText('mets ton serveur à jour').waitFor();
  }],

  // ---- contre-relecture du 24/12/2026 : ce qu'on refait dans les six secondes d'« Annuler »
  ['11.1 Lieu supprimé puis ressaisi aussitôt : il reste chez le serveur et à l\'écran', async ({ open, free }) => {
    const p = await open(), names = async () => (await read(free, '/api/places')).map(x => x.name);
    await post(free, '/api/places', { name: 'Atelier', address: 'ancienne adresse', lat: 45.1, lon: 5.7 });
    await p.goto(free + '/#/plus/lieux');
    await p.locator('[data-x="Atelier"]').click();
    await p.locator('#pn').fill('Atelier'); await p.locator('#pa').fill('45.2,5.8'); await p.locator('#pGo').click();
    await until('« Lieu enregistré »', () => p.locator('#toast').innerText().then(t => t.includes('Lieu enregistré')));
    await p.waitForTimeout(7000);
    must((await names()).includes('Atelier'), 'le lieu qu\'on vient d\'enregistrer a été effacé');
    await p.locator('[data-x="Atelier"]').click();     // supprimé, puis un autre ajouté : il ne revient pas
    await p.locator('#pn').fill('Neuf'); await p.locator('#pa').fill('45.3,5.9'); await p.locator('#pGo').click();
    await p.locator('[data-x="Neuf"]').waitFor();
    must(!await p.locator('[data-x="Atelier"]').count() && !(await names()).includes('Atelier'), 'le lieu supprimé est revenu');
  }],
  ['11.2 Lieu supprimé, page quittée puis rouverte : absent, et « Annuler » le rend', async ({ open, free }) => {
    const p = await open();
    await post(free, '/api/places', { name: 'Parti', address: 'rue inventée', lat: 45.1, lon: 5.7 });
    await p.goto(free + '/#/plus'); await p.getByText('Mes lieux').click();
    await p.locator('[data-x="Parti"]').click(); await p.locator('a.back').click();
    await p.getByText('Mes lieux').click(); await p.locator('#pGo').waitFor();
    must(!await p.locator('[data-x="Parti"]').count(), 'le lieu supprimé est revenu à l\'écran');
    await p.locator('#toast button').click(); await p.locator('[data-x="Parti"]').waitFor();
  }],
  ['11.3 Trajet supprimé puis renoté aussitôt en aller-retour : il est noté', async ({ open, free }) => {
    const p = await open(), at = new Date(Date.now() + 3 * 864e5), day = `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, '0')}-${String(at.getDate()).padStart(2, '0')}`;
    const t = await post(free, '/api/planned', { where: 'Chalet', day, slot: 'matin' });
    await p.goto(free + '/#/trajets');
    await p.locator(`[data-del="${t.id}"]`).click(); await p.locator('#addT').click();
    await p.locator('[data-p="Chalet"]').click(); await p.locator(`[data-d="${day}"]`).click(); await p.locator('[data-s="matin"]').click();
    await p.locator('#rt').check({ force: true }); await p.locator('#addGo').click();
    await p.waitForTimeout(7500);
    const left = (await read(free, '/api/week')).trips.filter(x => x.pid);
    must(left.length === 1 && left[0].round_trip, `trajets chez le serveur : ${JSON.stringify(left.map(x => [x.pid, x.round_trip]))}`);
  }],
  ['11.4 Trajet supprimé pendant qu\'on tape une adresse : ce qui est tapé reste', async ({ open, free }) => {
    const p = await open(), base = await read(free, '/api/week');
    const trip = (pid, title, extra) => ({ pid, title, depart: new Date(Date.now() + 3 * 864e5).toISOString(), distance_km: 90, verdict: 'ok', headline: 'x', source: 'semaine', round_trip: false, ...extra });
    let list = [trip(901, 'Un'), trip(null, 'Rendez-vous', { uid: 'u1', source: 'agenda', needs_place: true, guess: 'Valmont' })];
    await p.route('**/api/week', r => r.fulfill(json({ ...base, trips: list })));
    await p.route('**/api/planned/901', r => { list = list.slice(1); return r.fulfill(json({ ok: true })); });
    await p.goto(free + '/#/trajets'); await p.locator('[data-del="901"]').click();
    await p.locator('[data-addr="u1"]').fill('12 rue des Lilas');
    await until('la suppression', () => list.length === 1); await p.waitForTimeout(600);
    must(await p.locator('[data-addr="u1"]').inputValue() === '12 rue des Lilas', 'ce qui était tapé est perdu');
    must(await p.evaluate(() => document.activeElement?.dataset?.addr) === 'u1', 'le curseur a quitté le champ');
  }],
  ['11.5 Serveur lent : une seule reprise à la fois', async ({ open, free }) => {
    const p = await open(); let n = 0;
    await p.clock.install({ time: new Date() });
    await p.route('**/api/week', () => { n++; });   // il calcule, sans fin
    await p.goto(free + '/#/trajets'); await until('une demande', () => n === 1);
    for (let i = 0; i < 24; i++) { await p.clock.runFor(5000); await new Promise(r => setTimeout(r, 60)); }
    must(n >= 2 && n <= 4, `${n} demandes de la semaine en deux minutes`);
  }],
  ['11.6 « Annuler » reste à l\'écran avec un nom sans espace', async ({ open, free }) => {
    const p = await open(), name = 'x'.repeat(60);
    await post(free, '/api/places', { name, address: 'x', lat: 45.1, lon: 5.9 });
    await p.setViewportSize({ width: 320, height: 640 });
    await p.goto(free + '/#/plus/lieux'); await p.locator(`[data-x="${name}"]`).click(); await p.waitForTimeout(600);
    const b = await p.locator('#toast button').boundingBox();
    must(b && b.x >= 0 && b.x + b.width <= 320, `bouton de ${Math.round(b?.x)} à ${Math.round(b?.x + b?.width)} pour 320`);
  }],
  ['11.7 Trajets resté ouvert la nuit : le lendemain, la liste est relue', async ({ open, free }) => {
    const p = await open(); let weeks = 0;
    await p.clock.install({ time: new Date() });
    p.on('request', r => { if (r.url().endsWith('/api/week')) weeks++; });
    await p.goto(free + '/#/trajets'); await p.locator('#trips .empty, #trips .trip').first().waitFor(); weeks = 0;
    await p.clock.runFor(130000); await p.waitForTimeout(300);
    must(!weeks, 'relue sans raison dans la journée');
    await p.clock.setFixedTime(new Date(Date.now() + 24 * 36e5)); await p.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await until('la liste relue', () => weeks === 1, 6000);
  }],
  ['11.8 Lieu supprimé, puis l\'onglet Bornes : « Annuler » tient ses six secondes', async ({ open, free }) => {
    const p = await open(), names = async () => (await read(free, '/api/places')).map(x => x.name);
    await post(free, '/api/places', { name: 'Remords', address: 'rue inventée', lat: 45.1, lon: 5.7 });
    await p.route('**/api/favorites', r => r.fulfill(json({ ...FAVS, stale: true })));
    await p.route('**/api/favorites/refresh', r => r.fulfill(json(FAVS)));
    await p.route('**/api/chargers/near**', r => r.fulfill(json(NEAR)));
    await p.goto(free + '/#/plus/lieux'); await p.locator('[data-x="Remords"]').click();
    await p.goto(free + '/#/bornes'); await p.waitForTimeout(2000);
    must((await names()).includes('Remords'), 'supprimé pour de bon deux secondes après, sans que la personne ait rien écrit');
    must(await p.locator('#toast.show button').count(), '« Annuler » a disparu');
    await p.locator('#toast button').click(); await p.waitForTimeout(5500);
    must((await names()).includes('Remords'), 'supprimé malgré « Annuler »');
  }],
  ['11.9 Renault en panne : le niveau s\'écrit à la main, et la voiture garde sa place', async ({ open, free }) => {
    const p = await open(); let down = false;
    const real = await read(free, '/api/home');
    await p.route('**/api/home', async r => {
      const x = await r.fetch(), h = await x.json();
      return r.fulfill(json(down ? { ...h, health: { vehicle: 'down', text: 'Renault ne répond plus. Rien à faire.', checked_min: 300 } } : h));
    });
    await p.goto(free + '/'); await battery(p);
    await p.locator('#cCharge').click(); await p.locator('#sheetTitle').waitFor();
    must(!await p.locator('#soc').count(), 'saisie proposée alors que tout va bien');
    down = true; await p.reload(); await battery(p);
    await p.locator('#cCharge').click(); await p.locator('#soc').fill('41', { timeout: 5000 }); await p.locator('#socGo').click();
    await until('le niveau enregistré', async () => (await read(free, '/api/home')).car.soc === 41);
    const now = await read(free, '/api/home');
    must(now.car.mileage_km === real.car.mileage_km && now.car.place === real.car.place, 'kilométrage ou lieu perdu');
  }],
  ['11.10 À 320 points de large : les puces font 44 points de haut, et un long nom de borne se lit', async ({ open, free }) => {
    const p = await open(), long = 'Les Granges, parking de la gare';
    await p.setViewportSize({ width: 320, height: 700 });
    await p.route('**/api/favorites', r => r.fulfill(json({ ...FAVS, items: [] })));
    await p.route('**/api/chargers/near**', r => r.fulfill(json([stationAt('ESSAI3', long, 0.9)])));
    await p.goto(free + '/#/bornes');
    const chip = p.locator('.chip:visible').first(); await chip.waitFor();
    const h = await chip.evaluate(e => e.getBoundingClientRect().height - 2 * parseFloat(getComputedStyle(e, '::after').top));
    must(h >= 44, `${h} points de haut`);
    const name = p.locator('.row[data-st]:not(.fav) .t').first(); await name.waitFor();
    must(await name.evaluate(e => e.scrollHeight <= e.clientHeight + 1), 'nom de borne coupé');
  }],
];

// ---------------------------------------------------------------- tout jouer
const asked = process.argv.slice(2).map(x => x.toLowerCase());
const todo = SCENARIOS.filter(([t]) => !asked.length || asked.some(a => t.toLowerCase().includes(a)));
const stop = () => { running.forEach(p => p.kill()); rmSync(TMP, { recursive: true, force: true, maxRetries: 5 }); };
process.on('exit', stop);   // quoi qu'il arrive, aucun serveur ne reste allumé
process.on('SIGINT', () => process.exit(130));
let browser, failed = 0;
try {
  console.log(`Code essayé : ${CODE}`);
  const [free, locked] = await Promise.all([serve('sans-cle', false), serve('avec-cle', true)]);
  const owner = (await post(locked, '/api/v1/welcome', { name: 'Navigateur d\'essai', origin: locked })).key;
  await post(free, '/api/vehicle/poll');
  await post(free, '/api/places', { name: 'Chalet', address: 'Les Granges', lat: 45.12, lon: 5.88 });
  browser = await playwright().chromium.launch({ ...chrome(), args: ['--host-resolver-rules=MAP maison.test 127.0.0.1'] });
  for (const [title, play] of todo) {
    let page;
    const open = async (key, { cdn = r => r.abort() } = {}) => {
      const ctx = await browser.newContext({ viewport: { width: 375, height: 812 }, deviceScaleFactor: 2, hasTouch: true, isMobile: true, locale: 'fr-FR', timezoneId: 'Europe/Paris' });
      if (key) await ctx.addInitScript(k => { try { localStorage.setItem('cp_token', k); } catch { /* page vide */ } }, key);
      await ctx.route(u => !/^(127\.0\.0\.1|maison\.test)$/.test(u.hostname), r => r.request().url().includes('cdnjs') ? cdn(r) : r.abort());
      page = await ctx.newPage(); page.crashes = [];
      page.on('pageerror', e => page.crashes.push(e.message));
      page.setDefaultTimeout(WAIT);
      return page;
    };
    const t0 = Date.now();
    try { await play({ open, free, locked, owner }); console.log(`  passe   ${title} (${((Date.now() - t0) / 1000).toFixed(1)} s)`); }
    catch (e) { failed++; console.log(`  ÉCHEC   ${title}\n          ${e.message.split('\n')[0]}`); }
    if (process.env.CAPTURES && page) await page.screenshot({ path: join(process.env.CAPTURES, title.split(' ').slice(0, 2).join('-').replace(/[^\w.-]/g, '') + '.png'), timeout: 8000 }).catch(() => {});
    await page?.unrouteAll({ behavior: 'ignoreErrors' }).catch(() => {});   // une réponse encore en route ne doit pas arrêter toute la série
    await page?.context().close().catch(() => {});
  }
  console.log(failed ? `${failed} échec${failed > 1 ? 's' : ''} sur ${todo.length}` : `${todo.length} scénario${todo.length > 1 ? 's, tous passent' : ', il passe'}`);
} catch (e) { failed++; console.error(e.message); } finally { await browser?.close().catch(() => {}); }
process.exit(failed ? 1 : 0);
