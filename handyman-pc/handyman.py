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

APP = "Handyman"
IPC_PORT = 47651                     # через нього другий запуск будить перший
FROZEN = getattr(sys, "frozen", False)
EXE = sys.executable if FROZEN else os.path.abspath(__file__)
APPDATA = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
HOME = os.path.join(APPDATA, "Handyman")
CFG = os.path.join(HOME, "config.json")
INSTALLED_EXE = os.path.join(HOME, "Handyman.exe")
OLD_HOME = os.path.join(APPDATA, "SofaRemote")      # стара назва: Sofa Remote
RUN_NAME, OLD_RUN_NAME = "Handyman", "SofaRemote"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NO_WINDOW = 0x08000000

BG, FG, DIM, ACC = "#0f1115", "#e8e6e3", "#6b7180", "#c9a227"
HOTKEY_LABEL = "Ctrl+Alt+H"
_cfg_lock = threading.Lock()


def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


# ---------- налаштування ----------
def load_cfg():
    try:
        with open(CFG, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = {}
    if not cfg.get("key"):
        cfg["key"] = core.new_key()
        save_cfg(cfg)
    return cfg


def save_cfg(cfg):
    with _cfg_lock:
        os.makedirs(HOME, exist_ok=True)
        tmp = CFG + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
        os.replace(tmp, CFG)


# ---------- один екземпляр ----------
def ask_running(cmd):
    try:
        with socket.create_connection(("127.0.0.1", IPC_PORT), timeout=1) as s:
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
    ps = ("$d=[Environment]::GetFolderPath('Desktop');"
          "Remove-Item -LiteralPath (Join-Path $d 'Sofa Remote.lnk') -ErrorAction SilentlyContinue;"
          "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Handyman.lnk'));"
          f"$s.TargetPath='{target}';$s.WorkingDirectory='{os.path.dirname(target)}';"
          f"$s.IconLocation='{target},0';$s.Description='Мультитул для ПК: пульт з телефона, ширма і т. д.';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   creationflags=NO_WINDOW, check=False)


def self_install():
    """Якщо exe запущено не зі своєї папки (наприклад, із Завантажень) —
    копіюємо його в %LOCALAPPDATA%\\Handyman, робимо ярлик і перезапускаємось звідти."""
    if not FROZEN or os.path.normcase(EXE) == os.path.normcase(INSTALLED_EXE):
        return False
    os.makedirs(HOME, exist_ok=True)
    if ask_running("quit"):           # стара версія працює — просимо її закритись
        time.sleep(1.5)
    for _ in range(10):
        try:
            shutil.copy2(EXE, INSTALLED_EXE)
            break
        except OSError:
            time.sleep(0.5)
    else:
        return False
    migrate_from_sofa()
    make_shortcut(INSTALLED_EXE)
    subprocess.Popen([INSTALLED_EXE, "--installed"], close_fds=True)
    return True


def migrate_from_sofa():
    """Sofa Remote → Handyman: забираємо ключ (щоб телефон не треба було спарювати заново),
    налаштування й автозапуск, а стару папку прибираємо."""
    import winreg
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


# ---------- вікно ----------
class App:
    def __init__(self, hidden):
        from winput import WinInput
        self.q = queue.Queue()
        ipc_server(self.q)
        self.cfg = load_cfg()
        self.inp = WinInput()
        self.inp.mag_setup()
        self.relay = None
        self.last_cmd = 0.0
        from stealth import Stealth, hotkey_thread
        if "stealth_rules" not in self.cfg:
            self.cfg["stealth_rules"] = list(core.DEFAULT_STEALTH_RULES)
        from desktop import DesktopCurtain
        from taskbar import TaskbarCurtain
        self.desk = DesktopCurtain(self.cfg.get("desk_keep", []), bool(self.cfg.get("desk_on")),
                                   saved=self.cfg.get("desk_hidden"), save=lambda h: self.cfg_set("desk_hidden", h))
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

    def build(self):
        r = self.root
        tk.Label(r, text="🛠  Handyman", bg=BG, fg=FG, font=("Segoe UI", 16, "bold")).pack(pady=(16, 2))
        tk.Label(r, text="Відскануй камерою телефона — і керуй ПК з дивана",
                 bg=BG, fg=DIM, font=("Segoe UI", 10)).pack()
        self.qr_label = tk.Label(r, bg="white", bd=0)
        self.qr_label.pack(padx=24, pady=12)
        self.code_label = tk.Label(r, bg=BG, fg=ACC, font=("Consolas", 12), cursor="hand2")
        self.code_label.pack()
        self.code_label.bind("<Button-1>", lambda e: self.copy_link())
        tk.Label(r, text="(клац — скопіювати посилання)", bg=BG, fg=DIM, font=("Segoe UI", 8)).pack()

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
        self.status = tk.Label(r, text="Підключаюсь…", bg=BG, fg=DIM, font=("Segoe UI", 10))
        self.status.pack(pady=(10, 4))

        self.auto = tk.BooleanVar(value=autostart_get())
        tk.Checkbutton(r, text="Запускати разом з Windows (у треї)", variable=self.auto,
                       command=lambda: autostart_set(self.auto.get()), bg=BG, fg=FG,
                       selectcolor="#1f232b", activebackground=BG, activeforeground=FG,
                       font=("Segoe UI", 10)).pack(pady=4)
        self.build_admin_row(r)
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

    # ---- права адміністратора ----
    def build_admin_row(self, r):
        import elevate
        row = tk.Frame(r, bg=BG)
        row.pack(pady=(2, 2))
        if elevate.is_admin():
            tk.Label(row, text="🛡 Права адміністратора: є (PokerStars і ігри від адміна теж слухаються)",
                     bg=BG, fg="#9be08a", font=("Segoe UI", 9)).pack(side="left")
            if elevate.task_exists():
                tk.Button(row, text="Вимкнути", command=self.admin_off, bg="#1f232b", fg=DIM, relief="flat",
                          padx=6, pady=0, font=("Segoe UI", 8)).pack(side="left", padx=6)
        else:
            tk.Button(row, text="🛡 Дати права адміна (для PokerStars та ігор)", command=self.admin_on,
                      bg="#1f232b", fg=FG, relief="flat", activebackground="#3a4150", activeforeground=FG,
                      padx=10, pady=3, font=("Segoe UI", 9),
                      state="normal" if FROZEN else "disabled").pack()
            tk.Label(r, text="Один раз підтвердиш UAC, далі Handyman сам стартує з правами, без запитань",
                     bg=BG, fg=DIM, font=("Segoe UI", 8)).pack()

    def admin_on(self):
        import elevate
        # адмінський інсталятор сам попросить цей екземпляр закритись і запустить новий
        if elevate.runas(EXE, "--install-admin", wait=False) is None:
            messagebox.showinfo(APP, "Без підтвердження адміністратора нічого не змінилось.")

    def admin_off(self):
        import elevate
        if not messagebox.askyesno(APP, "Вимкнути права адміністратора?\n\nHandyman перезапуститься як "
                                        "звичайна програма, і PokerStars (від адміна) знову не ховатиметься."):
            return
        elevate.uninstall()
        if os.path.isfile(INSTALLED_EXE):
            self.q.put("quit")
            self.root.after(1500, lambda: elevate.launch_unelevated(INSTALLED_EXE))

    # ---- ширма ----
    def cfg_set(self, k, v):
        self.cfg[k] = v
        save_cfg(self.cfg)

    def save_hidden(self, hidden):
        self.cfg["stealth_hidden"] = hidden
        save_cfg(self.cfg)

    def render_stealth(self):
        st = self.stealth
        if st.active:
            self.stealth_btn.configure(text="👀  Повернути все назад", bg="#2c3b2a", fg="#9be08a",
                                       activebackground="#3a4a38", activeforeground="#9be08a")
            n = len(st.hidden)
            parts = [f"Сховано вікон: {n}" if n else "Відкритих програм зі списку немає"]
            if self.desk.enabled:
                parts.append(f"ярликів: {len(self.desk.hidden)}")
            if self.tb.ready():
                parts.append("панель: перемикаю…" if st.busy else "панель: робоча")
            msg = ", ".join(parts) + "."
            warn = []
            if st.failed:
                warn.append("Не вдалося сховати: " + ", ".join(sorted(st.failed)) +
                            " (запущено від адміністратора). Натисни «🛡 Дати права адміна» нижче.")
            if self.desk.failed:
                warn.append("Ярлики для всіх користувачів (потрібен адмін): " + ", ".join(self.desk.failed[:6]) + ".")
            if self.tb.error:
                warn.append("Панель не перемкнулась: " + self.tb.error[:80])
            if warn:
                msg += "\n" + "\n".join(warn)
            self.stealth_info.configure(text=msg, fg="#e5a073" if warn else "#9be08a")
        else:
            self.stealth_btn.configure(text="🙈  Сховати зайве", bg="#2a2418", fg=ACC,
                                       activebackground="#3a3220", activeforeground=ACC)
            rules = ", ".join(st.rules) or "список порожній"
            extra = []
            if self.desk.enabled:
                extra.append("ярлики, крім робочих")
            if self.tb.ready():
                extra.append("ігри з панелі задач")
            text = f"Ховаю вікна: {rules}" + (("\nі ще: " + ", ".join(extra)) if extra else "")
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
        """Налаштування Ширми: три вкладки — програми (вікна), робочий стіл, панель задач."""
        from tkinter import ttk
        from stealth import running_apps
        import desktop
        import taskbar
        w = tk.Toplevel(self.root)
        w.title("Що ховати")
        w.configure(bg=BG)
        w.resizable(False, False)
        w.transient(self.root)
        style = ttk.Style(w)
        style.configure("H.TNotebook", background=BG, borderwidth=0)
        style.configure("H.TNotebook.Tab", padding=(12, 5), font=("Segoe UI", 9))
        nb = ttk.Notebook(w, style="H.TNotebook")
        nb.pack(padx=10, pady=(10, 0))

        def page(title):
            f = tk.Frame(nb, bg=BG, padx=8, pady=8)
            nb.add(f, text=title)
            return f

        def label(parent, text, fg=FG, size=10, **kw):
            tk.Label(parent, text=text, bg=BG, fg=fg, font=("Segoe UI", size), justify="left",
                     wraplength=380, **kw).pack(anchor="w", pady=(0, 4))

        def check(parent, text, var):
            tk.Checkbutton(parent, text=text, variable=var, bg=BG, fg=FG, selectcolor="#1f232b",
                           activebackground=BG, activeforeground=FG, font=("Segoe UI", 10)).pack(anchor="w")

        def button(parent, text, fn, side=None):
            b = tk.Button(parent, text=text, command=fn, bg="#1f232b", fg=FG, relief="flat",
                          activebackground="#3a4150", activeforeground=FG, padx=10, pady=4,
                          font=("Segoe UI", 9))
            b.pack(side=side, padx=4, pady=2) if side else b.pack(anchor="w", pady=2)
            return b

        locked = self.stealth.active
        if locked:
            tk.Label(w, text="Ширма зараз увімкнена. Поверни все назад, щоб змінювати стіл і панель.",
                     bg=BG, fg="#e5a073", font=("Segoe UI", 9)).pack(pady=(6, 0))

        # ---- 1. програми (вікна) ----
        p1 = page("Вікна програм")
        label(p1, "Слово з назви програми або заголовка вікна, по одному в рядку\n"
                  "(наприклад, pokerstars). Вікна зникають з екрана й панелі задач, програми працюють далі.")
        txt = tk.Text(p1, width=40, height=7, bg="#151820", fg=FG, insertbackground=FG, relief="flat",
                      font=("Consolas", 11))
        txt.pack(anchor="w")
        txt.insert("1.0", "\n".join(self.stealth.rules))
        label(p1, "Зараз відкриті програми (подвійний клік — додати):", fg=DIM, size=9)
        lst = tk.Listbox(p1, width=58, height=7, bg="#151820", fg=FG, relief="flat", font=("Segoe UI", 9),
                         selectbackground="#3a4150", activestyle="none")
        lst.pack(anchor="w")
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

        # ---- 2. робочий стіл ----
        p2 = page("Робочий стіл")
        desk_on = tk.BooleanVar(value=self.desk.enabled)
        check(p2, "Ховати ярлики на робочому столі", desk_on)
        label(p2, "Познач галочкою те, що робоче: воно лишиться. Усе інше сховається, "
                  "і нові ігри теж. Файли нікуди не переносяться.", fg=DIM, size=9)
        if desktop.shows_hidden_files():
            label(p2, "⚠ У Провіднику ввімкнено «Показувати приховані файли», тож сховані ярлики "
                      "будуть напівпрозорими. Вимкни: Провідник → Вигляд → Показати → Приховані елементи.",
                  fg="#e5a073", size=9)
        box = tk.Frame(p2, bg="#151820")
        box.pack(anchor="w", fill="x")
        canvas = tk.Canvas(box, bg="#151820", highlightthickness=0, width=380, height=230)
        sb = tk.Scrollbar(box, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas, bg="#151820")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(-e.delta // 120, "units"))
        keep_vars = {}
        names = sorted({n for n, _ in desktop.items()} | set(self.desk.keep), key=str.lower)
        first_time = "desk_keep" not in self.cfg
        for n in names:
            # перший раз пропонуємо сховати те, що схоже на ігри; далі — як людина зберегла
            v = tk.BooleanVar(value=(not core.looks_like_game(n, self.stealth.rules)) if first_time
                              else n in self.desk.keep)
            keep_vars[n] = v
            tk.Checkbutton(inner, text=n, variable=v, bg="#151820", fg=FG, selectcolor="#1f232b",
                           activebackground="#151820", activeforeground=FG, anchor="w",
                           font=("Segoe UI", 10)).pack(anchor="w", padx=6)
        row2 = tk.Frame(p2, bg=BG)
        row2.pack(anchor="w", pady=(6, 0))
        button(row2, "Зняти всі", lambda: [v.set(False) for v in keep_vars.values()], side="left")
        button(row2, "Позначити всі", lambda: [v.set(True) for v in keep_vars.values()], side="left")

        # ---- 3. панель задач ----
        p3 = page("Панель задач")
        tb_on = tk.BooleanVar(value=self.tb.enabled)
        check(p3, "Перемикати закріплені значки на панелі задач", tb_on)
        label(p3, "Windows не дає програмам відкріплювати чужі значки, тож Handyman запам'ятовує "
                  "два знімки панелі й перемикає їх. Під час перемикання Провідник перезапускається: "
                  "панель блимне на 2–3 с, відкриті вікна Провідника закриються. Перед кожним "
                  "перемиканням зберігається резервна копія.", fg=DIM, size=9)
        label(p3, "Як налаштувати (один раз):\n"
                  "1. Натисни «Запам'ятати повну».\n"
                  "2. Відкріпи з панелі PokerStars, HM3 і все ігрове (правий клік → Відкріпити).\n"
                  "3. Натисни «Запам'ятати робочу».\n"
                  "4. Натисни «Повернути повну»: ігри повернуться на панель.", size=9)
        status = tk.Label(p3, bg=BG, fg=ACC, font=("Segoe UI", 9), justify="left", wraplength=380)
        status.pack(anchor="w", pady=4)

        def show_status():
            def desc(snap):
                if not snap:
                    return "ще не запам'ятована"
                ns = taskbar.pinned_names(snap)
                return f"{len(ns)} значків" + (f" ({', '.join(ns[:8])})" if ns else "")
            st = f"Повна: {desc(self.tb.full)}\nРобоча: {desc(self.tb.work)}"
            if self.tb.full and self.tb.work and taskbar.same(self.tb.full, self.tb.work):
                st += "\n⚠ Знімки однакові: спершу відкріпи ігри, потім «Запам'ятати робочу»."
            status.configure(text=st)

        def remember(which):
            snap = taskbar.capture()
            if which == "full":
                self.tb.full = snap
                self.cfg_set("tb_full", snap)
            else:
                self.tb.work = snap
                self.cfg_set("tb_work", snap)
            show_status()

        def restore_full():
            if not self.tb.full:
                return
            threading.Thread(target=self.tb.show, daemon=True).start()

        row3 = tk.Frame(p3, bg=BG)
        row3.pack(anchor="w")
        b1 = button(row3, "Запам'ятати повну", lambda: remember("full"), side="left")
        b2 = button(row3, "Запам'ятати робочу", lambda: remember("work"), side="left")
        b3 = button(row3, "Повернути повну", restore_full, side="left")
        if locked:
            for b in (b1, b2, b3):
                b.configure(state="disabled")
        show_status()

        # ---- зберегти ----
        def save():
            rules = core.clean_rules(txt.get("1.0", "end").splitlines())
            self.cfg["stealth_rules"] = rules
            self.stealth.set_rules(rules)
            if not locked:
                keep = [n for n, v in keep_vars.items() if v.get()]
                self.desk.keep, self.desk.enabled = set(keep), desk_on.get()
                self.cfg["desk_keep"], self.cfg["desk_on"] = keep, desk_on.get()
                self.tb.enabled = tb_on.get()
                self.cfg["tb_on"] = tb_on.get()
            save_cfg(self.cfg)
            self.render_stealth()
            canvas.unbind_all("<MouseWheel>")
            w.destroy()

        def cancel():
            canvas.unbind_all("<MouseWheel>")
            w.destroy()
        w.protocol("WM_DELETE_WINDOW", cancel)
        row = tk.Frame(w, bg=BG)
        row.pack(pady=10)
        button(row, "Додати вибрану програму", add, side="left")
        button(row, "Зберегти", save, side="left")
        button(row, "Скасувати", cancel, side="left")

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
        messagebox.showinfo(APP, "Ярлик «Handyman» тепер на робочому столі.")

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
            icon = pystray.Icon("Handyman", Image.open(resource("icon.png")), APP, menu=pystray.Menu(
                pystray.MenuItem("Показати QR", lambda: self.q.put("show"), default=True),
                pystray.MenuItem(f"Сховати зайве ({HOTKEY_LABEL})", lambda: self.q.put("toggle_stealth"),
                                 checked=lambda item: self.stealth.active),
                pystray.MenuItem("Вийти", lambda: self.q.put("quit"))))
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
                elif m == "toggle_stealth":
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
    report = {}
    Image.open(resource("icon.png")).load()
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
    report["stealth"] = st = selftest_stealth()
    ok = ok and st.get("ok", False)
    report["desktop"] = dt = selftest_desktop()
    report["taskbar"] = tb = selftest_taskbar()
    report["admin"] = ad = selftest_admin()
    ok = ok and dt.get("ok", False) and tb.get("ok", False) and ad.get("ok", False)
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
    """Ширма для столу на тимчасовій папці: ховає все, крім «робочого», і повертає."""
    import tempfile
    import desktop
    rep = {}
    try:
        d = tempfile.mkdtemp()
        for n in ("Work.lnk", "Game.lnk", "Hearthstone.url", "desktop.ini"):
            open(os.path.join(d, n), "w").close()
        saved = []
        cur = desktop.DesktopCurtain(["Work"], True, save=lambda h: saved.__setitem__(slice(None), h), dirs=[d])
        rep["items"] = [n for n, _ in desktop.items([d])]
        cur.hide()
        rep["visible_while_hidden"] = [n for n, _ in desktop.items([d])]
        rep["saved"] = len(saved)
        cur2 = desktop.DesktopCurtain(["Work"], True, saved=list(saved), dirs=[d])   # як після збою
        rep["visible_after"] = [n for n, _ in desktop.items([d])]
        rep["desktop_dirs"] = desktop.desktop_dirs()
        rep["ok"] = (rep["items"] == ["Game", "Hearthstone", "Work"] and rep["visible_while_hidden"] == ["Work"]
                     and rep["saved"] == 2 and rep["visible_after"] == rep["items"] and not cur2.hidden
                     and bool(rep["desktop_dirs"]))
    except Exception as e:
        rep["error"] = repr(e)
        rep["ok"] = False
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


def selftest_admin():
    """Режим адміна: реєструємо задачу з найвищими правами, запускаємо через неї exe
    і перевіряємо, що він піднявся (відповідає по IPC). Потім прибираємо все."""
    import tempfile
    import elevate
    rep = {"is_admin": elevate.is_admin()}
    if not rep["is_admin"] or not FROZEN:
        rep["skipped"] = True
        rep["ok"] = not FROZEN      # у зібраному exe на раннері права адміна є — тоді тест обов'язковий
        return rep
    name = "HandymanSelftest"
    dest = os.path.join(tempfile.mkdtemp(), "Handyman.exe")
    try:
        ok, msg = elevate.install(EXE, name=name, dest_exe=dest)
        rep["install"], rep["msg"] = ok, msg[:200]
        rep["exists"] = elevate.task_exists(name)
        rep["run"] = elevate.run_task(name)
        up = False
        for _ in range(80):
            if ask_running("ping"):
                up = True
                break
            time.sleep(0.25)
        rep["started_via_task"] = up
        ask_running("quit")
        time.sleep(2)
        rep["ok"] = ok and rep["exists"] and rep["run"] and up
    except Exception as e:
        rep["error"] = repr(e)
        rep["ok"] = False
    finally:
        elevate.uninstall(name, os.path.dirname(dest))
        rep["removed"] = not elevate.task_exists(name)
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
        sys.exit("Handyman працює тільки на Windows.")
    args = sys.argv[1:]
    if args[:1] == ["--probe-window"]:
        probe_window(args[1] if len(args) > 1 else "probe")
        return
    if args[:1] == ["--selftest"]:
        selftest(args[1] if len(args) > 1 else "selftest.json")
        return
    if args[:1] == ["--install-admin"]:
        admin_install()
        return
    hidden, elevated = "--hidden" in args, "--elevated" in args
    if FROZEN and not elevated and admin_launch(hidden):
        return
    if not elevated and self_install():
        return
    if ask_running("show"):          # вже запущено — просто показуємо вікно
        return
    App(hidden=hidden).run()


def admin_install():
    """(з правами адміна) Program Files + задача Планувальника, потім запуск через задачу."""
    import elevate
    if not elevate.is_admin():
        sys.exit(5)
    if ask_running("quit"):
        time.sleep(2)
    ok, msg = elevate.install(EXE)
    # копія в %LOCALAPPDATA% — для ярлика на столі; вона лише запускає задачу
    if FROZEN and os.path.normcase(EXE) != os.path.normcase(INSTALLED_EXE):
        try:
            os.makedirs(HOME, exist_ok=True)
            migrate_from_sofa()
            shutil.copy2(EXE, INSTALLED_EXE)
            make_shortcut(INSTALLED_EXE)
        except OSError:
            pass
    if not ok:
        messagebox.showerror(APP, "Не вдалося увімкнути права адміністратора:\n\n" + msg[:400])
        sys.exit(2)
    elevate.run_task()
    for _ in range(40):
        if ask_running("show"):
            break
        time.sleep(0.25)


def admin_launch(hidden):
    """Якщо ввімкнено режим адміна, звичайний запуск (ярлик, автозапуск) лише стартує задачу.
    Новий exe із Завантажень — це оновлення: просимо UAC, щоб замінити файл у Program Files."""
    import elevate
    if elevate.is_admin() or not elevate.task_exists():
        return False
    known = {os.path.normcase(INSTALLED_EXE), os.path.normcase(elevate.PF_EXE)}
    if os.path.normcase(EXE) not in known:
        if elevate.runas(EXE, "--install-admin", wait=False) is None:
            messagebox.showinfo(APP, "Щоб оновити Handyman у режимі адміністратора, "
                                     "треба підтвердити запит Windows. Старт без оновлення.")
        else:
            return True
    if ask_running("show" if not hidden else "ping"):
        return True
    elevate.run_task()
    if not hidden:
        for _ in range(40):
            if ask_running("show"):
                break
            time.sleep(0.25)
    return True


if __name__ == "__main__":
    main()
