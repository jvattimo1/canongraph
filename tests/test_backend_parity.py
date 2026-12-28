"""The embedded log store must implement the whole LogStore protocol and every helper the kind
registry dispatches to — checked by INTROSPECTION, so it needs no database.

A Protocol is not enforced at runtime, and the kind registry calls store helpers by name, so a
missing member would otherwise surface only when that code path ran (a broad `except` around an
evidence lookup, for one, turns a missing method into an empty list).
"""
import inspect
import re

from canongraph.backends import kinds as K
from canongraph.backends.interfaces import LogStore
from canongraph.backends.sqlite_log_store import SqliteLogStore

# typing.Protocol bookkeeping, not part of anyone's contract.
_PROTOCOL_INTERNALS = {"_abc_impl", "_is_protocol", "_is_runtime_protocol"}


def _protocol_methods():
    return {n for n in dir(LogStore) if not n.startswith("__")} - _PROTOCOL_INTERNALS


def test_backend_implements_the_whole_logstore_protocol():
    missing = sorted(n for n in _protocol_methods() if not hasattr(SqliteLogStore, n))
    assert not missing, (
        f"SqliteLogStore is missing LogStore protocol members: {missing}. "
        "A Protocol is not enforced at runtime, so a backend can silently fall behind it.")


def test_every_kind_handler_helper_exists_on_the_backend():
    """Every `store._helper(...)` the kind registry calls. The registry dispatches by name at
    runtime, so a missing helper fails only when that kind is applied."""
    helpers = set(re.findall(r"store\.(_[a-z_]+)\(", inspect.getsource(K)))
    missing = sorted(h for h in helpers if not hasattr(SqliteLogStore, h))
    assert not missing, f"kind handlers dispatch to store helpers SqliteLogStore lacks: {missing}"


def test_the_proposal_queue_surface_is_present():
    for member in ("proposals", "proposal", "assertion_evidence_for",
                   "assertion_evidence_for_subjects",
                   "_materialize_proposal_row", "_resolve_proposal_row",
                   "_materialize_assertion_evidence", "_purge_evidence_for_document",
                   "link_surface_forms", "link_dictionary", "linked_mention_rows",
                   "refresh_linked_mentions", "linked_docs_for_entities", "proposal_scores"):
        assert hasattr(SqliteLogStore, member), f"SqliteLogStore lacks {member}"
