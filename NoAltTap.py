import os
import sys
import json
import base64
import struct
import ctypes
import subprocess
import threading
import time
import socket
import urllib.request
import urllib.error
import hashlib
import re
import queue
import itertools
from urllib.parse import urlparse
from ctypes import wintypes
from pathlib import Path

def setup_widevine_drm():
    if sys.platform != "win32":
        return
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data" / "WidevineCdm",
        Path("C:/Program Files/Google/Chrome/Application"),
        Path("C:/Program Files (x86)/Google/Chrome/Application"),
        Path("C:/Program Files (x86)/Microsoft/Edge/Application"),
        Path("C:/Program Files/Microsoft/Edge/Application"),
    ]
    found_dlls = []
    for base in candidates:
        try:
            if base.is_dir():
                found_dlls.extend(base.rglob("widevinecdm.dll"))
        except OSError:
            # DRM is optional. An unreadable Chrome/Edge folder must not
            # prevent the overlay itself from starting.
            continue
    if found_dlls:
        latest_dll = sorted(found_dlls, key=lambda p: str(p), reverse=True)[0]
        flag = f'--widevine-path="{latest_dll}"'
        existing = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
        if "--widevine-path" not in existing:
            os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = f"{existing} {flag}".strip()

setup_widevine_drm()

from PySide6.QtCore import Qt, QTimer, QUrl, QAbstractNativeEventFilter, QSize, QByteArray, QObject, Signal, Slot
from PySide6.QtGui import QKeySequence, QShortcut, QPixmap, QPainter, QPainterPath, QIcon, QDesktopServices
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QSlider, QSystemTrayIcon, QMenu, QFrame, QDialog,
    QListWidget, QListWidgetItem
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage

APP_NAME = "NoAltTap"
APP_VERSION = "1.2.5"
# Set to the public GitHub repository that hosts NoAltTap releases.
UPDATE_REPO = "1220yoochan-collab/NoAltTap"
CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PLAY_PAUSE = 0xB3
KEYEVENTF_KEYUP = 0x0002


def open_in_chrome(url: str) -> bool:
    candidates = [
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
    ]
    chrome = next((path for path in candidates if path.is_file()), None)
    if chrome:
        try:
            subprocess.Popen([str(chrome), "--new-tab", url], close_fds=True)
            return True
        except OSError:
            pass
    return QDesktopServices.openUrl(QUrl(url))

SERVICES = {
    "ytmusic": {
        "name": "YouTube Music",
        "url": "https://music.youtube.com/",
        "library_url": "https://music.youtube.com/library/playlists",
        "color": "#ff0033"
    },
    "youtube": {
        "name": "YouTube",
        "url": "https://www.youtube.com/",
        "library_url": "https://www.youtube.com/feed/playlists",
        "color": "#cc0000"
    },
    "apple": {
        "name": "Apple Music",
        "url": "https://music.apple.com/",
        "library_url": "https://music.apple.com/library/all-playlists",
        "color": "#fa243c"
    },
    "spotify": {
        "name": "Spotify",
        "url": "https://open.spotify.com/",
        "library_url": "https://open.spotify.com/collection/playlists",
        "color": "#1db954"
    },
}

CONFIG_DIR = Path.home() / "AppData" / "Local" / APP_NAME
CONFIG_FILE = CONFIG_DIR / "config.json"

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_NOREPEAT = 0x4000
VK_N = 0x4E
HOTKEY_ID_ALT_N = 1001


class _UpdateSignals(QObject):
    message = Signal(str)


class ReleaseUpdater:
    """Downloads verified GitHub release updates and applies them after exit."""
    def __init__(self, repo, current_version, signals):
        self.repo = repo
        self.current_version = current_version
        self.signals = signals
        self._checking = False
        self._lock = threading.Lock()

    @staticmethod
    def _version_key(value):
        numbers = re.findall(r"\d+", str(value))
        return tuple(int(n) for n in numbers[:4]) if numbers else (0,)

    @staticmethod
    def _read_url(url, limit=None):
        request = urllib.request.Request(url, headers={
            "User-Agent": "NoAltTap-Updater", "Accept": "application/vnd.github+json"
        })
        with urllib.request.urlopen(request, timeout=20) as response:
            if limit is not None:
                return response.read(limit + 1)
            return response.read()

    def check(self):
        if self.repo.startswith("OWNER/") or not getattr(sys, "frozen", False):
            return
        with self._lock:
            if self._checking:
                return
            self._checking = True
        threading.Thread(target=self._check_worker, daemon=True).start()

    def _check_worker(self):
        try:
            api = f"https://api.github.com/repos/{self.repo}/releases/latest"
            release = json.loads(self._read_url(api, 1_000_000).decode("utf-8"))
            remote_version = str(release.get("tag_name", "")).lstrip("vV")
            if self._version_key(remote_version) <= self._version_key(self.current_version):
                return
            assets = {a.get("name"): a.get("browser_download_url") for a in release.get("assets", [])}
            exe_url = assets.get("NoAltTap.exe")
            hash_url = assets.get("NoAltTap.exe.sha256")
            if not exe_url or not hash_url:
                return
            expected = self._read_url(hash_url, 512).decode("ascii").strip().split()[0].lower()
            if not re.fullmatch(r"[0-9a-f]{64}", expected):
                return

            folder = CONFIG_DIR / "updates"
            folder.mkdir(parents=True, exist_ok=True)
            staged = folder / "NoAltTap.update.exe"
            digest = hashlib.sha256()
            request = urllib.request.Request(exe_url, headers={"User-Agent": "NoAltTap-Updater"})
            with urllib.request.urlopen(request, timeout=60) as response, staged.open("wb") as output:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
                    output.write(chunk)
            if digest.hexdigest().lower() != expected:
                staged.unlink(missing_ok=True)
                return

            current = Path(sys.executable).resolve()
            if not current.is_file():
                staged.unlink(missing_ok=True)
                return
            helper = folder / "apply_update.ps1"
            current_ps = str(current).replace("'", "''")
            staged_ps = str(staged).replace("'", "''")
            backup_ps = str(current.with_name(current.name + ".old")).replace("'", "''")
            helper.write_text(
                "param([int]$ParentPid)\n"
                "$ErrorActionPreference = 'Stop'\n"
                "try { Wait-Process -Id $ParentPid -ErrorAction SilentlyContinue } catch {}\n"
                "Start-Sleep -Milliseconds 800\n"
                f"$current = '{current_ps}'\n$staged = '{staged_ps}'\n$backup = '{backup_ps}'\n"
                "try {\n"
                "  if (Test-Path -LiteralPath $backup) { Remove-Item -LiteralPath $backup -Force }\n"
                "  Move-Item -LiteralPath $current -Destination $backup -Force\n"
                "  Move-Item -LiteralPath $staged -Destination $current -Force\n"
                "  Remove-Item -LiteralPath $backup -Force\n"
                "} catch {\n"
                "  if (!(Test-Path -LiteralPath $current) -and (Test-Path -LiteralPath $backup)) { Move-Item -LiteralPath $backup -Destination $current -Force }\n"
                "}\n",
                encoding="utf-8"
            )
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                ["powershell.exe", "-NoLogo", "-NoProfile", "-WindowStyle", "Hidden",
                 "-ExecutionPolicy", "Bypass", "-File", str(helper), str(os.getpid())],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=creation_flags, close_fds=True
            )
            self.signals.message.emit(f"버전 {remote_version} 업데이트를 받았습니다. 앱을 종료하면 자동 적용됩니다.")
        except Exception:
            # Network and release availability are optional; never interrupt playback.
            pass
        finally:
            with self._lock:
                self._checking = False

SVG_ICONS = {
    "playlist": '<svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="15" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/><polygon points="19 15 23 18 19 21" fill="{color}" stroke="none"/></svg>',
    "refresh": '<svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg>',
    "open_ext": '<svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>',
    "close": '<svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
    "prev": '<svg viewBox="0 0 24 24" fill="{color}"><rect x="4" y="5" width="2.5" height="14" rx="1"/><polygon points="20 5 8 12 20 19"/></svg>',
    "next": '<svg viewBox="0 0 24 24" fill="{color}"><rect x="17.5" y="5" width="2.5" height="14" rx="1"/><polygon points="4 5 16 12 4 19"/></svg>',
    "play": '<svg viewBox="0 0 24 24" fill="{color}"><polygon points="7 4 20 12 7 20"/></svg>',
    "pause": '<svg viewBox="0 0 24 24" fill="{color}"><rect x="6" y="4" width="4" height="16" rx="1.2"/><rect x="14" y="4" width="4" height="16" rx="1.2"/></svg>',
    "vol_on": '<svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" fill="{color}" stroke="none"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>',
    "vol_mute": '<svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" fill="{color}" stroke="none"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>',
    "music_note": '<svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>'
}

