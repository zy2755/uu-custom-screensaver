"""UU 自定义屏保 - SYSTEM 守护代理

由计划任务以 SYSTEM 身份启动，在用户会话中创建全屏覆盖窗口，
显示用户选择的图片。覆盖窗口会：
  1) 把 UU 隐私屏保窗口设为所有者，保证始终位于其上方；
  2) 设置 WDA_EXCLUDEFROMCAPTURE，不出现在远控画面里。

用法：
  ... exe --launcher   以 SYSTEM 运行，负责把 --agent 投放到当前用户会话
  ... exe --agent      实际绘制覆盖层的代理（SYSTEM，用户桌面）
"""

import ctypes
import ctypes.wintypes as wt
import json
import logging
import os
import subprocess
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PIL import Image, ImageOps

APP_ID = "UUPrivacyScreensaver"
CONFIG_DIR = Path(os.environ.get("UU_SCREENSAVER_DATA_DIR") or r"C:\ProgramData\UUPrivacyScreensaver")
CONFIG_PATH = CONFIG_DIR / "config.json"
LOG_PATH = CONFIG_DIR / "agent.log"

PRIVACY_WINDOW_CLASSES = (
    "GameViewerPrivateWindowClass",
    "GameViewerPrivacyMonitorWindowClass",
)
PRIVACY_WINDOW_TITLES = (
    "GameViewerPrivateWindowName",
    "GameViewerPrivacyMonitorWindowName",
)

DEFAULT_CONFIG = {"image": "", "fit": "cover", "enabled": True, "dim_level": 10}
DIM_STATE_PATH = CONFIG_DIR / "brightness_state.json"
CREATE_NO_WINDOW = 0x08000000

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

log = logging.getLogger(APP_ID)


def setup_logging(prefix: str) -> None:
    log.setLevel(logging.INFO)
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            CONFIG_DIR / f"{prefix}.log", maxBytes=512 * 1024, backupCount=2, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
    except Exception:  # noqa: BLE001
        pass
    stream = logging.StreamHandler()
    stream.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    log.addHandler(stream)


# ---------------------------------------------------------------- 结构体
WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wt.BOOL, wt.HANDLE, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM
)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HANDLE),
        ("hIcon", wt.HANDLE),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HANDLE),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("lpReserved", wt.LPWSTR),
        ("lpDesktop", wt.LPWSTR),
        ("lpTitle", wt.LPWSTR),
        ("dwX", wt.DWORD),
        ("dwY", wt.DWORD),
        ("dwXSize", wt.DWORD),
        ("dwYSize", wt.DWORD),
        ("dwXCountChars", wt.DWORD),
        ("dwYCountChars", wt.DWORD),
        ("dwFillAttribute", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("wShowWindow", wt.WORD),
        ("cbReserved2", wt.WORD),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wt.HANDLE),
        ("hStdOutput", wt.HANDLE),
        ("hStdError", wt.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wt.HANDLE),
        ("hThread", wt.HANDLE),
        ("dwProcessId", wt.DWORD),
        ("dwThreadId", wt.DWORD),
    ]


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wt.DWORD), ("HighPart", ctypes.c_long)]


class LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", LUID), ("Attributes", wt.DWORD)]


class TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wt.DWORD), ("Privileges", LUID_AND_ATTRIBUTES * 8)]


# ---------------------------------------------------------------- API 声明
user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
user32.SetWindowPos.restype = wt.BOOL
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.IsWindow.argtypes = [wt.HWND]
user32.IsWindow.restype = wt.BOOL
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE
user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
user32.SetWindowDisplayAffinity.restype = wt.BOOL
user32.CreateWindowExW.restype = wt.HWND
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HANDLE, wt.HANDLE, ctypes.c_void_p,
]
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wt.ATOM
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.GetDC.restype = wt.HDC
user32.GetDC.argtypes = [wt.HWND]
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.UpdateLayeredWindow.argtypes = [
    wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE),
    wt.HDC, ctypes.POINTER(wt.POINT), wt.COLORREF,
    ctypes.POINTER(BLENDFUNCTION), wt.DWORD,
]
user32.UpdateLayeredWindow.restype = wt.BOOL
user32.EnumDisplayMonitors.argtypes = [wt.HDC, ctypes.c_void_p, MONITORENUMPROC, wt.LPARAM]
user32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wt.BOOL
user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.DestroyWindow.argtypes = [wt.HWND]
user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.SetProcessDpiAwarenessContext.restype = wt.BOOL

