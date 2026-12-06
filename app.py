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

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QGuiApplication,
    QIcon,
    QImage,
    QImageReader,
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
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

APP_NAME = "UU 自定义屏保"
APP_ID = "UUPrivacyScreensaver"
VERSION = "1.1.0"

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
}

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


# ---------------------------------------------------------------- 界面组件
class ImageDropArea(QFrame):
    clicked = Signal()
    fileDropped = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DropArea")
        self.setAcceptDrops(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumSize(300, 170)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._pixmap = QPixmap()
        self._hover = False
        self._file_name = ""

    def set_image(self, path: str) -> None:
        self._pixmap = QPixmap(path) if path and Path(path).exists() else QPixmap()
        self._file_name = Path(path).name if path else ""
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
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802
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
        rect = self.rect().adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 14, 14)
        painter.setClipPath(path)
        painter.fillRect(rect, QColor("#101218"))

        if not self._pixmap.isNull():
            scaled = self._pixmap.scaled(
                rect.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
            )
            x = rect.x() + (rect.width() - scaled.width()) // 2
            y = rect.y() + (rect.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
            # 底部渐变条 + 文件名
            grad = QPainterPath()
            grad.addRect(rect.x(), rect.bottom() - 42, rect.width(), 42)
            painter.fillPath(grad, QColor(0, 0, 0, 150))
            painter.setPen(QColor("#FFFFFF"))
            font = painter.font()
            font.setPointSize(9)
            painter.setFont(font)
            painter.drawText(
                QRect(rect.x() + 12, rect.bottom() - 34, rect.width() - 24, 26),
                Qt.AlignVCenter | Qt.AlignLeft,
                self._file_name,
            )
        else:
            pen = QPen(QColor("#3A4150"))
            pen.setWidth(1)
            pen.setStyle(Qt.DashLine)
            painter.setPen(pen)
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 13, 13)
            painter.setPen(QColor("#FF6B9D" if self._hover else "#9AA3B2"))
            font = painter.font()
            font.setPointSize(11)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(
                rect.adjusted(0, -18, 0, -18), Qt.AlignCenter, "点击选择屏保图片"
            )
            font.setPointSize(8)
            font.setBold(False)
            painter.setFont(font)
            painter.setPen(QColor("#6B7484"))
            painter.drawText(
                rect.adjusted(0, 18, 0, 18),
                Qt.AlignCenter,
                "支持 JPG / PNG / WEBP，也可以直接拖进来",
            )
        painter.end()


