"""
Протокол Sofa Remote: ключ, кімната, підпис і перевірка команд, розбір команд.
Тут немає нічого від Windows, тому цей файл можна тестувати будь-де.

Як це працює:
  * ПК генерує секретний ключ (16 байт) і показує його в QR-коді.
  * Назва кімнати (MQTT-топіка) виводиться з ключа, тож телефон знає її сам.
  * Кожна команда з телефона підписана HMAC-SHA256 цим ключем і має лічильник
    та час. Чужі, старі або повторені повідомлення ПК просто ігнорує.
  * Сам ключ ніколи не йде в мережу: лише підписи.
"""
import base64
import hashlib
import hmac
import json
import secrets
import time

VERSION = "2.0"
# ПК тримає з'єднання з обома брокерами одразу; телефон бере той, що відповів першим.
BROKERS = [("broker.hivemq.com", 8883), ("broker.emqx.io", 8883)]
PAGE_URL = "https://cluckh.github.io/destiny/sofa/"
MAX_SKEW_MS = 90_000      # допустима різниця годинників телефона і ПК
MAX_SESSIONS = 64


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def new_key() -> str:
    return b64u(secrets.token_bytes(16))


def room_of(key: str) -> str:
    return hashlib.sha256(b"sofa-room:" + unb64u(key)).hexdigest()[:24]


def topics(key: str):
    r = room_of(key)
    return f"sofa/{r}/cmd", f"sofa/{r}/state"


def pair_url(key: str) -> str:
    return f"{PAGE_URL}#k={key}"


def sign(key: str, payload: str) -> str:
    return hmac.new(unb64u(key), payload.encode(), hashlib.sha256).hexdigest()


def envelope(key: str, obj: dict) -> str:
    p = json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
    return json.dumps({"p": p, "h": sign(key, p)}, separators=(",", ":"), ensure_ascii=False)


class Verifier:
    """Перевіряє підпис, свіжість і порядок команд (захист від повторів)."""

    def __init__(self, key: str):
        self.key = key
        self.last = {}  # id сесії телефона -> останній лічильник

    def open(self, raw: bytes, now_ms=None):
        try:
            env = json.loads(raw)
            p, h = env["p"], env["h"]
            if not isinstance(p, str) or not isinstance(h, str):
                return None
            if not hmac.compare_digest(sign(self.key, p), h):
                return None
            msg = json.loads(p)
            sid, n, t, cmds = msg["s"], int(msg["n"]), int(msg["t"]), msg["c"]
        except (ValueError, KeyError, TypeError):
            return None
        now = int(time.time() * 1000) if now_ms is None else now_ms
        if abs(now - t) > MAX_SKEW_MS:
            return None
        if n <= self.last.get(sid, -1):
            return None
        if sid not in self.last and len(self.last) >= MAX_SESSIONS:
            self.last.pop(next(iter(self.last)))
        self.last[sid] = n
        if isinstance(cmds, dict):
            cmds = [cmds]
        if not isinstance(cmds, list):
            return None
        return [c for c in cmds[:64] if isinstance(c, dict)]


def clamp(v, lim):
    return max(-lim, min(lim, int(v)))


def dispatch(c: dict, inp):
    """Виконує одну команду через бекенд `inp` (WinInput або заглушку в тестах).
    Повертає True, якщо стан ПК (лупа) змінився і його варто розіслати."""
    a = c.get("a")
    if a == "move":
        inp.move(clamp(c.get("dx", 0), 800), clamp(c.get("dy", 0), 800))
    elif a == "click":
        inp.click(c.get("b", "left"), 2 if c.get("x") == 2 else 1)
    elif a in ("down", "up"):
        inp.button(c.get("b", "left"), a == "down")
    elif a == "scroll":
        inp.scroll(clamp(c.get("d", 0), 15), clamp(c.get("h", 0), 15))
    elif a == "key":
        inp.key(str(c.get("k", ""))[:40])
    elif a == "text":
        inp.text(str(c.get("s", ""))[:500])
    elif a == "zoom":
        inp.zoom(1 if c.get("d", 1) > 0 else -1)
    elif a == "mag":
        inp.mag_toggle()
        return True
    elif a == "state":
        return True
    return False
