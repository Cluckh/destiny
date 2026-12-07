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
SHCNF_PATHW, SHCNF_IDLIST, SHCNF_FLUSHNOWAIT = 0x5, 0x0, 0x3000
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


ADV = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
SHOWHIDDEN_MARK = "::showhidden"   # у збереженому списку: ми тимчасово вимкнули показ прихованих


def set_show_hidden(on):
    """Тимчасово вмикає/вимикає «Показувати приховані елементи» Провідника і оновлює вікна."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ADV, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "Hidden", 0, winreg.REG_DWORD, 1 if on else 2)
    except OSError:
        return False
    refresh_views()
    return True


def refresh_views():
    """Змушує стіл і відкриті вікна Провідника перечитати налаштування (як F5)."""
    shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, 0x1000, None, None)   # SHCNF_FLUSHNOWAIT
    try:
        views = []
        lv = desktop_listview()
        if lv:
            views.append(user32.GetParent(lv))
        top = None
        while True:
            top = user32.FindWindowExW(None, top, "CabinetWClass", None)
            if not top:
                break
            v = _find_child(top, "SHELLDLL_DefView")
            if v:
                views.append(v)
        for v in views:
            try:
                _send(v, 0x0111, 28931, 0, 1000)   # WM_COMMAND «Оновити»
            except OSError:
                pass
    except Exception:
        pass


def _find_child(parent, cls):
    found = []
    CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    buf = ctypes.create_unicode_buffer(64)

    def cb(h, _):
        user32.GetClassNameW(h, buf, 64)
        if buf.value == cls:
            found.append(h)
            return False
        return True
    user32.EnumChildWindows(parent, CB(cb), 0)
    return found[0] if found else None


def refresh(paths=()):
    for p in paths:
        shell32.SHChangeNotify(SHCNE_ATTRIBUTES, SHCNF_PATHW | SHCNF_FLUSHNOWAIT, ctypes.c_wchar_p(p), None)
    for d in desktop_dirs():
        shell32.SHChangeNotify(SHCNE_UPDATEDIR, SHCNF_PATHW | SHCNF_FLUSHNOWAIT, ctypes.c_wchar_p(d), None)


def set_hidden(path, on):
    a = attrs(path)
    if a == INVALID:
        return False
    new = (a | FILE_ATTRIBUTE_HIDDEN) if on else (a & ~FILE_ATTRIBUTE_HIDDEN)
    return bool(kernel32.SetFileAttributesW(path, new))


class DesktopCurtain:
    """hide — назви ярликів, які людина вибрала кліками на столі. Лише їх і ховаємо."""

    def __init__(self, hide, saved=None, save=lambda hidden: None, dirs=None):
        self.names, self.save, self.dirs = set(hide), save, dirs
        self.hidden, self.failed = [], []
        # після збою або перезапуску повертаємо те, що сховали минулого разу
        if saved:
            self.hidden = [p for p in saved if isinstance(p, str)]
            self.show()

    @property
    def enabled(self):
        return bool(self.names)

    def hide(self):
        if not self.names:
            return
        self.failed = []
        changed = []
        for name, path in items(self.dirs):
            if name not in self.names:
                continue
            if set_hidden(path, True):
                self.hidden.append(path)
                changed.append(path)
            else:
                self.failed.append(name)
        # якщо в Провіднику ввімкнено показ прихованих, сховані ярлики лише тьмяніють —
        # тож на час ширми вимикаємо цей показ, а потім повертаємо як було
        if changed and shows_hidden_files() and set_show_hidden(False):
            self.hidden.append(SHOWHIDDEN_MARK)
        self.save(list(self.hidden))
        refresh(changed)

    def show(self):
        back = []
        if SHOWHIDDEN_MARK in self.hidden:
            set_show_hidden(True)
        for p in self.hidden:
            if p == SHOWHIDDEN_MARK:
                continue
            if set_hidden(p, False):
                back.append(p)
        self.hidden = []
        self.failed = []
        self.save([])
        refresh(back)


# ---------- вибір кліками: що зараз виділено на робочому столі ----------
# Значки робочого столу — це звичайний список SysListView32 у процесі explorer.exe.
# Номери виділених значків дає LVM_GETNEXTITEM, а підписи читаємо через буфер у пам'яті
# Провідника (так роблять утиліти для збереження розташування значків).
user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowExW.restype = wintypes.HWND
user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                       wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
SMTO_ABORTIFHUNG = 0x2
user32.GetParent.restype = wintypes.HWND
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.EnumChildWindows.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.LPARAM]


def _send(hwnd, msg, wp, lp, timeout_ms=2000):
    """SendMessage, що не зависає назавжди, якщо Провідник завис або перезапускається."""
    res = ctypes.c_size_t()
    if not user32.SendMessageTimeoutW(hwnd, msg, wp, lp, SMTO_ABORTIFHUNG, timeout_ms, ctypes.byref(res)):
        raise OSError("Провідник не відповідає")
    return ctypes.c_ssize_t(res.value).value
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.VirtualAllocEx.restype = ctypes.c_void_p
kernel32.VirtualAllocEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
kernel32.VirtualFreeEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD]
kernel32.WriteProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                        ctypes.POINTER(ctypes.c_size_t)]
kernel32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                       ctypes.POINTER(ctypes.c_size_t)]

LVM_GETITEMCOUNT, LVM_GETNEXTITEM, LVM_SETITEMSTATE, LVM_GETITEMTEXTW = 0x1004, 0x100C, 0x102B, 0x1073
LVNI_SELECTED, LVIS_SELECTED, LVIF_TEXT = 0x2, 0x2, 0x1
PROC_ACCESS = 0x0008 | 0x0010 | 0x0020 | 0x0400   # VM_OPERATION | VM_READ | VM_WRITE | QUERY_INFORMATION
MEM_COMMIT_RESERVE, MEM_RELEASE, PAGE_READWRITE = 0x3000, 0x8000, 0x04


class LVITEMW(ctypes.Structure):   # 64-бітна розкладка; адреси — у пам'яті Провідника
    _fields_ = [("mask", wintypes.UINT), ("iItem", ctypes.c_int), ("iSubItem", ctypes.c_int),
                ("state", wintypes.UINT), ("stateMask", wintypes.UINT), ("pszText", ctypes.c_uint64),
                ("cchTextMax", ctypes.c_int), ("iImage", ctypes.c_int), ("lParam", ctypes.c_int64),
                ("iIndent", ctypes.c_int), ("iGroupId", ctypes.c_int), ("cColumns", wintypes.UINT),
                ("puColumns", ctypes.c_uint64), ("piColFmt", ctypes.c_uint64), ("iGroup", ctypes.c_int)]


def desktop_listview():
    def in_host(host):
        dv = user32.FindWindowExW(host, None, "SHELLDLL_DefView", None)
        return user32.FindWindowExW(dv, None, "SysListView32", None) if dv else None
    lv = in_host(user32.FindWindowW("Progman", None))
    w = None
    while not lv:                           # зі слайд-шоу шпалер значки живуть у WorkerW
        w = user32.FindWindowExW(None, w, "WorkerW", None)
        if not w:
            break
        lv = in_host(w)
    return lv


class _Remote:
    """Шматок пам'яті в процесі Провідника під LVITEM і текст."""
    SIZE = 4096

    def __init__(self, hwnd):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        self.h = kernel32.OpenProcess(PROC_ACCESS, False, pid.value)
        if not self.h:
            raise OSError("не вдалося відкрити Провідник (код %d)" % ctypes.get_last_error())
        self.addr = kernel32.VirtualAllocEx(self.h, None, self.SIZE, MEM_COMMIT_RESERVE, PAGE_READWRITE)
        if not self.addr:
            kernel32.CloseHandle(self.h)
            raise OSError("не вдалося виділити пам'ять у Провіднику")

    def write(self, item):
        kernel32.WriteProcessMemory(self.h, self.addr, ctypes.byref(item), ctypes.sizeof(item), None)

    def read_text(self, offset, chars):
        buf = ctypes.create_unicode_buffer(chars + 1)
        kernel32.ReadProcessMemory(self.h, self.addr + offset, buf, chars * 2, None)
        return buf.value

    def close(self):
        kernel32.VirtualFreeEx(self.h, self.addr, 0, MEM_RELEASE)
        kernel32.CloseHandle(self.h)