def make_svg_pixmap(name: str, size: int, color: str = "#ffffff") -> QPixmap:
    svg_str = SVG_ICONS[name].format(color=color)
    renderer = QSvgRenderer(QByteArray(svg_str.encode("utf-8")))
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()
    return pix

def make_svg_icon(name: str, size: int, color: str = "#ffffff") -> QIcon:
    return QIcon(make_svg_pixmap(name, size, color))

def load_config() -> dict:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}

def save_config(data: dict):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

def acquire_single_instance():
    """Prevent multiple overlays from stacking and competing for Chrome."""
    if sys.platform != "win32":
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, "Local\\NoAltTap_SingleInstance")
    if not handle:
        return None
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        hwnd = user32.FindWindowW(None, APP_NAME)
        if hwnd:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
            user32.SetForegroundWindow(hwnd)
        kernel32.CloseHandle(handle)
        raise SystemExit(0)
    return kernel32, handle

def make_rounded_pixmap(pix: QPixmap, size: int, radius: int) -> QPixmap:
    scaled = pix.scaled(
        size, size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation
    )
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(0, 0, size, size, radius, radius)
    painter.setClipPath(path)
    x = (size - scaled.width()) // 2
    y = (size - scaled.height()) // 2
    painter.drawPixmap(x, y, scaled)
    painter.end()
    return out

class ServiceSelectDialog(QDialog):
    def __init__(self, current_key: str = "ytmusic", parent=None):
        super().__init__(parent)
        self.selected_key = current_key
        self.setWindowTitle(f"{APP_NAME} - 서비스 선택")
        self.setFixedSize(340, 315)
        self.setStyleSheet("""
            QDialog { background: #1e2024; color: #f5f5f7; }
            QLabel { color: #f5f5f7; }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        header = QLabel("사용할 서비스를 선택하세요")
        header.setStyleSheet("font-size: 14px; font-weight: 700;")
        sub = QLabel("나중에 오버레이 우클릭 또는 트레이에서 언제든 변경할 수 있습니다.")
        sub.setStyleSheet("font-size: 11px; color: #9ca3af;")
        sub.setWordWrap(True)
        layout.addWidget(header)
        layout.addWidget(sub)
        layout.addSpacing(4)

        for key, info in SERVICES.items():
            btn = QPushButton(f"●  {info['name']}")
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: #282b30;
                    color: #f5f5f7;
                    border-left: 4px solid {info['color']};
                    border-radius: 8px;
                    padding: 11px 14px;
                    font-size: 13px;
                    font-weight: bold;
                    text-align: left;
                }}
                QPushButton:hover {{ background: #34383f; }}
            """)
            btn.clicked.connect(lambda checked=False, k=key: self.choose(k))
            layout.addWidget(btn)

    def choose(self, key: str):
        self.selected_key = key
        self.accept()

class GlobalHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, hotkey_id: int, callback):
        super().__init__()
        self.hotkey_id = hotkey_id
        self.callback = callback

    def nativeEventFilter(self, eventType, message):
        if eventType == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == self.hotkey_id:
                self.callback()
                return True, 0
        return False, 0

class MusicBrowser(QMainWindow):
    def __init__(self, service_key: str):
        super().__init__()
        self.service_key = service_key
        self.external_service = False
        self.chrome = ChromeMusicBridge(CONFIG_DIR / "ChromeProfile_Stable")
        self.resize(1120, 760)

        data_dir = CONFIG_DIR / "profile"
        data_dir.mkdir(parents=True, exist_ok=True)

        self.profile = QWebEngineProfile(f"{APP_NAME}Profile", self)
        self.profile.setHttpUserAgent(CHROME_UA)
        self.profile.setPersistentStoragePath(str(data_dir))
        self.profile.setCachePath(str(data_dir / "cache"))
        self.profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies
        )

        self.web = QWebEngineView(self)
        page = QWebEnginePage(self.profile, self.web)
        self.web.setPage(page)
        self.setCentralWidget(self.web)
        self.set_service(service_key)

    def set_service(self, service_key: str):
        self.service_key = service_key
        info = SERVICES.get(service_key, SERVICES["ytmusic"])
        self.external_service = True
        self.setWindowTitle(f"{APP_NAME} - {info['name']} 브라우저")
        if self.external_service:
            self.web.setUrl(QUrl("about:blank"))
            self.hide()
            self.statusBar().showMessage(f"{info['name']}은(는) 전용 Chrome 창에서 열리며, 로그인 후 오버레이와 연동됩니다.")
        else:
            self.web.setUrl(QUrl(info["url"]))
            self.statusBar().showMessage(
                f"[{info['name']}] 창을 닫아도 트레이와 오버레이로 계속 재생됩니다. (Alt+N: 1회 재생/정지, 2회 다음, 3회 이전)"
            )

    def open_service_window(self):
        info = SERVICES.get(self.service_key, SERVICES["ytmusic"])
        if self.external_service:
            self.chrome.open(info["url"])
            return
        self.show()
        self.raise_()
        self.activateWindow()

    def open_login(self):
        login_urls = {
            "ytmusic": "https://accounts.google.com/ServiceLogin?continue=https%3A%2F%2Fmusic.youtube.com%2F",
            "youtube": "https://accounts.google.com/ServiceLogin?continue=https%3A%2F%2Fwww.youtube.com%2F",
            "spotify": "https://accounts.spotify.com/login",
            "apple": "https://music.apple.com/login",
        }
        info = SERVICES.get(self.service_key, SERVICES["ytmusic"])
        self.chrome.open(login_urls.get(self.service_key, info["url"]), service_url=info["url"])

    def open_library_playlists(self):
        info = SERVICES.get(self.service_key, SERVICES["ytmusic"])
        if self.external_service:
            self.chrome.navigate(info["library_url"])
            return
        self.web.setUrl(QUrl(info["library_url"]))

    def run_javascript(self, script, callback=None, metadata=False):
        if self.external_service:
            self.chrome.evaluate(script, callback, metadata=metadata)
        else:
            self.web.page().runJavaScript(script, callback)

    def navigate(self, url):
        if self.external_service:
            self.chrome.navigate(url)
        else:
            self.web.setUrl(QUrl(url))

    def closeEvent(self, event):
        event.ignore()
        self.hide()


class _BridgeSignals(QObject):
    result = Signal(object, object)
    error = Signal(str)
    recovered = Signal()
    connection = Signal(bool, str)

    @Slot(object, object)
    def dispatch(self, callback, value):
        callback(value)


class _CDPWebSocket:
    """Small standard-library WebSocket client for Chrome DevTools Protocol."""
    def __init__(self, url, timeout=2.0, origin="http://127.0.0.1"):
        parsed = urlparse(url)
        if parsed.scheme != "ws" or not parsed.hostname or not parsed.port:
            raise ValueError("Chrome returned an invalid DevTools WebSocket URL")
        self.sock = socket.create_connection((parsed.hostname, parsed.port), timeout=timeout)
        self.sock.settimeout(timeout)
        self.buffer = bytearray()
        self.closed = False
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        host = f"{parsed.hostname}:{parsed.port}"
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\n"
            f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\nOrigin: {origin}\r\n\r\n"
        ).encode("ascii")
        self.sock.sendall(request)
        response = bytearray()
        while b"\r\n\r\n" not in response:
            chunk = self.sock.recv(4096)
            if not chunk:
                self.close()
                raise ConnectionError("Chrome closed the DevTools handshake")
            response.extend(chunk)
            if len(response) > 65536:
                self.close()
                raise ConnectionError("Chrome returned an oversized DevTools handshake")
        header, _, leftover = response.partition(b"\r\n\r\n")
        self.buffer.extend(leftover)
        lines = header.decode("latin-1").split("\r\n")
        if not lines or " 101 " not in f" {lines[0]} ":
            self.close()
            raise ConnectionError(f"Chrome rejected the DevTools WebSocket: {lines[0] if lines else 'no response'}")
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                headers[name.strip().lower()] = value.strip()
        expected = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()).decode("ascii")
        if headers.get("sec-websocket-accept") != expected:
            self.close()
            raise ConnectionError("Chrome returned an invalid DevTools WebSocket handshake")

    def _read_exact(self, count):
        while len(self.buffer) < count:
            chunk = self.sock.recv(max(4096, count - len(self.buffer)))
            if not chunk:
                raise ConnectionError("Chrome closed the DevTools WebSocket")
            self.buffer.extend(chunk)
        result = bytes(self.buffer[:count])
        del self.buffer[:count]
        return result

    def _send_frame(self, opcode, payload):
        payload = bytes(payload)
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | opcode])
        if length < 126:
            header.append(0x80 | length)
        elif length <= 0xFFFF:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(byte ^ mask[i & 3] for i, byte in enumerate(payload))
        self.sock.sendall(header + masked)

    def send(self, message):
        if self.closed:
            raise ConnectionError("DevTools WebSocket is closed")
        self._send_frame(0x1, message.encode("utf-8"))

    def recv(self):
        fragments = bytearray()
        message_opcode = None
        while True:
            first, second = self._read_exact(2)
            final = bool(first & 0x80)
            opcode = first & 0x0F
            masked = bool(second & 0x80)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            if length > 16 * 1024 * 1024:
                raise ConnectionError("Chrome DevTools message is too large")
            mask = self._read_exact(4) if masked else None
            payload = self._read_exact(length)
            if mask:
                payload = bytes(byte ^ mask[i & 3] for i, byte in enumerate(payload))
            if opcode == 0x8:
                self.close()
                raise ConnectionError("Chrome closed the DevTools WebSocket")
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x2):
                message_opcode = opcode
                fragments.extend(payload)
            elif opcode == 0x0:
                fragments.extend(payload)
            else:
                continue
            if final and message_opcode is not None:
                if message_opcode != 0x1:
                    continue
                return fragments.decode("utf-8")

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self.sock.close()
            except OSError:
                pass


