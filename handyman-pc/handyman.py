"""
Handyman для ПК: мультитул з дрібних зручностей, одна іконка на робочому столі.
Зараз уміє: пульт з телефона (курсор, клавіші, пульти для ігор) і «Ширму»
(сховати ігри та PokerStars перед демонстрацією екрана). Далі буде більше.

Запускаєш — з'являється віконце з QR-кодом і значок у треї.
Скануєш QR телефоном один раз, і далі пульт на телефоні працює щоразу,
коли ця програма запущена (вдома, з мобільного інтернету — звідусіль).

Перший запуск Handyman.exe сам «встановлює» програму:
копіює себе в %LOCALAPPDATA%\\Handyman і кладе ярлик на робочий стіл.
Якщо раніше стояв Sofa Remote, переносить його ключ (телефон лишається спареним),
автозапуск і прибирає старий ярлик.
"""
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox

import core


def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


# ---------- збірка: повний Handyman або полегшений Sofa Remote ----------
# Sofa Remote (SofaRemote.exe) — той самий код, але лише вкладка «Загальне», без ширми.
# Ставиться туди ж, де стояв старий Sofa Remote (%LOCALAPPDATA%\SofaRemote), тож оновлення
# зберігає ключ і автозапуск. Позначка "edition": "lite" у його config.json каже Handyman
# не переносити цю установку до себе: обидві програми можуть жити на одному ПК.
# Яку збірку робимо, вирішує файл edition.json, що кладеться всередину exe (див. sofa/).
def _edition():
    for path in (resource("edition.json"), os.environ.get("HANDYMAN_EDITION", "")):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            pass
    return {}


ED = _edition()
LITE = bool(ED.get("lite"))
APP = ED.get("app", "Handyman")                  # назва у вікні, треї, ярлику
SLUG = ED.get("slug", "Handyman")                # папка, exe, автозапуск (лише латиниця)
SHORTCUT = ED.get("shortcut", APP)               # назва ярлика на робочому столі
IPC_PORT = int(ED.get("ipc_port", 47651))        # через нього другий запуск будить перший
LEGACY_IPC_PORT = int(ED.get("legacy_ipc_port", 0))  # порт старого Sofa Remote (до полегшеної збірки)
if ED.get("page_url"):
    core.PAGE_URL = ED["page_url"]
FROZEN = getattr(sys, "frozen", False)
EXE = sys.executable if FROZEN else os.path.abspath(__file__)
APPDATA = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
HOME = os.path.join(APPDATA, SLUG)
CFG = os.path.join(HOME, "config.json")
INSTALLED_EXE = os.path.join(HOME, SLUG + ".exe")
OLD_HOME = os.path.join(APPDATA, "SofaRemote")      # стара назва: Sofa Remote
RUN_NAME, OLD_RUN_NAME = SLUG, "SofaRemote"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NO_WINDOW = 0x08000000
# Копія для режиму адміна: Program Files змінює лише адміністратор, тож задачу з найвищими
# правами не можна тихо «перенацілити», підмінивши exe у профілі користувача.
PF_DIR = os.path.join(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files", SLUG)
PF_EXE = os.path.join(PF_DIR, SLUG + ".exe")
LAUNCH_EXE = INSTALLED_EXE if FROZEN else EXE     # що запускають ярлик і автозапуск

BG, FG, DIM, ACC = "#0f1115", "#e8e6e3", "#6b7180", "#c9a227"
HOTKEY_LABEL = "Ctrl+Alt+H"
_cfg_lock = threading.Lock()


# ---------- налаштування ----------
def load_cfg():
    try:
        with open(CFG, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = {}
    if not cfg.get("key") or (LITE and cfg.get("edition") != "lite"):
        cfg["key"] = cfg.get("key") or core.new_key()
        if LITE:
            cfg["edition"] = "lite"
        save_cfg(cfg)
    return cfg


def sofa_lite_installed():
    """Чи стоїть на цьому ПК полегшений Sofa Remote (тоді Handyman його не чіпає)."""
    try:
        with open(os.path.join(OLD_HOME, "config.json"), encoding="utf-8") as f:
            return json.load(f).get("edition") == "lite"
    except (OSError, ValueError):
        return False


def save_cfg(cfg):
    with _cfg_lock:
        os.makedirs(HOME, exist_ok=True)
        tmp = CFG + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
        os.replace(tmp, CFG)


# ---------- один екземпляр ----------
def ask_running(cmd, port=None):
    try:
        with socket.create_connection(("127.0.0.1", port or IPC_PORT), timeout=1) as s:
            s.sendall(cmd.encode())
        return True
    except OSError:
        return False


def ipc_server(q):
    srv = socket.socket()
    try:
        srv.bind(("127.0.0.1", IPC_PORT))
    except OSError:
        return
    srv.listen(2)

    def loop():
        while True:
            conn, _ = srv.accept()
            with conn:
                q.put(conn.recv(32).decode(errors="ignore").strip())
    threading.Thread(target=loop, daemon=True).start()


# ---------- встановлення, ярлик, автозапуск ----------
def make_shortcut(target):
    old = "" if LITE or sofa_lite_installed() else \
        "Remove-Item -LiteralPath (Join-Path $d 'Sofa Remote.lnk') -ErrorAction SilentlyContinue;"
    desc = "Sofa Remote: керувати комп'ютером з телефона" if LITE else \
        "Мультитул для ПК: пульт з телефона, ширма і т. д."
    ps = ("$d=[Environment]::GetFolderPath('Desktop');" + old +
          f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d '{SHORTCUT}.lnk'));"
          f"$s.TargetPath='{target}';$s.WorkingDirectory='{os.path.dirname(target)}';"
          f"$s.IconLocation='{target},0';$s.Description='{desc}';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   creationflags=NO_WINDOW, check=False)


def self_install():
    """Якщо exe запущено не зі своєї папки (наприклад, із Завантажень) —
    копіюємо його в %LOCALAPPDATA%\\Handyman, робимо ярлик і перезапускаємось звідти."""
    if not FROZEN or os.path.normcase(EXE) == os.path.normcase(INSTALLED_EXE):
        return False
    os.makedirs(HOME, exist_ok=True)
    asked = ask_running("quit")       # стара версія працює — просимо її закритись
    if LITE and LEGACY_IPC_PORT and os.path.isfile(CFG) and not sofa_lite_installed():
        # на ПК стоїть старий повний Sofa Remote (він слухав інший порт) — закриваємо і його
        asked = ask_running("quit", LEGACY_IPC_PORT) or asked
    if asked:
        time.sleep(1.5)
    for _ in range(10):
        try:
            shutil.copy2(EXE, INSTALLED_EXE)
            break
        except OSError:
            time.sleep(0.5)
    else:
        return False
    if LITE:
        load_cfg()                    # ключ старого Sofa Remote лишається, додаємо позначку lite
    else:
        migrate_from_sofa()
    make_shortcut(INSTALLED_EXE)
    subprocess.Popen([INSTALLED_EXE, "--installed"], close_fds=True)
    return True


def migrate_from_sofa():
    """Sofa Remote → Handyman: забираємо ключ (щоб телефон не треба було спарювати заново),
    налаштування й автозапуск, а стару папку прибираємо."""
    import winreg
    if sofa_lite_installed():         # це полегшений Sofa Remote, а не старий: не чіпаємо
        return
    old_cfg = os.path.join(OLD_HOME, "config.json")
    if os.path.isfile(old_cfg) and not os.path.isfile(CFG):
        try:
            shutil.copy2(old_cfg, CFG)
        except OSError:
            pass
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            try:
                winreg.QueryValueEx(k, OLD_RUN_NAME)
                had = True
            except OSError:
                had = False
            if had:
                winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, f'"{INSTALLED_EXE}" --hidden')
                winreg.DeleteValue(k, OLD_RUN_NAME)
    except OSError:
        pass
    if os.path.isdir(OLD_HOME) and os.path.isfile(CFG):
        for _ in range(6):            # стара програма могла ще не встигнути закритись
            shutil.rmtree(OLD_HOME, ignore_errors=True)
            if not os.path.isdir(OLD_HOME):
                break
            time.sleep(0.5)


