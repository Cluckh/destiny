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
            cmd = f'"{EXE}" --hidden' if FROZEN else f'"{sys.executable}" "{EXE}" --hidden'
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
        return 0
    exe = INSTALLED_EXE if FROZEN else sys.executable
    arg = "--hidden --elevated" if FROZEN else f'"{os.path.abspath(__file__)}" --hidden --elevated'
    arg = arg.replace("'", "''")
    script = (
        "$u=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name;"
        f"$a=New-ScheduledTaskAction -Execute '{exe}' -Argument '{arg}' -WorkingDirectory '{HOME}';"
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


def relaunch_elevated():
    """Звичайний запуск, а задача з правами вже є — передаємо естафету їй."""
    if not FROZEN or is_admin() or not admin_task_exists():
        return False
    return admin_task_run()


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
            self.stealth = Stealth(self.cfg["stealth_rules"], on_change=lambda: self.q.put("stealth"),
                                   saved=self.cfg.get("stealth_hidden"), save=self.save_hidden)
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
        # Одразу після встановлення один раз пропонуємо права адміністратора
        if first and FROZEN and not self.admin.get() and not self.cfg.get("admin_asked"):
            self.cfg["admin_asked"] = True
            save_cfg(self.cfg)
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
        tk.Button(box, text="Що ховати…", command=self.edit_rules, bg="#1f232b", fg=FG, relief="flat",
                  activebackground="#3a4150", activeforeground=FG, padx=10, pady=2,
                  font=("Segoe UI", 9)).pack()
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
            msg = f"Сховано вікон: {n}. Нові вікна цих програм теж ховаються." if n else \
                "Ширма увімкнена, але жодної програми зі списку зараз не відкрито."
            if st.failed:
                msg += "\nНе вдалося сховати: " + ", ".join(sorted(st.failed)) + \
                    " (запущено від адміністратора; постав галочку «Керувати й програмами від адміністратора»)."
            self.stealth_info.configure(text=msg, fg="#e5a073" if st.failed else "#9be08a")
        else:
            self.stealth_btn.configure(text="🙈  Сховати зайве", bg="#2a2418", fg=ACC,
                                       activebackground="#3a3220", activeforeground=ACC)
            rules = ", ".join(st.rules) or "список порожній"
            self.stealth_info.configure(text=f"Ховаю: {rules}", fg=DIM)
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
        """Закриваємось і за 2 секунди запускаємось знову, вже через задачу з правами."""
        exe = EXE.replace("'", "''")
        subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command",
                          f"Start-Sleep -Seconds 2; & '{exe}'"],
                         creationflags=NO_WINDOW, close_fds=True)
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
        make_shortcut(EXE)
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
                self.stealth.set(False)     # ніколи не лишаємо програми невидимими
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
    if not LITE:
        report["stealth"] = st = selftest_stealth()
        ok = ok and st.get("ok", False)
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
    args = sys.argv[1:]
    if args[:1] == ["--probe-window"]:
        probe_window(args[1] if len(args) > 1 else "probe")
        return
    if args[:1] == ["--admin-setup"]:
        sys.exit(admin_setup(remove="--remove" in args))
    if args[:1] == ["--selftest"]:
        selftest(args[1] if len(args) > 1 else "selftest.json")
        return
    if self_install():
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
