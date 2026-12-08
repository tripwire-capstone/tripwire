"""Tripwire's HTTP API: signals (create, read, edit, on/off), their events and runs, test-on-trace,
and the Settings page's keys (settings.py).

Run: uvicorn tripwire.api.app:app --host 0.0.0.0 --port 8080
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import psycopg
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict

from ..clusterer.sql import leaf_cluster
from ..judge.config import JudgeModelConfigError, configured_judge_model
from ..judge.judge import judge
from ..judge.types import JudgeError, SignalVersion, TraceRow
from ..judge.fetch import _span_parameters, fetch_earlier_turns_async, fetch_spans_async
from ..judge.laminar import JudgeLaminarSQL, LaminarUnavailable
from ..judge.render import _decode, _exception_details
from ..poller.laminar import LaminarError
from ..poller.poll import ROOT_PARENT_ID, parse_laminar_time
from ..llm.models import (CURATED, ModelCheckUnavailable, capability_problem, key_access_problem,
                          price_per_1m)
from ..llm.prices import as_of as prices_as_of
from ..project_keys import LABELS, project_key
from ..signal_templates import TEMPLATES
from .db import get_conn
from .projects import Project, get_project
from .validate import normalize_fields, problems

log = logging.getLogger("api")
app = FastAPI(title="Tripwire")


# ------------------------------------------------------------------ request and response shapes

class SignalEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    instruction: str
    output_schema: list
    filters: list = []
    critical_guidance: str | None = None
    model: str | None = None


class SignalCreate(SignalEdit):
    template: str | None = None


class ActiveChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool


class SignalOut(BaseModel):
    """Exactly what the API returns for a signal: nothing else from the database goes out."""
    id: int
    name: str
    active: bool
    template: str | None
    created_at: datetime
    version_id: int
    version_number: int
    instruction: str
    output_schema: list
    filters: list
    critical_guidance: str | None
    model: str
    version_created_at: datetime


# ------------------------------------------------------------------ SQL

CURRENT_SQL = """
SELECT s.id, s.name, s.active, s.template, s.created_at,
       v.id AS version_id, v.version_number, v.instruction, v.output_schema, v.filters,
       v.critical_guidance, v.model, v.created_at AS version_created_at
FROM signals s
JOIN LATERAL (SELECT * FROM signal_versions WHERE signal_id = s.id
              ORDER BY version_number DESC LIMIT 1) v ON true
WHERE s.id = %s
"""

INSERT_VERSION_SQL = """
INSERT INTO signal_versions (signal_id, version_number, name, instruction, output_schema, filters,
                             critical_guidance, model)
VALUES (%(signal_id)s, %(number)s, %(name)s, %(instruction)s, %(output_schema)s, %(filters)s,
        %(critical_guidance)s, %(model)s)
