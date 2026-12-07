"""
Ширма для робочого столу: ховає всі ярлики, крім робочих, і повертає їх назад.

Файли нікуди не переносяться: ми лише ставимо їм атрибут «прихований» (як галочка
«Прихований» у Властивостях), тож OneDrive нічого не видаляє і не синхронізує заново.
Ярлики «для всіх користувачів» (C:\\Users\\Public\\Desktop) без прав адміністратора
змінити не можна: їх показуємо в списку «не вдалося».
"""
import ctypes
import os
import uuid
import winreg
from ctypes import wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32")

FILE_ATTRIBUTE_HIDDEN, FILE_ATTRIBUTE_SYSTEM = 0x2, 0x4
INVALID = 0xFFFFFFFF
SHCNE_UPDATEDIR, SHCNE_ATTRIBUTES, SHCNE_ASSOCCHANGED = 0x1000, 0x800, 0x08000000
SHCNF_PATHW, SHCNF_IDLIST, SHCNF_FLUSH = 0x5, 0x0, 0x1000
SKIP = {"desktop.ini", "thumbs.db"}

kernel32.GetFileAttributesW.restype = wintypes.DWORD
kernel32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
kernel32.SetFileAttributesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
shell32.SHChangeNotify.argtypes = [wintypes.LONG, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, s):
        u = uuid.UUID(s)
        super().__init__(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))


FOLDERID_Desktop = "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"
FOLDERID_PublicDesktop = "C4AA340D-F20F-4863-AFEF-F87EF2E6BA25"


def known_folder(fid):
    p = ctypes.c_wchar_p()
    if shell32.SHGetKnownFolderPath(ctypes.byref(GUID(fid)), 0, None, ctypes.byref(p)) != 0:
        return None
    try:
        return p.value
    finally:
        ole32.CoTaskMemFree(p)


def desktop_dirs():
    """Свій робочий стіл (з урахуванням OneDrive) і спільний для всіх користувачів."""
    out = []
    for fid in (FOLDERID_Desktop, FOLDERID_PublicDesktop):
        d = known_folder(fid)
        if d and os.path.isdir(d) and d not in out:
            out.append(d)
    return out


def attrs(path):
    return kernel32.GetFileAttributesW(path)


def display_name(fname):
    base, ext = os.path.splitext(fname)
    return base if ext.lower() in (".lnk", ".url") else fname


def items(dirs=None):
    """Що зараз видно на робочому столі: [(назва для людини, повний шлях)].
    Уже приховані користувачем файли (і системні) не чіпаємо взагалі."""
    out = []
    for d in dirs or desktop_dirs():
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            if n.lower() in SKIP:
                continue
            p = os.path.join(d, n)
            a = attrs(p)
            if a == INVALID or a & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM):
                continue
            out.append((display_name(n), p))
    out.sort(key=lambda x: x[0].lower())
    return out


def shows_hidden_files():
    """Якщо в Провіднику ввімкнено «Показувати приховані файли», сховані ярлики
    лишаться видимими (напівпрозорими). Скажемо про це людині."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced") as k:
            return winreg.QueryValueEx(k, "Hidden")[0] == 1
    except OSError:
        return False


def refresh(paths=()):
    for p in paths:
        shell32.SHChangeNotify(SHCNE_ATTRIBUTES, SHCNF_PATHW | SHCNF_FLUSH, ctypes.c_wchar_p(p), None)
    for d in desktop_dirs():
        shell32.SHChangeNotify(SHCNE_UPDATEDIR, SHCNF_PATHW | SHCNF_FLUSH, ctypes.c_wchar_p(d), None)


def set_hidden(path, on):
    a = attrs(path)
    if a == INVALID:
        return False
    new = (a | FILE_ATTRIBUTE_HIDDEN) if on else (a & ~FILE_ATTRIBUTE_HIDDEN)
    return bool(kernel32.SetFileAttributesW(path, new))


class DesktopCurtain:
    """keep — назви ярликів, які лишаються (робочі). Усе інше ховається."""

    def __init__(self, keep, enabled, saved=None, save=lambda hidden: None, dirs=None):
        self.keep, self.enabled, self.save, self.dirs = set(keep), enabled, save, dirs
        self.hidden, self.failed = [], []
        # після збою або перезапуску повертаємо те, що сховали минулого разу
        if saved:
            self.hidden = [p for p in saved if isinstance(p, str)]
            self.show()

    def hide(self):
        if not self.enabled:
            return
        self.failed = []
        changed = []
        for name, path in items(self.dirs):
            if name in self.keep:
                continue
            if set_hidden(path, True):
                self.hidden.append(path)
                changed.append(path)
            else:
                self.failed.append(name)
        self.save(list(self.hidden))
        refresh(changed)

    def show(self):
        back = []
        for p in self.hidden:
            if set_hidden(p, False):
                back.append(p)
        self.hidden = []
        self.failed = []
        self.save([])
        refresh(back)
