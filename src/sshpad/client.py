import logging
import os
import select
import shutil
import socket
import sys
import threading
import time
from dataclasses import dataclass
from typing import Optional

import paramiko

from sshpad.config import ServerProfile, SshEndpoint

logger = logging.getLogger(__name__)


@dataclass
class CommandResult:
    command: str
    exit_status: int
    stdout: str
    stderr: str


def _connect_kwargs(endpoint: SshEndpoint) -> dict:
    kwargs = {
        "hostname": endpoint.host,
        "port": endpoint.port,
        "username": endpoint.username,
        "timeout": 30,
        "look_for_keys": True,
        "allow_agent": True,
    }
    if endpoint.key_path:
        kwargs["pkey"] = _load_private_key(endpoint.key_path, endpoint.password)
        kwargs["look_for_keys"] = False
        kwargs["allow_agent"] = False
    elif endpoint.password:
        kwargs["password"] = endpoint.password
    return kwargs


def _load_private_key(key_path: str, passphrase: Optional[str] = None) -> paramiko.PKey:
    expanded_path = os.path.expanduser(key_path)
    key_classes = (
        paramiko.RSAKey,
        paramiko.ECDSAKey,
        paramiko.Ed25519Key,
    )
    errors: list[str] = []
    for key_class in key_classes:
        try:
            return key_class.from_private_key_file(expanded_path, password=passphrase)
        except paramiko.PasswordRequiredException:
            raise
        except paramiko.SSHException as exc:
            errors.append(f"{key_class.__name__}: {exc}")
    raise paramiko.SSHException(
        f"Unable to load private key '{expanded_path}'. Tried RSA, ECDSA and Ed25519. "
        + " | ".join(errors)
    )


