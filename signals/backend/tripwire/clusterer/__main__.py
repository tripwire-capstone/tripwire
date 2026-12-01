"""The clusterer: python -m tripwire.clusterer

Two modes, chosen by CLUSTERER_MODE (decided Nov 11):
  * real (default since the prepare half landed): steps 1-5 (prepare, assign, group, name,
    centers) every CLUSTERER_INTERVAL_SECONDS. Each project's events use that project's OpenAI key
    (summarizer, embedder and, unless NAMING_MODEL=off, cluster naming), looked up every pass: saved
    for it in Tripwire. A project with no key still gets assign, group and
    centers; its OpenAI steps wait until a key is saved, and health says so without counting it as
    unhealthy.
  * placeholder: the skeleton's stand-in, no OpenAI. Gives every new event a fixed embedding and
    links some to the seeded cluster, so data keeps flowing end to end.

Every setting is read and checked once at startup (settings.py); a bad value stops the clusterer
with a message saying what's wrong. Stops cleanly on Ctrl-C or SIGTERM (docker stop / ECS).

Health (health.py): every pass records its time for `--alive` (ECS), and Q12's rules are checked
after each pass and logged as warnings for people (once when they start, every few minutes while they
last, once when they clear).
"""

import logging
import sys

import psycopg
from dotenv import load_dotenv

from ..placeholder import run_forever
from ..project_keys import KeyWatch, project_key
from .cluster import cluster_step
from .health import UnhealthyReporter, check_clustering, record_pass
from .embed import OpenAIEmbedder
from .llm_client import OpenAIClient
from .llm_naming import Namer
from .loop import open_connection, prepare_stand_in, run_pass
from .naming import name_new_clusters
from .prepare import Preparer
from .settings import SettingsError, load_settings

log = logging.getLogger("clusterer")


def report_health(conn, settings, reporter):
    """Check Q12's rules after a pass and log them for people. Never breaks the pass."""
    try:
        reporter.report(check_clustering(conn, settings))
    except Exception:
        log.exception("health check failed; the clusterer carries on")


def placeholder_pass(settings, reporter):
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        embedded, linked = cluster_step(conn, settings.stub_cluster_rate)
        report_health(conn, settings, reporter)
    if embedded:
        log.info("placeholder clusterer: %d embedded, %d linked to a cluster, %d left in the pool",
                 embedded, linked, embedded - linked)


def real_pass(settings, reporter, prepare=prepare_stand_in, name=None, steps=None):
    """`steps` (an OpenAISteps) picks prepare and name for this pass from each project's key."""
    # A fresh connection each pass, so a dropped connection heals on the next pass.
    with open_connection(settings.database_url) as conn:
        if steps is not None:
            prepare, name = steps.for_pass(conn)
        result = run_pass(conn, settings, prepare=prepare, name=name)
        report_health(conn, settings, reporter)
    if result.anything_happened():
        log.info("clusterer pass: prepared %s, %d joined, %d new clusters, %d named, "
                 "%d centers updated%s", result.prepared or "nothing",
                 result.joined, result.created, result.named, result.centers_updated,
                 f"; failed steps: {', '.join(result.failed_steps)}" if result.failed_steps else "")


def naming_step(settings, llm, project_id=None):
    """Step 4: LLM names (llm_naming.Namer, SIG-65), or naming.py's closest-member summary
    when NAMING_MODEL=off."""
    if settings.naming_model is None:
        return lambda conn: name_new_clusters(conn, project_id)
    return Namer(llm, settings.naming_model, settings.naming_rename_growth,
                 settings.naming_max_renames_per_pass, project_id=project_id)


def log_naming(settings):
    if settings.naming_model is None:
        log.info("cluster naming: off (NAMING_MODEL=off): clusters get their closest member's summary")
    else:
        log.info("cluster naming: %s, renamed at %gx growth, at most %d renames per pass",
                 settings.naming_model, settings.naming_rename_growth,
                 settings.naming_max_renames_per_pass)


def skip_prepare(conn, limit):
    return None


def skip_naming(conn):
    return 0