def autostart_get():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except OSError:
        return False


def autostart_set(on):
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if on:
            cmd = f'"{LAUNCH_EXE}" --hidden' if FROZEN else f'"{sys.executable}" "{EXE}" --hidden'
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass


# ---------- права адміністратора без UAC-вікна щоразу ----------
# Windows не дає звичайній програмі рухати мишу над вікнами, запущеними від адміністратора
# (UIPI), і ховати їх. Тому за згодою користувача один раз (одне вікно UAC) створюємо задачу
# Планувальника «<SLUG>-admin» з найвищими правами. Далі кожен запуск (ярлик, автозапуск,
# повторне відкриття) просто просить Планувальник запустити цю задачу: вже з правами і без питань.
TASK = SLUG + "-admin"


def is_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _ps(script, timeout=60):
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                           "-Command", script], creationflags=NO_WINDOW, capture_output=True,
                          text=True, timeout=timeout)


def admin_task_exists():
    r = subprocess.run(["schtasks", "/Query", "/TN", TASK], creationflags=NO_WINDOW,
                       capture_output=True, text=True)
    return r.returncode == 0


def admin_task_run():
    """Запускає задачу з правами адміністратора. True, якщо Планувальник її прийняв."""
    r = subprocess.run(["schtasks", "/Run", "/TN", TASK], creationflags=NO_WINDOW,
                       capture_output=True, text=True)
    return r.returncode == 0


def admin_setup(remove=False):
    """Виконується вже з правами адміністратора (--admin-setup): створює або прибирає задачу."""
    if remove:
        r = _ps(f"Unregister-ScheduledTask -TaskName '{TASK}' -Confirm:$false -ErrorAction SilentlyContinue")
        shutil.rmtree(PF_DIR, ignore_errors=True)
        return 0
    if FROZEN:
        os.makedirs(PF_DIR, exist_ok=True)
        if os.path.normcase(EXE) != os.path.normcase(PF_EXE):
            for _ in range(12):
                try:
                    shutil.copy2(EXE, PF_EXE)
                    break
                except OSError:          # стара копія ще працює — просимо її закритись
                    ask_running("quit")
                    time.sleep(0.5)
            else:
                return 3
    exe = PF_EXE if FROZEN else sys.executable
    arg = "--hidden --elevated" if FROZEN else f'"{os.path.abspath(__file__)}" --hidden --elevated'
    arg = arg.replace("'", "''")
    script = (
        "$u=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name;"
        f"$a=New-ScheduledTaskAction -Execute '{exe}' -Argument '{arg}' -WorkingDirectory '{PF_DIR if FROZEN else HOME}';"
        "$p=New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive -RunLevel Highest;"
        "$s=New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries "
        "-DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -Priority 5;"
        f"Register-ScheduledTask -TaskName '{TASK}' -Action $a -Principal $p -Settings $s -Force | Out-Null")
    r = _ps(script)
    return 0 if r.returncode == 0 and admin_task_exists() else 1


def admin_request(remove=False):
    """Просить Windows (одне вікно UAC) запустити нас із правами, щоб створити/прибрати задачу.
    Повертає True, якщо все вдалося. Якщо користувач натиснув «Ні» — просто False."""
    exe = EXE if FROZEN else sys.executable
    args = ["--admin-setup"] + (["--remove"] if remove else [])
    if not FROZEN:
        args = [os.path.abspath(__file__)] + args
    arglist = ",".join("'" + a.replace("'", "''") + "'" for a in args)
    try:
        r = _ps(f"$p=Start-Process -FilePath '{exe}' -ArgumentList {arglist} -Verb RunAs -Wait -PassThru;"
                "exit $p.ExitCode", timeout=300)
    except subprocess.TimeoutExpired:
        return False
    return r.returncode == 0 and (admin_task_exists() != remove)


