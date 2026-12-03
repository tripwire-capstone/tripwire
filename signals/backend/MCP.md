# Tripwire MCP server

Lets a coding agent (Claude Code, Cursor, Codex…) ask Tripwire what's going wrong in an AI agent:
which projects there are, which clusters of problems are biggest, and what happens in one of them.
It only reads, and it shows each person only the projects they can see in the UI.

It runs **inside the API**, at `/api/mcp`:

| Where | Address | Login |
|---|---|---|
| Local (compose) | `http://localhost:8080/api/mcp` | none (auth off) |
| AWS | `https://<laminar-host>/tripwire/api/mcp` | Cognito, the same users as Laminar and the Tripwire UI |

```
coding agent ──MCP over HTTP──▶ API container ─┬─ /api/mcp ──▶ MCP server ──(in-process, as the person)──▶ /api/workspaces,
                                               │                                                          /api/overview, /api/clusters/{id}
                                               └─ everything else ──▶ the API as before
```

`tripwire/api/asgi.py` puts the two together and is what uvicorn runs (compose directly; on AWS
through `serve.py`, which adds the `/tripwire` prefix and the UI). The tools call the API's own routes
in-process (`httpx.ASGITransport`), so there's no second service and no network hop.

## Tools

| Tool | Arguments | Returns |
|---|---|---|
| `list_projects` | none | the projects you can see: name, workspace and id, so an agent can find one by name |
| `list_problem_clusters` | `days` (1–90, default 7), `limit` (1–50, default 10), `project` | clusters with the most warning or critical events in the range, across every signal, each with its ID |
| `get_cluster` | `cluster_id`, `examples` (1–10, default 3), `project` | the cluster's counts, conversations, first and last seen; a summary and likely cause per event (up to 20, most typical first); example events with severity, fields, the judge's analysis and the Laminar link |

`project` is the project's id: from `list_projects`, or `TRIPWIRE_PROJECT` in a folder connected by
the install script (`tripwire/connect/`). Leave it out only when you can see a single project:
the tools then use that one, and with several they ask which.

Answers are Markdown. Errors (unknown cluster or project, an id that isn't one, bad arguments, API
failure) come back as tool errors with a sentence the agent can pass on.

Examples are the events closest to the cluster's center, one per conversation first, so three
examples aren't three turns of one chat.

## Who sees what

The tools call the API as the logged-in person, so the API applies the same workspace rules as the
UI: you see only your own workspaces' projects.

1. The login gives the server an access token. Cognito access tokens carry no email, and
   workspaces are shared by email, so `auth.py` asks Cognito's user info endpoint whose token it is
   (the `openid` and `email` scopes allow that). The email is cached per user for an hour. A token
   whose email can't be found is refused.
2. Each tool call sends the API the internal token (a secret made when the process starts) and the
   person's email in `x-tripwire-internal-user`. `identity.py` treats the request as that person's.
   The email header counts only next to the internal token, so a request from outside can't claim
   to be someone with it.
3. With login on, a tool call without an email is refused: it never falls back to the internal
   caller, which can see everything.

With login off (local only), calls carry no email and every project is visible, as in the local UI.

## Local use

`docker compose up --build` starts it with the API; the API's log says
`MCP at http://localhost:8080/api/mcp, auth off`.

The install script (`curl -fsSL <tripwire>/api/connect/install | bash`, see `tripwire/connect/`)
registers it with Claude Code and Codex for you, at Tripwire's public address plus `/api/mcp`
(`http://localhost:5174/api/mcp` through the Vite dev server). To add it by hand instead, once, from
any folder:

```bash
claude mcp add --transport http --scope user tripwire http://localhost:8080/api/mcp
```

In Claude Code, `/mcp` shows `tripwire` connected with 3 tools. Then ask, for example:
"Using Tripwire, what are the biggest problems in my agent over the last 30 days? Explain the top
cluster."

With auth off, MCP is only served when `MCP_PUBLIC_URL` is a local address (`localhost`,
`127.0.0.1`); anywhere else the API starts without it and logs why. Requests addressed to another
host name are refused (421), so a web page can't reach it through a look-alike domain. The local
API itself has no login either, so MCP exposes nothing the API doesn't already.

## On AWS

Nothing to configure: `infra/stack/tripwire.tf` gives the API container `MCP_PUBLIC_URL` and the
three `MCP_COGNITO_*` settings, so auth is always on there. The load balancer rule `tripwire_mcp`
(priority 23) sends `/tripwire/api/mcp` and its login document to the API container **without** the
browser login, because an agent can't fill in a login page; the MCP server checks a token instead.

It reaches AWS like any backend change: publish a new image, pin it in `tripwire_image`, run
`tripwire deploy --lite` (see `infra/docs/TRIPWIRE_ON_AWS_RULES.md`).

