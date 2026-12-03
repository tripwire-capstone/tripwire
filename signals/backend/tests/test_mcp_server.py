"""The MCP server: settings, the three tools (against a fake API), and the Cognito token checks (with
our own signing keys in place of Cognito's). No database or network needed."""

import asyncio
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import Client
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from starlette.testclient import TestClient

from tripwire.mcp_server.api import TripwireAPI
from tripwire.mcp_server.auth import CognitoVerifier
from tripwire.mcp_server.server import build, transport_security, with_mcp
from tripwire.mcp_server.settings import Cognito, SettingsError, codex_callback_url, load

COGNITO_ENV = {"MCP_COGNITO_REGION": "us-east-1", "MCP_COGNITO_USER_POOL_ID": "us-east-1_Pool",
               "MCP_COGNITO_CLIENT_ID": "mcp-client", "MCP_PUBLIC_URL": "http://localhost:8080/api/mcp"}
COGNITO = Cognito("us-east-1", "us-east-1_Pool", "mcp-client")
MCP_URL = COGNITO_ENV["MCP_PUBLIC_URL"]   # Cognito puts it in the token's aud

CLUSTER = {
    "id": 12, "name": "Agent cancels orders without confirmation", "signal_id": 3,
    "signal_name": "Policy violation", "events": 23, "problem_events": 21, "conversations": 9,
    "first_event_at": "2026-11-10T09:00:00Z", "last_event_at": "2026-11-16T18:00:00Z",
    "summaries": [{"event_id": 41, "summary": "Cancelled an order without asking.",
                   "cause": "The prompt never asks for confirmation."}],
    "examples": [{"id": 41, "severity": "critical", "payload": {"rule": "confirm first", "count": 2},
                  "evidence_labels": ["S4"], "analysis": "The agent called cancel_order.\n\nNo confirmation.",
                  "summary": "Cancelled an order without asking.", "cause": None,
                  "laminar_trace_id": "abc", "session_id": "s-1", "trace_ended_at": "2026-11-16T18:00:00Z",
                  "laminar_url": "http://laminar.test/project/p/traces/abc"}],
}


# ------------------------------------------------------------------ settings

def test_no_cognito_settings_means_auth_off():
    settings = load({})
    assert settings.cognito is None
    assert settings.public_url == "http://localhost:8080/api/mcp" and settings.is_local


def test_all_cognito_settings_turn_auth_on():
    settings = load(COGNITO_ENV)
    assert settings.cognito == COGNITO
    assert settings.cognito.issuer == "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_Pool"


def test_codex_callback_url_matches_what_codex_sends():
    # Value printed by `codex mcp login --no-browser` (codex-cli 0.156.1) for this MCP URL; cognito.tf
    # computes the same ID with base64sha256
    assert codex_callback_url("https://laminar.tripwireonline.net/tripwire/api/mcp") == \
        "http://localhost:53682/callback/ckpCn2P1UR74"


def test_auth_without_a_public_url_refuses_to_start():
    env = {name: value for name, value in COGNITO_ENV.items() if name != "MCP_PUBLIC_URL"}
    with pytest.raises(SettingsError, match="MCP_PUBLIC_URL"):
        load(env)


def test_some_cognito_settings_refuse_to_start():
    with pytest.raises(SettingsError, match="missing MCP_COGNITO_CLIENT_ID"):
        load({**COGNITO_ENV, "MCP_COGNITO_CLIENT_ID": " "})


def test_public_url_must_be_a_full_url():
    with pytest.raises(SettingsError):
        load({"MCP_PUBLIC_URL": "localhost:8080/api/mcp"})


def test_only_its_own_host_names_are_served():
    security = transport_security(load({"MCP_PUBLIC_URL": "https://tripwire.example.com/tripwire/api/mcp"}))
    assert security.enable_dns_rebinding_protection
    assert "tripwire.example.com" in security.allowed_hosts and "localhost:*" in security.allowed_hosts


# ------------------------------------------------------------------ tools

PROJECT = "6f1c2d3e-0000-4000-8000-000000000001"
WORKSPACES = {"owner": None, "is_owner": False, "workspaces": [
    {"id": 1, "name": "Acme", "role": "member", "projects": [{"id": PROJECT, "name": "support"}]},
    {"id": 2, "name": "Labs", "role": "admin", "projects": [{"id": "p-2", "name": "billing"}]}]}


