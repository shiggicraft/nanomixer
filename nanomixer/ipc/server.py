"""IPC server — runs in a daemon thread of the runtime.

A single selectors loop serves all UI clients non-blockingly. Other runtime
threads (MIDI dispatch, learn) call ``broadcast_*``; that writes into the output
buffers thread-safely and wakes the loop via a self-pipe. This way the MIDI
thread never blocks on the socket.
"""

from __future__ import annotations

import os
import selectors
import socket
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from . import protocol as P
from .protocol import LineBuffer, encode_line


@dataclass
class Handlers:
    """Callbacks into the runtime. All optional."""

    on_reload: Optional[Callable[[], tuple[bool, Optional[str]]]] = None
    on_learn: Optional[Callable[[str], None]] = None
    on_learn_cancel: Optional[Callable[[], None]] = None
    on_get_state: Optional[Callable[[], dict[str, Any]]] = None
    hello_info: Optional[Callable[[], tuple[int, str]]] = None  # (version, active_profile)


class _Client:
    __slots__ = ("sock", "inbuf", "outbuf", "subscribed")

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.inbuf = LineBuffer()
        self.outbuf = bytearray()
        self.subscribed = False


class IpcServer:
    def __init__(self, socket_path: Path, handlers: Handlers) -> None:
        self.socket_path = Path(socket_path)
        self.handlers = handlers
        self._sel = selectors.DefaultSelector()
        self._lsock: Optional[socket.socket] = None
        self._clients: dict[int, _Client] = {}
        self._lock = threading.Lock()
        self._wake_r, self._wake_w = os.pipe()
        os.set_blocking(self._wake_r, False)
        os.set_blocking(self._wake_w, False)
        self._thread: Optional[threading.Thread] = None
        self._running = False

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        self._bind()
        self._running = True
        self._thread = threading.Thread(target=self._loop, name="ipc-server", daemon=True)
        self._thread.start()

    def _bind(self) -> None:
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        # remove a stale socket file
        try:
            if self.socket_path.exists():
                self.socket_path.unlink()
        except OSError:
            pass
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.setblocking(False)
        s.bind(str(self.socket_path))
        s.listen(8)
        self._lsock = s
        self._sel.register(s, selectors.EVENT_READ, data="listen")
        self._sel.register(self._wake_r, selectors.EVENT_READ, data="wake")

    def stop(self) -> None:
        self._running = False
        self._wake()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        try:
            if self._lsock is not None:
                self._lsock.close()
        except OSError:
            pass
        try:
            if self.socket_path.exists():
                self.socket_path.unlink()
        except OSError:
            pass

    # -- broadcast API (from any thread) -----------------------------------
    def broadcast(self, obj: dict[str, Any], only_subscribed: bool = False) -> None:
        data = encode_line(obj)
        with self._lock:
            for c in self._clients.values():
                if only_subscribed and not c.subscribed:
                    continue
                c.outbuf.extend(data)
        self._wake()

    def broadcast_midi(self, kind: str, number: int, value: int, element: Optional[str]) -> None:
        self.broadcast(P.ev_midi(kind, number, value, element), only_subscribed=True)

    def notify_learned(self, element: str, kind: str, number: int, conflict: Optional[str]) -> None:
        self.broadcast(P.ev_learned(element, kind, number, conflict))

    def notify_reloaded(self, ok: bool, error: Optional[str] = None) -> None:
        self.broadcast(P.ev_reloaded(ok, error))

    # -- internals ---------------------------------------------------------
    def _wake(self) -> None:
        try:
            os.write(self._wake_w, b"\x01")
        except (BlockingIOError, OSError):
            pass

    def _loop(self) -> None:
        while self._running:
            try:
                events = self._sel.select(timeout=0.5)
            except OSError:
                break
            for key, _mask in events:
                data = key.data
                if data == "listen":
                    self._accept()
                elif data == "wake":
                    self._drain_wake()
                else:
                    self._service(key.fileobj)  # type: ignore[arg-type]
            # flush pending output / maintain WRITE interest
            self._flush_all()

    def _accept(self) -> None:
        assert self._lsock is not None
        try:
            conn, _ = self._lsock.accept()
        except OSError:
            return
        conn.setblocking(False)
        client = _Client(conn)
        with self._lock:
            self._clients[conn.fileno()] = client
        self._sel.register(conn, selectors.EVENT_READ, data="client")
        # send hello immediately
        if self.handlers.hello_info:
            version, prof = self.handlers.hello_info()
        else:
            version, prof = 1, ""
        client.outbuf.extend(encode_line(P.ev_hello(version, prof)))
        self._update_interest(conn, client)

    def _drain_wake(self) -> None:
        try:
            while os.read(self._wake_r, 4096):
                pass
        except (BlockingIOError, OSError):
            pass

    def _service(self, sock: socket.socket) -> None:
        client = self._clients.get(sock.fileno())
        if client is None:
            return
        try:
            data = sock.recv(65536)
        except BlockingIOError:
            return
        except OSError:
            self._drop(sock)
            return
        if not data:
            self._drop(sock)
            return
        for msg in client.inbuf.feed(data):
            self._handle_cmd(client, msg)

    def _handle_cmd(self, client: _Client, msg: dict[str, Any]) -> None:
        cmd = msg.get("cmd")
        if cmd == P.CMD_SUBSCRIBE:
            client.subscribed = True
            client.outbuf.extend(encode_line(P.ev_ack(cmd)))
        elif cmd == P.CMD_UNSUBSCRIBE:
            client.subscribed = False
            client.outbuf.extend(encode_line(P.ev_ack(cmd)))
        elif cmd == P.CMD_PING:
            client.outbuf.extend(encode_line(P.ev_pong()))
        elif cmd == P.CMD_RELOAD:
            ok, err = (True, None)
            if self.handlers.on_reload:
                try:
                    ok, err = self.handlers.on_reload()
                except Exception as e:  # noqa: BLE001
                    ok, err = False, str(e)
            client.outbuf.extend(encode_line(P.ev_reloaded(ok, err)))
        elif cmd == P.CMD_LEARN:
            element = str(msg.get("element", ""))
            if self.handlers.on_learn and element:
                try:
                    self.handlers.on_learn(element)
                    client.outbuf.extend(encode_line(P.ev_ack(cmd)))
                except Exception as e:  # noqa: BLE001
                    client.outbuf.extend(encode_line(P.ev_error(str(e))))
            else:
                client.outbuf.extend(encode_line(P.ev_error("learn not possible")))
        elif cmd == P.CMD_LEARN_CANCEL:
            if self.handlers.on_learn_cancel:
                self.handlers.on_learn_cancel()
            client.outbuf.extend(encode_line(P.ev_ack(cmd)))
        elif cmd == P.CMD_GET_STATE:
            state = self.handlers.on_get_state() if self.handlers.on_get_state else {}
            client.outbuf.extend(
                encode_line(P.ev_state(state.get("active_profile", ""), state.get("mutes", {})))
            )
        else:
            client.outbuf.extend(encode_line(P.ev_error(f"unknown command: {cmd}")))
        self._update_interest(client.sock, client)

    def _flush_all(self) -> None:
        with self._lock:
            clients = list(self._clients.values())
        for c in clients:
            self._update_interest(c.sock, c)

    def _update_interest(self, sock: socket.socket, client: _Client) -> None:
        # write pending output, set WRITE interest as needed
        with self._lock:
            if client.outbuf:
                try:
                    n = sock.send(client.outbuf)
                    del client.outbuf[:n]
                except BlockingIOError:
                    pass
                except OSError:
                    self._drop_locked(sock)
                    return
            want_write = bool(client.outbuf)
        events = selectors.EVENT_READ | (selectors.EVENT_WRITE if want_write else 0)
        try:
            self._sel.modify(sock, events, data="client")
        except (KeyError, ValueError, OSError):
            pass

    def _drop(self, sock: socket.socket) -> None:
        with self._lock:
            self._drop_locked(sock)

    def _drop_locked(self, sock: socket.socket) -> None:
        try:
            self._sel.unregister(sock)
        except (KeyError, ValueError):
            pass
        self._clients.pop(sock.fileno(), None)
        try:
            sock.close()
        except OSError:
            pass
