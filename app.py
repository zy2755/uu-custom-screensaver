#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""UU 自定义屏保助手

原理：网易UU远程在开启“隐私屏保”时，会在被控端桌面上创建一个名为
GameViewerPrivacyMonitorWindowClass 的置顶窗口。本工具监控该窗口，
出现时用你选择的图片全屏覆盖它，并通过 SetWindowDisplayAffinity
把覆盖层从屏幕捕获中排除，因此远控画面不受影响。

请在被控端电脑（即需要显示屏保的那台电脑）上运行本工具。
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

# ---------------------------------------------------------------- DPI 感知
try:
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:  # noqa: BLE001
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        pass

from PySide6.QtCore import (
    Property,
    QEvent,
    QObject,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
    QEasingCurve,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QImage,
    QImageReader,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QButtonGroup,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

APP_NAME = "UU 自定义屏保"
APP_ID = "UUPrivacyScreensaver"
VERSION = "1.1.3"

_data_override = os.environ.get("UU_SCREENSAVER_DATA_DIR")
CONFIG_DIR = (
    Path(_data_override)
    if _data_override
    else Path(r"C:\ProgramData\UUPrivacyScreensaver")
)
CONFIG_PATH = CONFIG_DIR / "config.json"
LOG_PATH = CONFIG_DIR / "app.log"
LEGACY_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / APP_ID
TASK_NAME = "UU自定义屏保守护"

INSTALL_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$logDir = 'C:\ProgramData\UUPrivacyScreensaver'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir 'install.log'
function Write-Log($msg) { Add-Content -Path $log -Value ("{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg) }
$task = '__TASK__'
try {
    Write-Log '开始安装'
    Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name='UU自定义屏保.exe'" -Property Name,ProcessId,ExecutablePath -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath -like 'C:\Program Files\UU自定义屏保\*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Milliseconds 1200
    Get-CimInstance Win32_Process -Filter "Name='UU自定义屏保.exe'" -Property Name,ProcessId,ExecutablePath -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath -like 'C:\Program Files\UU自定义屏保\*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    $src = '__EXE__'
    $destDir = 'C:\Program Files\UU自定义屏保'
    New-Item -ItemType Directory -Force -Path $destDir | Out-Null
    $dest = Join-Path $destDir 'UU自定义屏保.exe'
    if ([IO.Path]::GetFullPath($src) -ne [IO.Path]::GetFullPath($dest)) {
        for ($i = 0; $i -lt 3; $i++) {
            try { Copy-Item -LiteralPath $src -Destination $dest -Force; break }
            catch { Start-Sleep -Milliseconds 800; if ($i -eq 2) { throw } }
        }
    }
    Write-Log "已复制到 $dest"
    $action = New-ScheduledTaskAction -Execute $dest -Argument '--launcher'
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Write-Log '计划任务已注册'
    Start-ScheduledTask -TaskName $task
    Write-Log '计划任务已启动'
} catch {
    Write-Log ('失败: ' + $_.Exception.Message)
    Write-Host $_.Exception.Message -ForegroundColor Red
    Start-Sleep -Seconds 6
    exit 1
}
"""

UNINSTALL_SCRIPT = r"""
$ErrorActionPreference = 'Continue'
$task = '__TASK__'
Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process -Filter "Name='UU自定义屏保.exe'" -Property Name,ProcessId,ExecutablePath -ErrorAction SilentlyContinue |
    Where-Object { $_.ExecutablePath -and $_.ExecutablePath -like 'C:\Program Files\UU自定义屏保\*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Milliseconds 800
Get-CimInstance Win32_Process -Filter "Name='UU自定义屏保.exe'" -Property Name,ProcessId,ExecutablePath -ErrorAction SilentlyContinue |
    Where-Object { $_.ExecutablePath -and $_.ExecutablePath -like 'C:\Program Files\UU自定义屏保\*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Remove-Item 'C:\Program Files\UU自定义屏保' -Recurse -Force -ErrorAction SilentlyContinue
"""

# 实测 4.48 版 UU 使用的是 GameViewerPrivateWindowClass；
# 旧版/某些分支使用 GameViewerPrivacyMonitorWindowClass，一并兼容。
PRIVACY_WINDOW_CLASSES = (
    "GameViewerPrivateWindowClass",
    "GameViewerPrivacyMonitorWindowClass",
)
PRIVACY_WINDOW_TITLES = (
    "GameViewerPrivateWindowName",
    "GameViewerPrivacyMonitorWindowName",
)

IMAGE_FILTER = "图片 (*.jpg *.jpeg *.png *.webp *.bmp)"

DEFAULT_CONFIG = {
    "image": "",
    "fit": "cover",  # cover / contain / stretch
    "enabled": True,
    "auto_start": False,
    "last_dir": "",
    "dim_level": 10,
}


def is_black_preset(path: str) -> bool:
    if not path:
        return False
    try:
        return Path(path).resolve() == (CONFIG_DIR / "black.png").resolve()
    except OSError:
        return False

# ---------------------------------------------------------------- Win32 API
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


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

HWND_TOPMOST = wt.HWND(-1)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

WDA_MONITOR = 0x1
WDA_EXCLUDEFROMCAPTURE = 0x11

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
VK_S = 0x53
HOTKEY_ID = 0xA11
GWLP_HWNDPARENT = -8
GWL_EXSTYLE = -20

user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]

user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.SetWindowPos.argtypes = [
    wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint
]
user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
user32.CreateWindowExW.restype = wt.HWND
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HANDLE, wt.HANDLE, ctypes.c_void_p,
]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
kernel32.GetModuleHandleW.restype = wt.HANDLE
kernel32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE

_FAKE_WNDPROC = None
_NO_CAPTURE_EXCLUDE = os.environ.get("UU_OVERLAY_NO_CAPTURE_EXCLUDE") == "1"

log = logging.getLogger(APP_ID)


def setup_logging() -> None:
    log.setLevel(logging.INFO)
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            LOG_PATH, maxBytes=256 * 1024, backupCount=1, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
    except Exception:  # noqa: BLE001
        pass
    if not getattr(sys, "frozen", False):
        stream = logging.StreamHandler()
        stream.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        log.addHandler(stream)


def window_class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def find_privacy_window() -> int:
    """返回当前可见的 UU 隐私屏保窗口句柄，没有则返回 0。"""
    found = []

    def _cb(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            cls = window_class_name(hwnd)
            if cls in PRIVACY_WINDOW_CLASSES:
                found.append(hwnd)
                return False
            if window_title(hwnd) in PRIVACY_WINDOW_TITLES:
                found.append(hwnd)
                return False
        except Exception:  # noqa: BLE001
            pass
        return True

    callback = WNDENUMPROC(_cb)
    user32.EnumWindows(callback, 0)
    return int(found[0]) if found else 0


def raise_topmost(hwnd: int) -> None:
    user32.SetWindowPos(
        wt.HWND(hwnd),
        HWND_TOPMOST,
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
    )


def exclude_from_capture(hwnd: int) -> bool:
    """让窗口不出现在屏幕捕获/远控画面里。"""
    if _NO_CAPTURE_EXCLUDE:
        return True
    if user32.SetWindowDisplayAffinity(wt.HWND(hwnd), WDA_EXCLUDEFROMCAPTURE):
        return True
    # 老系统退化为“捕获时显示为黑块”，不会把图片泄漏到远控画面
    return bool(user32.SetWindowDisplayAffinity(wt.HWND(hwnd), WDA_MONITOR))


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        legacy = LEGACY_DIR / "config.json"
        if not CONFIG_PATH.exists() and legacy.exists() and not _data_override:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            CONFIG_PATH.write_text(legacy.read_text(encoding="utf-8"), encoding="utf-8")
        if CONFIG_PATH.exists():
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key in DEFAULT_CONFIG:
                    if key in data:
                        cfg[key] = data[key]
    except Exception as exc:  # noqa: BLE001
        log.warning("读取配置失败: %s", exc)
    if cfg.get("fit") not in ("cover", "contain", "stretch"):
        cfg["fit"] = "cover"
    return cfg


def save_config(cfg: dict) -> None:
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("保存配置失败: %s", exc)


def application_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --silent'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = pythonw if pythonw.exists() else Path(sys.executable)
    return f'"{exe}" "{Path(__file__).resolve()}" --silent'


def apply_auto_start(enable: bool) -> bool:
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enable:
                winreg.SetValueEx(key, APP_ID, 0, winreg.REG_SZ, application_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_ID)
                except FileNotFoundError:
                    pass
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("设置开机启动失败: %s", exc)
        return False


def auto_start_enabled() -> bool:
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.QueryValueEx(key, APP_ID)
        return True
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- 覆盖窗口
class OverlayWindow(QWidget):
    def __init__(self, pixmap: QPixmap, fit: str):
        super().__init__(
            None,
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool,
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setFocusPolicy(Qt.NoFocus)
        self.setCursor(Qt.BlankCursor)
        self._pixmap = pixmap
        self._fit = fit
        self._scaled: QPixmap | None = None
        self._scaled_key = None
        self._affinity_ok: bool | None = None
        self._click_cb = None

    def set_click_handler(self, callback) -> None:
        self._click_cb = callback

    def set_clickable(self, on: bool) -> None:
        """预览时允许点击窗口退出，平时保持鼠标穿透。"""
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not on)
        self.setCursor(Qt.PointingHandCursor if on else Qt.BlankCursor)

    def mousePressEvent(self, event) -> None:
        if self._click_cb:
            self._click_cb()
        super().mousePressEvent(event)

    def set_content(self, pixmap: QPixmap, fit: str) -> None:
        self._pixmap = pixmap
        self._fit = fit
        self._scaled = None
        self._scaled_key = None
        self.update()

    def show_on_screen(self, screen) -> None:
        self.setGeometry(screen.geometry())
        self.show()
        hwnd = int(self.winId())
        self._affinity_ok = exclude_from_capture(hwnd)
        raise_topmost(hwnd)
        self.raise_()

    def keep_topmost(self) -> None:
        if self.isVisible():
            raise_topmost(int(self.winId()))

    def set_owner(self, owner: int) -> None:
        """把 UU 隐私窗口设为覆盖层的所有者。

        被拥有的窗口永远位于所有者之上，可以避免 UU 反复把它的窗口抬到最前。
        """
        try:
            user32.SetWindowLongPtrW(
                wt.HWND(int(self.winId())), GWLP_HWNDPARENT, ctypes.c_ssize_t(owner)
            )
        except Exception:  # noqa: BLE001
            pass

    def _scaled_for(self, target: QSize) -> QPixmap:
        dpr = self.devicePixelRatioF()
        phys = QSize(
            max(1, int(target.width() * dpr)), max(1, int(target.height() * dpr))
        )
        key = (phys.width(), phys.height(), self._fit, self._pixmap.cacheKey())
        if self._scaled is None or self._scaled_key != key:
            if self._fit == "stretch":
                self._scaled = self._pixmap.scaled(
                    phys, Qt.IgnoreAspectRatio, Qt.SmoothTransformation
                )
            elif self._fit == "contain":
                self._scaled = self._pixmap.scaled(
                    phys, Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
            else:
                self._scaled = self._pixmap.scaled(
                    phys, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
                )
            self._scaled.setDevicePixelRatio(dpr)
            self._scaled_key = key
        return self._scaled

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor("#000000"))
        if self._pixmap.isNull():
            painter.end()
            return
        scaled = self._scaled_for(self.size())
        logical_w = scaled.width() / scaled.devicePixelRatio()
        logical_h = scaled.height() / scaled.devicePixelRatio()
        x = int((self.width() - logical_w) / 2)
        y = int((self.height() - logical_h) / 2)
        painter.drawPixmap(x, y, scaled)
        painter.end()


# ---------------------------------------------------------------- 监控器
class PrivacyWatcher(QObject):
    stateChanged = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.detected = False
        self.hwnd = 0
        self.timer = QTimer(self)
        self.timer.setInterval(400)
        self.timer.timeout.connect(self.poll)

    def start(self) -> None:
        self.timer.start()

    def poll(self) -> None:
        hwnd = find_privacy_window()
        detected = bool(hwnd)
        changed = detected != self.detected
        hwnd_changed = detected and hwnd != self.hwnd
        self.detected = detected
        self.hwnd = hwnd
        if changed:
            cls = window_class_name(hwnd) if hwnd else "-"
            log.info(
                "隐私屏保窗口: %s (class=%s)", "出现" if detected else "消失", cls
            )
            self.stateChanged.emit(detected)
        elif hwnd_changed:
            # 窗口被重建：重新绑定所有者
            self.stateChanged.emit(True)


class OverlayManager(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.pixmap = QPixmap()
        self.fit = "cover"
        self.windows: list[OverlayWindow] = []
        self.visible = False
        self.owner = 0
        self.on_click = None
        app = QGuiApplication.instance()
        app.screenAdded.connect(lambda _s: self._rebuild() if self.visible else None)
        app.screenRemoved.connect(lambda _s: self._rebuild() if self.visible else None)
        self._top_timer = QTimer(self)
        self._top_timer.setInterval(500)
        self._top_timer.timeout.connect(self._keep_topmost)

    def set_owner(self, hwnd: int) -> None:
        self.owner = int(hwnd or 0)
        for window in self.windows:
            window.set_owner(self.owner)

    def set_clickable(self, on: bool) -> None:
        for window in self.windows:
            window.set_clickable(on)

    def set_image(self, path: str, fit: str) -> None:
        pixmap = QPixmap()
        if path and Path(path).exists():
            pixmap = QPixmap(path)
        self.pixmap = pixmap
        self.fit = fit
        for window in self.windows:
            window.set_content(pixmap, fit)

    def show_all(self) -> None:
        self.visible = True
        self._rebuild()
        self._top_timer.start()

    def hide_all(self) -> None:
        self.visible = False
        self._top_timer.stop()
        for window in self.windows:
            try:
                window.hide()
                window.close()
                window.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        self.windows.clear()

    def refresh(self) -> None:
        if self.visible:
            self._rebuild()

    def _rebuild(self) -> None:
        for window in self.windows:
            try:
                window.hide()
                window.close()
                window.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        self.windows.clear()
        if not self.visible:
            return
        for screen in QGuiApplication.screens():
            window = OverlayWindow(self.pixmap, self.fit)
            window.set_click_handler(self.on_click)
            window.show_on_screen(screen)
            window.set_owner(self.owner)
            window.keep_topmost()
            self.windows.append(window)
        log.info("覆盖 %d 个屏幕", len(self.windows))

    def _keep_topmost(self) -> None:
        for window in self.windows:
            if self.owner:
                window.set_owner(self.owner)
            window.keep_topmost()


# ---------------------------------------------------------------- Win11 窗口效果
EMERALD = "#34D399"
BLUE = "#60A5FA"
VIOLET = "#A78BFA"
CYAN = "#22D3EE"
AMBER = "#FBBF24"
RED = "#F87171"
TEAL = "#5EEAD4"
SLATE = "#94A3B8"
INK = "#11141A"

FIT_ITEMS = (
    ("cover", "填满裁切", EMERALD, "裁切边缘，铺满全屏"),
    ("contain", "完整显示", BLUE, "完整画面，两侧留黑边"),
    ("stretch", "拉伸铺满", VIOLET, "拉伸变形，铺满全屏"),
)


class ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", wt.DWORD),
        ("AccentFlags", wt.DWORD),
        ("GradientColor", wt.DWORD),
        ("AnimationId", wt.DWORD),
    ]


class WINCOMPATTRDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", wt.DWORD),
        ("pvData", ctypes.c_void_p),
        ("cbData", ctypes.c_size_t),
    ]


class DWM_BLURBEHIND(ctypes.Structure):
    _fields_ = [
        ("dwFlags", wt.DWORD),
        ("fEnable", wt.BOOL),
        ("hRgnBlur", wt.HANDLE),
        ("fTransitionOnMaximized", wt.BOOL),
    ]


class MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


user32.SetWindowCompositionAttribute.argtypes = [wt.HWND, ctypes.POINTER(WINCOMPATTRDATA)]
user32.SetWindowCompositionAttribute.restype = wt.BOOL
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
dwmapi.DwmSetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
dwmapi.DwmExtendFrameIntoClientArea.argtypes = [wt.HWND, ctypes.POINTER(MARGINS)]
dwmapi.DwmEnableBlurBehindWindow.argtypes = [wt.HWND, ctypes.POINTER(DWM_BLURBEHIND)]


def apply_window_chrome(hwnd: int) -> bool:
    """亚克力模糊 + 圆角 + DWM 阴影；不支持时返回 False，退化为实心深色。"""
    try:
        value = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(
            wt.HWND(hwnd), 20, ctypes.byref(value), 4
        )  # DWMWA_USE_IMMERSIVE_DARK_MODE
        win11 = sys.getwindowsversion().build >= 22000
        if win11:
            corner = ctypes.c_int(2)  # DWMWCP_ROUND
            dwmapi.DwmSetWindowAttribute(
                wt.HWND(hwnd), 33, ctypes.byref(corner), 4
            )
        blur = DWM_BLURBEHIND(1, True, None, False)
        dwmapi.DwmEnableBlurBehindWindow(wt.HWND(hwnd), ctypes.byref(blur))
        # 暗色 tint RGBA(13,16,22,0xC0)，DWORD 按 ABGR 排列
        tint = (0xC0 << 24) | (22 << 16) | (16 << 8) | 13
        accent = ACCENT_POLICY(4, 0x20 | 0x40 | 0x80 | 0x100, tint, 0)
        data = WINCOMPATTRDATA(
            19, ctypes.cast(ctypes.byref(accent), ctypes.c_void_p), ctypes.sizeof(accent)
        )
        ok = bool(user32.SetWindowCompositionAttribute(wt.HWND(hwnd), ctypes.byref(data)))
        if ok and win11:
            margins = MARGINS(-1, -1, -1, -1)
            dwmapi.DwmExtendFrameIntoClientArea(wt.HWND(hwnd), ctypes.byref(margins))
        return ok
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- 界面组件
class StatusChip(QWidget):
    """标题行右侧的状态胶囊：色点 + 文字。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._color = QColor(SLATE)
        self._text = "等待屏保"
        font = QFont()
        font.setPixelSize(10)
        self.setFont(font)
        self.setFixedHeight(18)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_state(self, color: str, text: str) -> None:
        self._color = QColor(color)
        self._text = text
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = QFontMetrics(self.font())
        return QSize(7 + 5 + 5 + fm.horizontalAdvance(self._text) + 8, 18)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 0x14))
        painter.drawRoundedRect(QRectF(self.rect()), 8, 8)
        cy = self.height() / 2
        painter.setBrush(self._color)
        painter.drawEllipse(QRectF(7, cy - 2.5, 5, 5))
        painter.setPen(QColor(0xB3, 0xCB, 0xD5, 0xE1))
        painter.drawText(QRectF(17, 0, self.width() - 24, self.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, self._text)
        painter.end()


class TitleBar(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(30)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 0, 0, 0)
        layout.setSpacing(6)
        title = QLabel("UU 自定义屏保")
        title.setObjectName("PanelTitle")
        layout.addWidget(title)
        layout.addStretch(1)
        self.chip = StatusChip()
        layout.addWidget(self.chip)
        layout.addSpacing(2)
        self.min_btn = QPushButton("–")
        self.min_btn.setObjectName("WinBtn")
        self.min_btn.setFixedSize(26, 22)
        self.min_btn.setCursor(Qt.PointingHandCursor)
        self.min_btn.setToolTip("最小化")
        layout.addWidget(self.min_btn)
        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("WinCloseBtn")
        self.close_btn.setFixedSize(26, 22)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setToolTip("关闭到托盘")
        layout.addWidget(self.close_btn)


class ImageDropArea(QFrame):
    clicked = Signal()
    fileDropped = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DropArea")
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(178)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._pixmap = QPixmap()
        self._hover = False
        self._file_name = ""
        self._res_text = ""

    def set_image(self, path: str) -> None:
        self._pixmap = QPixmap(path) if path and Path(path).exists() else QPixmap()
        self._file_name = Path(path).name if path else ""
        if not self._pixmap.isNull():
            self._res_text = f"{self._pixmap.width()}×{self._pixmap.height()}"
        else:
            self._res_text = ""
        self.update()

    def has_image(self) -> bool:
        return not self._pixmap.isNull()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.toLocalFile().lower().endswith(
                    (".jpg", ".jpeg", ".png", ".webp", ".bmp")
                ):
                    self._hover = True
                    self.update()
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path:
                self.fileDropped.emit(path)
                event.acceptProposedAction()
                return

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 9, 9)
        painter.setClipPath(path)
        painter.fillPath(
            path, QColor(255, 255, 255, 0x14 if self._hover else 0x0F)
        )

        if not self._pixmap.isNull():
            scaled = self._pixmap.scaled(
                self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
            )
            x = (self.width() - scaled.width()) // 2
            y = (self.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
            scrim = QLinearGradient(0, self.height() - 40, 0, self.height())
            scrim.setColorAt(0, QColor(0, 0, 0, 0))
            scrim.setColorAt(1, QColor(0, 0, 0, 175))
            painter.fillRect(QRectF(0, self.height() - 40, self.width(), 40), scrim)
            font = QFont()
            font.setPixelSize(10)
            painter.setFont(font)
            painter.setPen(QColor(0xF2, 0xFF, 0xFF, 0xFF))
            fm = QFontMetrics(font)
            name = fm.elidedText(self._file_name, Qt.ElideMiddle, self.width() - 100)
            painter.drawText(QRectF(10, self.height() - 26, self.width() - 100, 18),
                             Qt.AlignVCenter | Qt.AlignLeft, name)
            painter.setPen(QColor(0xB3, 0xCB, 0xD5, 0xE1))
            painter.drawText(QRectF(self.width() - 88, self.height() - 26, 78, 18),
                             Qt.AlignVCenter | Qt.AlignRight, self._res_text)
        else:
            cx, cy = self.width() / 2, self.height() / 2 - 24
            pen = QPen(QColor(0x80, 0xCB, 0xD5, 0xE1))
            pen.setWidthF(1.6)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            mountain = QPainterPath()
            mountain.moveTo(cx - 22, cy + 12)
            mountain.lineTo(cx - 6, cy - 8)
            mountain.lineTo(cx + 3, cy + 3)
            mountain.lineTo(cx + 10, cy - 5)
            mountain.lineTo(cx + 22, cy + 12)
            painter.drawPath(mountain)
            painter.drawEllipse(QRectF(cx + 8, cy - 16, 9, 9))
            font = QFont()
            font.setPixelSize(12)
            font.setWeight(QFont.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor(0xA6, 0xE2, 0xE8, 0xF0))
            painter.drawText(QRectF(0, cy + 22, self.width(), 20),
                             Qt.AlignCenter, "点击选择屏保图片")
            font.setPixelSize(10)
            font.setWeight(QFont.Normal)
            painter.setFont(font)
            painter.setPen(QColor(0x80, 0xCB, 0xD5, 0xE1))
            painter.drawText(QRectF(0, cy + 42, self.width(), 16),
                             Qt.AlignCenter, "支持拖拽 JPG / PNG / WEBP")
        painter.setClipping(False)
        painter.setPen(QPen(QColor(255, 255, 255, 0x1A if self._hover else 0x0D), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, 9, 9)
        painter.end()


class MiniSwitch(QAbstractButton):
    """30×16 迷你开关，滑块带 140ms 缓动。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(30, 16)
        self._knob_x = 0.0
        self._anim = QPropertyAnimation(self, b"knobX", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)

    def _get_knob_x(self) -> float:
        return self._knob_x

    def _set_knob_x(self, value: float) -> None:
        self._knob_x = value
        self.update()

    knobX = Property(float, _get_knob_x, _set_knob_x)

    def _animate(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._knob_x)
        self._anim.setEndValue(14.0 if checked else 0.0)
        self._anim.start()

    def sync(self, checked: bool) -> None:
        self.blockSignals(True)
        self.setChecked(checked)
        self.blockSignals(False)
        self._anim.stop()
        self._knob_x = 14.0 if checked else 0.0
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(EMERALD) if self.isChecked() else QColor(255, 255, 255, 0x33))
        painter.drawRoundedRect(QRectF(0, 0, 30, 16), 8, 8)
        painter.setBrush(QColor(INK) if self.isChecked() else QColor("#E5E7EB"))
        painter.drawEllipse(QRectF(2.5 + self._knob_x, 2.5, 11, 11))
        painter.end()


class SegControl(QWidget):
    """分段控件：轨道 + 彩色滑块（140ms 缓动）+ 透明按钮。"""

    currentChanged = Signal(str)

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self._items = list(items)
        self._index = 0
        self._x = 3.0
        self.setFixedHeight(34)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons = {}
        for key, label, _color, _desc in self._items:
            btn = QPushButton(label, self)
            btn.setObjectName("SegBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            self._group.addButton(btn)
            self._buttons[key] = btn
            btn.clicked.connect(lambda _c=False, k=key: self.set_current(k))
        self._anim = QPropertyAnimation(self, b"indicatorX", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._buttons[self._items[0][0]].setChecked(True)

    def _get_x(self) -> float:
        return self._x

    def _set_x(self, value: float) -> None:
        self._x = value
        self.update()

    indicatorX = Property(float, _get_x, _set_x)

    def _seg_width(self) -> float:
        return (self.width() - 6) / len(self._items)

    def _target_x(self, index: int) -> float:
        return 3 + index * self._seg_width()

    def set_current(self, key: str, animate: bool = True) -> None:
        index = next(i for i, item in enumerate(self._items) if item[0] == key)
        changed = index != self._index
        self._index = index
        self._buttons[key].setChecked(True)
        self._anim.stop()
        if animate and changed:
            self._anim.setStartValue(self._x)
            self._anim.setEndValue(self._target_x(index))
            self._anim.start()
        else:
            self._x = self._target_x(index)
            self.update()
        if changed:
            self.currentChanged.emit(key)

    def current(self) -> str:
        return self._items[self._index][0]

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        seg_w = self._seg_width()
        for i, (key, _label, _color, _desc) in enumerate(self._items):
            self._buttons[key].setGeometry(int(3 + i * seg_w), 3, int(seg_w), 28)
        self._x = self._target_x(self._index)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 0x12))
        painter.drawRoundedRect(QRectF(self.rect()), 9, 9)
        color = QColor(self._items[self._index][2])
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(self._x, 3, self._seg_width(), 28), 7, 7)
        painter.end()


class ThinBar(QWidget):
    """3px 细进度条，填充比例带缓动。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(3)
        self._frac = 0.0
        self._color = QColor(TEAL)
        self._anim = QPropertyAnimation(self, b"frac", self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

    def _get_frac(self) -> float:
        return self._frac

    def _set_frac(self, value: float) -> None:
        self._frac = value
        self.update()

    frac = Property(float, _get_frac, _set_frac)

    def set_value(self, frac: float, color: str, animate: bool = True) -> None:
        self._color = QColor(color)
        self._anim.stop()
        if animate:
            self._anim.setStartValue(self._frac)
            self._anim.setEndValue(max(0.0, min(1.0, frac)))
            self._anim.start()
        else:
            self._frac = max(0.0, min(1.0, frac))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 0x14))
        painter.drawRoundedRect(QRectF(self.rect()), 1.5, 1.5)
        if self._frac > 0.01:
            painter.setBrush(self._color)
            painter.drawRoundedRect(
                QRectF(0, 0, self.width() * self._frac, 3), 1.5, 1.5
            )
        painter.end()


class MetricTile(QFrame):
    """指标卡片：小标签 + 大数字 + 细进度条 + 副文案。"""

    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        self.setObjectName("Tile")
        self.setFixedHeight(84)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 9)
        layout.setSpacing(0)
        self._label = QLabel(label)
        self._label.setObjectName("TileLabel")
        layout.addWidget(self._label)
        value_row = QHBoxLayout()
        value_row.setSpacing(3)
        value_row.setContentsMargins(0, 1, 0, 0)
        self._value = QLabel("—")
        self._value.setObjectName("TileValue")
        value_row.addWidget(self._value)
        self._unit = QLabel("")
        self._unit.setObjectName("TileUnit")
        self._unit.setAlignment(Qt.AlignBottom)
        value_row.addWidget(self._unit)
        value_row.addStretch(1)
        layout.addLayout(value_row)
        self.bar = ThinBar()
        layout.addSpacing(6)
        layout.addWidget(self.bar)
        self._sub = QLabel("")
        self._sub.setObjectName("TileSub")
        layout.addSpacing(6)
        layout.addWidget(self._sub)

    def set_value(self, value: str, unit: str = "", sub: str = "",
                  frac: float = 0.0, color: str = TEAL,
                  value_color: str = "", animate: bool = True) -> None:
        self._value.setText(value)
        if value_color:
            self._value.setStyleSheet(f"color: {value_color};")
        else:
            self._value.setStyleSheet("")
        self._unit.setText(unit)
        fm = QFontMetrics(self._sub.font())
        avail = max(60, self.width() - 20)
        self._sub.setText(fm.elidedText(sub, Qt.ElideMiddle, avail))
        self.bar.set_value(frac, color, animate)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(255, 255, 255, 0x0D), 1))
        painter.setBrush(QColor(255, 255, 255, 0x0F))
        painter.drawRoundedRect(rect, 9, 9)
        painter.end()


def _icon_glyph(painter: QPainter, box: QRectF, fill: QColor, sun: QColor) -> None:
    w, h = box.width(), box.height()

    def pt(a: float, b: float) -> QPointF:
        return QPointF(box.left() + w * a, box.top() + h * b)

    path = QPainterPath()
    path.moveTo(pt(0.00, 1.00))
    path.lineTo(pt(0.34, 0.16))
    path.lineTo(pt(0.56, 0.62))
    path.lineTo(pt(0.70, 0.40))
    path.lineTo(pt(1.00, 1.00))
    path.closeSubpath()
    painter.setPen(Qt.NoPen)
    painter.setBrush(fill)
    painter.drawPath(path)
    painter.setBrush(sun)
    radius = w * 0.095
    painter.drawEllipse(pt(0.77, 0.20), radius, radius)


def make_app_icon(size: int = 256) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)

    painter.save()
    painter.translate(size * 0.5, size * 0.5)
    painter.rotate(-10)
    painter.translate(-size * 0.5, -size * 0.5)
    back = QRectF(size * 0.08, size * 0.12, size * 0.66, size * 0.66)
    back_grad = QLinearGradient(back.topLeft(), back.bottomRight())
    back_grad.setColorAt(0, QColor("#0E7490"))
    back_grad.setColorAt(1, QColor("#134E4A"))
    painter.setBrush(back_grad)
    painter.drawRoundedRect(back, size * 0.12, size * 0.12)
    back_pen = QPen(QColor(255, 255, 255, 80))
    back_pen.setWidthF(max(1.0, size * 0.014))
    painter.setPen(back_pen)
    painter.setBrush(Qt.NoBrush)
    inset = size * 0.008
    back_inner = back.adjusted(inset, inset, -inset, -inset)
    painter.drawRoundedRect(back_inner, back_inner.width() * 0.18, back_inner.width() * 0.18)
    painter.restore()

    front = QRectF(size * 0.26, size * 0.26, size * 0.68, size * 0.68)
    if size >= 32:
        halo = size * 0.016
        halo_rect = front.adjusted(-halo, -halo * 0.4, halo, halo * 1.6)
        painter.setBrush(QColor(4, 20, 30, 70))
        painter.drawRoundedRect(halo_rect, halo_rect.width() * 0.19, halo_rect.width() * 0.19)
    front_grad = QLinearGradient(front.topLeft(), front.bottomRight())
    front_grad.setColorAt(0.0, QColor("#6EE7B7"))
    front_grad.setColorAt(0.45, QColor(EMERALD))
    front_grad.setColorAt(1.0, QColor("#0891B2"))
    painter.setPen(Qt.NoPen)
    painter.setBrush(front_grad)
    painter.drawRoundedRect(front, front.width() * 0.19, front.width() * 0.19)
    if size >= 32:
        front_pen = QPen(QColor(255, 255, 255, 150))
        front_pen.setWidthF(max(1.0, size * 0.014))
        painter.setPen(front_pen)
        painter.setBrush(Qt.NoBrush)
        front_inner = front.adjusted(inset, inset, -inset, -inset)
        painter.drawRoundedRect(front_inner, front_inner.width() * 0.19, front_inner.width() * 0.19)
    box = QRectF(
        front.left() + front.width() * 0.18,
        front.top() + front.height() * 0.26,
        front.width() * 0.64,
        front.height() * 0.50,
    )
    _icon_glyph(painter, box, QColor(255, 255, 255), QColor(255, 255, 255, 225))
    painter.end()
    return QIcon(pix)