def call(handler, tool, arguments, email=None, settings=None):
    """Calls one tool on a server whose API is `handler`, logged in as `email` (None: login off);
    returns (is_error, text, requests made)."""
    requests = []

    def recording(request):
        requests.append(request)
        return handler(request)

    server = build(settings or load({}), api=TripwireAPI("http://api.test", httpx.MockTransport(recording)))

    async def run():
        if email is not None:
            auth_context_var.set(AuthenticatedUser(AccessToken(
                token="t", client_id="mcp-client", scopes=[], claims={"email": email} if email else {})))
        async with Client(server) as client:
            return await client.call_tool(tool, arguments)

    result = asyncio.run(run())
    return result.is_error, result.content[0].text, requests


def overview(clusters):
    return lambda request: httpx.Response(200, json={"signals": [], "problem_clusters": clusters,
                                                     "problem_counts": [], "run_counts": []})


def with_workspaces(workspaces, other):
    """An API answering /api/workspaces with `workspaces`, and everything else with `other`."""
    return lambda r: httpx.Response(200, json=workspaces) if r.url.path == "/api/workspaces" else other(r)


def test_list_projects_shows_name_workspace_and_id_as_the_person():
    is_error, text, [request] = call(lambda r: httpx.Response(200, json=WORKSPACES), "list_projects", {},
                                     email="ana@example.com")
    assert not is_error and request.url.path == "/api/workspaces"
    assert request.headers["x-tripwire-internal-user"] == "ana@example.com"
    assert f"- **support** (workspace: Acme): `{PROJECT}`" in text
    assert "- **billing** (workspace: Labs): `p-2`" in text and "(2)" in text


def test_list_projects_with_none_says_so():
    empty = {**WORKSPACES, "workspaces": []}
    _, text, _ = call(lambda r: httpx.Response(200, json=empty), "list_projects", {})
    assert text == "No projects found."


def test_with_login_off_calls_carry_no_user():
    _, _, [request] = call(lambda r: httpx.Response(200, json=WORKSPACES), "list_projects", {})
    assert "x-tripwire-internal-user" not in request.headers


def test_with_login_on_a_token_without_email_never_reaches_the_api():
    is_error, text, requests = call(lambda r: httpx.Response(200, json=WORKSPACES), "list_projects", {},
                                    email="", settings=load(COGNITO_ENV))
    assert is_error and "no email" in text and requests == []


def test_problem_clusters_reads_the_overview_for_the_range():
    clusters = [{"id": i, "name": f"Problem {i}", "signal_id": 1, "signal_name": "Policy",
                 "problem_events": 10 - i} for i in range(1, 4)]
    is_error, text, [request] = call(overview(clusters), "list_problem_clusters",
                                     {"days": 3, "limit": 2, "project": PROJECT}, email="ana@example.com")
    assert not is_error
    assert request.url.path == "/api/overview"
    assert request.headers["x-tripwire-project"] == PROJECT
    assert request.headers["x-tripwire-internal-user"] == "ana@example.com"
    assert "since" in request.url.params and request.url.params["bucket_minutes"] == "1440"
    assert "**Cluster 1: Problem 1** (signal: Policy): 9 problem events" in text
    assert "Problem 3" not in text and "(2 of 3)" in text


def test_without_a_project_the_persons_only_one_is_used():
    one = {**WORKSPACES, "workspaces": WORKSPACES["workspaces"][:1]}
    is_error, _, requests = call(with_workspaces(one, overview([])), "list_problem_clusters", {})
    assert not is_error
    assert [r.url.path for r in requests] == ["/api/workspaces", "/api/overview"]
    assert requests[1].headers["x-tripwire-project"] == PROJECT


def test_without_a_project_and_several_the_tool_asks_which():
    is_error, text, requests = call(with_workspaces(WORKSPACES, overview([])), "list_problem_clusters", {})
    assert is_error and "several projects" in text and "list_projects" in text
    assert [r.url.path for r in requests] == ["/api/workspaces"]


def test_a_project_the_person_cant_see_is_a_readable_error():
    is_error, text, _ = call(lambda r: httpx.Response(404, json={"detail": "No such project."}),
                             "get_cluster", {"cluster_id": 12, "project": "p-9"})
    assert is_error and text.endswith("No project found.")


def test_a_project_that_isnt_an_id_is_a_readable_error():
    answer = {"detail": "x-tripwire-project must be a Laminar project id."}
    is_error, text, _ = call(lambda r: httpx.Response(422, json=answer), "list_problem_clusters",
                            {"project": "support bot"})
    assert is_error and "'support bot' isn't a project id" in text


def test_no_problem_clusters_says_so():
    _, text, _ = call(overview([]), "list_problem_clusters", {"project": PROJECT})
    assert text == "No clusters with warning or critical events in the last 7 days."