# 层级带（z-band）：UU 隐私窗口在 band 2，普通窗口在 band 1，
# 带宽层级无法用置顶/owner 跨越，必须把覆盖层也提升到同一带。
try:
    user32.GetWindowBand.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowBand.restype = wt.BOOL
    user32.SetWindowBand.argtypes = [wt.HWND, wt.HWND, wt.DWORD]
    user32.SetWindowBand.restype = wt.BOOL
except AttributeError:  # pragma: no cover - 老系统没有该 API
    pass

gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.POINTER(BITMAPINFO), wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
gdi32.CreateDIBSection.restype = wt.HANDLE
gdi32.SelectObject.argtypes = [wt.HDC, wt.HANDLE]
gdi32.DeleteObject.argtypes = [wt.HANDLE]
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.GdiFlush.restype = wt.BOOL

advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
advapi32.DuplicateTokenEx.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(wt.HANDLE)]
advapi32.SetTokenInformation.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
advapi32.AdjustTokenPrivileges.argtypes = [wt.HANDLE, wt.BOOL, ctypes.POINTER(TOKEN_PRIVILEGES), wt.DWORD, ctypes.c_void_p, ctypes.c_void_p]
advapi32.LookupPrivilegeValueW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, ctypes.POINTER(LUID)]
advapi32.CreateProcessAsUserW.argtypes = [
    wt.HANDLE, wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.BOOL,
    wt.DWORD, ctypes.c_void_p, wt.LPCWSTR, ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION),
]
advapi32.CreateProcessAsUserW.restype = wt.BOOL
advapi32.CreateProcessWithTokenW.argtypes = [
    wt.HANDLE, wt.DWORD, wt.LPCWSTR, wt.LPWSTR, wt.DWORD, ctypes.c_void_p, wt.LPCWSTR,
    ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION),
]
advapi32.CreateProcessWithTokenW.restype = wt.BOOL

kernel32.GetModuleHandleW.restype = wt.HANDLE
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.WaitForSingleObject.restype = wt.DWORD
kernel32.WTSGetActiveConsoleSessionId.restype = wt.DWORD

# ---------------------------------------------------------------- 常量
HWND_TOPMOST = wt.HWND(-1)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SW_SHOWNOACTIVATE = 4
GWLP_HWNDPARENT = -8
WDA_MONITOR = 0x1
WDA_EXCLUDEFROMCAPTURE = 0x11
WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x8
WS_EX_TRANSPARENT = 0x20
WS_EX_TOOLWINDOW = 0x80
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
ULW_ALPHA = 0x2
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0
TOKEN_ALL_ACCESS = 0xF01FF
TOKEN_QUERY = 0x8
TOKEN_ADJUST_PRIVILEGES = 0x20
TOKEN_DUPLICATE = 0x2
TOKEN_ASSIGN_PRIMARY = 0x1
TOKEN_ADJUST_SESSIONID = 0x100
MAXIMUM_ALLOWED = 0x02000000
SECURITY_IMPERSONATION = 2
TOKEN_PRIMARY = 1
TOKEN_SESSION_ID = 12
SE_PRIVILEGE_ENABLED = 0x2
WAIT_TIMEOUT = 0x102
CREATE_UNICODE_ENVIRONMENT = 0x400
LOGON_WITH_PROFILE = 0x1

WM_NCHITTEST = 0x0084
WM_MOUSEACTIVATE = 0x0021
HTTRANSPARENT = -1
MA_NOACTIVATEANDEAT = 4

_wndproc_ref = None


