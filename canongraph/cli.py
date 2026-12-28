"""CanonGraph CLI — argparse subcommand dispatcher.

One responsibility: parse argv, dispatch to a ``cmd_<name>`` handler, format output.
Every command resolves its target memory through the A1 profile resolver
(``resolve_profile``), so writes/reads can never silently land in the wrong store.

Backward-compat (load-bearing, spec §5.1 / Codex M8): the bare ``canongraph``
invocation (no args) still runs the MCP server, and any unrecognized leading token or
legacy flag routes through to ``serve`` rather than erroring — existing MCP client
configs that invoke the bare command with env keep working after the console script
moves here from ``canongraph.server:main``.
"""
import argparse
import sys

from .profile import ProfileError, configured_actor, resolve_profile

# The subcommands this dispatcher recognizes. Anything else in leading position routes to
# serve (backward-compat). Deferred commands (extend/delete/redact/embeddings) register into
# this same dispatcher in later plans.
KNOWN_SUBCOMMANDS = {
    "serve", "init", "validate", "config", "doctor", "list", "show", "export", "profile",
    "embeddings", "redact", "retract", "rebuild", "warmup", "extend", "merge", "alias",
    "sync", "ingest-file", "ingest-transcript", "spool-transcript", "drain", "prune",
    "name-audit",
    "digest", "capture", "confirm", "shaky", "setup",
    "proposals", "rebuild-graph", "compact-tables", "table-links", "redate", "graph2", "events",
    "mirror", "ledger", "templates", "prose-links",
}

# Top-level flags accepted before (or as part of) any subcommand.
_VALUE_GLOBALS = {"--profile", "-p"}          # consume the following token as their value
_FLAG_GLOBALS = {"--allow-env-override"}      # store_true, no value



# `embeddings migrate --to` targets. The ONNX names come from the registry so a new model needs no
# CLI change; importing onnx_embed is cheap (it loads nothing until an embed).
def _embedder_choices():
    from .onnx_embed import MODELS
    return ["model2vec", "st", "onnx"] + [f"onnx:{k}" for k in MODELS]


_EMBEDDER_CHOICES = _embedder_choices()

def _version():
    """Best-effort installed-package version via importlib.metadata; "0.0.0+unknown" if the
    package metadata isn't found (e.g. running from a checkout without an editable install)."""
    try:
        from importlib.metadata import PackageNotFoundError, version
        try:
            return version("canongraph")
        except PackageNotFoundError:
            return "0.0.0+unknown"
    except Exception:
        return "0.0.0+unknown"


def _resolved_from_args(args):
    """Resolve the target memory for this invocation from the parsed global flags."""
    return resolve_profile(explicit=getattr(args, "profile", None),
                           allow_env_override=getattr(args, "allow_env_override", False))


def _refuse_memory_admin(verb: str, exit_code: int = 3):
    """Render the SHARED memory-admin gate (canongraph.authz) as a CLI refusal, or None to proceed.

    Why the CLI needs this at all: `CANONGRAPH_LOCK_MEMORIES` and the `admin` role were enforced
    ONLY at MCP tool-registration time, and the CLI does not build profiles through the MCP tool
    functions — `profile use/new/rename`, `init`, and `extend` call
    `canongraph.profile` / `_extend_apply` directly. So the lock a user set precisely to bound an
    agent's blast radius did nothing here, and the SHIPPED SKILLS tell an agent to run exactly
    these commands via Bash. The conditions are not restated — `authz.memory_admin_refusal` owns
    them; this only chooses stderr + an exit code over a traceback.

    A local human is unaffected: no HTTP role is ever bound in a CLI process, and the locks are
    opt-in env vars.

    Usage: `r = _refuse_memory_admin("use_profile");  if r is not None: return r`."""
    from .authz import memory_admin_refusal
    refusal = memory_admin_refusal(verb)
    if refusal is None:
        return None
    print(refusal, file=sys.stderr)
    return exit_code


def _cli_demote_floor(r) -> float:
    """The confidence floor CLI materialization calls (apply_incremental()/rebuild_from_log())
    must pass to fold_entity_properties() (Tier 1 #5) -- the SAME profile<env-resolved value
    server.py's `_demote_floor()` computes, via the ONE precedence resolver
    (`profile.effective_capture_config`: defaults (0.35) < the resolved profile's
    `capture.demote_floor` < the CG_PRUNE_MIN_CONFIDENCE / legacy CANONGRAPH_DEMOTE_FLOOR
    environment). Before this helper existed, every CLI call site passed no floor at all and fell
    back to the env-only `default_confidence_floor()`, silently IGNORING a profile's
    `capture.demote_floor` -- so a CLI write/rebuild and an MCP write/rebuild on the SAME profile
    could materialize DIFFERENT property values. `r` is the resolved profile object every call
    site already has in scope (`_open_backend`/`_open_log_read`/`_resolved_from_args`'s return
    value) -- its `.root` feeds the same resolver server.py's `_demote_floor()` reads from
    `_resolved().root`. A profile with no `capture.demote_floor` and no env override still
    resolves to exactly 0.35, unchanged from before this fix."""
    import os
    from .profile import effective_capture_config
    return effective_capture_config(r.root, env=os.environ)["demote_floor"]
# Third-party loggers whose INFO chatter would otherwise land, un-prefixed, in the middle of a
# CLI command's output. `httpx`/`httpcore` emit the `HTTP Request: GET https://huggingface.co/...
# "HTTP/1.1 200 OK"` line during the one-time embedding-model fetch; `huggingface_hub`,
# `filelock` and the (optional) transformers stack are the same story.
_NOISY_THIRD_PARTY_LOGGERS = (
    "httpx", "httpcore", "huggingface_hub", "filelock", "urllib3",
    "transformers", "sentence_transformers",
)


def _drop_hf_token_advisory(record):
    """Logging filter: drop huggingface_hub's "set a HF_TOKEN for higher rate limits" advisory.

    That text is not the library's — ``huggingface_hub.utils._http._warn_on_warning_headers``
    logs whatever the Hub returns in an ``X-HF-Warning`` response header, verbatim. So a remote
    server gets to print arbitrary lines into a CLI command's output, and in this case it
    prints advice that is wrong for CanonGraph: the only network call we ever make is one
    anonymous, pinned, one-time embedding-model download, and "no account" is the product.

    Scoped to that single message. Every other record on the same logger — HTTP errors, retry/
    backoff notices — still prints, and this fails OPEN: if the Hub rewords the advisory the
    line simply comes back. It can never mask a failure, because hub failures raise
    ``HfHubHTTPError`` rather than merely logging."""
    return "HF_TOKEN" not in record.getMessage()


def _quiet_third_party_output():
    """Make CLI commands print THEIR output, not their dependencies' chatter.

    Importing ``canongraph.server`` constructs a ``FastMCP``, whose ``__init__`` calls
    ``logging.basicConfig(level="INFO", format="%(message)s")`` (mcp SDK). That root handler is
    right for ``canongraph serve`` — it's how the MCP server logs — but for a one-shot CLI
    command it turns every third-party INFO record into a bare, un-prefixed line on stderr,
    which reads like the tool malfunctioning.

    So for non-``serve`` commands we raise exactly those third-party loggers to WARNING and turn
    off huggingface_hub's tqdm progress bars.

    This hides nothing that matters, by construction:

    * WARNING / ERROR records from the very same loggers still print — only INFO/DEBUG is muted.
    * CanonGraph's own ``canongraph`` logger is untouched.
    * No exception is caught anywhere: a real failure (a download that 404s, a corrupt cache)
      still raises and still reaches the user.
    * An explicit ``CG_LOG_LEVEL`` disables this entirely — an operator who asked for verbose
      logging gets verbose logging — and a ``HF_HUB_DISABLE_PROGRESS_BARS`` the user set
      themselves wins (``setdefault``).

    ``HF_HUB_DISABLE_PROGRESS_BARS`` is read when ``huggingface_hub.constants`` is imported, and
    the hub is imported lazily (inside ``Model2VecEmbedder._load``), so setting it here — before
    any handler runs — takes effect.
    """
    import logging
    import os

    if os.getenv("CG_LOG_LEVEL"):
        return                       # the operator asked for a level; don't second-guess them
    for name in _NOISY_THIRD_PARTY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    # Attached to the LOGGER (not a handler) so it applies before propagation — huggingface_hub
    # installs its own StreamHandler as well, which is why the advisory printed twice.
    hub_http = logging.getLogger("huggingface_hub.utils._http")
    if _drop_hf_token_advisory not in hub_http.filters:
        hub_http.addFilter(_drop_hf_token_advisory)
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")


def _first_subcommand(argv):
    """Return the first positional token in argv, skipping the known global flags (and their
    values), or None if there is no positional token. Used to decide backward-compat
    route-through without letting a leading ``--profile``/``--allow-env-override`` look like an
    'unknown' token."""
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in _VALUE_GLOBALS:
            i += 2                       # skip the flag and its value
            continue
        if tok in _FLAG_GLOBALS:
            i += 1
            continue
        if tok.startswith("--") and "=" in tok:
            i += 1                       # e.g. --profile=work (a global in =form)
            continue
        if tok.startswith("-p") and not tok.startswith("--") and len(tok) > 2:
            i += 1                       # glued short profile form, e.g. -pwork (value attached)
            continue
        return tok                       # first non-global token
    return None


