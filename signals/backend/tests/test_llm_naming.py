"""Tests for llm_naming.py (SIG-65/66): LLM cluster names, fallback, renames on growth."""

import logging
from decimal import Decimal

import pytest

from tripwire.clusterer.llm_client import FakeLLM
from tripwire.clusterer import llm_naming
from tripwire.llm import LLMBadOutput, LLMRefused, LLMServiceError, LLMUsage, usage_log

from tests.clustering_data import (
    add_cluster,
    add_event,
    add_member,
    add_signal,
    add_summary,
    add_version,
)
from tests.vectors import base_vector, vector_at
from tripwire.clusterer.llm_naming import (
    NAMED_CLUSTERS_SQL,
    NAMING_PROMPT_VERSION,
    ClusterInput,
    Job,
    Member,
    NamedCluster,
    ask_llm,
    build_messages,
    clean_name,
    find_work,
    load_naming_prompt,
    load_input,
    Namer,
    NamingResult,
    name_clusters,
    pick_sample,
    save,
    rename_is_due,
    renames_due,
)


def member(conn, version_id, cluster_id, distance=0.1, axis=1, summary="a summary"):
    """An event in `cluster_id`, `distance` from the base vector, with a done summary (or none)."""
    event_id = add_event(conn, version_id, vector_at(distance, axis))
    add_member(conn, event_id, cluster_id)
    if summary is not None:
        add_summary(conn, event_id, summary)
    return event_id


def cluster_with(conn, signal_id, version_id, size, name=None, source=None, named_count=None):
    """A leaf cluster with `size` summarized members, optionally already named."""
    cluster_id = add_cluster(conn, signal_id, base_vector())
    for index in range(size):
        member(conn, version_id, cluster_id, axis=index + 1, summary=f"summary {index}")
    if name is not None:
        conn.execute(
            """UPDATE clusters SET name = %s, name_source = %s, named_member_count = %s,
                   named_at = CASE WHEN %s::text IS NULL THEN NULL ELSE now() END
               WHERE id = %s""",
            (name, source, named_count, source, cluster_id),
        )
    return cluster_id


def renames(jobs):
    return [job.cluster_id for job in jobs if job.kind == "rename"]


# ------------------------------------------------------------------ find_work: new clusters

def test_an_unnamed_cluster_is_new_work_with_its_closest_summary_as_fallback(conn):
    signal_id, version_id = add_signal(conn)
    cluster_id = add_cluster(conn, signal_id, base_vector())
    member(conn, version_id, cluster_id, distance=0.2, axis=1, summary="farther")
    member(conn, version_id, cluster_id, distance=0.05, axis=2, summary="closest")

    assert find_work(conn, growth=2.0, max_renames=10) == [
        Job(cluster_id, signal_id, "new", fallback="closest")]


def test_an_unnamed_cluster_with_no_summarized_member_is_left_for_later(conn):
    signal_id, version_id = add_signal(conn)
    cluster_id = add_cluster(conn, signal_id, base_vector())
    member(conn, version_id, cluster_id, summary=None)
    assert find_work(conn, growth=2.0, max_renames=10) == []


def test_new_clusters_come_in_id_order_before_renames(conn):
    signal_id, version_id = add_signal(conn)
    old_step_named = cluster_with(conn, signal_id, version_id, 3, name="Old name")
    first = cluster_with(conn, signal_id, version_id, 3)
    second = cluster_with(conn, signal_id, version_id, 3)

    jobs = find_work(conn, growth=2.0, max_renames=10)
    assert [(job.cluster_id, job.kind) for job in jobs] == [
        (first, "new"), (second, "new"), (old_step_named, "rename")]


# ------------------------------------------------------------------ rename_is_due / renames_due (pure)

def named(cluster_id=1, members=4, named_count=None, summarized=None, source="llm"):
    """A NamedCluster as NAMED_CLUSTERS_SQL returns it. named_count=None = named by the old step."""
    return NamedCluster(cluster_id, signal_id=1, name="Some Name",
                        source=None if named_count is None else source, named_at=None,
                        named_member_count=named_count, members=members,
                        summarized=members if summarized is None else summarized)