def _overlay_wndproc(hwnd, msg, wparam, lparam):
    """让覆盖层完全不参与鼠标/键盘交互，事件穿透到下层。"""
    if msg == WM_NCHITTEST:
        return HTTRANSPARENT
    if msg == WM_MOUSEACTIVATE:
        return MA_NOACTIVATEANDEAT
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def window_class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def find_privacy_window() -> int:
    found = []

    def _cb(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            if window_class_name(hwnd) in PRIVACY_WINDOW_CLASSES:
                found.append(hwnd)
                return False
            if window_title(hwnd) in PRIVACY_WINDOW_TITLES:
                found.append(hwnd)
                return False
        except Exception:  # noqa: BLE001
            pass
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return int(found[0]) if found else 0


def window_band(hwnd: int) -> int:
    """读取窗口所在的 z-band（0 表示读不到）。"""
    try:
        value = wt.DWORD(0)
        if user32.GetWindowBand(hwnd, ctypes.byref(value)):
            return int(value.value)
    except Exception:  # noqa: BLE001
        pass
    return 0


SWP_NOSIZE = 0x1
SWP_NOACTIVATE = 0x10
SWP_NOZORDER = 0x4


def push_off_screen(hwnd: int) -> bool:
    """把 UU 隐私窗口移到屏幕外。

    UU 的隐私窗口运行在 band 2（UIAccess 层级），普通/SYSTEM 进程都无法通过
    SetWindowBand 提升层级，因此改为把 UU 窗口挪走，让我们的覆盖层露出来。
    """
    rect = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    if rect.left <= -5000:
        return True
    ok = user32.SetWindowPos(
        hwnd, None, -10000, -10000, 0, 0,
        SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOZORDER,
    )
    if ok:
        log.info("已将 UU 隐私窗口移出屏幕")
    else:
        log.info("移出 UU 隐私窗口失败 err=%s", ctypes.get_last_error())
    return bool(ok)


def get_monitors() -> list[tuple[int, int, int, int]]:
    rects = []

    def _cb(hmon, _hdc, _rect, _lp):
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcMonitor
            rects.append((r.left, r.top, r.right, r.bottom))
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(_cb), 0)
    return rects


def load_config() -> tuple[dict, float]:
    cfg = dict(DEFAULT_CONFIG)
    mtime = 0.0
    try:
        if CONFIG_PATH.exists():
            mtime = CONFIG_PATH.stat().st_mtime
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key in DEFAULT_CONFIG:
                    if key in data:
                        cfg[key] = data[key]
    except Exception as exc:  # noqa: BLE001
        log.warning("读取配置失败: %s", exc)
    if cfg.get("fit") not in ("cover", "contain", "stretch"):
        cfg["fit"] = "cover"
    return cfg, mtime


