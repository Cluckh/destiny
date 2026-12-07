// Зв'язок телефона з ПК через публічні MQTT-брокери.
// Кожна команда підписується HMAC-SHA256 секретним ключем із QR-коду на ПК,
// тож навіть якщо хтось підгляне топік, керувати твоєю мишкою він не зможе.
// Сам ключ у мережу не потрапляє ніколи.

const BROKERS = ['wss://broker.hivemq.com:8884/mqtt', 'wss://broker.emqx.io:8084/mqtt'];
const enc = new TextEncoder();

export function b64uDecode(s) {
  s = s.replace(/-/g, '+').replace(/_/g, '/');
  while (s.length % 4) s += '=';
  return Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
}

// Приймає і посилання з QR, і код, переписаний руками (пробіли не важливі, регістр — важливий).
export function normalizeKey(s) {
  s = (s || '').trim();
  const m = s.match(/[#&]k=([A-Za-z0-9_-]+)/);
  if (m) s = m[1];
  s = s.replace(/\s+/g, '');
  if (!/^[A-Za-z0-9_-]{22}$/.test(s)) return null;
  return s;
}

const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');

function brokerList() {
  // для локальних тестів: ?broker=ws://localhost:PORT (лише коли сторінка теж локальна)
  const q = new URLSearchParams(location.search).get('broker');
  if (q && (location.hostname === 'localhost' || location.hostname === '127.0.0.1')) return q.split(',');
  return BROKERS;
}

export class Link {
  constructor(key, { onState = () => {}, onConn = () => {} } = {}) {
    this.key = key;
    this.onState = onState;
    this.onConn = onConn;
    this.sid = hex(crypto.getRandomValues(new Uint8Array(6)));
    this.n = 0;
    this.queue = [];
    this.mx = 0;
    this.my = 0;
    this.chain = Promise.resolve();
    this.clients = [];
    this.pcState = new Map(); // клієнт -> останній стан ПК з цього брокера
    this.timer = null;
  }

  async init() {
    const raw = b64uDecode(this.key);
    this.hkey = await crypto.subtle.importKey('raw', raw, { name: 'HMAC', hash: 'SHA-256' }, false, ['sign', 'verify']);
    const pre = enc.encode('sofa-room:');
    const buf = new Uint8Array(pre.length + raw.length);
    buf.set(pre);
    buf.set(raw, pre.length);
    this.room = hex(await crypto.subtle.digest('SHA-256', buf)).slice(0, 24);
    this.cmdTopic = `sofa/${this.room}/cmd`;
    this.stateTopic = `sofa/${this.room}/state`;
    return this;
  }

  connect() {
    for (const url of brokerList()) {
      const c = mqtt.connect(url, {
        clientId: 'sofa-ph-' + this.sid + '-' + Math.random().toString(16).slice(2, 6),
        reconnectPeriod: 2000,
        connectTimeout: 8000,
        keepalive: 30,
        clean: true,
      });
      c.on('connect', () => {
        c.subscribe(this.stateTopic, { qos: 1 });
        this.report();
      });
      c.on('close', () => { this.pcState.delete(c); this.report(); });
      c.on('offline', () => { this.pcState.delete(c); this.report(); });
      c.on('message', (topic, payload) => this.gotState(c, payload));
      this.clients.push(c);
    }
    this.timer = setInterval(() => this.flush(), 33);
    document.addEventListener('visibilitychange', () => {
      // iOS присипляє вкладку у фоні — повертаючись, одразу перепідключаємось
      if (document.visibilityState === 'visible') {
        for (const c of this.clients) if (!c.connected) c.reconnect();
      }
    });
  }

  async gotState(c, payload) {
    try {
      const env = JSON.parse(new TextDecoder().decode(payload));
      const ok = await crypto.subtle.verify('HMAC', this.hkey, hexToBytes(env.h), enc.encode(env.p));
      if (!ok) return;
      const st = JSON.parse(env.p);
      this.pcState.set(c, st);
      this.report();
    } catch (e) { /* чуже або бите повідомлення — ігноруємо */ }
  }

  // куди слати: брокер, через який ПК зараз онлайн; інакше будь-який підключений
  target() {
    let best = null;
    for (const c of this.clients) {
      if (!c.connected) continue;
      const st = this.pcState.get(c);
      if (st && st.on) return c;
      best = best || c;
    }
    return best;
  }

  report() {
    const net = this.clients.some((c) => c.connected);
    let pc = null;
    for (const c of this.clients) {
      const st = this.pcState.get(c);
      if (c.connected && st && (!pc || (st.on && !pc.on) || (st.on === pc.on && st.t > pc.t))) pc = st;
    }
    this.onConn({ net, pc });
    if (pc) this.onState(pc);
  }

  // ---- команди ----
  move(dx, dy) {
    this.mx += dx;
    this.my += dy;
  }

  send(cmd) {
    this.queue.push(cmd);
    this.flush();
  }

  flush() {
    const cmds = [];
    const dx = Math.trunc(this.mx);
    const dy = Math.trunc(this.my);
    if (dx || dy) {
      this.mx -= dx;
      this.my -= dy;
      cmds.push({ a: 'move', dx, dy });
    }
    cmds.push(...this.queue.splice(0));
    if (!cmds.length) return;
    const n = ++this.n;
    const p = JSON.stringify({ s: this.sid, n, t: Date.now(), c: cmds });
    this.chain = this.chain.then(async () => {
      const c = this.target();
      if (!c) return;
      const h = hex(await crypto.subtle.sign('HMAC', this.hkey, enc.encode(p)));
      c.publish(this.cmdTopic, JSON.stringify({ p, h }), { qos: 0 });
    }).catch(() => {});
  }
}

function hexToBytes(h) {
  const out = new Uint8Array(h.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(h.substr(i * 2, 2), 16);
  return out;
}
