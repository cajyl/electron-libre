// Page d'un rappel (reporter, à une heure, non), ouverte depuis une notification. Script à part, sans rien en ligne
// dans la page : la politique de contenu du serveur refuse tout script en ligne (revue de sécurité du 16/12/2026).
const qs = new URLSearchParams(location.search);
const KEY = qs.get('key');
// La clé déjà rangée passe d'abord : un lien `?token=` ne la remplace jamais, il ne sert que sur un navigateur qui n'en
// a pas encore (même règle que l'appli, app.js).
let TOKEN = null;
try { TOKEN = localStorage.getItem('cp_token'); } catch (e) { /* navigation privée */ }
const urlToken = qs.get('token');
if (urlToken && !TOKEN) { TOKEN = urlToken; try { localStorage.setItem('cp_token', urlToken); } catch (e) { /* navigation privée */ } }
if (urlToken) { qs.delete('token'); history.replaceState(null, '', location.pathname + '?' + qs.toString()); }  // la clé ne reste pas dans l'adresse
// La voiture dont parle ce rappel : le lien la désigne, et tout ce qui part d'ici la vise (revue du 23/12/2026 : les charges se
// numérotent par voiture, le rappel et la limite de la seconde allaient à la première).
const CAR = /^\d{1,3}$/.test(qs.get('voiture') || '') ? +qs.get('voiture') : 1;
const H = { ...(TOKEN ? { Authorization: 'Bearer ' + TOKEN } : {}), ...(CAR > 1 ? { 'X-Voiture': String(CAR) } : {}) };
const $ = id => document.getElementById(id);
// un envoi à la fois : les boutons attendent la réponse, et une réponse qui ne vient pas finit par se dire
async function send(path, method = 'POST', body) {
  const stop = new AbortController(), t = setTimeout(() => stop.abort(), method === 'GET' ? 15000 : 45000);
  const lock = on => { if (method !== 'GET') document.querySelectorAll('button:not(.set)').forEach(b => { b.disabled = on; }); };
  lock(true);
  try {
    const r = await fetch(path, { method, signal: stop.signal, headers: { ...H, ...(body ? { 'Content-Type': 'application/json' } : {}) }, body: body && JSON.stringify(body) })
      .catch(() => { throw Object.assign(new Error('serveur injoignable'), { status: 0 }); });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(j.detail || 'erreur ' + r.status), { status: r.status });
    return j;
  } finally { clearTimeout(t); lock(false); }
}
const call = (path, method) => send(path, method);
const postJSON = (path, body) => send(path, 'POST', body);
const longDay = d => new Date(d).toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' }) + ' à ' + hm(d);
const ymd = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
// la même date un mois plus tard, au plus tard le dernier jour du mois (31 janvier, puis 28 février) ; même calcul dans app.js
const nextMonth = day => { const [y, m, d] = day.slice(0, 10).split('-').map(Number); return ymd(new Date(y, m, Math.min(d, new Date(y, m + 1, 0).getDate()))); };
const hm = d => { const x = new Date(d), m = x.getMinutes(); return `${x.getHours()}\u00a0h${m ? `\u00a0${String(m).padStart(2, '0')}` : ''}`; };
const day = d => {
  const x = new Date(d), now = new Date();
  return x.toDateString() === now.toDateString() ? 'à ' + hm(d)
    : x.toLocaleDateString('fr-FR', { weekday: 'long' }) + ' à ' + hm(d);
};
let ctx;