def test_get_cluster_shows_summaries_and_examples():
    is_error, text, [request] = call(lambda r: httpx.Response(200, json=CLUSTER), "get_cluster",
                                     {"cluster_id": 12, "examples": 2, "project": PROJECT})
    assert not is_error
    assert (request.url.path, request.url.params["examples"]) == ("/api/clusters/12", "2")
    assert text.startswith("# Cluster 12: Agent cancels orders without confirmation")
    assert "- Cancelled an order without asking. Likely cause: The prompt never asks for confirmation." in text
    assert "### Event 41 (critical)" in text
    assert "  - rule: confirm first" in text and "  - count: 2" in text
    assert "- Open in Laminar: http://laminar.test/project/p/traces/abc" in text
    assert "> The agent called cancel_order.\n>\n> No confirmation." in text


def test_unknown_cluster_is_a_readable_error():
    is_error, text, _ = call(lambda r: httpx.Response(404, json={"detail": "cluster not found"}),
                             "get_cluster", {"cluster_id": 12, "project": PROJECT})
    assert is_error and text.endswith("No cluster 12.")


def test_api_down_is_a_readable_error():
    def down(request):
        raise httpx.ConnectError("refused")
    is_error, text, _ = call(down, "list_problem_clusters", {"project": PROJECT})
    assert is_error and "Can't reach the Tripwire API at http://api.test. Is it running?" in text


def test_other_api_errors_give_the_status_and_reason():
    is_error, text, _ = call(lambda r: httpx.Response(503, json={"detail": "no Laminar project yet"}),
                             "list_problem_clusters", {"project": PROJECT})
    assert is_error and "answered 503: no Laminar project yet" in text


def test_arguments_out_of_range_are_refused():
    is_error, _, requests = call(overview([]), "list_problem_clusters", {"days": 0})
    assert is_error and requests == []


# ------------------------------------------------------------------ Cognito tokens

class Keys(jwt.PyJWKClient):
    """Stands in for Cognito's public keys: hands out our own key for every token."""

    def __init__(self, private_key):
        self.public = private_key.public_key()

    def get_signing_key_from_jwt(self, token):
        return jwt.PyJWK.from_dict({**jwt.algorithms.RSAAlgorithm.to_jwk(self.public, as_dict=True),
                                    "alg": "RS256"})


@pytest.fixture(scope="module")
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def token(key, **changes):
    claims = {"iss": COGNITO.issuer, "aud": MCP_URL, "token_use": "access", "client_id": "mcp-client",
              "scope": "openid email", "sub": "user-1", "exp": int(time.time()) + 600}
    claims.update(changes)
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm="RS256")


class UserInfo:
    """Stands in for Cognito's user info endpoint; counts lookups."""

    def __init__(self, answer=None):
        self.answer = {"sub": "user-1", "email": "Ana@Example.com"} if answer is None else answer
        self.lookups = 0

    def __call__(self, token):
        self.lookups += 1
        return self.answer


def verify(key, raw, signing_key=None, user_info=None):
    verifier = CognitoVerifier(COGNITO, MCP_URL, Keys(signing_key or key), user_info or UserInfo())
    return asyncio.run(verifier.verify_token(raw))


def test_a_valid_access_token_is_accepted_with_the_users_email(key):
    access = verify(key, token(key))
    assert (access.client_id, access.subject) == ("mcp-client", "user-1")
    assert {"openid", "email"} <= set(access.scopes)
    assert access.claims["email"] == "ana@example.com"


def test_a_token_whose_aud_is_a_list_with_this_server_is_accepted(key):
    assert verify(key, token(key, aud=[MCP_URL])) is not None


def test_a_refused_token_logs_its_aud_and_client_id(key, caplog):
    with caplog.at_level("INFO", logger="mcp_server.auth"):
        assert verify(key, token(key, aud="https://other.example/mcp")) is None
    assert "'https://other.example/mcp'" in caplog.text and "'mcp-client'" in caplog.text
    assert repr(MCP_URL) in caplog.text


def test_the_email_is_looked_up_once_per_user(key):
    info = UserInfo()
    verifier = CognitoVerifier(COGNITO, MCP_URL, Keys(key), info)
    for _ in range(3):
        assert asyncio.run(verifier.verify_token(token(key))).claims["email"] == "ana@example.com"
    assert info.lookups == 1


@pytest.mark.parametrize("answer", [
    {"sub": "user-1"},                                     # Cognito has no email for them
    {"sub": "user-2", "email": "someone@example.com"},     # another user's answer
])
def test_a_token_whose_email_cant_be_found_is_refused(key, answer):
    assert verify(key, token(key), user_info=UserInfo(answer)) is None


def test_a_failed_email_lookup_is_refused(key):
    def down(token):
        raise httpx.ConnectError("refused")
    assert verify(key, token(key), user_info=down) is None