def _add_global_flags(p, subparser=False):
    # On subparsers the global flags use default=SUPPRESS so that omitting them does NOT
    # clobber the value already parsed on the top-level parser (the classic argparse
    # subparser-default gotcha) — this lets `canongraph --profile X doctor` AND
    # `canongraph doctor --profile X` both thread through.
    prof_default = argparse.SUPPRESS if subparser else None
    flag_default = argparse.SUPPRESS if subparser else False
    p.add_argument("--profile", "-p", default=prof_default,
                   help="named profile to resolve (overrides the active pointer)")
    p.add_argument("--allow-env-override", action="store_true", default=flag_default,
                   help="let ambient CG_* env vars win over the profile instead of "
                        "refusing on conflict")


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="canongraph",
        description="CanonGraph — headless, config-driven memory graph + MCP server.")
    # Handled directly in main() (like -h) before argparse ever sees it, so it never routes to
    # serve; registered here too so it shows up in --help.
    parser.add_argument("--version", action="store_true",
                        help="print the installed version and exit")
    _add_global_flags(parser)
    sub = parser.add_subparsers(dest="command")

    # serve
    p_serve = sub.add_parser("serve", help="run the MCP server (default when no subcommand)")
    _add_global_flags(p_serve, subparser=True)
    p_serve.add_argument("--tools", choices=["slim", "lean", "full"], default=None,
                         help="the MCP tool surface: slim (default: search/read/what_changed/map/"
                              "run_script/remember/manage), lean (run_script + direct verbs + all writes), "
                              "full (every tool). Same as CG_MCP_TOOLS.")

    # mirror (cg60)
    p_mirror = sub.add_parser(
        "mirror", help="write/refresh the plain-text mirror of this memory's documents "
                       "(<memory>/mirror/*.txt, one file per document, greppable) and print its path")
    _add_global_flags(p_mirror, subparser=True)
    p_mirror.add_argument("--force", action="store_true", help="re-render every document")

    # doctor
    p_doctor = sub.add_parser(
        "doctor", help="print the effective target profile + readiness, including which "
                       "document formats (.docx/.xlsx/.pptx/.pdf) this install can read")
    _add_global_flags(p_doctor, subparser=True)

    # profile ls|use|new|show
    p_profile = sub.add_parser("profile", help="manage profiles (ls/use/new/show/rename)")
    _add_global_flags(p_profile, subparser=True)
    p_profile.add_argument("sub", choices=["ls", "use", "new", "show", "rename"],
                           help="profile action")
    p_profile.add_argument("name", nargs="?", default=None,
                           help="profile name (required for use/new; the OLD name for rename)")
    p_profile.add_argument("name2", nargs="?", default=None,
                           help="the NEW name (rename only)")

    # init
    p_init = sub.add_parser("init", help="create + activate a profile")
    _add_global_flags(p_init, subparser=True)
    p_init.add_argument("--name", default="default", help="profile name (default: default)")
    p_init.add_argument("--from-spec", default=None, metavar="FILE",
                        help="a topology YAML/JSON to validate + install as this profile's "
                             "topology")
    p_init.add_argument("--template", default=None, metavar="NAME",
                        help="a bundled topology template to seed (e.g. buyout-pe); default "
                             "`universal` — the zero-config base ontology")
    p_init.add_argument("--from-manifest", default=None, metavar="FILE",
                        help="a YAML/JSON manifest listing several profiles to create in one "
                             "command: {profiles: [{name, template?, from_spec?}, ...]}. Creates "
                             "them all (idempotent); does not change the active profile.")

    # validate
    p_validate = sub.add_parser("validate", help="validate a topology file")
    _add_global_flags(p_validate, subparser=True)
    p_validate.add_argument("topology", nargs="?", default=None, metavar="TOPOLOGY",
                            help="topology file (default: the active profile's topology.yaml)")

    # list
    p_list = sub.add_parser("list", help="list entities/documents from the resolved profile")
    _add_global_flags(p_list, subparser=True)
    p_list.add_argument("--type", default=None, help="filter entities by type")
    p_list.add_argument("--documents", action="store_true",
                        help="list documents instead of entities")

    # export
    p_export = sub.add_parser("export", help="dump the resolved profile's memory to files")
    _add_global_flags(p_export, subparser=True)
    p_export.add_argument("--format", default="markdown", choices=["markdown", "json"],
                          help="export format (default: markdown)")
    p_export.add_argument("--out", default="./canongraph-export", metavar="DIR",
                          help="output directory (default: ./canongraph-export)")

    # show
    p_show = sub.add_parser("show", help="show one entity + its relationships + linked docs")
    _add_global_flags(p_show, subparser=True)
    p_show.add_argument("entity", help="entity name / natural key to show")

    # digest (Fable P3 / W1-3: SessionStart-hook memory digest, DIFF-FIRST, log-store-only)
    p_digest = sub.add_parser(
        "digest", help="print what changed in this memory SINCE YOU LAST VISITED (log-store-only; "
                       "silent when nothing changed) -- safe to run while a server holds the "
                       "graph lock")
    _add_global_flags(p_digest, subparser=True)
    p_digest.add_argument("--json", action="store_true",
                          help="emit the digest as machine-readable JSON")
    p_digest.add_argument("--full", "--no-diff", action="store_true", dest="full",
                          help="print the STATIC summary (profile, counts, recent entities, "
                               "pending inbox) instead of the delta; never advances the "
                               "last-visited watermark")
    p_digest.add_argument("--app", default=None,
                          help="the AI app this text is for, as its MCP client name (e.g. claude-code): "
                               "the 'Last time here' lines show only that app's own sessions")
    p_digest.add_argument("--no-advance", action="store_true", dest="no_advance",
                          help="report the delta WITHOUT advancing the last-visited watermark "
                               "(peek: the same delta is reported again next time)")

    # cg64: the project ledger (log-store-only)
    from .ledger import cli as _ledger_cli
    _ledger_cli.add_parser(sub, _add_global_flags)

    # cg68: the templates library (per user; fill/outputs are log-store-only)
    from .templates import cli as _templates_cli
    _templates_cli.add_parser(sub, _add_global_flags)

    # capture config (Fable F4/P6) -- move capture settings out of scattered env vars into
    # profile.json, managed from the CLI (parity with the configure_capture MCP tool) or chat.
    p_capture = sub.add_parser(
        "capture", help="inspect/change the capture pipeline's configuration (profile.json "
                        "`capture` block; env stays a documented override)")
    _add_global_flags(p_capture, subparser=True)
    capture_sub = p_capture.add_subparsers(dest="capture_cmd")
    p_cap_config = capture_sub.add_parser(
        "config", help="show the effective capture config, or change it with --set")
    _add_global_flags(p_cap_config, subparser=True)
    p_cap_config.add_argument(
        "--set", action="append", default=[], metavar="KEY=VALUE", dest="set_fields",
        help="set a capture config field in profile.json (repeatable), e.g. "
             "--set stop_hook=true --set demote_floor=0.5. Valid keys: auto, stop_hook, "
             "structured (in-session/legacy/off), demote_floor, auto_accept_min (the confidence "
             "a proposal must score to be accepted with no human; above 1.0 turns that off), "
             "min_turns, min_chars, ttl_days")
    p_cap_config.add_argument(
        "--effective", action="store_true",
        help="print ONLY the merged effective config (defaults < profile < env) -- log-free, "
             "opens no backend; this is what the capture hooks consult")
    p_cap_config.add_argument("--json", action="store_true",
                              help="machine-readable JSON output")

    # proposals (Plan 4) -- the review queue. Sub-action shape mirrors `capture`/`prune` above.
    p_props = sub.add_parser(
        "proposals", help="review suggested changes nobody has asserted yet: list the pending "
                          "queue, accept one (appends the real fact), or reject one")
    _add_global_flags(p_props, subparser=True)
    props_sub = p_props.add_subparsers(dest="proposals_cmd")
    p_props_list = props_sub.add_parser(
        "list", help="show proposals awaiting a decision (default: pending only)")
    _add_global_flags(p_props_list, subparser=True)
    p_props_list.add_argument("--origin", default=None,
                              help="filter to one producer: document_extraction | duplicate | drift")
    p_props_list.add_argument("--status", default="pending",
                              help="pending (default) | accepted | rejected | all")
    p_props_list.add_argument("--limit", type=int, default=50)
    p_props_list.add_argument("--json", action="store_true", help="machine-readable JSON output")
    p_props_accept = props_sub.add_parser(
        "accept", help="accept a proposal: appends the real fact alongside the decision")
    _add_global_flags(p_props_accept, subparser=True)
    p_props_accept.add_argument("proposal_id")
    p_props_accept.add_argument("--json", action="store_true", help="machine-readable JSON output")
    p_props_reject = props_sub.add_parser(
        "reject", help="reject a proposal: records the decision, touches the graph not at all")
    _add_global_flags(p_props_reject, subparser=True)
    p_props_reject.add_argument("proposal_id")
    p_props_reject.add_argument("--reason", default=None,
                                help="why it was declined (kept apart from the proposer's rationale)")
    p_props_reject.add_argument("--json", action="store_true", help="machine-readable JSON output")

    # name-audit (nice-names P4)
    p_audit = sub.add_parser(
        "name-audit", help="list entities/documents whose display name looks like a machine "
                           "id (UUID / hex / session-id slug) instead of a plain-language name")
    _add_global_flags(p_audit, subparser=True)
    p_audit.add_argument("--type", default=None, help="filter entities by type")
    p_audit.add_argument("--json", action="store_true",
                         help="emit structured JSON instead of text")

    # shaky / confirm — the human up-pole of the trust loop (read half, then the verb)
    p_shaky = sub.add_parser(
        "shaky", help="list the facts your memory is least sure of — currently demoted or about "
                      "to be — worst first, each with a target you can pass to `confirm`")
    _add_global_flags(p_shaky, subparser=True)
    p_shaky.add_argument("--limit", type=int, default=20, metavar="N",
                         help="how many facts to list (default 20)")
    p_shaky.add_argument("--json", action="store_true",
                         help="emit structured JSON instead of text")

    p_confirm = sub.add_parser(
        "confirm", help="vouch for a fact: mark it human-verified so automated pruning never "
                        "demotes it (and promote it back if it is currently demoted)")
    _add_global_flags(p_confirm, subparser=True)
    p_confirm.add_argument(
        "target", metavar="SPEC",
        help="the fact to confirm: '<entity_type>:<key>' (e.g. 'person:sam rivera'), "
             "'document:<doc_id>', or "
             "'relationship:<rel_key>:<from_type>:<from_key>:<to_type>:<to_key>' — exactly the "
             "`target` string `canongraph shaky` prints")
    p_confirm.add_argument("--note", default=None, metavar="TEXT",
                           help="record WHY you vouched for it")
    p_confirm.add_argument("--undo", action="store_true",
                           help="withdraw a previous confirmation (the fact returns to the "
                                "pruner's normal judgment; it is NOT demoted as a result)")
    p_confirm.add_argument("--json", action="store_true")

    # redact
    p_redact = sub.add_parser(
        "redact", help="permanently remove a document (text + chunks + vectors) from the log "
                       "and every projection, leaving only a contentless audit marker")
    _add_global_flags(p_redact, subparser=True)
    p_redact.add_argument("doc_id", help="doc_id of the document to redact")

    # retract (fact-level): remove an entity (cascading its relationships) or one relationship
    p_retract = sub.add_parser(
        "retract", help="permanently remove a structured FACT — an entity (cascading its "
                        "relationships) or a single relationship — from the log and every "
                        "projection, leaving only a contentless audit marker")
    _add_global_flags(p_retract, subparser=True)
    retract_sub = p_retract.add_subparsers(dest="retract_target")
    p_re_ent = retract_sub.add_parser(
        "entity", help="remove an entity by its natural key; its relationships cascade. "
                       "REFUSED for a merge winner / alias target (retract before merging/aliasing)")
    _add_global_flags(p_re_ent, subparser=True)
    p_re_ent.add_argument("entity_type", help="entity type (e.g. company)")
    p_re_ent.add_argument("key", help="the entity's natural key (e.g. the company name), OR — for a "
                          "COMPOSITE-key type (resolution_keys names several properties, e.g. metric) "
                          "— a JSON object of the identifying properties, e.g. "
                          "'{\"company\":\"Aegis\",\"name\":\"revenue\",\"period\":\"2024\"}'")
    p_re_rel = retract_sub.add_parser(
        "relationship", help="remove one relationship edge; both endpoint entities survive")
    _add_global_flags(p_re_rel, subparser=True)
    p_re_rel.add_argument("rel_key", help="relationship key (e.g. in_sector)")
    p_re_rel.add_argument("from_key", help="the edge's from-endpoint natural key")
    p_re_rel.add_argument("to_key", help="the edge's to-endpoint natural key")

    # prune (Fable #20) — P0 ships the read-only `preview` action; apply/undo/commit follow.
    p_prune = sub.add_parser(
        "prune", help="automated pruning — preview stale / low-value / orphaned memory that a "
                      "pruning policy would demote (read-only in P0)")
    _add_global_flags(p_prune, subparser=True)
    prune_sub = p_prune.add_subparsers(dest="prune_action")
    p_prune_prev = prune_sub.add_parser(
        "preview", help="show pruning candidates for the resolved policy; makes NO changes")
    _add_global_flags(p_prune_prev, subparser=True)
    p_prune_prev.add_argument(
        "--older-than", type=float, default=None, metavar="DAYS",
        help="treat facts older than DAYS as stale (soft tier) — a quick override that works even "
             "without a `pruning:` block in the topology")
    p_prune_prev.add_argument(
        "--min-confidence", type=float, default=None, metavar="F",
        help="also flag facts scored below this confidence")
    p_prune_prev.add_argument("--type", default=None, help="only show candidates of this entity type")
    p_prune_prev.add_argument("--limit", type=int, default=None, metavar="N",
                              help="cap the number of candidates considered")
    p_prune_prev.add_argument("--json", action="store_true", help="emit the plan as JSON")
    p_prune_apply = prune_sub.add_parser(
        "apply", help="DEMOTE the selected candidates (reversible; nothing deleted). Refused under "
                      "CG_READ_ONLY")
    _add_global_flags(p_prune_apply, subparser=True)
    p_prune_apply.add_argument("--older-than", type=float, default=None, metavar="DAYS",
                               help="demote facts older than DAYS (soft tier)")
    p_prune_apply.add_argument("--min-confidence", type=float, default=None, metavar="F")
    p_prune_apply.add_argument("--type", default=None, help="only demote this entity type")
    p_prune_apply.add_argument("--limit", type=int, default=None, metavar="N")
    p_prune_apply.add_argument("--yes", action="store_true",
                               help="skip the confirmation preview and demote immediately")
    p_prune_apply.add_argument("--json", action="store_true")
    p_prune_undo = prune_sub.add_parser(
        "undo", help="re-promote demotions still within their undo window (reverse a demote). "
                     "Refused under CG_READ_ONLY")
    _add_global_flags(p_prune_undo, subparser=True)
    p_prune_undo.add_argument(
        "--target", default=None, metavar="SPEC",
        help="restore only ONE demoted fact instead of everything within the undo window. "
             "SPEC is '<entity_type>:<key>' (e.g. 'person:sam rivera'), 'document:<doc_id>', or "
             "'relationship:<rel_key>:<from_type>:<from_key>:<to_type>:<to_key>'.")
    p_prune_undo.add_argument("--json", action="store_true")
    p_prune_status = prune_sub.add_parser(
        "status", help="show what is currently demoted (read-only)")
    _add_global_flags(p_prune_status, subparser=True)
    p_prune_status.add_argument("--json", action="store_true")
    p_prune_audit = prune_sub.add_parser(
        "audit", help="list the demotion/promotion marker trail (read-only)")
    _add_global_flags(p_prune_audit, subparser=True)
    p_prune_audit.add_argument("--json", action="store_true")
    p_prune_commit = prune_sub.add_parser(
        "commit", help="DESTRUCTIVE: physically purge hard-tier demotions past their undo window "
                       "(archived first). Requires CG_PRUNE_HARD_TIER_ENABLED=1 and --confirm-hard")
    _add_global_flags(p_prune_commit, subparser=True)
    p_prune_commit.add_argument("--confirm-hard", action="store_true",
                                help="required acknowledgement that this permanently deletes facts")
    p_prune_commit.add_argument(
        "-y", "--yes", action="store_true",
        help="skip the stored-file confirmation (asked only when the purge would delete file "
             "bytes, which `prune restore` cannot bring back). Already skipped automatically when "
             "stdin is not a terminal, so a piped/scripted run never hangs.")
    p_prune_commit.add_argument("--dry-run", action="store_true",
                                help="show what WOULD be purged without deleting")
    p_prune_commit.add_argument("--json", action="store_true")
    p_prune_restore = prune_sub.add_parser(
        "restore", help="recover facts from a prune archive file written by `prune commit`")
    _add_global_flags(p_prune_restore, subparser=True)
    p_prune_restore.add_argument("archive", help="path to the prune-archive JSON file")
    p_prune_restore.add_argument("--json", action="store_true")

    # rebuild
    p_rebuild = sub.add_parser(
        "rebuild", help="operator recovery: re-project the graph from the event log (heals any "
                        "log/graph divergence, e.g. a partial redaction)")
    _add_global_flags(p_rebuild, subparser=True)

    # compact-tables (cg33)
    p_compact = sub.add_parser(
        "compact-tables", help="convert a pre-cg33 memory's per-cell table provenance to the "
                               "compact form and reclaim the space (the app does this itself)")
    _add_global_flags(p_compact, subparser=True)
    p_compact.add_argument("--no-vacuum", action="store_true")
    p_compact.add_argument("--json", action="store_true")

    # table-links (Graph 2.0 L1)
    p_tl = sub.add_parser(
        "table-links", help="backfill records, typed links and cell-cited figures from the tables "
                            "a memory already stores (no files, no re-extraction); idempotent, "
                            "undoable (the desktop engine does this itself on open)")
    _add_global_flags(p_tl, subparser=True)
    p_tl.add_argument("--dry-run", action="store_true",
                      help="say what would be read and what it would add (figures per measure, "
                           "new nodes, row links); write nothing")
    p_tl.add_argument("--undo", nargs="?", const="", metavar="RUN",
                      help="take back the last run (or RUN): purge exactly the events it appended")
    p_tl.add_argument("--list", action="store_true", help="list earlier runs")
    p_tl.add_argument("--no-model", action="store_true",
                      help="deterministic mapping only (never ask the curator's model)")
    p_tl.add_argument("--limit", type=int, default=None, help="at most N documents")
    p_tl.add_argument("--force", action="store_true",
                      help="also re-read documents an earlier run finished")
    p_tl.add_argument("--json", action="store_true")

    # redate (cg53)
    p_rd = sub.add_parser(
        "redate", help="re-date existing documents with the current date resolver, from the text "
                       "and file metadata the memory already stores (no re-index); idempotent, "
                       "undoable; a person's corrected date is kept")
    _add_global_flags(p_rd, subparser=True)
    p_rd.add_argument("--dry-run", action="store_true",
                      help="say which documents would change and to what; write nothing")
    p_rd.add_argument("--undo", nargs="?", const="", metavar="RUN",
                      help="take back the last re-dating run (or RUN)")
    p_rd.add_argument("--list", action="store_true", help="list earlier runs")
    p_rd.add_argument("--json", action="store_true")

    # prose-links (cg119)
    p_pl = sub.add_parser(
        "prose-links", help="put back for review the links the old local tagger read from prose "
                            "and accepted automatically (once per project; undoable from Activity)")
    _add_global_flags(p_pl, subparser=True)
    p_pl.add_argument("--dry-run", action="store_true",
                      help="count what would be put back and what is left, and why; write nothing")
    p_pl.add_argument("--json", action="store_true")

    # events (Graph 2.0 P1)
    p_ev = sub.add_parser(
        "events", help="read emails, meeting notes and IC memos into cited deal-event records "
                       "(Claude Code, your own subscription; needs the curator ON); resumable and "
                       "idempotent, with a dollar budget")
    _add_global_flags(p_ev, subparser=True)
    p_ev.add_argument("--status", action="store_true", help="say what is pending; write nothing")
    p_ev.add_argument("--dry-run", action="store_true", help="ask the model, write nothing")
    p_ev.add_argument("--items", type=int, default=None, help="at most N documents")
    p_ev.add_argument("--minutes", type=float, default=None)
    p_ev.add_argument("--usd", type=float, default=None, help="dollar cap for this run")
    p_ev.add_argument("--kinds", default="email,meeting_notes,ic_memo",
                      help="comma list of email, meeting_notes, ic_memo, teaser")
    p_ev.add_argument("--confirm-alias", metavar="ALIAS=FULL NAME", default=None,
                      help="you confirm a nickname names one banker everywhere (e.g. 'Dan=Daniel "
                           "Joett'); 'ALIAS=' withdraws it. Without it a nickname resolves only in "
                           "its own document or firm. Then re-folds (no model call)")
    p_ev.add_argument("--json", action="store_true")

    # graph2 (Graph 2.0 E2)
    p_g2 = sub.add_parser(
        "graph2", help="move an existing data-room memory onto the Graph 2.0 diligence topology "
                       "(a copy of the memory first; one undoable schema change; then the "
                       "table-links backfill) — the app offers this itself on open")
    _add_global_flags(p_g2, subparser=True)
    p_g2.add_argument("--dry-run", action="store_true",
                      help="say whether it is offered and what would change; write nothing")
    p_g2.add_argument("--undo", action="store_true",
                      help="take back the backfill runs since the switch, then the switch")
    p_g2.add_argument("--no-backfill", action="store_true",
                      help="switch only (the desktop engine runs the backfill on open)")
    p_g2.add_argument("--no-model", action="store_true",
                      help="backfill with the deterministic table mapping only")
    p_g2.add_argument("--no-backup", action="store_true", help="skip the copy of the memory")
    p_g2.add_argument("--force", action="store_true",
                      help="migrate even when the memory does not look like a data room")
    p_g2.add_argument("--json", action="store_true")

    # rebuild-graph (CG 2.4)
    p_regraph = sub.add_parser(
        "rebuild-graph", help="re-read every document with the current extraction engine, then "
                              "set aside the engine-written facts it no longer finds (undoable; "
                              "never touches confirmed facts or direct edits)")
    _add_global_flags(p_regraph, subparser=True)
    p_regraph.add_argument("--json", action="store_true")

    # merge
    p_merge = sub.add_parser(
        "merge", help="fold a duplicate entity (loser) into a canonical one (winner): the loser "
                      "is removed and its relationships + linked documents rewire to the winner, "
                      "then the graph is rebuilt from the log")
    _add_global_flags(p_merge, subparser=True)
    p_merge.add_argument("winner", help="canonical entity to KEEP (name / natural key)")
    p_merge.add_argument("loser", help="duplicate entity to fold INTO the winner")
    p_merge.add_argument("--type", default=None, dest="type",
                         help="entity type (required when the topology declares more than one)")

    # alias
    p_alias = sub.add_parser(
        "alias", help="map an alternate key (that does NOT already own its own entity) to an "
                      "existing canonical entity so future ingest/resolve under the alias key "
                      "lands on the canonical entity; to unify two EXISTING entities use `merge`")
    _add_global_flags(p_alias, subparser=True)
    p_alias.add_argument("canonical", help="existing canonical entity (name / natural key)")
    p_alias.add_argument("alias", help="alternate key (with no entity of its own) that should "
                                       "resolve to the canonical entity")
    p_alias.add_argument("--type", default=None, dest="type",
                         help="entity type (required when the topology declares more than one)")

    # sync export|import (Fable #17 — team sync as signed log replication)
    p_sync = sub.add_parser(
        "sync", help="share memory with a teammate via SIGNED, deduplicated log segments "
                     "(export a signed slice of the log; import + verify one). This is signed "
                     "ADDITIVE replication, NOT a CRDT: non-conflicting facts converge, but "
                     "concurrent edits to the SAME field of the SAME entity are last-by-local-"
                     "order, not auto-reconciled (see SECURITY.md)")
    _add_global_flags(p_sync, subparser=True)
    sync_sub = p_sync.add_subparsers(dest="sync_action")
    p_sync_exp = sync_sub.add_parser(
        "export", help="emit a signed segment (manifest + additive fact events) since a cursor; "
                       "requires CG_SYNC_KEY (the shared team key). Read-only.")
    _add_global_flags(p_sync_exp, subparser=True)
    p_sync_exp.add_argument("--since", type=int, default=0, metavar="EVENT_ID",
                            help="export only events with event_id greater than this cursor "
                                 "(default: 0 = the whole log)")
    p_sync_exp.add_argument("--out", default=None, metavar="FILE",
                            help="write the segment JSON to FILE (default: stdout)")
    p_sync_imp = sync_sub.add_parser(
        "import", help="verify (HMAC + topology fingerprint) and idempotently import a segment, "
                       "then rebuild the projection; requires CG_SYNC_KEY. Fail-closed: a "
                       "tampered/wrong-key/incompatible segment imports nothing.")
    _add_global_flags(p_sync_imp, subparser=True)
    p_sync_imp.add_argument("segment", help="path to the segment JSON file to import")

    # ingest-file (Plan 3 Task 4): the composition point — bytes in the vault, text in the graph.
    p_if = sub.add_parser(
        "ingest-file",
        help="add a FILE to the memory: store its bytes, extract its text, and ingest it "
             "(text/Markdown/CSV/TSV/JSON/YAML/TOML/HTML always; DOCX/XLSX/PPTX/PDF need their "
             "extractor — `pip install canongraph[docs]`). A FILE WE CANNOT READ IS NOT ADDED "
             "and NOTHING IS KEPT — no copy of it is stored, so keep your original; re-run this "
             "once an extractor for the format is available.")
    _add_global_flags(p_if, subparser=True)
    p_if.add_argument("path", help="path to the file to ingest")
    p_if.add_argument("--doc-id", default=None, dest="doc_id",
                      help="document id to write it under (default: the file's name). Re-ingesting "
                           "the same doc_id adds a new VERSION rather than a second document.")
    p_if.add_argument("--json", action="store_true", help="emit the result as JSON")

    # ingest-transcript (Fable #15 — automatic capture)
    p_it = sub.add_parser(
        "ingest-transcript",
        help="EXTRACTIVELY capture a Claude Code session transcript (JSONL) as ONE searchable "
             "session document: keeps the substantive user + assistant turns, drops tool-call "
             "noise / tool outputs / thinking / system reminders. Re-running on the same session "
             "UPDATES rather than duplicates (stable doc_id). This RECORDS the session as memory "
             "— it is not AI summarization (the engine has no LLM).")
    _add_global_flags(p_it, subparser=True)
    p_it.add_argument("path", help="path to the transcript .jsonl file")
    p_it.add_argument("--source", default=None,
                      help="source label for the document (default: session:<id>)")
    p_it.add_argument("--session-id", default=None, dest="session_id",
                      help="override the session id used for the stable doc_id / source "
                           "(default: the transcript's own sessionId, else the file name)")
    p_it.add_argument("--dry-run", action="store_true",
                      help="print WHAT would be ingested (doc_id, source, turn/byte counts) "
                           "WITHOUT writing anything")
    p_it.add_argument("--force", action="store_true",
                      help="bypass the minimum-substance gate (CAPTURE_MIN_TURNS/CAPTURE_MIN_CHARS) "
                           "and capture this session even if it's trivial (same as CAPTURE_FORCE=1)")

    # spool-transcript (Fable F1/P1 — hooks call this, not ingest-transcript): ALWAYS spools,
    # never opens the backend or loads an embedder, so a hook invocation can never collide with
    # a running server's Kùzu lock and never pays the embedder's cold-load cost on the hook's own
    # time budget. The spooled item is drained by the running server (opportunistically, or its
    # ~60s background timer) or by `canongraph drain` / `doctor` when no server is running.
    p_st = sub.add_parser(
        "spool-transcript",
        help="ALWAYS spool a Claude Code session transcript (JSONL) into the profile's capture "
             "inbox for the lock-holder (a running server, or the next `canongraph drain`) to "
             "ingest — never opens the graph or loads an embedder. This is what the capture hooks "
             "call; use `ingest-transcript` for a direct, immediate write.")
    _add_global_flags(p_st, subparser=True)
    p_st.add_argument("path", help="path to the transcript .jsonl file")
    p_st.add_argument("--source", default=None,
                      help="source label for the document (default: session:<id>)")
    p_st.add_argument("--session-id", default=None, dest="session_id",
                      help="override the session id used for the stable doc_id / source "
                           "(default: the transcript's own sessionId, else the file name)")
    p_st.add_argument("--dry-run", action="store_true",
                      help="print WHAT would be spooled WITHOUT writing anything")
    p_st.add_argument("--force", action="store_true",
                      help="bypass the minimum-substance gate (CAPTURE_MIN_TURNS/CAPTURE_MIN_CHARS) "
                           "and spool this session even if it's trivial (same as CAPTURE_FORCE=1)")

    # drain (Fable F1/P1): drain the capture inbox now — the no-server case (the running server
    # already drains opportunistically + on a background timer).
    p_drain = sub.add_parser(
        "drain", help="drain the capture inbox (spooled hook/session captures) into the graph "
                      "now; opens the backend directly, like `redact`/`rebuild` — use this when "
                      "no `canongraph serve` is running to drain it for you")
    _add_global_flags(p_drain, subparser=True)

    # embeddings status|migrate
    p_emb = sub.add_parser(
        "embeddings", help="inspect (status) or re-embed (migrate) the profile's embedder")
    _add_global_flags(p_emb, subparser=True)
    p_emb.add_argument("sub", choices=["status", "migrate"], help="embeddings action")
    p_emb.add_argument("--to", default=None, choices=_EMBEDDER_CHOICES,
                       help="target embedder for migrate (default: the current embedder); "
                            "'onnx:<model>' is a transformer encoder on onnxruntime, e.g. "
                            "onnx:bge-small-en-v1.5")

    # extend
    p_extend = sub.add_parser(
        "extend", help="additively grow the profile's schema (new entity/relationship types or "
                       "properties) via a crash-safe migration that rebuilds the graph from the "
                       "immutable log under the new topology")
    _add_global_flags(p_extend, subparser=True)
    p_extend.add_argument("--from-spec", required=True, metavar="FILE",
                          help="the NEW topology YAML/JSON (must be additive over the current one)")
    p_extend.add_argument("--dry-run", action="store_true",
                          help="validate additive-only + print the would-add summary WITHOUT "
                               "mutating the topology or graph (exit 0 if additive, 2 if not)")

    # warmup
    p_warmup = sub.add_parser(
        "warmup", help="pre-load the embedder so the first search/ingest isn't slowed by a "
                       "model load/download")
    _add_global_flags(p_warmup, subparser=True)

    # config
    p_config = sub.add_parser("config", help="print an MCP client config snippet")
    _add_global_flags(p_config, subparser=True)
    p_config.add_argument("--client", default="claude-desktop",
                          choices=["claude-code", "claude-desktop", "cursor", "codex"],
                          help="target MCP client (default: claude-desktop). codex emits/"
                               "merges a [mcp_servers.canongraph] TOML table for "
                               "~/.codex/config.toml instead of a JSON mcpServers snippet")
    p_config.add_argument("--write", action="store_true",
                          help="merge the canongraph mcpServers entry into the client's config "
                               "file (backing it up to *.bak first), preserving other servers; "
                               "creates the file if missing, refuses on unparsable JSON/TOML")
    p_config.add_argument("--config-path", default=None, metavar="FILE",
                          help="override the client config file path to write (default: the "
                               "platform location for --client); mainly for scripting/tests")
    p_config.add_argument("--json", action="store_true",
                          help="emit ONLY the JSON snippet on stdout (pipeable/jq-able); any "
                               "human notes are routed to stderr")

    # setup (P0 of the setup-wizard plan) -- the conversational wizard's deterministic mechanic.
    # Bare `setup` is the human overview; `status --json` is the agent's detection read;
    # begin/complete are the advisory state markers the /setup skill and the SessionStart
    # resume hint share. The dispatch shape mirrors sync/prune/capture's sub-action pattern.
    p_setup = sub.add_parser(
        "setup", help="check (and guide) this machine's CanonGraph setup: detection report, "
                      "per-client wiring, version skew, embedder cache -- the deterministic "
                      "side of the /setup skill")
    _add_global_flags(p_setup, subparser=True)
    setup_sub = p_setup.add_subparsers(dest="setup_action")
    p_setup_status = setup_sub.add_parser(
        "status", help="the full detection report as data. Touches no user config and no "
                       "setup state; the readiness probe can materialize a fresh default "
                       "profile's backing files, exactly as doctor does")
    _add_global_flags(p_setup_status, subparser=True)
    p_setup_status.add_argument("--json", action="store_true",
                                help="emit the report as pure JSON on stdout (the /setup "
                                     "skill's detection surface)")
    p_setup_begin = setup_sub.add_parser(
        "begin", help="mark a setup as in progress (advisory state the SessionStart hook "
                      "uses to offer a resume after the mid-setup client restart)")
    _add_global_flags(p_setup_begin, subparser=True)
    p_setup_complete = setup_sub.add_parser(
        "complete", help="mark setup complete (the /setup skill calls this after the "
                         "smoke test)")
    _add_global_flags(p_setup_complete, subparser=True)
    p_setup_submit = setup_sub.add_parser(
        "submit", help="run ONE wizard action through the shared action layer and print the "
                       "result as JSON (the agent's write path — e.g. submit a topology "
                       "draft, wire a client, run the smoke test)")
    _add_global_flags(p_setup_submit, subparser=True)
    p_setup_submit.add_argument("--action", required=True,
                                help="the action name (advance, create_simple, submit_draft, "
                                     "approve_draft, write_client, set_capture, smoke_server, "
                                     "note, …)")
    p_setup_submit.add_argument("--json-args", default=None, metavar="JSON",
                                help="the action's arguments as an inline JSON object")
    p_setup_submit.add_argument("--args-file", default=None, metavar="FILE",
                                help="read the action's arguments (a JSON object) from a file "
                                     "— for large payloads like a topology YAML draft")

    return parser


# --------------------------------------------------------------------------- handlers

def cmd_mirror(args):
    """cg60: sync the text mirror and print where it is (log store + vault only, lock-safe)."""
    from . import mirror as _mirror
    store, r = _open_log_read(args)
    try:
        from .vault.assets import AssetStore
        assets = AssetStore(r.data_dir) if r.data_dir else None
        res = _mirror.sync(store, assets, r.data_dir, force=bool(getattr(args, "force", False)))
    finally:
        try:
            store.close()
        except Exception:
            pass
    if not res.get("enabled"):
        print("mirror: disabled (CG_MIRROR=off or this memory has no data directory)")
        return 1
    print(f"mirror: {res['dir']}")
    print(f"  documents: {res.get('documents', 'unchanged')}  written: {res.get('written', 0)}  "
          f"removed: {res.get('removed', 0)}")
    return 0


def cmd_serve(args):
    if getattr(args, "tools", None):
        os.environ["CG_MCP_TOOLS"] = args.tools
    from .server import serve
    # Thread --profile through so `canongraph serve --profile X` actually pins the served memory
    # (previously the flag was accepted then silently dropped). None => the active profile.
    serve(profile=getattr(args, "profile", None))
    return 0


def _print_format_support():
    """What this install can actually read (Plan 3 Task 5). A user whose PDFs silently do not
    ingest should be able to find out why in one command rather than by inspecting a traceback
    or guessing which pip package fixes it.

    Reports only — never scolds. An absent optional extractor (the `docs` extra) is a legitimate,
    supported state, not a warning or an error: it is what keeps a minimal install small."""
    from .extract import extractor_status
    st = extractor_status()
    ready = sorted(e for e, i in st.items() if i["available"])
    missing = sorted((e, i["needs"]) for e, i in st.items() if not i["available"])
    print(f"  document formats ready: {' '.join(ready)}")
    if missing:
        pkgs = sorted({needs for _, needs in missing})
        print(f"  not available:          {' '.join(e for e, _ in missing)}")
        print(f"    -> pip install {' '.join(pkgs)}   (or: pip install canongraph[docs])")


