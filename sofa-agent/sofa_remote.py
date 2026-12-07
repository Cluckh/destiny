"""
Sofa Remote для ПК: одна іконка на робочому столі.

Запускаєш — з'являється віконце з QR-кодом і значок у треї.
Скануєш QR телефоном один раз, і далі пульт на телефоні працює щоразу,
коли ця програма запущена (вдома, з мобільного інтернету — звідусіль).

Перший запуск SofaRemote.exe сам «встановлює» програму:
копіює себе в %LOCALAPPDATA%\\SofaRemote і кладе ярлик на робочий стіл.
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

APP = "Sofa Remote"
IPC_PORT = 47651                     # через нього другий запуск будить перший
FROZEN = getattr(sys, "frozen", False)
EXE = sys.executable if FROZEN else os.path.abspath(__file__)
HOME = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "SofaRemote")
CFG = os.path.join(HOME, "config.json")
INSTALLED_EXE = os.path.join(HOME, "SofaRemote.exe")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NO_WINDOW = 0x08000000

BG, FG, DIM, ACC = "#0f1115", "#e8e6e3", "#6b7180", "#c9a227"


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
    os.makedirs(HOME, exist_ok=True)
    with open(CFG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)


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
          "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Sofa Remote.lnk'));"
          f"$s.TargetPath='{target}';$s.WorkingDirectory='{os.path.dirname(target)}';"
          f"$s.IconLocation='{target},0';$s.Description='Пульт з телефона';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   creationflags=NO_WINDOW, check=False)


def self_install():
    """Якщо exe запущено не зі своєї папки (наприклад, із Завантажень) —
    копіюємо його в %LOCALAPPDATA%\\SofaRemote, робимо ярлик і перезапускаємось звідти."""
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
    make_shortcut(INSTALLED_EXE)
    subprocess.Popen([INSTALLED_EXE, "--installed"], close_fds=True)
    return True


def autostart_get():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "SofaRemote")
            return True
    except OSError:
        return False


def autostart_set(on):
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if on:
            cmd = f'"{EXE}" --hidden' if FROZEN else f'"{sys.executable}" "{EXE}" --hidden'
            winreg.SetValueEx(k, "SofaRemote", 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(k, "SofaRemote")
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

        self.root = tk.Tk()
        self.root.title(APP)
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        try:
            self.root.iconbitmap(resource("icon.ico"))
        except tk.TclError:
            pass
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self.build()
        self.start_relay()
        self.tray = self.make_tray()
        if hidden:
            self.root.withdraw()
        self.root.after(150, self.poll)

    def build(self):
        r = self.root
        tk.Label(r, text="🛋  Sofa Remote", bg=BG, fg=FG, font=("Segoe UI", 16, "bold")).pack(pady=(16, 2))
        tk.Label(r, text="Відскануй камерою телефона — і керуй ПК з дивана",
                 bg=BG, fg=DIM, font=("Segoe UI", 10)).pack()
        self.qr_label = tk.Label(r, bg="white", bd=0)
        self.qr_label.pack(padx=24, pady=12)
        self.code_label = tk.Label(r, bg=BG, fg=ACC, font=("Consolas", 12), cursor="hand2")
        self.code_label.pack()
        self.code_label.bind("<Button-1>", lambda e: self.copy_link())
        tk.Label(r, text="(клац — скопіювати посилання)", bg=BG, fg=DIM, font=("Segoe UI", 8)).pack()
        self.status = tk.Label(r, text="Підключаюсь…", bg=BG, fg=DIM, font=("Segoe UI", 10))
        self.status.pack(pady=(10, 4))

        self.auto = tk.BooleanVar(value=autostart_get())
        tk.Checkbutton(r, text="Запускати разом з Windows (у треї)", variable=self.auto,
                       command=lambda: autostart_set(self.auto.get()), bg=BG, fg=FG,
                       selectcolor="#1f232b", activebackground=BG, activeforeground=FG,
                       font=("Segoe UI", 10)).pack(pady=4)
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
                           on_command=self.touch)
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
        messagebox.showinfo(APP, "Ярлик «Sofa Remote» тепер на робочому столі.")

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
            icon = pystray.Icon("SofaRemote", Image.open(resource("icon.png")), APP, menu=pystray.Menu(
                pystray.MenuItem("Показати QR", lambda: self.q.put("show"), default=True),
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
                elif isinstance(m, tuple) and m[0] == "status":
                    self.show_status(m[1])
        except queue.Empty:
            pass
        self.root.after(150, self.poll)

    def run(self):
        self.root.mainloop()


def selftest(out_path):
    """Перевірка для збірки в GitHub Actions: усе імпортується, QR малюється,
    а підписана команда реально проходить через публічний брокер і виконується."""
    import qrcode  # noqa: F401
    import pystray._win32  # noqa: F401  (бекенд трею, PyInstaller інколи його губить)
    from PIL import Image
    import winput
    from relay import Relay
    report = {}
    Image.open(resource("icon.png")).load()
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
    report["ok"] = ok
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    sys.exit(0 if ok else 1)


def main():
    if sys.platform != "win32":
        sys.exit("Sofa Remote для ПК працює тільки на Windows.")
    args = sys.argv[1:]
    if args[:1] == ["--selftest"]:
        selftest(args[1] if len(args) > 1 else "selftest.json")
        return
    if self_install():
        return
    if ask_running("show"):          # вже запущено — просто показуємо вікно
        return
    App(hidden="--hidden" in args).run()


if __name__ == "__main__":
    main()
