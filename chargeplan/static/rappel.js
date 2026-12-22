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
const H = TOKEN ? { Authorization: 'Bearer ' + TOKEN } : {};
const $ = id => document.getElementById(id);
const call = (path, method = 'POST') => fetch(path, { method, headers: H })
  .catch(() => Promise.reject('serveur injoignable'))
  .then(r => r.ok ? r.json() : r.json().catch(() => ({})).then(j => Promise.reject(j.detail || 'erreur ' + r.status)));
const postJSON = (path, body) => fetch(path, { method: 'POST', headers: { ...H, 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  .catch(() => Promise.reject('serveur injoignable'))
  .then(r => r.ok ? r.json() : r.json().catch(() => ({})).then(j => Promise.reject(j.detail || 'erreur ' + r.status)));
const longDay = d => new Date(d).toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' }) + ' à ' + hm(d);
const ymd = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const hm = d => new Date(d).toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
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
function fail(e) { $('err').hidden = false; $('err').textContent = 'Impossible : ' + e; }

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
  if (!KEY) return fail('lien incomplet');
  try { ctx = await call('/api/reminders?key=' + encodeURIComponent(KEY), 'GET'); } catch (e) { return fail(e); }
  $('title').textContent = ctx.title;
  $('body').textContent = ctx.body;
  const soon = new Date(); soon.setMinutes(soon.getMinutes() + 90 - soon.getMinutes() % 15);
  $('atTime').value = soon.toTimeString().slice(0, 5);

  if (ctx.kind === 'soir') {
    $('kind').textContent = 'Rappel du soir';
    $('off').textContent = 'Pas ce soir';
    $('off').onclick = () => call('/api/reminders/off?key=' + encodeURIComponent(KEY))
      .then(() => done('Pas ce soir', 'Je te laisse tranquille jusqu\'à demain soir.')).catch(fail);
  } else if (ctx.kind === 'session') {
    $('kind').textContent = 'Charge en cours';
    $('laterTitle').textContent = 'Ou rappelle-moi dans';
    if (!ctx.open) { done('Charge terminée', 'La voiture est déjà débranchée.'); return; }
    if (ctx.eta_target) {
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
        .then(r => { $('limit').textContent = `Limite réglée à ${r.limit} % ✓`; $('limit').disabled = true; }).catch(fail);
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
  if (pk.end) { const d = new Date(pk.end.slice(0, 10) + 'T12:00'); d.setMonth(d.getMonth() + 1); $('paidEnd').value = ymd(d); }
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