def _names_of(lv, indices):
    r = _Remote(lv)
    try:
        off = ctypes.sizeof(LVITEMW)
        out = []
        for i in indices:
            it = LVITEMW(mask=LVIF_TEXT, iItem=i, iSubItem=0, pszText=r.addr + off,
                         cchTextMax=(_Remote.SIZE - off) // 2 - 1)
            r.write(it)
            n = _send(lv, LVM_GETITEMTEXTW, i, r.addr)
            out.append(r.read_text(off, max(0, n)))
        return out
    finally:
        r.close()


def selected_names():
    """Підписи значків, виділених зараз на робочому столі (порожньо, якщо нічого)."""
    lv = desktop_listview()
    if not lv:
        return []
    idx, i = [], -1
    while True:
        i = _send(lv, LVM_GETNEXTITEM, i, LVNI_SELECTED)
        if i < 0 or len(idx) > 500:
            break
        idx.append(i)
    return _names_of(lv, idx)


def all_names():
    lv = desktop_listview()
    if not lv:
        return []
    n = _send(lv, LVM_GETITEMCOUNT, 0, 0)
    return _names_of(lv, range(max(0, n)))


def select_for_test(names):
    """Для самотесту: виділити на столі значки з цими підписами (як Ctrl+клік)."""
    lv = desktop_listview()
    every = all_names()
    r = _Remote(lv)
    try:
        for i, n in enumerate(every):
            it = LVITEMW(stateMask=LVIS_SELECTED, state=LVIS_SELECTED if n in names else 0)
            r.write(it)
            _send(lv, LVM_SETITEMSTATE, i, r.addr)
    finally:
        r.close()