class ChromeMusicBridge:
    """Connects to the dedicated Chrome profile using one serialized CDP worker."""
    def __init__(self, profile_dir):
        self.primary_profile_dir = Path(profile_dir)
        self.profile_dir = self.primary_profile_dir
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.chrome_process = None
        self.debug_port = None
        self.active_host = None
        self._lock = threading.Lock()
        self._queue = queue.PriorityQueue()
        self._sequence = itertools.count()
        self._worker_active = False
        self._metadata_queued = False
        self._started_at = 0.0
        self._profile_fallback_used = False
        self.signals = _BridgeSignals()
        self.signals.result.connect(self.signals.dispatch)
        self._targets = []
        self._active_target = None
        self._last_error = None
        self._consecutive_failures = 0
        self._connected = None

    def _chrome_path(self):
        candidates = [
            Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
        ]
        return next((p for p in candidates if p.is_file()), None)

    def open(self, url, service_url=None):
        self.active_host = urlparse(service_url or url).hostname
        chrome = self._chrome_path()
        if not chrome:
            QDesktopServices.openUrl(QUrl(url))
            self.signals.connection.emit(False, "Chrome을 찾을 수 없습니다")
            return
        if self._debug_alive():
            subprocess.Popen([str(chrome), "--user-data-dir=" + str(self.profile_dir), "--new-tab", url], close_fds=True)
        elif self.chrome_process and self.chrome_process.poll() is None:
            # Chrome is still starting. Do not launch another process against the same profile.
            return
        else:
            lock_file = self.profile_dir / "SingletonLock"
            if lock_file.exists() and not self._profile_fallback_used:
                # A legacy/non-debug Chrome may hold this profile. Isolate the controlled
                # session instead of silently forwarding the URL to an uncontrollable process.
                self.profile_dir = self.primary_profile_dir.with_name("ChromeProfile_CDP")
                self.profile_dir.mkdir(parents=True, exist_ok=True)
                self._profile_fallback_used = True
                if self._debug_alive():
                    subprocess.Popen([str(chrome), "--user-data-dir=" + str(self.profile_dir), "--new-tab", url], close_fds=True)
                    return
            # Keep the initial state distinct from a confirmed failure so the
            # status can change from "connecting" to a red disconnected state.
            self._connected = None
            self.signals.connection.emit(False, "Chrome 연결 중")
            port_file = self.profile_dir / "DevToolsActivePort"
            try:
                port_file.unlink()
            except FileNotFoundError:
                pass
            args = [str(chrome), "--remote-debugging-address=127.0.0.1",
                    "--remote-debugging-port=0", "--remote-allow-origins=http://127.0.0.1",
                    f"--user-data-dir={self.profile_dir}", "--no-first-run", "--new-window", url]
            self._started_at = time.monotonic()
            self.chrome_process = subprocess.Popen(args, close_fds=True)

    def _port(self):
        try:
            return int((self.profile_dir / "DevToolsActivePort").read_text(encoding="utf-8").splitlines()[0])
        except (OSError, ValueError, IndexError):
            return self.debug_port

    def _debug_alive(self):
        port = self._port()
        if not port:
            return False
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=0.5) as response:
                return response.status == 200
        except Exception:
            return False

    def _json(self, path):
        port = self._port()
        if not port:
            return None
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=1.5) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception:
            return None

    def _target(self):
        targets = self._json("/json/list") or []
        pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
        if self.active_host:
            expected = self.active_host.lower().removeprefix("www.")
            for target in reversed(pages):
                actual = (urlparse(target.get("url", "")).hostname or "").lower().removeprefix("www.")
                if actual == expected:
                    self._active_target = target
                    return target
            return None
        if pages:
            self._active_target = pages[-1]
            return pages[-1]
        return None

    def _send(self, method, params=None, target=None):
        target = target or self._target()
        if not target:
            return None
        ws = _CDPWebSocket(target["webSocketDebuggerUrl"], timeout=2.0,
                           origin="http://127.0.0.1")
        try:
            ws.send(json.dumps({"id": 1, "method": method, "params": params or {}}))
            deadline = time.time() + 2.0
            while time.time() < deadline:
                result = json.loads(ws.recv())
                if result.get("id") == 1:
                    return result
            return None
        finally:
            ws.close()

    def _report_error(self, message):
        if self.chrome_process and self.chrome_process.poll() is None and time.monotonic() - self._started_at < 15:
            return
        self._consecutive_failures += 1
        # Metadata is polled frequently. Ignore short Chrome/CDP hiccups and
        # show a persistent warning only when the bridge is consistently down.
        if self._consecutive_failures >= 4 and message != self._last_error:
            self._last_error = message
            self.signals.error.emit(message)
            if self._connected is not False:
                self._connected = False
                self.signals.connection.emit(False, "Chrome 연결 안 됨")

    def _report_success(self):
        self._consecutive_failures = 0
        if self._last_error is not None:
            self._last_error = None
            self.signals.recovered.emit()
        if self._connected is not True:
            self._connected = True
            self.signals.connection.emit(True, "Chrome 연결됨")

    def evaluate(self, script, callback=None, metadata=False):
        if callback is None:
            callback = lambda result: None
        with self._lock:
            if metadata and self._metadata_queued:
                return
            if metadata:
                self._metadata_queued = True
            self._queue.put((1 if metadata else 0, next(self._sequence), script, callback, metadata))
            if self._worker_active:
                return
            self._worker_active = True
        threading.Thread(target=self._worker_loop, daemon=True, name="NoAltTap-CDP").start()

    def _worker_loop(self):
        while True:
            try:
                _, _, script, callback, metadata = self._queue.get_nowait()
            except queue.Empty:
                with self._lock:
                    if self._queue.empty():
                        self._worker_active = False
                        return
                continue
            value = None
            try:
                target = self._target()
                if not target:
                    self._report_error("전용 Chrome에서 선택한 음악 서비스 탭을 찾지 못했습니다. 브라우저 열기를 눌러주세요.")
                else:
                    response = self._send("Runtime.evaluate", {
                        "expression": script, "returnByValue": True, "awaitPromise": True,
                        "userGesture": True
                    }, target)
                    if not response or response.get("error") or response.get("result", {}).get("exceptionDetails"):
                        self._report_error("Chrome에서 제어 응답을 받지 못했습니다. 브라우저를 다시 열어주세요.")
                    else:
                        self._report_success()
                        value = (response or {}).get("result", {}).get("result", {}).get("value")
            except Exception as exc:
                detail = f"{type(exc).__name__}: {str(exc)[:100]}".strip()
                self._report_error(f"Chrome 연결 오류: {detail}")
            finally:
                self.signals.result.emit(callback, value)
                self._queue.task_done()
                if metadata:
                    with self._lock:
                        self._metadata_queued = False

    def navigate(self, url):
        self.active_host = urlparse(url).hostname
        def worker():
            try:
                target = self._target()
                if target:
                    self._send("Page.navigate", {"url": url}, target)
                else:
                    self.open(url)
            except Exception:
                self._report_error("Chrome에서 페이지를 열지 못했습니다.")
        threading.Thread(target=worker, daemon=True).start()

    def __del__(self):
        try:
            self.signals.result.disconnect()
        except Exception:
            pass


