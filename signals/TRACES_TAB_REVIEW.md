# Traces tab: notes for reviewing this branch

> Notes for reviewing `traces-tab-page`. Delete this file before merging.

## What this branch does
- **Goal:** a Traces tab in Tripwire's sidebar, so nobody has to open Laminar to read traces. Modeled on Raindrop's Events page, kept simpler.
- **How it gets data:**
  - The poller saves a short preview of each trace (name, user ID, the start of the input and output), so the list never asks Laminar.
  - Opening a trace or a whole conversation asks Laminar once, and the browser remembers it until the page reloads.
  - Inputs and outputs are shown as-is (text as text, anything else as one line of JSON) instead of guessing at field names. The setup instructions now ask agents to send plain text, the way Raindrop does.
- **The page:**
  - **All traces:** search, time range, one filter (a signal fired or not), and columns Time, Input, Output, Signals, Name, User, Convo ID.
  - **By conversation:** one row per conversation. Clicking one opens a panel with the whole chat, its facts and its signals.

## Big changes
- **Database:** `traces` gets four new columns: `name`, `user_id`, `input_preview`, `output_preview` (migration `20261201140000_trace_previews.sql`). That's about 340 bytes per trace, roughly 1% of what Laminar stores.
- **Workers:** only the poller changed (`poller/poll.py` and the new `poller/preview.py`). Runner, clusterer and notifier are untouched.
- **New API routes** (`api/app.py`):
  - `GET /api/traces`, `/api/traces/{id}` and `/api/traces/{id}/spans`
  - `GET /api/conversations` and `/api/conversations/spans` (a whole conversation in one Laminar request)
- **Shared UI:** Kyle's trace view moved from `pages/TripwireDetail.jsx` to `components/TraceView.jsx`, with options so each place picks how much it shows. `useEventTrace` now takes the whole event, not its ID. Opened traces are remembered in the browser, which also speeds up the Signals event panel.
- **Docs:** `mock-ui/SPEC.md`, `mock-ui/SIGNALS_API.md`, and step 5 of `skills/tripwire-setup/SKILL.md`.

## Test apps
- **park-traffic** and **tau-bench** (`tripwire-traffic-generators` repo): the team's traffic generators. Both send plain-text messages and replies, so they look clean everywhere.
- **rag_app:** Nestor's own chatbot, which answers questions about a horror podcast (*The Magnus Archives*) by searching its transcripts. It's not in any shared repo. It's useful as a "real outside app" test because it uses OpenAI differently from our generators: its instructions use the newer `developer` role, and it asks the model for JSON replies. That's where issue 1 below comes from.

## Issues worth addressing
1. **Tripwire assumes every app talks to OpenAI the same way, and rag_app doesn't.** Two things break:
   - **Its instructions go missing.** rag_app sends its system prompt under OpenAI's newer name for it, `developer` instead of `system`. Tripwire only looks for `system`, so the trace views show no system prompt, and worse, **the judge never sees the app's instructions** when deciding whether something went wrong (`judge/render.py`). That can make signals less accurate.
   - **Its replies show as code.** rag_app asks the model to answer in JSON (`{"answer": "…", "episodes_used": [...]}`), so the chat bubbles show that raw JSON instead of a sentence.
   - **Fixes:** treat `developer` the same as `system` (in the trace views and the judge), and lay JSON replies out readably instead of guessing which field is the answer.
2. **Open security finding from #57:** Laminar's passwordless sign-in is still reachable through the load balancer, so any logged-in member could act as Tripwire's own Laminar account.
3. **The Traces page doesn't update by itself.** New traces need a manual Refresh.
4. **"Error" only means the top-level step failed.** A failed tool call inside a trace that otherwise succeeded doesn't get the red marker.
5. **Local setup snags:**
   - Local databases need the new migrations applied by hand (compose only runs migrations on an empty volume).
   - Backend tests fail with 401s when `.env` turns on the pretend login (`TRIPWIRE_DEV_LOGIN=true`). Run them with `TRIPWIRE_DEV_LOGIN= LAMINAR_FRONTEND_URL= TRIPWIRE_OWNER_EMAIL= .venv/bin/python -m pytest -q`.
   - The setup page shows the AWS address and ports locally unless `LAMINAR_AGENT_BASE_URL` and the ports are set in `.env`.
6. **Smaller items:**
   - The `traces` table never shrinks; it would need a cleanup job eventually.
   - Laminar's privacy (redaction) mode wasn't tested live.
   - One test run had 10 unexplained failures; three reruns passed (938 tests).
   - The API still accepts a status filter the page no longer uses.

## Trying it locally
1. `git fetch origin && git switch traces-tab-page`
2. Apply the new migration to your local database, e.g.
   `docker exec -i backend-db-1 psql -U tripwire -d tripwire < signals/backend/migrations/20261201140000_trace_previews.sql`
   (also `20261201120000_llm_usage.sql` from #59 if you don't have it), or reset it with `docker compose down -v`.
3. `docker compose up -d --build` in `signals/backend`, then `npm run dev` in `signals/mock-ui`.
4. Send traffic from park-traffic or tau-bench, then open **Traces** in the sidebar. Traces from before the migration show "—" for their previews.