# ---------------------------------------------------------------- 主窗口
class DarkDialogFilter(QObject):
    """给 QMessageBox 等 Qt 对话框补深色原生标题栏。"""

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Show and isinstance(obj, QMessageBox):
            try:
                value = ctypes.c_int(1)
                dwmapi.DwmSetWindowAttribute(
                    wt.HWND(int(obj.winId())), 20, ctypes.byref(value), 4
                )
            except Exception:  # noqa: BLE001
                pass
        return False


class MainWindow(QWidget):
    def __init__(self, cfg: dict, overlays: OverlayManager, watcher: PrivacyWatcher):
        super().__init__(None)
        self.cfg = cfg
        self.overlays = overlays
        self.watcher = watcher
        self.previewing = False
        self.manual_on = False
        self.quitting = False

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(make_app_icon())
        self.setWindowFlags(
            Qt.Window | Qt.FramelessWindowHint | Qt.WindowMinMaxButtonsHint
        )
        self._acrylic = False
        self._chrome_done = False
        self._drag_pos = None
        QApplication.instance().setStyleSheet(STYLE)
        self._dlg_filter = DarkDialogFilter(self)
        QApplication.instance().installEventFilter(self._dlg_filter)

        self._build_ui()
        self._load_into_ui()

        self.setFixedSize(340, self.layout().totalSizeHint().height())
        avail = QGuiApplication.primaryScreen().availableGeometry()
        self.move(
            avail.x() + (avail.width() - self.width()) // 2,
            avail.y() + (avail.height() - self.height()) // 2,
        )

        self.overlays.on_click = self._exit_preview

        self.watcher.stateChanged.connect(self._on_privacy_state)
        app = QGuiApplication.instance()
        app.screenAdded.connect(lambda _s: self._refresh_screen_tile())
        app.screenRemoved.connect(lambda _s: self._refresh_screen_tile())

        self.tray = self._build_tray()

    # ------------------------------ UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(0)

        self.title_bar = TitleBar()
        self.title_bar.min_btn.clicked.connect(self.showMinimized)
        self.title_bar.close_btn.clicked.connect(self.close)
        self.status_chip = self.title_bar.chip
        root.addWidget(self.title_bar)
        root.addSpacing(9)

        self.drop_area = ImageDropArea()
        self.drop_area.clicked.connect(self.choose_image)
        self.drop_area.fileDropped.connect(self.set_image)
        root.addWidget(self.drop_area)
        root.addSpacing(8)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.pick_btn = QPushButton("选择图片")
        self.pick_btn.setObjectName("PrimaryBtn")
        self.pick_btn.setFixedHeight(28)
        self.pick_btn.setCursor(Qt.PointingHandCursor)
        self.pick_btn.clicked.connect(self.choose_image)
        actions.addWidget(self.pick_btn, 1)
        self.black_btn = QPushButton("纯黑背景")
        self.black_btn.setObjectName("GhostBtn")
        self.black_btn.setFixedHeight(28)
        self.black_btn.setCursor(Qt.PointingHandCursor)
        self.black_btn.setToolTip("一键使用纯黑图片，不需要自己找图")
        self.black_btn.clicked.connect(self.use_black_preset)
        actions.addWidget(self.black_btn)
        self.preview_btn = QPushButton("预览")
        self.preview_btn.setObjectName("GhostBtn")
        self.preview_btn.setFixedHeight(28)
        self.preview_btn.setCursor(Qt.PointingHandCursor)
        self.preview_btn.setToolTip("全屏预览效果，点击屏幕退出")
        self.preview_btn.clicked.connect(self.preview)
        actions.addWidget(self.preview_btn)
        root.addLayout(actions)
        root.addSpacing(10)

        fit_head = QHBoxLayout()
        fit_title = QLabel("显示方式")
        fit_title.setObjectName("SecLabel")
        fit_head.addWidget(fit_title)
        fit_head.addStretch(1)
        self.fit_desc = QLabel("")
        self.fit_desc.setObjectName("SecDim")
        fit_head.addWidget(self.fit_desc)
        root.addLayout(fit_head)
        root.addSpacing(6)
        self.seg = SegControl(FIT_ITEMS)
        self.seg.currentChanged.connect(self.set_fit)
        root.addWidget(self.seg)
        root.addSpacing(10)

        tiles = QGridLayout()
        tiles.setSpacing(6)
        self.tile_state = MetricTile("替换状态")
        self.tile_guard = MetricTile("守护组件")
        self.tile_image = MetricTile("屏保图片")
        self.tile_screen = MetricTile("显示器")
        tiles.addWidget(self.tile_state, 0, 0)
        tiles.addWidget(self.tile_guard, 0, 1)
        tiles.addWidget(self.tile_image, 1, 0)
        tiles.addWidget(self.tile_screen, 1, 1)
        root.addLayout(tiles)
        root.addSpacing(10)

        enable_row = QHBoxLayout()
        enable_label = QLabel("自动替换隐私屏保")
        enable_label.setObjectName("RowLabel")
        enable_row.addWidget(enable_label)
        enable_row.addStretch(1)
        self.enable_box = MiniSwitch()
        self.enable_box.toggled.connect(self.set_enabled)
        enable_row.addWidget(self.enable_box)
        root.addLayout(enable_row)
        root.addSpacing(6)

        auto_row = QHBoxLayout()
        auto_label = QLabel("开机自启")
        auto_label.setObjectName("RowLabel")
        auto_row.addWidget(auto_label)
        auto_row.addStretch(1)
        self.autostart_box = MiniSwitch()
        self.autostart_box.toggled.connect(self.set_auto_start)
        auto_row.addWidget(self.autostart_box)
        root.addLayout(auto_row)
        root.addSpacing(6)

        self._dim_save_timer = QTimer(self)
        self._dim_save_timer.setSingleShot(True)
        self._dim_save_timer.setInterval(350)
        self._dim_save_timer.timeout.connect(self._save_dim_level)
        dim_row = QHBoxLayout()
        dim_label = QLabel("被控时调暗屏幕")
        dim_label.setObjectName("RowLabel")
        dim_label.setToolTip("仅在使用「纯黑背景」预设时生效；退出被控后自动恢复原亮度")
        dim_row.addWidget(dim_label)
        self.dim_slider = QSlider(Qt.Horizontal)
        self.dim_slider.setRange(0, 50)
        self.dim_slider.setSingleStep(5)
        self.dim_slider.setPageStep(10)
        self.dim_slider.setFixedHeight(18)
        self.dim_slider.setCursor(Qt.PointingHandCursor)
        self.dim_slider.valueChanged.connect(self._on_dim_slider_changed)
        dim_row.addWidget(self.dim_slider, 1)
        self.dim_value = QLabel("10%")
        self.dim_value.setObjectName("RowLabel")
        self.dim_value.setFixedWidth(34)
        self.dim_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        dim_row.addWidget(self.dim_value)
        root.addLayout(dim_row)
        root.addSpacing(8)

        service_row = QHBoxLayout()
        service_label = QLabel("守护组件（SYSTEM 权限）")
        service_label.setObjectName("RowLabel")
        service_row.addWidget(service_label)
        service_row.addStretch(1)
        self.service_btn = QPushButton("安装")
        self.service_btn.setObjectName("MiniBtn")
        self.service_btn.setFixedHeight(22)
        self.service_btn.setCursor(Qt.PointingHandCursor)
        self.service_btn.clicked.connect(self.toggle_service)
        service_row.addWidget(self.service_btn)
        root.addLayout(service_row)
        root.addSpacing(8)

        footer = QHBoxLayout()
        hotkey_hint = QLabel("Ctrl+Alt+S 手动显示 / 隐藏")
        hotkey_hint.setObjectName("FootHint")
        footer.addWidget(hotkey_hint)
        footer.addStretch(1)
        version = QLabel(f"v{VERSION}")
        version.setObjectName("FootHint")
        footer.addWidget(version)
        root.addLayout(footer)

    def _build_tray(self) -> QSystemTrayIcon | None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return None
        tray = QSystemTrayIcon(make_app_icon(), self)
        tray.setToolTip(APP_NAME)
        menu = QMenu()
        menu.aboutToShow.connect(self._mark_tray_menu_shown)
        act_show = QAction("打开面板", self)
        act_show.triggered.connect(lambda: self._run_tray_action(self.show_panel))
        act_preview = QAction("预览（点屏幕退出）", self)
        act_preview.triggered.connect(lambda: self._run_tray_action(self.preview))
        act_toggle = QAction("暂停 / 启用替换", self)
        act_toggle.triggered.connect(lambda: self._run_tray_action(self.toggle_enabled))
        act_quit = QAction("退出", self)
        act_quit.triggered.connect(lambda: self._run_tray_action(self.quit_app))
        menu.addAction(act_show)
        menu.addAction(act_preview)
        menu.addAction(act_toggle)
        menu.addSeparator()
        menu.addAction(act_quit)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: self.show_panel()
            if reason == QSystemTrayIcon.ActivationReason.Trigger
            else None
        )
        tray.show()
        return tray

    def _mark_tray_menu_shown(self) -> None:
        self._tray_menu_shown_at = time.monotonic()

    def _run_tray_action(self, handler) -> None:
        # 托盘菜单在光标处弹出，右键连点或手抖会误触菜单项，弹出后短暂忽略
        if time.monotonic() - getattr(self, "_tray_menu_shown_at", 0.0) < 0.35:
            return
        handler()

    def _load_into_ui(self) -> None:
        self.drop_area.set_image(self.cfg.get("image", ""))
        self.seg.set_current(self.cfg.get("fit", "cover"), animate=False)
        self.fit_desc.setText(
            next(d for k, _l, _c, d in FIT_ITEMS if k == self.seg.current())
        )
        self.enable_box.sync(bool(self.cfg.get("enabled", True)))
        self.autostart_box.sync(auto_start_enabled())
        self.dim_slider.blockSignals(True)
        self.dim_slider.setValue(max(0, min(50, int(self.cfg.get("dim_level", 10) or 0))))
        self.dim_slider.blockSignals(False)
        self._update_dim_controls()
        self._service_installed = False
        self.refresh_service_status()
        self._refresh_screen_tile()
        self._refresh_status()
        self._update_footer()

    # ------------------------------ 行为
    def choose_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择屏保图片", str(self._pick_start_dir()), IMAGE_FILTER
        )
        if path:
            self.set_image(path)

    def _pick_start_dir(self) -> Path:
        image = self.cfg.get("image", "")
        if image and Path(image) != CONFIG_DIR / "black.png":
            folder = Path(image).parent
            if folder.is_dir():
                return folder
        last = self.cfg.get("last_dir", "")
        if last and Path(last).is_dir():
            return Path(last)
        return Path.home()

    def use_black_preset(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        target = CONFIG_DIR / "black.png"
        if not target.exists():
            image = QImage(256, 256, QImage.Format_RGB32)
            image.fill(QColor(0, 0, 0))
            image.save(str(target), "PNG")
        self.set_image(str(target))

    def set_image(self, path: str) -> None:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull():
            QMessageBox.warning(self, APP_NAME, "这张图片无法读取，请换一张试试。")
            return
        self.cfg["image"] = path
        self.cfg["last_dir"] = str(Path(path).parent)
        save_config(self.cfg)
        self.drop_area.set_image(path)
        self.overlays.set_image(path, self.cfg["fit"])
        self._update_dim_controls()
        self._refresh_status()
        self._update_footer()
        if self.overlays.visible:
            self.overlays.refresh()

    def set_fit(self, key: str) -> None:
        self.cfg["fit"] = key
        save_config(self.cfg)
        self.seg.set_current(key)
        self.fit_desc.setText(next(d for k, _l, _c, d in FIT_ITEMS if k == key))
        self.overlays.set_image(self.cfg.get("image", ""), key)
        if self.overlays.visible:
            self.overlays.refresh()

    def set_enabled(self, enabled: bool) -> None:
        self.cfg["enabled"] = bool(enabled)
        save_config(self.cfg)
        self._refresh_status()
        self._apply_visibility()
        self._update_footer()

    def toggle_enabled(self) -> None:
        self.enable_box.setChecked(not self.enable_box.isChecked())

    def set_auto_start(self, enabled: bool) -> None:
        ok = apply_auto_start(bool(enabled))
        if not ok:
            self.autostart_box.blockSignals(True)
            self.autostart_box.setChecked(auto_start_enabled())
            self.autostart_box.blockSignals(False)
            QMessageBox.warning(self, APP_NAME, "设置开机启动失败，请检查系统权限。")
            return
        self.cfg["auto_start"] = bool(enabled)
        save_config(self.cfg)

    def _on_dim_slider_changed(self, value: int) -> None:
        self._update_dim_controls()
        self._dim_save_timer.start()

    def _save_dim_level(self) -> None:
        self.cfg["dim_level"] = int(self.dim_slider.value())
        save_config(self.cfg)

    def _update_dim_controls(self) -> None:
        black = is_black_preset(self.cfg.get("image", ""))
        self.dim_slider.setEnabled(black)
        self.dim_value.setText(f"{self.dim_slider.value()}%" if black else "—")
        self.dim_slider.setToolTip(
            "被控时的屏幕亮度（仅纯黑背景生效）" if black else "仅在使用「纯黑背景」预设时生效"
        )

    def preview(self) -> None:
        if not self.drop_area.has_image():
            QMessageBox.information(self, APP_NAME, "先选一张图片，再预览效果吧～")
            self.choose_image()
            return
        self.previewing = True
        self._refresh_status()
        self._apply_visibility()

    def _exit_preview(self) -> None:
        if not self.previewing:
            return
        self.previewing = False
        self._refresh_status()
        self._apply_visibility()

    def toggle_manual(self) -> None:
        if not self.drop_area.has_image():
            return
        self.manual_on = not self.manual_on
        self._refresh_status()
        self._apply_visibility()

    def _on_privacy_state(self, _detected: bool) -> None:
        self._refresh_status()
        self._apply_visibility()

    def _should_show(self) -> bool:
        if not self.cfg.get("enabled", True):
            return False
        if not self.drop_area.has_image():
            return False
        # 守护组件（SYSTEM）已安装时，自动替换交给 SYSTEM 代理处理，
        # 主程序不再创建覆盖层，避免抢焦点/冲突。手动预览仍可用。
        if self._service_installed and not (self.manual_on or self.previewing):
            return False
        return bool(self.watcher.detected or self.manual_on or self.previewing)

    def _apply_visibility(self) -> None:
        if self._should_show():
            self.overlays.set_owner(
                self.watcher.hwnd if self.watcher.detected else 0
            )
            if not self.overlays.visible:
                self.overlays.set_image(self.cfg.get("image", ""), self.cfg.get("fit", "cover"))
                self.overlays.show_all()
            # 预览模式下覆盖层可点击，点一下就退出
            self.overlays.set_clickable(self.previewing)
        else:
            if self.overlays.visible:
                self.overlays.hide_all()

    def _refresh_status(self) -> None:
        if self.manual_on:
            chip, color = "手动显示", CYAN
            value, sub, frac = "手动", "Ctrl+Alt+S 隐藏覆盖", 1.0
        elif self.previewing:
            chip, color = "预览中", CYAN
            value, sub, frac = "预览中", "点击屏幕退出预览", 1.0
        elif not self.cfg.get("enabled", True):
            chip, color = "已暂停", AMBER
            value, sub, frac = "已暂停", "UU 将显示默认屏保", 0.35
        elif self.watcher.detected and not self.drop_area.has_image():
            chip, color = "缺图片", AMBER
            value, sub, frac = "缺图片", "检测到屏保，请先选图片", 0.35
        elif self.watcher.detected:
            chip, color = "已替换", EMERALD
            value, sub, frac = "守护中", "UU 屏保显示你的图片", 1.0
        else:
            chip, color = "等待屏保", SLATE
            value, sub, frac = "等待中", "等待 UU 开启隐私屏保", 0.12
        self.status_chip.set_state(color, chip)
        self.tile_state.set_value(
            value, sub=sub, frac=frac, color=color,
            value_color="" if color == SLATE else color,
        )

    def _update_footer(self) -> None:
        path = self.cfg.get("image", "")
        if self.drop_area.has_image():
            size = QImageReader(path).size()
            w, h = size.width(), size.height()
            self.tile_image.set_value(
                f"{w}×{h}",
                sub=Path(path).name if path else "",
                frac=min(1.0, h / 1080) if h > 0 else 0.0,
                color=TEAL if h >= 1080 else AMBER,
            )
        else:
            self.tile_image.set_value("—", sub="未选择图片", frac=0.0, color=SLATE)

    def _refresh_screen_tile(self) -> None:
        screens = QGuiApplication.screens()
        primary = QGuiApplication.primaryScreen()
        g = primary.geometry()
        scale = round(primary.devicePixelRatio() * 100)
        self.tile_screen.set_value(
            str(len(screens)),
            unit="台",
            sub=f"主屏 {g.width()}×{g.height()} · {scale}%",
            frac=min(1.0, len(screens) / 4),
            color=BLUE,
            animate=False,
        )

    # ------------------------------ 守护组件
    def _task_installed(self) -> bool:
        try:
            result = subprocess.run(
                ["schtasks", "/Query", "/TN", TASK_NAME],
                capture_output=True,
                text=True,
                errors="ignore",
                creationflags=0x08000000,
            )
            if result.returncode == 0:
                return True
            # 任务存在但当前用户无权查询时，schtasks 返回“拒绝访问”
            text = f"{result.stdout}\n{result.stderr}".lower()
            return "access is denied" in text or "拒绝访问" in text
        except Exception:  # noqa: BLE001
            return False

    def refresh_service_status(self) -> None:
        installed = self._task_installed()
        self._service_installed = installed
        if installed:
            self.tile_guard.set_value(
                "已安装", sub="SYSTEM · 开机计划任务",
                frac=1.0, color=EMERALD, value_color=EMERALD,
            )
            self.service_btn.setText("卸载")
        else:
            self.tile_guard.set_value(
                "未安装", sub="需安装才能覆盖 UU 屏保",
                frac=0.0, color=AMBER, value_color=AMBER,
            )
            self.service_btn.setText("安装")

    def toggle_service(self) -> None:
        if self._service_installed:
            self.uninstall_service()
        else:
            self.install_service()

    def _run_elevated(self, script: str) -> bool:
        if not getattr(sys, "frozen", False):
            QMessageBox.information(
                self, APP_NAME, "请使用打包后的 exe 来安装守护组件。"
            )
            return False
        script_path = Path(os.environ.get("TEMP", str(Path.home()))) / "uu_saver_task.ps1"
        script_path.write_text(script, encoding="utf-8-sig")
        args = f'-NoProfile -ExecutionPolicy Bypass -File "{script_path}"'
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "powershell.exe", args, None, 1
        )
        if rc <= 32:
            QMessageBox.warning(
                self, APP_NAME, f"无法启动管理员 PowerShell（代码 {rc}），安装已取消。"
            )
            return False
        QTimer.singleShot(5000, self.refresh_service_status)
        QTimer.singleShot(12000, self.refresh_service_status)
        return True

    def install_service(self) -> None:
        script = INSTALL_SCRIPT.replace("__EXE__", str(Path(sys.executable))).replace(
            "__TASK__", TASK_NAME
        )
        if self._run_elevated(script):
            QMessageBox.information(
                self,
                APP_NAME,
                "已发起安装，请在 UAC 弹窗点「是」。\n安装完成后被控时会自动显示你的图片。",
            )

    def uninstall_service(self) -> None:
        script = UNINSTALL_SCRIPT.replace("__TASK__", TASK_NAME)
        if self._run_elevated(script):
            QMessageBox.information(
                self, APP_NAME, "已发起卸载，请在 UAC 弹窗点「是」。"
            )

    # ------------------------------ 窗口 / 托盘
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._chrome_done:
            self._chrome_done = True
            self._acrylic = apply_window_chrome(int(self.winId()))
            self.update()
        self._update_footer()
        self._refresh_screen_tile()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if not self._acrylic:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#14161C"))
            painter.drawRoundedRect(rect, 8, 8)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 12), 1))
        painter.drawRoundedRect(rect, 8, 8)
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            child = self.childAt(event.position().toPoint())
            if child is None or isinstance(
                child, (QLabel, TitleBar, StatusChip, MetricTile, ThinBar)
            ):
                self._drag_pos = (
                    event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                )
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def show_panel(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_app(self) -> None:
        self.quitting = True
        self.overlays.hide_all()
        if getattr(self, "tray", None):
            self.tray.hide()
        QApplication.instance().quit()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.quitting or not getattr(self, "tray", None):
            self.overlays.hide_all()
            event.accept()
            QApplication.instance().quit()
            return
        event.ignore()
        self.hide()
        if not getattr(self, "_tray_notified", False):
            self._tray_notified = True
            self.tray.showMessage(
                APP_NAME,
                "已最小化到托盘，会在后台继续守护。",
                QSystemTrayIcon.MessageIcon.Information,
                2500,
            )

    def nativeEvent(self, event_type, message):  # noqa: N802
        try:
            msg = wt.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                self.toggle_manual()
                return True, 0
        except Exception:  # noqa: BLE001
            pass
        return super().nativeEvent(event_type, message)


STYLE = """
* { font-family: "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", sans-serif; }
QWidget { background: transparent; color: #E2E8F0; font-size: 12px; }
MainWindow { background: transparent; }
QLabel#PanelTitle { font-size: 11px; font-weight: 600; color: #B3E2E8F0; }
QLabel#SecLabel { font-size: 10px; font-weight: 600; color: #80CBD5E1; }
QLabel#SecDim { font-size: 10px; color: #64748B; }
QLabel#TileLabel { font-size: 10px; font-weight: 600; color: #80CBD5E1; }
QLabel#TileValue { font-size: 19px; font-weight: 600; color: #F2FFFFFF; }
QLabel#TileUnit { font-size: 10px; color: #80CBD5E1; padding-bottom: 3px; }
QLabel#TileSub { font-size: 10px; color: #8CCBD5E1; }
QLabel#RowLabel { font-size: 11px; color: #8CCBD5E1; }
QLabel#FootHint { font-size: 10px; color: #64748B; }
QPushButton#PrimaryBtn {
    background: #34D399; color: #11141A; border: none; border-radius: 7px;
    font-size: 12px; font-weight: 600; padding: 0 14px;
}
QPushButton#PrimaryBtn:hover { background: #4ADFAC; }
QPushButton#PrimaryBtn:pressed { background: #2BB583; }
QPushButton#GhostBtn {
    background: #12FFFFFF; color: #A6E2E8F0; border: none; border-radius: 7px;
    font-size: 12px; font-weight: 600; padding: 0 12px;
}
QPushButton#GhostBtn:hover { background: #1AFFFFFF; color: #E2E8F0; }
QPushButton#GhostBtn:pressed { background: #0DFFFFFF; }
QPushButton#MiniBtn {
    background: #12FFFFFF; color: #E2E8F0; border: none; border-radius: 6px;
    font-size: 10px; font-weight: 600; padding: 0 10px;
}
QPushButton#MiniBtn:hover { background: #1AFFFFFF; }
QPushButton#MiniBtn:pressed { background: #0DFFFFFF; }
QPushButton#WinBtn {
    background: transparent; color: #A6E2E8F0; border: none; border-radius: 6px;
    font-size: 11px;
}
QPushButton#WinBtn:hover { background: #1AFFFFFF; color: #FFFFFF; }
QPushButton#WinCloseBtn {
    background: transparent; color: #A6E2E8F0; border: none; border-radius: 6px;
    font-size: 10px;
}
QPushButton#WinCloseBtn:hover { background: #F87171; color: #FFFFFF; }
QSlider::groove:horizontal { height: 4px; background: #1FFFFFFF; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #34D399; border-radius: 2px; }
QSlider::sub-page:horizontal:disabled { background: #334155; }
QSlider::handle:horizontal {
    width: 12px; height: 12px; margin: -4px 0; border-radius: 6px;
    background: #E2E8F0;
}
QSlider::handle:horizontal:disabled { background: #64748B; }
QPushButton#SegBtn {
    background: transparent; border: none; border-radius: 7px;
    color: #A6E2E8F0; font-size: 12px; font-weight: 600;
}
QPushButton#SegBtn:hover { background: #12FFFFFF; }
QPushButton#SegBtn:checked { color: #11141A; }
QPushButton#SegBtn:checked:hover { background: #12FFFFFF; }
QMenu {
    background: #161922; border: 1px solid #262B36; border-radius: 8px; padding: 5px;
}
QMenu::item { padding: 6px 20px; border-radius: 5px; color: #D8DDEA; font-size: 12px; }
QMenu::item:selected { background: #232837; }
QMenu::separator { height: 1px; background: #262B36; margin: 4px 6px; }
QMessageBox { background: #161922; }
QMessageBox QLabel { color: #E2E8F0; font-size: 12px; }
QMessageBox QPushButton {
    background: #12FFFFFF; color: #E2E8F0; border: none; border-radius: 7px;
    padding: 6px 18px; font-size: 12px; font-weight: 600;
}
QMessageBox QPushButton:hover { background: #1AFFFFFF; }
QToolTip {
    background: #161922; color: #E2E8F0; border: 1px solid #262B36;
    padding: 4px 8px; font-size: 11px;
}
"""


# ---------------------------------------------------------------- 测试窗口
def run_fake_privacy_window(seconds: int = 20) -> int:
    """创建与 UU 隐私屏保同名的测试窗口，用于本地验证（--test-window）。"""
    global _FAKE_WNDPROC
    _FAKE_WNDPROC = WNDPROC(
        lambda hwnd, msg, wp, lp: user32.DefWindowProcW(hwnd, msg, wp, lp)
    )
    wc = WNDCLASSW()
    wc.lpfnWndProc = _FAKE_WNDPROC
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.lpszClassName = PRIVACY_WINDOW_CLASSES[0]
    wc.hbrBackground = ctypes.c_void_p(6)  # BLACK_BRUSH
    user32.RegisterClassW(ctypes.byref(wc))
    hwnd = user32.CreateWindowExW(
        ctypes.c_ulong(0x00000008),  # WS_EX_TOPMOST
        PRIVACY_WINDOW_CLASSES[0],
        PRIVACY_WINDOW_TITLES[0],
        ctypes.c_ulong(0x80000000),  # WS_POPUP
        80,
        80,
        900,
        600,
        None,
        None,
        wc.hInstance,
        None,
    )
    user32.ShowWindow(wt.HWND(hwnd), 5)
    app = QApplication.instance() or QApplication([])
    # 模拟 UU 反复把自己的窗口抬到最前，用于验证覆盖层层级
    reassert = QTimer()
    reassert.setInterval(50)
    reassert.timeout.connect(lambda: raise_topmost(int(hwnd)))
    reassert.start()
    QTimer.singleShot(seconds * 1000, app.quit)
    print(f"已创建测试隐私屏保窗口，{seconds} 秒后自动关闭。按 Ctrl+C 退出。")
    try:
        return app.exec()
    except KeyboardInterrupt:
        return 0


# ---------------------------------------------------------------- 入口
def main() -> int:
    setup_logging()

    argv = sys.argv[1:]
    silent = "--silent" in argv

    if "--launcher" in argv:
        from agent import run_launcher

        return run_launcher()
    if "--agent" in argv:
        from agent import run_agent

        return run_agent()

    if "--test-window" in argv:
        seconds = 20
        for i, arg in enumerate(argv):
            if arg == "--seconds" and i + 1 < len(argv):
                try:
                    seconds = int(argv[i + 1])
                except ValueError:
                    pass
        return run_fake_privacy_window(seconds)

    kernel32.CreateMutexW(None, False, f"{APP_ID}_SingleInstance")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return 0

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(make_app_icon())

    cfg = load_config()

    watcher = PrivacyWatcher()
    overlays = OverlayManager()
    overlays.set_image(cfg.get("image", ""), cfg.get("fit", "cover"))

    window = MainWindow(cfg, overlays, watcher)
    window.setObjectName("MainWindow")
    if not silent:
        window.show()
    watcher.start()

    # 全局快捷键 Ctrl+Alt+S：手动显示 / 隐藏
    hwnd = int(window.winId())
    if user32.RegisterHotKey(
        wt.HWND(hwnd), HOTKEY_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_S
    ):
        log.info("已注册快捷键 Ctrl+Alt+S")
    else:
        log.warning("快捷键注册失败")

    log.info("启动完成 silent=%s image=%s", silent, cfg.get("image", ""))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