def render_image(path: str, size: tuple[int, int], fit: str) -> bytes | None:
    try:
        img = Image.open(path)
        img = ImageOps.exif_transpose(img).convert("RGBA")
    except Exception as exc:  # noqa: BLE001
        log.warning("图片读取失败 %s: %s", path, exc)
        return None
    w, h = size
    if w <= 0 or h <= 0:
        return None
    if fit == "stretch":
        out = img.resize((w, h), Image.LANCZOS)
    elif fit == "contain":
        thumb = img.copy()
        thumb.thumbnail((w, h), Image.LANCZOS)
        out = Image.new("RGBA", (w, h), (0, 0, 0, 255))
        out.paste(thumb, ((w - thumb.width) // 2, (h - thumb.height) // 2), thumb)
    else:
        out = ImageOps.fit(img, (w, h), Image.LANCZOS)
    # DIB 要求 BGRA 内存序：split 返回 (R,G,B,A)，重排为 (B,G,R,A)
    r, g, b, a = out.split()
    return Image.merge("RGBA", (b, g, r, a)).tobytes()


# ---------------------------------------------------------------- 屏幕亮度（WMI）
def _run_ps(script: str, timeout: float = 10.0) -> str | None:
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, errors="ignore",
            timeout=timeout, creationflags=CREATE_NO_WINDOW,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("亮度命令异常: %s", exc)
        return None
    if result.returncode != 0:
        log.warning("亮度命令失败 rc=%s %s", result.returncode, (result.stderr or "").strip()[:200])
        return None
    return (result.stdout or "").strip()


def get_brightness() -> int | None:
    out = _run_ps(
        "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness"
        " | Select-Object -First 1"
    )
    if not out:
        return None
    try:
        return int(out.splitlines()[-1].strip())
    except (ValueError, IndexError):
        return None


def set_brightness(level: int) -> bool:
    level = max(0, min(100, int(level)))
    script = (
        "Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | "
        "ForEach-Object { Invoke-CimMethod -InputObject $_ -MethodName WmiSetBrightness "
        f"-Arguments @{{Timeout=1; Brightness={level}}} | Out-Null }}; 'OK'"
    )
    out = _run_ps(script)
    return bool(out) and "OK" in out


def _save_dim_state(original: int) -> None:
    try:
        DIM_STATE_PATH.write_text(json.dumps({"original": original}), encoding="utf-8")
    except OSError as exc:
        log.warning("保存亮度状态失败: %s", exc)


def _load_dim_state() -> int | None:
    try:
        if DIM_STATE_PATH.exists():
            data = json.loads(DIM_STATE_PATH.read_text(encoding="utf-8"))
            return int(data.get("original"))
    except Exception:  # noqa: BLE001
        pass
    return None


def _clear_dim_state() -> None:
    try:
        DIM_STATE_PATH.unlink(missing_ok=True)
    except OSError:
        pass


class OverlayWindow:
    def __init__(self, rect: tuple[int, int, int, int]):
        self.rect = rect
        self.hwnd = 0
        self.dc = 0
        self.memdc = 0
        self.hbmp = 0
        self.owner = 0
        self.band = 0
        self.band_failed = False
        self._create()

    def _create(self) -> None:
        x1, y1, x2, y2 = self.rect
        self.hwnd = user32.CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT,
            "UUPrivacyOverlayWindow",
            "",
            WS_POPUP,
            x1,
            y1,
            x2 - x1,
            y2 - y1,
            None,
            None,
            kernel32.GetModuleHandleW(None),
            None,
        )
        if not self.hwnd:
            log.error("创建覆盖窗口失败 err=%s", ctypes.get_last_error())
            return
        ok = user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE)
        if not ok:
            user32.SetWindowDisplayAffinity(self.hwnd, WDA_MONITOR)
        log.info("覆盖窗口 hwnd=%s rect=%s exclude_capture=%s", self.hwnd, self.rect, ok)

    def set_image(self, data: bytes) -> None:
        if not self.hwnd:
            return
        x1, y1, x2, y2 = self.rect
        w, h = x2 - x1, y2 - y1
        if w <= 0 or h <= 0:
            return
        if self.memdc:
            gdi32.DeleteObject(self.hbmp)
            gdi32.DeleteDC(self.memdc)
            user32.ReleaseDC(None, self.dc)
            self.memdc = self.dc = self.hbmp = 0
        self.dc = user32.GetDC(None)
        self.memdc = gdi32.CreateCompatibleDC(self.dc)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        bits = ctypes.c_void_p()
        self.hbmp = gdi32.CreateDIBSection(self.dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        if not self.hbmp:
            log.error("CreateDIBSection 失败 err=%s", ctypes.get_last_error())
            return
        gdi32.SelectObject(self.memdc, self.hbmp)
        ctypes.memmove(bits, data, min(len(data), w * h * 4))
        gdi32.GdiFlush()
        size = wt.SIZE(w, h)
        src = wt.POINT(0, 0)
        dst = wt.POINT(x1, y1)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(
            self.hwnd, self.dc, ctypes.byref(dst), ctypes.byref(size),
            self.memdc, ctypes.byref(src), 0, ctypes.byref(blend), ULW_ALPHA,
        )
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)

    def set_band(self, target: int) -> bool:
        """把覆盖层提升到指定 z-band（UU 隐私窗口在 band 2）。"""
        if not self.hwnd or target <= 1:
            return True
        if self.band == target:
            return True
        if self.band_failed:
            return False
        try:
            ctypes.set_last_error(0)
            if user32.SetWindowBand(self.hwnd, None, target):
                self.band = target
                log.info("提升覆盖层层级 band=%s", target)
                return True
            self.band_failed = True
            log.info("提升覆盖层层级失败 band=%s err=%s（改用移出 UU 窗口策略）", target, ctypes.get_last_error())
        except Exception as exc:  # noqa: BLE001
            self.band_failed = True
            log.info("提升覆盖层层级异常 %s", exc)
        return False

    def set_owner(self, owner: int) -> bool:
        if not self.hwnd or not owner:
            return False
        if self.owner == owner:
            return True
        ctypes.set_last_error(0)
        user32.SetWindowLongPtrW(self.hwnd, GWLP_HWNDPARENT, ctypes.c_ssize_t(owner))
        readback = int(user32.GetWindowLongPtrW(self.hwnd, GWLP_HWNDPARENT))
        ok = readback == owner
        if ok:
            self.owner = owner
        else:
            log.info("设置所有者失败 owner=%s readback=%s last_error=%s", owner, readback, ctypes.get_last_error())
        return ok

    def keep_top(self) -> None:
        if self.hwnd:
            user32.SetWindowPos(
                self.hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
            )

    def destroy(self) -> None:
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = 0
        if self.memdc:
            gdi32.DeleteObject(self.hbmp)
            gdi32.DeleteDC(self.memdc)
            user32.ReleaseDC(None, self.dc)
            self.memdc = self.dc = self.hbmp = 0


