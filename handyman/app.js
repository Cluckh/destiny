// Handyman (раніше Sofa Remote): оболонка пульта з вкладками.
// Щоб додати пульт для нової гри: створи tabs/<гра>.js за зразком tabs/brante.js
// і допиши його в масив TABS нижче. Більше нічого міняти не треба.
// Цей самий файл працює і для полегшеного Sofa Remote (/sofa/, <html data-edition="sofalite">):
// там лише вкладка «Загальне» і немає ширми.
import { Link, normalizeKey } from './link.js';
import { h, store } from './pad.js';
import general from './tabs/general.js';
import brante from './tabs/brante.js';

const LITE = document.documentElement.dataset.edition === 'sofalite';
const APP = LITE ? 'Sofa Remote' : 'Handyman';
const TABS = LITE ? [general] : [general, brante];

const $ = (id) => document.getElementById(id);

// ---- ключ: з посилання (#k=...) або збережений ----
function readKey() {
  const fromHash = normalizeKey(location.hash);
  if (fromHash) {
    store.set('key', fromHash);
    return fromHash;
  }
  const saved = normalizeKey(store.get('key', ''));
  // тримаємо ключ в адресі: так «На початковий екран» на iPhone збереже вже спарений пульт
  if (saved) history.replaceState(null, '', location.pathname + location.search + '#k=' + saved);
  return saved;
}

function showPairing(msg) {
  $('pair').hidden = false;
  $('main').hidden = true;
  if (msg) $('pair-msg').textContent = msg;
  $('pair-form').onsubmit = (e) => {
    e.preventDefault();
    const k = normalizeKey($('pair-code').value);
    if (!k) { $('pair-msg').textContent = 'Код не схожий на правильний. Він має 22 символи (пробіли не важливі).'; return; }
    location.hash = 'k=' + k;
    location.reload();
  };
}

async function start() {
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('./sw.js').catch(() => {});
  if (typeof mqtt === 'undefined' || !window.crypto || !crypto.subtle) {
    showPairing('Цей браузер застарий для пульта. Онови iOS або відкрий у Safari/Chrome.');
    return;
  }
  const key = readKey();
  if (!key) { showPairing(); return; }

  const stateFns = [];
  const app = { onState: (fn) => stateFns.push(fn) };
  const dot = $('dot');
  const link = await new Link(key, {
    onConn: ({ net, pc }) => {
      dot.className = !net ? 'off' : pc && pc.on ? 'ok' : 'wait';
      dot.title = !net ? 'Немає інтернету' : pc && pc.on ? `ПК ${pc.host || ''} на зв'язку` : `Чекаю на ПК: запусти ${APP}`;
      $('pc-name').textContent = pc && pc.on ? pc.host || 'ПК' : net ? 'ПК не запущено' : 'немає мережі';
    },
    onState: (st) => stateFns.forEach((fn) => fn(st)),
  }).init();
  link.connect();

  // ---- вкладки ----
  const bar = $('tabs');
  const view = $('view');
  let current = store.get('tab', TABS[0].id);
  if (!TABS.some((t) => t.id === current)) current = TABS[0].id;
  const panes = {};
  for (const t of TABS) {
    const pane = h('section', { class: 'pane', 'data-id': t.id });
    t.mount(pane, link, app);
    panes[t.id] = pane;
    view.append(pane);
    bar.append(h('button', { type: 'button', 'data-id': t.id, onclick: () => select(t.id) }, t.title));
  }
  function select(id) {
    current = id;
    store.set('tab', id);
    for (const [pid, pane] of Object.entries(panes)) pane.hidden = pid !== id;
    for (const b of bar.children) b.classList.toggle('on', b.dataset.id === id);
  }
  select(current);
  bar.hidden = TABS.length < 2;     // одна вкладка — не показуємо перемикач
  $('title').hidden = !bar.hidden;
  if (LITE) {
    $('hide').remove();
    $('main').hidden = false;
    wireUnpair();
    return;
  }

  // ---- ширма: одним натиском ховає ігри, PokerStars і т. д. перед демонстрацією екрана ----
  const hide = $('hide');
  let hidden = false;
  const paintHide = () => {
    hide.classList.toggle('on', hidden);
    hide.textContent = hidden ? '👀' : '🙈';
    hide.title = hidden ? 'Повернути сховані програми' : 'Сховати зайве на ПК (ширма)';
  };
  app.onState((st) => { hidden = !!st.hide; paintHide(); });
  hide.onclick = () => {
    hidden = !hidden;            // одразу показуємо, ПК підтвердить своїм станом
    paintHide();
    link.send({ a: 'stealth', on: hidden });
  };

  wireUnpair();
  $('main').hidden = false;
}

function wireUnpair() {
  $('unpair').onclick = () => {
    if (!confirm('Відв\'язати цей телефон від ПК? Потім треба буде знову відсканувати QR.')) return;
    store.set('key', '');
    location.replace(location.pathname + location.search);
  };
}

start();
