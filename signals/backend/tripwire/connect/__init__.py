"""Connecting an agent's code to Tripwire from a coding agent's folder, like Laminar's
`npx lmnr-cli setup` and Raindrop's install script:

    curl -fsSL https://<deploy>/tripwire/api/connect/install | bash

    1. the person copies the project's settings from its setup page in Tripwire into .env
       themselves: nothing here hands out a key
    2. the script installs the skills (files.py, skills/) into Claude Code, Codex and Cursor, and
       registers Tripwire's MCP server (tripwire/mcp_server/, at /api/mcp) with them, once per
       computer
    3. /tripwire-setup in the coding agent adds tracing, and tells the person what to look for
       in Laminar after their first message

Every /api/connect/* route is public: a terminal or a coding agent can't get past Cognito, so the
load balancer lets /tripwire/api/connect/* through (infra/stack/tripwire.tf). None of it is
secret. Answers for the script are KEY=VALUE lines, so it needs no JSON tools.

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
