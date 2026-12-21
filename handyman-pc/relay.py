"""
Зв'язок ПК з телефоном через публічні MQTT-брокери.
ПК підключається до всіх брокерів зі списку одночасно, тож якщо один ляже,
телефон знайде ПК через інший.
"""
import json
import os
import socket
import ssl
import threading
import time
import uuid

import paho.mqtt.client as mqtt

import core


def brokers_from_env():
    """SOFA_BROKERS="localhost:1883" — для тестів з локальним брокером (без TLS)."""
    raw = os.environ.get("SOFA_BROKERS", "").strip()
    if not raw:
        return [(h, p, True) for h, p in core.BROKERS]
    out = []
    for item in raw.split(","):
        h, p = item.rsplit(":", 1)
        out.append((h, int(p), False))
    return out


class Relay:
    def __init__(self, key, inp, on_status=lambda s: None, on_command=lambda: None, stealth=None):
        self.key, self.inp, self.stealth = key, inp, stealth
        self.on_status, self.on_command = on_status, on_command
        self.cmd_topic, self.state_topic = core.topics(key)
        self.verifier = core.Verifier(key)
        self.lock = threading.Lock()
        self.clients, self.up = [], {}
        self.host = socket.gethostname()

    # ---- стан ПК, який бачить телефон (зелена крапка, лупа) ----
    def state_payload(self, online=True):
        mag = bool(online and self.inp.mag_on())
        hide = bool(online and self.stealth is not None and self.stealth.active)
        return core.envelope(self.key, {"t": int(time.time() * 1000), "on": online, "mag": mag,
                                        "hide": hide, "v": core.VERSION, "host": self.host,
                                        "b": self.verifier.boot},
                             "state")

    def publish_state(self):
        payload = self.state_payload()
        for c in self.clients:
            if c.is_connected():
                c.publish(self.state_topic, payload, qos=1, retain=True)

    # ---- з'єднання ----
    def start(self):
        for host, port, tls in brokers_from_env():
            c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                            client_id="sofa-pc-" + uuid.uuid4().hex[:12])
            if tls:
                c.tls_set(cert_reqs=ssl.CERT_REQUIRED)
            c.will_set(self.state_topic, self.state_payload(online=False), qos=1, retain=True)
            c.reconnect_delay_set(1, 30)
            c.user_data_set(host)
            c.on_connect = self._on_connect
            c.on_disconnect = self._on_disconnect
            c.on_message = self._on_message
            self.up[host] = False
            try:
                c.connect_async(host, port, keepalive=30)
            except Exception:
                pass
            c.loop_start()
            self.clients.append(c)
        self._report()

    def stop(self):
        off = self.state_payload(online=False)
        for c in self.clients:
            try:
                if c.is_connected():
                    c.publish(self.state_topic, off, qos=1, retain=True).wait_for_publish(2)
                c.disconnect()
                c.loop_stop()
            except Exception:
                pass
        self.clients = []

    def _report(self):
        self.on_status(dict(self.up))

    def _on_connect(self, c, host, flags, rc, props=None):
        if rc != 0:
            return
        self.up[host] = True
        c.subscribe(self.cmd_topic, qos=0)
        c.publish(self.state_topic, self.state_payload(), qos=1, retain=True)
        self._report()

    def _on_disconnect(self, c, host, *args):
        self.up[host] = False
        self._report()

    def _on_message(self, c, host, msg):
        with self.lock:
            cmds = self.verifier.open(msg.payload)
            if not cmds:
                return
            changed = False
            for cmd in cmds:
                try:
                    changed |= core.dispatch(cmd, self.inp, self.stealth)
                except Exception:
                    pass
        self.on_command()
        if changed:
            # лупа запускається не миттєво — даємо їй мить, потім розсилаємо стан
            threading.Timer(0.9, self.publish_state).start()

    def publish_state_soon(self):
        threading.Timer(0.1, self.publish_state).start()