"""


# ------------------------------------------------------------------ helpers

def check(body):
    found = problems(body.name, body.instruction, body.output_schema, body.filters,
                     body.critical_guidance)
    if found:
        raise HTTPException(422, found)


UNUSABLE_MODELS = {"", "stub", "placeholder"}


def definition(body, current=None):
    """The parts of a signal that make up a version, in their stored form. The name is one of them
    (like Laminar's versions), so a rename alone makes a new version.

    On an edit (`current` = the signal's current version), a field the request leaves out keeps
    its current value: `model` and `critical_guidance` aren't on the form, so an edit that omits
    them must not reset the model to the default or drop the guidance (Laminar's update works the
    same way). Sending `critical_guidance: null` clears it.
    """
    if current is not None:
        given = body.model_fields_set
        # A stored model that was never usable (the old seed's 'placeholder') isn't kept: the edit
        # moves the signal to the configured default instead.
        if "model" not in given and current["model"] not in UNUSABLE_MODELS:
            body = body.model_copy(update={"model": current["model"]})
        if "critical_guidance" not in given:
            body = body.model_copy(update={"critical_guidance": current["critical_guidance"]})
    model = (body.model or "").strip()
    if not model:
        try:
            model = configured_judge_model()
        except JudgeModelConfigError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {"name": body.name.strip(),
            "instruction": body.instruction.strip(),
            "output_schema": normalize_fields(body.output_schema),
            "filters": body.filters,
            "critical_guidance": body.critical_guidance.strip() if body.critical_guidance else None,
            "model": model}


def stored(params):
    return {**params, "output_schema": Jsonb(params["output_schema"]), "filters": Jsonb(params["filters"])}


def own_signal(signal_id: int, conn=Depends(get_conn), project: Project = Depends(get_project)) -> int:
    """The signal in the path, if it's the current project's; else 404."""
    if conn.execute("SELECT 1 FROM signals WHERE id = %s AND project_id = %s",
                    (signal_id, project.id)).fetchone() is None:
        raise HTTPException(404, "signal not found")
    return signal_id


def own_cluster(cluster_id: int, conn=Depends(get_conn), project: Project = Depends(get_project)) -> int:
    """The cluster in the path, if its signal is the current project's; else 404."""
    if conn.execute("""SELECT 1 FROM clusters c JOIN signals s ON s.id = c.signal_id
                       WHERE c.id = %s AND s.project_id = %s""", (cluster_id, project.id)).fetchone() is None:
        raise HTTPException(404, "cluster not found")
    return cluster_id


def current_row(conn, signal_id):
    row = conn.cursor(row_factory=dict_row).execute(CURRENT_SQL, (signal_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "signal not found")
    return row


# ------------------------------------------------------------------ the judge model (tripwire/llm/models.py)

def get_key_access_check():
    """Check 3 of a typed-in model (a free `models.retrieve`). Tests replace this with a fake."""
    return key_access_problem


@dataclass
class ModelVerdict:
    problem: str | None = None      # why the judge can't use the model; None = it can
    retryable: bool = False         # OpenAI couldn't be asked: the same model may pass later


def model_verdict(conn, project, model, key_check) -> ModelVerdict:
    """Whether a signal may use `model`: checks 1-2 always, 3 (key access) unless it's curated.
    The deployment's default (JUDGE_DEFAULT_MODEL) is the operator's choice, like a blank model:
    never checked, so the form can start on it even when it's off the curated list."""
    try:
        if model == configured_judge_model():
            return ModelVerdict()
    except JudgeModelConfigError:
        pass
    problem = capability_problem(model)
    if problem or model in CURATED:
        return ModelVerdict(problem)
    key = project_key(conn, project.id, "openai").value
    if key is None:
        return ModelVerdict("No OpenAI key yet: add it in Settings to use a model that isn't on the list.")
    try:
        return ModelVerdict(key_check(model, key))
    except ModelCheckUnavailable as exc:
        log.warning("couldn't confirm model %r with OpenAI: %s", model, exc)
        return ModelVerdict(f"Couldn't reach OpenAI to confirm {model}. Try again in a moment.",
                            retryable=True)


def require_usable_model(conn, project, model, key_check):
    """Create/edit's server-side re-check: the form's own check can be skipped or stale."""
    verdict = model_verdict(conn, project, model, key_check)
    if verdict.problem:
        raise HTTPException(503 if verdict.retryable else 422, [verdict.problem])


def current(conn, signal_id):
    return SignalOut(**current_row(conn, signal_id))


def duplicate_name(name):
    return HTTPException(409, f"a signal named '{name}' already exists")


# ------------------------------------------------------------------ routes

@app.get("/api/health")
def health(conn=Depends(get_conn)):
    conn.execute("SELECT 1")
    return {"ok": True}


class TemplateOut(BaseModel):
    id: str
    name: str
    short_name: str
    icon: str
    description: str
    instruction: str
    output_schema: list


@app.get("/api/templates", response_model=list[TemplateOut])
def list_templates():
    """The built-in signal templates (tripwire/signal_templates/), in the order the form shows them."""
    return [TemplateOut(**vars(t)) for t in TEMPLATES.values()]


@app.post("/api/signals", status_code=201, response_model=SignalOut)
def create_signal(body: SignalCreate, conn=Depends(get_conn), project: Project = Depends(get_project),
                  key_check=Depends(get_key_access_check)):
    if body.template is not None and body.template not in TEMPLATES:
        raise HTTPException(422, [f"unknown template: {body.template!r}"])
    check(body)
    project_id = project.id
    name = body.name.strip()
    new = definition(body)
    # A blank model means the deployment's default (JUDGE_DEFAULT_MODEL): the operator's choice, not checked.
    if (body.model or "").strip():
        require_usable_model(conn, project, new["model"], key_check)
    try:
        with conn.transaction():
            signal_id = conn.execute(
                "INSERT INTO signals (project_id, name, template) VALUES (%s, %s, %s) RETURNING id",
                (project_id, name, body.template)).fetchone()[0]
            conn.execute(INSERT_VERSION_SQL, stored({"signal_id": signal_id, "number": 1, **new}))
    except psycopg.errors.UniqueViolation:
        raise duplicate_name(name)
    return current(conn, signal_id)


@app.get("/api/signals/{signal_id}", response_model=SignalOut)
def get_signal(signal_id: int = Depends(own_signal), conn=Depends(get_conn)):
    return current(conn, signal_id)


@app.put("/api/signals/{signal_id}", response_model=SignalOut)
def edit_signal(body: SignalEdit, signal_id: int = Depends(own_signal), conn=Depends(get_conn),
                project: Project = Depends(get_project), key_check=Depends(get_key_access_check)):
    check(body)
    name = body.name.strip()
    # Only a newly chosen model is checked: a signal keeps working on a model that later left the
    # curated list or the price list. Checked before the lock below, so a slow OpenAI answer
    # (up to ~10 s) never holds the signal locked.
    model = (body.model or "").strip()
    if model and model != current_row(conn, signal_id)["model"]:
        require_usable_model(conn, project, model, key_check)
    try:
        with conn.transaction():
            # Lock the signal so two edits at once take turns instead of both making "version N+1".
            if conn.execute("SELECT 1 FROM signals WHERE id = %s FOR UPDATE", (signal_id,)).fetchone() is None:
                raise HTTPException(404, "signal not found")
            # A replacement definition can upgrade a legacy schema to the current field list.
            now = current_row(conn, signal_id)
            new = definition(body, current=now)
            if name != now["name"]:
                conn.execute("UPDATE signals SET name = %s WHERE id = %s", (name, signal_id))
            old = {key: now[key] for key in new}
            if new != old:
                conn.execute(INSERT_VERSION_SQL, stored({"signal_id": signal_id,
                                                         "number": now["version_number"] + 1, **new}))
    except psycopg.errors.UniqueViolation:
        raise duplicate_name(name)
    return current(conn, signal_id)


@app.patch("/api/signals/{signal_id}", response_model=SignalOut)
def set_active(body: ActiveChange, signal_id: int = Depends(own_signal), conn=Depends(get_conn)):
    if conn.execute("UPDATE signals SET active = %s WHERE id = %s",
                    (body.active, signal_id)).rowcount == 0:
        raise HTTPException(404, "signal not found")
    return current(conn, signal_id)


# ------------------------------------------------------------------ version history

# The fields a version records, in the order the Versions view lists what changed.
VERSIONED = ("name", "instruction", "output_schema", "filters", "critical_guidance", "model")


class VersionOut(BaseModel):
    version_number: int
    created_at: datetime
    name: str | None
    instruction: str
    output_schema: list
    filters: list
    critical_guidance: str | None
    model: str
    changed: list[str]  # VERSIONED fields that differ from the version before; [] for the first


def changed_fields(before, after):
    """Which versioned fields differ. Lists compare in order, so reordering fields or filters counts
    as a change (Laminar shows a reordered `required` list as a change too)."""
    return [f for f in VERSIONED if before[f] != after[f]]


@app.get("/api/signals/{signal_id}/versions", response_model=list[VersionOut])
def list_versions(signal_id: int = Depends(own_signal), conn=Depends(get_conn)):
    """Every version of the signal, newest first, each with what changed from the one before."""
    history = rows(conn, f"""SELECT version_number, created_at, {", ".join(VERSIONED)}
                             FROM signal_versions WHERE signal_id = %s ORDER BY version_number""",
                   (signal_id,))
    out = [VersionOut(**v, changed=changed_fields(before, v) if before else [])
           for before, v in zip([None] + history, history)]
    return out[::-1]

# ------------------------------------------------------------------ reading: lists, events, runs

DEFAULT_RANGE = timedelta(days=7)
MAX_LIMIT = 500


class SignalSummary(BaseModel):
    id: int
    name: str
    active: bool
    template: str | None
    created_at: datetime
    version_number: int
    runs: int
    events: int
    problem_events: int          # warning or critical
    last_event_at: datetime | None


class EventOut(BaseModel):
    id: int
    run_id: int
    finding_index: int
    severity: str
    payload: dict
    evidence_labels: list[str]
    span_ids: list[str]
    version_number: int
    version_model: str              # the model the signal's version asked for (what the picker showed)
    model: str | None               # the exact model OpenAI reported for the event's run (often a dated snapshot)
    source: str
    laminar_trace_id: str
    session_id: str | None
    trace_ended_at: datetime
    cluster_id: int | None
    created_at: datetime
    laminar_url: str | None


class RunOut(BaseModel):
    id: int
    status: str
    source: str
    attempts: int
    events: int
    version_model: str              # the model the signal's version asked for (what the picker showed)
    model: str | None               # the exact model OpenAI reported (often a dated snapshot); None until done
    cost_usd: float | None
    last_error: str | None
    version_number: int
    laminar_trace_id: str
    trace_ended_at: datetime
    created_at: datetime
    finished_at: datetime | None
    laminar_url: str | None


# Every count and list below is by when the turn happened (trace end), so backfilled runs land on
# their trace's day. "Problem" = warning or critical. Totals and charts are always counted in SQL:
# a page never counts rows it loaded, so a busy time range can't make a number silently low.

class SignalListItem(SignalSummary):
    clusters: int                 # leaf clusters with at least one event in the range
    activity: list[int]           # events per slice of the range, ACTIVITY_SLICES slices, oldest first


class EventPage(BaseModel):
    total: int                    # events matching the filters, before paging
    events: list[EventOut]


class RunPage(BaseModel):
    total: int
    runs: list[RunOut]


class EventCount(BaseModel):
    bucket: datetime              # start of the bucket, aligned to the clock like the UI's makeBuckets
    cluster_id: int | None        # None = not in a cluster
    events: int


class RunCount(BaseModel):
    bucket: datetime
    event: int                    # finished runs that found at least one event
    nothing: int                  # finished runs that found nothing
    failed: int


class ClusterOut(BaseModel):
    id: int
    name: str | None              # None until the clusterer names it (moments after it forms)
    events: int                   # in the range
    problem_events: int
    first_event_at: datetime
    last_event_at: datetime


class ClusterList(BaseModel):
    events: int                   # all the signal's events in the range
    clustered_events: int         # of those, how many are in a cluster
    clusters: list[ClusterOut]    # most events first


ACTIVITY_SLICES = 24

SIGNALS_SQL = """
SELECT s.id, s.name, s.active, s.template, s.created_at, v.version_number,
       coalesce(ru.runs, 0) AS runs, coalesce(ev.events, 0) AS events,
       coalesce(ev.problem_events, 0) AS problem_events, ev.last_event_at,
       coalesce(ev.clusters, 0) AS clusters
FROM signals s
JOIN LATERAL (SELECT version_number FROM signal_versions WHERE signal_id = s.id
              ORDER BY version_number DESC LIMIT 1) v ON true
LEFT JOIN LATERAL (
    SELECT count(*) AS runs
    FROM signal_runs r
    JOIN signal_versions sv ON sv.id = r.signal_version_id
    JOIN traces t ON t.id = r.trace_id
    WHERE sv.signal_id = s.id AND t.ended_at >= %(since)s
      AND (%(until)s::timestamptz IS NULL OR t.ended_at < %(until)s)
) ru ON true
LEFT JOIN LATERAL (
    SELECT count(*) AS events,
           count(*) FILTER (WHERE e.severity IN ('warning', 'critical')) AS problem_events,
           max(e.created_at) AS last_event_at,      -- when the judge last flagged something
           count(DISTINCT cm.cluster_id) AS clusters
    FROM signal_events e
    JOIN signal_versions sv ON sv.id = e.signal_version_id
    JOIN traces t ON t.id = e.trace_id
    LEFT JOIN cluster_members cm ON cm.event_id = e.id
    WHERE sv.signal_id = s.id AND t.ended_at >= %(since)s
      AND (%(until)s::timestamptz IS NULL OR t.ended_at < %(until)s)
) ev ON true
WHERE s.project_id = %(project)s
ORDER BY s.created_at, s.id
"""

# Events per signal per slice of the range (1..ACTIVITY_SLICES), for the list's Activity sparkline.
ACTIVITY_SQL = """
SELECT v.signal_id,
       least(width_bucket(extract(epoch FROM t.ended_at), extract(epoch FROM %(since)s::timestamptz),
                          extract(epoch FROM %(end)s::timestamptz), %(slices)s), %(slices)s) AS slice,
       count(*) AS events
FROM signal_events e
JOIN signal_versions v ON v.id = e.signal_version_id
JOIN traces t ON t.id = e.trace_id
WHERE t.ended_at >= %(since)s AND t.ended_at < %(end)s
GROUP BY 1, 2
"""

EVENT_COLUMNS = """
SELECT e.id, e.run_id, e.finding_index, e.severity, e.payload, e.evidence_labels, e.span_ids,
       v.version_number, v.model AS version_model, r.model, r.source, t.laminar_trace_id::text AS laminar_trace_id, t.session_id,
       t.ended_at AS trace_ended_at, cm.cluster_id, e.created_at
"""

# FROM + WHERE shared by the events list, its total and its chart, so all three always agree.
EVENTS_FROM = """
FROM signal_events e
JOIN signal_versions v ON v.id = e.signal_version_id
JOIN signal_runs r ON r.id = e.run_id
JOIN traces t ON t.id = e.trace_id
LEFT JOIN cluster_members cm ON cm.event_id = e.id
WHERE v.signal_id = %(signal)s AND t.ended_at >= %(since)s
  AND (%(until)s::timestamptz IS NULL OR t.ended_at < %(until)s)
  AND (%(severity)s::text IS NULL OR e.severity = %(severity)s)
  AND (%(cluster)s::bigint IS NULL OR cm.cluster_id = %(cluster)s)
  AND (%(pattern)s::text IS NULL
       OR e.id::text = %(q)s
       OR t.laminar_trace_id::text ILIKE %(pattern)s
       OR e.severity ILIKE %(pattern)s
       OR EXISTS (SELECT 1 FROM unnest(e.evidence_labels) label WHERE label ILIKE %(pattern)s)
       -- field values only: searching "reason" mustn't match every event with a field named reason
       OR EXISTS (SELECT 1 FROM jsonb_each_text(e.payload) field WHERE field.value ILIKE %(pattern)s))
"""

RUN_COLUMNS = """
SELECT r.id, r.status, r.source, r.attempts,
       (SELECT count(*) FROM signal_events e WHERE e.run_id = r.id) AS events,
       v.model AS version_model, r.model, r.cost_usd, r.last_error, v.version_number,
       t.laminar_trace_id::text AS laminar_trace_id, t.ended_at AS trace_ended_at,
       r.created_at, r.finished_at
"""

RUNS_FROM = """
FROM signal_runs r
JOIN signal_versions v ON v.id = r.signal_version_id
JOIN traces t ON t.id = r.trace_id
WHERE v.signal_id = %(signal)s AND t.ended_at >= %(since)s
  AND (%(until)s::timestamptz IS NULL OR t.ended_at < %(until)s)
  AND (%(status)s::text IS NULL OR r.status = %(status)s)
  AND (%(source)s::text IS NULL OR r.source = %(source)s)
  AND (%(outcome)s::text IS NULL
       OR (%(outcome)s = 'event') = EXISTS (SELECT 1 FROM signal_events e WHERE e.run_id = r.id))
  AND (%(pattern)s::text IS NULL
       OR r.id::text = %(q)s
       OR t.laminar_trace_id::text ILIKE %(pattern)s
       OR r.status ILIKE %(pattern)s
       OR r.source ILIKE %(pattern)s
       OR r.last_error ILIKE %(pattern)s)
"""

# Start of the bucket a time falls in, on the caller's LOCAL clock (`tz`, an IANA name): the time is
# turned into local wall-clock time, binned there, and turned back. So hour buckets start on local hours
# and day buckets at local midnight (a daylight-saving day is one 23- or 25-hour bucket). Sub-day sizes
# divide the day from midnight; multi-day sizes count days from 2000-01-01. Same rule as the UI's
# makeBuckets(), which the UI relies on to match buckets by time.
BUCKET = ("(date_bin(make_interval(secs => %(bucket_seconds)s), t.ended_at AT TIME ZONE %(tz)s,"
          " TIMESTAMP '2000-01-01') AT TIME ZONE %(tz)s)")

CLUSTERS_SQL = f"""
SELECT c.id, c.name, count(*) AS events,
       count(*) FILTER (WHERE e.severity IN ('warning', 'critical')) AS problem_events,
       min(t.ended_at) AS first_event_at, max(t.ended_at) AS last_event_at
FROM signal_events e
JOIN signal_versions v ON v.id = e.signal_version_id
JOIN traces t ON t.id = e.trace_id
JOIN cluster_members cm ON cm.event_id = e.id
JOIN clusters c ON c.id = cm.cluster_id
WHERE v.signal_id = %(signal)s AND {leaf_cluster("c")} AND t.ended_at >= %(since)s
  AND (%(until)s::timestamptz IS NULL OR t.ended_at < %(until)s)
GROUP BY c.id, c.name
ORDER BY events DESC, c.id
"""

CLUSTER_TOTALS_SQL = """
SELECT count(*) AS events, count(cm.event_id) AS clustered_events
FROM signal_events e
JOIN signal_versions v ON v.id = e.signal_version_id
JOIN traces t ON t.id = e.trace_id
LEFT JOIN cluster_members cm ON cm.event_id = e.id
WHERE v.signal_id = %(signal)s AND t.ended_at >= %(since)s
  AND (%(until)s::timestamptz IS NULL OR t.ended_at < %(until)s)
"""


def time_range(since, until):
    return {"since": since or datetime.now(timezone.utc) - DEFAULT_RANGE, "until": until}


def search(q):
    """The search box's text as query parameters: `q` as typed (exact ID match) and `pattern`, a
    case-insensitive "contains" pattern with LIKE's wildcards escaped (so "50%" means 50%)."""
    q = (q or "").strip()
    if not q:
        return {"q": None, "pattern": None}
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return {"q": q, "pattern": f"%{escaped}%"}


def known_zone(conn, tz):
    """`tz` if Postgres knows it (e.g. 'America/Los_Angeles'), else a 422: never silently bucket in UTC."""
    if conn.execute("SELECT 1 FROM pg_timezone_names WHERE name = %s", (tz,)).fetchone() is None:
        raise HTTPException(422, [f"unknown time zone: {tz!r}"])
    return tz


def bucket_seconds(bucket_minutes, since, until):
    """Bucket size in seconds; refuses sizes that would make an enormous chart."""
    end = until or datetime.now(timezone.utc)
    if (end - since).total_seconds() / (bucket_minutes * 60) > MAX_BUCKETS:
        raise HTTPException(422, [f"bucket_minutes is too small for this range (over {MAX_BUCKETS} buckets)"])
    return bucket_minutes * 60


MAX_BUCKETS = 2000


def laminar_links(project: Project):
    """A function from a Laminar trace ID to its page in Laminar (None when the project ID isn't set)."""
    if project.traces_url is None:
        return lambda trace_id: None
    base = project.traces_url + "/"
    return lambda trace_id: base + trace_id


def rows(conn, sql, params):
    return conn.cursor(row_factory=dict_row).execute(sql, params).fetchall()


@app.get("/api/signals", response_model=list[SignalListItem])
def list_signals(since: datetime | None = None, until: datetime | None = None, conn=Depends(get_conn),
                 project: Project = Depends(get_project)):
    params = {"project": project.id, **time_range(since, until)}
    end = params["until"] or datetime.now(timezone.utc)
    activity = {}
    for r in rows(conn, ACTIVITY_SQL, {**params, "end": end, "slices": ACTIVITY_SLICES}):
        activity.setdefault(r["signal_id"], [0] * ACTIVITY_SLICES)[r["slice"] - 1] = r["events"]
    return [SignalListItem(**r, activity=activity.get(r["id"], [0] * ACTIVITY_SLICES))
            for r in rows(conn, SIGNALS_SQL, params)]


@app.get("/api/signals/{signal_id}/events", response_model=EventPage)
def list_events(signal_id: int = Depends(own_signal), since: datetime | None = None, until: datetime | None = None,
                severity: Literal["info", "warning", "critical"] | None = None,
                cluster: int | None = None, q: str | None = None,
                offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=MAX_LIMIT),
                conn=Depends(get_conn), project: Project = Depends(get_project)):
    link = laminar_links(project)
    params = {"signal": signal_id, "severity": severity, "cluster": cluster, **search(q),
              **time_range(since, until)}
    total = conn.execute("SELECT count(*) " + EVENTS_FROM, params).fetchone()[0]
    page = rows(conn, EVENT_COLUMNS + EVENTS_FROM +
                " ORDER BY t.ended_at DESC, e.id DESC LIMIT %(limit)s OFFSET %(offset)s",
                {**params, "limit": limit, "offset": offset})
    return EventPage(total=total, events=[EventOut(**r, laminar_url=link(r["laminar_trace_id"]))
                                          for r in page])


@app.get("/api/signals/{signal_id}/event-counts", response_model=list[EventCount])
def count_events(signal_id: int = Depends(own_signal), bucket_minutes: int = Query(ge=1), tz: str = "UTC",
                 since: datetime | None = None, until: datetime | None = None,
                 severity: Literal["info", "warning", "critical"] | None = None,
                 cluster: int | None = None, q: str | None = None, conn=Depends(get_conn)):
    """Events per time bucket and cluster, with the same filters as the events list."""
    params = {"signal": signal_id, "severity": severity, "cluster": cluster, **search(q),
              **time_range(since, until)}
    params["bucket_seconds"] = bucket_seconds(bucket_minutes, params["since"], params["until"])
    params["tz"] = known_zone(conn, tz)
    return [EventCount(**r) for r in rows(
        conn, f"SELECT {BUCKET} AS bucket, cm.cluster_id, count(*) AS events " + EVENTS_FROM +
        " GROUP BY 1, 2 ORDER BY 1, 2", params)]


@app.get("/api/signals/{signal_id}/runs", response_model=RunPage)
def list_runs(signal_id: int = Depends(own_signal), since: datetime | None = None, until: datetime | None = None,
              status: Literal["pending", "running", "done", "failed"] | None = None,
              source: Literal["live", "backfill"] | None = None,
              outcome: Literal["event", "none"] | None = None, q: str | None = None,
              offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=MAX_LIMIT),
              conn=Depends(get_conn), project: Project = Depends(get_project)):
    link = laminar_links(project)
    params = {"signal": signal_id, "status": status, "source": source, "outcome": outcome, **search(q),
              **time_range(since, until)}
    total = conn.execute("SELECT count(*) " + RUNS_FROM, params).fetchone()[0]
    page = rows(conn, RUN_COLUMNS + RUNS_FROM +
                " ORDER BY t.ended_at DESC, r.id DESC LIMIT %(limit)s OFFSET %(offset)s",
                {**params, "limit": limit, "offset": offset})
    return RunPage(total=total, runs=[RunOut(**r, laminar_url=link(r["laminar_trace_id"])) for r in page])


@app.get("/api/signals/{signal_id}/run-counts", response_model=list[RunCount])
def count_runs(signal_id: int = Depends(own_signal), bucket_minutes: int = Query(ge=1), tz: str = "UTC",
               since: datetime | None = None, until: datetime | None = None,
               status: Literal["pending", "running", "done", "failed"] | None = None,
               source: Literal["live", "backfill"] | None = None,
               outcome: Literal["event", "none"] | None = None, q: str | None = None,
               conn=Depends(get_conn)):
    """Finished runs per time bucket by outcome, with the same filters as the runs list."""
    params = {"signal": signal_id, "status": status, "source": source, "outcome": outcome, **search(q),
              **time_range(since, until)}
    params["bucket_seconds"] = bucket_seconds(bucket_minutes, params["since"], params["until"])
    params["tz"] = known_zone(conn, tz)
    return [RunCount(**r) for r in rows(conn, f"""
        SELECT bucket, count(*) FILTER (WHERE status = 'done' AND found) AS event,
               count(*) FILTER (WHERE status = 'done' AND NOT found) AS nothing,
               count(*) FILTER (WHERE status = 'failed') AS failed
        FROM (SELECT {BUCKET} AS bucket, r.status,
                     EXISTS (SELECT 1 FROM signal_events e WHERE e.run_id = r.id) AS found
              {RUNS_FROM} AND r.status IN ('done', 'failed')) finished
        GROUP BY bucket ORDER BY bucket""", params)]


@app.get("/api/signals/{signal_id}/clusters", response_model=ClusterList)
def list_clusters(signal_id: int = Depends(own_signal), since: datetime | None = None, until: datetime | None = None,
                  conn=Depends(get_conn)):
    """The signal's clusters that have events in the range, counted within the range."""
    params = {"signal": signal_id, **time_range(since, until)}
    totals = rows(conn, CLUSTER_TOTALS_SQL, params)[0]
    return ClusterList(**totals, clusters=[ClusterOut(**r) for r in rows(conn, CLUSTERS_SQL, params)])


# ------------------------------------------------------------------ one cluster

class ClusterSummaryOut(BaseModel):
    event_id: int
    summary: str
    cause: str | None


class ClusterExample(BaseModel):
    id: int
    severity: str
    payload: dict
    evidence_labels: list[str]
    analysis: str | None          # the judge's reasoning for the whole run, which can hold up to 5 events
    summary: str | None           # the clusterer's one-sentence summary; None until it's done
    cause: str | None
    laminar_trace_id: str
    session_id: str | None
    trace_ended_at: datetime
    laminar_url: str | None


class ClusterDetail(BaseModel):
    id: int
    name: str | None
    signal_id: int
    signal_name: str
    events: int                   # every event in the cluster, whatever its time
    problem_events: int
    conversations: int            # distinct sessions; a trace without a session counts as its own
    first_event_at: datetime
    last_event_at: datetime
    summaries: list[ClusterSummaryOut]   # most typical first
    examples: list[ClusterExample]


MAX_SUMMARIES = 20
MAX_EXAMPLES = 10
# Members considered when picking summaries and examples, closest to the center first. A cluster
# bigger than this still counts every event; only the picks come from its most typical members.
MEMBERS_CONSIDERED = 500

CONVERSATION = "coalesce(t.session_id, 'trace:' || t.laminar_trace_id::text)"

CLUSTER_SQL = f"""
SELECT c.id, c.name, s.id AS signal_id, s.name AS signal_name, count(*) AS events,
       count(*) FILTER (WHERE e.severity IN ('warning', 'critical')) AS problem_events,
       count(DISTINCT {CONVERSATION}) AS conversations,
       min(t.ended_at) AS first_event_at, max(t.ended_at) AS last_event_at
FROM clusters c
JOIN signals s ON s.id = c.signal_id
JOIN cluster_members cm ON cm.cluster_id = c.id
JOIN signal_events e ON e.id = cm.event_id
JOIN traces t ON t.id = e.trace_id
WHERE c.id = %(cluster)s AND {leaf_cluster("c")}
GROUP BY c.id, c.name, s.id, s.name
"""

# Closest to the cluster's current center first; the distance stored when the event joined is the
# fallback while a center is missing.
CLUSTER_MEMBERS_SQL = f"""
SELECT e.id, e.severity, e.payload, e.evidence_labels, r.analysis, es.summary, es.cause,
       t.laminar_trace_id::text AS laminar_trace_id, t.session_id, t.ended_at AS trace_ended_at,
       {CONVERSATION} AS conversation
FROM cluster_members cm
JOIN clusters c ON c.id = cm.cluster_id
JOIN event_embeddings ee ON ee.event_id = cm.event_id
JOIN signal_events e ON e.id = cm.event_id
JOIN signal_runs r ON r.id = e.run_id
JOIN traces t ON t.id = e.trace_id
LEFT JOIN event_summaries es ON es.event_id = e.id AND es.status = 'done'
WHERE cm.cluster_id = %(cluster)s
ORDER BY ee.embedding <=> c.centroid NULLS LAST, cm.distance NULLS LAST, e.id
LIMIT {MEMBERS_CONSIDERED}
"""


def pick_examples(members, count):
    """`count` members, closest first, spread over conversations: first the closest member of each
    conversation not yet picked, then, once every conversation has one, the closest of the rest."""
    picked, seen = [], set()
    for member in members:
        if len(picked) == count:
            return picked
        if member["conversation"] not in seen:
            picked.append(member)
            seen.add(member["conversation"])
    for member in members:
        if len(picked) == count:
            break
        if member not in picked:
            picked.append(member)
    return sorted(picked, key=members.index)


@app.get("/api/clusters/{cluster_id}", response_model=ClusterDetail)
def get_cluster(cluster_id: int = Depends(own_cluster), examples: int = Query(3, ge=1, le=MAX_EXAMPLES),
                conn=Depends(get_conn), project: Project = Depends(get_project)):
    """One cluster: its counts over all time, its events' summaries and a few example events."""
    found = rows(conn, CLUSTER_SQL, {"cluster": cluster_id})
    if not found:
        raise HTTPException(404, "cluster not found")
    link = laminar_links(project)
    members = rows(conn, CLUSTER_MEMBERS_SQL, {"cluster": cluster_id})
    summaries = [ClusterSummaryOut(event_id=m["id"], summary=m["summary"], cause=m["cause"])
                 for m in members if m["summary"]][:MAX_SUMMARIES]
    return ClusterDetail(
        **found[0], summaries=summaries,
        examples=[ClusterExample(**m, laminar_url=link(m["laminar_trace_id"]))
                  for m in pick_examples(members, examples)])


# ------------------------------------------------------------------ Home

class SignalCost(BaseModel):
    id: int
    name: str
    problem_events: int
    cost_usd: float               # run_cost_usd + clustering_cost_usd
    run_cost_usd: float           # finished judge runs with a known price
    clustering_cost_usd: float    # summaries + cluster naming + embeddings, with a known price
    unpriced_runs: int            # finished runs that made a paid call we couldn't price
    unpriced_summaries: int       # same, for summaries
    unpriced_clustering_calls: int  # same, for naming and embedding calls (llm_usage)


class ProblemCluster(BaseModel):
    id: int
    name: str | None
    signal_id: int
    signal_name: str
    problem_events: int


class SignalCount(BaseModel):
    bucket: datetime
    signal_id: int
    problem_events: int


class Overview(BaseModel):
    signals: list[SignalCost]
    problem_clusters: list[ProblemCluster]   # every cluster with a problem event in range, most first
    problem_counts: list[SignalCount]
    run_counts: list[RunCount]               # finished runs only: pending and running aren't counted
    prices_as_of: str                        # date of the price list behind every cost (prices.json)


# Cost by signal (Home). A signal's cost = its judge runs + its clustering (summaries of its events).
# Both count when their TRACE ended in the range, like every other Home number, so a summary made
# today for last week's event counts last week. Finished rows only (done or failed: a failed call was
# still paid for). "Unpriced" = a paid call was recorded (tokens) but its cost is unknown; a row that
# never made a call (e.g. failed before calling the model) has no tokens and isn't counted at all.
# Cluster naming and embedding calls (llm_usage) have no single trace, so they count by when the
# call was made (created_at) and are added to clustering.
UNPRICED = "{t}.cost_usd IS NULL AND coalesce({t}.input_tokens, 0) + coalesce({t}.output_tokens, 0) > 0"

OVERVIEW_SIGNALS_SQL = """
SELECT s.id, s.name,
       (SELECT count(*) FROM signal_events e
        JOIN signal_versions v ON v.id = e.signal_version_id JOIN traces t ON t.id = e.trace_id
        WHERE v.signal_id = s.id AND e.severity IN ('warning', 'critical') AND {in_range})
           AS problem_events,
       coalesce(rc.cost_usd, 0) + coalesce(sc.cost_usd, 0) + coalesce(lc.cost_usd, 0) AS cost_usd,
       coalesce(rc.cost_usd, 0) AS run_cost_usd,
       coalesce(sc.cost_usd, 0) + coalesce(lc.cost_usd, 0) AS clustering_cost_usd,
       coalesce(rc.unpriced, 0) AS unpriced_runs, coalesce(sc.unpriced, 0) AS unpriced_summaries,
       coalesce(lc.unpriced, 0) AS unpriced_clustering_calls
FROM signals s
LEFT JOIN LATERAL (
    SELECT sum(r.cost_usd) AS cost_usd, count(*) FILTER (WHERE {unpriced_run}) AS unpriced
    FROM signal_runs r
    JOIN signal_versions v ON v.id = r.signal_version_id JOIN traces t ON t.id = r.trace_id
    WHERE v.signal_id = s.id AND r.status IN ('done', 'failed') AND {in_range}
) rc ON true
LEFT JOIN LATERAL (
    SELECT sum(es.cost_usd) AS cost_usd, count(*) FILTER (WHERE {unpriced_summary}) AS unpriced
    FROM event_summaries es
    JOIN signal_events e ON e.id = es.event_id
    JOIN signal_versions v ON v.id = e.signal_version_id JOIN traces t ON t.id = e.trace_id
    WHERE v.signal_id = s.id AND es.status IN ('done', 'failed') AND {in_range}
) sc ON true
LEFT JOIN LATERAL (
    SELECT sum(u.cost_usd) AS cost_usd, count(*) FILTER (WHERE {unpriced_call}) AS unpriced
    FROM llm_usage u
    WHERE u.signal_id = s.id AND u.created_at >= %(since)s
      AND (%(until)s::timestamptz IS NULL OR u.created_at < %(until)s)
) lc ON true
WHERE s.project_id = %(project)s
ORDER BY s.created_at, s.id
"""

IN_RANGE = "t.ended_at >= %(since)s AND (%(until)s::timestamptz IS NULL OR t.ended_at < %(until)s)"

PROBLEM_CLUSTERS_SQL = f"""
SELECT c.id, c.name, s.id AS signal_id, s.name AS signal_name, count(*) AS problem_events
FROM signal_events e
JOIN traces t ON t.id = e.trace_id
JOIN cluster_members cm ON cm.event_id = e.id
JOIN clusters c ON c.id = cm.cluster_id
JOIN signals s ON s.id = c.signal_id
WHERE s.project_id = %(project)s AND {leaf_cluster("c")} AND e.severity IN ('warning', 'critical')
  AND {IN_RANGE}
GROUP BY c.id, c.name, s.id, s.name
ORDER BY problem_events DESC, c.id
"""

PROBLEM_COUNTS_SQL = f"""
SELECT {BUCKET} AS bucket, v.signal_id, count(*) AS problem_events
FROM signal_events e
JOIN signal_versions v ON v.id = e.signal_version_id
JOIN signals s ON s.id = v.signal_id
JOIN traces t ON t.id = e.trace_id
WHERE s.project_id = %(project)s AND e.severity IN ('warning', 'critical') AND {IN_RANGE}
GROUP BY 1, 2 ORDER BY 1, 2
"""

ALL_RUN_COUNTS_SQL = f"""
SELECT bucket, count(*) FILTER (WHERE status = 'done' AND found) AS event,
       count(*) FILTER (WHERE status = 'done' AND NOT found) AS nothing,
       count(*) FILTER (WHERE status = 'failed') AS failed
FROM (SELECT {BUCKET} AS bucket, r.status,
             EXISTS (SELECT 1 FROM signal_events e WHERE e.run_id = r.id) AS found
      FROM signal_runs r
      JOIN signal_versions v ON v.id = r.signal_version_id
      JOIN signals s ON s.id = v.signal_id
      JOIN traces t ON t.id = r.trace_id
      WHERE s.project_id = %(project)s AND r.status IN ('done', 'failed') AND {IN_RANGE}) finished
GROUP BY bucket ORDER BY bucket
"""


@app.get("/api/overview", response_model=Overview)
def overview(bucket_minutes: int = Query(ge=1), tz: str = "UTC", since: datetime | None = None,
             until: datetime | None = None, conn=Depends(get_conn), project: Project = Depends(get_project)):
    """Everything Home shows, counted in SQL."""
    params = {"project": project.id, **time_range(since, until)}
    params["bucket_seconds"] = bucket_seconds(bucket_minutes, params["since"], params["until"])
    params["tz"] = known_zone(conn, tz)
    return Overview(
        signals=[SignalCost(**r) for r in rows(conn, OVERVIEW_SIGNALS_SQL.format(
            in_range=IN_RANGE, unpriced_run=UNPRICED.format(t="r"), unpriced_summary=UNPRICED.format(t="es"),
            unpriced_call=UNPRICED.format(t="u")),
            params)],
        problem_clusters=[ProblemCluster(**r) for r in rows(conn, PROBLEM_CLUSTERS_SQL, params)],
        problem_counts=[SignalCount(**r) for r in rows(conn, PROBLEM_COUNTS_SQL, params)],
        run_counts=[RunCount(**r) for r in rows(conn, ALL_RUN_COUNTS_SQL, params)],
        prices_as_of=prices_as_of(),
    )


# ------------------------------------------------------------------ the form's model picker

class ModelOut(BaseModel):
    id: str
    input_per_1m: float | None      # USD per 1M tokens; None only for an unpriced env default
    output_per_1m: float | None


class ModelList(BaseModel):
    models: list[ModelOut]
    default: str | None             # JUDGE_DEFAULT_MODEL: what a blank model means; None if unset
    prices_as_of: str


def model_out(model):
    p = price_per_1m(model)
    return ModelOut(id=model, input_per_1m=p and p.input_per_1m, output_per_1m=p and p.output_per_1m)


@app.get("/api/models", response_model=ModelList)
def list_models():
    """The picker's curated list with prices. The deployment's default model is always offered,
    even when an operator set JUDGE_DEFAULT_MODEL to one that isn't curated."""
    try:
        default = configured_judge_model()
    except JudgeModelConfigError:
        default = None
    ids = list(CURATED) + ([default] if default and default not in CURATED else [])
    return ModelList(models=[model_out(m) for m in ids], default=default, prices_as_of=prices_as_of())


class ModelCheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str


class ModelCheckOut(BaseModel):
    model: str
    ok: bool
    message: str | None             # why not, when ok is false
    retryable: bool                 # OpenAI couldn't be asked: try again later
    input_per_1m: float | None
    output_per_1m: float | None


@app.post("/api/models/check", response_model=ModelCheckOut)
def check_model(body: ModelCheckIn, conn=Depends(get_conn), project: Project = Depends(get_project),
                key_check=Depends(get_key_access_check)):
    """The form's check of a model, run when the field loses focus. Always 200: a refused model is
    an answer, not an error. Create and edit run the same check again on save."""
    model = body.model.strip()
    if not model:
        raise HTTPException(422, ["model must not be blank"])
    verdict = model_verdict(conn, project, model, key_check)
    out = model_out(model)
    return ModelCheckOut(model=model, ok=verdict.problem is None, message=verdict.problem,
                         retryable=verdict.retryable, input_per_1m=out.input_per_1m,
                         output_per_1m=out.output_per_1m)


# ------------------------------------------------------------------ test on a sample trace

class TestRunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    laminar_trace_id: str
    definition: SignalEdit


class FindingOut(BaseModel):
    severity: str
    fields: dict
    evidence_labels: list[str]
    span_ids: list[str]


class TestRunOut(BaseModel):
    findings: list[FindingOut]
    analysis: str
    model: str
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    cost_usd: float | None


TRACE_SQL = """
SELECT t.id, t.laminar_trace_id::text, t.session_id, t.started_at, t.ended_at, t.status,
       p.laminar_api_url, p.id
FROM traces t
JOIN projects p ON p.id = t.project_id
WHERE t.laminar_trace_id = %s
"""


def get_judge():
    """The judge to call. Tests replace this with a fake."""
    return judge


@app.post("/api/test-run", response_model=TestRunOut)
def test_run(body: TestRunIn, conn=Depends(get_conn), judge_fn=Depends(get_judge),
             project: Project = Depends(get_project)):
    """Judge one stored trace with an unsaved definition. Writes nothing."""
    check(body.definition)
    try:
        trace_uuid = uuid.UUID(body.laminar_trace_id)
    except ValueError:
        raise HTTPException(422, ["laminar_trace_id must be a trace ID (a UUID)"])
    row = conn.execute(TRACE_SQL, (trace_uuid,)).fetchone()
    if row is None or row[7] != project.id:
        raise HTTPException(404, "trace not found: only traces Tripwire has already stored can be tested")
    trace = TraceRow(id=row[0], laminar_trace_id=row[1], session_id=row[2], started_at=row[3],
                     ended_at=row[4], status=row[5])
    d = definition(body.definition)
    # Checks 1-2 only: the run itself is the end-to-end check, so no separate key check first.
    if (body.definition.model or "").strip() and (problem := capability_problem(d["model"])):
        raise HTTPException(422, [problem])
    version = SignalVersion(id=None, signal_id=None, name=body.definition.name.strip(),
                            instruction=d["instruction"], critical_guidance=d["critical_guidance"],
                            output_schema=d["output_schema"], model=d["model"])
    # The project's keys: saved on the Settings page, else the environment's (tripwire/project_keys.py).
    keys = {kind: project_key(conn, row[7], kind) for kind in ("laminar", "openai")}
    missing = [LABELS[kind] for kind, key in keys.items() if key.value is None]
    if missing:
        raise HTTPException(503, f"No {' or '.join(missing)} key yet: add it in Settings, then test again.")
    # The judge's own client: deadline-bound, no retries, and the judge closes it.
    laminar = JudgeLaminarSQL(keys["laminar"].value, row[6])
    try:
        result = judge_fn(laminar, trace, version, openai_api_key=keys["openai"].value)
    except JudgeError as e:
        raise HTTPException(503 if e.retryable else 422, f"the judge couldn't finish: {e}")
    u = result.usage
    return TestRunOut(
        findings=[FindingOut(severity=f.severity, fields=f.fields, evidence_labels=f.evidence_labels,
                             span_ids=f.span_ids) for f in result.findings],
        analysis=result.analysis, model=result.model, input_tokens=u.input_tokens,
        cached_input_tokens=u.cached_input_tokens, output_tokens=u.output_tokens, cost_usd=u.cost_usd)


# ------------------------------------------------------------------ an event's trace, read live from Laminar
# Traces stay in Laminar: the event panel asks for one when it opens. Nothing here is stored.

class TraceSpanOut(BaseModel):
    span_id: str
    parent_span_id: str | None   # None for the trace's root span (the turn itself)
    name: str
    span_type: str               # Laminar's: LLM, TOOL, DEFAULT, ...
    started_at: datetime
    ended_at: datetime
    status: str | None
    model: str | None
    input: Any                   # decoded JSON when Laminar stored JSON, else the text
    output: Any
    error: str | None            # "Type: message" from the span's exception event, when it failed
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    evidence: bool               # the judge cited this span for the event


class EarlierToolCallOut(BaseModel):
    name: str
    input: Any
    failed: bool


class EarlierTurnOut(BaseModel):
    input: Any
    output: Any
    tool_calls: list[EarlierToolCallOut] = []  # SIG-122: the tools the judge sees for this turn (no outputs)


class TraceOut(BaseModel):
    laminar_trace_id: str
    spans: list[TraceSpanOut]            # start-time order
    earlier_turns: list[EarlierTurnOut]  # up to 5 earlier turns of the same session, oldest first
    older_turns_left_out: bool = False   # the session has turns older than these (the judge is told so)


EVENT_TRACE_SQL = """
SELECT t.laminar_trace_id::text, t.started_at, t.session_id, e.span_ids
FROM signal_events e
JOIN traces t ON t.id = e.trace_id
WHERE e.id = %s AND t.project_id = %s
"""

# Token and cost columns, kept out of the judge's SPANS_SQL so an older Laminar without them
# can't break judging: if this query fails, the trace is shown without them.
SPAN_USAGE_SQL = """
SELECT span_id, input_tokens, output_tokens, total_cost
FROM spans
WHERE trace_id = {trace_id:UUID}
  AND start_time >= toDateTime64({since:String}, 6, 'UTC')
"""

TRACE_FETCH_SECONDS = 15


async def _fetch_trace(laminar, trace_id, started_at, session_id):
    deadline = asyncio.get_running_loop().time() + TRACE_FETCH_SECONDS
    try:
        spans = await fetch_spans_async(laminar, trace_id, started_at, deadline=deadline)
        earlier = await fetch_earlier_turns_async(laminar, session_id, started_at, deadline=deadline)
        try:
            usage = await laminar.query(SPAN_USAGE_SQL, _span_parameters(trace_id, started_at),
                                        deadline=deadline)
        except LaminarUnavailable:
            raise
        except LaminarError as e:
            log.warning("trace %s: no token/cost columns (%s); showing the trace without them", trace_id, e)
            usage = []
    finally:
        await laminar.aclose()
    return spans, earlier, {row["span_id"]: row for row in usage}


def fetch_trace(api_key, api_url, trace_id, started_at, session_id):
    """Spans, earlier turns and per-span usage of one trace, from Laminar."""
    return asyncio.run(_fetch_trace(JudgeLaminarSQL(api_key, api_url), trace_id, started_at, session_id))


def get_trace_fetcher():
    """The Laminar fetch to call. Tests replace this with a fake."""
    return fetch_trace


def _span_out(span, usage, evidence):
    failed = span["status"] == "error"
    return TraceSpanOut(
        span_id=span["span_id"],
        parent_span_id=None if span["parent_span_id"] == ROOT_PARENT_ID else span["parent_span_id"],
        name=span["name"], span_type=span["span_type"],
        started_at=parse_laminar_time(span["started_utc"]), ended_at=parse_laminar_time(span["ended_utc"]),
        status=span["status"], model=span.get("model") or None,
        input=_decode(span["input"]), output=_decode(span["output"]),
        error=(_exception_details(span.get("events")) or None) if failed else None,
        input_tokens=usage.get("input_tokens") or None, output_tokens=usage.get("output_tokens") or None,
        cost_usd=usage.get("total_cost") or None,
        evidence=span["span_id"] in evidence)


class EventDetail(EventOut):
    signal_id: int
    signal_name: str              # the signal's current name
    fields: list[str]             # the event's version's field names, in order (the panel lists them)


@app.get("/api/events/{event_id}", response_model=EventDetail)
def get_event(event_id: int, conn=Depends(get_conn), project: Project = Depends(get_project)):
    """One event, for an event panel opened outside its signal's events list (the Traces page, or a
    link to an event that isn't on the list's current page)."""
    row = rows(conn, EVENT_COLUMNS + """, v.signal_id, s.name AS signal_name,
            ARRAY(SELECT f->>'name' FROM jsonb_array_elements(v.output_schema) f) AS fields
        FROM signal_events e
        JOIN signal_versions v ON v.id = e.signal_version_id
        JOIN signals s ON s.id = v.signal_id
        JOIN signal_runs r ON r.id = e.run_id
        JOIN traces t ON t.id = e.trace_id
        LEFT JOIN cluster_members cm ON cm.event_id = e.id
        WHERE e.id = %(event)s AND t.project_id = %(project)s""", {"event": event_id, "project": project.id})
    if not row:
        raise HTTPException(404, "event not found")
    return EventDetail(**row[0], laminar_url=laminar_links(project)(row[0]["laminar_trace_id"]))


@app.get("/api/events/{event_id}/trace", response_model=TraceOut)
def event_trace(event_id: int, conn=Depends(get_conn), project: Project = Depends(get_project),
                fetch=Depends(get_trace_fetcher)):
    """The event's trace for the event panel: its spans (cited ones marked) and earlier turns."""
    row = conn.execute(EVENT_TRACE_SQL, (event_id, project.id)).fetchone()
    if row is None:
        raise HTTPException(404, "event not found")
    laminar_id, started_at, session_id, span_ids = row
    return read_trace(conn, project, fetch, laminar_id, started_at, session_id, span_ids)


def read_trace(conn, project, fetch, laminar_id, started_at, session_id, evidence_span_ids):
    """One trace read live from Laminar, with the given spans marked as evidence."""
    span_ids = evidence_span_ids
    key = project_key(conn, project.id, "laminar")
    if key.value is None:
        raise HTTPException(503, f"This project has no {LABELS['laminar']} key yet.")
    try:
        spans, earlier, usage = fetch(key.value, project.api_url, laminar_id, started_at, session_id)
    except (LaminarUnavailable, TimeoutError):
        raise HTTPException(502, "Laminar didn't respond. Try again in a moment.")
    except LookupError:
        raise HTTPException(404, "Laminar has no spans for this trace. It may have been deleted.")
    except LaminarError as e:
        raise HTTPException(502, f"Laminar refused the request ({e}). Check the project's Laminar key.")
    evidence = set(span_ids or [])
    return TraceOut(
        laminar_trace_id=laminar_id,
        spans=[_span_out(s, usage.get(s["span_id"], {}), evidence) for s in spans],
        earlier_turns=[_earlier_turn_out(t) for t in earlier.turns],
        older_turns_left_out=earlier.older_left_out)


def _earlier_turn_out(turn):
    return EarlierTurnOut(
        input=_decode(turn["input"]), output=_decode(turn["output"]),
        tool_calls=[EarlierToolCallOut(name=c["name"], input=_decode(c["input"]), failed=c["failed"])
                    for c in turn.get("tool_calls", [])])


# ------------------------------------------------------------------ Traces page
# Every trace the poller stored, newest first, with the previews it saved (poller/preview.py) and the
# signals that fired on it. Listing never asks Laminar; opening one reads it live (read_trace).

class TraceSignalOut(BaseModel):
    signal_id: int
    name: str
    severity: str                 # the worst of its events on this trace: critical > warning > info
    event_ids: list[int]          # newest first; the page links each to the signal's event panel


class TraceEventOut(BaseModel):
    id: int
    signal_id: int
    signal_name: str
    severity: str


class TraceListItem(BaseModel):
    id: int
    laminar_trace_id: str
    name: str | None              # None for traces stored before previews, or when Laminar had none
    user_id: str | None
    session_id: str | None
    status: str
    started_at: datetime
    ended_at: datetime
    input_preview: str | None
    output_preview: str | None
    signals: list[TraceSignalOut]  # empty when no signal fired (or none ran yet)
    events: list[TraceEventOut]   # every event on the trace, worst severity first, then newest
    evidence_span_ids: list[str]  # every span any of its events cites: flagged when the trace is opened
    llm_call_on_top: bool         # the top step is an LLM call (no @observe step): see LLM_CALL_ON_TOP
    laminar_url: str | None


class TracePage(BaseModel):
    total: int                    # traces matching the filters, before paging
    llm_call_on_top: int          # how many of them have an LLM call as their top step
    traces: list[TraceListItem]


# The signals that fired on one trace (alias t), worst severity first: a JSON list for TraceSignalOut.
TRACE_SIGNALS = """
coalesce((
    SELECT json_agg(json_build_object('signal_id', fired.signal_id, 'name', fired.name,
                                      'severity', fired.severity, 'event_ids', fired.event_ids)
                    ORDER BY fired.rank DESC, fired.name)
    FROM (
        SELECT s.id AS signal_id, s.name,
               max(CASE e.severity WHEN 'critical' THEN 3 WHEN 'warning' THEN 2 ELSE 1 END) AS rank,
               (array_agg(e.severity ORDER BY CASE e.severity WHEN 'critical' THEN 3
                                                               WHEN 'warning' THEN 2 ELSE 1 END DESC))[1]
                   AS severity,
               array_agg(e.id ORDER BY e.id DESC) AS event_ids
        FROM signal_events e
        JOIN signal_versions v ON v.id = e.signal_version_id
        JOIN signals s ON s.id = v.signal_id
        WHERE e.trace_id = t.id
        GROUP BY s.id, s.name
    ) fired), '[]') AS signals
"""

# Every event on one trace (alias t), worst severity first, then newest: a JSON list for TraceEventOut.
TRACE_EVENTS = """
coalesce((
    SELECT json_agg(json_build_object('id', e.id, 'signal_id', s.id, 'signal_name', s.name,
                                      'severity', e.severity)
                    ORDER BY CASE e.severity WHEN 'critical' THEN 3 WHEN 'warning' THEN 2 ELSE 1 END DESC,
                             e.id DESC)
    FROM signal_events e
    JOIN signal_versions v ON v.id = e.signal_version_id
    JOIN signals s ON s.id = v.signal_id
    WHERE e.trace_id = t.id), '[]') AS events
"""

# A trace whose top step is an LLM call: the app didn't wrap the turn in its own step (@observe), so
# Laminar made each LLM call its own trace. The judge reads a top step's input as the user's message
# and skips its output, so it never sees the reply. Read from the stored previews, without asking
# Laminar. Both must look like an LLM call's:
# - input: a list of chat messages, [{"role": ...}] or [{"content": ...}] (Laminar may sort the keys);
# - output: a list of messages ([{"role"/"content": ...}]), of OpenAI choices
#   ([{"finish_reason"/"index"/"message": ...}]), or of OpenAI Responses API output items, which start
#   with their ID. Only OpenAI's ID prefixes count: "msg_" for a reply, "fc_"/"ctc_" for a tool call,
#   "rs_" for reasoning, and the built-in tools' calls (web and file search, code interpreter, image
#   generation, computer, local shell, MCP). An app's own records with IDs like "doc_1" don't.
# The output matters: an app's own @observe step may take the whole chat history as its input, but it
# returns the reply (text, or an object of the app's own), not a list of messages. Traces without
# previews count as fine. The Traces page uses this one rule for the list and for an opened trace.
LLM_CALL_ON_TOP = r"""coalesce(t.input_preview ~ '^\[\s*\{\s*"(role|content)"\s*:'
    AND t.output_preview ~ ('^\[\s*\{\s*("(role|content|finish_reason|index|message)"\s*:'
                            '|"id"\s*:\s*"(msg|fc|ctc|rs|ws|fs|ci|ig|cu|lsh|mcp|mcpl|mcpr)_)'),
    false)"""

TRACE_COLUMNS = f"""
SELECT t.id, t.laminar_trace_id::text AS laminar_trace_id, t.name, t.user_id, t.session_id, t.status,
       t.started_at, t.ended_at, t.input_preview, t.output_preview, {TRACE_SIGNALS}, {TRACE_EVENTS},
       {LLM_CALL_ON_TOP} AS llm_call_on_top,
       (SELECT coalesce(array_agg(DISTINCT span ORDER BY span), '{{}}')
        FROM signal_events e, unnest(e.span_ids) span WHERE e.trace_id = t.id) AS evidence_span_ids
"""

# FROM + WHERE shared by the list and its total, so they always agree. By trace end, like every list.
TRACES_FROM = """
FROM traces t
WHERE t.project_id = %(project)s AND t.ended_at >= %(since)s
  AND (%(until)s::timestamptz IS NULL OR t.ended_at < %(until)s)
  AND (%(status)s::text IS NULL OR t.status = %(status)s)
  AND (%(user_id)s::text IS NULL OR t.user_id = %(user_id)s)
  AND (%(session_id)s::text IS NULL OR t.session_id = %(session_id)s)
  AND (%(signals)s::text IS NULL
       OR (%(signals)s = 'fired') = EXISTS (SELECT 1 FROM signal_events e WHERE e.trace_id = t.id))
  AND (%(pattern)s::text IS NULL
       OR t.laminar_trace_id::text ILIKE %(pattern)s
       OR t.input_preview ILIKE %(pattern)s
       OR t.output_preview ILIKE %(pattern)s
       OR t.name ILIKE %(pattern)s
       OR t.user_id ILIKE %(pattern)s
       OR t.session_id ILIKE %(pattern)s)
"""


def trace_item(row, link):
    return TraceListItem(**row, laminar_url=link(row["laminar_trace_id"]))


@app.get("/api/traces", response_model=TracePage)
def list_traces(since: datetime | None = None, until: datetime | None = None,
                status: Literal["success", "error"] | None = None,
                signals: Literal["fired", "none"] | None = None,
                user_id: str | None = None, session_id: str | None = None, q: str | None = None,
                offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=MAX_LIMIT),
                conn=Depends(get_conn), project: Project = Depends(get_project)):
    """One page of the project's traces, newest first. `signals`: only traces where a signal fired
    ("fired") or none did ("none"). `q` searches the previews, name and IDs."""
    params = {"project": project.id, "status": status, "signals": signals,
              "user_id": user_id or None, "session_id": session_id or None, **search(q),
              **time_range(since, until)}
    total, llm_call_on_top = conn.execute(
        f"SELECT count(*), count(*) FILTER (WHERE {LLM_CALL_ON_TOP}) " + TRACES_FROM, params).fetchone()
    page = rows(conn, TRACE_COLUMNS + TRACES_FROM +
                " ORDER BY t.ended_at DESC, t.id DESC LIMIT %(limit)s OFFSET %(offset)s",
                {**params, "limit": limit, "offset": offset})
    link = laminar_links(project)
    return TracePage(total=total, llm_call_on_top=llm_call_on_top,
                     traces=[trace_item(r, link) for r in page])


