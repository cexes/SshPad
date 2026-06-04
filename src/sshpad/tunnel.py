import logging
import select
import socket
import threading
from typing import Optional

import paramiko

logger = logging.getLogger(__name__)


class LocalForwardTunnel:
    def __init__(
        self,
        transport: paramiko.Transport,
        remote_host: str,
        remote_port: int,
        local_port: int = 0,
    ):
        self.transport = transport
        self.remote_host = remote_host
        self.remote_port = remote_port
        self.local_port = local_port
        self._server: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._bound_port = 0

    def start(self) -> int:
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", self.local_port))
        self._server.listen(20)
        self._bound_port = self._server.getsockname()[1]

        self._running = True
        self._thread = threading.Thread(target=self._forward, daemon=True)
        self._thread.start()
        return self._bound_port

    def _forward(self) -> None:
        while self._running:
            try:
                readable, _, _ = select.select([self._server], [], [], 1.0)
                if not readable:
                    continue

                client_sock, client_addr = self._server.accept()
                channel = self.transport.open_channel(
                    "direct-tcpip",
                    (self.remote_host, self.remote_port),
                    client_addr,
                )
                threading.Thread(
                    target=self._relay,
                    args=(client_sock, channel),
                    daemon=True,
                ).start()
            except OSError:
                if self._running:
                    logger.exception("Tunnel socket error")
            except Exception:
                if self._running:
                    logger.exception("Tunnel forwarding error")

    @staticmethod
    def _relay(sock: socket.socket, channel: paramiko.Channel) -> None:
        try:
            while True:
                readable, _, _ = select.select([sock, channel], [], [], 5.0)
                if not readable:
                    continue
                if sock in readable:
                    data = sock.recv(8192)
                    if not data:
                        return
                    channel.sendall(data)
                if channel in readable:
                    data = channel.recv(8192)
                    if not data:
                        return
                    sock.sendall(data)
        except Exception:
            pass
        finally:
            try:
                sock.close()
            finally:
                channel.close()

    def stop(self) -> None:
        self._running = False
        if self._server:
            try:
                self._server.close()
            except Exception:
                pass
            self._server = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)

    @property
    def bound_port(self) -> int:
        return self._bound_port

    @property
    def is_running(self) -> bool:
        return self._running
