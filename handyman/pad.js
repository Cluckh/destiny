// Спільні шматки інтерфейсу для всіх вкладок: тачпад, повзунок чутливості, звук.

// Полегшений Sofa Remote (/sofa/) тримає свій ключ окремо, щоб не затерти спарений Handyman на тому ж телефоні.
// Якщо свого ключа ще немає, бере ключ, збережений старим Sofa Remote (той самий префікс 'sofa.').
const NS = (document.documentElement.dataset.edition || 'sofa') + '.';
export const store = {
  get(k, d) {
    try {
      let v = localStorage.getItem(NS + k);
      if (v === null && k === 'key' && NS !== 'sofa.') v = localStorage.getItem('sofa.key');
      return v === null ? d : v;
    } catch (e) { return d; }
  },
  set(k, v) { try { localStorage.setItem(NS + k, v); } catch (e) { /* приватний режим */ } },
};

export const h = (tag, attrs = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid != null) el.append(kid);
  return el;
};

// ---- чутливість (спільна для всіх вкладок) ----
export function sensSlider() {
  const input = h('input', { type: 'range', min: '0.5', max: '4', step: '0.1' });
  input.value = store.get('sens', '1.6');
  input.addEventListener('input', () => store.set('sens', input.value));
  return h('label', { class: 'sens' }, h('span', {}, 'чутливість'), input);
}
const sens = () => +store.get('sens', '1.6');

// ---- звуковий «тік», щоб чути, що натискання пройшло ----
let actx = null;
export const sound = {
  on: () => store.get('snd', '1') === '1',
  toggle() { store.set('snd', this.on() ? '0' : '1'); return this.on(); },
  tick(freq) {
    if (!this.on()) return;
    try {
      if (!actx) {
        actx = new (window.AudioContext || window.webkitAudioContext)();
        try { navigator.audioSession.type = 'playback'; } catch (e) { /* не iOS */ }
      }
      if (actx.state === 'suspended') actx.resume();
      const o = actx.createOscillator(), g = actx.createGain(), t = actx.currentTime;
      o.frequency.value = freq;
      g.gain.setValueAtTime(0.12, t);
      g.gain.exponentialRampToValueAtTime(0.001, t + 0.07);
      o.connect(g).connect(actx.destination);
      o.start(t);
      o.stop(t + 0.08);
    } catch (e) { /* без звуку */ }
  },
};

// ---- тачпад ----
// один палець: курсор (з прискоренням) · тап: лівий клік
// два пальці: скрол · тап двома пальцями: правий клік (якщо rightTap)
export function touchpad(link, { hint, rightTap = true, hscroll = true } = {}) {
  const pad = h('div', { class: 'pad' }, h('span', {}, ...hint));
  let last = null, t0 = 0, moved = 0, maxT = 0, sy = 0, sx = 0;
  const cen = (ts) => {
    let x = 0, y = 0;
    for (const t of ts) { x += t.clientX; y += t.clientY; }
    return { x: x / ts.length, y: y / ts.length };
  };
  pad.addEventListener('touchstart', (e) => {
    e.preventDefault();
    if (!last) { t0 = Date.now(); moved = 0; maxT = 0; sy = 0; sx = 0; }
    maxT = Math.max(maxT, e.touches.length);
    last = cen(e.touches);
  }, { passive: false });
  pad.addEventListener('touchmove', (e) => {
    e.preventDefault();
    if (!last) return;
    const c = cen(e.touches), dx = c.x - last.x, dy = c.y - last.y;
    last = c;
    moved += Math.abs(dx) + Math.abs(dy);
    if (e.touches.length === 1 && maxT === 1) {
      const v = Math.hypot(dx, dy), f = sens() * (1 + Math.max(0, v - 3) * 0.12);
      link.move(dx * f, dy * f);
    } else if (e.touches.length >= 2) {
      sy += dy;
      sx += dx;
      while (Math.abs(sy) >= 18) { const n = Math.sign(sy); sy -= n * 18; link.send({ a: 'scroll', d: n }); }
      while (hscroll && Math.abs(sx) >= 24) { const n = Math.sign(sx); sx -= n * 24; link.send({ a: 'scroll', h: -n }); }
    }
  }, { passive: false });
  const end = (e) => {
    e.preventDefault();
    if (e.touches.length === 0) {
      const quick = Date.now() - t0 < 250 && moved < 10;
      if (quick && maxT === 1) { link.send({ a: 'click', b: 'left' }); sound.tick(1200); }
      else if (quick && maxT === 2 && rightTap) { link.send({ a: 'click', b: 'right' }); sound.tick(900); }
      last = null;
    } else last = cen(e.touches);
  };
  pad.addEventListener('touchend', end, { passive: false });
  pad.addEventListener('touchcancel', end, { passive: false });

  // мишка/трекпад на комп'ютері — щоб пульт можна було перевірити і з браузера ПК
  let drag = null;
  pad.addEventListener('mousedown', (e) => { drag = { x: e.clientX, y: e.clientY, m: 0 }; });
  window.addEventListener('mousemove', (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    drag.x = e.clientX; drag.y = e.clientY; drag.m += Math.abs(dx) + Math.abs(dy);
    link.move(dx * sens(), dy * sens());
  });
  window.addEventListener('mouseup', () => {
    if (drag && drag.m < 4) link.send({ a: 'click', b: 'left' });
    drag = null;
  });
  return pad;
}

// кнопка, що спрацьовує одразу на дотик (без затримки click на iOS)
export function btn(label, fn, cls = '') {
  const b = h('button', { class: cls, type: 'button' }, label);
  let touched = false;
  b.addEventListener('touchstart', (e) => {
    e.preventDefault();
    touched = true;
    b.classList.add('hit');
    fn(b);
  }, { passive: false });
  b.addEventListener('touchend', () => setTimeout(() => { b.classList.remove('hit'); touched = false; }, 400));
  b.addEventListener('click', () => { if (!touched) fn(b); });
  return b;
}
