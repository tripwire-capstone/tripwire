# tripwire CLI

Deploys and tears down Tripwire and self-hosted Laminar in your own AWS
account. Runs from source (not published to npm yet).

**Use your own AWS account:** one deployment per account. Lite mode
costs about $180/month in us-east-1 while deployed (Laminar about $135,
Tripwire's five services about $45), plus usage and OpenAI calls. You
need a domain you control.

## Requirements

Node 20+, Terraform 1.10+, AWS CLI 2.32+. Run `aws login` right before
each deploy or destroy, because a login that expires mid-run stops it.

## Setup

```bash
npm --prefix cli install
npm --prefix cli test
npm --prefix cli run typecheck   # type-checks the code and the tests (tsx runs tests without checking)
```

To get a `tripwire` command: `npm --prefix cli run build`, then
`npm install -g .` from `cli/`. That links to the repo, so rebuild after
every change in `cli/src`, or `tripwire` runs old code.

## Commands (run from the repo root)

```bash
npm --prefix cli run dev -- init               # region, domain, emails
npm --prefix cli run dev -- deploy             # build, update or restore
npm --prefix cli run dev -- destroy            # tear down, keep snapshots
```

Options: `deploy --fresh` (start empty instead of restoring),
`deploy -y`, `destroy -y` (skip the confirmation).

- **init:** checks Terraform and the AWS login, shows the account, then
  asks the region, where your DNS is hosted (Route 53, Cloudflare or
  other), the Laminar address, an alert email, your email (the account
  owner's login) and
  whether it's a free-plan account. Region and domain are fixed after the
  first deploy. Settings are saved in `~/.tripwire/tripwire/tripwire.json`.
- **deploy:** shows a summary (account, region, domain, whether it
  creates, updates or restores and what happens to the data, cost,
  time) and asks to confirm. Then, in order:
  1. **Preparing your AWS account:** the state bucket (`infra/bootstrap`).
  2. **Domain and HTTPS certificate** (`infra/persistent`). If it creates
     a new DNS zone, it prints name servers: set them at your DNS provider
     (Cloudflare gets click-by-click steps); it continues once public DNS
     matches, usually within minutes, and stops after an hour (deploy again
     to keep waiting).
  3. **Building / Updating the infrastructure** (`infra/stack`), then
     **Starting the trace collector** (Laminar: trace viewer and trace
     intake).
  4. **Starting Tripwire:** the database migration runs once and must
     succeed, then Tripwire's services move to the new image, then it
     waits for the dashboard and the backend workers.
  5. **Deployed:** Tripwire's URL, then **Set up Tripwire**: log in as
     the owner and name the first workspace and project (Tripwire makes
     the Laminar project and its keys), then invite teammates from
     Members. Nobody uses Laminar directly.

  A first deploy takes about 16 minutes; AWS emails the owner a temporary
  password. Re-running is safe: unchanged parts are skipped and the
  migration only applies new files. If a plan would replace the database
  or data volume, it asks first (and stops under `-y`).
- **destroy:** type `delete` to confirm. Takes final snapshots of the
  database and data volume (usually 12–15 minutes), then deletes older
  final and scheduled snapshots. Kept: the newest snapshots, the DNS zone,
  the certificate, the secrets and the state bucket (about $1/month).
- **deploy after destroy:** restores from the newest final snapshots,
  including Laminar's traces, Tripwire's workspaces, signals and clusters,
  and the keys Tripwire saved. Teammates' logins aren't restored: invite
  them again from Members. Add `--fresh` to start empty.

## Test checklist

- [ ] init, then deploy: you can log in, and setup creates the first
      workspace and project
- [ ] a signal from a template; events appear after traces arrive
- [ ] a teammate invited from Members can log in and sees the workspace
- [ ] deploy again: no changes
- [ ] destroy, then deploy: data and saved keys restored, you can sign in
- [ ] destroy again to stop the costs

## Troubleshooting

- Logs: `~/.tripwire/tripwire/logs/` (each command timestamped). Send the
  log with any bug report.
- `ExpiredTokenException` / "session has expired": run `aws login` and
  re-run. Re-running is safe.
- Service logs in CloudWatch: `/ecs/tripwire/laminar` and
  `/ecs/tripwire/tripwire`.
- Not built yet: `status`, `purge-snapshots`, and a command that removes
  everything (zone, secrets, bucket); that's manual for now. If your DNS
  is outside Route 53 (e.g. Cloudflare), also delete the 4 NS records for
  your Laminar address there; otherwise the name points at a zone that no
  longer exists.
