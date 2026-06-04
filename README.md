# SshPad

Terminal SSH client inspired by the DataPad connection flow.

```text
        .-.
       |_:_|
      /(_Y_)\
     ( \/M\/ )
      '.`-'.'
        /|\
       /_|_\

   May the source be with you.
```

SshPad saves server profiles, connects to SSH servers directly or through an
SSH jump/intermediary server, opens interactive SSH shells, and starts local
TCP tunnels using the same `direct-tcpip` forwarding pattern used by DataPad.

## Install

```bash
cd SshPad
pip install -e .
```

## Run

```bash
sshpad
```

## Run as an MCP server

SshPad can also run as a stdio MCP server for LLM clients:

```bash
sshpad-mcp
```

Example MCP client configuration:

```json
{
  "mcpServers": {
    "sshpad": {
      "command": "sshpad-mcp"
    }
  }
}
```

MCP tools:

| Tool | Description |
| --- | --- |
| `list_connections` | List saved profiles without returning passwords |
| `get_connection` | Show one saved profile without returning passwords |
| `save_connection` | Create or update an SSH profile |
| `run_ssh_command` | Execute a command on a saved profile |
| `run_ssh_command_once` | Execute a command on an ad-hoc SSH connection without saving it |
| `start_ssh_tunnel` | Start a local TCP tunnel through a saved SSH profile |
| `list_ssh_tunnels` | List active tunnels and optionally stored tunnel history |
| `stop_ssh_tunnel` | Stop an active tunnel |

Remote command tools require an `approval_reason` argument. The MCP client is
expected to ask the person piloting the LLM to approve the tool call before it
is sent to SshPad. SshPad does not expose an unauthenticated network listener;
the MCP server runs over stdio and executes only approved tool calls received
from the local MCP client.

`start_ssh_tunnel` also requires `approval_reason`. Saved connections and
tunnel records are stored in `~/.sshpad/connections.db` using SQLite. Active
tunnels themselves are live sockets and SSH connections kept in memory by the
running `sshpad-mcp` process; if that process stops, the live tunnels stop too,
while their records remain available as history.

Set `SSHPAD_DB_PATH` to use a different SQLite database path.

## Commands

| Command | Description |
| --- | --- |
| `.connect` | Prompt for a server profile and connect |
| `.connect <name>` | Connect using a saved profile |
| `.shell` | Open an interactive shell on the connected server |
| `.tunnel <local_port> <remote_host> <remote_port>` | Start a local tunnel through the active SSH connection |
| `.tunnels` | List active tunnels |
| `.stoptunnel <id>` | Stop one tunnel |
| `.disconnect` | Disconnect and stop tunnels |
| `.save <name>` | Save the current profile |
| `.list` | List saved profiles |
| `.delete <name>` | Delete a saved profile |
| `.clear` | Clear the terminal screen |
| `.help` | Show command help |
| `.exit` / `.quit` | Exit |

Interactive input is persisted to `~/.sshpad/history.txt` between sessions.
While connected, the SSH shell uses `Ctrl+]` to return to the SshPad prompt.

## Connection Model

When a jump server is enabled, SshPad first logs in to the intermediary server
and opens a `direct-tcpip` channel from that server to the target SSH host.
The final SSH login then uses that channel as its socket. Local tunnels reuse
the connected target server transport and forward `127.0.0.1:<local_port>` to
the requested remote host and port.

Saved profiles and tunnel records are stored in `~/.sshpad/connections.db`.