def register_overlay_class() -> None:
    global _wndproc_ref
    _wndproc_ref = WNDPROC(_overlay_wndproc)
    wc = WNDCLASSW()
    wc.lpfnWndProc = _wndproc_ref
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.lpszClassName = "UUPrivacyOverlayWindow"
    if not user32.RegisterClassW(ctypes.byref(wc)):
        err = ctypes.get_last_error()
        if err not in (1410,):  # class already exists
            log.warning("注册窗口类失败 err=%s", err)


class Agent:
    def __init__(self) -> None:
        self.cfg, self.mtime = load_config()
        self.image_path = ""
        self.fit = ""
        self.overlays: list[OverlayWindow] = []
        self.monitors: list[tuple[int, int, int, int]] = []
        self.privacy = 0
        self.last_render_key = None
        self.moved: dict[int, tuple[int, int, int, int]] = {}
        self.dim_active = False
        self.dim_original: int | None = None
        self.dim_applied: int | None = None
        self.dim_failed = False

    def reload_config(self) -> None:
        if not CONFIG_PATH.exists():
            return
        try:
            mtime = CONFIG_PATH.stat().st_mtime
        except OSError:
            return
        if mtime != self.mtime:
            self.mtime = mtime
            self.cfg, _ = load_config()
            log.info("配置更新 image=%s fit=%s enabled=%s", self.cfg.get("image"), self.cfg.get("fit"), self.cfg.get("enabled"))
            self.last_render_key = None

    def _ensure_overlays(self) -> None:
        monitors = get_monitors()
        if monitors != self.monitors:
            self._destroy_overlays()
            self.monitors = monitors
            for rect in monitors:
                overlay = OverlayWindow(rect)
                if overlay.hwnd:
                    self.overlays.append(overlay)
        key = (self.cfg.get("image", ""), self.cfg.get("fit", "cover"), tuple(self.monitors))
        if key != self.last_render_key:
            self.last_render_key = key
            path = self.cfg.get("image", "")
            fit = self.cfg.get("fit", "cover")
            if path and Path(path).exists():
                for overlay in self.overlays:
                    x1, y1, x2, y2 = overlay.rect
                    data = render_image(path, (x2 - x1, y2 - y1), fit)
                    if data:
                        overlay.set_image(data)
                log.info("渲染图片 %s (%s)", path, fit)
            else:
                log.warning("图片不存在: %s", path)

    def _destroy_overlays(self) -> None:
        for overlay in self.overlays:
            overlay.destroy()
        self.overlays.clear()
        self.monitors = []
        self.last_render_key = None

    def tick(self) -> None:
        self.reload_config()
        privacy = find_privacy_window()
        if privacy != self.privacy:
            self.privacy = privacy
            log.info("隐私窗口 %s hwnd=%s", "出现" if privacy else "消失", privacy)
        enabled = bool(self.cfg.get("enabled", True))
        has_image = bool(self.cfg.get("image")) and Path(self.cfg.get("image", "")).exists()
        is_black = False
        if has_image:
            try:
                is_black = Path(self.cfg.get("image", "")).resolve() == (CONFIG_DIR / "black.png").resolve()
            except OSError:
                is_black = False
        if privacy and enabled and has_image:
            self._ensure_overlays()
            band = window_band(privacy)
            for overlay in self.overlays:
                overlay.set_band(band)
            # 覆盖层无法进入 UU 所在层级时，把 UU 窗口挪出屏幕
            if band > 1:
                if privacy not in self.moved:
                    rect = wt.RECT()
                    if user32.GetWindowRect(privacy, ctypes.byref(rect)):
                        if rect.left > -5000:
                            self.moved[privacy] = (rect.left, rect.top, rect.right, rect.bottom)
                        else:
                            # 已被上一个代理挪走：按窗口尺寸匹配显示器推断原位
                            w = rect.right - rect.left
                            h = rect.bottom - rect.top
                            ox, oy = 0, 0
                            for x1, y1, x2, y2 in get_monitors():
                                if (x2 - x1, y2 - y1) == (w, h):
                                    ox, oy = x1, y1
                                    break
                            self.moved[privacy] = (ox, oy, ox + w, oy + h)
                push_off_screen(privacy)
            all_owned = True
            for overlay in self.overlays:
                if not overlay.set_owner(privacy):
                    all_owned = False
            # owner 关系本身就能把覆盖层保持在上方；只有 owner 失败时才用置顶兜底。
            if not all_owned:
                for overlay in self.overlays:
                    overlay.keep_top()
        else:
            if self.overlays:
                log.info("撤下覆盖层")
            self._restore_moved()
            self._destroy_overlays()
        self._update_brightness(bool(privacy and enabled and has_image and is_black))

    def _update_brightness(self, want_dim: bool) -> None:
        """仅在使用纯黑背景预设且被控时调暗屏幕，退出后恢复原亮度。"""
        level = max(0, min(50, int(self.cfg.get("dim_level", 10) or 0)))
        if want_dim:
            if self.dim_active:
                if self.dim_applied != level and set_brightness(level):
                    self.dim_applied = level
                    log.info("更新屏幕亮度 %s%%", level)
                return
            if self.dim_failed:
                return
            original = _load_dim_state()
            if original is None:
                original = get_brightness()
            if original is None:
                self.dim_failed = True
                log.warning("读取屏幕亮度失败，跳过自动调暗")
                return
            _save_dim_state(original)
            if set_brightness(level):
                self.dim_active = True
                self.dim_original = original
                self.dim_applied = level
                log.info("已调暗屏幕亮度 %s -> %s", original, level)
            else:
                _clear_dim_state()
                self.dim_failed = True
                log.warning("设置屏幕亮度失败")
            return
        if self.dim_active:
            original = self.dim_original
            if original is None:
                original = _load_dim_state()
            if original is not None and set_brightness(original):
                log.info("已恢复屏幕亮度 %s", original)
            self.dim_active = False
            self.dim_original = None
            self.dim_applied = None
            _clear_dim_state()
        else:
            leftover = _load_dim_state()
            if leftover is not None:
                if set_brightness(leftover):
                    log.info("恢复上次遗留的屏幕亮度 %s", leftover)
                _clear_dim_state()
        self.dim_failed = False

    def _restore_moved(self) -> None:
        """撤下覆盖层时把被挪走的 UU 窗口放回原位，避免隐私屏保失效残留。"""
        for hwnd, (left, top, _right, _bottom) in list(self.moved.items()):
            if user32.IsWindow(hwnd):
                user32.SetWindowPos(
                    hwnd, None, left, top, 0, 0,
                    SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOZORDER,
                )
                log.info("已恢复 UU 隐私窗口位置 hwnd=%s", hwnd)
            del self.moved[hwnd]

    def run(self) -> None:
        log.info("守护代理启动 pid=%s session=%s", os.getpid(), kernel32.WTSGetActiveConsoleSessionId())
        while True:
            try:
                self.tick()
                pump_messages()
            except Exception as exc:  # noqa: BLE001
                log.exception("代理循环异常: %s", exc)
            time.sleep(0.3)


