"""IPC client for the UI. A reader thread delivers events via a callback.

The callback runs in the reader thread — the Qt UI marshals it into the GUI
thread via a signal (see ui/). This class itself knows nothing about Qt.
"""

from __future__ import annotations

import socket
import threading
from pathlib import Path
from typing import Any, Callable, Optional

from .protocol import LineBuffer, default_socket_path, encode_line


class IpcClient:
    def __init__(
        self,
        on_event: Callable[[dict[str, Any]], None],
        socket_path: Optional[Path] = None,
        on_disconnect: Optional[Callable[[], None]] = None,
    ) -> None:
        self.socket_path = Path(socket_path or default_socket_path())
        self._on_event = on_event
        self._on_disconnect = on_disconnect
        self._sock: Optional[socket.socket] = None
        self._reader: Optional[threading.Thread] = None
        self._send_lock = threading.Lock()
        self._running = False

    @property
    def connected(self) -> bool:
        return self._sock is not None

    def connect(self, timeout: float = 1.0) -> bool:
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(timeout)
            s.connect(str(self.socket_path))
            s.settimeout(None)
        except OSError:
            return False
        self._sock = s
        self._running = True
        self._reader = threading.Thread(target=self._read_loop, name="ipc-client", daemon=True)
        self._reader.start()
        return True

    def send(self, obj: dict[str, Any]) -> bool:
        if self._sock is None:
            return False
        data = encode_line(obj)
        with self._send_lock:
            try:
                self._sock.sendall(data)
                return True
            except OSError:
                return False

    def close(self) -> None:
        self._running = False
        if self._sock is not None:
            try:
                self._sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _read_loop(self) -> None:
        buf = LineBuffer()
        sock = self._sock
        assert sock is not None
        while self._running:
            try:
                data = sock.recv(65536)
            except OSError:
                break
            if not data:
                break
            for msg in buf.feed(data):
                try:
                    self._on_event(msg)
                except Exception:  # noqa: BLE001 — callback errors must not kill the reader
                    pass
        self._running = False
        if self._on_disconnect:
            try:
                self._on_disconnect()
            except Exception:  # noqa: BLE001
                pass


def is_server_running(socket_path: Optional[Path] = None, timeout: float = 0.5) -> bool:
    """Quick connection test whether the runtime is listening."""
    p = Path(socket_path or default_socket_path())
    if not p.exists():
        return False
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(str(p))
        s.close()
        return True
    except OSError:
        return False