class TraceCount(BaseModel):
    bucket: datetime              # start of the bucket, aligned to the clock like the UI's makeBuckets
    traces: int
    with_problems: int            # traces with a warning or critical event ("problem", as on Home)


@app.get("/api/traces/counts", response_model=list[TraceCount])
def count_traces(bucket_minutes: int = Query(ge=1), tz: str = "UTC",
                 since: datetime | None = None, until: datetime | None = None,
                 status: Literal["success", "error"] | None = None,
                 signals: Literal["fired", "none"] | None = None,
                 user_id: str | None = None, session_id: str | None = None, q: str | None = None,
                 conn=Depends(get_conn), project: Project = Depends(get_project)):
    """Traces per time bucket, and how many had a problem: the Traces page's bar chart. Same filters as
    the list, so the bars always add up to its total. A problem is a warning or critical event, as on
    Home: info events are notable, not problems, and a signal that fires on every trace (Intent
    Classifier) would otherwise turn every bar red."""
    params = {"project": project.id, "status": status, "signals": signals,
              "user_id": user_id or None, "session_id": session_id or None, **search(q),
              **time_range(since, until)}
    params["bucket_seconds"] = bucket_seconds(bucket_minutes, params["since"], params["until"])
    params["tz"] = known_zone(conn, tz)
    return [TraceCount(**r) for r in rows(conn, f"""
        SELECT bucket, count(*) AS traces, count(*) FILTER (WHERE found) AS with_problems
        FROM (SELECT {BUCKET} AS bucket,
                     EXISTS (SELECT 1 FROM signal_events e WHERE e.trace_id = t.id
                                   AND e.severity IN ('warning', 'critical')) AS found
              {TRACES_FROM}) listed
        GROUP BY bucket ORDER BY bucket""", params)]


