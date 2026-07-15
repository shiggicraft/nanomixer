"""IPC between the running runtime (server) and the UI (client).

Transport: Unix domain socket, newline-delimited JSON ("JSON lines").
The runtime stays the sole owner of the MIDI port; the UI only receives MIDI
events as a broadcast over this socket and sends commands (reload, learn, ...)
back. No direct device access from the UI.
"""

from .protocol import (
    SOCKET_PATH,
    LineBuffer,
    default_socket_path,
    encode_line,
    ev_error,
    ev_hello,
    ev_learned,
    ev_midi,
    ev_reloaded,
)

__all__ = [
    "SOCKET_PATH",
    "LineBuffer",
    "default_socket_path",
    "encode_line",
    "ev_error",
    "ev_hello",
    "ev_learned",
    "ev_midi",
    "ev_reloaded",
]