function done(title, text) {
  $('ask').hidden = true; $('ok').hidden = false;
  $('okTitle').textContent = title; $('okText').textContent = text || '';
}
function fail(e) { $('err').hidden = false; $('err').textContent = 'Impossible : ' + e.message; }
// rappel pas chargé : aucun choix à l'écran (ils ne feraient rien), la raison, et où aller
function lost(e) {
  const linked = e.status !== 401 && e.status !== 429;
  $('title').textContent = !linked ? 'Ce navigateur n\'est pas relié à ton serveur' : e.status === 404 ? 'Ce rappel n\'est plus d\'actualité' : e.status === 0 ? 'Le serveur ne répond pas' : 'Rappel illisible';
  $('body').textContent = !linked ? 'Ouvre l\'appli : elle te dira comment le relier. Reviens ensuite par la notification.'
    : e.status === 404 ? 'Il a déjà été envoyé, reporté ou annulé.' : e.status === 0 ? 'Vérifie que le serveur tourne et que cet appareil le joint (Tailscale est-il actif ?).' : e.message;
  $('lost').hidden = false;
  $('open').href = CAR > 1 ? '/?voiture=' + CAR : '/';
  $('again').hidden = e.status !== 0;
  $('again').onclick = () => location.reload();
}

// « Rappelle-moi dans X » : pour une charge, c'est le rappel de débranchement ; sinon on reporte ce rappel
function later(params) {
  const path = ctx.kind === 'session'
    ? `/api/session/remind?sid=${ctx.sid}&${params}`
    : `/api/reminders/snooze?key=${encodeURIComponent(KEY)}&${params}`;
  call(path).then(r => done('C\'est noté', 'Je te le rappelle ' + day(r.at) + '.')).catch(fail);
}

document.querySelectorAll('.slot').forEach(b => b.onclick = () => later('minutes=' + b.dataset.min));
$('atGo').onclick = () => {
  const v = $('atTime').value;
  if (!v) return $('atTime').focus();
  const [h, m] = v.split(':').map(Number);
  const d = new Date(); d.setHours(h, m, 0, 0);
  if (d <= new Date()) d.setDate(d.getDate() + 1);
  later('until=' + encodeURIComponent(d.toISOString()));
};

async function load() {
  if (!KEY) return lost(new Error('Le lien est incomplet : rouvre-le depuis la notification.'));
  try { ctx = await call('/api/reminders?key=' + encodeURIComponent(KEY), 'GET'); } catch (e) { return lost(e); }
  // à plusieurs voitures, laquelle : en tête de page, avant tout bouton
  const { cars = [] } = await call('/api/v1/cars', 'GET').catch(() => ({}));
  if (cars.length > 1) { $('car').hidden = false; $('car').textContent = cars.find(c => c.id === CAR)?.name || 'Voiture ' + CAR; }
  $('choices').hidden = false;
  $('title').textContent = ctx.title;
  $('body').textContent = ctx.body;
  const soon = new Date(); soon.setMinutes(soon.getMinutes() + 90 - soon.getMinutes() % 15);
  $('atTime').value = soon.toTimeString().slice(0, 5);

  if (ctx.kind === 'soir') {
    $('kind').textContent = 'Rappel du soir';
    $('off').textContent = 'Pas ce soir';
    $('off').onclick = () => call('/api/reminders/off?key=' + encodeURIComponent(KEY))
      .then(() => done('Pas ce soir', 'Plus de rappel jusqu\'à demain soir.')).catch(fail);
  } else if (ctx.kind === 'session') {
    $('kind').textContent = 'Charge en cours';
    $('laterTitle').textContent = 'Ou rappelle-moi dans';
    if (!ctx.open) { done('Charge terminée', 'La voiture est déjà débranchée.'); return; }
    if (ctx.suggestion) {  // l'heure qui a du sens d'abord (22/12/2026)
      $('sessionBox').hidden = $('atSuggest').hidden = false;
      $('atSuggest').textContent = ctx.suggestion.label;
      $('atSuggest').onclick = () => later(ctx.suggestion.query);
    }
    if (ctx.eta_target) {
      if (ctx.suggestion) $('atTarget').className = 'quiet';
      $('sessionBox').hidden = false;
      $('atTarget').innerHTML = `Quand elle sera à ${Number(ctx.target_soc)} %<small>vers ${hm(ctx.eta_target)}`
        + (ctx.unplug_by ? `, avant ${hm(ctx.unplug_by)} au plus tard` : '') + '</small>';
      $('atTarget').onclick = () => call(`/api/session/remind?sid=${ctx.sid}&at=target`)
        .then(r => done('C\'est noté', 'Je te préviens ' + day(r.at) + ', quand elle sera chargée.')).catch(fail);
    }
    if (ctx.can_limit && ctx.target_soc && ctx.target_soc < 100) {
      $('limit').hidden = false;
      $('limit').textContent = `Arrêter la voiture d'elle-même à ${ctx.target_soc} %`;
      $('limit').onclick = () => call('/api/vehicle/limit?soc=' + ctx.target_soc)
        .then(r => { $('limit').textContent = `Limite réglée à ${r.limit} %`; $('limit').disabled = true; $('limit').classList.add('set'); }).catch(fail);
    }
    $('off').textContent = 'Non merci';
    $('off').onclick = () => call(`/api/session/remind?sid=${ctx.sid}&off=1`)
      .then(() => done('Pas de rappel', 'Les heures limites (frais, fermeture) restent surveillées.')).catch(fail);
  } else if (ctx.kind === 'stationnement') {
    parking(ctx.parking || {});
  } else {
    $('off').textContent = 'Annuler ce rappel';
    $('off').onclick = () => call('/api/reminders/off?key=' + encodeURIComponent(KEY)).then(() => done('Annulé')).catch(fail);
  }
}
load();

