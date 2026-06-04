import logging
import sys
from pathlib import Path
from typing import Optional

from prompt_toolkit import PromptSession
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.completion import WordCompleter
from prompt_toolkit.history import FileHistory
from prompt_toolkit.styles import Style
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table
from rich.text import Text

from sshpad.client import SshConnection
from sshpad.config import JumpConfig, ServerProfile, SshEndpoint
from sshpad.store import ConnectionStore
from sshpad.tunnel import LocalForwardTunnel

console = Console()

META_COMMANDS = [
    ".help",
    ".connect",
    ".disconnect",
    ".shell",
    ".tunnel",
    ".tunnels",
    ".stoptunnel",
    ".save",
    ".list",
    ".delete",
    ".clear",
    ".exit",
    ".quit",
]


class SshPadCLI:
    def __init__(self):
        self.store = ConnectionStore()
        self.profile: Optional[ServerProfile] = None
        self.connection: Optional[SshConnection] = None
        self.tunnels: dict[int, LocalForwardTunnel] = {}
        self._next_tunnel_id = 1

        history_file = Path.home() / ".sshpad" / "history.txt"
        history_file.parent.mkdir(parents=True, exist_ok=True)

        self.session = PromptSession(
            history=FileHistory(str(history_file)),
            auto_suggest=AutoSuggestFromHistory(),
            completer=WordCompleter(META_COMMANDS, ignore_case=True),
            style=Style.from_dict({"prompt": "ansicyan bold"}),
        )

    def run(self) -> None:
        self._print_banner()
        while True:
            try:
                user_input = self.session.prompt(self._prompt()).strip()
                if not user_input:
                    continue
                if not user_input.startswith("."):
                    console.print("[yellow]Use .shell to open the interactive SSH session.[/yellow]")
                    continue
                self._handle_command(user_input)
            except KeyboardInterrupt:
                console.print()
            except EOFError:
                self._exit()

    def _print_banner(self) -> None:
        banner = Text()
        banner.append("SshPad", style="bold cyan")
        banner.append(" - SSH client with jump server and tunneling\n", style="cyan")
        banner.append("Type ", style="dim")
        banner.append(".help", style="bold green")
        banner.append(" for commands", style="dim")
        console.print(Panel(banner, border_style="cyan"))

    def _prompt(self) -> str:
        if self.connection and self.connection.is_connected and self.profile:
            jump = " via jump" if self.profile.jump.enabled else ""
            return f"[{self.profile.target.username}@{self.profile.target.host}{jump}] sshpad> "
        return "sshpad> "

    def _handle_command(self, command: str) -> None:
        parts = command.split()
        cmd = parts[0].lower()
        args = parts[1:]

        handlers = {
            ".help": self._cmd_help,
            ".connect": lambda: self._cmd_connect(args[0] if args else ""),
            ".disconnect": self._cmd_disconnect,
            ".shell": self._cmd_shell,
            ".tunnel": lambda: self._cmd_tunnel(args),
            ".tunnels": self._cmd_tunnels,
            ".stoptunnel": lambda: self._cmd_stop_tunnel(args),
            ".save": lambda: self._cmd_save(args[0] if args else ""),
            ".list": self._cmd_list,
            ".delete": lambda: self._cmd_delete(args[0] if args else ""),
            ".clear": lambda: console.clear(),
            ".exit": self._exit,
            ".quit": self._exit,
        }
        handler = handlers.get(cmd)
        if handler is None:
            console.print(f"[red]Unknown command: {cmd}[/red]")
            return
        handler()

    def _cmd_help(self) -> None:
        console.print(
            Panel(
                """
[bold cyan]Commands[/bold cyan]
  [green].connect[/green]                  Connect to a server interactively
  [green].connect <name>[/green]           Connect using a saved profile
  [green].shell[/green]                    Open SSH shell; Ctrl+] returns to sshpad
  [green].tunnel <local> <host> <port>[/green]  Forward local port through active SSH
  [green].tunnels[/green]                  List active tunnels
  [green].stoptunnel <id>[/green]          Stop a tunnel
  [green].disconnect[/green]               Disconnect and stop tunnels
  [green].save <name>[/green]              Save current profile
  [green].list[/green]                     List saved profiles
  [green].delete <name>[/green]            Delete a saved profile
  [green].exit[/green] / [green].quit[/green]            Exit
""",
                title="Help",
                border_style="cyan",
            )
        )

    def _cmd_connect(self, name: str = "") -> None:
        if self.connection and self.connection.is_connected:
            console.print("[yellow]Already connected. Use .disconnect first.[/yellow]")
            return

        profile = self.store.load(name) if name else self._prompt_profile()
        if profile is None:
            console.print(f"[red]Profile '{name}' not found[/red]" if name else "[yellow]Cancelled[/yellow]")
            return

        connection = SshConnection(profile)

        try:
            label = f"{profile.target.username}@{profile.target.host}:{profile.target.port}"
            if profile.jump.enabled:
                label += f" via {profile.jump.username}@{profile.jump.host}:{profile.jump.port}"
            console.print(f"[cyan]Connecting to {label}...[/cyan]")
            connection.connect()
        except Exception as exc:
            console.print(f"[red]SSH connection failed: {exc}[/red]")
            connection.disconnect()
            return

        self.profile = profile
        self.connection = connection
        console.print("[green]Connected[/green]")

        if not name:
            try:
                self.store.save(profile)
                console.print(f"[green]Profile saved as '{profile.name}'[/green]")
            except Exception as exc:
                console.print(f"[yellow]Could not save profile: {exc}[/yellow]")

    def _prompt_profile(self) -> Optional[ServerProfile]:
        console.print("\n[bold cyan]Target SSH Server[/bold cyan]")
        target_host = Prompt.ask("Target host", default="")
        if not target_host:
            return None
        target = SshEndpoint(
            host=target_host,
            port=int(Prompt.ask("Target port", default="22")),
            username=Prompt.ask("Target username", default=""),
            key_path=Prompt.ask("Target key path", default="") or None,
            password=Prompt.ask("Target password", password=True, default="") or None,
        )

        console.print("\n[bold cyan]Jump Server / Intermediary (optional)[/bold cyan]")
        jump_host = Prompt.ask("Jump host", default="")
        jump = JumpConfig()
        if jump_host:
            jump.enabled = True
            jump.host = jump_host
            jump.port = int(Prompt.ask("Jump port", default="22"))
            jump.username = Prompt.ask("Jump username", default="")
            jump.key_path = Prompt.ask("Jump key path", default="") or None
            jump.password = Prompt.ask("Jump password", password=True, default="") or None

        default_name = f"{target.username}@{target.host}"
        name = Prompt.ask("Profile name", default=default_name)
        return ServerProfile(name=name, target=target, jump=jump)

    def _cmd_shell(self) -> None:
        if not self._check_connection():
            return
        try:
            self.connection.open_shell()
            console.print("\n[cyan]Returned to sshpad[/cyan]")
        except Exception as exc:
            console.print(f"[red]Shell failed: {exc}[/red]")

    def _cmd_tunnel(self, args: list[str]) -> None:
        if not self._check_connection():
            return
        if len(args) != 3:
            console.print("[red]Usage: .tunnel <local_port> <remote_host> <remote_port>[/red]")
            return

        try:
            local_port = int(args[0])
            remote_host = args[1]
            remote_port = int(args[2])
            tunnel = LocalForwardTunnel(self.connection.transport, remote_host, remote_port, local_port)
            bound_port = tunnel.start()
        except Exception as exc:
            console.print(f"[red]Tunnel failed: {exc}[/red]")
            return

        tunnel_id = self._next_tunnel_id
        self._next_tunnel_id += 1
        self.tunnels[tunnel_id] = tunnel
        console.print(
            f"[green]Tunnel #{tunnel_id}: 127.0.0.1:{bound_port} -> {remote_host}:{remote_port}[/green]"
        )

    def _cmd_tunnels(self) -> None:
        if not self.tunnels:
            console.print("[yellow]No active tunnels[/yellow]")
            return

        table = Table(title="Active Tunnels", border_style="cyan")
        table.add_column("ID", style="dim")
        table.add_column("Local")
        table.add_column("Remote")
        for tunnel_id, tunnel in self.tunnels.items():
            table.add_row(
                str(tunnel_id),
                f"127.0.0.1:{tunnel.bound_port}",
                f"{tunnel.remote_host}:{tunnel.remote_port}",
            )
        console.print(table)

    def _cmd_stop_tunnel(self, args: list[str]) -> None:
        if len(args) != 1:
            console.print("[red]Usage: .stoptunnel <id>[/red]")
            return
        try:
            tunnel_id = int(args[0])
        except ValueError:
            console.print("[red]Tunnel id must be a number[/red]")
            return

        tunnel = self.tunnels.pop(tunnel_id, None)
        if tunnel is None:
            console.print(f"[red]Tunnel #{tunnel_id} not found[/red]")
            return
        tunnel.stop()
        console.print(f"[green]Tunnel #{tunnel_id} stopped[/green]")

    def _cmd_disconnect(self) -> None:
        self._disconnect()
        console.print("[green]Disconnected[/green]")

    def _cmd_save(self, name: str) -> None:
        if not self.profile:
            console.print("[red]No current profile to save[/red]")
            return
        if name:
            self.profile.name = name
        self.store.save(self.profile)
        console.print(f"[green]Profile '{self.profile.name}' saved[/green]")

    def _cmd_list(self) -> None:
        rows = self.store.list_all()
        if not rows:
            console.print("[yellow]No saved profiles[/yellow]")
            return

        table = Table(title="Saved Profiles", border_style="cyan")
        table.add_column("#", style="dim")
        table.add_column("Name", style="green")
        table.add_column("Target")
        table.add_column("Jump")
        for index, row in enumerate(rows, 1):
            jump = row["jump_host"] if row["jump_enabled"] else "No"
            target = f'{row["target_username"]}@{row["target_host"]}:{row["target_port"]}'
            table.add_row(str(index), row["name"], target, jump)
        console.print(table)

    def _cmd_delete(self, name: str) -> None:
        if not name:
            console.print("[red]Usage: .delete <name>[/red]")
            return
        if Confirm.ask(f"Delete profile '{name}'?"):
            if self.store.delete(name):
                console.print(f"[green]Profile '{name}' deleted[/green]")
            else:
                console.print(f"[red]Profile '{name}' not found[/red]")

    def _disconnect(self) -> None:
        for tunnel in list(self.tunnels.values()):
            tunnel.stop()
        self.tunnels.clear()
        if self.connection:
            self.connection.disconnect()
        self.connection = None
        self.profile = None

    def _check_connection(self) -> bool:
        if not self.connection or not self.connection.is_connected:
            console.print("[red]Not connected. Use .connect first.[/red]")
            return False
        return True

    def _exit(self) -> None:
        self._disconnect()
        console.print("\n[green]Goodbye![/green]")
        sys.exit(0)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    SshPadCLI().run()


if __name__ == "__main__":
    main()
