"""Connecting an agent's code to Tripwire from a coding agent's folder, like Laminar's
`npx lmnr-cli setup` and Raindrop's install script:

    curl -fsSL https://<deploy>/tripwire/api/connect/install | bash

    1. the script signs in: the person approves its code in the browser, for a project (sign_in.py)
    2. it writes the project's Laminar settings and ingest-only key to ./.env
    3. it installs the skills (files.py, skills/) into Claude Code, Codex and Cursor, and registers
       Tripwire's MCP server (tripwire/mcp_server/, at /api/mcp) with them
    4. /tripwire-setup in the coding agent adds tracing, then asks whether the SDK recorded a turn
       properly (sdk_check.py)

Every /api/connect/* route is public: a terminal or a coding agent can't get past Cognito, so the
load balancer lets /tripwire/api/connect/* through (infra/stack/tripwire.tf). Only the browser's side
of the sign-in (/api/sign-ins/*) needs a login. Answers for the script are KEY=VALUE lines, so it
needs no JSON tools.

Settings (env):
    TRIPWIRE_PUBLIC_URL   Tripwire's own address as people reach it (AWS: https://<domain>/tripwire/);
                          default: the address the request came in on (local development)
"""

import os
from pathlib import Path

from fastapi import Request
from fastapi.responses import PlainTextResponse

FILES = Path(__file__).resolve().parent


def public_url(request: Request) -> str:
    """Tripwire's address as people reach it, without a trailing slash."""
    configured = os.environ.get("TRIPWIRE_PUBLIC_URL", "").strip()
    if configured:
        return configured.rstrip("/")
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc))
    return f"{proto}://{host}{request.scope.get('root_path', '')}".rstrip("/")


def lines(**values) -> PlainTextResponse:
    """The script's answer format: KEY=VALUE, one per line."""
    return PlainTextResponse("".join(f"{key}={value}\n" for key, value in values.items() if value is not None))