class Overlay(QWidget):
    def __init__(self, browser: MusicBrowser, on_request_change_service):
        super().__init__()
        self.browser = browser
        self.on_request_change_service = on_request_change_service
        self.setWindowTitle(APP_NAME)
        self.setWindowFlags(
            Qt.WindowType.Window |
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self.base_height = 126
        self.expanded_height = 322
        self.base_width = 1000
        self._ui_scale = 1.0
        try:
            self._ui_scale = min(1.4, max(0.85, float(load_config().get("ui_scale", 1.0))))
        except (TypeError, ValueError):
            self._ui_scale = 1.0
        self._drawer_open = False
        self.resize(self.base_width, self.base_height)

        self._drag_pos = None
        self._duration = 0.0
        self._seeking = False
        self._last_img_url = ""
        self._last_track_key = ""
        self._art_source = None
        self._click_through = False
        self._is_paused = True

        self._tap_count = 0
        self._tap_timer = QTimer(self)
        self._tap_timer.setSingleShot(True)
        self._tap_timer.setInterval(800)
        self._tap_timer.timeout.connect(self._execute_tap_action)

        self.network = QNetworkAccessManager(self)

        self.icon_play = make_svg_icon("play", 16, "#18191c")
        self.icon_pause = make_svg_icon("pause", 16, "#18191c")
        self.pix_vol_on = make_svg_pixmap("vol_on", 15, "#d1d5db")
        self.pix_vol_mute = make_svg_pixmap("vol_mute", 15, "#9ca3af")
        self.pix_default_art = make_svg_pixmap("music_note", 30, "#9ca3af")

        self.setStyleSheet("""
            QWidget#panel {
                background: #191a1d;
                border: 1px solid #34363b;
                border-radius: 12px;
                color: #f5f5f7;
            }
            QLabel { color: #f5f5f7; background: transparent; font-family: 'Segoe UI', sans-serif; }
            QPushButton#topBtn {
                background: #292b30;
                border: 1px solid #42454b;
                border-radius: 5px;
                color: #e5e7eb;
                padding: 2px 6px;
            }
            QPushButton#topBtn:hover {
                background: #3b3d43;
            }
            QPushButton#topBtn[active="true"] {
                background: rgba(255, 255, 255, 38);
            }
            QPushButton#ctrlBtn {
                background: #292b30;
                border: 1px solid #42454b;
                border-radius: 16px;
            }
            QPushButton#ctrlBtn:hover {
                background: #41434a;
            }
            QPushButton#mainPlay {
                background: #e5e7eb;
                color: #111318;
                border: 1px solid #e5e7eb;
                border-radius: 18px;
            }
            QPushButton#mainPlay:hover { background: #ffffff; }
            QPushButton#svcBtn {
                background: transparent;
                color: #c3c6cc;
                border: 1px solid #34363b;
                border-radius: 5px;
                padding: 3px 6px;
                font-family: 'Segoe UI', sans-serif;
                font-size: 10px;
                font-weight: 700;
            }
            QPushButton#svcBtn[active="true"] {
                background: #393b40;
                color: #ffffff;
                border-color: #666970;
            }
            QPushButton#subBtn {
                background: #292b30;
                color: #d1d5db;
                border: 1px solid #42454b;
                border-radius: 5px;
                padding: 4px 8px;
                font-size: 11px;
            }
            QPushButton#subBtn:hover {
                background: #41434a;
                color: #ffffff;
            }
            QListWidget#playlistList {
                background: #202125;
                border: 1px solid #42454b;
                border-radius: 5px;
                color: #e5e7eb;
                font-size: 12px;
                padding: 4px;
                outline: none;
            }
            QListWidget#playlistList::item {
                padding: 7px 10px;
                border-radius: 0px;
            }
            QListWidget#playlistList::item:hover {
                background: #34363b;
            }
            QListWidget#playlistList::item:selected {
                background: #50535a;
                color: #ffffff;
            }
            QSlider::groove:horizontal {
                height: 4px;
                background: #34363b;
                border-radius: 2px;
            }
            QSlider::sub-page:horizontal {
                background: #d5d7dc;
                border-radius: 2px;
            }
            QSlider::handle:horizontal {
                width: 11px;
                height: 11px;
                margin: -4px 0;
                border-radius: 5px;
                background: #f3f4f6;
            }
        """)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel = QFrame()
        panel.setObjectName("panel")
        outer.addWidget(panel)

        layout = QVBoxLayout(panel)
        self._panel_layout = layout
        layout.setContentsMargins(12, 9, 12, 8)
        layout.setSpacing(3)

        self.title = QLabel("브라우저 음악")
        self.title.setStyleSheet("font-size: 15px; font-weight: 700; color: #ffffff;")
        self.artist = QLabel("브라우저 또는 음악 앱에서 재생하세요")
        self.artist.setStyleSheet("font-size: 12px; color: #c5cad5;")
        self.hint = QLabel("Alt+N: 재생/정지 · 0.8초 안에 두 번: 다음 · 세 번: 이전")
        self.hint.setStyleSheet("font-size: 10px; color: #8e949e; margin-top: 1px;")
        self.browser.chrome.signals.error.connect(self.show_bridge_error)
        self.browser.chrome.signals.recovered.connect(self.clear_bridge_error)
        self.browser.chrome.signals.connection.connect(self.set_connection_status)
        self._default_hint = "Alt+N: 재생/정지 · 0.8초 안에 두 번: 다음 · 세 번: 이전"
        self._hint_timer = QTimer(self)
        self._hint_timer.setSingleShot(True)
        self._hint_timer.timeout.connect(self.restore_hint)

        self.pl_btn = QPushButton()
        self.pl_btn.setObjectName("topBtn")
        self.pl_btn.setFixedSize(26, 26)
        self.pl_btn.setIcon(make_svg_icon("playlist", 15, "#b0b5bd"))
        self.pl_btn.setIconSize(QSize(15, 15))
        self.pl_btn.setToolTip("내 플레이리스트 목록 열기/닫기")
        self.pl_btn.clicked.connect(self.toggle_playlist_drawer)

        self.login_status = QLabel("■ 로그인 확인 불가")
        self.login_status.setStyleSheet("color: #f17c84; font-size: 10px; font-weight: 700;")
        self.login_btn = QPushButton("로그인")
        self.login_btn.setObjectName("topBtn")
        self.login_btn.setFixedHeight(26)
        self.login_btn.setToolTip("전용 Chrome에서 현재 음악 서비스에 로그인")
        self.login_btn.clicked.connect(self.open_login)

        self.open_btn = QPushButton()
        self.open_btn.setObjectName("topBtn")
        self.open_btn.setFixedSize(26, 26)
        self.open_btn.setIcon(make_svg_icon("open_ext", 14, "#b0b5bd"))
        self.open_btn.setIconSize(QSize(14, 14))
        self.open_btn.setToolTip("브라우저 창 열기")
        self.open_btn.clicked.connect(self.show_browser)

        self.close_btn = QPushButton()
        self.close_btn.setObjectName("topBtn")
        self.close_btn.setFixedSize(26, 26)
        self.close_btn.setIcon(make_svg_icon("close", 14, "#b0b5bd"))
        self.close_btn.setIconSize(QSize(14, 14))
        self.close_btn.setToolTip("오버레이 숨기기")
        self.close_btn.clicked.connect(self.hide)

        service_row = QHBoxLayout()
        service_row.setSpacing(5)
        self.service_buttons = {}
        service_labels = {
            "ytmusic": "YT MUSIC",
            "youtube": "YOUTUBE",
            "spotify": "SPOTIFY",
            "apple": "APPLE MUSIC",
        }
        for key, label in service_labels.items():
            button = QPushButton(label)
            button.setObjectName("svcBtn")
            button.setCheckable(True)
            button.setFixedHeight(29)
            button.setFixedWidth(92)
            button.clicked.connect(lambda checked=False, value=key: self.on_request_change_service(value))
            self.service_buttons[key] = button
            service_row.addWidget(button)
        self.connection_status = QLabel("■ Chrome 연결 안 됨")
        self.connection_status.setStyleSheet("color: #f17c84; font-size: 10px; font-weight: 700;")
        service_row.addStretch()
        service_row.addWidget(self.connection_status)
        service_row.addWidget(self.login_status)
        service_row.addWidget(self.login_btn)
        service_row.addWidget(self.pl_btn)
        service_row.addWidget(self.open_btn)
        service_row.addWidget(self.close_btn)
        layout.addLayout(service_row)

        player_row = QHBoxLayout()
        player_row.setSpacing(10)
        controls = QHBoxLayout()
        controls.setSpacing(7)
        self.prev_btn = QPushButton()
        self.prev_btn.setObjectName("ctrlBtn")
        self.prev_btn.setFixedSize(32, 32)
        self.prev_btn.setIcon(make_svg_icon("prev", 15, "#e5e7eb"))
        self.prev_btn.setIconSize(QSize(15, 15))
        self.prev_btn.clicked.connect(self.prev_track)

        self.play_btn = QPushButton()
        self.play_btn.setObjectName("mainPlay")
        self.play_btn.setFixedSize(42, 34)
        self.play_btn.setIcon(self.icon_play)
        self.play_btn.setIconSize(QSize(17, 17))
        self.play_btn.clicked.connect(self.toggle_play)

        self.next_btn = QPushButton()
        self.next_btn.setObjectName("ctrlBtn")
        self.next_btn.setFixedSize(32, 32)
        self.next_btn.setIcon(make_svg_icon("next", 15, "#e5e7eb"))
        self.next_btn.setIconSize(QSize(15, 15))
        self.next_btn.clicked.connect(self.next_track)
        controls.addWidget(self.prev_btn)
        controls.addWidget(self.play_btn)
        controls.addWidget(self.next_btn)
        player_row.addLayout(controls)

        time_info = QHBoxLayout()
        time_info.setSpacing(2)
        self.elapsed = QLabel("0:00")
        self.elapsed.setStyleSheet("font-size: 11px; color: #e5e7eb;")
        self.total = QLabel("/ 0:00")
        self.total.setStyleSheet("font-size: 10px; color: #9ca3af;")
        time_info.addWidget(self.elapsed)
        time_info.addWidget(self.total)
        player_row.addLayout(time_info)

        self.art = QLabel()
        self.art.setFixedSize(52, 52)
        self.art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.art.setStyleSheet("background: #282a2e; border: 1px solid #45474d; border-radius: 5px;")
        self.art.setPixmap(make_svg_pixmap("music_note", 26, "#bdb3ff"))
        player_row.addWidget(self.art)

        info = QVBoxLayout()
        info.setSpacing(2)
        info.addWidget(self.title)
        info.addWidget(self.artist)
        info.addWidget(self.hint)
        player_row.addLayout(info, 1)

        self.progress = QSlider(Qt.Orientation.Horizontal)
        self.progress.setRange(0, 1000)
        self.progress.setFixedHeight(14)
        self.progress.setToolTip("재생 위치")
        self.progress.sliderPressed.connect(self.start_seek)
        self.progress.sliderReleased.connect(self.finish_seek)

        vol_box = QHBoxLayout()
        vol_box.setSpacing(5)
        self.vol_icon = QLabel()
        self.vol_icon.setFixedSize(16, 16)
        self.vol_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.vol_icon.setPixmap(self.pix_vol_on)
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(80)
        self.volume_slider.setFixedWidth(94)
        self.volume_slider.setToolTip("음량 조절")
        self.volume_slider.valueChanged.connect(self.change_volume)
        vol_box.addWidget(self.vol_icon)
        vol_box.addWidget(self.volume_slider)

        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setRange(85, 140)
        self.size_slider.setValue(round(self._ui_scale * 100))
        self.size_slider.setFixedWidth(76)
        self.size_slider.setToolTip("드래그해서 UI 크기 조절 (85–140%)")
        self.size_slider.valueChanged.connect(lambda value: self.apply_ui_scale(value / 100, persist=False))
        self.size_slider.sliderReleased.connect(self.persist_ui_scale)
        self.scale_label = QLabel("100%")
        self.scale_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scale_label.setFixedWidth(36)
        self.scale_label.setStyleSheet("color: #c5cad5; font-size: 10px; font-weight: 700;")
        vol_box.addSpacing(2)
        vol_box.addWidget(self.size_slider)
        vol_box.addWidget(self.scale_label)
        player_row.addLayout(vol_box)
        layout.addLayout(player_row)
        layout.addWidget(self.progress)

        self.drawer = QWidget()
        drawer_layout = QVBoxLayout(self.drawer)
        drawer_layout.setContentsMargins(0, 6, 0, 0)
        drawer_layout.setSpacing(6)

        drawer_header = QHBoxLayout()
        self.pl_header_label = QLabel("내 플레이리스트 (클릭 시 재생)")
        self.pl_header_label.setStyleSheet("font-size: 11px; font-weight: 600; color: #9ca3af;")

        self.go_lib_btn = QPushButton("보관함 이동")
        self.go_lib_btn.setObjectName("subBtn")
        self.go_lib_btn.setToolTip("서비스의 내 플레이리스트 페이지로 이동")
        self.go_lib_btn.clicked.connect(self.go_to_library_and_scan)

        self.scan_btn = QPushButton("새로고침")
        self.scan_btn.setObjectName("subBtn")
        self.scan_btn.setIcon(make_svg_icon("refresh", 12, "#d1d5db"))
        self.scan_btn.setIconSize(QSize(12, 12))
        self.scan_btn.clicked.connect(self.fetch_playlists)

        drawer_header.addWidget(self.pl_header_label)
        drawer_header.addStretch()
        drawer_header.addWidget(self.go_lib_btn)
        drawer_header.addWidget(self.scan_btn)
        drawer_layout.addLayout(drawer_header)

        self.playlist_list = QListWidget()
        self.playlist_list.setObjectName("playlistList")
        self.playlist_list.setFixedHeight(148)
        self.playlist_list.itemClicked.connect(self.on_playlist_selected)
        drawer_layout.addWidget(self.playlist_list)

        self.drawer.hide()
        layout.addWidget(self.drawer)

        self.poll = QTimer(self)
        self.poll.timeout.connect(self.refresh_metadata)
        self.poll.start(900)

        QShortcut(QKeySequence("Space"), self, activated=self.toggle_play)
        QShortcut(QKeySequence("Ctrl+Left"), self, activated=self.prev_track)
        QShortcut(QKeySequence("Ctrl+Right"), self, activated=self.next_track)
        self.apply_ui_scale(self._ui_scale, persist=False)
        self.reset_ui_state()

    def persist_ui_scale(self):
        config = load_config()
        config["ui_scale"] = self._ui_scale
        save_config(config)

    def apply_ui_scale(self, scale, persist=False):
        self._ui_scale = min(1.4, max(0.85, round(float(scale), 2)))
        s = self._ui_scale
        px = lambda value: max(1, round(value * s))
        self._panel_layout.setContentsMargins(px(16), px(14), px(16), px(12))
        self._panel_layout.setSpacing(px(8))
        self.art.setFixedSize(px(52), px(52))
        self.art.setPixmap(make_rounded_pixmap(self._art_source, px(52), px(5)) if self._art_source else make_svg_pixmap("music_note", px(26), "#c5cad5"))
        self.title.setStyleSheet(f"font-size: {px(15)}px; font-weight: 700; color: #ffffff;")
        self.artist.setStyleSheet(f"font-size: {px(12)}px; color: #aeb2ba;")
        self.hint.setStyleSheet(f"font-size: {px(10)}px; color: #858991; margin-top: {px(1)}px;")
        self.elapsed.setStyleSheet(f"font-size: {px(11)}px; color: #e5e7eb;")
        self.total.setStyleSheet(f"font-size: {px(10)}px; color: #9da5b8;")
        self.pl_header_label.setStyleSheet(f"font-size: {px(11)}px; font-weight: 600; color: #aab0c2;")
        self.pl_btn.setFixedSize(px(26), px(26))
        self.pl_btn.setIconSize(QSize(px(15), px(15)))
        self.login_btn.setFixedHeight(px(26))
        self.login_status.setStyleSheet(f"color: #f17c84; font-size: {px(10)}px; font-weight: 700;")
        for button in self.service_buttons.values():
            button.setFixedHeight(px(29))
            button.setFixedWidth(px(92))
            button.setStyleSheet(f"font-size: {px(10)}px;")
        self.connection_status.setStyleSheet(f"color: #f17c84; font-size: {px(10)}px; font-weight: 700;")
        self.open_btn.setFixedSize(px(26), px(26))
        self.open_btn.setIconSize(QSize(px(14), px(14)))
        self.close_btn.setFixedSize(px(26), px(26))
        self.close_btn.setIconSize(QSize(px(14), px(14)))
        self.prev_btn.setFixedSize(px(32), px(32))
        self.prev_btn.setIconSize(QSize(px(15), px(15)))
        self.play_btn.setFixedSize(px(48), px(30))
        self.play_btn.setIconSize(QSize(px(16), px(16)))
        self.next_btn.setFixedSize(px(32), px(32))
        self.next_btn.setIconSize(QSize(px(15), px(15)))
        self.volume_slider.setFixedWidth(px(94))
        self.vol_icon.setFixedSize(px(16), px(16))
        self.vol_icon.setPixmap(make_svg_pixmap("vol_mute" if self.volume_slider.value() == 0 else "vol_on", px(15), "#c5cad5"))
        self.size_slider.setFixedWidth(px(76))
        self.size_slider.blockSignals(True)
        self.size_slider.setValue(round(s * 100))
        self.size_slider.blockSignals(False)
        self.scale_label.setFixedWidth(px(36))
        self.scale_label.setStyleSheet(f"color: #c5cad5; font-size: {px(10)}px; font-weight: 700;")
        self.pl_header_label.setMinimumHeight(px(18))
        self.go_lib_btn.setStyleSheet(f"font-size: {px(11)}px; padding: {px(4)}px {px(8)}px;")
        self.scan_btn.setStyleSheet(f"font-size: {px(11)}px; padding: {px(4)}px {px(8)}px;")
        self.playlist_list.setFixedHeight(px(148))
        self.resize(px(self.base_width), px(self.expanded_height if self._drawer_open else self.base_height))
        percent = round(s * 100)
        self.scale_label.setText(f"{percent}%")
        self.size_slider.setToolTip(f"드래그해서 UI 크기 조절 (현재 {percent}%)")
        if persist:
            self.persist_ui_scale()

    def toggle_playlist_drawer(self):
        self._drawer_open = not self._drawer_open
        self.pl_btn.setProperty("active", "true" if self._drawer_open else "false")
        self.pl_btn.style().unpolish(self.pl_btn)
        self.pl_btn.style().polish(self.pl_btn)

        if self._drawer_open:
            self.drawer.show()
            self.resize(round(self.base_width * self._ui_scale), round(self.expanded_height * self._ui_scale))
            self.fetch_playlists()
        else:
            self.drawer.hide()
            self.resize(round(self.base_width * self._ui_scale), round(self.base_height * self._ui_scale))

    def go_to_library_and_scan(self):
        self.playlist_list.clear()
        self.playlist_list.addItem("보관함 페이지로 이동 중... (2.5초 후 자동 불러오기)")
        self.browser.open_library_playlists()
        QTimer.singleShot(2600, self.fetch_playlists)

    def fetch_playlists(self):
        js = r"""
        (() => {
          const results = [];
          const seen = new Set();
          const addItem = (title, href, actionId) => {
            const clean = (title || '').replace(/\s+/g, ' ').trim();
            if (!clean || clean.length < 2) return;
            const key = clean + '|' + (href || actionId || '');
            if (seen.has(key)) return;
            seen.add(key);
            results.push({ title: clean, href: href || '', actionId: actionId || '' });
          };

          const links = new Set(document.querySelectorAll(
            'a[href*="list="], a[href*="/playlist/"], a[href*="/library/playlist/"], a[href*="/playlist?"]'
          ));
          // Music services render library cards with different custom elements.
          // Add their links explicitly so a small markup change does not hide the whole library.
          document.querySelectorAll(
            'ytmusic-two-row-item-renderer a, ytmusic-responsive-list-item-renderer a,' +
            '[data-testid="rootlist-item"] a, [data-testid*="playlist"] a,' +
            '[data-testid*="playlist"]'
          ).forEach(el => {
            if (el.matches('a')) links.add(el);
            else el.querySelectorAll('a').forEach(a => links.add(a));
          });
          links.forEach(a => {
            const href = a.href || '';
            if (!href.includes('list=') && !href.includes('/playlist/')) return;
            const card = a.closest('ytmusic-two-row-item-renderer, ytmusic-responsive-list-item-renderer, [data-testid="rootlist-item"]') || a;
            const textEl = card.querySelector('#title, [data-encore-id="listRowTitle"], [data-testid*="title"], .title, yt-formatted-string, span') || card;
            const title = textEl.getAttribute('title') || textEl.textContent || a.getAttribute('aria-label') || '';
            const clean = title.replace(/\\s+/g, ' ').trim();
            if (clean && !['재생목록', 'Playlists', '보관함', 'Library'].includes(clean)) {
              addItem(clean, href, '');
            }
          });

          document.querySelectorAll('[data-testid="rootlist-item"], a[href*="/playlist/"]').forEach((el, idx) => {
            const a = el.tagName === 'A' ? el : el.querySelector('a[href*="/playlist/"]');
            const href = a ? a.href : '';
            const titleEl = el.querySelector('[data-encore-id="listRowTitle"], p, span') || el;
            const title = titleEl.textContent || '';
            if (title) {
              const uid = 'noalttap-pl-' + idx;
              el.setAttribute('data-noalttap-id', uid);
              addItem(title, href, uid);
            }
          });

          document.querySelectorAll('a[href*="/library/playlist/"], a[href*="/playlist/"]').forEach((a, idx) => {
            const href = a.href || '';
            const title = a.textContent || a.getAttribute('aria-label') || '';
            if (title) {
              const uid = 'noalttap-am-' + idx;
              a.setAttribute('data-noalttap-id', uid);
              addItem(title, href, uid);
            }
          });

          return results.slice(0, 40);
        })()
        """
        self.run_js(js, self.populate_playlists)

    def populate_playlists(self, items):
        self.playlist_list.clear()
        if not isinstance(items, list) or len(items) == 0:
            msg = QListWidgetItem("표시할 플레이리스트가 없습니다. 로그인 후 [보관함 이동]을 눌러주세요.")
            msg.setFlags(Qt.ItemFlag.NoItemFlags)
            self.playlist_list.addItem(msg)
            return

        for entry in items:
            title = entry.get("title", "플레이리스트")
            item = QListWidgetItem(f"♪  {title}")
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self.playlist_list.addItem(item)

    def on_playlist_selected(self, item: QListWidgetItem):
        entry = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(entry, dict):
            return

        href = entry.get("href") or ""
        action_id = entry.get("actionId") or ""

        if href.startswith("http"):
            self.browser.navigate(href)
            QTimer.singleShot(2800, self.auto_start_playlist_playback)
        elif action_id:
            self.run_js(f"""
                (() => {{
                  const el = document.querySelector('[data-noalttap-id="{action_id}"]');
                  if (el) el.click();
                }})()
            """)
            QTimer.singleShot(2000, self.auto_start_playlist_playback)

    def auto_start_playlist_playback(self):
        self.run_js("""
            (() => {
              const playBtn =
                document.querySelector('ytmusic-detail-header-renderer #play-button button') ||
                document.querySelector('ytmusic-responsive-header-renderer #play-button button') ||
                document.querySelector('[data-testid="action-bar-row"] [data-testid="play-button"]') ||
                document.querySelector('button[aria-label*="모두 재생"], button[aria-label*="재생"], button[aria-label*="Play all"], button[aria-label*="Play"]');
              if (playBtn) {
                playBtn.click();
                return;
              }
              const v = document.querySelector('video, audio');
              if (v && v.paused) v.play();
            })()
        """)

    def reset_ui_state(self):
        self._last_img_url = ""
        self._last_track_key = ""
        self._art_source = None
        self.art.setPixmap(make_svg_pixmap("music_note", round(30 * self._ui_scale), "#bdb3ff"))
        svc_name = SERVICES.get(self.browser.service_key, SERVICES["ytmusic"])["name"]
        self.title.setText(svc_name)
        self.login_btn.setVisible(True)
        self.set_login_status(None)
        self.set_connection_status(False, "Chrome 연결 안 됨")
        for key, button in self.service_buttons.items():
            active = key == self.browser.service_key
            button.setProperty("active", "true" if active else "false")
            button.setChecked(active)
            button.style().unpolish(button)
            button.style().polish(button)
        self.artist.setText("브라우저 또는 음악 앱에서 재생하세요")
        self._hint_timer.stop()
        self.hint.setText(self._default_hint)
        self.progress.setEnabled(True)
        self.volume_slider.setEnabled(True)
        self.pl_btn.setEnabled(True)
        if self._drawer_open:
            self.playlist_list.clear()
            self.playlist_list.addItem("페이지 로딩 후 [새로고침] 또는 [보관함 이동]을 누르세요.")

    def send_media_key(self, virtual_key: int):
        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            user32.keybd_event(virtual_key, 0, 0, 0)
            user32.keybd_event(virtual_key, 0, KEYEVENTF_KEYUP, 0)

    def on_alt_n_pressed(self):
        self._tap_count += 1
        if self._tap_count >= 3:
            self._tap_timer.stop()
            self._execute_tap_action()
        else:
            self._tap_timer.start()

    def _execute_tap_action(self):
        count = self._tap_count
        self._tap_count = 0
        if count == 1:
            self.toggle_play()
        elif count == 2:
            self.next_track()
        elif count >= 3:
            self.prev_track()

    def run_js(self, script, callback=None):
        self.browser.run_javascript(script, callback)

    @Slot(bool, str)
    def set_connection_status(self, connected, message):
        color = "#f3ca6b" if "중" in message else ("#39f2a2" if connected else "#f17c84")
        self.connection_status.setText(f"■ {message}")
        self.connection_status.setStyleSheet(f"color: {color}; font-size: {round(10 * self._ui_scale)}px; font-weight: 700;")

    def set_login_status(self, logged_in, checking=False):
        if logged_in is True:
            text, color = "■ 로그인됨", "#39f2a2"
        elif logged_in is False:
            text, color = "■ 로그인 안 됨", "#f17c84"
        elif checking:
            text, color = "■ 로그인 확인 중", "#f3ca6b"
        else:
            text, color = "■ 로그인 확인 불가", "#f17c84"
        self.login_status.setText(text)
        self.login_status.setStyleSheet(f"color: {color}; font-size: {round(10 * self._ui_scale)}px; font-weight: 700;")

    @Slot(str)
    def show_bridge_error(self, message):
        self._hint_timer.stop()
        self.hint.setText(message)
        self._hint_timer.start(8000)

    @Slot()
    def clear_bridge_error(self):
        self.restore_hint()

    @Slot()
    def restore_hint(self):
        self.hint.setText(self._default_hint)

    def open_login(self):
        self.set_login_status(None, checking=True)
        self.browser.open_login()
        self.show_temporary_hint("Chrome에서 로그인 페이지를 열었습니다")

    def show_temporary_hint(self, message):
        self._hint_timer.stop()
        self.hint.setText(message)
        self._hint_timer.start(5000)

    def toggle_play(self):
        self.run_js("""
            (() => {
              const btn = document.querySelector('#play-pause-button') ||
                          document.querySelector('ytmusic-player-bar button[aria-label*="play" i], ytmusic-player-bar button[aria-label*="pause" i]') ||
                          document.querySelector('.ytp-play-button') ||
                          document.querySelector('[data-testid="control-button-playpause"]') ||
                          document.querySelector('[data-testid="play-pause-button"], [data-testid="play-button"], [data-testid="pause-button"]') ||
                          document.querySelector('button[aria-label*="재생"], button[aria-label*="일시정지"], button[aria-label*="Play" i], button[aria-label*="Pause" i]');
              if (btn) { btn.click(); return true; }
              const m = document.querySelector('video, audio');
              if (m) { m.paused ? m.play() : m.pause(); return true; }
              return false;
            })()
        """, lambda ok: self.send_media_key(VK_MEDIA_PLAY_PAUSE) if not ok else None)

    def next_track(self):
        self.run_js("""
            (() => {
              const selectors = [
                'ytmusic-player-bar #next-button', '#next-button',
                'ytmusic-player-bar button[aria-label*="다음"], ytmusic-player-bar button[aria-label*="Next" i]',
                '#movie_player .ytp-next-button',
                'button[data-testid="control-button-skip-forward"]',
                'button[data-testid="next-button"], button[data-testid="skip-forward-button"]',
                '.web-chrome-playback-lcd button[aria-label="Next"], button[aria-label="다음 곡"], button[aria-label="Next"]'
              ];
              const visible = el => !!el && !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
              const btn = [...new Set(selectors.flatMap(s => Array.from(document.querySelectorAll(s))))]
                .find(el => visible(el) && !el.disabled && el.getAttribute('aria-disabled') !== 'true' &&
                            getComputedStyle(el).pointerEvents !== 'none');
              if (btn) { btn.click(); return true; }
              return false;
            })()
        """, lambda ok: self.send_media_key(VK_MEDIA_NEXT_TRACK) if not ok else None)

    def prev_track(self):
        self.run_js("""
            (() => {
              const selectors = [
                'ytmusic-player-bar #previous-button', '#previous-button',
                'ytmusic-player-bar button[aria-label*="이전"], ytmusic-player-bar button[aria-label*="Previous" i]',
                '#movie_player .ytp-prev-button',
                'button[data-testid="control-button-skip-back"]',
                'button[data-testid="previous-button"], button[data-testid="skip-back-button"]',
                '.web-chrome-playback-lcd button[aria-label="Previous"], button[aria-label="이전 곡"], button[aria-label="Previous"]'
              ];
              const visible = el => !!el && !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
              const btn = [...new Set(selectors.flatMap(s => Array.from(document.querySelectorAll(s))))]
                .find(el => visible(el) && !el.disabled && el.getAttribute('aria-disabled') !== 'true' &&
                            getComputedStyle(el).pointerEvents !== 'none');
              if (btn) { btn.click(); return true; }
              if (location.hostname.includes('youtube.com') && !location.hostname.includes('music')) {
                const v = document.querySelector('video');
                if (v && v.currentTime > 5) { v.currentTime = 0; return true; }
                return false;
              }
              return false;
            })()
        """, lambda ok: self.send_media_key(VK_MEDIA_PREV_TRACK) if not ok else None)

    def change_volume(self, value: int):
        vol = max(0.0, min(1.0, value / 100.0))
        self.vol_icon.setPixmap(self.pix_vol_mute if value == 0 else self.pix_vol_on)
        self.run_js(f"""
            (() => {{
              document.querySelectorAll('video, audio').forEach(m => {{
                m.muted = {str(value == 0).lower()};
                m.volume = {vol};
              }});
            }})()
        """)

    @staticmethod
    def fmt(seconds):
        if seconds is None or seconds != seconds:
            return "0:00"
        seconds = max(0, int(seconds))
        return f"{seconds // 60}:{seconds % 60:02d}"

    def refresh_metadata(self):
        js = r"""
        (() => {
          let title = '', byline = '', img = '';
          const serviceKey = "__SERVICE__";
          const visible = el => !!el && !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
          const accountSelectors = {
            ytmusic: '#avatar-btn, ytmusic-nav-bar #avatar-btn, [aria-label*="Google Account"]',
            youtube: '#avatar-btn, ytd-masthead #avatar-btn, [aria-label*="Google Account"]',
            spotify: '[data-testid="user-widget-link"], [data-testid="user-widget-avatar"], [aria-label*="profile menu" i]',
            apple: '[data-testid*="account"], [aria-label*="Account" i], [aria-label*="계정"]'
          };
          const account = document.querySelector(accountSelectors[serviceKey] || '');
          const signIn = Array.from(document.querySelectorAll('a[href*="ServiceLogin"], a[href*="/login"], button, [role="button"]'))
            .some(el => visible(el) && /(sign\s*in|log\s*in|로그인)/i.test((el.innerText || el.getAttribute('aria-label') || '').trim()));
          let signedIn = signIn ? false : (account ? true : null);
          const ms = navigator.mediaSession?.metadata;
          if (ms && ms.title) {
            title = ms.title;
            byline = ms.artist || ms.album || '';
            if (ms.artwork && ms.artwork.length > 0) {
              const artwork = Array.from(ms.artwork).sort((a, b) => {
                const size = item => parseInt((item.sizes || '').split('x')[0], 10) || 0;
                return size(a) - size(b);
              });
              img = artwork[artwork.length - 1].src || '';
            }
          }
          if (!title && location.hostname.includes('youtube.com') && !location.hostname.includes('music')) {
            const ytTitle = document.querySelector('h1.ytd-watch-metadata yt-formatted-string');
            const ytChan = document.querySelector('#owner #channel-name a');
            const vid = new URLSearchParams(location.search).get('v');
            if (ytTitle) {
              title = ytTitle.textContent?.trim() || '';
              byline = ytChan?.textContent?.trim() || 'YouTube';
              if (vid) img = `https://i.ytimg.com/vi/${vid}/hqdefault.jpg`;
            }
          }
          if (!title) {
            const ytRoot = document.querySelector('ytmusic-player-bar');
            if (ytRoot) {
              title = ytRoot.querySelector('.title')?.textContent?.trim() || '';
              byline = ytRoot.querySelector('.byline')?.innerText?.trim() || '';
              img = ytRoot.querySelector('img.image')?.src || ytRoot.querySelector('img')?.src || '';
            }
          }
          if (!title) {
            const spTitle = document.querySelector('[data-testid="context-item-info-title"]');
            const spSub = document.querySelector('[data-testid="context-item-info-subtitles"]');
            const spImg = document.querySelector('[data-testid="cover-art-image"]');
            if (spTitle) {
              title = spTitle.textContent?.trim() || '';
              byline = spSub?.textContent?.trim() || '';
              img = spImg?.src || '';
            }
          }
          if (!title && serviceKey === 'apple') {
            const appleTitle = document.querySelector('[data-testid="now-playing-title"], [data-testid="now-playing-track-name"], .now-playing__track-name');
            const appleArtist = document.querySelector('[data-testid="now-playing-artist"], .now-playing__artist-name');
            if (appleTitle) {
              title = appleTitle.textContent?.trim() || '';
              byline = appleArtist?.textContent?.trim() || '';
            }
          }
          if (!img) {
            const artSelectors = {
              ytmusic: 'ytmusic-player-bar img.image, ytmusic-player-bar #song-image img, ytmusic-player-bar img',
              youtube: 'ytd-watch-metadata img[src*="i.ytimg.com"], img[src*="i.ytimg.com/vi/"]',
              spotify: 'img[data-testid="cover-art-image"], [data-testid="cover-art-image"], [data-testid="cover-art"], [data-testid="now-playing-widget"] img, img[src*="i.scdn.co"]',
              apple: '[data-testid*="now-playing"] img, .web-chrome-playback-lcd img, .now-playing__artwork img, img[data-testid*="artwork"]'
            };
            const art = Array.from(document.querySelectorAll(artSelectors[serviceKey] || ''))
              .find(el => visible(el) && (el.currentSrc || el.src || getComputedStyle(el).backgroundImage !== 'none'));
            if (art) {
              img = art.currentSrc || art.src || '';
              if (!img) {
                const background = getComputedStyle(art).backgroundImage;
                const match = background.match(/url\(["']?(.*?)["']?\)/);
                if (match) img = match[1];
              }
            }
          }
          if (!title && document.title) {
            title = document.title.replace(/\s*[|\-–]\s*(YouTube Music|YouTube|Spotify|Apple Music).*$/i, '').trim();
          }
          const media = Array.from(document.querySelectorAll('video, audio')).find(m => m.src || m.currentSrc) || document.querySelector('video, audio');
          const position = navigator.mediaSession?.positionState;
          const cur = (media && Number.isFinite(media.currentTime)) ? media.currentTime : (position?.position || 0);
          const dur = (media && Number.isFinite(media.duration) && media.duration > 0) ? media.duration : (position?.duration || 0);
          const vol = media ? Math.round((media.muted ? 0 : media.volume) * 100) : 80;
          return {
            title, byline, img,
            current: cur,
            duration: dur,
            paused: media ? media.paused : (navigator.mediaSession?.playbackState ? navigator.mediaSession.playbackState !== 'playing' : true),
            volume: vol,
            signedIn
          };
        })()
        """.replace("__SERVICE__", self.browser.service_key)
        self.browser.run_javascript(js, self.apply_metadata, metadata=True)

    def apply_metadata(self, data):
        if not isinstance(data, dict):
            self.set_login_status(None)
            return

        self.set_login_status(data.get("signedIn"))

        svc_name = SERVICES.get(self.browser.service_key, SERVICES["ytmusic"])["name"]
        title = data.get("title") or svc_name
        artist = data.get("byline") or "브라우저 또는 음악 앱에서 재생하세요"
        self.title.setText(title if len(title) <= 28 else title[:27] + "…")
        lines = artist.splitlines()
        first_line = lines[0] if lines else ""
        self.artist.setText(first_line if len(first_line) <= 34 else first_line[:33] + "…")
        track_key = f"{title}\0{first_line}"
        image_url = data.get("img") or ""
        if track_key != self._last_track_key:
            self._last_track_key = track_key
            if not image_url.startswith("http"):
                self._last_img_url = ""
                self._art_source = None
                self.art.setPixmap(make_svg_pixmap("music_note", round(30 * self._ui_scale), "#bdb3ff"))

        try:
            current = float(data.get("current") or 0)
            duration = float(data.get("duration") or 0)
        except (ValueError, TypeError):
            current, duration = 0.0, 0.0

        self._duration = duration
        self.elapsed.setText(self.fmt(current))
        self.total.setText("/ " + self.fmt(duration))

        if not self._seeking:
            self.progress.setValue(int(1000 * current / duration) if duration > 0 else 0)

        paused = bool(data.get("paused", True))
        if paused != self._is_paused:
            self._is_paused = paused
            self.play_btn.setIcon(self.icon_play if paused else self.icon_pause)

        if not self.volume_slider.isSliderDown():
            vol = int(data.get("volume", 80))
            self.volume_slider.blockSignals(True)
            self.volume_slider.setValue(vol)
            self.volume_slider.blockSignals(False)
            self.vol_icon.setPixmap(self.pix_vol_mute if vol == 0 else self.pix_vol_on)

        if image_url.startswith("http") and image_url != self._last_img_url:
            self._last_img_url = image_url
            self.load_artwork(image_url)

    def load_artwork(self, url: str):
        request = QNetworkRequest(QUrl(url))
        reply = self.network.get(request)
        reply.finished.connect(lambda r=reply, image_url=url: self.artwork_loaded(r, image_url))

    def artwork_loaded(self, reply, image_url=""):
        if reply.error() or (image_url and image_url != self._last_img_url):
            reply.deleteLater()
            return
        pix = QPixmap()
        pix.loadFromData(reply.readAll())
        if not pix.isNull():
            self._art_source = pix
            self.art.setPixmap(make_rounded_pixmap(pix, self.art.width(), round(5 * self._ui_scale)))
        reply.deleteLater()

    def start_seek(self):
        self._seeking = True

    def finish_seek(self):
        self._seeking = False
        if self._duration > 0:
            target = self._duration * self.progress.value() / 1000
            self.run_js(f"(() => {{ const m=document.querySelector('video, audio'); if(m) m.currentTime={target}; }})()")

    def set_click_through(self, enabled: bool):
        self._click_through = enabled
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, enabled)
        if was_visible:
            self.show()

    def show_browser(self):
        self.browser.open_service_window()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_pos = None

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu_style = """
            QMenu {
                background-color: #26282d;
                color: #f3f4f6;
                border: 1px solid #3f434a;
                border-radius: 10px;
                padding: 6px;
            }
            QMenu::item {
                padding: 7px 24px 7px 14px;
                border-radius: 6px;
            }
            QMenu::item:selected { background-color: #383c44; }
            QMenu::separator {
                height: 1px;
                background: #3a3d45;
                margin: 4px 8px;
            }
        """
        menu.setStyleSheet(menu_style)

        svc_menu = menu.addMenu("서비스 변경")
        svc_menu.setStyleSheet(menu_style)
        for key, info in SERVICES.items():
            act = svc_menu.addAction(info["name"])
            act.setCheckable(True)
            act.setChecked(self.browser.service_key == key)
            act.triggered.connect(lambda checked=False, k=key: self.on_request_change_service(k))

        opacity = menu.addMenu("투명도")
        opacity.setStyleSheet(menu_style)
        for label, value in [("100%", 1.0), ("90%", 0.9), ("80%", 0.8), ("70%", 0.7)]:
            action = opacity.addAction(label)
            action.triggered.connect(lambda checked=False, v=value: self.setWindowOpacity(v))

        lock_action = menu.addAction("마우스 클릭 통과 (잠금)")
        lock_action.setCheckable(True)
        lock_action.setChecked(self._click_through)
        lock_action.triggered.connect(self.set_click_through)

        menu.addSeparator()
        menu.addAction("플레이리스트 목록 열기/닫기", self.toggle_playlist_drawer)
        menu.addAction("브라우저 창 열기", self.show_browser)
        menu.addAction("종료", QApplication.quit)
        menu.exec(event.globalPos())