@pytest.mark.parametrize("growth, named_count, members, due", [
    (2.0, 4, 7, False),     # one short of double
    (2.0, 4, 8, True),      # exactly double
    (1.5, 5, 7, False),     # 7.5 rounds up to 8
    (1.5, 5, 8, True),
    (1.1, 50, 55, True),    # 1.1 x 50 as a float is 55.00000000000001: must not wait for 56
    (1.1, 50, 54, False),
])
def test_rename_is_due_at_growth_times_the_named_size(growth, named_count, members, due):
    assert rename_is_due(named(members=members, named_count=named_count), growth) is due


def test_a_name_from_the_old_step_is_due_whatever_the_size():
    assert rename_is_due(named(members=3, named_count=None), growth=2.0)


def test_a_fallback_name_is_due_at_the_same_doubling_as_an_llm_name():
    for source in ("llm", "fallback"):
        assert not rename_is_due(named(members=5, named_count=3, source=source), growth=2.0)
        assert rename_is_due(named(members=6, named_count=3, source=source), growth=2.0)


def test_renames_are_capped_most_overdue_first():
    tripled = named(1, members=6, named_count=2)
    doubled = named(2, members=4, named_count=2)
    old_step = named(3, members=3, named_count=None)
    quadrupled = named(4, members=8, named_count=2)
    picked = renames_due([tripled, doubled, old_step, quadrupled], growth=2.0, max_renames=3)
    assert [c.cluster_id for c in picked] == [3, 4, 1]


def test_equally_overdue_renames_go_oldest_cluster_first():
    picked = renames_due([named(7, members=4, named_count=2), named(5, members=6, named_count=3)],
                         growth=2.0, max_renames=1)
    assert [c.cluster_id for c in picked] == [5]


def test_a_cap_of_zero_means_no_renames():
    assert renames_due([named(members=3, named_count=None)], growth=2.0, max_renames=0) == []


def test_a_cluster_with_no_summarized_member_is_never_due():
    assert renames_due([named(members=3, named_count=None, summarized=0)], 2.0, 10) == []


# ------------------------------------------------------------------ find_work: renames (database)

def test_named_clusters_are_read_with_members_and_summarized_counts(conn):
    signal_id, version_id = add_signal(conn)
    cluster_id = cluster_with(conn, signal_id, version_id, 2, name="Old name")
    member(conn, version_id, cluster_id, axis=9, summary=None)    # a member with no summary
    [row] = conn.execute(NAMED_CLUSTERS_SQL).fetchall()
    assert NamedCluster(*row) == NamedCluster(cluster_id, signal_id, "Old name", None, None, None,
                                              members=3, summarized=2)


def test_a_name_from_the_old_step_becomes_a_rename_job_with_its_current_name(conn):
    signal_id, version_id = add_signal(conn)
    cluster_id = cluster_with(conn, signal_id, version_id, 3, name="Old step's summary")
    assert find_work(conn, growth=2.0, max_renames=10) == [
        Job(cluster_id, signal_id, "rename", current_name="Old step's summary")]


def test_a_grown_llm_name_becomes_a_rename_job_and_an_ungrown_one_does_not(conn):
    signal_id, version_id = add_signal(conn)
    grown = cluster_with(conn, signal_id, version_id, 4, name="A", source="llm", named_count=2)
    cluster_with(conn, signal_id, version_id, 3, name="B", source="llm", named_count=2)
    assert renames(find_work(conn, growth=2.0, max_renames=10)) == [grown]


def test_parent_clusters_and_clusters_without_a_center_are_never_work(conn):
    signal_id, version_id = add_signal(conn)
    parent = add_cluster(conn, signal_id, base_vector(), level=1)
    no_center = add_cluster(conn, signal_id, None)
    for cluster_id in (parent, no_center):
        member(conn, version_id, cluster_id)
    assert find_work(conn, growth=2.0, max_renames=10) == []
    conn.execute("UPDATE clusters SET name = 'Old name'")
    assert find_work(conn, growth=2.0, max_renames=10) == []


# ------------------------------------------------------------------ pick_sample (pure)

def members(count, unsummarized=()):
    """`count` members, closest-first, event IDs 1..count; IDs in `unsummarized` have no summary."""
    return [Member(i, None if i in unsummarized else f"summary {i}", ()) for i in range(1, count + 1)]


def ids(sample):
    closest, farthest = sample
    return [m.event_id for m in closest], [m.event_id for m in farthest]


def test_a_small_cluster_is_shown_whole_as_closest():
    assert ids(pick_sample(members(3))) == ([1, 2, 3], [])


def test_eleven_members_are_shown_whole_none_twice():
    assert ids(pick_sample(members(11))) == ([1, 2, 3, 4, 5, 6, 7, 8], [9, 10, 11])


