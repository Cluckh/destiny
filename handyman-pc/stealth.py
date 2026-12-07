"""
Режим «Ширма»: одним натиском ховає вибрані програми (ігри, PokerStars, Steam…)
з екрана і з панелі задач, а другим повертає все як було.

Програми НЕ закриваються: їхні вікна просто стають невидимими (ShowWindow SW_HIDE),
тож гра чи покерний стіл продовжують працювати, а після демонстрації все на місці.
Поки ширма увімкнена, нові вікна цих програм (наприклад, новий стіл у PokerStars)
теж ховаються автоматично.
"""
import ctypes
import os
import queue
import threading
import time
from ctypes import wintypes

import core

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

SW_HIDE, SW_SHOWNA = 0, 8
GA_ROOTOWNER = 3
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
# вікна самої оболонки Windows: їх не чіпаємо ніколи
SHELL_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW"}

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]


def _text(fn, hwnd, n=256):
    buf = ctypes.create_unicode_buffer(n)
    fn(hwnd, buf, n)
    return buf.value


def _pid(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


_exe_cache = {}


def exe_of(pid):
    if pid in _exe_cache:
        return _exe_cache[pid]
    name = ""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if h:
        buf = ctypes.create_unicode_buffer(520)
        size = wintypes.DWORD(520)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            name = os.path.basename(buf.value)
        kernel32.CloseHandle(h)
    if len(_exe_cache) > 2000:
        _exe_cache.clear()
    _exe_cache[pid] = name
    return name


def visible_windows():
    """Усі видимі вікна верхнього рівня: [(hwnd, pid, exe, title)]."""
    out = []

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and _text(user32.GetClassNameW, hwnd) not in SHELL_CLASSES:
            pid = _pid(hwnd)
            out.append((hwnd, pid, exe_of(pid), _text(user32.GetWindowTextW, hwnd)))
        return True
    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def running_apps():
    """Програми, у яких зараз є вікно з заголовком: для списку в налаштуваннях."""
    me = os.getpid()
    apps = {}
    for _, pid, exe, title in visible_windows():
        if pid != me and exe and title.strip() and exe.lower() != "explorer.exe":
            apps.setdefault(exe, title)
    return sorted(apps.items(), key=lambda kv: kv[0].lower())


class Stealth:
    def __init__(self, rules, on_change=lambda: None, saved=None, save=lambda hidden: None, extras=()):
        self.rules = list(rules)
        # extras — ширми для робочого столу й панелі задач: об'єкти з hide()/show().
        # Вони повільніші за вікна (панель перезапускає Провідник), тож працюють у своєму потоці.
        self.extras = list(extras)
        self.busy = False
        self._jobs = queue.Queue()
        self.on_change, self.save = on_change, save
        self.active = False
        self.hidden = {}        # hwnd -> exe; те, що сховали саме ми
        self.failed = set()     # exe, які Windows не дала сховати (запущені від адміна)
        self.lock = threading.RLock()
        self._wake = threading.Event()
        self._restore_saved(saved or [])
        threading.Thread(target=self._watch, daemon=True).start()
        threading.Thread(target=self._extras_worker, daemon=True).start()

    # ---- якщо минулого разу програма впала з увімкненою ширмою — повертаємо вікна ----
    def _restore_saved(self, saved):
        for item in saved:
            try:
                hwnd, exe = int(item[0]), str(item[1])
            except (ValueError, TypeError, IndexError):
                continue
            if user32.IsWindow(hwnd) and not user32.IsWindowVisible(hwnd) and exe_of(_pid(hwnd)) == exe:
                user32.ShowWindowAsync(hwnd, SW_SHOWNA)
        if saved:
            self.save([])

    def set_rules(self, rules):
        with self.lock:
            self.rules = list(rules)
            if self.active:
                self._sweep()

    def _run_extras(self, on):
        for x in (self.extras if on else reversed(self.extras)):
            try:
                x.hide() if on else x.show()
            except Exception:
                pass

    def _extras_worker(self):
        while True:
            on = self._jobs.get()
            self.busy = True
            self.on_change()
            self._run_extras(on)
            self.busy = self._jobs.qsize() > 0
            self.on_change()

    def set(self, on=None, wait=False):
        """on=True — сховати, False — повернути, None — перемкнути.
        wait=True — дочекатись, поки повернуться і стіл, і панель (при виході з програми)."""
        with self.lock:
            on = (not self.active) if on is None else bool(on)
            if on == self.active:
                return self.active
            self.active = on
            if on:
                self.failed.clear()
                self._sweep()
            else:
                self._restore()
        if wait:
            while self.busy or self._jobs.qsize():
                threading.Event().wait(0.1)
            self._run_extras(on)
        else:
            self._jobs.put(on)
        self._wake.set()
        self.on_change()
        return on

    def _sweep(self):
        me = os.getpid()
        wins = visible_windows()
        hit = set()
        for hwnd, pid, exe, title in wins:
            if pid != me and core.stealth_match(self.rules, exe, title):
                hit.add(hwnd)
        # діалоги й спливаючі вікна, що належать схованим вікнам, теж ховаємо
        for hwnd, pid, exe, title in wins:
            if hwnd not in hit and pid != me and user32.GetAncestor(hwnd, GA_ROOTOWNER) in hit:
                hit.add(hwnd)
        if not hit:
            return
        exes = {hwnd: exe for hwnd, _, exe, _ in wins}
        before = len(self.hidden)
        # Async: завислий PokerStars чи гра не мають заморозити Handyman
        for hwnd in hit:
            user32.ShowWindowAsync(hwnd, SW_HIDE)
        for _ in range(10):
            if not any(user32.IsWindowVisible(h) for h in hit):
                break
            time.sleep(0.05)
        for hwnd in hit:
            if user32.IsWindowVisible(hwnd):
                self.failed.add(exes[hwnd])
            else:
                self.hidden[hwnd] = exes[hwnd]
        if len(self.hidden) != before:
            self.save([[h, e] for h, e in self.hidden.items()])

    def _restore(self):
        for hwnd in reversed(list(self.hidden)):
            if user32.IsWindow(hwnd):
                user32.ShowWindowAsync(hwnd, SW_SHOWNA)
        self.hidden.clear()
        self.save([])

    def _watch(self):
        while True:
            self._wake.wait(0.7)
            self._wake.clear()
            with self.lock:
                if not self.active:
                    continue
                n = len(self.hidden)
                try:
                    self._sweep()
                except Exception:
                    pass
                changed = len(self.hidden) != n
            if changed:
                self.on_change()


def hotkey_thread(on_press, vk=ord("H"), mods=MOD_CONTROL | MOD_ALT):
    """Глобальна гаряча клавіша (за замовчуванням Ctrl+Alt+H). Повертає подію,
    яка скаже, чи вдалося її зареєструвати (її могла зайняти інша програма)."""
    ok = threading.Event()
    done = threading.Event()

    def run():
        if user32.RegisterHotKey(None, 1, mods | MOD_NOREPEAT, vk):
            ok.set()
        done.set()
        if not ok.is_set():
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                on_press()
    threading.Thread(target=run, daemon=True).start()
    done.wait(2)
    return ok.is_set()
