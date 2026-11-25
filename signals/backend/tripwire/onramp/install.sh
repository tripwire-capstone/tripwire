#!/usr/bin/env bash
# Connects the project in the current folder to Tripwire:
#
#   curl -fsSL __TRIPWIRE_URL__/api/onramp/install | bash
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

say() { printf '%s\n' "$*"; }
fail() { printf 'Tripwire: %s\n' "$*" >&2; exit 1; }
command -v curl >/dev/null || fail "needs curl."

# The server answers in KEY=VALUE lines. Only known names are kept, and values are taken as text,
# never run.
read_answer() {
  local key value
  while IFS='=' read -r key value; do
    case "$key" in
      STATUS|DEVICE_CODE|USER_CODE|VERIFY_URL|INTERVAL|EXPIRES_IN|MESSAGE|TRIPWIRE_PROJECT|MCP_URL| \
      LMNR_PROJECT_API_KEY|LMNR_BASE_URL|LMNR_HTTP_PORT|LMNR_GRPC_PORT) printf -v "$key" '%s' "$value" ;;
    esac
  done
}

# ------------------------------------------------------------------ 1. sign in

read_answer < <(curl -fsS -X POST "$TRIPWIRE_URL/api/onramp/device") || fail "can't reach Tripwire at $TRIPWIRE_URL."
[ -n "${DEVICE_CODE:-}" ] || fail "Tripwire didn't start a sign-in."

say ""
say "  Approve this code in your browser, for the project to connect:  $USER_CODE"
say "  $VERIFY_URL"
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
  read_answer < <(curl -fsS -X POST --data-urlencode "device_code=$DEVICE_CODE" "$TRIPWIRE_URL/api/onramp/device/poll" || true)
  [ -n "$STATUS" ] || STATUS=pending   # a dropped request: ask again
done
case "$STATUS" in
  approved) say "Signed in." ;;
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
say "Wrote the project's Laminar settings and agent key to $PWD/$ENV_FILE."
if git rev-parse --is-inside-work-tree >/dev/null 2>&1 && ! git check-ignore -q "$ENV_FILE"; then
  say "  Careful: $ENV_FILE isn't git-ignored, and it holds a key. Add it to .gitignore."
fi

# ------------------------------------------------------------------ 3. skills and MCP for coding agents

skills_dir="$(mktemp -d)"
trap 'rm -rf "$skills_dir"' EXIT
for skill in $SKILLS; do
  curl -fsS "$TRIPWIRE_URL/api/onramp/skills/$skill.md" -o "$skills_dir/$skill.md" || fail "couldn't download the $skill skill."
done

install_skills() {   # install_skills AGENT_SKILLS_DIR
  for skill in $SKILLS; do
    mkdir -p "$1/$skill"
    cp "$skills_dir/$skill.md" "$1/$skill/SKILL.md"
  done
}

found=""
if command -v claude >/dev/null || [ -d "$HOME/.claude" ]; then
  install_skills "$HOME/.claude/skills"
  if command -v claude >/dev/null; then
    claude mcp remove tripwire -s user >/dev/null 2>&1 || true
    claude mcp add --scope user --transport http tripwire "$MCP_URL" >/dev/null 2>&1 \
      || say "  Claude Code: add the MCP server yourself: claude mcp add --transport http tripwire $MCP_URL"
  fi
  found="$found Claude Code,"
fi
if command -v codex >/dev/null || [ -d "$HOME/.codex" ]; then
  install_skills "$HOME/.codex/skills"
  if command -v codex >/dev/null; then
    codex mcp remove tripwire >/dev/null 2>&1 || true
    codex mcp add tripwire --url "$MCP_URL" >/dev/null 2>&1 \
      || say "  Codex: add the MCP server yourself: codex mcp add tripwire --url $MCP_URL"
  fi
  found="$found Codex,"
fi
if [ -d "$HOME/.cursor" ]; then
  install_skills "$HOME/.cursor/skills"
  say "  Cursor: add Tripwire's MCP server in Settings > MCP: $MCP_URL"
  found="$found Cursor,"
fi

say ""
if [ -n "$found" ]; then
  say "Installed Tripwire's skills for:${found%,}."
  say "Next: open your coding agent in this folder and run /tripwire-setup. It adds tracing to your agent"
  say "and checks that a trace reaches Tripwire. Later, /tripwire-investigate looks into what signals find."
else
  say "No coding agent found (Claude Code, Codex or Cursor). The skills are at:"
  for skill in $SKILLS; do say "  $TRIPWIRE_URL/api/onramp/skills/$skill.md"; done
  say "Tripwire's MCP server: $MCP_URL"
fi