def test_a_big_cluster_shows_its_8_closest_and_3_farthest():
    assert ids(pick_sample(members(20))) == ([1, 2, 3, 4, 5, 6, 7, 8], [18, 19, 20])


def test_members_without_a_summary_are_left_out_even_the_closest():
    assert ids(pick_sample(members(12, unsummarized={1, 12}))) == (
        [2, 3, 4, 5, 6, 7, 8, 9], [10, 11])


def test_no_summarized_members_gives_an_empty_sample():
    assert ids(pick_sample(members(3, unsummarized={1, 2, 3}))) == ([], [])


# ------------------------------------------------------------------ load_input (database)

def new_job(cluster_id, signal_id):
    return Job(cluster_id, signal_id, "new", fallback="unused")


def test_members_come_closest_to_the_current_center_first(conn):
    signal_id, version_id = add_signal(conn)
    cluster_id = add_cluster(conn, signal_id, base_vector())
    far = member(conn, version_id, cluster_id, distance=0.3, axis=1)
    near = member(conn, version_id, cluster_id, distance=0.05, axis=2)
    middle = member(conn, version_id, cluster_id, distance=0.15, axis=3)
    conn.execute("UPDATE cluster_members SET distance = 0.9 WHERE event_id = %s", (near,))  # stale
    loaded = load_input(conn, new_job(cluster_id, signal_id))
    assert [m.event_id for m in loaded.members] == [near, middle, far]


def test_members_at_the_same_distance_come_in_event_id_order(conn):
    signal_id, version_id = add_signal(conn)
    cluster_id = add_cluster(conn, signal_id, base_vector())
    first = member(conn, version_id, cluster_id, distance=0.1, axis=1)
    second = member(conn, version_id, cluster_id, distance=0.1, axis=2)
    loaded = load_input(conn, new_job(cluster_id, signal_id))
    assert [m.event_id for m in loaded.members] == [first, second]


def test_member_count_includes_members_without_a_summary(conn):
    signal_id, version_id = add_signal(conn)
    cluster_id = add_cluster(conn, signal_id, base_vector())
    member(conn, version_id, cluster_id, axis=1)
    unsummarized = member(conn, version_id, cluster_id, axis=2, summary=None)
    loaded = load_input(conn, new_job(cluster_id, signal_id))
    assert loaded.member_count == 2
    assert [m.summary for m in loaded.members if m.event_id == unsummarized] == [None]


def test_details_are_passed_through_and_missing_details_are_empty(conn):
    signal_id, version_id = add_signal(conn)
    cluster_id = add_cluster(conn, signal_id, base_vector())
    with_details = member(conn, version_id, cluster_id, distance=0.05, axis=1)
    member(conn, version_id, cluster_id, distance=0.2, axis=2)       # a v1 summary: details NULL
    conn.execute("""UPDATE event_summaries SET details = '["park: Glacier Bay", "tool: book_campsite"]'
                    WHERE event_id = %s""", (with_details,))
    loaded = load_input(conn, new_job(cluster_id, signal_id))
    assert [m.details for m in loaded.members] == [("park: Glacier Bay", "tool: book_campsite"), ()]


def test_the_instruction_comes_from_the_signals_latest_version(conn):
    signal_id, version_1 = add_signal(conn, name="Booking problems")
    cluster_id = add_cluster(conn, signal_id, base_vector())
    member(conn, version_1, cluster_id)                               # judged under version 1
    version_2 = add_version(conn, signal_id, 2)
    conn.execute("UPDATE signal_versions SET instruction = 'Flag failed bookings.' WHERE id = %s",
                 (version_2,))
    loaded = load_input(conn, new_job(cluster_id, signal_id))
    assert (loaded.signal_name, loaded.instruction) == ("Booking problems", "Flag failed bookings.")


def test_sibling_names_are_the_signals_other_named_leaf_clusters(conn):
    signal_id, version_id = add_signal(conn)
    other_signal, _ = add_signal(conn, name="Signal B")
    cluster_id = add_cluster(conn, signal_id, base_vector())
    member(conn, version_id, cluster_id)
    for name, sig, level in [("Older Sibling", signal_id, 0), (None, signal_id, 0),
                             ("Other Signal's", other_signal, 0), ("A Parent", signal_id, 1),
                             ("Newer Sibling", signal_id, 0)]:
        sibling = add_cluster(conn, sig, base_vector(), level=level)
        conn.execute("UPDATE clusters SET name = %s WHERE id = %s", (name, sibling))
    conn.execute("UPDATE clusters SET name = 'Its Own Name' WHERE id = %s", (cluster_id,))
    loaded = load_input(conn, new_job(cluster_id, signal_id))
    assert loaded.sibling_names == ("Older Sibling", "Newer Sibling")


