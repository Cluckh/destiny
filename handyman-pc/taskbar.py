"""
Ширма для панелі задач: перемикає два знімки закріплених значків — «повний»
(усе як зазвичай) і «робочий» (без PokerStars, ігор тощо).

Windows 11 не дає програмам відкріплювати чужі значки, тож робимо, як роблять
інструменти резервного копіювання панелі:
  * знімок = значення реєстру HKCU\\...\\Explorer\\Taskband + ярлики з папки
    %APPDATA%\\Microsoft\\Internet Explorer\\Quick Launch\\User Pinned\\TaskBar;
  * щоб застосувати знімок, зупиняємо Провідник, записуємо знімок, запускаємо Провідник.
    Панель блимає на 2–3 секунди, відкриті вікна Провідника закриваються.
Перед кожним перемиканням поточна панель зберігається в backups/ (останні 10).
"""
import base64
import json
import os
import subprocess
import time
import winreg

TASKBAND = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Taskband"
PINS_DIR = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Internet Explorer",
                        "Quick Launch", "User Pinned", "TaskBar")
NO_WINDOW = 0x08000000


def capture():
    """Поточна панель як словник, який можна зберегти в JSON."""
    values = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, TASKBAND) as k:
            i = 0
            while True:
                try:
                    name, data, typ = winreg.EnumValue(k, i)
                except OSError:
                    break
                if isinstance(data, bytes):
                    data = {"b64": base64.b64encode(data).decode()}
                values.append([name, typ, data])
                i += 1
    except OSError:
        pass
    links = {}
    if os.path.isdir(PINS_DIR):
        for n in os.listdir(PINS_DIR):
            p = os.path.join(PINS_DIR, n)
            if os.path.isfile(p) and is_pin(n):
                with open(p, "rb") as f:
                    links[n] = base64.b64encode(f.read()).decode()
    return {"t": int(time.time()), "values": values, "links": links}


def is_pin(name):
    """Лише ярлики; desktop.ini та інші службові файли не чіпаємо (вони захищені)."""
    return os.path.splitext(name)[1].lower() in (".lnk", ".url")


def pinned_names(snap):
    return sorted(os.path.splitext(n)[0] for n in snap.get("links", {}))


def same(a, b):
    return a and b and a.get("values") == b.get("values") and a.get("links") == b.get("links")


def _write(snap):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, TASKBAND) as k:
        old = []
        i = 0
        while True:
            try:
                old.append(winreg.EnumValue(k, i)[0])
            except OSError:
                break
            i += 1
        for name in old:
            try:
                winreg.DeleteValue(k, name)
            except OSError:
                pass
        for name, typ, data in snap["values"]:
            if isinstance(data, dict):
                data = base64.b64decode(data["b64"])
            winreg.SetValueEx(k, name, 0, typ, data)
    os.makedirs(PINS_DIR, exist_ok=True)
    for n in os.listdir(PINS_DIR):
        p = os.path.join(PINS_DIR, n)
        if os.path.isfile(p) and is_pin(n) and n not in snap["links"]:
            os.remove(p)
    for n, b in snap["links"].items():
        with open(os.path.join(PINS_DIR, n), "wb") as f:
            f.write(base64.b64decode(b))


def explorer_running():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq explorer.exe", "/NH"],
                         capture_output=True, text=True, creationflags=NO_WINDOW).stdout
    return "explorer.exe" in out.lower()


def apply(snap, restart=True):
    """Записує знімок і перезапускає Провідник, щоб панель його підхопила.
    Провідник після примусового завершення Windows перезапускає сама (AutoRestartShell),
    і він стартує зі звичайними правами, навіть якщо Handyman працює від адміна."""
    if not restart:
        _write(snap)
        return
    # спершу зупиняємо Провідник: живий він може переписати реєстр своєю панеллю
    subprocess.run(["taskkill", "/F", "/IM", "explorer.exe"], capture_output=True, creationflags=NO_WINDOW)
    for _ in range(20):
        if not explorer_running():
            break
        time.sleep(0.1)
    try:
        _write(snap)
    finally:
        _ensure_explorer()


def _ensure_explorer():
    for _ in range(50):          # до ~7 с чекаємо, поки Windows підніме Провідник сама
        time.sleep(0.15)
        if explorer_running():
            return
    windir = os.environ.get("WINDIR", r"C:\Windows")
    explorer = os.path.join(windir, "explorer.exe")
    try:
        import ctypes
        admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        admin = False
    if admin:   # не можна, щоб Провідник (а з ним усе, що з нього запускається) став адмінським
        subprocess.Popen([os.path.join(windir, "System32", "runas.exe"), "/trustlevel:0x20000", explorer],
                         creationflags=NO_WINDOW)
    else:
        subprocess.Popen([explorer], creationflags=NO_WINDOW, close_fds=True)


class TaskbarCurtain:
    """full — знімок «як зазвичай», work — «для демонстрації». Обидва з config.json."""

    def __init__(self, home, full=None, work=None, enabled=False, swapped=False,
                 set_swapped=lambda on: None, set_full=lambda snap: None):
        self.backups = os.path.join(home, "backups")
        self.full, self.work, self.enabled = full, work, enabled
        self.set_swapped, self.set_full = set_swapped, set_full
        self.error = None
        # після збою з увімкненою ширмою повертаємо повну панель
        if swapped and full:
            self.show()

    def ready(self):
        return bool(self.enabled and self.full and self.work and not same(self.full, self.work))

    def backup(self):
        os.makedirs(self.backups, exist_ok=True)
        path = os.path.join(self.backups, time.strftime("taskbar-%Y%m%d-%H%M%S.json"))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(capture(), f)
        old = sorted(n for n in os.listdir(self.backups) if n.startswith("taskbar-"))
        for n in old[:-10]:
            try:
                os.remove(os.path.join(self.backups, n))
            except OSError:
                pass
        return path

    def hide(self):
        if not self.ready():
            return
        # «повний» знімок щоразу оновлюємо з поточної панелі: якщо ти закріпив щось нове,
        # після демонстрації воно повернеться разом з усім іншим
        try:
            cur = capture()
            if not same(cur, self.work) and not same(cur, self.full):
                self.full = cur
                self.set_full(cur)
        except Exception:
            pass
        self._switch(self.work, True)

    def show(self):
        if not self.full:
            return
        self._switch(self.full, False)

    def _switch(self, snap, swapped):
        self.error = None
        try:
            if same(capture(), snap):
                self.set_swapped(swapped)
                return
            self.backup()
            apply(snap)
            self.set_swapped(swapped)
        except Exception as e:      # панель — не критично: вікна й ярлики сховані все одно
            self.error = str(e)

    def restore_backup(self):
        """Аварійна кнопка: повернути найсвіжішу резервну копію, зроблену перед перемиканням."""
        try:
            names = sorted(n for n in os.listdir(self.backups) if n.startswith("taskbar-"))
        except OSError:
            names = []
        if not names:
            return False
        with open(os.path.join(self.backups, names[-1]), encoding="utf-8") as f:
            apply(json.load(f))
        self.set_swapped(False)
        return True
