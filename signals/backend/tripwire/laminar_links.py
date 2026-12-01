"""Whether Tripwire links to Laminar's own pages (event panels, Slack alerts, MCP examples).

Development only: people never use Laminar, so the deploy turns them off with
TRIPWIRE_LAMINAR_LINKS=false (infra/stack/tripwire.tf). Default on, for local development.
"""

import os


def laminar_links():
    return os.environ.get("TRIPWIRE_LAMINAR_LINKS", "").strip().lower() not in ("0", "false", "no", "off")