def pf_outdated():
    """Після оновлення в %LOCALAPPDATA% лежить новий exe, а задача досі дивиться на старий
    у Program Files. Тоді просимо UAC ще раз, щоб замінити файл."""
    if not os.path.isfile(INSTALLED_EXE):
        return False
    try:
        a, b = os.stat(INSTALLED_EXE), os.stat(PF_EXE)
    except OSError:
        return True
    return a.st_size != b.st_size or int(a.st_mtime) != int(b.st_mtime)


def relaunch_elevated():
    """Звичайний запуск, а задача з правами вже є — передаємо естафету їй."""
    if not FROZEN or is_admin() or not admin_task_exists():
        return False
    if pf_outdated():
        admin_request()               # одне вікно UAC: оновити копію в Program Files
    return admin_task_run()


def start_task_later(show=True):
    """Після виходу цієї копії: запустити задачу з правами і (за бажанням) показати вікно."""
    script = f"Start-Sleep -Seconds 2; schtasks /Run /TN '{TASK}' | Out-Null;"
    if show:
        script += ("for($i=0;$i -lt 40;$i++){Start-Sleep -Milliseconds 500;"
                   f"try{{$c=New-Object Net.Sockets.TcpClient('127.0.0.1',{IPC_PORT});"
                   "$b=[Text.Encoding]::ASCII.GetBytes('show');$c.GetStream().Write($b,0,$b.Length);"
                   "$c.Close();break}catch{}}")
    subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
                     creationflags=NO_WINDOW, close_fds=True)


def respawn_later(*args):
    """Запускає нову копію себе за 2 секунди (коли ця вже закриється)."""
    exe = EXE.replace("'", "''")
    tail = "".join(" '" + a.replace("'", "''") + "'" for a in args)
    subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command",
                      f"Start-Sleep -Seconds 2; & '{exe}'{tail}"],
                     creationflags=NO_WINDOW, close_fds=True)


