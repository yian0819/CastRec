"""Authenticated, instance-scoped loopback stop control."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import socket
import socketserver
import threading
import uuid
from pathlib import Path

CONTROL_FILE = ".recorder-control.json"


def _read_message(stream):
    line = stream.readline(4097)
    if len(line) > 4096 or not line.endswith(b"\n"):
        raise ValueError("Invalid control message")
    return json.loads(line)


def _send(stream, message):
    stream.write(json.dumps(message).encode("utf-8") + b"\n")
    stream.flush()


class ControlServer:
    def __init__(self, data_dir: Path, stop):
        self.path = Path(data_dir) / CONTROL_FILE
        self.instance = uuid.uuid4().hex
        self.token = secrets.token_hex(32)
        self.stop = stop
        self.requested = threading.Event()
        self.response_done = threading.Event()
        self._operation = threading.Lock()
        self._closed = False
        self._close_lock = threading.Lock()
        owner = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.request.settimeout(5)
                accepted = False
                try:
                    message = _read_message(self.rfile)
                    if (not isinstance(message, dict) or message.get("command") != "STOP"
                        or not isinstance(message.get("token"), str)
                        or not isinstance(message.get("instance"), str)
                        or not hmac.compare_digest(message["token"], owner.token)
                        or not hmac.compare_digest(message["instance"], owner.instance)):
                        _send(self.wfile, {"state": "REJECTED"})
                        return
                    timeout = message.get("timeout", 30)
                    if type(timeout) not in (int, float) or not 1 <= timeout <= 300:
                        _send(self.wfile, {"state": "REJECTED"})
                        return
                    _send(self.wfile, {"state": "ACCEPTED"})
                    accepted = True
                    self.request.settimeout(timeout + 10)
                    owner.requested.set()
                    with owner._operation:
                        try:
                            stopped = owner.stop(timeout=timeout)
                            state = "STOPPED" if stopped else "TIMEOUT"
                        except Exception:
                            state = "FAILED"
                    _send(self.wfile, {"state": state})
                except (OSError, ValueError, TypeError):
                    pass
                finally:
                    if accepted:
                        owner.response_done.set()

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = False
            daemon_threads = True
            block_on_close = False

        self.server = Server(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.05),
                                       daemon=True, name="local-control")

    def start(self):
        temporary = self.path.with_name(self.path.name + "." + self.instance + ".tmp")
        try:
            with temporary.open("x", encoding="utf-8") as file:
                json.dump({"instance": self.instance, "token": self.token,
                           "port": self.server.server_address[1]}, file)
            os.replace(temporary, self.path)
            self.thread.start()
        except Exception:
            self.server.server_close()
            temporary.unlink(missing_ok=True)
            raise

    def close(self):
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(2)
            try:
                if json.loads(self.path.read_text(encoding="utf-8")).get("instance") == self.instance:
                    self.path.unlink()
            except (OSError, ValueError):
                pass


def request_stop(data_dir: Path, timeout=30, on_accepted=None) -> str:
    try:
        descriptor = json.loads((Path(data_dir) / CONTROL_FILE).read_text(encoding="utf-8"))
        port, instance, token = descriptor["port"], descriptor["instance"], descriptor["token"]
        if type(port) is not int or not 1 <= port <= 65535 or not isinstance(instance, str) or not isinstance(token, str):
            return "FAILED"
    except FileNotFoundError:
        return "NOT_RUNNING"
    except (OSError, ValueError, TypeError, KeyError):
        return "FAILED"
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
            connection.settimeout(timeout + 10)
            with connection.makefile("rwb") as stream:
                _send(stream, {"command": "STOP", "instance": instance, "token": token, "timeout": timeout})
                accepted = _read_message(stream).get("state")
                if accepted != "ACCEPTED":
                    return "STALE" if accepted == "REJECTED" else "FAILED"
                if on_accepted:
                    on_accepted()
                return _read_message(stream).get("state", "FAILED")
    except (OSError, ValueError, TypeError):
        return "FAILED"