# ---- the Traces page grouped by conversation (session ID): one row per conversation with traces in the
# range. Traces with no session ID aren't in any conversation, so they only appear in the plain list.

class ConversationSignalOut(BaseModel):
    signal_id: int
    name: str
    severity: str                 # the worst of its events in the conversation
    events: int


class ConversationOut(BaseModel):
    session_id: str
    user_id: str | None           # the most recent trace's user, when the app sent one
    traces: int                   # in the range
    started_at: datetime
    last_activity: datetime       # the newest trace's end
    first_input: str | None       # the earliest trace's input preview, when there is one
    signals: list[ConversationSignalOut]


class ConversationPage(BaseModel):
    total: int                    # conversations matching the filters, before paging
    conversations: list[ConversationOut]


# One row per conversation from the range's traces; %(…)s filters as in TRACES_FROM. Search matches the
# session or user ID, or any of the conversation's previews.
CONVERSATIONS_FROM = """
FROM (
    SELECT t.session_id,
           (array_agg(t.user_id ORDER BY t.ended_at DESC) FILTER (WHERE t.user_id IS NOT NULL))[1] AS user_id,
           count(*) AS traces, min(t.started_at) AS started_at, max(t.ended_at) AS last_activity,
           (array_agg(t.input_preview ORDER BY t.started_at) FILTER (WHERE t.input_preview IS NOT NULL))[1]
               AS first_input,
           array_agg(t.id) AS trace_ids
    FROM traces t
    WHERE t.project_id = %(project)s AND t.session_id IS NOT NULL AND t.ended_at >= %(since)s
      AND (%(until)s::timestamptz IS NULL OR t.ended_at < %(until)s)
      AND (%(user_id)s::text IS NULL OR t.user_id = %(user_id)s)
      AND (%(session_id)s::text IS NULL OR t.session_id = %(session_id)s)
    GROUP BY t.session_id
    HAVING %(pattern)s::text IS NULL
        OR t.session_id ILIKE %(pattern)s
        OR bool_or(t.user_id ILIKE %(pattern)s OR t.input_preview ILIKE %(pattern)s
                   OR t.output_preview ILIKE %(pattern)s)
) c
WHERE %(signals)s::text IS NULL
   OR (%(signals)s = 'fired') = EXISTS (SELECT 1 FROM signal_events e WHERE e.trace_id = ANY (c.trace_ids))
"""