def test_a_cluster_whose_members_are_all_gone_gives_none(conn):
    signal_id, _ = add_signal(conn)
    cluster_id = add_cluster(conn, signal_id, base_vector())
    assert load_input(conn, new_job(cluster_id, signal_id)) is None


# ------------------------------------------------------------------ build_messages (pure)

def cluster_input(member_count=3, job=None, siblings=(), details=()):
    job = job or Job(7, 1, "new", fallback="unused")
    shown = tuple(Member(i, f"summary {i}", details) for i in range(1, member_count + 1))
    return ClusterInput(job, "Issues", "Flag mistakes.", member_count, shown, tuple(siblings))


def user_message(cluster):
    system, user = build_messages(cluster, "THE SYSTEM PROMPT")
    assert system == {"role": "system", "content": "THE SYSTEM PROMPT"}
    assert user["role"] == "user"
    return user["content"]


def test_the_message_has_the_signal_cluster_members_and_other_names_in_order():
    text = user_message(cluster_input(siblings=["Older Name"]))
    assert text == (
        "<tripwire_signal>\nname: Issues\ninstruction: Flag mistakes.\n</tripwire_signal>\n\n"
        "<tripwire_cluster>\nsize: 3 findings (3 shown below)\n</tripwire_cluster>\n\n"
        "<tripwire_closest_members>\n1. summary 1\n2. summary 2\n3. summary 3\n"
        "</tripwire_closest_members>\n\n"
        "<tripwire_other_names>\n- Older Name\n</tripwire_other_names>")


def test_farthest_members_appear_only_for_clusters_bigger_than_eight():
    assert "<tripwire_farthest_members>" not in user_message(cluster_input(8))
    text = user_message(cluster_input(20))
    assert "size: 20 findings (11 shown below)" in text
    assert "<tripwire_farthest_members>\n1. summary 18\n2. summary 19\n3. summary 20\n" in text


def test_no_other_clusters_says_none():
    assert "<tripwire_other_names>\n(none)\n</tripwire_other_names>" in user_message(cluster_input())


def test_details_go_on_their_own_line_separated_by_semicolons():
    text = user_message(cluster_input(1, details=("item: sneaker", "tool: create_exchange")))
    assert "1. summary 1\n   details: item: sneaker; tool: create_exchange\n" in text


@pytest.mark.parametrize("job, shown", [
    (Job(7, 1, "rename", current_name="Wrong Item Shipped", current_source="llm"), True),
    (Job(7, 1, "rename", current_name="one member's summary", current_source="fallback"), False),
    (Job(7, 1, "rename", current_name="one member's summary", current_source=None), False),
    (Job(7, 1, "new", fallback="one member's summary"), False),
])
def test_the_current_name_is_shown_only_when_it_is_an_llm_name(job, shown):
    text = user_message(cluster_input(job=job))
    assert ("current name: Wrong Item Shipped" in text) is shown
    assert "one member's summary" not in text


def test_the_naming_prompt_files_exist_and_ask_for_just_a_name():
    prompt = load_naming_prompt()
    assert prompt.version == NAMING_PROMPT_VERSION
    assert "Title Case" in prompt.system
    assert prompt.schema["required"] == ["name"]
    assert prompt.schema["additionalProperties"] is False


# ------------------------------------------------------------------ clean_name, ask_llm (pure)

@pytest.mark.parametrize("raw, cleaned", [
    ("Delivery Date Change Requests", "Delivery Date Change Requests"),
    ("  Delivery Date   Change\nRequests  ", "Delivery Date Change Requests"),
    ('"Delivery Date Change Requests"', "Delivery Date Change Requests"),
    ("\u201cDelivery Date Change Requests.\u201d", "Delivery Date Change Requests"),
    ("Delivery Date Change Requests.", "Delivery Date Change Requests"),
    ("U.S. Address Errors", "U.S. Address Errors"),          # inner periods are kept
    ("Can't Find Order Status", "Can't Find Order Status"),  # inner apostrophes are kept
])
def test_clean_name_tidies_only_what_surrounds_the_name(raw, cleaned):
    assert clean_name({"name": raw}) == cleaned


