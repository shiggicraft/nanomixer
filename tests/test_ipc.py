"""End-to-end IPC test: a real server + client over a Unix socket.
Runs anywhere (no mido/PyQt needed)."""

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nanomixer.ipc import protocol as P  # noqa: E402
from nanomixer.ipc.client import IpcClient, is_server_running  # noqa: E402
from nanomixer.ipc.server import Handlers, IpcServer  # noqa: E402


def _wait(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def run():
    import tempfile

    tmp = Path(tempfile.mkdtemp())
    sock = tmp / "test.sock"

    reload_calls = []
    learn_calls = []

    handlers = Handlers(
        on_reload=lambda: (reload_calls.append(1), (True, None))[1],
        on_learn=lambda el: learn_calls.append(el),
        on_learn_cancel=lambda: learn_calls.append("cancel"),
        on_get_state=lambda: {"active_profile": "default", "mutes": {"slider2": True}},
        hello_info=lambda: (1, "default"),
    )
    server = IpcServer(sock, handlers)
    server.start()
    assert _wait(lambda: sock.exists()), "socket not created"
    assert is_server_running(sock), "server not running"

    received = []
    lock = threading.Lock()

    def on_event(obj):
        with lock:
            received.append(obj)

    client = IpcClient(on_event, socket_path=sock)
    assert client.connect(), "client could not connect"

    # hello should arrive automatically
    assert _wait(lambda: any(e.get("event") == P.EV_HELLO for e in received)), "no hello"
    hello = next(e for e in received if e.get("event") == P.EV_HELLO)
    assert hello["active_profile"] == "default"

    # subscribe -> ack
    client.send(P.cmd_subscribe())
    assert _wait(lambda: any(e.get("event") == P.EV_ACK for e in received)), "no ack"

    # broadcast midi -> only to subscribers
    server.broadcast_midi("cc", 0, 100, "slider1")
    assert _wait(
        lambda: any(e.get("event") == P.EV_MIDI and e.get("number") == 0 for e in received)
    ), "no midi event"
    midi = next(e for e in received if e.get("event") == P.EV_MIDI)
    assert midi["element"] == "slider1" and midi["value"] == 100

    # learn
    client.send(P.cmd_learn("m3"))
    assert _wait(lambda: learn_calls == ["m3"]), f"learn not called: {learn_calls}"
    # runtime reports the learned element
    server.notify_learned("m3", "cc", 55, conflict=None)
    assert _wait(
        lambda: any(e.get("event") == P.EV_LEARNED and e.get("number") == 55 for e in received)
    ), "no learned event"

    # reload
    client.send(P.cmd_reload())
    assert _wait(lambda: reload_calls == [1]), "reload not called"
    assert _wait(
        lambda: any(e.get("event") == P.EV_RELOADED and e.get("ok") for e in received)
    ), "no reloaded event"

    # get_state
    client.send(P.cmd_get_state())
    assert _wait(
        lambda: any(e.get("event") == P.EV_STATE for e in received)
    ), "no state event"
    state = next(e for e in received if e.get("event") == P.EV_STATE)
    assert state["mutes"] == {"slider2": True}

    # ping/pong
    client.send(P.cmd_ping())
    assert _wait(lambda: any(e.get("event") == P.EV_PONG for e in received)), "no pong"

    client.close()
    server.stop()
    assert not sock.exists(), "socket not cleaned up"
    print("OK ipc end-to-end:", len(received), "events received")


if __name__ == "__main__":
    run()
    print("\nIPC test passed.")