class App:
    def __init__(self):
        self._instance_lock = acquire_single_instance()
        self.app = QApplication(sys.argv)
        self.app.setApplicationName(APP_NAME)
        self.app.setQuitOnLastWindowClosed(False)

        self.config = load_config()
        service_key = self.config.get("service")

        if service_key not in SERVICES:
            dlg = ServiceSelectDialog("ytmusic")
            service_key = dlg.selected_key if dlg.exec() == QDialog.DialogCode.Accepted else "ytmusic"
            self.config["service"] = service_key
            save_config(self.config)

        self.browser = MusicBrowser(service_key)
        self.overlay = Overlay(self.browser, self.change_service)
        self.update_signals = _UpdateSignals()
        self.update_signals.message.connect(self.overlay.show_temporary_hint)
        self.updater = ReleaseUpdater(UPDATE_REPO, APP_VERSION, self.update_signals)
        QTimer.singleShot(7000, self.updater.check)

        self.hotkey_registered = False
        if sys.platform == "win32":
            user32 = ctypes.windll.user32
            if user32.RegisterHotKey(None, HOTKEY_ID_ALT_N, MOD_ALT | MOD_NOREPEAT, VK_N):
                self.hotkey_registered = True
                self.hotkey_filter = GlobalHotkeyFilter(HOTKEY_ID_ALT_N, self.overlay.on_alt_n_pressed)
                self.app.installNativeEventFilter(self.hotkey_filter)
            self.app.aboutToQuit.connect(self.cleanup)

        self.tray = QSystemTrayIcon(self.app)
        self.tray.setToolTip(APP_NAME)
        self.tray.setIcon(make_svg_icon("music_note", 32, "#ffffff"))

        menu = QMenu()
        menu.addAction("브라우저 열기", self.browser.open_service_window)
        menu.addAction("오버레이 표시", self.overlay.show)
        menu.addAction("오버레이 숨기기", self.overlay.hide)
        menu.addSeparator()

        svc_menu = menu.addMenu("서비스 선택")
        for key, info in SERVICES.items():
            svc_menu.addAction(info["name"], lambda checked=False, k=key: self.change_service(k))

        self.tray_lock_action = menu.addAction("오버레이 클릭 통과 (잠금)")
        self.tray_lock_action.setCheckable(True)
        self.tray_lock_action.triggered.connect(self.toggle_lock_from_tray)

        menu.addSeparator()
        menu.addAction("종료", self.app.quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.tray_activated)
        self.tray.show()

        self.browser.open_service_window()
        self.overlay.show()

    def change_service(self, service_key: str):
        if service_key not in SERVICES:
            return
        self.config["service"] = service_key
        save_config(self.config)
        self.browser.set_service(service_key)
        self.overlay.reset_ui_state()
        self.browser.open_service_window()

    def cleanup(self):
        if self.hotkey_registered and sys.platform == "win32":
            ctypes.windll.user32.UnregisterHotKey(None, HOTKEY_ID_ALT_N)

    def toggle_lock_from_tray(self, checked: bool):
        self.overlay.set_click_through(checked)

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.browser.open_service_window()

    def run(self):
        sys.exit(self.app.exec())

if __name__ == "__main__":
    App().run()
