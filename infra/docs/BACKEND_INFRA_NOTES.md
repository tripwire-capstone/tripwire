# What the Tripwire backend needs from the infrastructure

*Rules for teammates once the backend runs on AWS: `TRIPWIRE_ON_AWS_RULES.md` (same folder).*

*Started Nov 11, 2026 by the Clusters pair, as requirements for whoever added the Tripwire backend services
to this Terraform. **All five items are now built** (see [Status](#status-nov-30-2026-main) at the end): the
services (poller, runner, clusterer, notifier, api) run on ECS from `stack/tripwire.tf`. Items 1–5 below keep
the original reasoning; where the design changed since, the item says so. Add to this file whenever backend
work creates a new infrastructure requirement.*

Each item says **why**, **what to add**, and **where the decision is recorded**.

---

## 1. Clusterer: ECS health check (required)

**Why.** On its own, ECS only knows whether the clusterer's process is running. A clusterer that is stuck
(for example waiting forever on a database call) still looks fine. The clusterer ships a health-check
command, but it does nothing unless the task definition tells ECS to run it. **Nothing reads
`signals/backend/compose.yaml` on AWS**, so the local `healthcheck:` doesn't carry over.

**What to add.** In the clusterer's container definition (same shape as `stack/ecs.tf`'s app-server):

```hcl
healthCheck = {
  command     = ["CMD", "python", "-m", "tripwire.clusterer.health", "--alive"]
  interval    = 30   # seconds between checks
  timeout     = 10
  retries     = 3    # unhealthy after 3 failures in a row
  startPeriod = 60   # grace period after the task starts
}
```

- **Use `--alive`, not the plain command.** `--alive` only fails when the clusterer is frozen (no pass has
  finished in the last few minutes). ECS **replaces** an essential container whose health check fails, and
  a restart only fixes a frozen process. The plain command checks whether clustering is *working*
  (Q12's rules), which fails for reasons a restart can't fix (OpenAI down, expired key, database down,
  a backlog), so it would cause restart loops.
- **Keep the timing in step with `compose.yaml`** (the clusterer's `healthcheck:`). Different numbers are
  harmless but confusing.

**Decided in:** `signals/backend/docs/clustering/DESIGN.md` (Q12) and the Clusters pair's PR 5.
**Status:** the command ships with the Clusters pair's PR 5 (health check); same timing as `compose.yaml`.

## 2. Clusterer: alarm on "clustering stalled" (recommended)

**Why.** Q12's two rules (an event unfinished for over 15 minutes; the last 10 summaries all failed) are
**reported, not acted on**: the clusterer logs a WARNING line when one trips, again every few minutes
while it lasts, and once when it clears. On AWS that line lands in CloudWatch Logs, where nobody reads it
unless an alarm does.

**What to add.** A metric filter on the clusterer's log group matching the fixed prefix
**`clustering unhealthy:`** (every such warning starts with it, e.g. `clustering unhealthy: event 812 has
waited 23 minutes to be clustered (limit 15)` or `clustering unhealthy: the last 10 summaries all failed`),
and an alarm on that metric sending to the existing `aws_sns_topic.alerts` (as the alarms in
`stack/alerts.tf` already do). The clusterer repeats the warning every 5 minutes while a problem lasts, so
"at least 1 match in 10 minutes" is a reasonable alarm rule. It logs `clustering healthy again` when the
problem clears (could drive an OK notification). The prefix is the constant `UNHEALTHY_PREFIX` in
`tripwire/clusterer/health.py`: change both together.

**Decided in:** the Clusters pair's PR 5 (decision 2, "two separate checks").

## 3. Clusterer: settings arrive as environment variables

**Why.** The clusterer reads every setting once at startup (`tripwire/clusterer/settings.py`) and **refuses
to start** on a bad value, printing every problem. On ECS that shows as a container that exits at once,
an unhealthy service, and the message in CloudWatch Logs. This is intentional: a misconfigured clusterer
that runs would produce plausible-looking but wrong clusters.

**What to add.** Pass settings through the task definition's `environment` (non-secret). Defaults are
in `settings.py` and `signals/backend/.env.example`; set only what differs.

| Variable | Default | Note |
|---|---|---|
| `CLUSTERER_MODE` | `real` | `placeholder` runs without OpenAI (skeleton stand-in) |
| `CLUSTERER_INTERVAL_SECONDS` | 10 | |
| `CLUSTER_PREPARE_BATCH` | 50 | |
| `CLUSTER_ASSIGN_THRESHOLD` | 0.24 | calibrated Nov 17 with summarizer v5 (was 0.30); must be in (0, 1] |
| `CLUSTER_MIN_EVENTS` / `CLUSTER_MIN_CONVERSATIONS` | 3 / 2 | conversations can't exceed events |
| `CLUSTER_POOL_WINDOW_DAYS` | 14 | |
| `CLUSTERER_SUMMARY_THREADS` | 4 | summaries requested at once; at least 1; shares the OpenAI key's rate limit with the judge (`RUNNER_THREADS`) |
| `CLUSTER_HEALTH_STALL_MINUTES` / `CLUSTER_HEALTH_FAILURE_RUN` | 15 / 10 | Q12's two rules |
| `CLUSTER_HEALTH_ALIVE_MINUTES` | 3 | `--alive` fails after this long without a pass; must exceed the interval |
| `CLUSTERER_LAST_PASS_FILE` | `/tmp/clusterer-last-pass` | where each pass records its time; must be writable in the container |

- **If Terraform exposes any of these as variables** (likely only the threshold), give them `validation`
  blocks with **the same ranges** as `settings.py`. That's a second copy of the rule, so keep it to the few
  settings a deployer would change and keep the ranges identical.

**Decided in:** the Clusters pair's PR 4 (decision 3, settings).

## 4. Clusterer: `OPENAI_API_KEY` as a secret (required)

> **Superseded by the Settings page (SIG-103, Nov 17).** The OpenAI key is no longer an environment
> variable or an SSM secret on AWS. The user saves it in Tripwire → Settings; it's stored encrypted in the
> database with `TRIPWIRE_SECRET_KEY`, and the clusterer and runner look it up on every pass
> (`tripwire/project_keys.py`), so real mode starts without one and waits until it's saved. Outbound HTTPS
> to OpenAI still goes through the NAT. The original reasoning follows.

**Why.** In real mode (the default) the clusterer's prepare step calls OpenAI: it summarizes each event
(`SUMMARIZER_MODEL`, default `gpt-6-luna`) and embeds the summary (`text-embedding-3-small`). Without the
key, the clusterer **refuses to start** (item 3): on ECS the container exits at once and the service keeps
restarting it, with `OPENAI_API_KEY is required in real mode` in CloudWatch Logs.

**What to add.**
- `OPENAI_API_KEY` from **Secrets Manager** via the task definition's `secrets` / `valueFrom`, never in plain
  `environment` (same as `DATABASE_URL`'s password). The clusterer never prints it (its settings hide it).
- Outbound HTTPS from the clusterer's tasks to `api.openai.com` (a NAT gateway or equivalent if they run in
  private subnets).
- If the Signals pair's runner uses OpenAI too, it can share the secret, but note that both then share the
  key's rate limits (the clusterer backs off on its own after a rate-limit error).

**Decided in:** `signals/backend/docs/clustering/DESIGN.md` ("Prepare step") and Design Notes Q21.

## 5. Database connection for the backend services

**Why.** Every backend service (and the clusterer's health check, which runs inside the clusterer's
container) connects through `DATABASE_URL`. Locally that's the compose `db` container; on AWS it's RDS.

**What to add.**
- `DATABASE_URL` pointing at the RDS endpoint, with the **password from Secrets Manager** (the task
  definition's `secrets` / `valueFrom`, as the Laminar tasks do), never in plain `environment`. Prefer
  `manage_master_user_password` or a generated password, per the team's Terraform rules.
- Security groups: the backend tasks need to reach RDS on 5432 (the health check reuses the clusterer's
  network path, so nothing extra for it).
- **pgvector:** the migrations run `CREATE EXTENSION vector`; RDS for PostgreSQL supports it.
- **Open question:** does the backend get its own database on the existing RDS instance (`stack/rds.tf`,
  Laminar's Postgres 16), or its own instance?

---

## Index

| # | Item | For | Required? | Arrives with |
|---|---|---|---|---|
| 1 | ECS `healthCheck` with `--alive` | clusterer | Yes | Clusters PR 5 |
| 2 | CloudWatch alarm on "clustering stalled" | clusterer | Recommended | Clusters PR 5 |
| 3 | Settings as env vars; Terraform validation matches `settings.py` | clusterer | Yes | Clusters PR 4 |
| 4 | `OPENAI_API_KEY` from Secrets Manager; outbound HTTPS to OpenAI | clusterer | Yes | Clusters PR 3+4 |
| 5 | `DATABASE_URL` to RDS, password from Secrets Manager, pgvector | all backend services | Yes | now |

## Status (Nov 30, 2026: `main`)

All five items are built, in `infra/stack/tripwire.tf` unless noted:

| # | Where | Notes |
|---|---|---|
| 1 | `aws_ecs_task_definition.tripwire["clusterer"]` | `--alive`, same timing as `compose.yaml` |
| 2 | `aws_cloudwatch_log_metric_filter.clustering_unhealthy` + alarm | Matches `clustering unhealthy:`, ≥ 1 in 10 minutes, to `aws_sns_topic.alerts` |
| 3 | `local.tripwire_services` / `tripwire_common_env` | The clusterer's `env` is empty, so it runs on the defaults in `settings.py`; nothing exposed as a Terraform variable, so no validation ranges to keep in step |
| 4 | Tripwire → Settings (database), not SSM | Since SIG-103 the key is saved on the Settings page, encrypted with `TRIPWIRE_SECRET_KEY` (SSM `/<name>/tripwire/secret_key`, from `persistent/secrets.tf`). Shared by the runner (judge) and the clusterer. The SSM keys older deploys wrote (`openai_api_key`, `laminar_api_key`) are deleted by `tripwire deploy` (`cli/src/aws/oldKeys.ts`) |
| 5 | `aws_ssm_parameter.tripwire_database_url` | **Open question answered:** Tripwire gets its own `tripwire` database and user on Laminar's existing RDS instance (not its own instance). The migration task (`tripwire/migrate.py`) creates them as the master user; the services connect as `tripwire` |

Rules for teammates now that the backend runs on AWS: `TRIPWIRE_ON_AWS_RULES.md`.

## DNS providers other than Route 53 (Nov 30, 2026: `nestor-aws-work`)

Cloudflare and other providers already worked (deploy makes a Route 53 zone for the Laminar address and waits
for the user's NS records); these changes stop users getting stuck. Tested end to end with a Cloudflare domain.

| Change | Where | Why |
|---|---|---|
| `init` refuses an address that's already its own DNS zone; asks before one with A/AAAA/CNAME records | `cli/src/aws/dns.ts`, `commands/init.ts` | Otherwise deploy waits on NS records that can never take effect |
| Cloudflare gets click-by-click NS steps (`dnsProvider` saved in `tripwire.json`) | `dns.ts`, `commands/deploy.ts` | Most non-Route 53 users are on Cloudflare |
| The DNS wait says how long it takes and stops after 1 hour | `dns.ts`, `deploy.ts` | It used to wait forever; a rerun picks up the wait |
| A `CAA_ERROR` failure explains the CAA record to add | `cli/src/ui/applyProgress.ts` | Terraform's error alone doesn't say what to fix |
| Alarm when the certificate has under 30 days left | `infra/stack/alerts.tf` | ACM renews at 45 days; under 30 means renewal failed |

## Rightsizing (Nov 30, 2026: not done yet)

Current sizes are first guesses, not measured. Sizing waits until the team settles the target user and their
load (traces per day), since that's what the sizes depend on.

| Part | Now | Room to shrink |
|---|---|---|
| Tripwire poller, notifier, api | 0.25 vCPU / 0.5 GB each | None: Fargate's smallest size |
| Tripwire runner, clusterer | 0.25 / 1 GB, 0.5 / 1 GB | Maybe (runner to 0.5 GB, clusterer to 0.25 vCPU) |
| Laminar app-server, frontend | 0.5 / 1 GB each | Maybe (an early test peaked at 18% and 3% memory) |
| RDS | `db.t4g.micro` | None: smallest Graviton class; the question is whether ~80–110 connections are enough |
| EC2 data box | `t4g.medium` (4 GB) | None: ClickHouse + Quickwit need about 4 GB; the question is CPU credits under load |

**Why it's low priority:** at best, shrinking saves about $15–25 of ~$180/month (rough estimate). The NAT
gateway (~$32) and load balancer (~$16–20) cost more, and sizing doesn't touch them.

**How to do it:** deploy, record idle use (ECS, RDS and EC2 metrics in CloudWatch; EC2 memory with `docker stats`
over SSM), send traces at a few rates (a synthetic trace generator for Laminar, not in this repo yet; real conversations
for the runner and clusterer, which cost OpenAI calls), then set each size to its peak plus headroom. Sizes
are variables in `infra/stack/variables.tf` (`task_sizes`, `tripwire_task_sizes`, `data_instance_type`); RDS
is set in `rds.tf`.

## MCP login: no custom scope (Dec 3, 2026: `fix-mcp-resource-scope`)

Claude Code's login to the MCP server on AWS failed at Cognito with `invalid_target` ("custom scopes requested
for resource-binding must be assigned to the resource being requested"). Agents send the MCP URL as `resource`
(RFC 8707; the MCP spec requires it), and Cognito then grants only custom scopes from the resource server whose
identifier is that exact URL. Ours was named `tripwire-mcp`.

| Change | Where | Why |
|---|---|---|
| `aws_cognito_resource_server.mcp` deleted; the MCP client allows only `openid` and `email` | `stack/cognito.tf` | The `tripwire-mcp/read` scope made Cognito refuse the login. It added nothing the client ID check didn't: every login through the MCP client got it |
| The server requires `aud` = `MCP_PUBLIC_URL` instead of the scope | `signals/backend/tripwire/mcp_server/auth.py` | Cognito copies `resource` into `aud`, which ties the token to this server |

This first step deleted the resource server; the next section brings it back named with the URL. **Rejected:** keeping a scope named with the MCP URL (`https://…/tripwire/api/mcp/read`), which
the server, the login document, the install script and every agent's config would all have to repeat exactly.
Details: `signals/backend/MCP.md`.

### Then `invalid_grant`: the resource server comes back, named with the URL

With the above deployed, the login page worked but Claude Code showed `invalid_grant`: Cognito accepts any
`resource` at `/oauth2/authorize`, but refuses to swap the code for a token at `/oauth2/token` unless that URL
is one of the pool's resource servers. Same fix as https://github.com/jobdeputy/jobdeputy/pull/162, which
tested it end to end with Cognito and Claude Code, token renewal included.

| Change | Where | Why |
|---|---|---|
| `aws_cognito_resource_server.mcp` added back with `identifier = local.mcp_url` and one scope, `unused`, that no client is allowed | `stack/cognito.tf` | Cognito then accepts the token step and puts the URL in `aud`. `local.mcp_url` is also `MCP_PUBLIC_URL`, so the two can't differ. The scope is never asked for (that would bring back `invalid_target`) |

**On deploy** (both steps together, from `main` before this branch): the plan **replaces** (`-/+`)
`aws_cognito_resource_server.mcp`, since its `identifier` changes from `tripwire-mcp` to the MCP URL, and updates
`aws_cognito_user_pool_client.mcp` in place (same client ID). Neither holds data. (The Dec 3 AWS deployment had
already run the first step, so its plan only created the resource server.) Ship it with an image whose server
checks `aud`. If a domain change ever changes the MCP URL, Terraform replaces the
resource server (holds no data).
