"""Wire protocol: newline-delimited JSON over a Unix socket.

Pure data layer — no socket I/O here, so it is testable without the runtime.

Commands (UI -> runtime), field ``cmd``:
    subscribe            subscribe to MIDI events
    unsubscribe          unsubscribe
    reload               reload config from disk (MIDI stays open)
    learn   element=ID   learn mode: next MIDI event -> assign to this element
    learn_cancel         cancel learn
    get_state            request current state (profile, mutes)
    ping

Events (runtime -> UI), field ``event``:
    hello        version, active_profile
    ack          cmd
    midi         kind(cc|note), cc/note, value, element(ID|null)
    learned      element, kind, cc, conflict(ID|null)
    reloaded     ok, error
    state        active_profile, mutes{...}
    pong
    error        message
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

# --- command names ----------------------------------------------------------
CMD_SUBSCRIBE = "subscribe"
CMD_UNSUBSCRIBE = "unsubscribe"
CMD_RELOAD = "reload"
CMD_LEARN = "learn"
CMD_LEARN_CANCEL = "learn_cancel"
CMD_GET_STATE = "get_state"
CMD_PING = "ping"

# --- event names ------------------------------------------------------------
EV_HELLO = "hello"
EV_ACK = "ack"
EV_MIDI = "midi"
EV_LEARNED = "learned"
EV_RELOADED = "reloaded"
EV_STATE = "state"
EV_PONG = "pong"
EV_ERROR = "error"


def default_socket_path() -> Path:
    """`$XDG_RUNTIME_DIR/nanokontrol-mixer.sock`, with a fallback to /tmp."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base:
        base = f"/tmp/nanomixer-{os.getuid()}"
    return Path(base) / "nanokontrol-mixer.sock"


SOCKET_PATH = default_socket_path()


# ---------------------------------------------------------------------------
# Codec
# ---------------------------------------------------------------------------
def encode_line(obj: dict[str, Any]) -> bytes:
    """dict -> one JSON line including a newline."""
    return (json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")


class LineBuffer:
    """Buffers incoming bytes and returns complete JSON objects.

    Robust, streaming-capable splitting for non-blocking sockets. Broken lines
    are discarded (not raised) so a single malformed packet does not kill the
    connection.
    """

    def __init__(self, max_line: int = 1 << 20) -> None:
        self._buf = bytearray()
        self._max_line = max_line

    def feed(self, data: bytes) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        self._buf.extend(data)
        while True:
            nl = self._buf.find(b"\n")
            if nl < 0:
                if len(self._buf) > self._max_line:
                    # guard against an unbounded buffer if no newline arrives
                    self._buf.clear()
                break
            line = bytes(self._buf[:nl])
            del self._buf[: nl + 1]
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                out.append(obj)
        return out

    def __iter__(self) -> Iterator[dict[str, Any]]:  # pragma: no cover
        return iter(())


# ---------------------------------------------------------------------------
# Command builders (UI side)
# ---------------------------------------------------------------------------
def cmd_subscribe() -> dict[str, Any]:
    return {"cmd": CMD_SUBSCRIBE}


def cmd_unsubscribe() -> dict[str, Any]:
    return {"cmd": CMD_UNSUBSCRIBE}


def cmd_reload() -> dict[str, Any]:
    return {"cmd": CMD_RELOAD}


def cmd_learn(element: str) -> dict[str, Any]:
    return {"cmd": CMD_LEARN, "element": element}


def cmd_learn_cancel() -> dict[str, Any]:
    return {"cmd": CMD_LEARN_CANCEL}


def cmd_get_state() -> dict[str, Any]:
    return {"cmd": CMD_GET_STATE}


def cmd_ping() -> dict[str, Any]:
    return {"cmd": CMD_PING}


# ---------------------------------------------------------------------------
# Event builders (runtime side)
# ---------------------------------------------------------------------------
def ev_hello(version: int, active_profile: str) -> dict[str, Any]:
    return {"event": EV_HELLO, "version": version, "active_profile": active_profile}


def ev_ack(cmd: str) -> dict[str, Any]:
    return {"event": EV_ACK, "cmd": cmd}


def ev_midi(kind: str, number: int, value: int, element: str | None) -> dict[str, Any]:
    return {"event": EV_MIDI, "kind": kind, "number": number, "value": value, "element": element}


def ev_learned(element: str, kind: str, number: int, conflict: str | None) -> dict[str, Any]:
    return {
        "event": EV_LEARNED,
        "element": element,
        "kind": kind,
        "number": number,
        "conflict": conflict,
    }


def ev_reloaded(ok: bool, error: str | None = None) -> dict[str, Any]:
    return {"event": EV_RELOADED, "ok": ok, "error": error}


def ev_state(active_profile: str, mutes: dict[str, bool]) -> dict[str, Any]:
    return {"event": EV_STATE, "active_profile": active_profile, "mutes": mutes}


def ev_pong() -> dict[str, Any]:
    return {"event": EV_PONG}


def ev_error(message: str) -> dict[str, Any]:
    return {"event": EV_ERROR, "message": message}
