"""
Миша, клавіатура і лупа Windows через WinAPI SendInput.
Перенесено зі старого sofa_remote.py (Sofa Remote) і розширено (текст, середня кнопка,
перетягування, медіаклавіші, комбінації на кшталт alt+tab).
"""
import ctypes
import os
import subprocess
import winreg
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
M_MOVE, M_WHEEL, M_HWHEEL = 0x1, 0x800, 0x1000
K_EXTENDED, K_KEYUP, K_UNICODE = 0x1, 0x2, 0x4
BUTTONS = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}

KEYS = {
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "esc": 0x1B, "enter": 0x0D, "space": 0x20, "tab": 0x09, "backspace": 0x08,
    "delete": 0x2E, "home": 0x24, "end": 0x23, "pgup": 0x21, "pgdn": 0x22,
    "win": 0x5B, "alt": 0x12, "ctrl": 0x11, "shift": 0x10,
    "plus": 0xBB, "minus": 0xBD,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f11": 0x7A,
    "volup": 0xAF, "voldown": 0xAE, "mute": 0xAD,
    "play": 0xB3, "next": 0xB0, "prev": 0xB1,
}
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    KEYS[_c] = ord(_c.upper())
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2E, 0x5B,
            0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB3}

MAG_KEY = r"Software\Microsoft\ScreenMagnifier"
NO_WINDOW = 0x08000000


def _send(*inputs):
    if inputs:
        arr = (INPUT * len(inputs))(*inputs)
        user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags, dx=0, dy=0, data=0):
    i = INPUT(type=INPUT_MOUSE)
    i.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
    return i


def _vk(vk, up=False):
    flags = (K_KEYUP if up else 0) | (K_EXTENDED if vk in EXTENDED else 0)
    i = INPUT(type=INPUT_KEYBOARD)
    i.ki = KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0), flags, 0, 0)
    return i


def _uni(code, up=False):
    i = INPUT(type=INPUT_KEYBOARD)
    i.ki = KEYBDINPUT(0, code, K_UNICODE | (K_KEYUP if up else 0), 0, 0)
    return i


class WinInput:
    def __init__(self, zoom_start=135, zoom_step=5):
        self.zoom_start, self.zoom_step = zoom_start, zoom_step

    # ---- миша ----
    def move(self, dx, dy):
        _send(_mouse(M_MOVE, dx, dy))

    def click(self, b, times=1):
        down, up = BUTTONS.get(b, BUTTONS["left"])
        _send(*[_mouse(f) for _ in range(times) for f in (down, up)])

    def button(self, b, down):
        d, u = BUTTONS.get(b, BUTTONS["left"])
        _send(_mouse(d if down else u))

    def scroll(self, v, h):
        ev = []
        if v:
            ev.append(_mouse(M_WHEEL, data=v * 120))
        if h:
            ev.append(_mouse(M_HWHEEL, data=h * 120))
        _send(*ev)

    # ---- клавіатура ----
    def key(self, combo):
        vks = [KEYS[n] for n in combo.lower().split("+") if n in KEYS]
        if vks:
            _send(*[_vk(v) for v in vks], *[_vk(v, True) for v in reversed(vks)])

    def text(self, s):
        ev = []
        for ch in s:
            if ch == "\n":
                ev += [_vk(0x0D), _vk(0x0D, True)]
                continue
            b = ch.encode("utf-16-le")
            for k in range(0, len(b), 2):  # символи поза BMP ідуть двома половинками
                code = int.from_bytes(b[k:k + 2], "little")
                ev += [_uni(code), _uni(code, True)]
        _send(*ev)

    # ---- лупа ----
    def zoom(self, d):
        self.key("win+plus" if d > 0 else "win+minus")

    def mag_setup(self):
        """Дрібний крок і стартовий масштаб. Windows читає це при запуску лупи."""
        if self.mag_on():
            return
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, MAG_KEY) as k:
                winreg.SetValueEx(k, "ZoomIncrement", 0, winreg.REG_DWORD, self.zoom_step)
                winreg.SetValueEx(k, "Magnification", 0, winreg.REG_DWORD, self.zoom_start)
        except OSError:
            pass

    def mag_on(self):
        try:
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Magnify.exe", "/NH"],
                                 capture_output=True, text=True, creationflags=NO_WINDOW).stdout
            return "magnify.exe" in out.lower()
        except OSError:
            return False

    def mag_toggle(self):
        if self.mag_on():
            self.key("win+esc")
            return
        win = os.environ.get("WINDIR", r"C:\Windows")
        sysdir = "Sysnative" if os.path.isdir(os.path.join(win, "Sysnative")) else "System32"
        try:
            os.startfile(os.path.join(win, sysdir, "Magnify.exe"))
        except OSError:
            self.key("win+plus")