CONVERSATION_COLUMNS = """
SELECT c.session_id, c.user_id, c.traces, c.started_at, c.last_activity, c.first_input,
       coalesce((
           SELECT json_agg(json_build_object('signal_id', fired.signal_id, 'name', fired.name,
                                             'severity', fired.severity, 'events', fired.events)
                           ORDER BY fired.rank DESC, fired.name)
           FROM (
               SELECT s.id AS signal_id, s.name, count(*) AS events,
                      max(CASE e.severity WHEN 'critical' THEN 3 WHEN 'warning' THEN 2 ELSE 1 END) AS rank,
                      (array_agg(e.severity ORDER BY CASE e.severity WHEN 'critical' THEN 3
                                                                      WHEN 'warning' THEN 2 ELSE 1 END DESC))[1]
                          AS severity
               FROM signal_events e
               JOIN signal_versions v ON v.id = e.signal_version_id
               JOIN signals s ON s.id = v.signal_id
               WHERE e.trace_id = ANY (c.trace_ids)
               GROUP BY s.id, s.name
           ) fired), '[]') AS signals
"""


@app.get("/api/conversations", response_model=ConversationPage)
def list_conversations(since: datetime | None = None, until: datetime | None = None,
                       signals: Literal["fired", "none"] | None = None, user_id: str | None = None,
                       session_id: str | None = None, q: str | None = None, offset: int = Query(0, ge=0),
                       limit: int = Query(100, ge=1, le=MAX_LIMIT),
                       conn=Depends(get_conn), project: Project = Depends(get_project)):
    """The Traces page grouped by conversation, most recently active first. `signals`: only conversations
    where a signal fired on some trace ("fired") or on none ("none"). `session_id`: just that conversation
    (the conversation panel opened from a trace)."""
    params = {"project": project.id, "signals": signals, "user_id": user_id or None,
              "session_id": session_id or None, **search(q),
              **time_range(since, until)}
    total = conn.execute("SELECT count(*) " + CONVERSATIONS_FROM, params).fetchone()[0]
    page = rows(conn, CONVERSATION_COLUMNS + CONVERSATIONS_FROM +
                " ORDER BY c.last_activity DESC, c.session_id LIMIT %(limit)s OFFSET %(offset)s",
                {**params, "limit": limit, "offset": offset})
    return ConversationPage(total=total, conversations=[ConversationOut(**r) for r in page])


