from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from sshpad.client import SshConnection
from sshpad.config import JumpConfig, ServerProfile, SshEndpoint
from sshpad.store import ConnectionStore
from sshpad.tunnel import LocalForwardTunnel

mcp = FastMCP("SshPad")
store = ConnectionStore()


@dataclass
class ActiveTunnel:
    id: int
    name: str
    profile_name: str
    remote_host: str
    remote_port: int
    requested_local_port: int
    bound_local_port: int
    connection: SshConnection
    tunnel: LocalForwardTunnel


active_tunnels: dict[int, ActiveTunnel] = {}


def _profile_to_public_dict(profile: ServerProfile) -> dict[str, Any]:
    return {
        "name": profile.name,
        "target": {
            "host": profile.target.host,
            "port": profile.target.port,
            "username": profile.target.username,
            "key_path": profile.target.key_path,
            "has_password": bool(profile.target.password),
        },
        "jump": {
            "enabled": profile.jump.enabled,
            "host": profile.jump.host,
            "port": profile.jump.port,
            "username": profile.jump.username,
            "key_path": profile.jump.key_path,
            "has_password": bool(profile.jump.password),
        },
    }


def _build_profile(
    name: str,
    target_host: str,
    target_username: str,
    target_port: int = 22,
    target_key_path: Optional[str] = None,
    target_password: Optional[str] = None,
    jump_enabled: bool = False,
    jump_host: str = "",
    jump_username: str = "",
    jump_port: int = 22,
    jump_key_path: Optional[str] = None,
    jump_password: Optional[str] = None,
) -> ServerProfile:
    if not name.strip():
        raise ValueError("Profile name is required")
    if not target_host.strip():
        raise ValueError("Target host is required")
    if not target_username.strip():
        raise ValueError("Target username is required")
    if jump_enabled and (not jump_host.strip() or not jump_username.strip()):
        raise ValueError("Jump host and jump username are required when jump is enabled")

    return ServerProfile(
        name=name.strip(),
        target=SshEndpoint(
            host=target_host.strip(),
            port=target_port,
            username=target_username.strip(),
            key_path=target_key_path,
            password=target_password,
        ),
        jump=JumpConfig(
            enabled=jump_enabled,
            host=jump_host.strip(),
            port=jump_port,
            username=jump_username.strip(),
            key_path=jump_key_path,
            password=jump_password,
        ),
    )


