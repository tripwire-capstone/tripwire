"""install.sh's write_codex_mcp: on AWS it writes Tripwire's MCP server into Codex's config.toml
itself (connect/install.sh explains why). Runs the function from the script in bash, against a
throwaway CODEX_HOME."""

import subprocess
import tomllib
from pathlib import Path

INSTALL_SCRIPT = Path(__file__).resolve().parent.parent / "tripwire" / "connect" / "install.sh"

SETTINGS = {
    "MCP_URL": "https://tripwire.example/tripwire/api/mcp",
    "MCP_CLIENT_ID": "mcp-client",
    "MCP_CALLBACK_PORT": "53682",
    "MCP_CODEX_CALLBACK_URL": "http://localhost:53682/callback/abc123",
}


def write_codex_mcp_function() -> str:
    script = INSTALL_SCRIPT.read_text()
    start = script.index("write_codex_mcp() {")
    return script[start:script.index("\n}\n", start) + 3]


def run(codex_home: Path, **overrides) -> int:
    env = {"PATH": "/usr/bin:/bin", "CODEX_HOME": str(codex_home), **SETTINGS, **overrides}
    command = f"set -euo pipefail\n{write_codex_mcp_function()}\nwrite_codex_mcp"
    return subprocess.run(["bash", "-c", command], env=env).returncode


def test_codex_config_gets_the_server_with_its_login_settings(tmp_path):
    assert run(tmp_path) == 0
    config = tomllib.loads((tmp_path / "config.toml").read_text())
    server = config["mcp_servers"]["tripwire"]
    assert server["url"] == SETTINGS["MCP_URL"]
    assert server["scopes"] == ["openid", "email"]   # no custom scope: Cognito would refuse it with `resource`
    assert server["oauth"] == {"client_id": "mcp-client", "callback_port": 53682,
                               "callback_url": "http://localhost:53682/callback/abc123"}


def test_codex_config_keeps_what_was_there(tmp_path):
    # No newline at the end on purpose: the new tables must still start on their own line
    (tmp_path / "config.toml").write_text('model = "o3"\n\n[mcp_servers.other]\nurl = "https://other.example/mcp"')
    assert run(tmp_path) == 0
    config = tomllib.loads((tmp_path / "config.toml").read_text())
    assert config["model"] == "o3"
    assert set(config["mcp_servers"]) == {"other", "tripwire"}


def test_codex_config_is_not_written_twice(tmp_path):
    # As if `codex mcp remove tripwire` had failed: a second copy would make the file invalid TOML
    assert run(tmp_path) == 0
    before = (tmp_path / "config.toml").read_text()
    assert run(tmp_path) != 0
    assert (tmp_path / "config.toml").read_text() == before
    tomllib.loads(before)


def test_codex_config_refuses_values_that_would_break_the_toml(tmp_path):
    assert run(tmp_path, MCP_CLIENT_ID='bad"id') != 0
    assert run(tmp_path, MCP_CALLBACK_PORT="53682; rm") != 0
    assert not (tmp_path / "config.toml").exists()