class SshConnection:
    def __init__(self, profile: ServerProfile):
        self.profile = profile
        self._jump_client: Optional[paramiko.SSHClient] = None
        self._client: Optional[paramiko.SSHClient] = None
        self._jump_channel: Optional[paramiko.Channel] = None
        self._connected = False

    def connect(self) -> None:
        if self.profile.jump.enabled:
            self._connect_via_jump()
        else:
            self._client = self._new_client()
            self._client.connect(**_connect_kwargs(self.profile.target))

        self._connected = True

    def _connect_via_jump(self) -> None:
        self._jump_client = self._new_client()
        self._jump_client.connect(**_connect_kwargs(self.profile.jump))

        jump_transport = self._jump_client.get_transport()
        if jump_transport is None or not jump_transport.is_active():
            raise RuntimeError("Jump server transport is not active")

        self._jump_channel = jump_transport.open_channel(
            "direct-tcpip",
            (self.profile.target.host, self.profile.target.port),
            ("127.0.0.1", 0),
        )

        self._client = self._new_client()
        kwargs = _connect_kwargs(self.profile.target)
        kwargs.pop("hostname", None)
        kwargs.pop("port", None)
        self._client.connect(
            hostname=self.profile.target.host,
            port=self.profile.target.port,
            sock=self._jump_channel,
            **kwargs,
        )

    @staticmethod
    def _new_client() -> paramiko.SSHClient:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        return client

    def open_shell(self) -> None:
        if not self._client:
            raise RuntimeError("Not connected")

        channel = self._client.invoke_shell(
            term=os.environ.get("TERM", "vt100"),
            width=shutil.get_terminal_size((100, 30)).columns,
            height=shutil.get_terminal_size((100, 30)).lines,
        )
        console_notice = (
            "\r\nConnected. Press Ctrl+] to leave the SSH shell and return to sshpad.\r\n"
        )
        sys.stdout.write(console_notice)
        sys.stdout.flush()

        if os.name == "nt":
            self._windows_shell(channel)
        else:
            self._posix_shell(channel)

    def _windows_shell(self, channel: paramiko.Channel) -> None:
        import msvcrt

        stop_event = threading.Event()

        def reader() -> None:
            while not stop_event.is_set() and not channel.closed:
                try:
                    if channel.recv_ready():
                        data = channel.recv(4096)
                        if not data:
                            break
                        sys.stdout.write(data.decode(errors="replace"))
                        sys.stdout.flush()
                    else:
                        stop_event.wait(0.03)
                except Exception:
                    break
            stop_event.set()

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()

        try:
            while not stop_event.is_set() and not channel.closed:
                if not msvcrt.kbhit():
                    stop_event.wait(0.03)
                    continue

                char = msvcrt.getwch()
                if char == "\x1d":
                    break
                if char == "\r":
                    channel.send("\n")
                elif char in ("\x00", "\xe0"):
                    msvcrt.getwch()
                else:
                    channel.send(char)
        finally:
            stop_event.set()
            channel.close()
            thread.join(timeout=2)

    def _posix_shell(self, channel: paramiko.Channel) -> None:
        import termios
        import tty

        oldtty = termios.tcgetattr(sys.stdin)
        try:
            tty.setraw(sys.stdin.fileno())
            tty.setcbreak(sys.stdin.fileno())
            channel.settimeout(0.0)

            while True:
                readable, _, _ = select.select([channel, sys.stdin], [], [])
                if channel in readable:
                    try:
                        data = channel.recv(4096)
                    except socket.timeout:
                        continue
                    if not data:
                        break
                    os.write(sys.stdout.fileno(), data)
                if sys.stdin in readable:
                    data = os.read(sys.stdin.fileno(), 1)
                    if data == b"\x1d":
                        break
                    if not data:
                        break
                    channel.send(data)
        finally:
            termios.tcsetattr(sys.stdin, termios.TCSADRAIN, oldtty)
            channel.close()

    def run_command(self, command: str, timeout: int = 60) -> CommandResult:
        if not self._client:
            raise RuntimeError("Not connected")
        if not command.strip():
            raise ValueError("Command must not be empty")
        if timeout <= 0:
            raise ValueError("Timeout must be greater than zero")

        stdin, stdout, stderr = self._client.exec_command(command, timeout=timeout)
        stdin.close()
        channel = stdout.channel
        started_at = time.monotonic()
        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []

        while not channel.exit_status_ready():
            if channel.recv_ready():
                stdout_chunks.append(channel.recv(4096))
            if channel.recv_stderr_ready():
                stderr_chunks.append(channel.recv_stderr(4096))
            if time.monotonic() - started_at > timeout:
                channel.close()
                raise TimeoutError(f"Command timed out after {timeout} seconds")
            time.sleep(0.05)

        while channel.recv_ready():
            stdout_chunks.append(channel.recv(4096))
        while channel.recv_stderr_ready():
            stderr_chunks.append(channel.recv_stderr(4096))

        return CommandResult(
            command=command,
            exit_status=channel.recv_exit_status(),
            stdout=b"".join(stdout_chunks).decode(errors="replace"),
            stderr=b"".join(stderr_chunks).decode(errors="replace"),
        )

    @property
    def transport(self) -> paramiko.Transport:
        if not self._client:
            raise RuntimeError("Not connected")
        transport = self._client.get_transport()
        if transport is None or not transport.is_active():
            raise RuntimeError("SSH transport is not active")
        return transport

    @property
    def is_connected(self) -> bool:
        if not self._connected or not self._client:
            return False
        transport = self._client.get_transport()
        return bool(transport and transport.is_active())

    def disconnect(self) -> None:
        self._connected = False
        if self._client:
            try:
                self._client.close()
            except Exception:
                logger.exception("Error closing SSH client")
            self._client = None
        if self._jump_channel:
            try:
                self._jump_channel.close()
            except Exception:
                pass
            self._jump_channel = None
        if self._jump_client:
            try:
                self._jump_client.close()
            except Exception:
                logger.exception("Error closing jump SSH client")
            self._jump_client = None