@pytest.mark.parametrize("output", [
    {"name": ""}, {"name": "   "}, {"name": '"."'}, {"name": None}, {}, "not a dict",
])
def test_clean_name_rejects_an_answer_with_no_usable_name(output):
    with pytest.raises(LLMBadOutput):
        clean_name(output)


def test_clean_name_allows_twelve_words_but_not_thirteen():
    assert clean_name({"name": " ".join(["Word"] * 12)})
    with pytest.raises(LLMBadOutput, match="13 words"):
        clean_name({"name": " ".join(["Word"] * 13)})


def test_clean_name_allows_eighty_characters_but_not_eighty_one():
    assert clean_name({"name": "x" * 80})
    with pytest.raises(LLMBadOutput, match="81 characters"):
        clean_name({"name": "x" * 81})


def test_ask_llm_sends_the_prompt_and_returns_the_cleaned_name_and_usage():
    llm = FakeLLM([{"name": " Delivery Date Change Requests. "}])
    prompt = load_naming_prompt()
    name, usage = ask_llm(llm, "test-model", cluster_input(), prompt)
    assert (name, usage) == ("Delivery Date Change Requests", llm.usage)
    [request] = llm.requests
    assert request["model"] == "test-model"
    assert request["json_schema"] == prompt.schema
    assert request["messages"] == build_messages(cluster_input(), prompt.system)


def test_ask_llm_reports_an_unusable_name_as_bad_output_with_its_usage():
    llm = FakeLLM([{"name": ""}])
    with pytest.raises(LLMBadOutput) as raised:
        ask_llm(llm, "test-model", cluster_input(), load_naming_prompt())
    assert raised.value.usage == llm.usage          # the call was paid for: keep its cost


def test_ask_llm_passes_llm_errors_and_other_errors_through():
    for error in (LLMServiceError("down"), ValueError("a bug")):
        with pytest.raises(type(error)):
            ask_llm(FakeLLM([error]), "test-model", cluster_input(), load_naming_prompt())


# ------------------------------------------------------------------ save (database)

def naming_row(conn, cluster_id):
    return conn.execute(
        """SELECT name, name_source, named_at, named_member_count FROM clusters WHERE id = %s""",
        (cluster_id,)).fetchone()


def unnamed_cluster(conn, signal_id):
    return add_cluster(conn, signal_id, base_vector())


def named_cluster(conn, signal_id, name, source=None, count=None):
    cluster_id = add_cluster(conn, signal_id, base_vector())
    conn.execute(
        """UPDATE clusters SET name = %s, name_source = %s, named_member_count = %s,
               named_at = CASE WHEN %s::text IS NULL THEN NULL ELSE now() END
           WHERE id = %s""", (name, source, count, source, cluster_id))
    return cluster_id


def rename_job(conn, cluster_id, signal_id):
    """A rename Job as find_work would build it from the cluster as it is now."""
    name, source, named_at, _ = naming_row(conn, cluster_id)
    return Job(cluster_id, signal_id, "rename", current_name=name, current_source=source,
               named_at=named_at)


def test_save_names_a_new_cluster_with_its_whole_naming_record(conn):
    signal_id, _ = add_signal(conn)
    cluster_id = unnamed_cluster(conn, signal_id)
    assert save(conn, Job(cluster_id, signal_id, "new"), "Refund Delays", "llm", 5) == "Refund Delays"
    name, source, named_at, count = naming_row(conn, cluster_id)
    assert (name, source, named_at is not None, count) == ("Refund Delays", "llm", True, 5)


def test_save_writes_a_fallback_name_the_same_way(conn):
    signal_id, _ = add_signal(conn)
    cluster_id = unnamed_cluster(conn, signal_id)
    save(conn, Job(cluster_id, signal_id, "new"), "The user asks for a refund, in returns.", "fallback", 3)
    assert naming_row(conn, cluster_id)[1] == "fallback"


def test_save_never_overwrites_a_new_cluster_named_meanwhile(conn):
    signal_id, _ = add_signal(conn)
    cluster_id = unnamed_cluster(conn, signal_id)
    job = Job(cluster_id, signal_id, "new")                       # read while still unnamed
    conn.execute("UPDATE clusters SET name = 'Named Meanwhile' WHERE id = %s", (cluster_id,))
    assert save(conn, job, "Refund Delays", "llm", 5) is None
    assert naming_row(conn, cluster_id) == ("Named Meanwhile", None, None, None)