@pytest.mark.parametrize("changes", [
    {"token_use": "id"},                                   # an ID token, not an access token
    {"client_id": "alb-client"},                           # the Laminar UI's login
    {"aud": None},                                         # asked for without `resource`
    {"aud": "https://other.example/mcp"},                  # issued for another server
    {"aud": MCP_URL + "/"},                                # not exactly this server's URL
    {"scope": "openid"},                                   # can't look up who the user is
    {"sub": None},                                         # no user
    {"exp": int(time.time()) - 10},                        # expired
    {"iss": "https://cognito-idp.us-east-1.amazonaws.com/other_pool"},
    {"client_id": None},                                   # missing claim
])
def test_other_tokens_are_refused(key, changes):
    assert verify(key, token(key, **changes)) is None


def test_a_token_signed_by_another_key_is_refused(key):
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert verify(key, token(other)) is None
    assert verify(key, "not a token") is None


# ------------------------------------------------------------------ auth over HTTP

class AcceptOne:
    """A verifier that accepts only the token "good"."""

    async def verify_token(self, raw):
        if raw != "good":
            return None
        return AccessToken(token=raw, client_id="mcp-client", scopes=["openid", "email"],
                           expires_at=int(time.time()) + 600, claims={"email": "ana@example.com"})


async def fake_api(scope, receive, send):
    """Stands in for the API: answers every request with 200 "api"."""
    if scope["type"] != "http":
        return
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
    await send({"type": "http.response.body", "body": b"api"})


def serve(env, prefix=""):
    app = with_mcp(fake_api, load(env), verifier=AcceptOne())
    if prefix:
        app = mounted_under(prefix, app)
    return TestClient(app, base_url="http://localhost:8080")


def mounted_under(prefix, app):
    """`app` as serve.py runs it on AWS: under a path prefix (root_path set)."""
    async def prefixed(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "root_path": prefix}
        await app(scope, receive, send)
    return prefixed


INITIALIZE = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                         "clientInfo": {"name": "test", "version": "1"}}}
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def test_mcp_answers_at_api_mcp_and_everything_else_reaches_the_api():
    with serve({}) as client:
        assert client.post("/api/mcp", json=INITIALIZE, headers=HEADERS).status_code == 200
        assert client.get("/api/signals").text == "api"


def test_without_auth_mcp_is_only_served_on_a_local_address():
    app = with_mcp(fake_api, load({"MCP_PUBLIC_URL": "https://tripwire.example.com/tripwire/api/mcp"}))
    assert app is fake_api


def test_no_token_is_401_pointing_to_the_login():
    with serve(COGNITO_ENV) as client:
        r = client.post("/api/mcp", json=INITIALIZE, headers=HEADERS)
    assert r.status_code == 401
    assert "/.well-known/oauth-protected-resource/api/mcp" in r.headers["www-authenticate"]


def test_login_document_names_cognito():
    with serve(COGNITO_ENV) as client:
        body = client.get("/.well-known/oauth-protected-resource/api/mcp").json()
    assert body["authorization_servers"] == [COGNITO.issuer]
    assert body["resource"] == "http://localhost:8080/api/mcp"
    # Agents ask Cognito for exactly these. A custom scope here would make Cognito refuse the login
    # (invalid_target), since agents also send this server's URL as `resource`.
    assert sorted(body["scopes_supported"]) == ["email", "openid"]


def test_a_bad_token_is_401_and_a_good_one_gets_in():
    with serve(COGNITO_ENV) as client:
        bad = client.post("/api/mcp", json=INITIALIZE, headers={**HEADERS, "Authorization": "Bearer bad"})
        good = client.post("/api/mcp", json=INITIALIZE, headers={**HEADERS, "Authorization": "Bearer good"})
    assert (bad.status_code, good.status_code) == (401, 200)


def test_under_the_aws_prefix_the_login_document_names_the_full_address():
    env = {**COGNITO_ENV, "MCP_PUBLIC_URL": "https://tripwire.example.com/tripwire/api/mcp"}
    app = with_mcp(fake_api, load(env), verifier=AcceptOne())
    with TestClient(mounted_under("/tripwire", app), base_url="https://tripwire.example.com") as client:
        r = client.post("/tripwire/api/mcp", json=INITIALIZE, headers=HEADERS)
        assert r.status_code == 401
        assert "https://tripwire.example.com/.well-known/oauth-protected-resource/tripwire/api/mcp" in \
            r.headers["www-authenticate"]
    # The login document is requested at the host's root, outside the prefix (a fresh app: each
    # one's session manager starts once)
    app = with_mcp(fake_api, load(env), verifier=AcceptOne())
    with TestClient(app, base_url="https://tripwire.example.com") as client:
        doc = client.get("/.well-known/oauth-protected-resource/tripwire/api/mcp")
    assert doc.json()["resource"] == "https://tripwire.example.com/tripwire/api/mcp"