# ---- one whole conversation, read live from Laminar in one query: every turn's spans, oldest turn first.

MAX_CONVERSATION_TURNS = 50   # the newest turns of a longer conversation; the response says it was cut


class ConversationTurnOut(BaseModel):
    trace_id: int                 # Tripwire's, for links to the trace
    laminar_trace_id: str
    started_at: datetime
    spans: list[TraceSpanOut]     # start-time order; empty if Laminar no longer has the trace


class ConversationSpansOut(BaseModel):
    session_id: str
    turns: list[ConversationTurnOut]
    earlier_turns_left_out: int   # turns older than the newest MAX_CONVERSATION_TURNS, not shown


CONVERSATION_TRACES_SQL = """
SELECT t.id, t.laminar_trace_id::text AS laminar_trace_id, t.started_at,
       (SELECT coalesce(array_agg(DISTINCT span), '{}')
        FROM signal_events e, unnest(e.span_ids) span WHERE e.trace_id = t.id) AS evidence_span_ids,
       count(*) OVER () AS turns
FROM traces t
WHERE t.project_id = %s AND t.session_id = %s
ORDER BY t.started_at DESC, t.id DESC
LIMIT %s
"""

# The judge's span columns (judge/fetch.py SPANS_SQL), for several traces at once.
CONVERSATION_SPANS_SQL = """
SELECT trace_id, span_id, parent_span_id, name, span_type,
       toString(start_time, 'UTC') AS started_utc,
       toString(end_time, 'UTC') AS ended_utc,
       input, output, status, events, model
FROM spans
WHERE trace_id IN {trace_ids:Array(UUID)}
  AND start_time >= toDateTime64({since:String}, 6, 'UTC')
ORDER BY start_time, span_id
"""