def test_save_renames_an_llm_name_and_an_old_step_name(conn):
    signal_id, _ = add_signal(conn)
    llm_named = named_cluster(conn, signal_id, "Refund Delays", "llm", 4)
    old_step = named_cluster(conn, signal_id, "The user asks for a refund, in returns.")
    for cluster_id in (llm_named, old_step):
        job = rename_job(conn, cluster_id, signal_id)
        assert save(conn, job, f"Renamed {cluster_id}", "llm", 8) == f"Renamed {cluster_id}"
        assert naming_row(conn, cluster_id)[::3] == (f"Renamed {cluster_id}", 8)


def test_save_skips_a_rename_if_the_cluster_was_renamed_meanwhile(conn):
    signal_id, _ = add_signal(conn)
    cluster_id = named_cluster(conn, signal_id, "Refund Delays", "llm", 4)
    job = rename_job(conn, cluster_id, signal_id)
    conn.execute("UPDATE clusters SET named_at = named_at + interval '1 second' WHERE id = %s",
                 (cluster_id,))                                    # renamed to the same name
    assert save(conn, job, "Refund And Return Delays", "llm", 8) is None
    assert naming_row(conn, cluster_id)[0] == "Refund Delays"


def test_save_skips_a_rename_of_an_old_step_name_changed_meanwhile(conn):
    # named_at is NULL before and after an old-step write: only the name shows the change.
    signal_id, _ = add_signal(conn)
    cluster_id = named_cluster(conn, signal_id, "First old-step sentence.")
    job = rename_job(conn, cluster_id, signal_id)
    conn.execute("UPDATE clusters SET name = 'Second old-step sentence.' WHERE id = %s", (cluster_id,))
    assert save(conn, job, "Refund Delays", "llm", 8) is None
    assert naming_row(conn, cluster_id)[0] == "Second old-step sentence."


def test_save_numbers_a_name_another_cluster_of_the_signal_already_has(conn):
    signal_id, _ = add_signal(conn)
    other_signal, _ = add_signal(conn, name="Signal B")
    named_cluster(conn, signal_id, "Refund Delays", "llm", 4)
    named_cluster(conn, signal_id, "Refund Delays (2)", "llm", 4)
    named_cluster(conn, other_signal, "Wrong Size", "llm", 4)       # another Signal: no clash
    first, second = unnamed_cluster(conn, signal_id), unnamed_cluster(conn, signal_id)
    assert save(conn, Job(first, signal_id, "new"), "Refund Delays", "llm", 3) == "Refund Delays (3)"
    assert save(conn, Job(second, signal_id, "new"), "Wrong Size", "llm", 3) == "Wrong Size"


def test_save_checks_names_given_after_the_model_was_asked(conn):
    signal_id, _ = add_signal(conn)
    first, second = unnamed_cluster(conn, signal_id), unnamed_cluster(conn, signal_id)
    second_job = Job(second, signal_id, "new")                     # read before `first` is named
    save(conn, Job(first, signal_id, "new"), "Refund Delays", "llm", 3)
    assert save(conn, second_job, "Refund Delays", "llm", 3) == "Refund Delays (2)"


def test_a_rename_that_keeps_the_name_gets_no_number(conn):
    signal_id, _ = add_signal(conn)
    cluster_id = named_cluster(conn, signal_id, "Refund Delays", "llm", 4)
    job = rename_job(conn, cluster_id, signal_id)
    assert save(conn, job, "Refund Delays", "llm", 8) == "Refund Delays"
    assert naming_row(conn, cluster_id)[::3] == ("Refund Delays", 8)


# ------------------------------------------------------------------ name_clusters (database)

def run(conn, llm, growth=2.0, max_renames=10):
    return name_clusters(conn, llm, "test-model", load_naming_prompt(), growth, max_renames)


def new_clusters(conn, count, signal_name="Signal A"):
    """`count` unnamed clusters of 3 summarized members each; the closest summary is
    'closest {n}'. Returns (signal_id, [cluster IDs])."""
    signal_id, version_id = add_signal(conn, name=signal_name)
    ids = []
    for n in range(count):
        cluster_id = add_cluster(conn, signal_id, base_vector())
        member(conn, version_id, cluster_id, distance=0.05, axis=1, summary=f"closest {n}")
        member(conn, version_id, cluster_id, distance=0.2, axis=2, summary=f"other {n}")
        member(conn, version_id, cluster_id, distance=0.25, axis=3, summary=f"third {n}")
        ids.append(cluster_id)
    return signal_id, ids