class ProjectSteps:
    """One project's OpenAI steps (prepare, and LLM naming), built from that project's key and
    limited to its events and clusters.

    The key is looked up at the start of every pass, so a key saved on the Settings page is used
    without a restart. When it changes, new clients go into the same Preparer and Namer: the
    preparer keeps its skip list between passes (Q21). With no key, both steps are skipped for
    this project (assign, group and centers still run) and the KeyWatch logs it once."""

    def __init__(self, settings, watch, project_id, project_name, make_llm=OpenAIClient,
                 make_embedder=OpenAIEmbedder):
        self.settings = settings
        self.watch = watch
        self.project_id = project_id
        self.project_name = project_name
        self.make_llm = make_llm
        self.make_embedder = make_embedder
        self.api_key = None
        self.preparer = None
        self.name = None

    def for_pass(self, conn):
        """(prepare, name) for this pass."""
        key = self.watch.check(f"clusterer, project {self.project_name}", "openai",
                               project_key(conn, self.project_id, "openai"))
        if key.value is None:
            if self.settings.naming_model:
                return skip_prepare, skip_naming
            return skip_prepare, naming_step(self.settings, None, self.project_id)
        if key.value != self.api_key:
            llm = self.make_llm(key.value)
            embedder = self.make_embedder(key.value)
            if self.preparer is None:
                self.preparer = Preparer(llm, embedder, self.settings.summarizer_model,
                                         self.settings.summarizer_prompt_version,
                                         threads=self.settings.summary_threads, project_id=self.project_id)
                self.name = naming_step(self.settings, llm, self.project_id)
            else:
                self.preparer.llm = llm
                self.preparer.embedder = embedder
                if isinstance(self.name, Namer):
                    self.name.llm = llm
            self.api_key = key.value
        return self.preparer.prepare_events, self.name


class OpenAISteps:
    """The OpenAI steps of a real pass for every project: each project's events are summarized and
    its clusters named with that project's own key (ProjectSteps, kept between passes)."""

    def __init__(self, settings, watch, make_llm=OpenAIClient, make_embedder=OpenAIEmbedder):
        self.settings = settings
        self.watch = watch
        self.make_llm = make_llm
        self.make_embedder = make_embedder
        self.projects = {}

    def project(self, project_id, name):
        if project_id not in self.projects:
            self.projects[project_id] = ProjectSteps(self.settings, self.watch, project_id, name,
                                                     self.make_llm, self.make_embedder)
        return self.projects[project_id]

    def for_pass(self, conn):
        """(prepare, name) for this pass: each runs every project's own step in turn."""
        steps = [self.project(project_id, name).for_pass(conn)
                 for project_id, name in conn.execute(
                     "SELECT id, name FROM projects WHERE deleting_since IS NULL ORDER BY id")]

        def prepare(conn, limit):
            counts = {}
            for project_prepare, _ in steps:
                for kind, value in (project_prepare(conn, limit) or {}).items():
                    counts[kind] = counts.get(kind, 0) + value
            return counts or None

        def name(conn):
            return sum(project_name(conn) for _, project_name in steps)

        return prepare, name


def tick(one_pass, settings, reporter):
    """One pass, then record that it finished, even if it failed (e.g. couldn't reach the
    database). --alive only fails when passes stop finishing at all: a frozen loop."""
    try:
        one_pass(settings, reporter)
    finally:
        try:
            record_pass(settings.last_pass_file)
        except OSError:
            log.exception("couldn't record the pass time in %s", settings.last_pass_file)


def main():
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        settings = load_settings()
    except SettingsError as error:
        log.error("%s", error)
        sys.exit(1)

    log.info("clusterer starting in %s mode (threshold %.2f, every %gs)",
             settings.mode, settings.assign_threshold, settings.interval_seconds)
    if settings.mode == "real":
        # Built on the first pass with a key and kept: the OpenAI clients (rebuilt only when the
        # key changes) and the preparer's skip list (Q21). The summarizer and the namer share one client.
        log_naming(settings)
        steps = OpenAISteps(settings, KeyWatch(log))

        def one_pass(settings_used, reporter_used):
            real_pass(settings_used, reporter_used, steps=steps)
    else:
        one_pass = placeholder_pass
    reporter = UnhealthyReporter()
    run_forever(lambda: tick(one_pass, settings, reporter), settings.interval_seconds, "clusterer")


if __name__ == "__main__":
    main()
