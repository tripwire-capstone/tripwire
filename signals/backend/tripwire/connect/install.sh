#!/usr/bin/env bash
# Connects the project in the current folder to Tripwire:
#
#   curl -fsSL __TRIPWIRE_URL__/api/connect/install | bash
#
#   1. signs you in: approve the code it shows in your browser, for the project to connect
#   2. writes that project's Laminar settings and ingest-only key to ./.env
#   3. installs Tripwire's skills (tripwire-setup, tripwire-investigate) into the coding agents it
#      finds (Claude Code, Codex, Cursor) and registers Tripwire's MCP server with them
#
# It doesn't change your code: run /tripwire-setup in your coding agent for that.

set -euo pipefail

TRIPWIRE_URL="__TRIPWIRE_URL__"
SKILLS="tripwire-setup tripwire-investigate"
ENV_FILE=".env"

# Colors only in a terminal, and never when NO_COLOR is set (https://no-color.org).
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
  BOLD=$'\033[1m' DIM=$'\033[2m' GREEN=$'\033[32m' YELLOW=$'\033[33m' RED=$'\033[31m' BLUE=$'\033[34m' RESET=$'\033[0m'
else
  BOLD="" DIM="" GREEN="" YELLOW="" RED="" BLUE="" RESET=""
fi
say() { printf '%s\n' "$*"; }
heading() { printf '%s◆%s %s%s%s\n\n' "$BLUE" "$RESET" "$BOLD" "$*" "$RESET"; }
ok() { printf '%s✓%s %s\n' "$GREEN" "$RESET" "$*"; }
warn() { printf '%s!%s %s\n' "$YELLOW" "$RESET" "$*"; }
detail() { printf '  %s\n' "$*"; }   # an indented line under the step above it
fail() { printf '%s✗%s Tripwire: %s\n' "$RED" "$RESET" "$*" >&2; exit 1; }
command -v curl >/dev/null || fail "needs curl."

# The server answers in KEY=VALUE lines. Only known names are kept, and values are taken as text,
# never run.
read_answer() {
  local key value
  while IFS='=' read -r key value; do
    case "$key" in
      STATUS|DEVICE_CODE|USER_CODE|VERIFY_URL|INTERVAL|EXPIRES_IN|MESSAGE|TRIPWIRE_PROJECT|MCP_URL|MCP_CLIENT_ID|MCP_CALLBACK_PORT|MCP_CODEX_CALLBACK_URL| \
      LMNR_PROJECT_API_KEY|LMNR_BASE_URL|LMNR_HTTP_PORT|LMNR_GRPC_PORT) printf -v "$key" '%s' "$value" ;;
    esac
  done
}

# ------------------------------------------------------------------ 1. sign in

read_answer < <(curl -fsS -X POST "$TRIPWIRE_URL/api/connect/sign-in") || fail "can't reach Tripwire at $TRIPWIRE_URL."
[ -n "${DEVICE_CODE:-}" ] || fail "Tripwire didn't start a sign-in."

say ""
heading "Connecting this folder to Tripwire"
detail "Approve this code in your browser, for the project to connect:  $BOLD$USER_CODE$RESET"
detail "$VERIFY_URL"
say ""
if command -v open >/dev/null; then open "$VERIFY_URL" >/dev/null 2>&1 || true
elif command -v xdg-open >/dev/null; then xdg-open "$VERIFY_URL" >/dev/null 2>&1 || true
fi

waited=0
STATUS=pending
while [ "$STATUS" = pending ]; do
  [ "$waited" -lt "$EXPIRES_IN" ] || fail "the code expired. Run the script again."
  sleep "$INTERVAL"
  waited=$((waited + INTERVAL))
  STATUS=""
  read_answer < <(curl -fsS -X POST --data-urlencode "device_code=$DEVICE_CODE" "$TRIPWIRE_URL/api/connect/sign-in/poll" || true)
  [ -n "$STATUS" ] || STATUS=pending   # a dropped request: ask again
done
case "$STATUS" in
  approved) ok "Signed in to Tripwire."; say "" ;;
  denied) fail "the code was denied in the browser." ;;
  *) fail "${MESSAGE:-the sign-in stopped ($STATUS).} Run the script again." ;;
esac

# ------------------------------------------------------------------ 2. the project's settings in .env

