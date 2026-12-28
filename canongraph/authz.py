"""The ONE place the memory-admin gate is decided.

A gate enforced at REGISTRATION is not enforced at the CALL. That defect has been found in this
codebase seven separate times, and every instance had the same shape: the memory-admin verbs
(`use_profile`, `create_profile`, `delete_profile`, `rename_profile`, `extend`,
`promote_property`, `unify_property`, `configure_capture`, `setup_apply`) were
protected two ways, and BOTH only fire for an MCP tool call —

  * `server._register_write_tools` DECLINES TO REGISTER them under `CG_READ_ONLY=1` /
    `CANONGRAPH_LOCK_MEMORIES=1`; and
  * `server._role_guarded` wraps the registered tool to require the `admin` role.

A direct Python call, a REST route, a CLI command, or the setup wizard's action layer consults
neither table and sails straight through. Registration is a fine FIRST line of defence (it also
keeps a locked-down server from advertising verbs it will refuse) but it cannot be the ONLY one.

So the preconditions live here, the verbs assert them at the top of their own bodies via
`require_memory_admin`, and the CLI renders the same decision through `memory_admin_refusal`.
One helper, one truth: a new admin verb inherits the gate by being added to
`MEMORY_ADMIN_TOOLS` and calling the helper, and `tests/test_memory_admin_gating.py`
parametrises over that frozenset so a verb added WITHOUT the call fails the suite.

NOT a replacement for the registration guard — defence in depth. Both stay.
"""
import contextlib
import contextvars
import os
from typing import Optional

# ── The SURFACE a write came through (L2 fix round 1, I1) ────────────────────────────────────
# "mcp" for an MCP tool call (an assistant or agent), "rest" for the app's REST API (the desktop:
# the person). A decision records `via: "mcp"` when an MCP call made it, so re-verification can
# tell an assistant's acceptance from a person's even when both are attributed to `assistant`.
REQUEST_SURFACE: "contextvars.ContextVar" = contextvars.ContextVar("cg_request_surface",
                                                                   default=None)
# The actor the desktop's identity-less app token stands for: the person using the app.
DESKTOP_PERSON = "person"


@contextlib.contextmanager
def surface(name: Optional[str]):
    token = REQUEST_SURFACE.set(name)
    try:
        yield name
    finally:
        REQUEST_SURFACE.reset(token)

# ── Per-user authorization roles (D1) ─────────────────────────────────────────────────────────
# A token can carry a ROLE (CG_TOKENS='alice:tokA:admin,bob:tokB:writer,carol:tokC:reader'):
#   reader  → read tools only (no writes)
#   writer  → reads + data writes (ingest/retract/merge/…), but NOT memory-admin verbs
#   admin   → everything, including use_profile / create_profile / delete_profile
# _REQUEST_ROLE is bound per HTTP request by server.BearerAuthMiddleware; None (stdio/local/
# no-auth) means UNRESTRICTED — roles gate the shared-HTTP surface, not the single-user local one.
_REQUEST_ROLE: "contextvars.ContextVar" = contextvars.ContextVar("cg_request_role", default=None)
_ROLE_RANK = {"reader": 1, "writer": 2, "admin": 3}


def role_allows(need: str) -> bool:
    """True if the CURRENT request's role is at least `need`. An unbound role (None) is
    UNRESTRICTED (local/stdio/no-auth). An unknown bound role is treated as least-privilege.

    The unbound case is load-bearing and must stay: the human at their own terminal, and every
    stdio MCP client, has no bound role. The target of the memory-admin gate is a surface that
    REACHED an admin verb without checking, not legitimate local use."""
    have = _REQUEST_ROLE.get()
    if have is None:
        return True
    return _ROLE_RANK.get(have, 0) >= _ROLE_RANK[need]


# ── The memory-admin verbs ────────────────────────────────────────────────────────────────────
# Memory-administration: create/switch/rename/delete a whole memory, migrate its schema, or change
# instance-wide capture policy. Gated by CANONGRAPH_LOCK_MEMORIES IN ADDITION to CG_READ_ONLY — so
# a user can run read-write (capture as they work) yet forbid the agent from restructuring their
# memories. That bounds the injection blast radius of the persistent memory-switch/delete/extend
# primitives without disabling data capture.
#
# Adding a verb here is HALF the job: it must also call `require_memory_admin` in its own body.
# The parametrised test over this frozenset fails loudly if you add one and forget.
MEMORY_ADMIN_TOOLS = frozenset(
    {"use_profile", "create_profile", "delete_profile", "rename_profile", "extend",
     "promote_property", "unify_property", "schema", "configure_capture",
     "setup_apply",
     # Re-embedding rewrites a whole memory's vector index (canongraph/embed_migrate.py).
     "embeddings_migrate"})


class MemoryAdminDenied(ValueError):
    """A memory-admin verb refused because a lock or a role forbade it.

    Subclasses ValueError deliberately: `_grow_schema_for` already raised ValueError for exactly
    this, the REST layer already maps a ValueError mentioning 'admin'/'LOCK_MEMORIES' to 403
    (`_rest_proposal_accept`), and the wizard's `actions.dispatch` already converts any exception
    into its `{ok: False, error}` contract. Nothing downstream needs to learn a new type."""


def memory_admin_refusal(verb: str) -> Optional[str]:
    """The refusal message for `verb`, or None if the call is allowed.

    Split out from `require_memory_admin` so the CLI can render the same decision as a stderr line
    plus an exit code instead of a traceback — one set of conditions, two presentations. Checked
    in blast-radius order: the universal write lock, then the memory-admin lock, then the role."""
    if verb not in MEMORY_ADMIN_TOOLS:
        raise ValueError(
            f"{verb!r} is not a memory-admin verb; add it to authz.MEMORY_ADMIN_TOOLS first "
            "(and it will be covered by the parametrised gating test automatically)")
    if os.getenv("CG_READ_ONLY") == "1":
        return (f"CG_READ_ONLY=1: refusing `{verb}`. Read-only mode disables every write; "
                f"unset CG_READ_ONLY to allow it.")
    if os.getenv("CANONGRAPH_LOCK_MEMORIES") == "1":
        return (f"CANONGRAPH_LOCK_MEMORIES=1: refusing `{verb}`. Creating, switching, renaming, "
                f"deleting a memory, migrating its schema, and changing capture policy are "
                f"memory-admin actions; capture still works. Unset CANONGRAPH_LOCK_MEMORIES to "
                f"allow it.")
    if not role_allows("admin"):
        return (f"forbidden: `{verb}` requires the 'admin' role; your access token is "
                f"'{_REQUEST_ROLE.get()}'. Ask an admin for a higher-privilege token.")
    return None


def require_memory_admin(verb: str) -> None:
    """Assert the memory-admin preconditions AT THE CALL. Raises MemoryAdminDenied if refused.

    Call this as the FIRST statement of every verb in MEMORY_ADMIN_TOOLS. It is idempotent and
    cheap (two getenv + a contextvar read), so an internal chain that re-enters another admin verb
    — `accept_proposal` → `_grow_schema_for` → `extend` — simply re-passes the same checks rather
    than double-refusing or deadlocking."""
    refusal = memory_admin_refusal(verb)
    if refusal is not None:
        raise MemoryAdminDenied(refusal)