# ---------- вікно ----------
class App:
    def __init__(self, hidden, first=False):
        from winput import WinInput
        self.q = queue.Queue()
        ipc_server(self.q)
        self.cfg = load_cfg()
        self.inp = WinInput()
        self.inp.mag_setup()
        self.relay = None
        self.last_cmd = 0.0
        self.stealth = None
        if not LITE:
            from stealth import Stealth, hotkey_thread
            if "stealth_rules" not in self.cfg:
                self.cfg["stealth_rules"] = list(core.DEFAULT_STEALTH_RULES)
            from desktop import DesktopCurtain
            from taskbar import TaskbarCurtain
            self.desk = DesktopCurtain(self.cfg.get("desk_hide", []), saved=self.cfg.get("desk_hidden"),
                                       save=lambda h: self.cfg_set("desk_hidden", h))
            self.tb = TaskbarCurtain(HOME, self.cfg.get("tb_full"), self.cfg.get("tb_work"),
                                     bool(self.cfg.get("tb_on")), bool(self.cfg.get("tb_swapped")),
                                     set_swapped=lambda on: self.cfg_set("tb_swapped", on),
                                     set_full=lambda snap: self.cfg_set("tb_full", snap))
            self.stealth = Stealth(self.cfg["stealth_rules"], on_change=lambda: self.q.put("stealth"),
                                   saved=self.cfg.get("stealth_hidden"), save=self.save_hidden,
                                   extras=[self.desk, self.tb])
            self.hotkey_ok = hotkey_thread(lambda: self.q.put("toggle_stealth"))

        self.root = tk.Tk()
        self.root.title(APP)
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        try:
            self.root.iconbitmap(resource("icon.ico"))
        except tk.TclError:
            pass
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self.tray = None
        self.build()
        self.start_relay()
        self.tray = self.make_tray()
        self.render_stealth()
        if hidden:
            self.root.withdraw()
        self.root.after(150, self.poll)
        # Одразу після встановлення пропонуємо права адміністратора (PokerStars та ігри
        # часто запущені від адміна). Задача дивиться на копію в Program Files.
        if first and FROZEN and not LITE and not admin_task_exists() and not self.cfg.get("admin_asked"):
            self.cfg_set("admin_asked", True)
            self.root.after(1200, lambda: (self.admin.set(True), self.toggle_admin()))

    def build(self):
        r = self.root
        tk.Label(r, text=("🛋  " if LITE else "🛠  ") + APP, bg=BG, fg=FG, font=("Segoe UI", 16, "bold")).pack(pady=(16, 2))
        tk.Label(r, text="Відскануй камерою телефона — і керуй ПК з дивана",
                 bg=BG, fg=DIM, font=("Segoe UI", 10)).pack()
        self.qr_label = tk.Label(r, bg="white", bd=0)
        self.qr_label.pack(padx=24, pady=12)
        self.code_label = tk.Label(r, bg=BG, fg=ACC, font=("Consolas", 12), cursor="hand2")
        self.code_label.pack()
        self.code_label.bind("<Button-1>", lambda e: self.copy_link())
        tk.Label(r, text="(клац — скопіювати посилання)", bg=BG, fg=DIM, font=("Segoe UI", 8)).pack()

        if not LITE:
            self.build_stealth()
        self.status = tk.Label(r, text="Підключаюсь…", bg=BG, fg=DIM, font=("Segoe UI", 10))
        self.status.pack(pady=(10, 4))
        self.build_bottom()

    def build_stealth(self):
        r = self.root
        # ---- Ширма: сховати ігри й усе зайве перед демонстрацією екрана ----
        box = tk.Frame(r, bg="#171a20", padx=12, pady=10)
        box.pack(fill="x", padx=16, pady=(12, 0))
        self.stealth_btn = tk.Button(box, command=lambda: self.stealth.set(None), relief="flat",
                                     font=("Segoe UI", 11, "bold"), padx=10, pady=6)
        self.stealth_btn.pack(fill="x")
        hint = f"або {HOTKEY_LABEL} з будь-якого місця" if self.hotkey_ok else \
            f"{HOTKEY_LABEL} зайнята іншою програмою, тож тільки кнопкою"
        tk.Label(box, text=hint, bg="#171a20", fg=DIM, font=("Segoe UI", 8)).pack(pady=(4, 0))
        self.stealth_info = tk.Label(box, bg="#171a20", fg=DIM, font=("Segoe UI", 9), wraplength=330, justify="center")
        self.stealth_info.pack(pady=(2, 4))
        row = tk.Frame(box, bg="#171a20")
        row.pack()
        for text, fn in (("🖱 Ярлики на столі", self.pick_desktop), ("📌 Панель задач", self.pick_taskbar),
                         ("Вікна програм…", self.edit_rules)):
            tk.Button(row, text=text, command=fn, bg="#1f232b", fg=FG, relief="flat",
                      activebackground="#3a4150", activeforeground=FG, padx=10, pady=2,
                      font=("Segoe UI", 9)).pack(side="left", padx=3)
        self.render_stealth()

    def build_bottom(self):
        r = self.root
        self.auto = tk.BooleanVar(value=autostart_get())
        tk.Checkbutton(r, text="Запускати разом з Windows (у треї)", variable=self.auto,
                       command=lambda: autostart_set(self.auto.get()), bg=BG, fg=FG,
                       selectcolor="#1f232b", activebackground=BG, activeforeground=FG,
                       font=("Segoe UI", 10)).pack(pady=4)
        self.admin = tk.BooleanVar(value=is_admin() and admin_task_exists())
        tk.Checkbutton(r, text="Керувати й програмами «від адміністратора»", variable=self.admin,
                       command=self.toggle_admin, bg=BG, fg=FG,
                       selectcolor="#1f232b", activebackground=BG, activeforeground=FG,
                       font=("Segoe UI", 10)).pack(pady=(0, 4))
        row = tk.Frame(r, bg=BG)
        row.pack(pady=(6, 16))
        for text, fn in (("Сховати в трей", self.hide), ("Ярлик на стіл", self.shortcut),
                         ("Новий ключ", self.rekey)):
            tk.Button(row, text=text, command=fn, bg="#1f232b", fg=FG, relief="flat",
                      activebackground="#3a4150", activeforeground=FG, padx=10, pady=4,
                      font=("Segoe UI", 9)).pack(side="left", padx=4)
        self.render_key()

    def render_key(self):
        import qrcode
        from PIL import ImageTk
        url = core.pair_url(self.cfg["key"])
        img = qrcode.make(url, box_size=6, border=2).get_image().convert("RGB")
        self._qr = ImageTk.PhotoImage(img)
        self.qr_label.configure(image=self._qr)
        k = self.cfg["key"]
        self.code_label.configure(text=" ".join(k[i:i + 4] for i in range(0, len(k), 4)))

    # ---- ширма ----
    def cfg_set(self, k, v):
        self.cfg[k] = v
        save_cfg(self.cfg)

    def save_hidden(self, hidden):
        self.cfg["stealth_hidden"] = hidden
        save_cfg(self.cfg)

    def render_stealth(self):
        st = self.stealth
        if st is None:
            return
        if st.active:
            self.stealth_btn.configure(text="👀  Повернути все назад", bg="#2c3b2a", fg="#9be08a",
                                       activebackground="#3a4a38", activeforeground="#9be08a")
            n = len(st.hidden)
            parts = [f"Сховано вікон: {n}", f"ярликів: {len(self.desk.hidden)}"]
            if self.tb.ready():
                parts.append("панель: перемикаю…" if st.busy else "панель: робоча")
            msg = ", ".join(parts) + "."
            warn = []
            if st.failed:
                warn.append("Не вдалося сховати: " + ", ".join(sorted(st.failed)) +
                            " (запущено від адміністратора). Постав галочку «Керувати й програмами від адміністратора».")
            if self.desk.failed:
                warn.append("Ці ярлики спільні для всіх користувачів, їх ховає лише режим адміна: " +
                            ", ".join(self.desk.failed[:6]) + ".")
            if self.tb.error:
                warn.append("Панель не перемкнулась: " + self.tb.error[:80])
            if warn:
                msg += "\n" + "\n".join(warn)
            self.stealth_info.configure(text=msg, fg="#e5a073" if warn else "#9be08a")
        else:
            self.stealth_btn.configure(text="🙈  Сховати зайве", bg="#2a2418", fg=ACC,
                                       activebackground="#3a3220", activeforeground=ACC)
            rules = ", ".join(st.rules) or "нічого"
            names = sorted(self.desk.names, key=str.lower)
            desk = (f"Ярлики ({len(names)}): " + ", ".join(names[:6]) + ("…" if len(names) > 6 else "")) if names \
                else "Ярлики ще не вибрані: натисни «Вибрати ярлики на столі»."
            tb = "Панель задач: " + ("ховаю " + ", ".join(self.tb_hidden_names()) if self.tb.ready()
                                     else "не налаштована (експериментально)")
            text = f"Вікна: {rules}\n{desk}\n{tb}"
            if st.busy:
                text = "Повертаю панель задач…"
            self.stealth_info.configure(text=text, fg=DIM)

        if self.tray:
            try:
                from PIL import Image
                self.tray.icon = Image.open(resource("icon-gray.png" if st.active else "icon.png"))
                self.tray.title = APP + (" · ширма увімкнена" if st.active else "")
                self.tray.update_menu()
            except Exception:
                pass

    def edit_rules(self):
        """Віконце зі списком: що саме ховати. Можна вписати слово або вибрати з відкритих програм."""
        from stealth import running_apps
        w = tk.Toplevel(self.root)
        w.title("Що ховати")
        w.configure(bg=BG)
        w.resizable(False, False)
        w.transient(self.root)
        tk.Label(w, text="Слово з назви програми або заголовка вікна,\nпо одному в рядку (наприклад, pokerstars):",
                 bg=BG, fg=FG, font=("Segoe UI", 10), justify="left").pack(anchor="w", padx=14, pady=(12, 4))
        txt = tk.Text(w, width=34, height=8, bg="#151820", fg=FG, insertbackground=FG, relief="flat",
                      font=("Consolas", 11))
        txt.pack(padx=14)
        txt.insert("1.0", "\n".join(self.stealth.rules))

        tk.Label(w, text="Зараз відкриті програми (подвійний клік — додати):", bg=BG, fg=DIM,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=14, pady=(10, 2))
        lst = tk.Listbox(w, width=46, height=8, bg="#151820", fg=FG, relief="flat", font=("Segoe UI", 9),
                         selectbackground="#3a4150", activestyle="none")
        lst.pack(padx=14)
        apps = running_apps()
        for exe, title in apps:
            lst.insert("end", f"{exe}  ·  {title[:40]}")

        def add(_=None):
            sel = lst.curselection()
            if not sel:
                return
            word = apps[sel[0]][0].lower().removesuffix(".exe")
            cur = [x.strip().lower() for x in txt.get("1.0", "end").splitlines()]
            if word not in cur:
                body = txt.get("1.0", "end").rstrip("\n")
                txt.delete("1.0", "end")
                txt.insert("1.0", (body + "\n" if body else "") + word)
        lst.bind("<Double-Button-1>", add)

        def save():
            rules = core.clean_rules(txt.get("1.0", "end").splitlines())
            self.cfg["stealth_rules"] = rules
            save_cfg(self.cfg)
            self.stealth.set_rules(rules)
            self.render_stealth()
            w.destroy()

        row = tk.Frame(w, bg=BG)
        row.pack(pady=12)
        for text, fn in (("Додати вибрану", add), ("Зберегти", save), ("Скасувати", w.destroy)):
            tk.Button(row, text=text, command=fn, bg="#1f232b", fg=FG, relief="flat",
                      activebackground="#3a4150", activeforeground=FG, padx=10, pady=4,
                      font=("Segoe UI", 9)).pack(side="left", padx=4)


    def tb_hidden_names(self):
        import taskbar
        if not (self.tb.full and self.tb.work):
            return []
        return sorted(set(taskbar.pinned_names(self.tb.full)) - set(taskbar.pinned_names(self.tb.work)))

    def pick_taskbar(self):
        """Експериментально: людина сама відкріплює значки, ми запам'ятовуємо панель «до» і «після»
        і далі перемикаємо ці два знімки з перезапуском Провідника."""
        import taskbar
        if self.stealth.active:
            messagebox.showinfo(APP, "Спершу поверни все назад.")
            return
        w = tk.Toplevel(self.root)
        w.title("Панель задач (експериментально)")
        w.configure(bg=BG)
        w.resizable(False, False)
        w.attributes("-topmost", True)
        full = taskbar.capture()
        txt = ("1. Зараз відкріпи з панелі задач значки, які треба ховати: правий клік → "
               "«Відкріпити від панелі завдань».\n"
               "2. Натисни «Готово». Handyman запам'ятає панель без них і одразу поверне їх назад.\n\n"
               "⚠ Це експеримент. Windows 11 не дає програмам ховати чужі значки, тож Ширма "
               "перезапускає Провідник з іншим знімком панелі. Що може піти не так:\n"
               "• панель блимає 2–3 с, відкриті вікна Провідника (папки) закриваються;\n"
               "• після оновлення Windows може ігнорувати знімок: значки просто не зникнуть;\n"
               "• у гіршому разі значки змішаються. Тоді «Відновити з копії»: перед кожним "
               "перемиканням панель зберігається.")
        tk.Label(w, text=txt, bg=BG, fg=FG, font=("Segoe UI", 10), justify="left",
                 wraplength=420).pack(anchor="w", padx=14, pady=(12, 6))
        if self.tb.ready():
            tk.Label(w, text="Зараз ховаю: " + ", ".join(self.tb_hidden_names()), bg=BG, fg=ACC,
                     font=("Segoe UI", 9), wraplength=420, justify="left").pack(anchor="w", padx=14)

        def done():
            work = taskbar.capture()
            gone = sorted(set(taskbar.pinned_names(full)) - set(taskbar.pinned_names(work)))
            if taskbar.same(full, work):
                messagebox.showinfo(APP, "Панель не змінилась. Спершу відкріпи значки, потім «Готово».", parent=w)
                return
            self.tb.full, self.tb.work, self.tb.enabled = full, work, True
            self.cfg_set("tb_full", full)
            self.cfg_set("tb_work", work)
            self.cfg_set("tb_on", True)
            w.destroy()
            self.render_stealth()
            messagebox.showinfo(APP, "Запам'ятав. Ховатиму: " + (", ".join(gone) or "відкріплені значки") +
                                ".\n\nЗараз поверну їх на панель (Провідник перезапуститься).")
            threading.Thread(target=self.tb.show, daemon=True).start()

        def off():
            self.tb.enabled = False
            self.cfg_set("tb_on", False)
            w.destroy()
            self.render_stealth()

        def restore():
            if not messagebox.askyesno(APP, "Повернути панель з останньої резервної копії?\n"
                                            "Провідник перезапуститься.", parent=w):
                return
            threading.Thread(target=self.tb.restore_backup, daemon=True).start()
            w.destroy()

        row = tk.Frame(w, bg=BG)
        row.pack(pady=10)
        for text, fn in (("Готово", done), ("Вимкнути для панелі", off), ("Відновити з копії", restore),
                         ("Скасувати", w.destroy)):
            tk.Button(row, text=text, command=fn, bg="#1f232b", fg=FG, relief="flat",
                      activebackground="#3a4150", activeforeground=FG, padx=8, pady=4,
                      font=("Segoe UI", 9)).pack(side="left", padx=3)

    def pick_desktop(self):
        """Вибір кліками: людина виділяє ярлики прямо на робочому столі, ми читаємо виділення."""
        import desktop
        if self.stealth.active:
            messagebox.showinfo(APP, "Спершу поверни все назад, потім вибирай ярлики.")
            return
        self.root.withdraw()                 # щоб вікно Handyman не закривало значки
        w = tk.Toplevel(self.root)
        w.title("Вибери ярлики, які ховати")
        w.configure(bg=BG)
        w.resizable(False, False)
        w.attributes("-topmost", True)
        w.geometry("+%d+%d" % (w.winfo_screenwidth() - 440, 60))
        tk.Label(w, text="Виділи на робочому столі ярлики, які треба ховати:\n"
                         "клацай по них, тримаючи Ctrl (або обведи рамкою мишею).\n"
                         "Потім натисни «Запам'ятати».",
                 bg=BG, fg=FG, font=("Segoe UI", 10), justify="left").pack(anchor="w", padx=14, pady=(12, 6))
        live = tk.Label(w, bg="#151820", fg=ACC, font=("Segoe UI", 10), justify="left", wraplength=380,
                        anchor="w", padx=8, pady=6, width=46, height=6)
        live.pack(padx=14)
        files = {n for n, _ in desktop.items()} | set(self.desk.names)
        cur = {"sel": []}

        def tick():
            if not w.winfo_exists():
                return
            try:
                sel = desktop.selected_names()
                err = None
            except Exception as e:
                sel, err = [], str(e)
            cur["sel"] = sel
            if err:
                live.configure(text="Не вдалося прочитати стіл: " + err, fg="#e5a073")
            elif sel:
                bad = [n for n in sel if n not in files]
                txt = f"Виділено {len(sel)}: " + ", ".join(sel)
                if bad:
                    txt += "\n(не ярлики, їх не сховати: " + ", ".join(bad) + ")"
                live.configure(text=txt, fg=ACC)
            else:
                live.configure(text="Поки нічого не виділено.", fg=DIM)
            w.after(400, tick)

        def close():
            w.destroy()
            self.show()
            self.render_stealth()

        def remember():
            chosen = [n for n in cur["sel"] if n in files]
            if not chosen:
                messagebox.showinfo(APP, "Виділи хоча б один ярлик на столі.", parent=w)
                return
            self.desk.names = set(chosen)
            self.cfg_set("desk_hide", sorted(chosen))
            close()

        def clear():
            self.desk.names = set()
            self.cfg_set("desk_hide", [])
            close()

        if self.desk.names:
            tk.Label(w, text="Зараз ховаю: " + ", ".join(sorted(self.desk.names)), bg=BG, fg=DIM,
                     font=("Segoe UI", 9), wraplength=400, justify="left").pack(anchor="w", padx=14, pady=(6, 0))
        if desktop.shows_hidden_files():
            tk.Label(w, text="ℹ У Провіднику ввімкнено «Показувати приховані елементи». На час ширми я його "
                             "вимикатиму, а потім поверну як було.",
                     bg=BG, fg="#e5a073", font=("Segoe UI", 9), wraplength=400, justify="left").pack(anchor="w", padx=14)
        row = tk.Frame(w, bg=BG)
        row.pack(pady=10)
        for text, fn in (("Запам'ятати", remember), ("Очистити список", clear), ("Скасувати", close)):
            tk.Button(row, text=text, command=fn, bg="#1f232b", fg=FG, relief="flat",
                      activebackground="#3a4150", activeforeground=FG, padx=10, pady=4,
                      font=("Segoe UI", 9)).pack(side="left", padx=4)
        w.protocol("WM_DELETE_WINDOW", close)
        tick()

    def toggle_admin(self):
        want = self.admin.get()
        if want:
            if not messagebox.askyesno(APP, "Деякі програми (наприклад, PokerStars або ігри) запущені "
                                            "від адміністратора, і без прав пульт не може ними керувати "
                                            "чи ховати їх.\n\nWindows один раз спитає дозвіл. Далі "
                                            f"{APP} сам запускатиметься з правами, без питань.\n\nПродовжити?"):
                self.admin.set(False)
                return
        if not admin_request(remove=not want):
            self.admin.set(not want)
            messagebox.showwarning(APP, "Не вийшло: Windows не дала дозволу. Пульт працює як і раніше, "
                                        "лише без програм «від адміністратора».")
            return
        if want and not is_admin():
            self.restart_elevated()

    def restart_elevated(self):
        """Закриваємось, а за 2 секунди Планувальник запускає нас уже з правами (чисто,
        як окрему програму), і вікно показується знову."""
        start_task_later(show=True)
        self.quit()

    def copy_link(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(core.pair_url(self.cfg["key"]))

    # ---- зв'язок ----
    def start_relay(self):
        from relay import Relay
        if self.relay:
            self.relay.stop()
        self.relay = Relay(self.cfg["key"], self.inp,
                           on_status=lambda s: self.q.put(("status", s)),
                           on_command=self.touch, stealth=self.stealth)
        self.relay.start()

    def touch(self):
        self.last_cmd = time.time()

    def show_status(self, up):
        n = sum(up.values())
        if n:
            self.status.configure(text=f"🟢 На зв'язку ({n} з {len(up)} серверів)", fg="#9be08a")
        else:
            self.status.configure(text="🔴 Немає зв'язку з сервером. Перевір інтернет.", fg="#e57373")

    # ---- дії ----
    def hide(self):
        self.root.withdraw()

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(300, lambda: self.root.attributes("-topmost", False))

    def shortcut(self):
        make_shortcut(LAUNCH_EXE)
        messagebox.showinfo(APP, f"Ярлик «{APP}» тепер на робочому столі.")

    def rekey(self):
        if not messagebox.askyesno(APP, "Створити новий ключ?\n\nСтарий пульт на телефоні перестане "
                                        "працювати, треба буде відсканувати новий QR."):
            return
        self.cfg["key"] = core.new_key()
        save_cfg(self.cfg)
        self.render_key()
        self.start_relay()

    def quit(self):
        try:
            if self.stealth:
                self.stealth.set(False, wait=True)   # ніколи не лишаємо нічого схованим
                while self.stealth.busy:
                    time.sleep(0.1)
        except Exception:
            pass
        try:
            self.tray.stop()
        except Exception:
            pass
        if self.relay:
            self.relay.stop()
        self.root.destroy()

    def make_tray(self):
        try:
            import pystray
            from PIL import Image
            items = [pystray.MenuItem("Показати QR", lambda: self.q.put("show"), default=True)]
            if self.stealth:
                items.append(pystray.MenuItem(f"Сховати зайве ({HOTKEY_LABEL})", lambda: self.q.put("toggle_stealth"),
                                              checked=lambda item: self.stealth.active))
            items.append(pystray.MenuItem("Вийти", lambda: self.q.put("quit")))
            icon = pystray.Icon(SLUG, Image.open(resource("icon.png")), APP, menu=pystray.Menu(*items))
            icon.run_detached()
            return icon
        except Exception:
            return None

    def poll(self):
        try:
            while True:
                m = self.q.get_nowait()
                if m == "show":
                    self.show()
                elif m == "quit":
                    self.quit()
                    return
                elif m == "toggle_stealth" and self.stealth:
                    self.stealth.set(None)
                elif m == "stealth":
                    self.render_stealth()
                    if self.relay:
                        self.relay.publish_state_soon()
                elif isinstance(m, tuple) and m[0] == "status":
                    self.show_status(m[1])
        except queue.Empty:
            pass
        self.root.after(150, self.poll)

    def run(self):
        self.root.mainloop()


def selftest(out_path):
    """Перевірка для збірки в GitHub Actions: усе імпортується, QR малюється,
    а зашифрована команда реально проходить через публічний брокер і виконується."""
    import qrcode  # noqa: F401
    import pystray._win32  # noqa: F401  (бекенд трею, PyInstaller інколи його губить)
    from PIL import Image
    import winput
    from relay import Relay
    report = {"app": APP, "slug": SLUG, "lite": LITE, "home": HOME, "ipc_port": IPC_PORT, "pair_url": core.pair_url("KEY")}
    Image.open(resource("icon.png")).load()
    if not LITE:
        Image.open(resource("icon-gray.png")).load()
    qrcode.make(core.pair_url(core.new_key())).get_image()
    report["winput_keys"] = len(winput.KEYS)

    class Probe:
        got = []
        def __getattr__(self, n):
            return lambda *a: self.got.append([n, *a])
        def mag_on(self):
            return False

    key, probe = core.new_key(), Probe()
    r = Relay(key, probe)
    r.start()
    for _ in range(60):
        if any(r.up.values()):
            break
        time.sleep(0.5)
    report["brokers"] = dict(r.up)
    cmd_topic, _ = core.topics(key)
    env = core.envelope(key, {"s": "selftest", "n": 1, "t": int(time.time() * 1000),
                              "c": [{"a": "move", "dx": 3, "dy": 4}, {"a": "key", "k": "alt+tab"}]})
    forged = core.envelope(core.new_key(), {"s": "x", "n": 1, "t": int(time.time() * 1000), "c": [{"a": "text", "s": "evil"}]})
    for c in r.clients:
        if c.is_connected():
            c.publish(cmd_topic, forged)
            c.publish(cmd_topic, env)
            break
    for _ in range(30):
        if probe.got:
            break
        time.sleep(0.5)
    time.sleep(1)
    r.stop()
    report["got"] = probe.got
    ok = probe.got == [["move", 3, 4], ["key", "alt+tab"]]
    def dump():
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
    if not LITE:
        # пишемо звіт після кожного етапу: якщо щось зависне, CI покаже, де саме
        for name, fn in (("stealth", selftest_stealth), ("desktop", selftest_desktop),
                         ("desk_pick", selftest_desk_pick), ("taskbar", selftest_taskbar)):
            report["_running"] = name
            dump()
            report[name] = fn()
            ok = ok and report[name].get("ok", False)
        report.pop("_running", None)
    report["ok"] = ok
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    sys.exit(0 if ok else 1)


def selftest_stealth():
    """Ширма по-справжньому: відкриваємо окреме вікно-приманку в іншому процесі,
    ховаємо його правилом, переконуємось, що його не видно, і повертаємо."""
    import stealth
    title = "SofaStealthProbe"
    cmd = [EXE] if FROZEN else [sys.executable, EXE]
    p = subprocess.Popen(cmd + ["--probe-window", title])
    rep = {}
    try:
        def probe_hwnds():
            return [w[0] for w in stealth.visible_windows() if w[3] == title]
        for _ in range(40):
            if probe_hwnds():
                break
            time.sleep(0.5)
        before = probe_hwnds()
        rep["seen"] = bool(before)
        st = stealth.Stealth(["sofastealthprobe"])
        st.set(True)
        time.sleep(0.3)
        rep["hidden"] = len(st.hidden)
        rep["visible_while_hidden"] = bool(probe_hwnds())
        st.set(False)
        time.sleep(0.3)
        rep["visible_after"] = bool(probe_hwnds())
        rep["match"] = [core.stealth_match(["pokerstars"], "PokerStars.exe", ""),
                        core.stealth_match(["pokerstars.exe"], "", "PokerStars Lobby"),
                        not core.stealth_match(["steam"], "chrome.exe", "Google Docs")]
        rep["ok"] = (rep["seen"] and rep["hidden"] >= 1 and not rep["visible_while_hidden"]
                     and rep["visible_after"] and all(rep["match"]))
    except Exception as e:
        rep["error"] = repr(e)
        rep["ok"] = False
    finally:
        p.kill()
    return rep


def selftest_desktop():
    """Ширма для столу на тимчасовій папці: ховає вибране й повертає (і після «збою»)."""
    import tempfile
    import desktop
    rep = {}
    try:
        d = tempfile.mkdtemp()
        for n in ("Work.lnk", "Game.lnk", "Hearthstone.url", "desktop.ini"):
            open(os.path.join(d, n), "w").close()
        saved = []
        orig_show = desktop.shows_hidden_files()
        desktop.set_show_hidden(True)   # як у людини: показ прихованих увімкнено
        cur = desktop.DesktopCurtain(["Game", "Hearthstone"], save=lambda h: saved.__setitem__(slice(None), h), dirs=[d])
        rep["items"] = [n for n, _ in desktop.items([d])]
        cur.hide()
        rep["visible_while_hidden"] = [n for n, _ in desktop.items([d])]
        rep["saved"] = len([p for p in saved if p != desktop.SHOWHIDDEN_MARK])
        rep["showhidden_off_while_hidden"] = not desktop.shows_hidden_files()
        cur2 = desktop.DesktopCurtain(["Game"], saved=list(saved), dirs=[d])   # як після збою
        rep["visible_after"] = [n for n, _ in desktop.items([d])]
        rep["desktop_dirs"] = desktop.desktop_dirs()
        rep["showhidden_restored"] = desktop.shows_hidden_files()
        desktop.set_show_hidden(orig_show)
        rep["ok"] = (rep["showhidden_off_while_hidden"] and rep["showhidden_restored"] and rep["items"] == ["Game", "Hearthstone", "Work"] and rep["visible_while_hidden"] == ["Work"]
                     and rep["saved"] == 2 and rep["visible_after"] == rep["items"] and not cur2.hidden
                     and bool(rep["desktop_dirs"]))
    except Exception as e:
        rep["error"] = repr(e)
        rep["ok"] = False
    return rep


def selftest_desk_pick():
    """Вибір кліками на справжньому робочому столі: кладемо два ярлики, виділяємо один
    (як Ctrl+клік), читаємо виділення, ховаємо вибране і повертаємо."""
    import desktop
    rep = {}
    made = []
    try:
        d = desktop.known_folder(desktop.FOLDERID_Desktop)
        for n in ("HandymanPickA.url", "HandymanPickB.url"):
            p = os.path.join(d, n)
            with open(p, "w") as f:
                f.write("[InternetShortcut]\nURL=https://example.com/\n")
            made.append(p)
        desktop.refresh(made)
        rep["listview"] = bool(desktop.desktop_listview())
        for _ in range(40):
            if {"HandymanPickA", "HandymanPickB"} <= set(desktop.all_names()):
                break
            time.sleep(0.25)
        rep["on_desktop"] = sorted(n for n in desktop.all_names() if n.startswith("HandymanPick"))
        desktop.select_for_test({"HandymanPickA"})
        time.sleep(0.3)
        rep["selected"] = desktop.selected_names()
        cur = desktop.DesktopCurtain([n for n in rep["selected"] if n.startswith("HandymanPick")])
        cur.hide()
        rep["visible_while_hidden"] = sorted(n for n, _ in desktop.items() if n.startswith("HandymanPick"))
        cur.show()
        rep["visible_after"] = sorted(n for n, _ in desktop.items() if n.startswith("HandymanPick"))
        rep["ok"] = (rep["on_desktop"] == ["HandymanPickA", "HandymanPickB"] and rep["selected"] == ["HandymanPickA"]
                     and rep["visible_while_hidden"] == ["HandymanPickB"]
                     and rep["visible_after"] == ["HandymanPickA", "HandymanPickB"])
    except Exception as e:
        rep["error"] = repr(e)
        rep["ok"] = False
    finally:
        for p in made:
            try:
                os.remove(p)
            except OSError:
                pass
    return rep


def selftest_taskbar():
    """Знімки панелі: справжній запис у реєстр і папку закріплень + перезапуск Провідника."""
    import tempfile
    import taskbar
    rep = {}
    try:
        orig = taskbar.capture()
        rep["pins"] = taskbar.pinned_names(orig)
        work = json.loads(json.dumps(orig))
        work["values"].append(["HandymanSelftest", 1, "x"])     # 1 = REG_SZ
        swapped = []
        home = tempfile.mkdtemp()
        cur = taskbar.TaskbarCurtain(home, orig, work, True, set_swapped=swapped.append)
        rep["explorer_before"] = taskbar.explorer_running()
        cur.hide()
        rep["hide_error"] = cur.error
        rep["after_hide_has_test_value"] = any(v[0] == "HandymanSelftest" for v in taskbar.capture()["values"])
        for _ in range(30):
            if taskbar.explorer_running():
                break
            time.sleep(0.3)
        rep["explorer_after_restart"] = taskbar.explorer_running()
        cur.show()
        rep["restored"] = taskbar.same(taskbar.capture(), orig)
        rep["backups"] = len(os.listdir(os.path.join(home, "backups")))
        rep["swapped"] = swapped
        rep["error"] = cur.error
        rep["ok"] = (rep["after_hide_has_test_value"] and rep["restored"] and rep["backups"] == 2
                     and swapped == [True, False] and not cur.error
                     and (rep["explorer_after_restart"] or not rep["explorer_before"]))
    except Exception as e:
        rep["error"] = repr(e)
        rep["ok"] = False
    return rep


def probe_window(title):
    r = tk.Tk()
    r.title(title)
    r.geometry("240x80")
    tk.Label(r, text=title).pack(expand=True)
    r.after(60_000, r.destroy)
    r.mainloop()


def main():
    if sys.platform != "win32":
        sys.exit(f"{APP} працює тільки на Windows.")
    # Усе, що ми запускаємо (свою нову копію, задачу через PowerShell, UAC), має бути окремою
    # програмою, а не «дочірнім процесом» PyInstaller. Інакше дитина бере тимчасову папку
    # _MEI батька, а батько при виході її видаляє → «Failed to load Python DLL ... _MEI…».
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    args = sys.argv[1:]
    if args[:1] == ["--admin-flow-test"]:   # для CI: «Так» у UAC → права → перезапуск через задачу
        ok = admin_request()
        start_task_later(show=True)
        sys.exit(0 if ok else 4)
    if args[:1] == ["--respawn-test"]:      # для CI: перезапуск себе, як після «права адміна»
        respawn_later("--probe-window", "RespawnProbe")
        return
    if args[:1] == ["--probe-window"]:
        probe_window(args[1] if len(args) > 1 else "probe")
        return
    if args[:1] == ["--admin-setup"]:
        sys.exit(admin_setup(remove="--remove" in args))
    if args[:1] == ["--selftest"]:
        selftest(args[1] if len(args) > 1 else "selftest.json")
        return
    if "--elevated" not in args and self_install():
        return
    if ask_running("show"):          # вже запущено — просто показуємо вікно
        return
    if "--elevated" not in args and relaunch_elevated():
        if "--hidden" not in args:    # задача стартує в треї; клацнули ярлик — показуємо вікно
            for _ in range(30):
                time.sleep(0.5)
                if ask_running("show"):
                    break
        return                        # далі працює копія з правами адміністратора
    App(hidden="--hidden" in args, first="--installed" in args).run()


if __name__ == "__main__":
    main()
