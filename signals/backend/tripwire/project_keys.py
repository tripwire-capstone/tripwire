"""The API keys a project uses: the ones saved for it (Settings page, or connecting it on the setup page).

    key = project_key(conn, project_id, "openai")
    key.value    # the key to use, or None when none is saved
    key.source   # "saved" | "missing"

Saved keys live encrypted on `projects` (tripwire/crypto.py). There's no fallback to keys in the
environment: projects are created by people, so a deploy's own keys (.env, SSM) never belong to
one of them, and a project without a saved key simply isn't polled or judged.

A saved key that can't be decrypted (TRIPWIRE_SECRET_KEY changed or missing) is never an error
here: it counts as missing, and `unreadable` is True so the Settings page can say "set it again".

Workers look keys up on every loop, so a key saved on the Settings page is used without a restart.
They report what they found through a KeyWatch, which logs only when it changes (missing, back,
replaced): one line, not one per loop. A restart logs the current state once more.
"""

import os
from dataclasses import dataclass

from psycopg import sql

from . import crypto


# kind -> (encrypted column, hint column)
KINDS = {
    "laminar": ("laminar_api_key_encrypted", "laminar_api_key_hint"),
    "openai": ("openai_api_key_encrypted", "openai_api_key_hint"),
    # The ingest-only key shown in the setup page's agent prompt; the workers never use it.
    "laminar_ingest": ("laminar_ingest_key_encrypted", "laminar_ingest_key_hint"),
}


@dataclass(frozen=True)
class ProjectKey:
    value: str | None = None     # the key to use; never logged or returned by the API
    source: str = "missing"      # "saved" or "missing"
    hint: str | None = None      # "TGmC...vvzt", safe to show
    unreadable: bool = False     # a saved key exists but doesn't decrypt


def hint_for(key):
    """First 4 and last 4 characters, as Laminar shows its keys. Short keys show only the end."""
    return f"{key[:4]}...{key[-4:]}" if len(key) >= 16 else f"...{key[-4:]}"


def project_key(conn, project_id, kind, environ=os.environ):
    """`environ` only supplies TRIPWIRE_SECRET_KEY, to decrypt the saved key."""
    encrypted_column, hint_column = KINDS[kind]
    row = conn.execute(
        sql.SQL("SELECT {}, {} FROM projects WHERE id = %s").format(
            sql.Identifier(encrypted_column), sql.Identifier(hint_column)),
        (project_id,)).fetchone()
    stored, stored_hint = row if row else (None, None)
    return resolve(stored, stored_hint, environ)


def resolve(stored, stored_hint, environ=os.environ):
    """The key to use from a project's stored value: saved, or missing (none, or unreadable)."""
    if stored is None:
        return ProjectKey()
    try:
        return ProjectKey(crypto.decrypt(stored, environ), "saved", stored_hint)
    except (crypto.SecretKeyError, crypto.UnreadableError):
        return ProjectKey(unreadable=True)   # KeyWatch logs it once


def save_key(conn, project_id, kind, key, environ=os.environ):
    """Encrypt and store `key`. Raises crypto.SecretKeyError when there's no master key."""
    encrypted_column, hint_column = KINDS[kind]
    conn.execute(
        sql.SQL("UPDATE projects SET {} = %s, {} = %s WHERE id = %s").format(
            sql.Identifier(encrypted_column), sql.Identifier(hint_column)),
        (crypto.encrypt(key, environ), hint_for(key), project_id))


def clear_key(conn, project_id, kind):
    """Forget the saved key: the project has none until one is saved again."""
    encrypted_column, hint_column = KINDS[kind]
    conn.execute(
        sql.SQL("UPDATE projects SET {} = NULL, {} = NULL WHERE id = %s").format(
            sql.Identifier(encrypted_column), sql.Identifier(hint_column)),
        (project_id,))


def any_project_key(conn, kind, environ=os.environ):
    """Whether any project has a saved `kind` key. For workers that
    serve every project, like the clusterer's health check."""
    return any(project_key(conn, project_id, kind, environ).value is not None
               for (project_id,) in conn.execute("SELECT id FROM projects"))


LABELS = {"laminar": "Laminar", "openai": "OpenAI", "laminar_ingest": "Laminar ingest"}


class KeyWatch:
    """Logs a worker's keys only when they change, so a missing key is one line, not one per loop.

        watch = KeyWatch(log)
        key = watch.check(f"project {name}", "laminar", project_key(conn, project_id, "laminar"))

    Returns the key unchanged. Thread-safe enough for the runner: a duplicate line at worst.
    """

    def __init__(self, logger):
        self._log = logger
        self._seen = {}

    def check(self, where, kind, key):
        state = (key.source, key.hint, key.unreadable)
        if self._seen.get((where, kind)) != state:
            self._seen[(where, kind)] = state
            label = LABELS[kind]
            if key.unreadable:
                self._log.warning("%s: the saved %s key can't be read (TRIPWIRE_SECRET_KEY changed or "
                                  "missing): set it again in Settings", where, label)
            if key.value is None:
                self._log.warning("%s: no %s key: add it in Settings", where, label)
            else:
                self._log.info("%s: using the %s key saved in Settings (%s)", where, label, key.hint)
        return key
