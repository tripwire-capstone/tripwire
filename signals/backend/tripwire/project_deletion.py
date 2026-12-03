"""Deleting a project: its Laminar project (keys and traces) first, then Tripwire's row, which takes
all of the project's data with it (the migration made every link cascade). A workspace left with
no project goes too.

The API marks the project (projects.deleting_since), which hides it and stops its workers, then
tries to finish at once. If Laminar can't be reached or stops half way (it purges traces after
removing the project, and a repeat finishes the purge), the project stays marked and the poller
tries again every loop until Laminar confirms. Tripwire never forgets a project whose traces may
still exist.

A deletion that fails for any other reason (say a table whose link doesn't cascade) is logged and
left marked, so the poller keeps polling the other projects instead of crashing on it every loop.
"""

import logging

import psycopg

from .laminar_admin import LaminarAdminError

log = logging.getLogger("project_deletion")


def mark(conn, project_id):
    conn.execute("UPDATE projects SET deleting_since = coalesce(deleting_since, now()) WHERE id = %s",
                 (project_id,))


def finish(conn, project_id, laminar):
    """Finish deleting one marked project. Returns True when it's gone, False to try again later."""
    row = conn.execute("""SELECT laminar_project_id::text, workspace_id FROM projects
                          WHERE id = %s AND deleting_since IS NOT NULL""", (project_id,)).fetchone()
    if row is None:
        return True
    laminar_project_id, workspace_id = row
    if laminar_project_id:
        if laminar is None:
            log.warning("project %s: can't delete its Laminar project without LAMINAR_FRONTEND_URL", project_id)
            return False
        try:
            laminar.delete_project(laminar_project_id)
        except LaminarAdminError as error:
            log.warning("project %s: Laminar didn't finish deleting it (%s); trying again later", project_id, error)
            return False
    with conn.transaction():
        conn.execute("DELETE FROM projects WHERE id = %s", (project_id,))
        conn.execute("DELETE FROM workspaces w WHERE id = %s AND NOT EXISTS "
                     "(SELECT 1 FROM projects p WHERE p.workspace_id = w.id)", (workspace_id,))
    log.info("deleted project %s and its Laminar project", project_id)
    return True


def finish_pending(conn, laminar):
    """Every marked project's deletion, tried once. For the poller's loop."""
    for (project_id,) in conn.execute("SELECT id FROM projects WHERE deleting_since IS NOT NULL ORDER BY id").fetchall():
        try:
            finish(conn, project_id, laminar)
        except psycopg.OperationalError:
            raise   # Postgres is unreachable: the poller's loop waits and retries
        except Exception:
            # finish's DELETE runs in its own transaction, rolled back here, so the connection is
            # still usable for the next project
            log.exception("project %s: couldn't finish deleting it; trying again next loop", project_id)
