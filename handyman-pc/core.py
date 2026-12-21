"""
Протокол пульта Handyman (раніше Sofa Remote): ключ, кімната, шифрування і перевірка команд,
розбір команд. Назви кімнат і топіків «sofa/…» лишились старими навмисно:
так уже спарені телефони працюють і після перейменування.
Тут немає нічого від Windows, тому цей файл можна тестувати будь-де.

Як це працює:
  * ПК генерує секретний ключ (16 байт) і показує його в QR-коді.
  * Назва кімнати (MQTT-топіка) виводиться з ключа, тож телефон знає її сам.
  * Кожне повідомлення зашифроване AES-256-GCM ключем, виведеним із цього ключа:
    брокер і сторонні бачать лише шум (ні тексту, ні клавіш, ні назви ПК).
    GCM заодно гарантує, що повідомлення не підроблене і не змінене.
  * Команди мають лічильник і час. Старі або повторені повідомлення ПК ігнорує,
    зокрема й ті, що були надіслані до його перезапуску.
  * Сам ключ ніколи не йде в мережу. З'єднання з брокерами — через TLS.
"""
import base64
import hashlib
import hmac
import json
import secrets
import time

VERSION = "2.3"
# ПК тримає з'єднання з обома брокерами одразу; телефон бере той, що відповів першим.
BROKERS = [("broker.hivemq.com", 8883), ("broker.emqx.io", 8883)]
PAGE_URL = "https://cluckh.github.io/destiny/handyman/"
MAX_SKEW_MS = 60_000      # допустима різниця годинників телефона і ПК
BOOT_GRACE_MS = 5_000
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



def enc_key(key: str) -> bytes:
    """Окремий ключ для шифрування, виведений із ключа з QR."""
    return hmac.new(unb64u(key), b"sofa-enc-v2", hashlib.sha256).digest()


def envelope(key: str, obj: dict, kind: str = "cmd") -> str:
    """Шифрує повідомлення AES-256-GCM. Брокер і всі, хто підслуховує топік,
    бачать лише шум; змінене або чуже повідомлення не розшифрується.
    kind ("cmd" / "state") вшитий у шифр, тож стан не можна видати за команду."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    p = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
    iv = secrets.token_bytes(12)
    d = AESGCM(enc_key(key)).encrypt(iv, p, kind.encode())
    return json.dumps({"v": 2, "i": b64u(iv), "d": b64u(d)}, separators=(",", ":"))


def unseal(key: str, raw, kind: str = "cmd"):
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    try:
        env = json.loads(raw)
        iv, d = unb64u(env["i"]), unb64u(env["d"])
        if len(iv) != 12:
            return None
        return json.loads(AESGCM(enc_key(key)).decrypt(iv, d, kind.encode()))
    except (ValueError, KeyError, TypeError, InvalidTag):
        return None


class Verifier:
    """Розшифровує команди й перевіряє свіжість і порядок (захист від повторів)."""

    def __init__(self, key: str):
        self.key = key
        self.last = {}  # id сесії телефона -> останній лічильник
        # після перезапуску ПК лічильники забуваються, тож команди, підписані
        # до запуску, не приймаємо взагалі — так їх не можна «програти» повторно
        self.boot_ms = int(time.time() * 1000) - BOOT_GRACE_MS
        # мітка цього запуску: ПК шле її в стані, телефон додає до кожної команди.
        # З правильною міткою команду приймаємо, навіть якщо годинник телефона чи ПК
        # збився (на ПК тата годинник розійшовся, і курсор «мертвий» при зеленій крапці).
        # Повтори відсікає лічильник, а старі запуски — інша мітка.
        self.boot = b64u(secrets.token_bytes(9))
        self.dead = set()  # сесії, витіснені з self.last: їм більше не віримо

    def open(self, raw: bytes, now_ms=None):
        msg = unseal(self.key, raw, "cmd")
        try:
            sid, n, t, cmds = str(msg["s"]), int(msg["n"]), int(msg["t"]), msg["c"]
        except (KeyError, TypeError, ValueError):
            return None
        if msg.get("b") != self.boot:
            # старий телефон (без мітки запуску): перевіряємо за годинником, як раніше
            now = int(time.time() * 1000) if now_ms is None else now_ms
            if abs(now - t) > MAX_SKEW_MS or t < self.boot_ms:
                return None
        if sid in self.dead or n <= self.last.get(sid, -1):
            return None
        if sid not in self.last and len(self.last) >= MAX_SESSIONS:
            old = next(iter(self.last))
            self.last.pop(old)
            self.dead.add(old)
        self.last[sid] = n
        if isinstance(cmds, dict):
            cmds = [cmds]
        if not isinstance(cmds, list):
            return None
        return [c for c in cmds[:64] if isinstance(c, dict)]


# Що ховає режим «Ширма» з коробки. Людина змінює список у вікні Handyman на ПК.
DEFAULT_STEALTH_RULES = ["pokerstars", "steam", "epicgameslauncher", "battle.net"]


def clean_rules(rules):
    out = []
    for r in rules:
        r = str(r).strip().lower()
        if r and r not in out:
            out.append(r[:60])
    return out[:50]


def stealth_match(rules, exe, title):
    """Правило — це слово: вікно ховається, якщо воно є в назві програми (PokerStars.exe)
    або в заголовку вікна. Великі/малі літери не важливі."""
    exe, title = (exe or "").lower(), (title or "").lower()
    for r in rules:
        r = r.lower().strip()
        if not r:
            continue
        if r in exe or (r.removesuffix(".exe") in title if r.endswith(".exe") else r in title):
            return True
    return False


GAME_HINTS = ["game", "launcher", "steam", "poker", "hearthstone", "exile", "kings", "hm3", "heroes",
              "paradox", "epic", "battle.net", "riot", "league of legends", "dota", "counter-strike",
              "minecraft", "warcraft", "diablo", "civilization", "stellaris", "europa", "hota", "gog"]


def looks_like_game(name, rules=()):
    """Підказка для першого налаштування робочого столу: що, схоже, варто сховати."""
    n = (name or "").lower()
    return any(h in n for h in list(GAME_HINTS) + [r for r in rules if len(r) > 2])


def clamp(v, lim):
    return max(-lim, min(lim, int(v)))


def dispatch(c: dict, inp, stealth=None):
    """Виконує одну команду через бекенд `inp` (WinInput або заглушку в тестах).
    Повертає True, якщо стан ПК (лупа, ширма) змінився і його варто розіслати."""
    a = c.get("a")
    if a == "stealth":
        if stealth is None:
            return False
        on = c.get("on")
        stealth.set(None if on is None else bool(on))
        return True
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