def _active_tunnel_to_dict(active_tunnel: ActiveTunnel) -> dict[str, Any]:
    return {
        "id": active_tunnel.id,
        "name": active_tunnel.name,
        "profile_name": active_tunnel.profile_name,
        "local": f"127.0.0.1:{active_tunnel.bound_local_port}",
        "remote": f"{active_tunnel.remote_host}:{active_tunnel.remote_port}",
        "requested_local_port": active_tunnel.requested_local_port,
        "bound_local_port": active_tunnel.bound_local_port,
        "remote_host": active_tunnel.remote_host,
        "remote_port": active_tunnel.remote_port,
        "is_running": active_tunnel.tunnel.is_running,
    }


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    structured_output=True,
)
def list_connections() -> dict[str, Any]:
    """List saved SSH connection profiles without returning stored passwords."""
    return {"connections": store.list_all()}


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    structured_output=True,
)
def get_connection(name: str) -> dict[str, Any]:
    """Get one saved SSH connection profile without returning stored passwords."""
    profile = store.load(name)
    if profile is None:
        raise ValueError(f"Profile '{name}' not found")
    return {"connection": _profile_to_public_dict(profile)}


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    structured_output=True,
)
def save_connection(
    name: str,
    target_host: str,
    target_username: str,
    target_port: int = 22,
    target_key_path: Optional[str] = None,
    target_password: Optional[str] = None,
    jump_enabled: bool = False,
    jump_host: str = "",
    jump_username: str = "",
    jump_port: int = 22,
    jump_key_path: Optional[str] = None,
    jump_password: Optional[str] = None,
) -> dict[str, Any]:
    """
    Create or update a saved SSH profile.

    This tool only stores a profile after the MCP client/operator approves the
    tool call. Passwords are accepted for compatibility with the CLI store but
    are never returned by read tools.
    """
    profile = _build_profile(
        name=name,
        target_host=target_host,
        target_username=target_username,
        target_port=target_port,
        target_key_path=target_key_path,
        target_password=target_password,
        jump_enabled=jump_enabled,
        jump_host=jump_host,
        jump_username=jump_username,
        jump_port=jump_port,
        jump_key_path=jump_key_path,
        jump_password=jump_password,
    )
    store.save(profile)
    return {"saved": True, "connection": _profile_to_public_dict(profile)}


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True),
    structured_output=True,
)
def run_ssh_command(
    profile_name: str,
    command: str,
    timeout: int = 60,
    approval_reason: str = "",
) -> dict[str, Any]:
    """
    Execute a command on a saved SSH profile after MCP operator approval.

    The MCP client is expected to request approval from the person piloting the
    LLM before invoking this tool. The approval_reason is required so the
    operator can see why the command is being run.
    """
    profile = store.load(profile_name)
    if profile is None:
        raise ValueError(f"Profile '{profile_name}' not found")
    if not approval_reason.strip():
        raise ValueError("approval_reason is required for remote command execution")

    connection = SshConnection(profile)
    try:
        connection.connect()
        result = connection.run_command(command, timeout=timeout)
        return {
            "profile_name": profile_name,
            "target": f"{profile.target.username}@{profile.target.host}:{profile.target.port}",
            "approval_reason": approval_reason,
            "command": result.command,
            "exit_status": result.exit_status,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
    finally:
        connection.disconnect()


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True),
    structured_output=True,
)
def run_ssh_command_once(
    target_host: str,
    target_username: str,
    command: str,
    target_port: int = 22,
    target_key_path: Optional[str] = None,
    target_password: Optional[str] = None,
    jump_enabled: bool = False,
    jump_host: str = "",
    jump_username: str = "",
    jump_port: int = 22,
    jump_key_path: Optional[str] = None,
    jump_password: Optional[str] = None,
    timeout: int = 60,
    approval_reason: str = "",
) -> dict[str, Any]:
    """
    Execute a command against an ad-hoc SSH connection without saving it.

    The MCP client is expected to request approval from the person piloting the
    LLM before invoking this tool.
    """
    if not approval_reason.strip():
        raise ValueError("approval_reason is required for remote command execution")

    profile = _build_profile(
        name="adhoc",
        target_host=target_host,
        target_username=target_username,
        target_port=target_port,
        target_key_path=target_key_path,
        target_password=target_password,
        jump_enabled=jump_enabled,
        jump_host=jump_host,
        jump_username=jump_username,
        jump_port=jump_port,
        jump_key_path=jump_key_path,
        jump_password=jump_password,
    )

    connection = SshConnection(profile)
    try:
        connection.connect()
        result = connection.run_command(command, timeout=timeout)
        return {
            "target": f"{profile.target.username}@{profile.target.host}:{profile.target.port}",
            "approval_reason": approval_reason,
            "command": result.command,
            "exit_status": result.exit_status,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
    finally:
        connection.disconnect()


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True),
    structured_output=True,
)
def start_ssh_tunnel(
    profile_name: str,
    remote_host: str,
    remote_port: int,
    local_port: int = 0,
    name: str = "",
    approval_reason: str = "",
) -> dict[str, Any]:
    """
    Start a local TCP tunnel through a saved SSH profile.

    The tunnel stays active while this sshpad-mcp process is running or until
    stop_ssh_tunnel is called. Metadata is stored in SQLite; the live socket,
    SSH connection and forwarding thread are kept in memory.
    """
    if not approval_reason.strip():
        raise ValueError("approval_reason is required for SSH tunnel creation")
    if not remote_host.strip():
        raise ValueError("remote_host is required")
    if remote_port <= 0:
        raise ValueError("remote_port must be greater than zero")
    if local_port < 0:
        raise ValueError("local_port must be zero or greater")

    profile = store.load(profile_name)
    if profile is None:
        raise ValueError(f"Profile '{profile_name}' not found")

    connection = SshConnection(profile)
    tunnel: Optional[LocalForwardTunnel] = None
    tunnel_id: Optional[int] = None
    try:
        connection.connect()
        tunnel = LocalForwardTunnel(connection.transport, remote_host.strip(), remote_port, local_port)
        bound_port = tunnel.start()
        tunnel_id = store.save_tunnel(
            profile_name=profile_name,
            remote_host=remote_host.strip(),
            remote_port=remote_port,
            requested_local_port=local_port,
            bound_local_port=bound_port,
            name=name.strip(),
            approval_reason=approval_reason,
        )
        active_tunnels[tunnel_id] = ActiveTunnel(
            id=tunnel_id,
            name=name.strip(),
            profile_name=profile_name,
            remote_host=remote_host.strip(),
            remote_port=remote_port,
            requested_local_port=local_port,
            bound_local_port=bound_port,
            connection=connection,
            tunnel=tunnel,
        )
        return {
            "started": True,
            "tunnel": _active_tunnel_to_dict(active_tunnels[tunnel_id]),
            "approval_reason": approval_reason,
        }
    except Exception:
        if tunnel is not None:
            tunnel.stop()
        connection.disconnect()
        if tunnel_id is not None:
            store.mark_tunnel_stopped(tunnel_id)
        raise


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    structured_output=True,
)
def list_ssh_tunnels(include_history: bool = False) -> dict[str, Any]:
    """
    List SSH tunnels managed by this MCP process.

    Active tunnels are sourced from memory. When include_history is true,
    persisted tunnel records from SQLite are returned as well.
    """
    active = [_active_tunnel_to_dict(tunnel) for tunnel in active_tunnels.values()]
    response: dict[str, Any] = {"active_tunnels": active}
    if include_history:
        response["stored_tunnels"] = store.list_tunnels(active_only=False)
    return response


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True),
    structured_output=True,
)
def stop_ssh_tunnel(tunnel_id: int) -> dict[str, Any]:
    """
    Stop an active SSH tunnel created by start_ssh_tunnel.

    This closes the local listener, forwarding thread and SSH connection, then
    marks the persisted SQLite tunnel record as stopped.
    """
    active_tunnel = active_tunnels.pop(tunnel_id, None)
    if active_tunnel is None:
        marked = store.mark_tunnel_stopped(tunnel_id)
        if marked:
            return {"stopped": False, "tunnel_id": tunnel_id, "message": "Tunnel was not active in memory"}
        raise ValueError(f"Tunnel #{tunnel_id} not found")

    active_tunnel.tunnel.stop()
    active_tunnel.connection.disconnect()
    store.mark_tunnel_stopped(tunnel_id)
    return {"stopped": True, "tunnel_id": tunnel_id}


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