set_env() {   # set_env NAME VALUE: replace the line if it's there, else add it
  local tmp
  touch "$ENV_FILE"
  tmp="$(mktemp)"
  grep -v "^$1=" "$ENV_FILE" > "$tmp" || true
  printf '%s=%s\n' "$1" "$2" >> "$tmp"
  cat "$tmp" > "$ENV_FILE"
  rm -f "$tmp"
}
set_env LMNR_PROJECT_API_KEY "$LMNR_PROJECT_API_KEY"
set_env LMNR_BASE_URL "$LMNR_BASE_URL"
set_env LMNR_HTTP_PORT "$LMNR_HTTP_PORT"
set_env LMNR_GRPC_PORT "$LMNR_GRPC_PORT"
set_env TRIPWIRE_URL "$TRIPWIRE_URL"
set_env TRIPWIRE_PROJECT "$TRIPWIRE_PROJECT"
ok "Project settings written to ./$ENV_FILE"
say ""
if git rev-parse --is-inside-work-tree >/dev/null 2>&1 && ! git check-ignore -q "$ENV_FILE"; then
  warn "$ENV_FILE isn't git-ignored, and it holds a key. Add it to .gitignore."
  say ""
fi

# ------------------------------------------------------------------ 3. skills and MCP for coding agents

skills_dir="$(mktemp -d)"
trap 'rm -rf "$skills_dir"' EXIT
for skill in $SKILLS; do
  mkdir -p "$skills_dir/$skill"
  curl -fsS "$TRIPWIRE_URL/api/connect/skills/$skill.md" -o "$skills_dir/$skill/SKILL.md" \
    || fail "couldn't download the $skill skill."
  # The skill's other files (e.g. references/python.md), one path per line
  files="$(curl -fsS "$TRIPWIRE_URL/api/connect/skills/$skill/files")" \
    || fail "couldn't list the $skill skill's files."
  for path in $files; do
    case "$path" in /*|*..*) fail "the $skill skill lists an unexpected file: $path" ;; esac
    mkdir -p "$skills_dir/$skill/$(dirname "$path")"
    curl -fsS "$TRIPWIRE_URL/api/connect/skills/$skill/$path" -o "$skills_dir/$skill/$path" \
      || fail "couldn't download $path for the $skill skill."
  done
done

install_skills() {   # install_skills AGENT_SKILLS_DIR
  for skill in $SKILLS; do
    mkdir -p "$1/$skill"
    # Replace the folders the skill ships (e.g. references/), so a file dropped from it doesn't linger
    for sub in "$skills_dir/$skill"/*/; do
      if [ -d "$sub" ]; then rm -rf "$1/$skill/$(basename "$sub")"; fi
    done
    cp -R "$skills_dir/$skill/." "$1/$skill/"
  done
}

# On AWS the MCP server needs a Cognito login, and Cognito can't register clients on the fly, so
# Claude Code needs the MCP app client's ID and the port Cognito sends the browser back to. Locally
# (no login) the server sends neither.
claude_login=()
if [ -n "${MCP_CLIENT_ID:-}" ] && [ -n "${MCP_CALLBACK_PORT:-}" ]; then
  claude_login=(--client-id "$MCP_CLIENT_ID" --callback-port "$MCP_CALLBACK_PORT")
fi

# Codex on AWS: `codex mcp add --oauth-client-id` starts a login straight away, with a callback
# (127.0.0.1) and scopes Cognito refuses, so the server's settings go into Codex's config.toml here
# instead, and the person logs in afterwards with `codex mcp login tripwire`. Run after
# `codex mcp remove tripwire`, so the tables aren't there twice.
write_codex_mcp() {
  local config="${CODEX_HOME:-$HOME/.codex}/config.toml" value
  for value in "$MCP_URL" "$MCP_CLIENT_ID" "$MCP_CALLBACK_PORT" "$MCP_CODEX_CALLBACK_URL"; do
    case "$value" in *'"'*|*'\'*) return 1 ;; esac   # written inside TOML strings
  done
  case "$MCP_CALLBACK_PORT" in ''|*[!0-9]*) return 1 ;; esac
  mkdir -p "$(dirname "$config")"
  # If `codex mcp remove` didn't take the old entry out, a second copy would make the whole file
  # invalid TOML and break Codex
  if [ -f "$config" ] && grep -q '^[[:space:]]*\[mcp_servers\.tripwire[].]' "$config"; then return 1; fi
  if [ -s "$config" ] && [ -n "$(tail -c 1 "$config")" ]; then printf '\n' >> "$config"; fi
  cat >> "$config" <<TOML