def cmd_doctor(args):
    """Print the effective resolution + readiness — the 'where do my writes go, and is it
    healthy?' command (spec §5.1/§6). Also reports document format coverage via
    `_print_format_support()` (Plan 3 Task 5) — which extensions this install can read and, for
    anything missing, the exact `pip install` line that fixes it — so a user whose PDFs silently
    do not ingest finds out why in this one command. Exit 0 if ready, 1 if not; a ProfileConflict
    surfaces cleanly via main()'s wrapper (exit 2).

    Readiness is probed against an EXPLICITLY-resolved target (honoring --profile and
    --allow-env-override) via ``server._readiness_report(resolved=rp)`` — no os.environ /
    server-singleton mutation, so running doctor leaves the process's ambient state untouched."""
    import time

    from . import server as S

    # resolve_profile raises ProfileError/ProfileConflict on ambiguous CG_*; main()'s wrapper
    # turns that into a clean stderr message + exit 2 (fail closed).
    rp = resolve_profile(explicit=getattr(args, "profile", None),
                         allow_env_override=getattr(args, "allow_env_override", False))
    print(f"version: {_version()}")
    print(f"profile: {rp.name}")
    print(f"source: {rp.source}")
    print(f"backend: {rp.backend}")
    print(f"topology_path: {rp.topology_path}")
    print(f"data_dir: {rp.data_dir}")

    # Format coverage (Plan 3 Task 5): install-level, not profile-specific, so it is reported
    # unconditionally here rather than folded into the readiness probe below — a missing optional
    # extractor is never a readiness failure (the `docs` extra is optional on purpose), just
    # something the user should be able to see without reading a traceback.
    _print_format_support()

    ok, checks = S._readiness_report(resolved=rp)
    note = checks.pop("note", None)
    for name, val in checks.items():
        print(f"{name}: {val}")

    # Multi-graph view (C2): "where do my writes go" generalized to ALL memories. The resolved
    # profile above is this invocation's DEFAULT write target; here we list every memory with its
    # counts and mark the default, so a user with several topologies sees the whole picture from
    # one command. Read-only, coexistence-safe (never opens another profile's graph).
    from .profile import list_profiles as _profile_names
    others = _profile_names()
    if len(others) > 1:
        print("memories:")
        for nm in others:
            c = _profile_counts(nm)
            mark = " (default write target)" if nm == rp.name else ""
            if c.get("entities") is None:
                print(f"  - {nm}: (counts unavailable: {c.get('error','?')}){mark}")
            else:
                print(f"  - {nm}: {c['entities']}e / {c['relationships']}r / "
                      f"{c['documents']}d{mark}")

    # Plugin wiring: "will my AI client actually be able to START this?" A memory that is
    # perfectly healthy on disk is still useless if the plugin's `canongraph serve` command
    # can't be resolved, and that used to fail silently (the shipped hooks correctly exit 0 and
    # say nothing; the model just ends up with no memory tools). doctor is a user-INVOKED
    # surface, so this is where it gets said loudly.
    plugin_ok = _doctor_plugin_section()

    # Version skew (setup-wizard P0): the installed PLUGIN's version vs this binary's. Quiet
    # when aligned or unknowable (no plugin found / no package metadata) — an amber worth one
    # line only when the two provably disagree, since a stale plugin's hooks/skills can lag
    # the binary's behavior in ways that read as bugs.
    from .wizard.engine import _version_skew, installed_plugin_version
    plugin_version = installed_plugin_version()
    if _version_skew(_version(), plugin_version):
        print(f"version skew: plugin {plugin_version} != binary {_version()} — update the "
              f"plugin, then restart your client")

    # Capture pipeline observability (Fable F1/F4/P2): doctor used to say NOTHING about capture,
    # which is why the out-of-process lock failure (F1) took a sandbox reproduction to discover.
    # Last capture step + pending-inbox count + effective (env-driven) config, all filesystem-only
    # reads -- never opens the graph beyond the readiness probe above.
    from . import inbox
    print("capture:")
    recent = inbox.read_ledger(rp.root, n=1) if rp.root else []
    if recent:
        last = recent[-1]
        age_s = max(0.0, time.time() - last.get("ts", time.time()))
        print(f"  last: {last.get('step')} ok={last.get('ok')} ({_fmt_ago(age_s)} ago)")
    else:
        print("  last: (no capture activity recorded yet)")
    pending_n = len(inbox.pending(rp.root)) if rp.root else 0
    print(f"  pending inbox: {pending_n}")
    cfg = S._effective_capture_config(rp.root)
    print(f"  config: stop_capture={cfg['stop_capture']} "
          f"structured_autocapture={cfg['structured_autocapture']} "
          f"no_autocapture={cfg['no_autocapture']} demote_floor={cfg['demote_floor']}")
    # If there's something pending AND we're not IN-USE (i.e. we just opened this profile's own
    # throwaway backend above for readiness), drain it now -- doctor is the "next CLI use" this
    # design point counted on for the no-server case.
    if pending_n and checks.get("graph") != "in-use":
        try:
            result = _drain_via_fresh_backend(rp)
            print(f"  drained now: {result['drained']} (failed {result['failed']}, "
                  f"remaining {result['remaining']})")
        except Exception as e:
            print(f"  drain attempt failed: {e}")

    # A live server holding this profile's embedded single-writer graph lock is a sign of life,
    # not a fault: report IN-USE (exit 0) rather than a misleading OK or NOT-READY.
    # The status line reports MEMORY readiness (that's what its exit code has always meant, and
    # what scripts branch on). A missing binary is an environment problem, not a broken memory,
    # so it does not flip the exit code — it gets the loud banner above plus this tail so the
    # summary line can never read as an all-clear on its own.
    tail = "" if plugin_ok else "   ← but `canongraph` is NOT on PATH (see ACTION REQUIRED above)"
    if checks.get("graph") == "in-use":
        print(f"status: IN-USE (a running server holds this profile){tail}")
        if note:
            print(f"note: {note}")
        return 0
    print(("status: OK" if ok else "status: NOT-READY") + tail)
    return 0 if ok else 1


# The ONE install instruction (2.3: CanonGraph ships only as the desktop app — no PyPI). Every
# surface that has to tell a user how to get CanonGraph into their AI client quotes these exact
# strings, so the CLI, the hooks, the wizard and the skills can never drift apart. The name stays
# INSTALL_COMMAND for its callers; the value is a step in the app, not a shell command.
INSTALL_COMMAND = "Open CanonGraph → Settings → AI → Connect Claude Code"
# The command line every app-installed surface uses: the app's launcher (execs the engine bundled
# in the app — desktop/src-tauri/src/launcher.rs). Not on PATH: always call it by this full path.
APP_CLI = "~/Library/Application Support/CanonGraph/bin/canongraph"
APP_CLI_REL = ("Library", "Application Support", "CanonGraph", "bin", "canongraph")
DIAGNOSTICS_HINT = "CanonGraph → Settings → Advanced"


def _app_cli():
    """The app's `canongraph` launcher if the app installed it (an executable file), else None."""
    import os
    p = os.path.join(os.path.expanduser("~"), *APP_CLI_REL)
    return p if os.path.isfile(p) and os.access(p, os.X_OK) else None


def _plugin_binary_status():
    """Where — if anywhere — a *separate* process would find the ``canongraph`` binary.

    Returns ``(path_on_PATH_or_None, recorded_marker_path_or_None)``.

    This is the check that matters for the Claude Code / Claude Desktop plugin: the plugin's
    manifest registers an MCP server whose command is the bare word ``canongraph``, so the
    client resolves it through PATH. ``shutil.which`` asks exactly that question. The second
    value is the absolute path ``canongraph serve`` records at startup
    (``server._write_canongraph_bin_marker``) — the fallback the shipped hooks use when a
    GUI-launched client has a PATH that doesn't include the install's bin dir."""
    import os
    import shutil

    from .profile import canongraph_home

    which = shutil.which("canongraph") or _app_cli()
    marker_path = os.path.join(canongraph_home(), "bin")
    recorded = None
    try:
        with open(marker_path, encoding="utf-8") as f:
            candidate = f.read().strip()
        if candidate and os.path.isfile(candidate):
            recorded = candidate
    except OSError:
        recorded = None            # no marker yet (server never started) — not an error
    return which, recorded


def _print_missing_binary_banner(context):
    """Print the LOUD, actionable "the binary isn't on PATH" block.

    `context` names the surface that noticed, so the message is specific about what will break.
    Deliberately unmissable: a plugin whose MCP server can't launch is the single most common
    first-five-minutes failure, and it used to surface only as a one-line `note:` (or as Claude
    quietly having no memory tools at all)."""
    bar = "=" * 72
    print()
    print(bar)
    print("  ACTION REQUIRED — the `canongraph` binary is NOT on your PATH")
    print(bar)
    print(f"  {context}")
    print()
    print("  CanonGraph runs inside the CanonGraph desktop app. AI clients start its memory")
    print("  server through the app's launcher; with neither the app's launcher nor a")
    print("  `canongraph` on PATH, the server never starts — Claude just silently has no")
    print("  memory tools.")
    print()
    print("  Fix it in the app:")
    print()
    print(f"      {INSTALL_COMMAND}")
    print()
    print("  (Claude Desktop, Cursor and Codex: the same screen, their own Connect button.)")
    print("  Then restart your client. No account is needed.")
    print(f"  Still stuck: {DIAGNOSTICS_HINT}.")
    print(bar)
    print()


def _doctor_plugin_section():
    """Doctor's plugin/wiring section: can a SEPARATE process (your AI client) actually launch
    the memory server? Prints the loud banner when it can't. Returns True when wired."""
    which, recorded = _plugin_binary_status()
    print("plugin:")
    print(f"  canongraph on PATH: {which or 'MISSING'}")
    print(f"  recorded binary path: {recorded or '(none yet — run `canongraph serve` once)'}")
    if which:
        if which == _app_cli():
            print(f"  mcp command: the app's launcher ({APP_CLI}); connect clients in {INSTALL_COMMAND.split(' → Connect')[0]}")
        else:
            print("  mcp command: `canongraph serve` will resolve for a client that inherits this PATH")
        return True
    if recorded:
        print(f"  mcp command: use the absolute path `{recorded} serve` in your client config")
    _print_missing_binary_banner(
        "Any AI client that starts the memory server by name will fail.")
    return False


def _fmt_ago(seconds: float) -> str:
    """Coarse human-readable age ('0s' / '5m' / '3h' / '2d') for doctor's capture section."""
    n = int(seconds)
    if n < 60:
        return f"{n}s"
    if n < 3600:
        return f"{n // 60}m"
    if n < 86400:
        return f"{n // 3600}h"
    return f"{n // 86400}d"


def _profile_counts(name: str) -> dict:
    """Cheap per-memory counts (cg147: COUNT(*) on a read-only connection, see server._profile_counts)."""
    from . import server as _S
    return _S._profile_counts(name)


def cmd_setup(args):
    """`canongraph setup` (P0 of the setup-wizard plan): the deterministic side of the /setup
    skill. Dispatches on the sub-action (mirrors sync/prune/capture): bare => human overview,
    `status [--json]` => the detection report, `begin`/`complete` => advisory state markers.

    Unlike doctor, none of these gate via exit code — 'not ready yet' is setup's normal,
    successful mid-flight answer, so every path exits 0 unless resolution itself fails."""
    action = getattr(args, "setup_action", None)
    if action == "begin":
        return _cmd_setup_begin(args)
    if action == "complete":
        return _cmd_setup_complete(args)
    if action == "submit":
        return _cmd_setup_submit(args)
    return _cmd_setup_status(args)       # bare `setup` and `setup status` share the renderer


def _cmd_setup_status(args):
    import json as _json

    from .wizard import engine

    rp = resolve_profile(explicit=getattr(args, "profile", None),
                         allow_env_override=getattr(args, "allow_env_override", False))
    report = engine.setup_report(resolved=rp)
    if getattr(args, "json", False):
        # Pure JSON on stdout (same contract as `config --json`): the /setup skill's
        # detection read must be pipeable; anything human goes nowhere, not to stdout.
        print(_json.dumps(report, indent=2))
        return 0
    _render_setup_overview(report)
    return 0


def _cmd_setup_begin(args):
    from .wizard import engine

    rp = resolve_profile(explicit=getattr(args, "profile", None),
                         allow_env_override=getattr(args, "allow_env_override", False))
    state = engine.begin_setup(profile=rp.name)
    print(f"setup marked in-progress (profile {state['profile']!r}) — "
          f"resumes across a client restart")
    return 0


def _cmd_setup_complete(args):
    from .wizard import engine

    state = engine.complete_setup()
    print(f"setup marked complete (started {state['started_at']})")
    return 0