# ---------------------------------------------------------------- SYSTEM 启动器
def enable_privileges(names: list[str]) -> None:
    token = wt.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(),
        TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY,
        ctypes.byref(token),
    ):
        log.warning("OpenProcessToken 失败 err=%s", ctypes.get_last_error())
        return
    tp = TOKEN_PRIVILEGES()
    tp.PrivilegeCount = 0
    for name in names:
        luid = LUID()
        if advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
            tp.Privileges[tp.PrivilegeCount].Luid = luid
            tp.Privileges[tp.PrivilegeCount].Attributes = SE_PRIVILEGE_ENABLED
            tp.PrivilegeCount += 1
    if tp.PrivilegeCount:
        advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
    kernel32.CloseHandle(token)


def spawn_agent_in_session(session: int) -> PROCESS_INFORMATION | None:
    token = wt.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(),
        TOKEN_DUPLICATE | TOKEN_ASSIGN_PRIMARY | TOKEN_QUERY | TOKEN_ADJUST_PRIVILEGES | TOKEN_ADJUST_SESSIONID,
        ctypes.byref(token),
    ):
        log.error("OpenProcessToken 失败 err=%s", ctypes.get_last_error())
        return None
    dup = wt.HANDLE()
    if not advapi32.DuplicateTokenEx(
        token, MAXIMUM_ALLOWED, None, SECURITY_IMPERSONATION, TOKEN_PRIMARY, ctypes.byref(dup)
    ):
        log.error("DuplicateTokenEx 失败 err=%s", ctypes.get_last_error())
        kernel32.CloseHandle(token)
        return None
    sid = wt.DWORD(session)
    if not advapi32.SetTokenInformation(dup, TOKEN_SESSION_ID, ctypes.byref(sid), ctypes.sizeof(sid)):
        log.error("SetTokenInformation 失败 err=%s", ctypes.get_last_error())

    exe = sys.executable
    cmdline = f'"{exe}" --agent'
    log.info("准备投放代理 exe=%s exists=%s", exe, os.path.exists(exe))
    si = STARTUPINFOW()
    si.cb = ctypes.sizeof(STARTUPINFOW)
    si.lpDesktop = "winsta0\\default"
    pi = PROCESS_INFORMATION()
    ok = advapi32.CreateProcessAsUserW(
        dup, None, cmdline, None, None, False,
        CREATE_UNICODE_ENVIRONMENT, None, None, ctypes.byref(si), ctypes.byref(pi),
    )
    err = ctypes.get_last_error()
    if not ok:
        log.warning("CreateProcessAsUser 失败 err=%s，尝试 CreateProcessWithTokenW", err)
        ok = advapi32.CreateProcessWithTokenW(
            dup, LOGON_WITH_PROFILE, None, cmdline, 0, None, None,
            ctypes.byref(si), ctypes.byref(pi),
        )
        err = ctypes.get_last_error()
    kernel32.CloseHandle(token)
    kernel32.CloseHandle(dup)
    if not ok:
        log.error("创建守护代理失败 err=%s", err)
        return None
    log.info("已在会话 %s 启动守护代理 pid=%s", session, pi.dwProcessId)
    return pi