Claude Code needs the MCP app client's ID to log in: Cognito can't register clients on the fly,
and without the ID Claude Code fails with "does not support dynamic client registration". The
install script handles it: on AWS the sign-in answer (`connect/sign_in.py`) includes `MCP_CLIENT_ID`
and `MCP_CALLBACK_PORT`, and the script passes them to `claude mcp add`. The client ID isn't a
secret: it's a public client, and logging in still takes the person's own password. To add it by
hand instead (the ID is in `terraform output mcp_cognito_settings`):

```bash
claude mcp add --transport http --scope user tripwire https://<laminar-host>/tripwire/api/mcp --client-id <MCP_COGNITO_CLIENT_ID> --callback-port 53682
```

The port must match the MCP app client's callback URL in `infra/stack/cognito.tf`
(`CALLBACK_PORT` in `mcp_server/settings.py`). For Codex see "Codex on AWS" below; Cursor doesn't
connect on AWS yet.

Then run `/mcp` in Claude Code, pick `tripwire` and choose Authenticate:

1. Claude Code calls `/tripwire/api/mcp` without a token and gets a 401 naming
   `https://<laminar-host>/.well-known/oauth-protected-resource/tripwire/api/mcp`.
2. That document names the Cognito pool as the login server, the scopes `openid` and `email`, and
   the MCP URL as `resource`.
3. Claude Code opens Cognito's login page in the browser (PKCE, no client secret), sending the MCP
   URL as `resource` (RFC 8707; the MCP spec requires it). The URL is registered as a resource
   server in the pool, so Cognito copies it into the access token's `aud`. Someone still
   logged in to Cognito (say from the Laminar UI) comes straight back; otherwise they type their
   password.
4. Cognito sends the browser to `http://localhost:53682/callback`; Claude Code exchanges the code for
   an access token (1 hour) and a refresh token (30 days) and keeps them.
5. Every MCP request carries the access token. The server checks its signature against the pool's
   public keys, the issuer, `token_use = access`, the MCP app client ID, `aud` (exactly
   `MCP_PUBLIC_URL`), the expiry, the user (`sub`) and the `openid` and `email` scopes, then looks
   up the user's email (see "Who sees what"). Anything else is a 401, logged with the token's `aud`
   and `client_id`.

The app client ID and `aud` tie a token to this server: a token from the browser login has another
client ID, and a token asked for without `resource` (or for another one) has no matching `aud`.
Cognito keeps `aud` when the agent renews the token.

