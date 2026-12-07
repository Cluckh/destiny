"""
Режим адміністратора: Handyman працює з правами адміна, але без вікна UAC щоразу.

Навіщо: Windows не дає звичайній програмі чіпати вікна програм, запущених від адміна
(PokerStars, деякі ігри й античити). Це стосується і Ширми, і пульта (SendInput).

Як: один раз (з одним вікном UAC) Handyman копіює себе в C:\\Program Files\\Handyman
і реєструє задачу Планувальника «Handyman» з найвищими правами. Далі ярлик на столі
й автозапуск просто запускають цю задачу: адмінські права без запитань.
Program Files змінює лише адмін, тож підмінити exe потай не вийде (на відміну від
%LOCALAPPDATA%). Оновлення: новий exe ще раз попросить UAC, щоб замінити файл.
"""
import ctypes
import getpass
import os
import shutil
import subprocess
import tempfile
import time
from ctypes import wintypes
from xml.sax.saxutils import escape

TASK = "Handyman"
NO_WINDOW = 0x08000000
PF_DIR = os.path.join(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles", r"C:\Program Files"),
                      "Handyman")
PF_EXE = os.path.join(PF_DIR, "Handyman.exe")

shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


def is_admin():
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def _schtasks(*args):
    return subprocess.run(["schtasks", *args], capture_output=True, text=True, creationflags=NO_WINDOW)


def task_exists(name=TASK):
    return _schtasks("/Query", "/TN", name).returncode == 0


def run_task(name=TASK):
    return _schtasks("/Run", "/TN", name).returncode == 0


def task_xml(exe, user):
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Handyman: пульт і ширма з правами адміністратора, без UAC щоразу.</Description></RegistrationInfo>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>5</Priority>
    <AllowStartOnDemand>true</AllowStartOnDemand>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(exe)}</Command>
      <Arguments>--hidden --elevated</Arguments>
      <WorkingDirectory>{escape(os.path.dirname(exe))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def current_user():
    dom = os.environ.get("USERDOMAIN")
    user = os.environ.get("USERNAME") or getpass.getuser()
    return f"{dom}\\{user}" if dom else user


def install(src_exe, name=TASK, dest_exe=PF_EXE):
    """Викликається вже з правами адміна. Копіює exe і реєструє задачу. Повертає (ok, текст)."""
    os.makedirs(os.path.dirname(dest_exe), exist_ok=True)
    if os.path.normcase(src_exe) != os.path.normcase(dest_exe):
        for _ in range(12):
            try:
                shutil.copy2(src_exe, dest_exe)
                break
            except OSError:
                time.sleep(0.5)
        else:
            return False, "не вдалося скопіювати exe у Program Files"
    fd, xml = tempfile.mkstemp(suffix=".xml")
    os.close(fd)
    try:
        with open(xml, "w", encoding="utf-16") as f:
            f.write(task_xml(dest_exe, current_user()))
        r = _schtasks("/Create", "/TN", name, "/XML", xml, "/F")
        return r.returncode == 0, (r.stdout + r.stderr).strip()
    finally:
        try:
            os.remove(xml)
        except OSError:
            pass


def uninstall(name=TASK, dest_dir=PF_DIR):
    r = _schtasks("/Delete", "/TN", name, "/F")
    shutil.rmtree(dest_dir, ignore_errors=True)
    return r.returncode == 0


# ---- запуск з UAC і назад без прав ----
class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


def runas(exe, params, wait=True):
    """Запускає exe з UAC. Повертає код виходу (або None, якщо людина натиснула «Ні»)."""
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40  # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb, info.lpFile, info.lpParameters, info.nShow = "runas", exe, params, 1
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        return None
    if not wait or not info.hProcess:
        return 0
    kernel32.WaitForSingleObject(info.hProcess, 120_000)
    code = wintypes.DWORD()
    kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    kernel32.CloseHandle(info.hProcess)
    return code.value


def launch_unelevated(exe, *args):
    """З адмінського процесу запускає програму зі звичайними правами (через Провідник)."""
    windir = os.environ.get("WINDIR", r"C:\Windows")
    if args:
        # Провідник не передає аргументи, тож для них — обмежений токен звичайного користувача
        cmd = '"' + exe + '" ' + " ".join(args)
        subprocess.Popen([os.path.join(windir, "System32", "runas.exe"), "/trustlevel:0x20000", cmd],
                         creationflags=NO_WINDOW)
    else:
        subprocess.Popen([os.path.join(windir, "explorer.exe"), exe], creationflags=NO_WINDOW)