// Abonnement résident (20/12/2026) : c'est payé (nouvelle date), pas encore (rappelle-moi dans X jours), ou pause
function parking(pk) {
  $('kind').textContent = 'Stationnement';
  const parked = d => done('C\'est noté', d.next_reminder ? 'Prochain rappel ' + longDay(d.next_reminder) + '.' : '');
  // c'est payé : un mois de plus par défaut, à la même heure que la fin actuelle (les périodes s'enchaînent)
  $('paidBox').hidden = false;
  const time = pk.end ? pk.end.slice(10, 16) : 'T22:00';
  if (pk.end) $('paidEnd').value = nextMonth(pk.end);
  $('paidGo').onclick = () => {
    const v = $('paidEnd').value;
    if (!v) return $('paidEnd').focus();
    postJSON('/api/parking', { end: v + time }).then(parked).catch(fail);
  };
  // pas encore payé : rappelle-moi dans quelques jours, à l'heure du rappel
  $('laterTitle').textContent = 'Pas encore payé ? Rappelle-moi';
  const slots = [[1, 'Demain'], [3, '3 jours'], [7, '1 semaine'], [14, '2 semaines']];
  document.querySelector('.grid').classList.add('two');
  document.querySelectorAll('.slot').forEach((b, i) => {
    b.textContent = slots[i][1];
    b.onclick = () => call('/api/parking/snooze?days=' + slots[i][0]).then(parked).catch(fail);
  });
  $('atTime').hidden = true; $('atDay').hidden = false;
  const tomorrow = new Date(); tomorrow.setDate(tomorrow.getDate() + 1);
  $('atDay').min = ymd(tomorrow); $('atDay').value = ymd(new Date(Date.now() + 10 * 864e5));
  $('atGo').textContent = 'Ce jour-là';
  $('atGo').onclick = () => {
    const v = $('atDay').value;
    if (!v) return $('atDay').focus();
    call('/api/parking/snooze?until=' + v).then(parked).catch(fail);
  };
  // pause : plus rien jusqu'au prochain paiement noté ou à la reprise dans les réglages
  $('off').textContent = 'Ne plus me rappeler';
  $('off').onclick = () => call('/api/parking/pause')
    .then(() => done('Rappels en pause', 'Plus de rappel jusqu\'à ce que tu notes un nouveau paiement, ou que tu les relances dans Plus, Stationnement.'))
    .catch(fail);
}