**Why there's no custom scope** (Dec 3, 2026): the server used to also require a `tripwire-mcp/read`
scope, from a Cognito resource server named `tripwire-mcp`. When a login sends `resource`, Cognito
only grants custom scopes from the resource server whose identifier is that exact URL, and refuses
anything else with `invalid_target` ("custom scopes requested for resource-binding must be assigned
to the resource being requested"). Keeping a scope would have meant naming it with the URL
(`https://<laminar-host>/tripwire/api/mcp/read`), a string that the server, the login document, the
install script and every agent's config would all have to repeat exactly. The scope added nothing
the client ID check didn't: every login through the MCP app client got it. So it was removed, and
`aud` checked instead.

**Why there's still a resource server** (Dec 3, 2026): with no resource server, the login page
worked but Claude Code then showed `invalid_grant`. Cognito accepts any `resource` at the login
step, but refuses to swap the code for a token unless that URL is one of the pool's resource
servers. So `cognito.tf` registers one whose identifier is the MCP URL, from the same Terraform value
the server gets as `MCP_PUBLIC_URL`, so the two can't differ. It has one scope, `unused`, that no
app client is allowed and nothing asks for: the resource server only names the URL, and grants
nothing. The same fix, tested end to end with Cognito and Claude Code including token renewal:
https://github.com/jobdeputy/jobdeputy/pull/162.

**Tried on a real deployment** (Nov 17, 2026): Claude Code logged in through Cognito and called both
tools on AWS. Cognito's discovery document doesn't list PKCE support (`code_challenge_methods_supported`),
but Claude Code accepted it anyway. If another MCP client refuses it, the fix is for the MCP server to
serve its own copy of that document with `"code_challenge_methods_supported": ["S256"]`. That was
before the server required the `openid` and `email` scopes and looked up the email; those are
tested locally against fakes but not yet on AWS.

Terraform: `cognito.tf` (the resource server named with the MCP URL, the public `-mcp` app client,
which allows `openid` and `email`), `tripwire.tf` (the MCP URL, the API's MCP
settings, the `tripwire_mcp` rule), `outputs.tf` (`mcp_cognito_settings`).

### Codex on AWS

Codex can log in with the MCP app client's ID, but left alone it asks for the wrong scopes
(`openid email phone profile`) and sends the callback `http://127.0.0.1:<port>/callback/<id>`,
which Cognito refuses (`redirect_mismatch`). `<id>` is the first 9 bytes of the SHA-256 of the full
MCP URL, base64url without padding (`callback_id_from_server_url` in Codex's
`codex-rs/rmcp-client/src/oauth_callback.rs`), so it's the same for everyone on one deployment.

So on AWS:

- `cognito.tf` allows `http://localhost:53682/callback/<id>` on the MCP app client, computing `<id>`
  from `local.mcp_url` with `base64sha256`.
- The sign-in answer includes that callback as `MCP_CODEX_CALLBACK_URL`
  (`codex_callback_url()` in `mcp_server/settings.py`, from `MCP_PUBLIC_URL`: the same string
  Terraform hashes, `local.mcp_url`).
- The install script writes this to `~/.codex/config.toml` (or `$CODEX_HOME`) instead of running
  `codex mcp add --oauth-client-id`, which would start a login straight away with the wrong
  callback:

  ```toml
  [mcp_servers.tripwire]
  url = "<MCP URL>"
  scopes = ["openid", "email"]

  [mcp_servers.tripwire.oauth]
  client_id = "<MCP_COGNITO_CLIENT_ID>"
  callback_port = 53682
  callback_url = "http://localhost:53682/callback/<id>"
  ```

- Then the person runs `codex mcp login tripwire` once.

Tested with codex-cli 0.156.1 up to the login page (`codex mcp login tripwire --no-browser`): it
sends that callback and the scopes. A full login needs the Cognito change applied first. Codex
users who ran the install script before Dec 3, 2026 have `tripwire-mcp/read` in their config and
need to run it again.

### Cursor on AWS (not built yet)

Not tested: this comes from Cursor's forum, since its docs had moved.

- `mcp.json` takes a fixed client ID in an `auth` block:

  ```json
  { "mcpServers": { "tripwire": {
      "url": "<MCP URL>",
      "auth": { "CLIENT_ID": "<MCP_COGNITO_CLIENT_ID>", "scopes": "openid email" }
  } } }
  ```

- It sends `http://localhost:8787/callback` (a fixed port), and some versions fall back to
  `cursor://anysphere.cursor-mcp/oauth/callback`; there's no setting to change either. Both would
  have to be added to the client's `callback_urls`.
- Unknown: whether it works without a `CLIENT_SECRET` (every forum example has one), and where the
  global `mcp.json` lives. Someone with Cursor should try it before the install script writes it.
  Until then the script tells Cursor users on AWS that MCP isn't available there yet.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `MCP_PUBLIC_URL` | `http://localhost:8080/api/mcp` (required with auth on) | the address clients connect to; named in the login document and handed to the install script |
| `MCP_COGNITO_REGION`, `MCP_COGNITO_USER_POOL_ID`, `MCP_COGNITO_CLIENT_ID` | empty | all three: auth on; none: auth off; only some: the API refuses to start |

With auth on, `MCP_PUBLIC_URL` is required too: the login document and the install script hand it
out, and Codex's callback is computed from it. To try the Cognito login locally against a deployed
pool, put the three values from `terraform output mcp_cognito_settings` in `.env`, with
`MCP_PUBLIC_URL=http://localhost:8080/api/mcp`, and restart the API.

## Code

```
tripwire/api/asgi.py       the API with MCP inside: what uvicorn runs
tripwire/api/serve.py      on AWS: adds the /tripwire prefix and the UI; passes the login document through
tripwire/api/identity.py   the internal token and x-tripwire-internal-user: in-process calls as a person
tripwire/mcp_server/
  server.py     the MCPServer and its three tools; caller() gives each the person's email;
                with_mcp() mounts it at /api/mcp
  api.py        calls to the API's routes as the person; picks the project; readable tool errors
  format.py     the tools' Markdown answers
  auth.py       CognitoVerifier: checks access tokens and looks up the user's email
  settings.py   settings from the environment; auth on, off, or refuse to start
tests/test_mcp_server.py      settings, tools against a fake API, project choice, token and email
                              checks, routing and 401s
tests/test_identity.py        the person header counts only next to the internal token
tests/test_workspaces_api.py  end to end in-process: the server sees only the person's projects
tests/test_serve.py           MCP and its login document under the /tripwire prefix
```

It uses the `mcp` package 2.x, where the high-level server is `MCPServer`
(`from mcp.server.mcpserver import MCPServer`; it was `FastMCP` in 1.x).

Laminar has its own MCP at `/v1/mcp` (SQL over traces, trace context). This one is about Tripwire's
clusters and findings, so the two complement each other.

## Not built yet

Traces in the answers, and any tool that writes.