def test_new_clusters_get_llm_names_with_their_size(conn):
    _, (first, second) = new_clusters(conn, 2)
    result = run(conn, FakeLLM([{"name": "Refund Delays"}, {"name": "Wrong Size Shipped"}]))
    assert result == NamingResult(named=2)
    assert naming_row(conn, first)[::3] == ("Refund Delays", 3)
    assert naming_row(conn, second)[:2] == ("Wrong Size Shipped", "llm")


def test_a_new_cluster_the_llm_cant_name_gets_the_fallback(conn):
    _, (first, second) = new_clusters(conn, 2)
    result = run(conn, FakeLLM([LLMRefused("no"), {"name": ""}]))     # refused, then unusable
    assert result == NamingResult(fallback=2)
    assert naming_row(conn, first)[:2] == ("closest 0", "fallback")
    assert naming_row(conn, second)[:2] == ("closest 1", "fallback")


def test_after_a_service_error_no_more_calls_are_made_this_pass(conn):
    signal_id, new_ids = new_clusters(conn, 3)
    old_step = named_cluster(conn, signal_id, "An old-step sentence.")
    version_id = conn.execute("SELECT id FROM signal_versions WHERE signal_id = %s",
                              (signal_id,)).fetchone()[0]
    member(conn, version_id, old_step)                               # give it a summarized member
    llm = FakeLLM([LLMServiceError("timeout")])
    result = run(conn, llm)
    assert len(llm.requests) == 1
    assert result == NamingResult(fallback=3, kept=1, service_down=True)
    assert [naming_row(conn, c)[1] for c in new_ids] == ["fallback"] * 3
    assert naming_row(conn, old_step)[:2] == ("An old-step sentence.", None)   # waits


def test_a_rename_the_llm_cant_do_keeps_the_name_and_is_due_again_next_pass(conn):
    signal_id, version_id = add_signal(conn)
    cluster_id = cluster_with(conn, signal_id, version_id, 4, name="Refund Delays", source="llm",
                              named_count=2)
    result = run(conn, FakeLLM([LLMRefused("no")]))
    assert result == NamingResult(kept=1)
    assert naming_row(conn, cluster_id)[::3] == ("Refund Delays", 2)
    assert run(conn, FakeLLM([{"name": "Refund And Return Delays"}])) == NamingResult(renamed=1)
    assert naming_row(conn, cluster_id)[::3] == ("Refund And Return Delays", 4)


def test_an_old_step_name_is_replaced_and_never_shown_to_the_llm(conn):
    signal_id, version_id = add_signal(conn)
    cluster_id = cluster_with(conn, signal_id, version_id, 3, name="The old-step sentence.")
    llm = FakeLLM([{"name": "Refund Delays"}])
    assert run(conn, llm) == NamingResult(renamed=1)
    assert "The old-step sentence." not in llm.requests[0]["messages"][1]["content"]
    assert naming_row(conn, cluster_id)[:2] == ("Refund Delays", "llm")


def test_a_second_pass_with_nothing_new_makes_no_calls(conn):
    new_clusters(conn, 2)
    run(conn, FakeLLM([{"name": "Refund Delays"}, {"name": "Wrong Size Shipped"}]))
    llm = FakeLLM([])
    assert run(conn, llm) == NamingResult() and llm.requests == []


def test_a_cluster_named_during_the_call_is_left_alone(conn):
    _, (cluster_id,) = new_clusters(conn, 1)

    class NamesItFirst(FakeLLM):
        def complete(self, model, messages, json_schema):
            conn.execute("UPDATE clusters SET name = 'Named Meanwhile' WHERE id = %s", (cluster_id,))
            return super().complete(model, messages, json_schema)

    assert run(conn, NamesItFirst([{"name": "Refund Delays"}])) == NamingResult(skipped=1)
    assert naming_row(conn, cluster_id)[0] == "Named Meanwhile"


def test_a_non_llm_error_stops_the_step_and_keeps_what_was_saved(conn):
    _, (first, second) = new_clusters(conn, 2)
    with pytest.raises(ValueError):
        run(conn, FakeLLM([{"name": "Refund Delays"}, ValueError("bad model name")]))
    assert naming_row(conn, first)[0] == "Refund Delays"
    assert naming_row(conn, second)[0] is None                       # tried again next pass