CONVERSATION_USAGE_SQL = """
SELECT span_id, input_tokens, output_tokens, total_cost
FROM spans
WHERE trace_id IN {trace_ids:Array(UUID)}
  AND start_time >= toDateTime64({since:String}, 6, 'UTC')
"""


async def _fetch_conversation(laminar, trace_ids, since):
    deadline = asyncio.get_running_loop().time() + TRACE_FETCH_SECONDS
    params = {"trace_ids": trace_ids,
              "since": (since.astimezone(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S.%f")}
    try:
        spans = await laminar.query(CONVERSATION_SPANS_SQL, params, deadline=deadline)
        try:
            usage = await laminar.query(CONVERSATION_USAGE_SQL, params, deadline=deadline)
        except LaminarUnavailable:
            raise
        except LaminarError as e:
            log.warning("conversation: no token/cost columns (%s); showing it without them", e)
            usage = []
    finally:
        await laminar.aclose()
    return spans, {row["span_id"]: row for row in usage}


def fetch_conversation(api_key, api_url, trace_ids, since):
    """Every span of the given traces, and per-span usage, from Laminar in one go."""
    return asyncio.run(_fetch_conversation(JudgeLaminarSQL(api_key, api_url), trace_ids, since))


def get_conversation_fetcher():
    """The Laminar fetch to call. Tests replace this with a fake."""
    return fetch_conversation


@app.get("/api/conversations/spans", response_model=ConversationSpansOut)
def conversation_spans(session_id: str, conn=Depends(get_conn), project: Project = Depends(get_project),
                       fetch=Depends(get_conversation_fetcher)):
    """A whole conversation for the conversation panel: its newest MAX_CONVERSATION_TURNS turns, oldest
    first, each with its spans and every span its events cited marked."""
    traces = rows(conn, CONVERSATION_TRACES_SQL, (project.id, session_id, MAX_CONVERSATION_TURNS))
    if not traces:
        raise HTTPException(404, "conversation not found")
    traces.reverse()
    key = project_key(conn, project.id, "laminar")
    if key.value is None:
        raise HTTPException(503, f"This project has no {LABELS['laminar']} key yet.")
    try:
        spans, usage = fetch(key.value, project.api_url, [t["laminar_trace_id"] for t in traces],
                             traces[0]["started_at"])
    except (LaminarUnavailable, TimeoutError):
        raise HTTPException(502, "Laminar didn't respond. Try again in a moment.")
    except LaminarError as e:
        raise HTTPException(502, f"Laminar refused the request ({e}). Check the project's Laminar key.")
    by_trace = {}
    for span in spans:
        by_trace.setdefault(str(span["trace_id"]), []).append(span)
    turns = []
    for t in traces:
        evidence = set(t["evidence_span_ids"])
        turns.append(ConversationTurnOut(
            trace_id=t["id"], laminar_trace_id=t["laminar_trace_id"], started_at=t["started_at"],
            spans=[_span_out(s, usage.get(s["span_id"], {}), evidence)
                   for s in by_trace.get(t["laminar_trace_id"], [])]))
    return ConversationSpansOut(session_id=session_id, turns=turns,
                                earlier_turns_left_out=max(0, traces[0]["turns"] - len(traces)))


def own_trace(conn, project, trace_id):
    row = rows(conn, TRACE_COLUMNS + "FROM traces t WHERE t.id = %(id)s AND t.project_id = %(project)s",
               {"id": trace_id, "project": project.id})
    if not row:
        raise HTTPException(404, "trace not found")
    return row[0]


@app.get("/api/traces/{trace_id}", response_model=TraceListItem)
def get_trace(trace_id: int, conn=Depends(get_conn), project: Project = Depends(get_project)):
    """One trace's row (previews and signals), from Postgres: the panel's header, even from a link."""
    return trace_item(own_trace(conn, project, trace_id), laminar_links(project))


@app.get("/api/traces/{trace_id}/spans", response_model=TraceOut)
def trace_spans(trace_id: int, conn=Depends(get_conn), project: Project = Depends(get_project),
                fetch=Depends(get_trace_fetcher)):
    """The whole trace, read live from Laminar like an event's, with every span any of its events cited
    marked as evidence."""
    row = own_trace(conn, project, trace_id)
    return read_trace(conn, project, fetch, row["laminar_trace_id"], row["started_at"], row["session_id"],
                      row["evidence_span_ids"])


# Settings page: Slack (slack_settings.py) before the keys' /{kind} routes (settings.py), so
# /api/settings/slack isn't read as a key kind.
from .slack_settings import router as slack_settings_router  # noqa: E402
app.include_router(slack_settings_router)
from .settings import router as settings_router  # noqa: E402
app.include_router(settings_router)
from .identity import router as identity_router  # noqa: E402
app.include_router(identity_router)
from .setup import router as setup_router  # noqa: E402
app.include_router(setup_router)
from .members import router as members_router  # noqa: E402
app.include_router(members_router)
from .workspaces import router as workspaces_router  # noqa: E402
app.include_router(workspaces_router)
from ..connect import files as connect_files  # noqa: E402
app.include_router(connect_files.router)

# dev view: the developer page's endpoint (dev.py). To remove it, delete this block and dev.py.
from .dev import router as dev_router  # noqa: E402
app.include_router(dev_router)