[mcp_servers.tripwire]
url = "$MCP_URL"
scopes = ["openid", "email", "tripwire-mcp/read"]

[mcp_servers.tripwire.oauth]
client_id = "$MCP_CLIENT_ID"
callback_port = $MCP_CALLBACK_PORT
callback_url = "$MCP_CODEX_CALLBACK_URL"
TOML
}

found=""
todo=""   # MCP steps the person has to do by hand, shown after the summary
if command -v claude >/dev/null || [ -d "$HOME/.claude" ]; then
  install_skills "$HOME/.claude/skills"
  if command -v claude >/dev/null; then
    claude mcp remove tripwire -s user >/dev/null 2>&1 || true
    claude mcp add --scope user --transport http tripwire "$MCP_URL" ${claude_login[@]+"${claude_login[@]}"} >/dev/null 2>&1 \
      || todo="$todo|Claude Code: add the MCP server yourself: claude mcp add --scope user --transport http tripwire $MCP_URL ${claude_login[*]+${claude_login[*]}}"
    if [ -n "${MCP_CLIENT_ID:-}" ]; then
      todo="$todo|Claude Code: log in to Tripwire's MCP server once: run /mcp, pick tripwire, choose Authenticate"
    fi
  fi
  found="$found claude-code,"
fi
if command -v codex >/dev/null || [ -d "$HOME/.codex" ]; then
  install_skills "$HOME/.codex/skills"
  if command -v codex >/dev/null; then
    codex mcp remove tripwire >/dev/null 2>&1 || true
    if [ -n "${MCP_CLIENT_ID:-}" ] && [ -n "${MCP_CODEX_CALLBACK_URL:-}" ]; then
      if write_codex_mcp; then
        todo="$todo|Codex: log in to Tripwire's MCP server once: codex mcp login tripwire"
      else
        todo="$todo|Codex: couldn't add Tripwire's MCP server (an old tripwire entry is still in ${CODEX_HOME:-~/.codex}/config.toml?); see MCP.md (Codex on AWS) to add it yourself"
      fi
    else
      codex mcp add tripwire --url "$MCP_URL" >/dev/null 2>&1 \
        || todo="$todo|Codex: add the MCP server yourself: codex mcp add tripwire --url $MCP_URL"
    fi
  fi
  found="$found codex,"
fi
if [ -d "$HOME/.cursor" ]; then
  install_skills "$HOME/.cursor/skills"
  if [ -n "${MCP_CLIENT_ID:-}" ]; then
    # On AWS the MCP server needs a Cognito login that Cursor isn't set up for yet (MCP.md)
    todo="$todo|Cursor: Tripwire's MCP server doesn't work with Cursor on this deployment yet; the skills are installed"
  else
    todo="$todo|Cursor: add Tripwire's MCP server in Settings > MCP: $MCP_URL"
  fi
  found="$found cursor,"
fi

if [ -n "$found" ]; then
  agents="${found# }"
  ok "Tripwire is set up."
  detail "Agents:      ${agents%,}"
  detail "Settings:    written to ./$ENV_FILE (LMNR_*, TRIPWIRE_*)"
  detail "MCP server:  $MCP_URL"
  say ""
  if [ -n "$todo" ]; then
    old_ifs="$IFS"; IFS='|'
    for step in ${todo#|}; do warn "$step"; done
    IFS="$old_ifs"
    say ""
  fi
  say "${BOLD}Next steps:${RESET}"
  detail "Paste this into your AI coding agent:"
  say ""
  say "    Set up Tripwire tracing in this project using the tripwire-setup skill."
  say ""
  detail "Then watch traces arrive at $TRIPWIRE_URL/p/$TRIPWIRE_PROJECT/"
else
  warn "No coding agent found (Claude Code, Codex or Cursor)."
  detail "Skills:      $TRIPWIRE_URL/api/connect/skills/<name>.md ($SKILLS)"
  detail "MCP server:  $MCP_URL"
fi