def test_two_new_clusters_wanting_one_name_get_it_oldest_first(conn):
    _, (older, newer) = new_clusters(conn, 2)
    run(conn, FakeLLM([{"name": "Refund Delays"}, {"name": "Refund Delays"}]))
    assert [naming_row(conn, c)[0] for c in (older, newer)] == ["Refund Delays", "Refund Delays (2)"]


def test_namer_returns_how_many_clusters_it_wrote(conn):
    new_clusters(conn, 2)
    namer = Namer(FakeLLM([{"name": "Refund Delays"}, LLMRefused("no")]), "test-model",
                  growth=2.0, max_renames=10)
    assert namer(conn) == 2                                           # one LLM name, one fallback


# ------------------------------------------------------------------ naming cost (llm_usage, cost display step 3)

def usage_rows(conn):
    return conn.execute(
        """SELECT kind, signal_id, cluster_id, model, input_tokens, output_tokens, cost_usd
           FROM llm_usage ORDER BY id""").fetchall()


def test_each_naming_call_records_its_cost_against_the_signal_and_cluster(conn):
    signal_id, (first, second) = new_clusters(conn, 2)
    run(conn, FakeLLM([{"name": "Refund Delays"}, {"name": "Wrong Size Shipped"}],
                      usage=LLMUsage(900, 0, 12, 0.0019)))
    assert usage_rows(conn) == [
        ("cluster_naming", signal_id, first, "test-model", 900, 12, Decimal("0.001900")),
        ("cluster_naming", signal_id, second, "test-model", 900, 12, Decimal("0.001900"))]


def test_a_bad_output_that_was_billed_is_recorded_but_an_outage_is_not(conn):
    _, (first, second) = new_clusters(conn, 2)
    billed = LLMBadOutput("not json", usage=LLMUsage(800, 0, 40, 0.0021))
    run(conn, FakeLLM([billed, LLMServiceError("timeout")]))
    assert [(row[2], row[6]) for row in usage_rows(conn)] == [(first, Decimal("0.002100"))]


def test_cost_is_recorded_even_when_another_pass_named_the_cluster_first(conn, monkeypatch):
    _, (cluster_id,) = new_clusters(conn, 1)
    monkeypatch.setattr(llm_naming, "save", lambda *args: None)   # someone else named it meanwhile
    assert run(conn, FakeLLM([{"name": "Refund Delays"}])) == NamingResult(skipped=1)
    assert [row[2] for row in usage_rows(conn)] == [cluster_id]


def test_deleting_a_cluster_keeps_its_naming_cost(conn):
    signal_id, (cluster_id,) = new_clusters(conn, 1)
    run(conn, FakeLLM([{"name": "Refund Delays"}]))
    conn.execute("DELETE FROM cluster_members WHERE cluster_id = %s", (cluster_id,))
    conn.execute("DELETE FROM clusters WHERE id = %s", (cluster_id,))
    assert [(row[1], row[2]) for row in usage_rows(conn)] == [(signal_id, None)]


def test_a_failed_cost_write_is_logged_and_naming_carries_on(conn, monkeypatch, caplog):
    _, (cluster_id,) = new_clusters(conn, 1)
    monkeypatch.setattr(usage_log, "INSERT_SQL", "INSERT INTO no_such_table VALUES (1)")
    with caplog.at_level(logging.ERROR, logger="tripwire.llm.usage_log"):
        assert run(conn, FakeLLM([{"name": "Refund Delays"}])) == NamingResult(named=1)
    assert naming_row(conn, cluster_id)[:2] == ("Refund Delays", "llm")
    assert "couldn't record the cost of a cluster_naming call" in caplog.text


def test_a_failed_cost_write_inside_a_transaction_doesnt_abort_the_callers_work(conn, monkeypatch):
    # Without the savepoint, the failed insert would abort the caller's transaction and its next
    # statement (e.g. saving the name) would fail with "current transaction is aborted".
    signal_id, (cluster_id,) = new_clusters(conn, 1)
    monkeypatch.setattr(usage_log, "INSERT_SQL", "INSERT INTO no_such_table VALUES (1)")
    with conn.transaction():
        usage_log.record_paid_call(conn, "cluster_naming", signal_id, "m", LLMUsage(1, 0, 1, 0.1))
        conn.execute("UPDATE clusters SET name = 'Still works' WHERE id = %s", (cluster_id,))
    assert naming_row(conn, cluster_id)[0] == "Still works"