def _cmd_setup_submit(args):
    """Run one wizard action through the shared action layer; print the result JSON. Pure
    JSON on stdout (pipeable), exit 0 on ok / 1 on an action error / 2 on a bad invocation."""
    import json as _json

    from .wizard import actions

    action_args = {}
    if args.args_file:
        try:
            with open(args.args_file, encoding="utf-8") as f:
                action_args = _json.load(f)
        except (OSError, _json.JSONDecodeError) as e:
            print(f"cannot read --args-file: {e}", file=sys.stderr)
            return 2
    elif args.json_args:
        try:
            action_args = _json.loads(args.json_args)
        except _json.JSONDecodeError as e:
            print(f"--json-args is not valid JSON: {e}", file=sys.stderr)
            return 2
    if not isinstance(action_args, dict):
        print("action arguments must be a JSON object", file=sys.stderr)
        return 2

    result = actions.dispatch(args.action, action_args)
    print(_json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


def _render_setup_overview(report):
    """The human rendering of the detection report: one screen, honest, next-actions last.
    Every line renders FROM the report — this function may not probe anything itself, so the
    overview and `status --json` can never disagree."""
    plugin = report["plugin"]
    print(f"canongraph {report['version']} — setup overview")
    print(f"profile: {report['profile']['name']} ({report['profile']['backend']})")
    print(f"status: {report['status']}")
    print(f"plugin: canongraph on PATH: {plugin['on_path'] or 'MISSING'}")
    if plugin["skew"]:
        print(f"version skew: plugin {plugin['installed_version']} != binary "
              f"{report['version']} — update the plugin, then restart your client")

    wired, unwired, unknown = [], [], []
    for name, c in report["clients"].items():
        if name == "legacy-claude-json":
            continue
        # wired=None means the config exists but is unreadable — "we don't know" is a
        # different claim from "not wired", and the overview must not conflate them.
        bucket = wired if c["wired"] else (unknown if c["wired"] is None else unwired)
        bucket.append(name)
    if wired:
        print(f"clients wired: {' '.join(sorted(wired))}")
    if unwired:
        print(f"clients not wired: {' '.join(sorted(unwired))}")
    if unknown:
        print(f"clients unknown (config unreadable): {' '.join(sorted(unknown))}")
    if report["clients"]["legacy-claude-json"]["wired"]:
        print("note: legacy ~/.claude.json also registers canongraph — a DUPLICATE of the "
              "Claude Code plugin's registration (two entries mean two servers)")

    emb = report["embedder"]
    cached = {True: "cached", False: "NOT cached (first use pays a download)",
              None: "cache unknown"}[emb["cached"]]
    print(f"embedder: {emb['provider']}/{emb['model'] or '?'} — {cached}")
    if report["formats"]["missing"]:
        print(f"formats not readable: {' '.join(report['formats']['missing'])} "
              f"-> {report['formats']['install_hint']}")
    state = report["state"]
    if state:
        # .get throughout: the state file is advisory and hand-editable — a missing key is
        # not a reason for the overview to crash.
        print(f"setup state: {state.get('phase', '?')} (started {state.get('started_at')})")

    # Next actions, most blocking first. Derived from the same report lines above — an
    # action appears here iff its condition was just printed.
    actions = []
    if not plugin["on_path"]:
        actions.append(f"connect Claude Code from the app: {INSTALL_COMMAND}   (then restart your client)")
    if plugin["skew"]:
        actions.append("update the plugin to match the binary, then restart your client")
    if emb["cached"] is False:
        actions.append("run `canongraph warmup` (background is fine) so the first "
                       "search/capture doesn't stall on the model download")
    if not report["readiness"]["ok"] and plugin["on_path"] and \
            report["status"] != "IN-USE":
        actions.append("run `canongraph doctor` for the detailed readiness view")
    if unwired:
        first, *rest = sorted(unwired)
        also = f"   (also: {', '.join(rest)})" if rest else ""
        actions.append(f"wire another client: `canongraph config --client {first} "
                       f"--write`{also}")
    print("next:")
    if actions:
        for a in actions:
            print(f"  - {a}")
    else:
        print("  - nothing — everything checks out")


def _template_dirs():
    """Candidate filesystem directories that hold bundled topology templates in a DEV checkout:
    the repo-root `topologies/`, resolved from THIS FILE's location. For an INSTALLED package the
    templates ship as package data instead — see `_packaged_templates`/`_resolve_template`.

    THE CWD USED TO BE IN THIS LIST AND IS NOT ANY MORE (gate 2, follow-up to F-13). Because
    `_available_templates()` is built from these directories and is now the allowlist all three
    surfaces share — `canongraph init --template`, the manifest path, and the MCP `create_profile`
    — including the cwd meant the allowlist CONTAINED whatever a `topologies/` directory in the
    current working directory happened to hold. Run a command inside a downloaded repo, a shared
    folder, or /tmp and someone else could plant a template you would install without noticing;
    the assistant resolves templates through the same function, so it was reachable that way too.

    Removing it costs nothing, which is why it is simply gone rather than put behind a flag. The
    entry above is derived from `__file__`, not from where you are standing, so a dev checkout
    still finds its own `topologies/` no matter which directory you invoke from — the two entries
    resolved to the SAME path in the normal case and differed only when you ran from somewhere
    else, which is exactly the case worth refusing."""
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    return [os.path.join(os.path.dirname(here), "topologies")]


def _packaged_templates():
    """The bundled templates shipped as package data under `canongraph/topologies/` (present in
    a pip/uv-installed environment, resolved via importlib.resources). Returns an importlib
    Traversable for the directory, or None if it isn't packaged."""
    import importlib.resources as ir
    try:
        d = ir.files("canongraph").joinpath("topologies")
        return d if d.is_dir() else None
    except (ModuleNotFoundError, FileNotFoundError, NotADirectoryError):
        return None


def _available_templates():
    import os
    names = set()
    for d in _template_dirs():
        if os.path.isdir(d):
            for fn in os.listdir(d):
                if fn.endswith(".yaml"):
                    names.add(fn[:-len(".yaml")])
    pkg = _packaged_templates()
    if pkg is not None:
        for entry in pkg.iterdir():
            if entry.name.endswith(".yaml"):
                names.add(entry.name[:-len(".yaml")])
    return sorted(names)


def _template_path(name):
    """A concrete filesystem path to the DEV-checkout template `name`, or None. (The installed
    package's package-data templates are materialized separately via `_resolve_template`.)"""
    import os
    for d in _template_dirs():
        cand = os.path.join(d, f"{name}.yaml")
        if os.path.exists(cand):
            return cand
    return None


def _resolve_template(name, stack):
    """Resolve bundled template `name` to a concrete filesystem path usable as a `topology_src`.

    Prefers a dev-checkout `topologies/<name>.yaml`; falls back to the package-data copy shipped
    under `canongraph/topologies/` (so `init --template` works in a pip/uv-installed environment
    from any cwd). A package-data file is materialized to a real path via importlib.resources
    `as_file`, whose lifetime is bound to the passed-in ExitStack. Returns None if unknown."""
    fs = _template_path(name)
    if fs is not None:
        return fs
    pkg = _packaged_templates()
    if pkg is not None:
        cand = pkg.joinpath(f"{name}.yaml")
        if cand.is_file():
            import importlib.resources as ir
            return str(stack.enter_context(ir.as_file(cand)))
    return None


def cmd_init(args):
    import contextlib

    from .topology import load_topology, validate_topology
    from .profile import create_profile, set_active_profile

    # `init` creates a memory AND moves the active pointer — create_profile + use_profile under
    # another name, so it carries the same gate. (Batch mode below creates several, same rule.)
    refused = _refuse_memory_admin("create_profile")
    if refused is not None:
        return refused

    # Batch mode: create several memories from one manifest (multiple topologies, one command).
    if getattr(args, "from_manifest", None):
        return _init_from_manifest(args.from_manifest)

    name = args.name or "default"
    topology_src = None
    if not args.from_spec and not args.template:
        # CG 2.1 B1: a memory created without a chosen shape starts from the universal base
        # ontology (profile.default_template()) — unless it already exists, in which case
        # create_profile is idempotent and keeps its topology.
        from .profile import default_template
        args.template = default_template()

    # An ExitStack holds any importlib.resources `as_file` context (for a package-data template)
    # open across the create_profile copy, then cleans it up on the way out.
    with contextlib.ExitStack() as stack:
        if args.from_spec:
            # Validate BEFORE install so an invalid topology never lands in a profile dir
            # (create nothing, exit 2). load_topology already validates + raises on issues;
            # a defensive validate_topology re-check keeps the contract explicit.
            try:
                topo = load_topology(args.from_spec)
            except Exception as e:
                print(str(e), file=sys.stderr)
                return 2
            issues = validate_topology(topo)
            if issues:
                for it in issues:
                    print(it, file=sys.stderr)
                return 2
            topology_src = args.from_spec
        elif args.template:
            # SECURITY (G2-F13): resolve `template` against the SAME bundled allowlist the MCP
            # `create_profile` path (server.py) and the manifest path (`_init_from_manifest`)
            # apply — `_available_templates()`, the one implementation, not a second copy. The
            # allowlist must be consulted BEFORE `_resolve_template`, whose `_template_path`
            # joins the raw name onto a template dir: `--template ../../../../etc/passwd` (or an
            # absolute name, which os.path.join lets win outright) would otherwise copy an
            # arbitrary *.yaml into the new profile's topology.yaml and activate it.
            avail = _available_templates()
            if args.template not in set(avail):
                print(f"unknown template {args.template!r}; "
                      f"available: {', '.join(avail) or '(none bundled)'}",
                      file=sys.stderr)
                return 2
            topology_src = _resolve_template(args.template, stack)
            if topology_src is None:
                print(f"unknown template {args.template!r}; "
                      f"available: {', '.join(avail) or '(none bundled)'}",
                      file=sys.stderr)
                return 2

        create_profile(name, topology_src=topology_src)
    set_active_profile(name)
    r = resolve_profile(explicit=name)
    print(f"initialized profile {name!r}")
    print(f"topology: {r.topology_path}")
    print(f"data_dir: {r.data_dir}")
    print("run `canongraph config` to get an MCP client snippet")
    return 0


def _init_from_manifest(path: str) -> int:
    """Create several memories from one manifest — the "multiple topologies from a single command"
    path. Manifest (YAML or JSON): {profiles: [{name, template?, from_spec?}, ...]}. Each entry is
    validated (name required; template OR from_spec, not both; a from_spec is validated before
    install) and created idempotently. Does NOT change the active profile. Fails closed on a bad
    manifest (exit 2) without creating a partial set only when the ERROR is in parsing; per-profile
    errors are reported and skipped so one bad entry doesn't sink the rest (exit 1 if any failed)."""
    import contextlib
    import yaml
    from .profile import create_profile
    from .topology import load_topology, validate_topology
    try:
        doc = yaml.safe_load(open(path, encoding="utf-8")) or {}
    except Exception as e:
        print(f"cannot read manifest {path!r}: {e}", file=sys.stderr)
        return 2
    entries = doc.get("profiles") if isinstance(doc, dict) else None
    if not isinstance(entries, list) or not entries:
        print("manifest must be a mapping with a non-empty `profiles:` list", file=sys.stderr)
        return 2
    created, failed = [], []
    for i, e in enumerate(entries):
        if not isinstance(e, dict) or not e.get("name"):
            print(f"profiles[{i}]: each entry needs a `name`", file=sys.stderr)
            failed.append(str(i)); continue
        name = e["name"]
        template, from_spec = e.get("template"), e.get("from_spec")
        if template and from_spec:
            print(f"{name}: give `template` OR `from_spec`, not both", file=sys.stderr)
            failed.append(name); continue
        try:
            with contextlib.ExitStack() as stack:
                topology_src = None
                if template:
                    if template not in _available_templates():
                        avail = ", ".join(_available_templates()) or "(none bundled)"
                        print(f"{name}: unknown template {template!r}; available: {avail}",
                              file=sys.stderr)
                        failed.append(name); continue
                    topology_src = _resolve_template(template, stack)
                elif from_spec:
                    issues = validate_topology(load_topology(from_spec))
                    if issues:
                        print(f"{name}: invalid topology {from_spec!r}: " + "; ".join(issues),
                              file=sys.stderr)
                        failed.append(name); continue
                    topology_src = from_spec
                create_profile(name, topology_src=topology_src)
            created.append(name)
            print(f"created profile {name!r}" + (f" (template {template})" if template else
                                                 f" (from {from_spec})" if from_spec else ""))
        except Exception as ex:                       # bad name, unreadable spec, etc.
            print(f"{name}: {ex}", file=sys.stderr)
            failed.append(name)
    print(f"\n{len(created)} profile(s) created" + (f", {len(failed)} failed" if failed else "")
          + ". Use `canongraph profile ls` to see them; `use_profile`/`--profile` to target one.")
    return 1 if failed else 0


def _open_backend(args):
    """Build the (log, graph) backend for the RESOLVED profile — for commands that need the graph
    (redact/rebuild). Callers MUST close both stores."""
    from .backends.factory import make_backend
    from .topology import load_topology
    r = _resolved_from_args(args)
    log, graph = make_backend(load_topology(r.topology_path),
                              backend=r.backend, data_dir=r.data_dir,
                              topology_path=r.topology_path)
    return log, graph, r


def _open_log_read(args):
    """Open ONLY the log store for the RESOLVED profile — for read-only inspection commands
    (list/show/export). The log store (SQLite in WAL mode) is the whole source of
    truth these commands need (current_entities/current_relationships/current_documents/
    entity_provenance), so — like the viewer — they never open the single-writer, file-locked
    Kùzu graph and can run alongside a live MCP server without a lock collision. Caller MUST
    close the returned log store."""
    from .viewer import _open_log_store
    r = _resolved_from_args(args)
    return _open_log_store(r), r


def _entity_name(ent):
    """Best-effort display name for an entity row — the ONE shared policy in canongraph.display
    (nice-names P0): the human `name` property (original casing), then the PRETTIFIED
    natural_key, then the id."""
    from .display import display_name
    return display_name(ent)


def _recent_entity_names(events, limit=5, *, store=None, demoted=(), min_confidence=0.0):
    """Best-effort ~`limit` most-recently-touched entity display names, newest first, deduped by
    identity. The materialized `entity` table carries no timestamp column, so recency comes from
    the tail of the raw event log instead (walked newest-first) -- this is presentation, not truth,
    hence best-effort: any hiccup (an odd payload shape) skips that row rather than raising, since
    `digest` must never fail a session-start hook over a cosmetic recency list.

    W1-3: currently-DEMOTED and BELOW-FLOOR-confidence entities are EXCLUDED. This list is the
    "here's what you already know" half of the digest, and the demote loop exists precisely to
    suppress those guesses -- re-surfacing them at session start would undo it."""
    from . import digest as _digest

    # Confidence is folded per identity across the WHOLE log (best/max, matching prune's
    # `_fold_conf`), so one later low-confidence touch can't hide a fact asserted confidently
    # earlier. Done in a forward pass before the newest-first walk below.
    best = {}
    for ev in events:
        try:
            if ev.get("kind") != "entity":
                continue
            ident = _digest._entity_identity(store, ev.get("entity_type"),
                                             ev.get("payload") or {}, ev.get("entity_key"))
            best[ident] = _digest._fold_confidence(best.get(ident), ev.get("confidence"))
        except Exception:
            continue

    seen = set()
    out = []
    for ev in reversed(events):
        try:
            if ev.get("kind") != "entity":
                continue
            et, ek = ev.get("entity_type"), ev.get("entity_key")
            payload = ev.get("payload") or {}
            ident = _digest._entity_identity(store, et, payload, ek)
            if ident in seen or ident[1] is None:
                continue
            seen.add(ident)
            if ("entity", ident[0], ident[1]) in demoted:
                continue
            conf = best.get(ident)
            if conf is not None and conf < min_confidence:
                continue
            name = (payload.get("properties") or {}).get("name") or ident[1]
            out.append(_digest._label(et, name))
            if len(out) >= limit:
                break
        except Exception:
            continue
    return out


def _overview_text(r) -> str:
    """The saved plain-text Overview of the project (`overview/view.py`), or "". Never raises."""
    try:
        from .overview import view as _ovv
        return _ovv.read_text(getattr(r, "data_dir", None) or r.root)
    except Exception:  # noqa: BLE001 - a session start never fails over it
        return ""


def _static_digest_lines(name, n_entities, n_rels, n_docs, recent, pending_n):
    """The ORIGINAL static summary (Fable P3), kept verbatim as the `--full` escape hatch and as
    the FIRST-RUN fallback -- when there's no watermark yet, "everything you've ever captured" is
    not a useful delta, so a brand-new visitor gets today's concise summary instead of a firehose
    of the whole history."""
    if not n_entities and not n_rels and not n_docs and not pending_n:
        return [f"CanonGraph memory '{name}' is empty -- nothing captured yet."]
    lines = [f"CanonGraph memory: {name}",
             f"{n_entities} entities / {n_rels} relationships / {n_docs} documents"]
    if recent:
        lines.append("recently touched: " + "; ".join(recent))
    lines.append(f"pending capture inbox: {pending_n}")
    return lines


def cmd_digest(args):
    """W1-3: a DIFF-FIRST, LOG-STORE-ONLY memory digest -- *what changed since you last visited*.

    The old static summary (counts + recent entities + pending inbox) printed the same thing every
    session, which is noise you learn to ignore. This reports the DELTA instead: facts added,
    facts updated, links added, documents captured, demotions/promotions -- and prints NOTHING
    when nothing changed, so `hooks/session-start.sh` stays quiet (its `[ -z "$DIGEST" ]` guard).

    The event log IS the diff: it is append-only and event_id-ordered, so a single per-profile
    `event_id` watermark (canongraph.digest, a private state file in the profile dir) exactly
    separates "already seen" from "new". Everything past it is, by construction, new to you.

    Opens ONLY the log store (`_open_log_read`, like list/show/export) -- NEVER the Kùzu graph --
    so it is always safe to run while a live `canongraph serve` holds the graph's single-writer
    lock. It must never raise and must exit 0 even for a brand-new, completely empty profile, so
    EVERY step below degrades to a safe value: an unreadable log falls back to the static summary
    (and, critically, does NOT advance the watermark -- a failure path must never swallow a delta
    the user was never shown).

    Escape hatches: `--full`/`--no-diff` prints the old static summary (and never advances the
    watermark, for the same reason); `--no-advance` peeks at the delta without consuming it;
    `--json` keeps every legacy key and adds `first_run` / `since_event_id` / `head_event_id` /
    `delta`."""
    import json as _json

    from . import digest as _digest, inbox
    from .profile import effective_capture_config

    want_json = bool(getattr(args, "json", False))
    full = bool(getattr(args, "full", False))
    no_advance = bool(getattr(args, "no_advance", False))

    log, r = _open_log_read(args)
    try:
        try:
            events = log.read_events()
            readable = True
        except Exception:
            events, readable = [], False     # corrupt/locked log -> summary, and NEVER advance

        # The SAME demote floor the prune loop uses, via the ONE precedence resolver (defaults 0.35
        # < profile.json capture.demote_floor < CG_PRUNE_MIN_CONFIDENCE / CANONGRAPH_DEMOTE_FLOOR
        # env), so "excluded as low confidence" here means exactly "would be demoted there" — and an
        # env override is honored (which `effective_capture_config` without `env=` silently missed).
        min_conf = 0.0
        if r.root:
            try:
                min_conf = _cli_demote_floor(r)
            except Exception:
                min_conf = 0.0
        try:
            from .prune import demoted_target_keys
            demoted = demoted_target_keys(events)
        except Exception:
            demoted = set()

        since = _digest.read_watermark(r.root)
        pending_before = _digest.read_pending_mark(r.root)
        pending_n = len(inbox.pending(r.root)) if r.root else 0
        first_run = since is None

        delta = None
        if readable:
            try:
                delta = _digest.compute_delta(events, since, store=log, min_confidence=min_conf)
            except Exception:
                delta = None

        def _small_counts():
            """entities + relationships via the O(1) COUNT(*) helpers (no row materialization) --
            all the collapsed no-change line needs."""
            try:
                return log.count_entities(), log.count_relationships()
            except Exception:
                return len(log.current_entities()), len(log.current_relationships())

        def _summary():
            n_e, n_r = _small_counts()
            recent = _recent_entity_names(events, limit=5, store=log, demoted=demoted,
                                          min_confidence=min_conf)
            return n_e, n_r, log.query("SELECT count(*) AS n FROM document")[0]["n"], recent

        if want_json:
            n_e, n_r, n_d, recent = _summary()
            print(_json.dumps({
                "profile": r.name, "entities": n_e, "relationships": n_r, "documents": n_d,
                "recent_entities": recent, "pending_inbox": pending_n,
                "first_run": first_run, "since_event_id": since,
                "head_event_id": (delta or {}).get("head_event_id", 0),
                "delta": delta or {}}))
        elif full or first_run or delta is None:
            n_e, n_r, n_d, recent = _summary()
            if _overview_text(r):
                recent = []                # cg174: the Overview replaces the list of names
            for line in _static_digest_lines(r.name, n_e, n_r, n_d, recent, pending_n):
                print(line)
        else:
            if _overview_text(r):          # cg174: the Overview replaces the list of new names
                delta = {**delta, "new_facts": [], "updated_facts": []}
            text = _digest.render(delta, r.name, pending=pending_n,
                                  pending_before=pending_before)
            if not text:
                n_e, n_r = _small_counts()
                text = _digest.render_unchanged(r.name, n_e, n_r)
            if text:
                print(text)
        if not want_json:
            try:                          # cg246: what the last session here did; silent without one
                from . import session_log as _slog
                # (names only: reading every document's text here held 300 MB on a large project)
                names = {d["doc_id"]: (d.get("source") or d["doc_id"])
                         for d in log.query("SELECT doc_id, source FROM document")}
                app = getattr(args, "app", None)
                answers = None
                if app == "claude-code":      # the captured sessions are Claude Code's own
                    from . import transcript as _tr
                    answers = _tr.last_answers(
                        (d["doc_id"], d["source"], d["head"]) for d in log.query(
                            "SELECT doc_id, source, substr(text, 1, 1500) AS head FROM document "
                            "WHERE doc_id >= 'session-' AND doc_id < 'session.'"))
                for line in _slog.last_time_lines(r.root, names, app=app, answers=answers):
                    print(line)
                from .pages import store as _pstore       # cg255: one line, only when pages exist
                pl = _pstore.start_line(log)
                if pl:
                    print(pl)
            except Exception:  # noqa: BLE001 - never wedge a session start
                pass
            ov = _overview_text(r)         # cg174: what the documents state, capped
            if ov:
                print(ov)
            try:                          # what a model read across the documents, if it has
                from .reading import read_brief
                b = read_brief(getattr(r, "data_dir", None) or r.root)
                if b:
                    print(b)
            except Exception:  # noqa: BLE001 - never wedge a session start
                pass
    finally:
        log.close()

    # Advance the watermark ONLY after a successful report -- otherwise every session would
    # report the same "delta" forever. `--full` (a static summary, not a delta) and `--no-advance`
    # deliberately don't, so neither can silently swallow a change the user was never shown; an
    # unreadable log (delta is None) can't either. The write is atomic and best-effort: if it
    # fails, the next digest simply re-reports this window -- never a crash, never a corrupt file.
    if delta is not None and not full and not no_advance:
        _digest.write_watermark(r.root, delta["head_event_id"], pending_n)
    return 0


def cmd_capture(args):
    """Fable F4/P6: `canongraph capture <action>` -- today just `config` (show/--set/--effective);
    the dispatch shape mirrors `prune`'s sub-action pattern so a future capture verb (e.g.
    a manual `capture now`) has an obvious place to land."""
    action = getattr(args, "capture_cmd", None) or "config"
    if action == "config":
        return _capture_config(args)
    print(f"unknown capture command {action!r}; supported: config", file=sys.stderr)
    return 2


def cmd_proposals(args):
    """`canongraph proposals <list|accept|reject>` (Plan 4) -- the review surface in a terminal.

    Thin over the server verbs on purpose (the shape `cmd_ingest_file` set): `list_proposals` /
    `accept_proposal` / `reject_proposal` are the single implementation, so the terminal and the
    assistant review through exactly the same code and neither can grow a behaviour the other
    lacks — they cannot drift on what "pending" means or on what accepting appends. What belongs
    HERE is the reporting."""
    import json as _json
    import os

    from . import server as _srv

    action = getattr(args, "proposals_cmd", None) or "list"
    prof = getattr(args, "profile", None)
    if action in ("accept", "reject") and os.getenv("CG_READ_ONLY") == "1":
        print(f"read-only mode (CG_READ_ONLY=1): refusing to {action} a proposal", file=sys.stderr)
        return 2
    if action == "list":
        status = getattr(args, "status", "pending")
        out = _srv.list_proposals(status=None if status == "all" else status,
                                  origin=getattr(args, "origin", None),
                                  limit=getattr(args, "limit", 50), profile=prof)
        if getattr(args, "json", False):
            print(_json.dumps(out, indent=2, default=str))
            return 0
        rows = out["proposals"]
        if not rows:
            print("no proposals awaiting a decision")
            return 0
        for p in rows:
            change = p.get("change") or {}
            what = change.get("kind", "?")
            detail = (change.get("properties") or {}).get("name") or change.get("rel_key") or ""
            print(f"{p['proposal_id']}  [{p['status']}]  {p['origin']}  {what} {detail}".rstrip())
            if p.get("rationale"):
                print(f"    proposed because: {p['rationale']}")
            if p.get("resolution_reason"):
                print(f"    decided because:  {p['resolution_reason']}")
        print(f"\n{out['count']} proposal(s)")
        return 0
    if action in ("accept", "reject"):
        if action == "accept":
            out = _srv.accept_proposal(args.proposal_id, profile=prof)
        else:
            out = _srv.reject_proposal(args.proposal_id, reason=getattr(args, "reason", None),
                                       profile=prof)
        if getattr(args, "json", False):
            print(_json.dumps(out, indent=2, default=str))
            return 0
        if out.get("already_resolved"):
            print(f"{args.proposal_id} was already {out['status']} — nothing appended")
        else:
            print(f"{args.proposal_id} {out['status']}")
        return 0
    print(f"unknown proposals command {action!r}; supported: list, accept, reject",
          file=sys.stderr)
    return 2


def _capture_config(args):
    """`canongraph capture config` -- show the effective capture config (defaults < profile.json
    `capture` block < env), --set to write to profile.json, --effective [--json] for a log-free,
    NO-BACKEND-OPEN machine-readable dump (this is what the capture hooks consult via
    `capture config --effective --json`, so it must stay fast and never touch Kùzu/the log store)."""
    import os
    import json as _json

    from .profile import (capture_config as _read_capture_config, capture_env_overrides,
                          effective_capture_config, validate_capture_fields, write_capture_config)

    # Resolving the profile is a plain filesystem read (profile.json path) -- NO backend/topology
    # open, so `--effective --json` stays hook-safe (log-free, never collides with a running
    # server's Kùzu lock).
    r = _resolved_from_args(args)

    set_fields = getattr(args, "set_fields", None) or []
    if set_fields:
        # `--set` performs the IDENTICAL write as the `configure_capture` MCP tool, which is
        # memory-ADMIN: suppressed by CANONGRAPH_LOCK_MEMORIES as well as CG_READ_ONLY. This used
        # to check only CG_READ_ONLY — a textbook half-fix, since the lock exists precisely to let
        # a user allow capture while forbidding changes to capture POLICY. Both now come from the
        # one shared gate (exit 3 preserved).
        refused = _refuse_memory_admin("configure_capture")
        if refused is not None:
            return refused
        raw = {}
        for kv in set_fields:
            if "=" not in kv:
                print(f"--set expects KEY=VALUE, got {kv!r}", file=sys.stderr)
                return 2
            k, v = kv.split("=", 1)
            raw[k.strip()] = v.strip()
        try:
            validated = validate_capture_fields(raw)
        except ValueError as e:
            print(str(e), file=sys.stderr)
            return 2
        current = _read_capture_config(r.root) or {}
        merged = {**current, **validated}
        if not r.root:
            print("no on-disk profile to write into (an ad-hoc CG_TOPOLOGY/CG_DATA_DIR env "
                  "target has no profile.json)", file=sys.stderr)
            return 2
        write_capture_config(r.root, merged)
        print(f"capture config updated for profile {r.name!r}: "
              + ", ".join(f"{k}={v}" for k, v in validated.items()))

    cfg = effective_capture_config(r.root, env=os.environ)

    if getattr(args, "json", False):
        print(_json.dumps(cfg))
        return 0

    if getattr(args, "effective", False):
        for k, v in cfg.items():
            print(f"{k}: {v}")
        return 0

    # Plain "capture config" (no --set, no --effective/--json): a human-readable show with a
    # best-effort SOURCE per field (profile.json vs. an env override vs. the built-in default) --
    # env is checked with the SAME detection logic the resolver itself uses, so "source" can never
    # disagree with the value shown.
    profile_raw = _read_capture_config(r.root) or {}
    env_over = capture_env_overrides(os.environ)
    print(f"capture config (profile {r.name!r}):")
    for k, v in cfg.items():
        if k in env_over:
            src = "env"
        elif k in profile_raw and profile_raw[k] is not None:
            src = "profile"
        else:
            src = "default"
        print(f"  {k} = {v}  [{src}]")
    return 0


def cmd_list(args):
    log, _ = _open_log_read(args)
    try:
        if args.documents:
            docs = log.current_documents()
            if not docs:
                print("(no documents)")
            for d in docs:
                print(f"{d['doc_id']}\t{d.get('source') or ''}")
            return 0
        ents = log.current_entities()
        if args.type:
            ents = [e for e in ents if e.get("entity_type") == args.type]
        if not ents:
            print("(no entities)")
        for e in ents:
            print(f"{e.get('entity_type')}\t{_entity_name(e)}")
        return 0
    finally:
        log.close()


def cmd_name_audit(args):
    """Nice-names P4: list every entity whose DISPLAY name (the shared canongraph.display
    policy — name property, else prettified natural_key, else id) is id-like, plus every
    document whose label (source / first text line, the viewer's P1 policy) is. This is
    exactly what the prettifier can't rescue: fixing it means re-ingesting the entity with a
    human `name` property (the capture skill's P3 remediation) or re-capturing the document
    with a real title. Read-only over the log store (like list/show/export — never opens the
    graph, coexists with a live server); always exits 0 (informational)."""
    import json

    from .display import display_name, is_idlike
    from .viewer import _doc_label

    log, _ = _open_log_read(args)
    try:
        ents = log.current_entities()
        if args.type:
            ents = [e for e in ents if e.get("entity_type") == args.type]
        flagged = []
        for e in ents:
            disp = display_name(e)
            if disp and is_idlike(str(disp)):
                flagged.append({"entity_type": e.get("entity_type"),
                                "entity_id": e.get("entity_id"),
                                "display_name": str(disp)})
        # Documents are unfiltered by --type (that flag filters entity types only).
        docs_flagged = []
        if not args.type:
            for d in log.current_documents():
                label = _doc_label(d)
                if label and is_idlike(str(label)):
                    docs_flagged.append({"doc_id": d.get("doc_id"),
                                         "source": d.get("source"), "label": str(label)})
        if args.json:
            print(json.dumps({"entities": flagged, "documents": docs_flagged,
                              "entities_checked": len(ents)}, indent=2))
            return 0
        if not flagged and not docs_flagged:
            print(f"(checked {len(ents)} entities — every display name is plain-language)")
            return 0
        for f in flagged:
            print(f"{f['entity_type']}\t{f['display_name']}\t{f['entity_id']}")
        for f in docs_flagged:
            print(f"document\t{f['label']}\t{f['doc_id']}")
        print(f"\n{len(flagged)} entity(ies) + {len(docs_flagged)} document(s) display as "
              f"machine ids — fix an entity by re-ingesting it with a human `name` property "
              f"(same identity key); re-capture a session document to pick up an extractive "
              f"title.")
        return 0
    finally:
        log.close()


def _safe_filename(text):
    import re
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", str(text)).strip("_")
    return slug or "entity"


def cmd_export(args):
    import json
    import os

    log, _ = _open_log_read(args)
    try:
        ents = log.current_entities()
        rels = log.current_relationships()
        docs = log.current_documents()
    finally:
        log.close()

    out = os.path.abspath(os.path.expanduser(args.out))
    os.makedirs(out, exist_ok=True)

    if args.format == "json":
        # Single portable file; the round-trip guarantee is that reading this back yields the
        # same entity/relationship/document sets (nothing silently dropped).
        with open(os.path.join(out, "memory.json"), "w", encoding="utf-8") as f:
            json.dump({"entities": ents, "relationships": rels, "documents": docs},
                      f, indent=2, sort_keys=True)
        print(f"exported {len(ents)} entities, {len(rels)} relationships, "
              f"{len(docs)} documents to {os.path.join(out, 'memory.json')}")
        return 0

    # markdown: one .md per entity (properties + relationships), a documents/ folder.
    by_id = {e.get("entity_id"): _entity_name(e) for e in ents}
    rels_by_entity = {}
    for r in rels:
        rels_by_entity.setdefault(r.get("from_entity_id"), []).append(r)
        rels_by_entity.setdefault(r.get("to_entity_id"), []).append(r)

    for e in ents:
        eid = e.get("entity_id")
        lines = [f"# {_entity_name(e)}", "", f"- type: {e.get('entity_type')}",
                 f"- id: {eid}", "", "## Properties", ""]
        for k, v in sorted((e.get("properties") or {}).items()):
            lines.append(f"- {k}: {v}")
        lines += ["", "## Relationships", ""]
        related = rels_by_entity.get(eid, [])
        if not related:
            lines.append("- (none)")
        for r in related:
            if r.get("from_entity_id") == eid:
                lines.append(f"- {r.get('rel_key')} -> {by_id.get(r.get('to_entity_id'))}")
            else:
                lines.append(f"- {by_id.get(r.get('from_entity_id'))} -> {r.get('rel_key')}")
        fname = f"{_safe_filename(_entity_name(e))}-{_safe_filename(eid)}.md"
        with open(os.path.join(out, fname), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    docs_dir = os.path.join(out, "documents")
    os.makedirs(docs_dir, exist_ok=True)
    for d in docs:
        fname = f"{_safe_filename(d['doc_id'])}.md"
        body = [f"# {d['doc_id']}", "", f"- source: {d.get('source') or ''}", "", d.get("text") or ""]
        with open(os.path.join(docs_dir, fname), "w", encoding="utf-8") as f:
            f.write("\n".join(body) + "\n")

    print(f"exported {len(ents)} entities, {len(rels)} relationships, "
          f"{len(docs)} documents to {out}")
    return 0


def cmd_sync(args):
    """Team sync (Fable #17): `sync export` emits a signed log segment; `sync import` verifies +
    idempotently imports one, then rebuilds the projection. Both require CG_SYNC_KEY (the shared
    team key). Dispatches on the sub-action."""
    action = getattr(args, "sync_action", None)
    if action == "export":
        return _cmd_sync_export(args)
    if action == "import":
        return _cmd_sync_import(args)
    print("sync requires an action: `sync export [--since N] [--out FILE]` or "
          "`sync import <SEGMENT>`", file=sys.stderr)
    return 2


def _cmd_sync_export(args):
    """Emit a signed segment of the additive fact events since --since (default: all) to --out
    (default: stdout). Read-only — opens the log store only. Requires CG_SYNC_KEY."""
    import json

    from . import sync
    from .profile import instance_actor, sync_key
    from .topology import load_topology

    log, r = _open_log_read(args)
    try:
        key = sync_key(r.meta)
        actor = instance_actor(r.meta)
        topo = load_topology(r.topology_path)
        try:
            seg = sync.build_segment(log, topo, actor=actor, key=key, since=args.since)
        except sync.SyncError as e:
            print(str(e), file=sys.stderr)
            return 1
    finally:
        log.close()

    text = json.dumps(seg, indent=2, sort_keys=True)
    if args.out:
        import os
        out = os.path.abspath(os.path.expanduser(args.out))
        with open(out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        m = seg["manifest"]
        print(f"exported {m['event_count']} event(s) as {actor!r} to {out}")
    else:
        print(text)
    return 0


def _cmd_sync_import(args):
    """Verify + idempotently import a segment under the write-lock, then rebuild the projection.
    Fail-closed: a tampered / wrong-key / topology-incompatible segment imports NOTHING. Requires
    CG_SYNC_KEY. Reconciles the embedder BEFORE importing (so a dim mismatch fails fast)."""
    import json

    from . import sync
    from .embed import make_embedder
    from .profile import sync_key
    from .project import Projector
    from .server import _reconcile_embedder
    from .topology import load_topology

    try:
        with open(args.segment, "r", encoding="utf-8") as f:
            segment = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"cannot read segment {args.segment!r}: {e}", file=sys.stderr)
        return 1

    log, graph, r = _open_backend(args)
    try:
        key = sync_key(r.meta)
        topo = load_topology(r.topology_path)
        embedder = make_embedder(_profile_embedder_name(r))
        _reconcile_embedder(r, embedder=embedder)
        try:
            with log.write_lock():
                res = sync.import_segment(log, segment, key=key, topo=topo)
                Projector(log, graph, topo, embedder=embedder).rebuild_from_log(floor=_cli_demote_floor(r))
        except sync.SyncError as e:
            # Fail-closed: verification / topology guard rejected the segment; nothing imported.
            print(str(e), file=sys.stderr)
            return 1
    finally:
        log.close()
        graph.close()

    who = res.get("actor") or "unknown"
    print(f"imported {res['appended']} new event(s) from {who!r} "
          f"({res['skipped']} already present); projection rebuilt")
    return 0


def cmd_ingest_file(args):
    """Add a FILE to the memory (Plan 3 Task 4): store its bytes, extract its text, ingest it.

    Thin by design — the composition lives in `server.ingest_file`, so the terminal and the
    assistant put a file into memory through exactly the same code, and neither can grow a
    behaviour the other lacks. What belongs HERE is the reporting: a file that was stored but not
    read is not an error to swallow, and an unread figure is not a detail to omit."""
    import os

    if os.getenv("CG_READ_ONLY") == "1":
        print("read-only mode (CG_READ_ONLY=1): refusing to ingest file", file=sys.stderr)
        return 2
    if not os.path.isfile(args.path):
        print(f"no such file: {args.path}", file=sys.stderr)
        return 2
    import json as _json

    import canongraph.server as S
    # `ingest_file` is confined to CG_INGEST_ROOTS (gate 2 F-7) because it is reachable by an agent
    # and by the desktop webview, and a poisoned document naming ~/.codex/config.toml was getting
    # obeyed. That reasoning does not apply to a person typing a path at their own terminal, and
    # refusing them access to their own /tmp would be the fix behaving worse than the bug.
    #
    # So: grant only when stdin is a TTY. A hook, a script, a CI job or an agent shelling out to
    # this command is NOT interactive and keeps full confinement — in those cases the path may
    # itself have come from a document. Same isatty() test `prune commit` already uses to decide
    # whether a human is present to answer for a destructive act.
    if sys.stdin.isatty():
        with S.explicit_ingest_grant():
            res = S.ingest_file(args.path, doc_id=args.doc_id,
                                profile=getattr(args, "profile", None))
    else:
        res = S.ingest_file(args.path, doc_id=args.doc_id, profile=getattr(args, "profile", None))
    try:                     # e2 round 6: a one-shot import lets its name-book build land before
        from . import namebook as _nb   # the process exits (at most CLI_WAIT_S)
        _nb.settle(S._store(), _nb.CLI_WAIT_S)
    except Exception:  # noqa: BLE001 - the next use builds it
        pass
    if getattr(args, "json", False):
        print(_json.dumps(res, indent=2))
        return 0
    if not res["extracted"]:
        # Exit 0, not an error: "I cannot read this format" is a correct, expected answer, and a
        # non-zero code would make a script treat a perfectly good .pages file as a failure. But
        # say NOT ADDED plainly — an earlier wording said "stored ... but did not extract", which
        # implied the file was being kept for later. It is not, and a user who believed that could
        # delete their only copy.
        import os as _os_local
        print(f"not added: {_os_local.path.basename(args.path)} — {res.get('reason', '')}")
        if res.get("install"):
            print(f"  install the extractor, then re-run: canongraph ingest-file {args.path}")
        return 0
    if res.get("unchanged"):
        # cg29: an unchanged file returns no chunk count — this line used to raise
        # KeyError: 'chunks_indexed' instead of saying so
        print(f"unchanged: {res['doc_id']} is already in this memory with the same content")
        return 0
    print(f"ingested {res['doc_id']} via {res.get('parser')} "
          f"({res.get('chunks_indexed', 0)} chunk(s){', deduped' if res.get('deduped') else ''})")
    if res.get("text_clipped"):
        c = res["text_clipped"]
        print(f"  only the first {c['kept_bytes']:,} of {c['total_bytes']:,} bytes of its text are "
              f"searchable (CG_MAX_FILE_TEXT_BYTES)")
    for w in res.get("extraction_warnings", []):
        print(f"  ⚠ {w.get('unread_assets')} embedded asset(s) were NOT read — "
              f"facts that live only in figures will be missing")
    return 0


def cmd_ingest_transcript(args):
    """Automatic capture (Fable #15): extract the substantive turns from a Claude Code session
    transcript (JSONL) and ingest them as ONE searchable session document via the same path
    ingest_document uses (append document event -> materialize -> project). EXTRACTIVE, not AI
    summarization — the engine has no LLM; this preserves the session itself as memory.

    Idempotent: the doc_id is derived STABLY from the session id, and document re-ingest replaces
    the prior chunk set (a re-run UPDATES the one session document, never duplicates). Fails
    gracefully (clean message, non-zero exit, NOTHING written) on a malformed/empty transcript,
    and refuses under CG_READ_ONLY / the write-lock discipline shared with the other writers.

    Extraction/formatting is delegated to ``transcript.build_session_document`` — the single
    source of truth also used by the `ingest_transcript` MCP tool, so both invocation paths turn a
    transcript into a document identically.

    Fable F1 spool-on-lock: if the backend can't be opened because a running `canongraph serve`
    already holds the embedded graph's single-writer Kùzu lock, this does NOT fail — it SPOOLS the
    session into the profile's capture inbox instead (the lock-holder drains it within about a
    minute) and exits 0. Any OTHER backend-open failure still raises/propagates normally."""
    import os

    from . import inbox
    from . import transcript as T

    # Mirror the MCP CG_READ_ONLY blast-radius control: refuse to write in read-only mode.
    if os.getenv("CG_READ_ONLY") == "1":
        print("read-only mode (CG_READ_ONLY=1): refusing to ingest transcript", file=sys.stderr)
        return 2

    # Extract BEFORE opening any backend, so a malformed/empty transcript fails fast with a clean
    # message and writes nothing (no partial state). Resolving the profile here is a cheap,
    # filesystem-only read (profile.json + topology.yaml path), never a backend/graph open — safe
    # to do up front so the substance gate can honor a profile.json `capture` override (Fable P6).
    from .profile import effective_capture_config
    r = _resolved_from_args(args)
    cap_cfg = effective_capture_config(r.root, env=os.environ)
    try:
        doc_id, text, source, title, session_id, n_turns = T.build_session_document(
            args.path, session_id=args.session_id, source=args.source,
            force=getattr(args, "force", False),
            min_turns=cap_cfg["min_turns"], min_chars=cap_cfg["min_chars"])
    except T.BelowSubstanceFloor as e:
        # Fable P5/F5: NOT a failure -- a clean, ledgered skip. Nothing written, exit 0.
        inbox.append_ledger(r.root, "skip", ok=True, reason="below substance floor",
                            turns=e.turns, chars=e.chars)
        print(f"skipped: below substance floor ({e.turns} turn(s), {e.chars} char(s); "
              f"need >= {e.min_turns} turns and >= {e.min_chars} chars) — nothing written; "
              f"use --force or CAPTURE_FORCE=1 to capture it anyway")
        return 0
    except T.TranscriptError as e:
        print(str(e), file=sys.stderr)
        return 1

    if getattr(args, "dry_run", False):
        nbytes = len(text.encode("utf-8"))
        print(f"dry-run: would ingest {doc_id!r} (source {source!r}) — {n_turns} turn(s), "
              f"{nbytes} bytes; nothing written")
        return 0

    from .chunk import chunk_text
    from .embed import make_embedder
    from .embed_cache import EmbedCache
    from .project import Projector
    from .server import _is_graph_lock_error, _reconcile_embedder
    from .topology import load_topology, schema_fingerprint

    try:
        log, graph, r = _open_backend(args)
    except Exception as e:
        if _is_graph_lock_error(e):
            # Another process (a live `canongraph serve`) holds the embedded graph's single-writer
            # lock — this is normal, not a fault (F1). Spool instead of failing; the lock-holder
            # drains it opportunistically / on its ~60s timer, or the next `canongraph drain` does.
            r2 = _resolved_from_args(args)
            inbox.spool_session(r2.root, doc_id=doc_id, text=text, source=source,
                                session_id=session_id)
            inbox.append_ledger(r2.root, "spool", ok=True, doc_id=doc_id, session=session_id)
            print(f"memory in use by a running server — spooled {doc_id!r} to its inbox; "
                  f"it will be ingested automatically within a minute")
            return 0
        raise
    embedder = make_embedder(_profile_embedder_name(r))
    # Per-profile content-hash embed cache (like redact/server): only new/changed chunks embed.
    cache = None
    if r.data_dir:
        cache_path = os.path.join(r.data_dir, "embed_cache.sqlite")
        cache = EmbedCache(cache_path, embedder.identity_string())
    try:
        topo = load_topology(r.topology_path)
        _reconcile_embedder(r, embedder=embedder)   # fail fast on a dim mismatch BEFORE writing
        actor = configured_actor(r.meta) or "session-capture"
        with log.write_lock():
            log.append_events([{
                "kind": "document", "source": source, "actor": actor,
                "confidence": T.SESSION_DOC_CONFIDENCE,
                "schema_version": schema_fingerprint(topo),
                "payload": {"doc_id": doc_id, "text": text, "source": source, "links": []}}])
            log.apply_incremental(floor=_cli_demote_floor(r))
            Projector(log, graph, topo, embedder=embedder, embed_cache=cache).project()
    finally:
        if cache is not None:
            cache.close()
        log.close()
        graph.close()

    inbox.append_ledger(r.root, "ingest", ok=True, doc_id=doc_id, session=session_id)
    print(f"captured session {session_id!r} as {doc_id!r} "
          f"({n_turns} turn(s), {len(chunk_text(text))} chunk(s) indexed, source {source!r})")
    return 0


def cmd_spool_transcript(args):
    """Fable F1/P1: ALWAYS spool a Claude Code session transcript into the profile's capture
    inbox — this NEVER opens the backend and NEVER loads an embedder, so it is near-instant and
    can never collide with a running server's Kùzu lock. This is what the capture hooks
    (capture-session.sh / capture-stop.sh) call now; `ingest-transcript` remains for a direct,
    immediate write (and itself now spools instead of failing when the lock is held elsewhere).

    Extraction is delegated to the same `transcript.build_session_document` ingest-transcript
    uses, so a spooled item and a directly-ingested one turn a transcript into a document
    identically. Fails cleanly (non-zero exit, nothing spooled) on a malformed/empty transcript."""
    import os

    from . import inbox
    from . import transcript as T
    from .profile import effective_capture_config

    # Resolving the profile is a cheap, filesystem-only read (profile.json) — no backend/embedder
    # open, so this stays near-instant — done up front so the substance gate can honor a
    # profile.json `capture` override (Fable P6).
    r = _resolved_from_args(args)
    cap_cfg = effective_capture_config(r.root, env=os.environ)
    try:
        doc_id, text, source, title, session_id, n_turns = T.build_session_document(
            args.path, session_id=args.session_id, source=args.source,
            force=getattr(args, "force", False),
            min_turns=cap_cfg["min_turns"], min_chars=cap_cfg["min_chars"])
    except T.BelowSubstanceFloor as e:
        # Fable P5/F5: gate BEFORE writing to the inbox at all -- a trivial session is never
        # spooled. Not a failure: a clean, ledgered skip, exit 0.
        inbox.append_ledger(r.root, "skip", ok=True, reason="below substance floor",
                            turns=e.turns, chars=e.chars)
        print(f"skipped: below substance floor ({e.turns} turn(s), {e.chars} char(s); "
              f"need >= {e.min_turns} turns and >= {e.min_chars} chars) — nothing spooled; "
              f"use --force or CAPTURE_FORCE=1 to spool it anyway")
        return 0
    except T.TranscriptError as e:
        print(str(e), file=sys.stderr)
        return 1

    if getattr(args, "dry_run", False):
        nbytes = len(text.encode("utf-8"))
        print(f"dry-run: would spool {doc_id!r} (source {source!r}) — {n_turns} turn(s), "
              f"{nbytes} bytes; nothing written")
        return 0

    inbox.spool_session(r.root, doc_id=doc_id, text=text, source=source, session_id=session_id)
    inbox.append_ledger(r.root, "spool", ok=True, doc_id=doc_id, session=session_id)
    print(f"spooled {doc_id!r} ({n_turns} turn(s)) to the capture inbox — a running server will "
          f"ingest it within about a minute, or run `canongraph drain` now")
    return 0


def _drain_via_fresh_backend(r) -> dict:
    """Open a THROWAWAY (log, graph) backend for the resolved profile `r`, drain its pending
    capture inbox through the real document-ingest write path, then close. Used by `canongraph
    drain` (the no-server case) and by `doctor`'s capture section. Deliberately independent of
    server.py's cached singletons/globals (mirrors the CLI's own redact/rebuild/ingest-transcript
    pattern of building a private backend) so it never mutates process-wide server state."""
    import os
    from . import inbox
    from . import transcript as T
    from .backends.factory import make_backend
    from .embed import make_embedder
    from .embed_cache import EmbedCache
    from .project import Projector
    from .server import _reconcile_embedder
    from .topology import load_topology, schema_fingerprint

    topo = load_topology(r.topology_path)
    log, graph = make_backend(topo, backend=r.backend, data_dir=r.data_dir,
                              topology_path=r.topology_path)
    topo = getattr(graph, "t", None) or topo
    embedder = make_embedder(_profile_embedder_name(r))
    cache = None
    try:
        if r.data_dir:
            cache = EmbedCache(os.path.join(r.data_dir, "embed_cache.sqlite"),
                               embedder.identity_string())
        _reconcile_embedder(r, embedder=embedder)   # fail fast on a dim mismatch BEFORE writing
        projector = Projector(log, graph, topo, embedder=embedder, embed_cache=cache)
        actor = configured_actor(r.meta) or "session-capture"

        def _ingest_one(doc_id, text, source=None, defer_projection=False):
            # Every item that ever reaches the capture inbox is, by construction, a
            # session-transcript capture (only spool_session writes here) -- so every document
            # drained through this path is honestly stamped at the same confidence
            # (SESSION_DOC_CONFIDENCE) an explicit `ingest_document` call never gets (Fable P5/F5).
            with log.write_lock():
                log.append_events([{
                    "kind": "document", "source": source, "actor": actor,
                    "confidence": T.SESSION_DOC_CONFIDENCE,
                    "schema_version": schema_fingerprint(topo),
                    "payload": {"doc_id": doc_id, "text": text, "source": source, "links": []}}])
                log.apply_incremental(floor=_cli_demote_floor(r))
                if not defer_projection:
                    projector.project()

        def _ledger(step, ok=True, **fields):
            inbox.append_ledger(r.root, step, ok=ok, **fields)

        def _project_locked():
            # The aggregate batched projection must hold the write lock across it, same as every
            # other project() call site (project.py requires the caller hold write_lock over the
            # whole append->materialize->project->mark span). Single-process here, but wrapped for
            # consistency with the server path (P5 review).
            with log.write_lock():
                projector.project()

        # Batched drain (Fable P5): ONE `project()` for the whole batch instead of one per
        # document -- the embedded backend's chunk/vector index rebuild is the O(N) cost per doc
        # (measured O(N^2) cumulative over a drain of N); deferring it to a single call after the
        # loop converts that into one reindex per drain. `project_fn` is None-checked inside
        # inbox.drain -- passing it opts INTO the batched (defer_projection=True per item) path.
        return inbox.drain(r.root, ingest_document_fn=_ingest_one, ledger_fn=_ledger,
                           project_fn=_project_locked)
    finally:
        if cache is not None:
            cache.close()
        log.close()
        graph.close()


def cmd_drain(args):
    """Fable F1/P1: drain the capture inbox now — the NO-SERVER case. A running `canongraph
    serve` already drains opportunistically (at startup, at the top of `ingest`/`ingest_document`,
    and on a ~60s background timer); this command is for when nothing is running to do that for
    you (or to force it right now). Opens the backend directly, like `redact`/`rebuild`."""
    import os
    if os.getenv("CG_READ_ONLY") == "1":
        print("read-only mode (CG_READ_ONLY=1): refusing to drain the capture inbox",
              file=sys.stderr)
        return 2
    from . import inbox
    r = _resolved_from_args(args)
    if not r.root:
        print("no on-disk profile root to drain (ad-hoc/env profile) — nothing to do")
        return 0
    if not inbox.pending(r.root):
        print("capture inbox is empty — nothing to drain")
        return 0
    try:
        result = _drain_via_fresh_backend(r)
    except Exception as e:
        from .server import _is_graph_lock_error
        if _is_graph_lock_error(e):
            # A running server holds the lock — it drains the inbox itself (at startup, on every
            # ingest, and on a ~60s timer), so this isn't a fault. Report it cleanly, not a traceback.
            print("this profile is in use by a running server — it drains the capture inbox "
                  "automatically (on ingest and on a ~60s timer). Stop the server and re-run to "
                  "force a drain now.")
            return 0
        raise
    print(f"drained {result['drained']} item(s); {result['failed']} failed; "
          f"{result['remaining']} remaining")
    return 0 if result["failed"] == 0 else 1


def _entity_matches(ent, target):
    """True if `target` (user text) identifies this entity: matched (case-insensitively)
    against the `name` property, the natural_key, or the entity_id."""
    t = target.lower()
    props = ent.get("properties") or {}
    candidates = [str(props.get("name") or ""), str(ent.get("natural_key") or ""),
                  str(ent.get("entity_id") or "")]
    return any(c.lower() == t for c in candidates if c)


def cmd_show(args):
    log, _ = _open_log_read(args)
    try:
        ents = log.current_entities()
        match = next((e for e in ents if _entity_matches(e, args.entity)), None)
        if match is None:
            print(f"entity {args.entity!r} not found", file=sys.stderr)
            return 1

        eid = match.get("entity_id")
        by_id = {e.get("entity_id"): _entity_name(e) for e in ents}
        print(f"{match.get('entity_type')}: {_entity_name(match)}")
        print("properties:")
        for k, v in sorted((match.get("properties") or {}).items()):
            print(f"  {k}: {v}")

        rels = [r for r in log.current_relationships()
                if r.get("from_entity_id") == eid or r.get("to_entity_id") == eid]
        print("relationships:")
        if not rels:
            print("  (none)")
        for r in rels:
            if r.get("from_entity_id") == eid:
                other = by_id.get(r.get("to_entity_id"), r.get("to_entity_id"))
                print(f"  {r.get('rel_key')} -> {other}")
            else:
                other = by_id.get(r.get("from_entity_id"), r.get("from_entity_id"))
                print(f"  {other} -> {r.get('rel_key')}")

        # Documents whose links reference this entity (by entity_key against name/natural_key).
        names = {str((match.get('properties') or {}).get('name') or '').lower(),
                 str(match.get('natural_key') or '').lower()}
        docs = []
        for d in log.current_documents():
            for link in d.get("links") or []:
                if str(link.get("entity_key") or "").lower() in names:
                    docs.append(d)
                    break
        print("documents:")
        if not docs:
            print("  (none)")
        for d in docs:
            print(f"  {d['doc_id']}\t{d.get('source') or ''}")

        # Provenance ("why do you believe this?", Plan B2 / spec §4): one line per contributing
        # event — source_doc_id-or-source · actor · confidence · ts — from entity_provenance,
        # keyed on the entity's resolution-derived natural_key. Legacy facts (no actor/source
        # recorded) print "(none recorded)".
        print("Provenance:")
        prov = log.entity_provenance(match.get("entity_type"), match.get("natural_key"))
        informative = [p for p in prov
                       if p.get("actor") or p.get("source") or p.get("source_doc_id")]
        if not informative:
            print("  (none recorded)")
        for p in informative:
            who = p.get("source_doc_id") or p.get("source") or "(unknown)"
            actor = p.get("actor") or "?"
            conf = p.get("confidence")
            conf = f"conf={conf}" if conf is not None else "conf=?"
            print(f"  {who} · {actor} · {conf} · {p.get('ts')}")
        return 0
    finally:
        log.close()


def cmd_redact(args):
    """Permanently forget a document: physically remove its text, chunks, and vectors from the
    log (source of truth) and every projection, leaving only a contentless audit marker. Runs
    under the log write-lock and then ALWAYS rebuilds the projection (dropping the doc's chunks +
    vector entries), mirroring the server's `_redact_document` orchestration. actor='user'.

    The unconditional rebuild is self-healing: a prior redact that deleted the log events but
    crashed before its graph rebuild leaves the chunks searchable, and a retry sees removed=0. Rebuilding regardless guarantees the redacted chunks are gone.

    The embedder-reconcile guard runs BEFORE any delete: if the ambient embedder differs (by dim)
    from the profile's recorded embedder, the post-delete rebuild would re-embed at a mismatched
    dim and crash AFTER the log delete already committed. Failing fast here deletes nothing.

    Vault Task 6: also deletes the stored FILE the document was extracted from, through the same
    `_collect_asset_garbage` the server uses (one implementation — a privacy primitive that behaved
    differently from the terminal than from the assistant would be the worst kind of surprise).
    Ordered last, after the log purge, for the crash-seam reason documented there."""
    import os
    from .chunk import chunk_text
    from .embed import make_embedder
    from .embed_cache import EmbedCache
    from .project import Projector
    from .server import (_asset_victims, _collect_asset_garbage, _reconcile_embedder,
                         _scrub_graph)
    from .topology import load_topology
    from .vault.assets import AssetStore

    log, graph, r = _open_backend(args)
    embedder = make_embedder(_profile_embedder_name(r))
    # Open the profile's embed cache (if the profile has a local data_dir) so we can purge the
    # doc's embedding vectors — otherwise the rebuild drops the Chunk vectors but the cache keeps
    # them (vector-inversion risk). No-op safely when there's no data_dir/cache.
    cache = None
    if r.data_dir:
        cache_path = os.path.join(r.data_dir, "embed_cache.sqlite")
        if os.path.exists(cache_path):
            cache = EmbedCache(cache_path, embedder.identity_string())
    try:
        topo = load_topology(r.topology_path)
        # Fail fast on an embedder mismatch BEFORE deleting anything from the log.
        _reconcile_embedder(r, embedder=embedder)
        with log.write_lock():
            # Read the asset ids off the version rows BEFORE the purge removes them — afterwards
            # nothing in the log names those bytes.
            victims = _asset_victims(log, [args.doc_id])
            if cache is not None:
                doc = next((d for d in log.current_documents()
                            if d.get("doc_id") == args.doc_id), None)
                if doc and doc.get("text"):
                    # `effective_chunks`, NOT chunk_text(doc["text"]) — the FOURTH site of the
                    # same bug (the projector and both server purge paths were fixed in d2f6339,
                    # and this one was missed because it lives in the CLI). The cache is keyed by
                    # sha256 of the chunk strings the PROJECTOR embedded, and for a structured
                    # document (anything through ingest_file) those are the persisted
                    # document_chunks rows, which chunk_text on the flattened text does not
                    # reproduce. Purging the wrong strings purges nothing and reports success —
                    # so `canongraph redact` was leaving every structured document's vectors on
                    # disk, which is a vector-inversion risk on the exact command whose entire
                    # promise is that the content is gone.
                    from .vault.documents import embedded_chunks_all_versions
                    cache.purge(embedded_chunks_all_versions(log, args.doc_id, doc["text"]))
            removed = log.redact_document(args.doc_id, actor=configured_actor(r.meta) or "user")
            Projector(log, graph, topo, embedder=embedder).rebuild_from_log(floor=_cli_demote_floor(r))
            if hasattr(log, "secure_scrub"):
                log.secure_scrub()
            if cache is not None and hasattr(cache, "secure_scrub"):
                cache.secure_scrub()
            _scrub_graph(graph)     # the chunk VECTOR store — the third embedded SQLite file
            # cg169b: saved views, mirror file, call summary; a running engine drops its copies
            from . import forgetting as _forgetting
            _forgetting.forget_from_another_process(r.data_dir, [args.doc_id], store=log)
            gc = _collect_asset_garbage(
                log, AssetStore(r.data_dir) if r.data_dir else None, victims)
    finally:
        if cache is not None:
            cache.close()
        log.close()
        graph.close()

    if removed:
        print(f"removed {removed} event(s) for {args.doc_id}")
    else:
        print(f"no document {args.doc_id!r} found; nothing removed (projection rebuilt)")
    if gc["deleted"]:
        print(f"deleted {gc['deleted']} stored file(s) from the vault")
    for e in gc["errors"]:
        # Loudly, on stderr: bytes the user asked us to forget may still be on disk.
        print(f"WARNING: could not delete asset {e['asset_id']!r}: {e['error']}", file=sys.stderr)
    return 0


def _composite_key_arg(raw):
    """A retract key CLI arg. A COMPOSITE-identity entity (a type whose resolution_keys name several
    properties, e.g. metric [company, name, period]) can't be keyed by a bare string — the store
    needs the identifying properties as a DICT (exactly what the `retract` MCP tool already accepts).
    So if the CLI arg is a JSON object, parse it to a dict; otherwise pass the plain string through
    unchanged (single-key types keep working as before). This is the CLI path to delete a
    composite-key entity, e.g.:
        canongraph retract entity metric '{"company":"Aegis","name":"revenue","period":"2024"}'"""
    import json
    if isinstance(raw, str):
        s = raw.strip()
        if s.startswith("{"):
            try:
                parsed = json.loads(s)
            except json.JSONDecodeError:
                return raw    # not valid JSON — treat as a literal string key, let the store report
            if isinstance(parsed, dict):
                return parsed
    return raw


def cmd_retract(args):
    """Permanently forget a structured FACT: physically remove an entity (cascading its
    relationships) or a single relationship from the log (source of truth), then ALWAYS rebuild the
    projection from the compacted log — mirroring the server's `_retract_*` orchestration. actor=
    'user'. The unconditional rebuild is self-healing (a prior retract that deleted the log events
    but crashed before its graph rebuild leaves orphan nodes/edges; rebuilding regardless removes
    them). The embedder-reconcile guard runs BEFORE any delete so a dim mismatch fails fast."""
    from .embed import make_embedder
    from .project import Projector
    from .server import _reconcile_embedder
    from .topology import load_topology

    if not getattr(args, "retract_target", None):
        print("retract requires a target: `retract entity <TYPE> <KEY>` or "
              "`retract relationship <REL_KEY> <FROM_KEY> <TO_KEY>`", file=sys.stderr)
        return 2

    log, graph, r = _open_backend(args)
    try:
        topo = load_topology(r.topology_path)
        embedder = make_embedder(_profile_embedder_name(r))
        _reconcile_embedder(r, embedder=embedder)   # fail fast BEFORE deleting anything
        try:
            marker_actor = configured_actor(r.meta) or "user"
            with log.write_lock():
                if args.retract_target == "entity":
                    key = _composite_key_arg(args.key)
                    removed = log.retract_entity(args.entity_type, key, actor=marker_actor)
                    what = f"entity {args.entity_type}:{args.key!r}"
                else:
                    frm, to = _composite_key_arg(args.from_key), _composite_key_arg(args.to_key)
                    removed = log.retract_relationship(
                        args.rel_key, frm, to, actor=marker_actor)
                    what = f"relationship {args.from_key!r} —{args.rel_key}→ {args.to_key!r}"
                Projector(log, graph, topo, embedder=embedder).rebuild_from_log(floor=_cli_demote_floor(r))
                if hasattr(log, "secure_scrub"):
                    log.secure_scrub()
        except ValueError as e:
            # A refused retraction (merge winner / alias target) or a malformed key — the log was
            # NOT modified. Report to stderr and exit non-zero without a partial change.
            print(str(e), file=sys.stderr)
            return 1
    finally:
        log.close()
        graph.close()

    if removed:
        print(f"removed {removed} event(s) for {what}")
    else:
        print(f"no matching {what} found; nothing removed (projection rebuilt)")
    return 0


def cmd_rebuild_graph(args):
    """"Rebuild graph" from the terminal (canongraph/regraph.py): re-run extraction over every
    current document of the resolved memory, IN THIS PROCESS (inline — a one-shot command exits
    before a background worker would finish), then reconcile. The same `server.rebuild_graph` the
    app's Settings button calls; everything it changes is an event, undoable from the activity
    feed."""
    import json as _json
    import os
    if os.getenv("CG_READ_ONLY") == "1":
        print("read-only mode (CG_READ_ONLY=1): refusing to rebuild the graph", file=sys.stderr)
        return 2
    if os.getenv("CANONGRAPH_LOCK_MEMORIES") == "1":
        print("CANONGRAPH_LOCK_MEMORIES=1: refusing to rebuild the graph", file=sys.stderr)
        return 2
    os.environ.setdefault("CG_SPOTTER", "on")
    os.environ["CG_EXTRACTION_MODE"] = "inline"
    import canongraph.server as S
    with S._bind_profile(getattr(args, "profile", None)):
        res = S.rebuild_graph()
    if getattr(args, "json", False):
        print(_json.dumps(res, indent=2, default=str))
        return 0 if not res.get("error") else 1
    if res.get("error"):
        print(res["error"], file=sys.stderr)
        return 1
    rep = res.get("report") or {}
    print(f"re-read {res['documents']} document(s); set aside "
          f"{rep.get('set_aside_entities', 0)} node(s) and "
          f"{rep.get('set_aside_relationships', 0)} edge(s) the current extraction no longer "
          f"finds (undo from the activity feed)")
    return 0


def cmd_table_links(args):
    """Graph 2.0 L1: canongraph/tabular/backfill.py, by hand (the desktop engine queues it
    itself). Runs IN THIS PROCESS (inline)."""
    import json as _json
    import os
    mutating = not (args.dry_run or args.list)
    if mutating and os.getenv("CG_READ_ONLY") == "1":
        print("read-only mode (CG_READ_ONLY=1): refusing to write", file=sys.stderr)
        return 2
    os.environ["CG_EXTRACTION_MODE"] = "inline"
    import canongraph.server as S
    from .tabular import backfill
    with S._bind_profile(getattr(args, "profile", None)):
        if args.list:
            res = {"runs": backfill.runs(S)}
        elif args.dry_run:
            res = backfill.preview(S, force=args.force, detail=True)
        elif args.undo is not None:
            res = backfill.undo(S, args.undo or None)
        else:
            res = backfill.run(S, use_model=not args.no_model, limit=args.limit, force=args.force,
                               progress=None if args.json else (lambda x: print(
                                   f"  {x.get('state')}: {x.get('done', 0)}/{x.get('documents', 0)}",
                                   flush=True)))
    print(_json.dumps(res, indent=2, default=str) if args.json else _json.dumps(res, default=str))
    return 1 if res.get("errors") else 0


def cmd_redate(args):
    """cg53: canongraph/docdates/redate.py, by hand. Runs IN THIS PROCESS (inline)."""
    import json as _json
    import os
    mutating = not (args.dry_run or args.list)
    if mutating and os.getenv("CG_READ_ONLY") == "1":
        print("read-only mode (CG_READ_ONLY=1): refusing to write", file=sys.stderr)
        return 2
    os.environ["CG_EXTRACTION_MODE"] = "inline"
    import canongraph.server as S
    from .docdates import redate
    with S._bind_profile(getattr(args, "profile", None)):
        if args.list:
            res = {"runs": redate.runs(S)}
        elif args.undo is not None:
            res = redate.undo(S, args.undo or None)
        else:
            res = redate.run(S, dry_run=args.dry_run)
    print(_json.dumps(res, indent=2, default=str) if args.json else _json.dumps(res, default=str))
    return 0


def cmd_prose_links(args):
    """cg119: canongraph/autonomy/legacy_prose.py, by hand. Runs IN THIS PROCESS (inline)."""
    import json as _json
    import os
    if not args.dry_run and os.getenv("CG_READ_ONLY") == "1":
        print("read-only mode (CG_READ_ONLY=1): refusing to write", file=sys.stderr)
        return 2
    os.environ["CG_EXTRACTION_MODE"] = "inline"
    import canongraph.server as S
    from .autonomy import legacy_prose
    with S._bind_profile(getattr(args, "profile", None)):
        res = legacy_prose.run(S, dry_run=args.dry_run)
    print(_json.dumps(res, indent=2, default=str) if args.json else _json.dumps(res, default=str))
    return 0


def cmd_events(args):
    """Graph 2.0 P1: canongraph/prose_events.py, by hand. Runs IN THIS PROCESS (inline)."""
    import json as _json
    import os
    if not args.status and os.getenv("CG_READ_ONLY") == "1":
        print("read-only mode (CG_READ_ONLY=1): refusing to write", file=sys.stderr)
        return 2
    os.environ["CG_EXTRACTION_MODE"] = "inline"
    import canongraph.server as S
    from . import prose_events as PE
    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
    with S._bind_profile(getattr(args, "profile", None)):
        if getattr(args, "confirm_alias", None):
            alias, _, full = args.confirm_alias.partition("=")
            res = {"confirmed_aliases": PE.confirm_alias(S, alias, full.strip() or None),
                   "write": PE.refold(S)}
        elif args.status:
            res = {"schema": PE.schema_name(S), "pending_documents": PE.pending(S, kinds),
                   "allowed": PE.allowed(S)[0]}
        else:
            res = PE.run(S, max_items=args.items, max_minutes=args.minutes, max_usd=args.usd,
                         kinds=kinds, dry_run=args.dry_run)
    print(_json.dumps(res, indent=2, default=str) if args.json else _json.dumps(res, default=str))
    return 0 if res.get("ran", True) is not False or args.status else 1


def cmd_graph2(args):
    """Graph 2.0 E2: canongraph/graph2.py, by hand. Runs IN THIS PROCESS (inline)."""
    import json as _json
    import os
    mutating = not args.dry_run
    if mutating and os.getenv("CG_READ_ONLY") == "1":
        print("read-only mode (CG_READ_ONLY=1): refusing to write", file=sys.stderr)
        return 2
    os.environ["CG_EXTRACTION_MODE"] = "inline"
    import canongraph.server as S
    from . import graph2
    from .authz import MemoryAdminDenied
    with S._bind_profile(getattr(args, "profile", None)):
        try:
            if args.dry_run:
                res = graph2.preview(S)
            elif args.undo:
                res = graph2.undo(S)
            else:
                res = graph2.run(S, do_backup=not args.no_backup,
                                 backfill="none" if args.no_backfill else "inline",
                                 use_model=not args.no_model, force=args.force,
                                 progress=None if args.json else (lambda x: print(
                                     f"  {x.get('state')}", flush=True)))
        except MemoryAdminDenied as e:
            print(str(e), file=sys.stderr)
            return 2
    print(_json.dumps(res, indent=2, default=str) if args.json else _json.dumps(res, default=str))
    return 1 if res.get("state") == "failed" else 0


def cmd_compact_tables(args):
    """cg33: canongraph/tabular/compact.py, by hand (the desktop engine queues it itself)."""
    import json
    from .tabular import compact
    log, graph, r = _open_backend(args)
    try:
        rep = compact.run(log, progress=None if args.json else
                          (lambda x: print(f"  {x.get('state')}: {x.get('done', 0)}/"
                                           f"{x.get('tables', 0)} tables", flush=True)),
                          vacuum=not args.no_vacuum)
    finally:
        log.close()
        graph.close()
    if args.json:
        print(json.dumps(rep, default=str))
    else:
        print(f"{rep.get('state')}: {rep.get('converted', 0)} tables converted; "
              f"{rep.get('bytes_before', 0) / 1e9:.2f} GB -> {rep.get('bytes_after', 0) / 1e9:.2f} GB")
    return 0


def cmd_rebuild(args):
    """Operator recovery: re-project the resolved profile's graph from the event log (source of
    truth). Runs `Projector.rebuild_from_log()` under the write-lock — wipe the projection then
    re-derive it, on the embedded backend across BOTH halves (the Kùzu graph including its `Chunk`
    nodes and `MENTIONS_*` edges, and the sqlite-vec chunk vector store beside it) — healing ANY
    log/graph divergence (e.g. a partial redaction, a crashed projection). The log is never
    modified.

    "ANY divergence" is load-bearing, and it is why a rebuild does NOT reuse the incremental
    projection's chunk diff: that diff reads chunk CONTENT out of Kùzu and can only see whether an
    id EXISTS in the vector store, so a chunk that is present in both but STALE in sqlite-vec (a
    crash between the two writes) is invisible to it and would survive the very command run to get
    rid of it. `KuzuGraphStore.rebuild` therefore re-derives every chunk in both stores. That is
    O(corpus) — which is what this command is for; incremental projection is unaffected.

    Reconciles the embedder BEFORE rebuilding so a dim mismatch fails fast with the friendly
    'run canongraph embeddings migrate' hint instead of a raw dim error deep in projection."""
    from .embed import make_embedder
    from .project import Projector
    from .server import _reconcile_embedder
    from .topology import load_topology

    log, graph, r = _open_backend(args)
    try:
        topo = load_topology(r.topology_path)
        embedder = make_embedder(_profile_embedder_name(r))
        _reconcile_embedder(r, embedder=embedder)
        with log.write_lock():
            Projector(log, graph, topo, embedder=embedder).rebuild_from_log(floor=_cli_demote_floor(r))
    finally:
        log.close()
        graph.close()

    print(f"rebuilt projection for profile {r.name!r} from the event log")
    return 0


def _resolve_entity_type(topo, requested):
    """The entity type an alias/merge targets: the explicit --type if given (validated against
    the topology), else the sole declared type when there's exactly one, else an error asking
    for --type. Keeps the CLI generic (no hardcoded domain type)."""
    declared = {e.key for e in topo.entities}
    if requested:
        if requested not in declared:
            raise ProfileError(
                f"unknown entity type {requested!r}; declared: {sorted(declared)}")
        return requested
    if len(topo.entities) == 1:
        return topo.entities[0].key
    raise ProfileError(
        f"the topology declares multiple entity types {sorted(declared)}; specify --type")


def _company_count(log, etype):
    return sum(1 for e in log.current_entities() if e.get("entity_type") == etype)


def cmd_merge(args):
    """Fold a duplicate entity (loser) into a canonical one (winner): emit a `merge` event under
    the write-lock, then rebuild the graph from the log (source of truth). The loser is removed
    and its relationships + linked documents rewire to the winner. Reports what changed."""
    from .embed import make_embedder
    from .project import Projector
    from .server import _reconcile_embedder
    from .topology import load_topology

    log, graph, r = _open_backend(args)
    try:
        topo = load_topology(r.topology_path)
        etype = _resolve_entity_type(topo, args.type)
        embedder = make_embedder(_profile_embedder_name(r))
        _reconcile_embedder(r, embedder=embedder)
        m_actor = configured_actor(r.meta) or "user"
        with log.write_lock():
            before_e, before_r = _company_count(log, etype), len(log.current_relationships())
            log.append_events([{"kind": "merge", "actor": m_actor, "payload": {
                "entity_type": etype, "loser_key": args.loser, "winner_key": args.winner,
                "actor": m_actor}}])
            Projector(log, graph, topo, embedder=embedder).rebuild_from_log(floor=_cli_demote_floor(r))
            after_e, after_r = _company_count(log, etype), len(log.current_relationships())
    finally:
        log.close()
        graph.close()

    print(f"merged {args.loser!r} into {args.winner!r} ({etype})")
    print(f"  {etype} entities: {before_e} -> {after_e}   "
          f"relationships: {before_r} -> {after_r}")
    return 0


def cmd_alias(args):
    """Map an alternate key (that does NOT already have its own entity) to an existing canonical
    entity: emit an `alias` event under the write-lock, then rebuild the graph from the log so
    future ingest/resolve under the alias key lands on the canonical entity (and any documents
    linked by the alias key repoint to it).

    REFUSES (stderr + non-zero exit, no event emitted) when the alias key already owns its OWN
    materialized entity — that would leave the entity a live orphan while new ingests redirect to
    the canonical. To unify two EXISTING entities, use `canongraph merge` instead."""
    from .embed import make_embedder
    from .project import Projector
    from .server import _reconcile_embedder
    from .topology import load_topology

    log, graph, r = _open_backend(args)
    try:
        topo = load_topology(r.topology_path)
        etype = _resolve_entity_type(topo, args.type)
        # Guard (read/write divergence): refuse aliasing a key that already owns its own entity;
        # find_endpoint_id would keep returning that orphan while replay redirects new ingests to
        # the canonical. Merge is the tool for combining two existing entities.
        if log.owns_own_entity(etype, args.alias):
            print(f"{args.alias!r} already exists as its own entity ({etype}) — use "
                  f"`canongraph merge {args.canonical} {args.alias} --type {etype}` to combine "
                  f"them instead.", file=sys.stderr)
            return 1
        embedder = make_embedder(_profile_embedder_name(r))
        _reconcile_embedder(r, embedder=embedder)
        a_actor = configured_actor(r.meta) or "user"
        with log.write_lock():
            log.append_events([{"kind": "alias", "actor": a_actor, "payload": {
                "entity_type": etype, "alias_key": args.alias, "canonical_key": args.canonical,
                "actor": a_actor}}])
            Projector(log, graph, topo, embedder=embedder).rebuild_from_log(floor=_cli_demote_floor(r))
    finally:
        log.close()
        graph.close()

    print(f"aliased {args.alias!r} -> {args.canonical!r} ({etype})")
    return 0


def _prune_policy_env(args):
    """Env overlay from prune flags (flags > CG_PRUNE_* env > profile.json > topology policy)."""
    import os
    env = dict(os.environ)
    if getattr(args, "older_than", None) is not None:
        env["CG_PRUNE_TTL_DAYS"] = str(args.older_than)
    if getattr(args, "min_confidence", None) is not None:
        env["CG_PRUNE_MIN_CONFIDENCE"] = str(args.min_confidence)
    if getattr(args, "limit", None) is not None:
        env["CG_MAX_PRUNE_BATCH"] = str(args.limit)
    return env


def _prune_select(log, r, args):
    from .topology import load_topology
    from . import prune as _prune
    topo = load_topology(r.topology_path)
    policy = _prune.PrunePolicy.resolve(topo, profile_meta=r.meta, env=_prune_policy_env(args))
    plan = _prune.select_candidates(log, topo, policy)
    cands = plan.candidates
    if getattr(args, "type", None):
        cands = [c for c in cands if c.entity_type == args.type]
    return plan, cands


def _pt_label(target):
    t = target or {}
    return t.get("doc_id") or f"{t.get('entity_type')}:{t.get('natural_key')}"


def cmd_shaky(args):
    """The facts your memory is least sure of, worst first — the read half of the trust up-pole.

    Read-only over the LOG STORE (like prune status/audit — never opens the graph, so it coexists
    with a live server holding the single-writer lock)."""
    import json as _json
    import os

    from .topology import load_topology
    from . import prune as _prune

    log, r = _open_log_read(args)
    try:
        topo = load_topology(r.topology_path)
        policy = _prune.PrunePolicy.resolve(topo, profile_meta=r.meta, env=os.environ)
        rows = _prune.shaky_facts(log, topo, policy, limit=args.limit)
        if getattr(args, "json", False):
            print(_json.dumps({"count": len(rows), "facts": rows}, indent=2))
            return 0
        if not rows:
            print(f"nothing shaky in profile {r.name!r} — no demoted or at-risk facts.")
            return 0
        print(f"shakiest facts (profile {r.name!r}) — worst first:")
        for row in rows:
            flap = f"  flapped {row['flap_count']}x" if row["flap_count"] else ""
            print(f"  [{row['status']}] {row['target']}{flap}")
            for reason in row["reasons"]:
                print(f"      - {reason}")
        print("\nvouch for one:  canongraph confirm '<target>'")
        print("or forget it:   canongraph retract ... / canongraph redact <doc>")
        return 0
    finally:
        log.close()


def cmd_confirm(args):
    """Vouch for a fact (or withdraw a previous vouch with --undo).

    Appends a contentless `verification` marker and, when the fact is currently demoted, the
    `promotion` that restores it — through the SAME log-store-only write path `prune undo` uses
    (no graph reprojection is needed for either marker)."""
    import json as _json
    import os
    from datetime import datetime, timezone

    from .topology import load_topology
    from . import prune as _prune

    if os.getenv("CG_READ_ONLY") == "1":
        print("refusing: CG_READ_ONLY=1 — confirming is a write", file=sys.stderr)
        return 3
    log, r = _open_log_read(args)
    try:
        target = _prune.parse_target(args.target, log)
        if target is None:
            print(f"unrecognized target {args.target!r}; expected '<entity_type>:<key>', "
                  "'document:<doc_id>', or "
                  "'relationship:<rel_key>:<from_type>:<from_key>:<to_type>:<to_key>'.",
                  file=sys.stderr)
            return 2
        if not _prune.target_exists(log, target):
            print(f"no such fact in profile {r.name!r}: {args.target!r}", file=sys.stderr)
            return 2
        actor = configured_actor(r.meta) or "user"
        verified = not args.undo
        events = _prune.build_verification_events(
            [target], actor=actor, verified=verified, note=args.note)
        promos = []
        with log.write_lock():
            log.append_events(events)
            log.apply_incremental()
            if verified:
                topo = load_topology(r.topology_path)
                promos = _prune.auto_promotions(
                    log, events, floor=_prune._demote_floor(), topology=topo,
                    profile_meta=r.meta, now=datetime.now(timezone.utc))
                if promos:
                    log.append_events(promos)
                    log.apply_incremental()
        spec = _prune.target_spec(target)
        if getattr(args, "json", False):
            print(_json.dumps({"confirmed": 0 if args.undo else 1,
                               "withdrawn": 1 if args.undo else 0,
                               "target": spec, "promoted": len(promos),
                               "actor": actor, "note": args.note}, indent=2))
            return 0
        if args.undo:
            print(f"withdrew confirmation of {spec} — it returns to normal pruning judgment.")
        else:
            print(f"confirmed {spec} — automated pruning will no longer demote it.")
            if promos:
                print("promoted back into trusted recall.")
        return 0
    finally:
        log.close()


def cmd_prune(args):
    """Automated pruning (Fable #20): preview / apply (demote) / undo / status / audit. Demote and
    undo are reversible writes (nothing deleted); they refuse under CG_READ_ONLY. Preview/status/
    audit are read-only."""
    import os
    action = getattr(args, "prune_action", None) or "preview"
    if action == "preview":
        return _prune_preview(args)
    if action == "status":
        return _prune_status(args)
    if action == "audit":
        return _prune_audit(args)
    if action in ("apply", "undo", "commit", "restore"):
        if os.getenv("CG_READ_ONLY") == "1":
            print("refusing: CG_READ_ONLY=1 — pruning writes are disabled", file=sys.stderr)
            return 3
        if action == "apply":
            return _prune_apply(args)
        if action == "undo":
            return _prune_undo(args)
        if action == "commit":
            return _prune_commit_cmd(args)
        return _prune_restore_cmd(args)
    print(f"unknown prune action {action!r}; "
          f"supported: preview/apply/undo/status/audit/commit/restore", file=sys.stderr)
    return 2


def _prune_preview(args):
    import json as _json
    log, r = _open_log_read(args)
    try:
        plan, cands = _prune_select(log, r, args)
        if getattr(args, "json", False):
            d = plan.to_dict()
            d["candidates"] = [c.to_dict() for c in cands]
            d["candidate_count"] = len(cands)
            print(_json.dumps(d, indent=2))
            return 0
        print(f"pruning preview (profile {r.name!r}) — read-only, nothing was changed")
        print(f"scanned {plan.entities_scanned} entities, {plan.documents_scanned} documents")
        if not cands:
            print("no pruning candidates under the current policy.")
            print("tip: try `--older-than DAYS`, or add a `pruning:` block to your topology.")
            return 0
        soft = sum(1 for c in cands if c.tier == "soft")
        hard = sum(1 for c in cands if c.tier == "hard")
        print(f"{len(cands)} candidate(s): {soft} soft (demote), {hard} hard (gated purge)"
              + ("  [capped by limit]" if plan.capped else ""))
        for c in cands:
            age = f"{c.age_days:.0f}d" if c.age_days is not None else "?"
            print(f"  [{c.tier}] {c.label()}  age={age}  "
                  f"purges={len(c.victim_event_ids)} event(s)  — {'; '.join(c.reasons)}")
        return 0
    finally:
        log.close()


def _prune_apply(args):
    import json as _json
    from datetime import datetime, timezone
    from . import prune as _prune
    log, r = _open_log_read(args)
    try:
        _plan, cands = _prune_select(log, r, args)
        cands = _prune.undemoted_candidates(log, cands)   # never re-demote an already-demoted target
        if not cands:
            print("no pruning candidates under the current policy; nothing demoted.")
            return 0
        if not getattr(args, "yes", False) and not getattr(args, "json", False):
            print(f"about to DEMOTE {len(cands)} fact(s) (reversible — nothing deleted):")
            for c in cands[:20]:
                print(f"  [{c.tier}] {c.label()}  — {'; '.join(c.reasons)}")
            if len(cands) > 20:
                print(f"  ... and {len(cands) - 20} more")
            if not sys.stdin.isatty():
                print("re-run with --yes to demote non-interactively.", file=sys.stderr)
                return 0
            if input("proceed? [y/N] ").strip().lower() not in ("y", "yes"):
                print("aborted; nothing demoted.")
                return 0
        now = datetime.now(timezone.utc)
        undo_days = _prune._f(_prune_policy_env(args), "CG_PRUNE_UNDO_DAYS")
        actor = configured_actor(r.meta) or "user"
        with log.write_lock():
            # AUTHORITATIVE recheck under the lock: a concurrent SessionEnd worker may have demoted
            # some of these between our pre-lock filter and here — re-filter so we never append a
            # duplicate marker (log bloat / undo-deadline drift).
            fresh = _prune.undemoted_candidates(log, cands)
            events = _prune.build_demotion_events(fresh, actor=actor, now=now, undo_days=undo_days)
            if events:
                log.append_events(events)
                log.apply_incremental(floor=_cli_demote_floor(r))
        from . import inbox
        inbox.append_ledger(r.root, "demote", ok=True, count=len(events))
        dl = _prune.undo_deadline(now, undo_days)
        if getattr(args, "json", False):
            print(_json.dumps({"demoted": len(events), "undo_deadline": dl}, indent=2))
        else:
            print(f"demoted {len(events)} fact(s)."
                  + (f" undo before {dl} with `prune undo`." if dl else " undo with `prune undo`."))
        return 0
    finally:
        log.close()


def _prune_undo(args):
    import json as _json
    from datetime import datetime, timezone
    from . import prune as _prune
    log, r = _open_log_read(args)
    try:
        now = datetime.now(timezone.utc)
        actor = configured_actor(r.meta) or "user"
        events = _prune.build_undo_events(log, actor=actor, now=now, within_window_only=True)
        target_spec = getattr(args, "target", None)
        if target_spec:
            tk = _prune.parse_target_key(target_spec, log)
            if tk is None:
                print(f"unrecognized --target {target_spec!r}; expected '<entity_type>:<key>', "
                      "'document:<doc_id>', or "
                      "'relationship:<rel_key>:<from_type>:<from_key>:<to_type>:<to_key>'.",
                      file=sys.stderr)
                return 2
            events = [ev for ev in events if _prune._target_key(ev["payload"]["target"]) == tk]
        if not events:
            msg = ("no matching demoted target within the undo window" if target_spec
                   else "nothing to undo (no demotions within their undo window).")
            if getattr(args, "json", False):
                print(_json.dumps({"promoted": 0, "message": msg}, indent=2))
            else:
                print(msg)
            return 0
        with log.write_lock():
            log.append_events(events)
            log.apply_incremental(floor=_cli_demote_floor(r))
        if getattr(args, "json", False):
            print(_json.dumps({"promoted": len(events)}, indent=2))
        else:
            print(f"promoted {len(events)} fact(s) back (demotion reversed).")
        return 0
    finally:
        log.close()


def _prune_status(args):
    import json as _json
    from . import prune as _prune
    log, r = _open_log_read(args)
    try:
        demotions = _prune.current_demotions(log)
        if getattr(args, "json", False):
            print(_json.dumps({"demoted_now": len(demotions),
                               "demotions": [{"target": d.get("target"), "tier": d.get("tier"),
                                              "undo_deadline": d.get("undo_deadline")}
                                             for d in demotions]}, indent=2))
            return 0
        print(f"currently demoted: {len(demotions)} fact(s)")
        for d in demotions:
            print(f"  [{d.get('tier')}] {_pt_label(d.get('target'))}  "
                  f"undo_deadline={d.get('undo_deadline') or 'none'}")
        return 0
    finally:
        log.close()


def _prune_audit(args):
    import json as _json
    from . import prune as _prune
    log, _r = _open_log_read(args)
    try:
        markers = _prune.audit_markers(log)
        if getattr(args, "json", False):
            print(_json.dumps(markers, indent=2))
            return 0
        if not markers:
            print("(no pruning markers yet)")
            return 0
        for m in markers:
            print(f"  #{m['event_id']} {m['ts']} {m['kind']} [{m.get('tier')}] "
                  f"{_pt_label(m.get('target'))} by {m.get('actor')}")
        return 0
    finally:
        log.close()


def _prune_commit_cmd(args):
    import os
    import json as _json
    from datetime import datetime, timezone
    from .embed import make_embedder
    from .project import Projector
    from .server import (_asset_delete_preview, _asset_victims, _collect_asset_garbage,
                         _reconcile_embedder, _scrub_graph, _write_prune_archive)
    from .topology import load_topology
    from .profile import sync_key as _sync_key
    from . import prune as _prune
    from .vault.assets import AssetStore
    if os.getenv("CG_PRUNE_HARD_TIER_ENABLED") != "1":
        print("hard-tier purge is disabled; set CG_PRUNE_HARD_TIER_ENABLED=1 to enable it",
              file=sys.stderr)
        return 4
    log, graph, r = _open_backend(args)
    try:
        topo = load_topology(r.topology_path)
        now = datetime.now(timezone.utc)
        targets = _prune.hard_commit_targets(log, now)
        if not targets:
            print("no hard-tier demotions past their undo window; nothing purged.")
            return 0
        # How many STORED FILES this purge would destroy, computed before anything is touched.
        # Everything else here is recoverable from the archive `prune restore` reads; these bytes
        # are not, because the archive holds events and a file is bytes on disk.
        assets = AssetStore(r.data_dir) if r.data_dir else None
        doomed_docs = [t["target"]["doc_id"] for t in targets
                       if t["target"]["type"] == "document"]
        n_assets = _asset_delete_preview(log, assets, doomed_docs)
        if getattr(args, "dry_run", False):
            for p in targets:
                print(f"  would purge: {_pt_label(p['target'])}")
            print(f"{len(targets)} fact(s) would be purged (dry-run; nothing deleted).")
            if n_assets:
                print(f"{n_assets} stored file(s) would be DELETED — not in the archive, "
                      f"`prune restore` cannot recover them.")
            return 0
        if not getattr(args, "confirm_hard", False):
            print(f"refusing: `prune commit` PERMANENTLY deletes {len(targets)} fact(s). "
                  f"Re-run with --confirm-hard to proceed.", file=sys.stderr)
            return 5
        # The confirmation, and the reason it is CONDITIONAL. `--confirm-hard` already says "yes,
        # purge these facts", and every one of them is recoverable from the archive — so asking
        # again would be asking about a decision already made. Stored file BYTES are the single
        # exception: nothing brings them back. Prompting only for that keeps the prompt meaningful;
        # a blanket "are you sure?" on every purge is one users learn to dismiss on autopilot, and
        # they would dismiss this one with it. Skipped for `--yes` and for a non-TTY stdin, so a
        # scripted or piped run cannot hang waiting for an answer nobody is there to give.
        if n_assets and not getattr(args, "yes", False) and sys.stdin.isatty():
            answer = input(
                f"this will permanently delete {n_assets} stored file(s) that cannot be restored "
                f"from the recovery archive. Continue? [y/N] ")
            if answer.strip().lower() not in ("y", "yes"):
                print("aborted; nothing purged.")
                return 0
        embedder = make_embedder(_profile_embedder_name(r))
        _reconcile_embedder(r, embedder=embedder)   # fail fast before any delete
        actor = configured_actor(r.meta) or "user"
        archive = _prune.build_archive(log, targets, actor, now, sync_key=_sync_key(r.meta))
        archive_path = _write_prune_archive(r, archive, now)
        if archive_path is None:
            # Never purge without a persisted recovery archive (would be an unrecoverable delete).
            print("refusing to purge: could not persist the recovery archive (no data_dir); "
                  "nothing deleted.", file=sys.stderr)
            return 6
        purged = 0
        with log.write_lock():
            # The stored files the purged documents were extracted from, identified BEFORE their
            # version rows are deleted (afterwards nothing in the log names those blobs). Same
            # collector the server's `_prune_commit_apply` and both `redact` paths use — a privacy
            # primitive with two implementations is one implementation and one liability.
            doomed_docs = _prune.commit_doc_ids(targets)
            victims = _asset_victims(log, doomed_docs)
            # The VECTORS, which this path forgot entirely (gate 3 I3). A hard purge deletes the
            # text and the chunks, then reported success while every purged document's embeddings
            # stayed in embed_cache.sqlite — a vector-inversion risk on the one command whose whole
            # promise is that the content is gone. The server's `_prune_commit_apply` gained this
            # step; the CLI is a second orchestrator of the same obligation and did not.
            # `effective_chunks`, not the plain chunker: the cache is keyed by the chunk STRING the
            # projector embedded, and for a structured document those are the persisted rows.
            if r.data_dir:
                _cache_path = os.path.join(r.data_dir, "embed_cache.sqlite")
                if os.path.exists(_cache_path) and doomed_docs:
                    from .embed_cache import EmbedCache
                    from .vault.documents import embedded_chunks_all_versions
                    _cache = EmbedCache(_cache_path, embedder.identity_string())
                    try:
                        _wanted = set(doomed_docs)
                        for _doc in log.current_documents():
                            if _doc.get("doc_id") in _wanted and _doc.get("text"):
                                _cache.purge(embedded_chunks_all_versions(log, _doc["doc_id"], _doc["text"]))
                        if hasattr(_cache, "secure_scrub"):
                            _cache.secure_scrub()
                    finally:
                        _cache.close()
            for p in targets:
                t = p["target"]
                try:
                    if t["type"] == "entity":
                        props = _prune._entity_props_for(
                            log, t["entity_type"], t.get("natural_key") or t.get("key"))
                        if props is None:
                            continue
                        purged += log.retract_entity(t["entity_type"], props, actor)
                    elif t["type"] == "document":
                        purged += log.redact_document(t["doc_id"], actor)
                except ValueError as e:
                    print(f"  refused: {_pt_label(t)} ({e})", file=sys.stderr)
            Projector(log, graph, topo, embedder=embedder).rebuild_from_log(floor=_cli_demote_floor(r))
            if hasattr(log, "secure_scrub"):
                log.secure_scrub()
            _scrub_graph(graph)
            from . import forgetting as _forgetting      # cg169b: as `redact` above
            _forgetting.forget_from_another_process(
                r.data_dir, [p["target"]["doc_id"] for p in targets
                             if p["target"].get("type") == "document"], store=log)
            gc = _collect_asset_garbage(log, assets, victims)   # LAST — see its crash ordering
        if getattr(args, "json", False):
            out = {"purged": purged, "archive": archive_path}
            if gc["deleted"]:
                out["assets_deleted"] = gc["deleted"]
            if gc["errors"]:
                out["asset_errors"] = gc["errors"]
            print(_json.dumps(out, indent=2))
        else:
            print(f"purged {purged} event(s) across {len(targets)} target(s).")
            if archive_path:
                print(f"archive written: {archive_path}")
            if gc["deleted"]:
                # Named plainly because it is the one thing `prune restore` cannot undo: the
                # archive holds EVENTS, and these are bytes on disk.
                print(f"deleted {gc['deleted']} stored file(s) from the vault "
                      f"(not in the archive — `prune restore` cannot recover them)")
            print("hardening, not forensic erasure — recover with `prune restore <archive>`.")
        for e in gc["errors"]:
            # Loudly, on stderr: bytes the user asked us to forget may still be on disk.
            print(f"WARNING: could not delete asset {e['asset_id']!r}: {e['error']}", file=sys.stderr)
        return 0
    finally:
        log.close()
        graph.close()


def _prune_restore_cmd(args):
    import json as _json
    from .embed import make_embedder
    from .project import Projector
    from .server import _reconcile_embedder
    from .topology import load_topology
    from .profile import sync_key as _sync_key
    from . import prune as _prune
    try:
        with open(args.archive, encoding="utf-8") as f:
            archive = _json.load(f)
    except (OSError, ValueError) as e:
        print(f"cannot read archive {args.archive!r}: {e}", file=sys.stderr)
        return 2
    log, graph, r = _open_backend(args)
    try:
        # FAIL-CLOSED: verify the archive's HMAC (with this profile's sync key) BEFORE any append —
        # a tampered / wrong-key / unexpectedly-unsigned archive restores nothing.
        try:
            events = _prune.restore_events_from_archive(archive, sync_key=_sync_key(r.meta))
        except ValueError as e:
            print(f"refusing to restore {args.archive!r}: {e}", file=sys.stderr)
            return 3
        if not events:
            print("archive has no events to restore.")
            return 0
        topo = load_topology(r.topology_path)
        embedder = make_embedder(_profile_embedder_name(r))
        _reconcile_embedder(r, embedder=embedder)
        with log.write_lock():
            log.append_events(events)   # bypasses the retraction tombstone (bespoke local recovery)
            Projector(log, graph, topo, embedder=embedder).rebuild_from_log(floor=_cli_demote_floor(r))
            # cg169: this process is not the engine. Drop what the earlier state saved on disk, count
            # the restore as a rewrite and leave a marker, so a running engine drops its memory too.
            from . import forgetting as _forgetting
            _forgetting.forget_files(r.data_dir)
            _forgetting.drop_pending_proposals(log)      # cg180
            if hasattr(log, "bump_rewrites"):
                log.bump_rewrites()
            _forgetting.bump(r.data_dir)
        print(f"restored {len(events)} event(s) from {args.archive}.")
        return 0
    finally:
        log.close()
        graph.close()


# The schema-migration verbs moved to canongraph/schema_ops.py (Phase 4) so the CLI and the
# server both call ONE implementation without the server importing the CLI. Re-exported here
# so `canongraph extend` and every existing caller keep their names.
from .schema_ops import (  # noqa: E402,F401
    _declarative_query_issues, _extend_apply, _install_topology, _load_migration_context,
    _mark_projection_stale, _migration_protocol, _open_log_only, _pascal_label,
    _promote_apply, _promote_mint_events, _promote_scan_counts, _unify_apply,
    _unify_mint_events, _unify_plan)

def cmd_extend(args):
    """Additively grow the resolved profile's schema via a crash-safe migration (spec §7).

    The migration protocol itself lives in `_extend_apply` (shared with the `extend` MCP tool);
    this command resolves the profile, calls that shared core, and formats its result dict as CLI
    output/exit codes — unchanged from before the refactor."""
    # Memory-admin: the SAME schema migration the `extend` MCP tool performs, reached through a
    # surface that never sees the MCP tool table. A dry run mutates nothing, but it is still the
    # admin verb's surface — keep one answer for `canongraph extend` rather than two.
    refused = _refuse_memory_admin("extend")
    if refused is not None:
        return refused
    r = _resolved_from_args(args)
    result = _extend_apply(r, args.from_spec, dry_run=getattr(args, "dry_run", False))

    code = result.get("code")
    if code == "invalid_spec":
        print(result["error"], file=sys.stderr)
        return 2
    if code == "not_additive":
        print("refusing to extend: the new topology is not additive-only (nothing changed):",
              file=sys.stderr)
        for v in result["violations"]:
            print(f"  - {v}", file=sys.stderr)
        return 2
    if code == "no_root":
        print(result["error"], file=sys.stderr)
        return 2
    if code == "graph_in_use":
        # A live server holds the graph lock: extend opens the graph directly (inside its own
        # rollback), so — unlike retract/merge/etc. — it never reaches main()'s central lock
        # translation. Surface the same actionable message here. Nothing was migrated (fully rolled
        # back, marker cleared), so this is a clean retry condition, not a recoverable failure.
        print("this memory is in use by a running CanonGraph server, which holds the graph's "
              "single-writer lock. To extend the schema either:\n"
              "  • run it through the `extend` MCP tool instead (it executes inside the server), or\n"
              "  • stop the server, then re-run this command.", file=sys.stderr)
        return 2
    if code == "migration_failed":
        print(f"extend failed: {result['error']}", file=sys.stderr)
        print("the migration marker is left as 'migrating'; re-run "
              "`canongraph extend --from-spec <same>` to recover.", file=sys.stderr)
        return 1

    if result.get("dry_run"):
        summary = result["summary"]
        print("dry-run: additive extend — would add:" if summary
              else "dry-run: additive extend — no new types/properties")
        for line in summary:
            print(f"  + {line}")
        return 0

    summary = result["summary"]
    resuming = result["resuming"]
    if summary:
        tail = "; added:"
    elif resuming:
        # A resume where topology.yaml was already the new one (empty diff) still recovered a real,
        # previously-interrupted extend — say so instead of the misleading "no new types".
        tail = " (recovered a previously-interrupted extend)"
    else:
        tail = " (no new types/properties)"
    print(f"extended profile {r.name!r} (additive migration committed)" + tail)
    for line in summary:
        print(f"  + {line}")
    return 0


def cmd_warmup(args):
    """Force-load the embedder now (it is otherwise lazy — loaded on first .embed() call) so a
    subsequent search/ingest_document isn't slowed by the model load/download. Independent of any
    profile (the embedder is process-global, selected via CG_EMBEDDER), so it does not resolve or
    touch a profile's data directory."""
    from .embed import make_embedder

    e = make_embedder()
    e.embed(["warmup"])          # forces _load()
    ident = e.identity()
    print(f"warmed {ident['provider']}/{ident['model']} (dim {ident['dim']})")
    return 0


def cmd_config(args):
    import json
    import shutil

    r = _resolved_from_args(args)
    # The resolved `canongraph` command: one on PATH (a developer checkout), else the app's own
    # launcher (the shipped path) — never a cold `uvx` invocation.
    which = shutil.which("canongraph") or _app_cli()
    command = which or "canongraph"

    # Codex is TOML, not JSON (~/.codex/config.toml [mcp_servers.canongraph]) — a different
    # snippet shape and a different merge, so it branches before the JSON path.
    if args.client == "codex":
        return _cmd_config_codex(args, r, command, which)

    snippet = {
        "mcpServers": {
            "canongraph": {
                "command": command,
                "args": ["serve", "--profile", r.name],
            }
        }
    }

    if getattr(args, "write", False):
        # Patch the client's config file in place: back up, merge idempotently, refuse on
        # corrupt JSON. Independent of --json (this writes a file, it doesn't emit a snippet).
        path = getattr(args, "config_path", None) or _client_config_path(args.client)
        if which is None:
            # We are about to write a config whose `command` will not resolve. Say it loudly —
            # this is the "it silently never starts" failure, caught at the exact moment it's
            # being baked into the client's config file. (stdout: --write emits no snippet, so
            # there is no JSON contract to protect here.)
            _print_missing_binary_banner(
                "The config being written names `canongraph` — it will not start.")
        code, out, err = _write_client_config(path, snippet, args.client)
        if out:
            print(out)
        if err:
            print(err, file=sys.stderr)
        return code

    as_json = getattr(args, "json", False)
    if as_json:
        # Pure JSON on stdout — the ENTIRE stdout must parse with json.loads, so it's
        # pipeable/jq-able (resolves the A2 "config isn't pure JSON" note). Any human-oriented
        # note goes to stderr instead of stdout.
        if which is None:
            print("note: `canongraph` is not on PATH; ensure the install's bin dir is on "
                  "PATH or use an absolute command path.", file=sys.stderr)
        print(json.dumps(snippet, indent=2))
        return 0

    if which is None:
        # Human-readable mode: this is the moment a user is wiring up their client, so a
        # one-line `note:` is exactly the quiet failure to avoid. Same loud banner as doctor.
        _print_missing_binary_banner(
            "The snippet below names `canongraph` — your client cannot start it.")
    print(f"# MCP config for profile {r.name!r} (client: {args.client})")
    print("# recommended: connect clients from the app instead — "
          f"{INSTALL_COMMAND.replace(' Claude Code', ' <client>')} writes this entry for you, "
          "pointing at the app's launcher (~/Library/Application Support/CanonGraph/bin/"
          "canongraph-mcp), which keeps working when the app moves or updates.")
    print(json.dumps(snippet, indent=2))
    return 0


def _client_config_path(client):
    import os
    home = os.path.expanduser("~")
    if client == "claude-desktop":
        return os.path.join(
            home, "Library", "Application Support", "Claude",
            "claude_desktop_config.json")
    if client == "cursor":
        return os.path.join(home, ".cursor", "mcp.json")
    if client == "codex":
        return os.path.join(home, ".codex", "config.toml")
    return os.path.join(home, ".claude.json")   # claude-code


def _write_client_config(path, snippet, client):
    """Merge the `canongraph` mcpServers entry from `snippet` into the client config at `path`.

    Idempotent and non-destructive: an existing file is backed up to `path.bak` first, other
    mcpServers (and any unrelated top-level keys) are preserved, and a pre-existing `canongraph`
    entry is updated in place. A missing file is created with just the canongraph entry. An
    existing file that is not parseable JSON is REFUSED (exit 2, nothing written, no backup) so
    a corrupt config is never silently clobbered.

    PURE: returns `(code, out_text, err_text)` and prints nothing — the CLI wrapper prints
    (stdout/stderr) and the wizard action layer reads the text, so no caller ever has to swap
    process-global streams (which would corrupt an MCP stdio server's protocol output)."""
    import json
    import os
    import shutil

    entry = snippet["mcpServers"]["canongraph"]

    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
        if raw.strip():
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as e:
                return 2, "", (f"refusing to write: {path} is not valid JSON ({e}); "
                               f"fix or remove it and re-run.")
            if not isinstance(data, dict):
                return 2, "", (f"refusing to write: {path} is not a JSON object; leaving it "
                               f"untouched.")
        else:
            data = {}
        # Back up ONLY after we've confirmed the file is parseable (never leave a .bak of a
        # file we then refuse to touch).
        shutil.copyfile(path, path + ".bak")
        servers = data.get("mcpServers")
        if not isinstance(servers, dict):
            servers = {}
            data["mcpServers"] = servers
        action = "updated" if "canongraph" in servers else "added"
        servers["canongraph"] = entry
        others = sorted(k for k in servers if k != "canongraph")
    else:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        data = {"mcpServers": {"canongraph": entry}}
        action = "created"
        others = []

    # Atomic replace so a crash mid-write can't truncate the config.
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)

    lines = [f"# {action} the canongraph mcpServers entry in {path} (client: {client})"]
    if action != "created":
        lines.append(f"# backed up the previous config to {path}.bak")
    if others:
        lines.append(f"# preserved other servers: {', '.join(others)}")
    lines.append(json.dumps({"mcpServers": {"canongraph": entry}}, indent=2))
    return 0, "\n".join(lines), ""


def _codex_toml_table(command, profile_name):
    """The [mcp_servers.canongraph] table for ~/.codex/config.toml. json.dumps provides the
    string escaping — TOML basic strings share JSON's escape rules for the characters a
    filesystem path can contain (backslash, quote)."""
    import json
    return (
        "[mcp_servers.canongraph]\n"
        f"command = {json.dumps(command)}\n"
        f'args = ["serve", "--profile", {json.dumps(profile_name)}]\n'
    )


def _cmd_config_codex(args, r, command, which):
    """`config --client codex`: emit or merge the TOML table. Mirrors the JSON path's modes:
    human prints a commented block to paste, --json wraps the TOML in a JSON envelope (the
    whole-stdout-parses contract can't hold for raw TOML), --write merges into config.toml."""
    import json

    table = _codex_toml_table(command, r.name)
    path = getattr(args, "config_path", None) or _client_config_path("codex")

    if getattr(args, "write", False):
        if which is None:
            _print_missing_binary_banner(
                "The config being written names `canongraph` — it will not start.")
        code, out, err = _write_codex_config(path, table)
        if out:
            print(out, end="" if out.endswith("\n") else "\n")
        if err:
            print(err, file=sys.stderr)
        return code

    if getattr(args, "json", False):
        if which is None:
            print("note: `canongraph` is not on PATH; ensure the install's bin dir is on "
                  "PATH or use an absolute command path.", file=sys.stderr)
        print(json.dumps({"client": "codex", "config_path": path, "toml": table}, indent=2))
        return 0

    if which is None:
        _print_missing_binary_banner(
            "The snippet below names `canongraph` — your client cannot start it.")
    print(f"# MCP config for profile {r.name!r} (client: codex)")
    print(f"# add this table to {path}:")
    print(table, end="")
    return 0


def _write_codex_config(path, table):
    """Merge the canongraph table into Codex's TOML config at `path`.

    Same discipline as `_write_client_config`, adapted to TOML: replace an existing bare
    [mcp_servers.canongraph] table in place (comments trailing the block are preserved),
    append when absent, create the file when missing, back up before any change to an
    existing file, atomic replace. A canongraph entry written in a TOML form this splice
    cannot edit (dotted keys, an inline table under [mcp_servers]) is REFUSED rather than
    duplicated — appending our table next to one of those would redeclare the key.

    The header/form detection is SHARED with the wizard engine's wiring probe (one set of
    regexes), so "the report says wired" and "the writer can see it" can never disagree.

    Python 3.10 has no stdlib TOML parser, so the merge is TEXTUAL and validation is
    best-effort: where tomllib exists (3.11+) an unparsable existing file — and an
    unparsable merged result — are both refused before anything is written or backed up;
    on 3.10 the splice runs unvalidated. Honest asymmetry, stated rather than papered over.

    PURE (like `_write_client_config`): returns `(code, out_text, err_text)`, prints
    nothing — the caller decides where the text goes."""
    import os
    import shutil

    from .wizard.engine import (CODEX_DOTTED_KEY_RE, _codex_inline_entry,
                                _codex_table_block)

    try:
        import tomllib
    except ModuleNotFoundError:
        tomllib = None

    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read()
        if tomllib is not None and raw.strip():
            try:
                tomllib.loads(raw)
            except tomllib.TOMLDecodeError as e:
                return 2, "", (f"refusing to write: {path} is not valid TOML ({e}); "
                               f"fix or remove it and re-run.")
        block = _codex_table_block(raw)
        if block is not None:
            # Replace only OUR table's content. Trailing blank/comment lines inside the
            # block span usually annotate whatever comes NEXT — hand them back to the file
            # instead of deleting them with the old table body.
            start, end = block
            lines = raw[start:end].splitlines(keepends=True)
            last = 0
            for i, line in enumerate(lines):
                if line.strip() and not line.strip().startswith("#"):
                    last = i
            tail = "".join(lines[last + 1:])
            merged = raw[:start] + table + tail + raw[end:]
            action = "updated"
        elif CODEX_DOTTED_KEY_RE.search(raw) or _codex_inline_entry(raw):
            return 2, "", (f"refusing to write: {path} already configures canongraph in a TOML "
                           f"form this writer does not edit (dotted keys or an inline table). "
                           f"Update it by hand, or remove that entry and re-run.")
        else:
            sep = "" if (not raw or raw.endswith("\n\n")) else ("\n" if raw.endswith("\n")
                                                                else "\n\n")
            merged = raw + sep + table
            action = "added"
    else:
        raw = None
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        merged = table
        action = "created"

    if tomllib is not None:
        try:
            tomllib.loads(merged)
        except tomllib.TOMLDecodeError as e:
            return 2, "", (f"refusing to write: the merged result would not be valid TOML "
                           f"({e}); nothing written.")

    # Backup only now — after every refusal path — so a refusal truthfully leaves NOTHING
    # behind, not even a .bak.
    if raw is not None:
        shutil.copyfile(path, path + ".bak")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(merged)
    os.replace(tmp, path)

    lines = [f"# {action} the [mcp_servers.canongraph] table in {path} (client: codex)"]
    if action != "created":
        lines.append(f"# backed up the previous config to {path}.bak")
    return 0, "\n".join(lines) + "\n" + table, ""


def cmd_validate(args):
    import yaml
    from .topology import Topology, validate_topology

    path = args.topology or _resolved_from_args(args).topology_path
    try:
        with open(path) as f:
            data = yaml.safe_load(f)
        topo = Topology.model_validate(data)
    except Exception as e:
        print(f"invalid topology {path!r}: {e}", file=sys.stderr)
        return 2
    issues = validate_topology(topo)
    if issues:
        for it in issues:
            print(it, file=sys.stderr)
        return 2
    print(f"OK: {path}")
    print(f"entities: {len(topo.entities)}  relationships: {len(topo.relationships)}  "
          f"queries: {len(topo.queries)}")
    return 0


def cmd_profile(args):
    from .profile import (create_profile, describe_resolution, graph_in_use, list_profiles,
                          read_active_profile, rename_profile, resolve_read_profile,
                          set_active_profile)
    action = args.sub
    if action == "ls":
        active = read_active_profile()
        for name in list_profiles():
            print(f"* {name}" if name == active else name)
        return 0
    if action == "use":
        # Memory-admin (the `use_profile` verb by another name): moves the PERSISTENT active
        # pointer that the CLI, viewer and capture all follow. `ls`/`show` are reads and stay open.
        refused = _refuse_memory_admin("use_profile")
        if refused is not None:
            return refused
        if not args.name:
            raise ProfileError("profile use requires a NAME")
        if args.name not in list_profiles():
            raise ProfileError(
                f"profile {args.name!r} does not exist; create it with "
                f"`canongraph profile new {args.name}`")
        set_active_profile(args.name)
        print(f"active profile is now {args.name!r}")
        return 0
    if action == "new":
        refused = _refuse_memory_admin("create_profile")
        if refused is not None:
            return refused
        if not args.name:
            raise ProfileError("profile new requires a NAME")
        create_profile(args.name)
        set_active_profile(args.name)
        print(f"created and activated profile {args.name!r}")
        return 0
    if action == "show":
        info = describe_resolution(
            explicit=getattr(args, "profile", None),
            allow_env_override=getattr(args, "allow_env_override", False))
        for k in ("profile", "source", "backend", "topology_path", "data_dir"):
            print(f"{k}: {info[k]}")
        return 0
    if action == "rename":
        refused = _refuse_memory_admin("rename_profile")
        if refused is not None:
            return refused
        old, new = args.name, args.name2
        if not old or not new:
            raise ProfileError("profile rename requires OLD and NEW names: "
                               "`canongraph profile rename <old> <new>`")
        # Refuse to move a profile out from under a running server (that would corrupt its open
        # graph). rename_profile validates names/reserved/collision itself; probe in-use first so a
        # busy profile fails cleanly BEFORE anything moves.
        if old in list_profiles() and graph_in_use(resolve_read_profile(old)):
            print(f"profile {old!r} is in use by a running CanonGraph server (it holds the graph's "
                  f"single-writer lock). Stop the server, then rename.", file=sys.stderr)
            return 2
        rename_profile(old, new)
        print(f"renamed profile {old!r} -> {new!r}")
        return 0
    raise ProfileError(f"unknown profile action {action!r}")


def _profile_embedder_name(r):
    """The embedder a CLI maintenance command should open profile `r` with — the SAME rule the
    server uses (canongraph/embed_migrate.preferred_name): CG_EMBEDDER, else the recorded one."""
    from .embed_migrate import preferred_name
    return preferred_name(r)


def cmd_embeddings(args):
    """Inspect (status) or re-embed (migrate) the resolved profile's embedder."""
    from .embed import make_embedder
    from .profile import read_embedder_meta

    r = _resolved_from_args(args)
    recorded = read_embedder_meta(r.root) if r.root else None

    if args.sub == "status":
        current = make_embedder(_profile_embedder_name(r)).identity()
        if recorded:
            print(f"recorded: {recorded['provider']}/{recorded['model']} dim {recorded['dim']}")
        else:
            print("recorded: none recorded")
        print(f"current:  {current['provider']}/{current['model']} dim {current['dim']}")
        if recorded is None:
            print("status: none recorded (build the profile to record its embedder)")
        elif all(recorded.get(k) == current.get(k) for k in ("dim", "provider", "model", "spec")):
            # The SAME key set the open guard (server._reconcile_embedder) refuses on: two models
            # at one dimension (bge-small and arctic-embed are both 384-d) are not interchangeable.
            print("status: OK")
        else:
            print("status: MISMATCH — run 'canongraph embeddings migrate'")
        return 0

    return _embeddings_migrate(args, r, recorded)


def _remove_vector_store(data_dir):
    """Remove the chunk vector store (`chunk_vec.sqlite` + its WAL/SHM) — a disposable projection,
    re-derived from the event log by the rebuild that follows. The event log is NEVER touched, and
    neither is a legacy `graph.kuzu` beside it (the user's file; see backends/factory.py)."""
    import os
    from .backends.sqlite_graph_store import vec_store_path
    vec = vec_store_path(data_dir)
    for p in (vec, vec + "-wal", vec + "-shm"):
        if os.path.exists(p):
            os.remove(p)


def _chunk_count(graph):
    """Count the chunks the graph projection holds (its vectors); 0 when there are none."""
    try:
        rag = graph._ensure_rag() if hasattr(graph, "_ensure_rag") else None
        return rag.count_chunks() if rag is not None else 0
    except Exception:
        return 0


def _embeddings_migrate(args, r, recorded):
    """Re-embed the resolved profile with the target embedder, log-safe + failure-recoverable.

    The event log (source of truth) is never modified. The projection is rebuilt fresh at the
    target embedder's dimension: the disposable chunk vector store is removed and rebuilt via
    rebuild_from_log.
    The recorded embedder is updated ONLY after a successful rebuild; on any failure it is left
    unchanged and the command exits non-zero (re-running is safe/idempotent)."""
    import os
    from .backends.factory import make_backend
    from .backends.sqlite_graph_store import SqliteGraphStore, vec_store_path
    from .embed import make_embedder
    from .profile import write_embedder_meta, write_migration
    from .project import Projector
    from .topology import load_topology

    target = make_embedder(args.to) if args.to else make_embedder()
    tid = target.identity()

    # No-op if the target already matches the recorded embedder. The key set must be EXACTLY the
    # one `server._reconcile_embedder` refuses on — `spec` included, which distinguishes two
    # custom embedder classes reporting the same provider/model. If this check were laxer than the
    # guard, a user whose only difference was `spec` would be permanently stuck: the guard would
    # refuse every open and `embeddings migrate` — the remedy it names — would report "already up
    # to date" and change nothing.
    if recorded and all(recorded.get(k) == tid.get(k)
                        for k in ("provider", "model", "dim", "spec")):
        # Also clear any stale 'migrating' marker: if a prior migrate committed the embedder but
        # crashed before recording completion, this is the successful re-run that closes it out.
        if r.root:
            write_migration(r.root, {"status": "committed"})
        print(f"already up to date ({tid['provider']}/{tid['model']} dim {tid['dim']})")
        return 0

    before = (f"{recorded['provider']}/{recorded['model']} dim {recorded['dim']}"
              if recorded else "none recorded")
    topo = load_topology(r.topology_path)

    # Stamp the migration marker BEFORE touching the graph so an interrupt after the fresh graph
    # stamps the new dim (but before we record the new embedder) is recoverable: `serve` sees
    # status='migrating' and prompts a re-run instead of hitting a raw dim-mismatch ValueError.
    if r.root:
        write_migration(r.root, {"status": "migrating", "target": tid})

    log, old_graph = make_backend(topo, backend=r.backend, data_dir=r.data_dir,
                                  topology_path=r.topology_path)
    try:
        # Serialize against concurrent writers (a live `serve`) for the whole rebuild.
        with log.write_lock():
            # The vector store is bound to one dimension — recreate it fresh at the new one.
            old_graph.close()
            _remove_vector_store(r.data_dir)
            graph = SqliteGraphStore(topo, log, vec_store_path(r.data_dir))
            try:
                graph.drop_vector_index()
                Projector(log, graph, topo, embedder=target).rebuild_from_log(floor=_cli_demote_floor(r))
                n_chunks = _chunk_count(graph)
            finally:
                graph.close()
        # Record the new embedder ONLY after a successful rebuild (failure-recoverable ordering),
        # then commit the migration marker so `serve` opens cleanly.
        write_embedder_meta(r.root, tid)
        if r.root:
            write_migration(r.root, {"status": "committed"})
    except Exception as e:
        # Log intact; recorded embedder unchanged; the 'migrating' marker stays so a later `serve`
        # prompts a re-run. Re-running migrate is safe/idempotent.
        print(f"migration failed: {e}", file=sys.stderr)
        return 1
    finally:
        log.close()

    print(f"migrated: {before} -> {tid['provider']}/{tid['model']} dim {tid['dim']}")
    print(f"chunks: {n_chunks}")
    return 0


def cmd_ledger(args):
    """cg64: the project ledger — show it, edit it, undo, consolidate (canongraph/ledger/cli.py).
    LOG-STORE-ONLY: the ledger materializes nothing, so this never opens the graph."""
    from .ledger import cli as _ledger_cli
    return _ledger_cli.run(args, _open_log_read)


def cmd_templates(args):
    """cg68: the templates library — add / list / show / remove / samples / fill / outputs."""
    from .templates import cli as _templates_cli
    return _templates_cli.run(args, _open_log_read)


_HANDLERS = {
    "serve": cmd_serve,
    "mirror": cmd_mirror,
    "doctor": cmd_doctor,
    "profile": cmd_profile,
    "init": cmd_init,
    "validate": cmd_validate,
    "config": cmd_config,
    "list": cmd_list,
    "show": cmd_show,
    "export": cmd_export,
    "embeddings": cmd_embeddings,
    "redact": cmd_redact,
    "retract": cmd_retract,
    "rebuild": cmd_rebuild,
    "compact-tables": cmd_compact_tables,
    "table-links": cmd_table_links,
    "redate": cmd_redate,
    "prose-links": cmd_prose_links,
    "events": cmd_events,
    "graph2": cmd_graph2,
    "rebuild-graph": cmd_rebuild_graph,
    "merge": cmd_merge,
    "alias": cmd_alias,
    "warmup": cmd_warmup,
    "extend": cmd_extend,
    "sync": cmd_sync,
    "ingest-file": cmd_ingest_file,
    "ingest-transcript": cmd_ingest_transcript,
    "spool-transcript": cmd_spool_transcript,
    "drain": cmd_drain,
    "prune": cmd_prune,
    "name-audit": cmd_name_audit,
    "shaky": cmd_shaky,
    "confirm": cmd_confirm,
    "setup": cmd_setup,
    "digest": cmd_digest,
    "ledger": cmd_ledger,
    "templates": cmd_templates,
    "capture": cmd_capture,
    "proposals": cmd_proposals,
}


def _python_version_preflight():
    """Fail with a CLEAR message if run under an unsupported Python, instead of a confusing error
    deep in a dependency. (An install on <3.10 is already blocked by requires-python; this covers
    the case where the CLI is nonetheless invoked under an old interpreter, e.g.
    `python3.9 -m canongraph` or a mis-resolved shim.)"""
    if sys.version_info < (3, 10):
        v = ".".join(map(str, sys.version_info[:3]))
        sys.stderr.write(
            f"canongraph supports Python 3.10-3.13 (found {v}). The CanonGraph app bundles "
            f"its own interpreter — use it instead: {INSTALL_COMMAND}.\n")
        return 1
    return None


def main(argv=None):
    _pv = _python_version_preflight()
    if _pv is not None:
        return _pv
    argv = sys.argv[1:] if argv is None else list(argv)

    # A leading -h/--help/help prints top-level help (never starts the server). This runs
    # BEFORE the route-to-serve fallback so `canongraph --help` doesn't get treated as an
    # unknown leading token and silently launch serve. `canongraph <subcommand> --help` is
    # left to argparse (the token is no longer in leading position).
    lead = _first_subcommand(argv)
    if lead in ("-h", "--help", "help"):
        print(_build_parser().format_help())
        return 0

    # A leading --version prints the installed version and exits WITHOUT serving, same as -h —
    # this must be checked before the route-to-serve fallback below (an unknown-token check would
    # otherwise treat --version as a legacy flag and launch the MCP server instead).
    if lead == "--version":
        print(f"canongraph {_version()}")
        return 0

    # A leading BARE WORD that is not a subcommand is a typo, and must fail loudly. It used to
    # fall through to the backward-compat route below and silently start the MCP server, so
    # `canongraph query ...` (there is no `query` subcommand — query is MCP-only and takes a named
    # query_id, not Cypher) printed nothing and exited 0. A silent success is the worst possible
    # failure mode for a verification step: it reads exactly like a passing check.
    if lead is not None and not lead.startswith("-") and lead not in KNOWN_SUBCOMMANDS:
        import difflib
        close = difflib.get_close_matches(lead, sorted(KNOWN_SUBCOMMANDS), n=1, cutoff=0.6)
        hint = f" Did you mean {close[0]!r}?" if close else ""
        print(f"canongraph: unknown command {lead!r}.{hint}\n"
              f"Run `canongraph --help` for the full list.\n"
              f"Note: `query` and several other verbs are MCP tools rather than CLI commands.",
              file=sys.stderr)
        return 2

    # Backward-compat: no args, or a leading FLAG that argparse doesn't own (a legacy global),
    # routes straight to the MCP server. Restricted to flags on purpose — see above.
    if lead is None or lead not in KNOWN_SUBCOMMANDS:
        from .server import serve
        serve()
        return 0

    parser = _build_parser()
    args = parser.parse_args(argv)
    handler = _HANDLERS.get(args.command)
    if handler is None:
        parser.error(f"unknown command {args.command!r}")

    # One-shot CLI commands print their own output; `serve` keeps the MCP server's logging.
    if args.command != "serve":
        _quiet_third_party_output()

    try:
        return handler(args) or 0
    except ProfileError as e:
        # Fail-closed resolver errors (incl. ProfileConflict) surface cleanly, not as a
        # traceback, with a non-zero exit.
        print(str(e), file=sys.stderr)
        return 2
    except RuntimeError as e:
        # A mutating command (retract/merge/alias/redact/rebuild/prune-commit) tried to open the
        # embedded graph while a live `canongraph serve` holds its single-writer lock. Kùzu raises a
        # raw "Could not set lock on file …" RuntimeError; translate it to an actionable CanonGraph
        # message instead of leaking the internal error. (Ingest paths spool to the inbox and return
        # before reaching here; read commands never open the graph; `extend` opens the graph inside
        # its own rollback and handles the lock itself via a graph_in_use result — see cmd_extend.)
        from .server import _is_graph_lock_error
        if _is_graph_lock_error(e):
            print("this memory is in use by a running CanonGraph server, which holds the graph's "
                  "single-writer lock. To make this change either:\n"
                  "  • run it through the MCP tools instead (they execute inside the server) — e.g. "
                  "the retract / merge / alias / redact / prune tools, or\n"
                  "  • stop the server, then re-run this command.", file=sys.stderr)
            return 2
        # User-actionable guardrails (embedder-dim mismatch, an unfinished `embeddings migrate`)
        # raise RuntimeError with a friendly hint — surface it cleanly, not as a traceback.
        print(str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