class ToggleSwitch(QAbstractButton):
    """自绘开关，避免原生 checkbox 的样式限制。"""

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(30)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(240, 30)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        track = QRect(0, (self.height() - 24) // 2, 44, 24)
        painter.setBrush(QColor("#FF6B9D") if self.isChecked() else QColor("#2A3042"))
        painter.drawRoundedRect(track, 12, 12)
        knob_r = 8
        cx = track.right() - 12 if self.isChecked() else track.left() + 12
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawEllipse(QPoint(int(cx), track.center().y()), knob_r, knob_r)
        painter.setPen(QColor("#D8DDEA"))
        painter.setFont(self.font())
        painter.drawText(
            QRect(56, 0, self.width() - 56, self.height()),
            Qt.AlignVCenter | Qt.AlignLeft,
            self.text(),
        )
        painter.end()


class SectionCard(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Card")


class StatusPill(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("StatusPill")
        self.set_state("idle", "等待隐私屏保…")

    def set_state(self, state: str, text: str) -> None:
        self.setProperty("state", state)
        self.setText("● " + text)
        self.style().unpolish(self)
        self.style().polish(self)


def make_app_icon(size: int = 256) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor("#FF6B9D"))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(QRect(8, 8, size - 16, size - 16), size * 0.28, size * 0.28)
    painter.setBrush(QColor("#FFFFFF"))
    # 简化的“山与太阳”图形
    path = QPainterPath()
    path.moveTo(size * 0.16, size * 0.72)
    path.lineTo(size * 0.42, size * 0.40)
    path.lineTo(size * 0.58, size * 0.58)
    path.lineTo(size * 0.70, size * 0.44)
    path.lineTo(size * 0.86, size * 0.72)
    path.closeSubpath()
    painter.drawPath(path)
    painter.drawEllipse(QPoint(int(size * 0.72), int(size * 0.30)), size * 0.08, size * 0.08)
    painter.end()
    return QIcon(pix)


# ---------------------------------------------------------------- 主窗口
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
        avail = QGuiApplication.primaryScreen().availableGeometry()
        width = max(660, min(780, avail.width() - 80))
        height = max(540, min(620, avail.height() - 80))
        self.setMinimumSize(660, 540)
        self.resize(width, height)
        self.setStyleSheet(STYLE)
        self.move(
            avail.x() + (avail.width() - width) // 2,
            avail.y() + (avail.height() - height) // 2,
        )

        self._build_ui()
        self._load_into_ui()

        self.overlays.on_click = self._exit_preview

        self.watcher.stateChanged.connect(self._on_privacy_state)

        self.tray = self._build_tray()

    # ------------------------------ UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 20)
        root.setSpacing(16)

        header = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(make_app_icon(44).pixmap(44, 44))
        logo.setFixedSize(44, 44)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("UU 自定义屏保")
        title.setObjectName("Title")
        subtitle = QLabel("把 UU远程 的隐私屏保，换成你喜欢的图片")
        subtitle.setObjectName("Subtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addWidget(logo)
        header.addSpacing(10)
        header.addLayout(title_box)
        header.addStretch(1)
        self.status_pill = StatusPill()
        header.addWidget(self.status_pill, 0, Qt.AlignTop)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(16)

        left = SectionCard()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(16, 16, 16, 16)
        left_layout.setSpacing(12)
        left_title = QLabel("屏保图片")
        left_title.setObjectName("CardTitle")
        left_layout.addWidget(left_title)
        self.drop_area = ImageDropArea()
        self.drop_area.clicked.connect(self.choose_image)
        self.drop_area.fileDropped.connect(self.set_image)
        left_layout.addWidget(self.drop_area)
        self.image_hint = QLabel("建议使用 1920×1080 以上的横图，显示效果最佳")
        self.image_hint.setObjectName("Hint")
        left_layout.addWidget(self.image_hint)
        body.addWidget(left, 3)

        right_box = QVBoxLayout()
        right_box.setSpacing(16)

        fit_card = SectionCard()
        fit_layout = QVBoxLayout(fit_card)
        fit_layout.setContentsMargins(16, 14, 16, 16)
        fit_layout.setSpacing(10)
        fit_title = QLabel("显示方式")
        fit_title.setObjectName("CardTitle")
        fit_layout.addWidget(fit_title)
        seg_row = QHBoxLayout()
        seg_row.setSpacing(8)
        self.fit_group = QButtonGroup(self)
        self.fit_group.setExclusive(True)
        self.fit_buttons = {}
        for key, label in (
            ("cover", "填满裁切"),
            ("contain", "完整显示"),
            ("stretch", "拉伸铺满"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("Seg")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            self.fit_group.addButton(btn)
            self.fit_buttons[key] = btn
            seg_row.addWidget(btn)
            btn.clicked.connect(lambda _c=False, k=key: self.set_fit(k))
        fit_layout.addLayout(seg_row)
        right_box.addWidget(fit_card)

        switch_card = SectionCard()
        switch_layout = QVBoxLayout(switch_card)
        switch_layout.setContentsMargins(16, 14, 16, 14)
        switch_layout.setSpacing(12)

        self.enable_box = ToggleSwitch("自动替换隐私屏保")
        self.enable_box.toggled.connect(self.set_enabled)
        switch_layout.addWidget(self.enable_box)

        self.autostart_box = ToggleSwitch("开机自动启动")
        self.autostart_box.toggled.connect(self.set_auto_start)
        switch_layout.addWidget(self.autostart_box)

        service_row = QHBoxLayout()
        service_row.setSpacing(8)
        self.service_label = QLabel("守护组件：检查中…")
        self.service_label.setObjectName("Hint")
        service_row.addWidget(self.service_label)
        service_row.addStretch(1)
        self.service_btn = QPushButton("安装")
        self.service_btn.setObjectName("Mini")
        self.service_btn.setCursor(Qt.PointingHandCursor)
        self.service_btn.clicked.connect(self.toggle_service)
        service_row.addWidget(self.service_btn)
        switch_layout.addLayout(service_row)
        right_box.addWidget(switch_card)

        tip_card = SectionCard()
        tip_layout = QVBoxLayout(tip_card)
        tip_layout.setContentsMargins(16, 14, 16, 14)
        tip_layout.setSpacing(6)
        tip_title = QLabel("使用小贴士")
        tip_title.setObjectName("CardTitle")
        tip_layout.addWidget(tip_title)
        tip = QLabel(
            "请在被控端电脑上保持本工具运行。\n"
            "工具只覆盖本机屏幕，不会出现在远控画面里。\n"
            "快捷键 Ctrl+Alt+S 可手动显示 / 隐藏。"
        )
        tip.setObjectName("Hint")
        tip.setWordWrap(True)
        tip_layout.addWidget(tip)
        right_box.addWidget(tip_card)
        right_box.addStretch(1)

        body.addLayout(right_box, 2)
        root.addLayout(body, 1)

        footer = QHBoxLayout()
        self.footer_hint = QLabel("")
        self.footer_hint.setObjectName("Hint")
        footer.addWidget(self.footer_hint)
        footer.addStretch(1)
        self.black_btn = QPushButton("纯黑背景")
        self.black_btn.setObjectName("Secondary")
        self.black_btn.setCursor(Qt.PointingHandCursor)
        self.black_btn.setToolTip("一键使用纯黑图片，不需要自己找图")
        self.black_btn.clicked.connect(self.use_black_preset)
        self.preview_btn = QPushButton("预览")
        self.preview_btn.setObjectName("Secondary")
        self.preview_btn.setCursor(Qt.PointingHandCursor)
        self.preview_btn.clicked.connect(self.preview)
        self.pick_btn = QPushButton("选择图片")
        self.pick_btn.setObjectName("Primary")
        self.pick_btn.setCursor(Qt.PointingHandCursor)
        self.pick_btn.clicked.connect(self.choose_image)
        footer.addWidget(self.black_btn)
        footer.addWidget(self.preview_btn)
        footer.addWidget(self.pick_btn)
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
        self.fit_buttons[self.cfg.get("fit", "cover")].setChecked(True)
        self.enable_box.blockSignals(True)
        self.enable_box.setChecked(bool(self.cfg.get("enabled", True)))
        self.enable_box.blockSignals(False)
        self.autostart_box.blockSignals(True)
        self.autostart_box.setChecked(auto_start_enabled())
        self.autostart_box.blockSignals(False)
        self._service_installed = False
        self.refresh_service_status()
        self._refresh_status()
        self._update_footer()

    # ------------------------------ 行为
    def choose_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择屏保图片", str(Path.home()), IMAGE_FILTER
        )
        if path:
            self.set_image(path)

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
        save_config(self.cfg)
        self.drop_area.set_image(path)
        self.overlays.set_image(path, self.cfg["fit"])
        self._refresh_status()
        self._update_footer()
        if self.overlays.visible:
            self.overlays.refresh()

    def set_fit(self, key: str) -> None:
        self.cfg["fit"] = key
        save_config(self.cfg)
        self.fit_buttons[key].setChecked(True)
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
            self.status_pill.set_state("preview", "手动显示中")
        elif self.previewing:
            self.status_pill.set_state("preview", "预览中（点击屏幕退出）")
        elif not self.cfg.get("enabled", True):
            self.status_pill.set_state("paused", "已暂停")
        elif self.watcher.detected and not self.drop_area.has_image():
            self.status_pill.set_state("paused", "检测到屏保，请先选图片")
        elif self.watcher.detected:
            self.status_pill.set_state("active", "已替换隐私屏保")
        else:
            self.status_pill.set_state("idle", "等待隐私屏保…")

    def _update_footer(self) -> None:
        if not self.drop_area.has_image():
            self.footer_hint.setText("还没有选择图片")
        elif not self.cfg.get("enabled", True):
            self.footer_hint.setText("自动替换已暂停，UU 将显示默认屏保")
        else:
            self.footer_hint.setText("正在守护：UU 隐私屏保出现时自动替换")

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
            self.service_label.setText("守护组件：已安装（SYSTEM 权限）")
            self.service_btn.setText("卸载")
        else:
            self.service_label.setText("守护组件：未安装，无法覆盖 UU 自带屏保")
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
        try:
            hwnd = int(self.winId())
            value = ctypes.c_int(1)
            dwmapi = ctypes.windll.dwmapi
            for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE
                if dwmapi.DwmSetWindowAttribute(
                    wt.HWND(hwnd), attr, ctypes.byref(value), ctypes.sizeof(value)
                ) == 0:
                    break
        except Exception:  # noqa: BLE001
            pass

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
* { font-family: "Microsoft YaHei UI", "Microsoft YaHei", sans-serif; }
QWidget { background: transparent; color: #E9ECF2; font-size: 13px; }
QWidget#MainWindow { background: #0E1015; }
QFrame#Card {
    background: #161922;
    border: 1px solid #232837;
    border-radius: 16px;
}
QLabel#Title { font-size: 20px; font-weight: 700; color: #FFFFFF; }
QLabel#Subtitle { font-size: 12px; color: #8C94A6; }
QLabel#CardTitle { font-size: 13px; font-weight: 700; color: #D8DDEA; }
QLabel#Hint { font-size: 11px; color: #7A8296; line-height: 1.6em; }
QFrame#DropArea { border-radius: 14px; }
QLabel#StatusPill {
    font-size: 11px;
    padding: 5px 12px;
    border-radius: 11px;
    background: #1D2130;
    color: #98A1B4;
}
QLabel#StatusPill[state="active"] { background: rgba(76, 217, 100, 0.12); color: #4CD964; }
QLabel#StatusPill[state="preview"] { background: rgba(255, 107, 157, 0.14); color: #FF7EA8; }
QLabel#StatusPill[state="paused"] { background: rgba(255, 159, 67, 0.12); color: #FFA94D; }
QPushButton#Primary {
    background: #FF6B9D; color: #FFFFFF; border: none; border-radius: 10px;
    padding: 9px 22px; font-weight: 700; font-size: 13px;
}
QPushButton#Primary:hover { background: #FF85AF; }
QPushButton#Primary:pressed { background: #E85B8D; }
QPushButton#Secondary {
    background: #1D2130; color: #E9ECF2; border: 1px solid #2C3245;
    border-radius: 10px; padding: 9px 18px; font-size: 13px;
}
QPushButton#Secondary:hover { background: #242A3B; border-color: #3A4257; }
QPushButton#Seg {
    background: #1D2130; color: #98A1B4; border: 1px solid #2A3042;
    border-radius: 9px; padding: 7px 0; font-size: 12px;
}
QPushButton#Seg:hover { color: #D8DDEA; }
QPushButton#Seg:checked {
    background: rgba(255, 107, 157, 0.16); color: #FF7EA8;
    border: 1px solid rgba(255, 107, 157, 0.55); font-weight: 700;
}
QPushButton#Mini {
    background: #232837; color: #E9ECF2; border: 1px solid #2C3245;
    border-radius: 8px; padding: 4px 12px; font-size: 11px;
}
QPushButton#Mini:hover { background: #2C3245; border-color: #3A4257; }
QMenu {
    background: #1A1E29; border: 1px solid #2A3042; border-radius: 10px; padding: 6px;
}
QMenu::item { padding: 7px 22px; border-radius: 6px; color: #D8DDEA; }
QMenu::item:selected { background: #262C3D; }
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