def run_launcher() -> int:
    setup_logging("launcher")
    kernel32.CreateMutexW(None, False, "UU_CUSTOM_SCREENSAVER_LAUNCHER")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        log.info("启动器已在运行，退出重复实例")
        return 0
    enable_privileges(
        ["SeTcbPrivilege", "SeAssignPrimaryTokenPrivilege", "SeIncreaseQuotaPrivilege", "SeImpersonatePrivilege"]
    )
    proc: PROCESS_INFORMATION | None = None
    last_session = -1
    log.info("启动器运行 pid=%s", os.getpid())
    while True:
        session = kernel32.WTSGetActiveConsoleSessionId()
        if session == 0xFFFFFFFF:
            time.sleep(3)
            continue
        alive = False
        if proc is not None:
            alive = kernel32.WaitForSingleObject(proc.hProcess, 0) == WAIT_TIMEOUT
        if (not alive) or session != last_session:
            if proc is not None and alive:
                kernel32.TerminateProcess(proc.hProcess, 0)
            if proc is not None:
                kernel32.CloseHandle(proc.hProcess)
                kernel32.CloseHandle(proc.hThread)
            proc = spawn_agent_in_session(session)
            last_session = session
        time.sleep(3)


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wt.HWND),
        ("message", wt.UINT),
        ("wParam", wt.WPARAM),
        ("lParam", wt.LPARAM),
        ("time", wt.DWORD),
        ("pt", wt.POINT),
    ]


user32.PeekMessageW.argtypes = [ctypes.POINTER(MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]


def pump_messages() -> None:
    msg = MSG()
    while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


def is_system() -> bool:
    try:
        import subprocess

        out = subprocess.run(["whoami"], capture_output=True, text=True, errors="ignore").stdout
        return "system" in out.lower() or "system32" in out.lower()
    except Exception:  # noqa: BLE001
        return False


def run_agent() -> int:
    setup_logging("agent")
    kernel32.CreateMutexW(None, False, "UU_CUSTOM_SCREENSAVER_AGENT")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        log.info("守护代理已在运行，退出重复实例")
        return 0
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:  # noqa: BLE001
        pass
    register_overlay_class()
    Agent().run()
    return 0


if __name__ == "__main__":
    if "--launcher" in sys.argv:
        sys.exit(run_launcher())
    elif "--agent" in sys.argv:
        sys.exit(run_agent())
    else:
        print("agent.py 由主程序调用")
