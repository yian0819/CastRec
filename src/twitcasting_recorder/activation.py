"""User-only Qt pipe. The data lock elects the sole listener."""
import hashlib
import os
import time
from PySide6.QtCore import QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def endpoint(data):
    identity = os.path.normcase(str(data.resolve()))
    if os.name == "nt":
        import ctypes
        buffer = ctypes.create_unicode_buffer(257)
        size = ctypes.c_ulong(len(buffer))
        if not ctypes.windll.advapi32.GetUserNameW(buffer, ctypes.byref(size)):
            raise OSError("Windows identity unavailable")
        identity += "|" + buffer.value + "|" + os.environ.get("USERDOMAIN", "")
    return "CastRec-" + hashlib.sha256(identity.encode()).hexdigest()


def request_restore(data):
    # Called by the configuration worker. Allow the lock owner time to bind.
    name = endpoint(data)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        sock = QLocalSocket()
        sock.connectToServer(name)
        if sock.waitForConnected(250):
            sock.write(b"SHOW")
            sock.flush()
            if sock.waitForReadyRead(1500):
                return bytes(sock.readAll()) == b"OK"
        sock.abort()
        time.sleep(.1)
    return False


class ActivationServer(QLocalServer):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.pending = False
        self.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.newConnection.connect(self.accept_requests)

    def bind(self, data):
        name = endpoint(data)
        if self.serverName() != name:
            self.close()
            if not self.listen(name):
                self.window.status.setText(self.window.t("instance_busy"))

    def accept_requests(self):
        while self.hasPendingConnections():
            client = self.nextPendingConnection()
            client.setReadBufferSize(8)
            client.disconnected.connect(client.deleteLater)
            timer = QTimer(client)
            timer.setSingleShot(True)
            timer.timeout.connect(client.abort)
            timer.start(2500)
            client.readyRead.connect(lambda c=client: self.respond(c))
            if client.bytesAvailable():
                self.respond(client)

    def respond(self, client):
        if client.bytesAvailable() < 4:
            return
        ok = bytes(client.readAll()) == b"SHOW" and not self.window._closing
        if ok:
            if self.window.config:
                self.window.integration.restore()
            else:
                self.pending = True
        client.write(b"OK" if ok else b"BUSY")
        client.disconnectFromServer()
