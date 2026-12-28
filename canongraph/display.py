"""The ONE shared display-name policy (nice-names P0).

Every user-facing surface (MCP describe_entity/resolve/search, CLI list/show/export, viewer)
previously duplicated the same raw fallback — ``properties.name -> natural_key -> entity_id`` —
so a nameless entity displayed as a derive_key string (``"name=acme"``) or a minted id
(``person:3fa4b2c9d1e0``). This module centralizes the fallback and makes the middle step
human: the natural_key is parsed back into its identifying VALUES and word-capitalized.

Deterministic and headless (no LLM — AGENTS.md: intelligence lives in skills/). ``is_idlike``
is the shared heuristic later phases use to warn on session-id-style names at ingest time and
to audit existing data; it is advisory (a nudge for the capturing agent), never a validator.
"""
import re

# Segment separator used by LogStoreBase.derive_key for composite resolution keys.
_SEP = "\x1f"

_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
# Minted entity-id shape: "<type>:<hex>" (store mints "<type>:uuid4().hex[:12]").
_ENTITY_ID_RE = re.compile(r"[a-z_][a-z0-9_]*:[0-9a-f]{8,}$", re.IGNORECASE)
_HEX_RUN_RE = re.compile(r"^[0-9a-f]{8,}$", re.IGNORECASE)
_KV_START_RE = re.compile(r"^[a-z0-9_]+=")


def is_idlike(text) -> bool:
    """True when `text` reads like a machine id (UUID, hex run, minted entity_id, or a
    session-id-style slug such as "asd0fds-40yadshu") rather than a plain-language name.

    Heuristic and deliberately conservative: a token is id-ish when it is a long hex/digit run
    (>= 8 chars) or a longish (>= 6 chars) letter-digit mash; the text is id-like when at least
    half its tokens are id-ish. Short human tokens with digits ("GPT-4", "7-Eleven", "web3",
    "MI6", "Q3") never trip it."""
    if not text:
        return False
    t = str(text).strip()
    if _UUID_RE.search(t) or _ENTITY_ID_RE.search(t):
        return True
    tokens = re.findall(r"[A-Za-z0-9]+", t)
    if not tokens:
        return False

    def _id_ish(tok: str) -> bool:
        if _HEX_RUN_RE.fullmatch(tok):
            return True
        return (len(tok) >= 6 and any(c.isdigit() for c in tok)
                and any(c.isalpha() for c in tok))

    return sum(1 for tok in tokens if _id_ish(tok)) * 2 >= len(tokens)


def _capitalize_words(s: str) -> str:
    """Word-capitalize normalized (lowercase) text WITHOUT touching anything past each word's
    first letter — str.title() would mangle "acme's" into "Acme'S"."""
    return " ".join(w[:1].upper() + w[1:] for w in s.split())


def prettify_natural_key(natural_key):
    """A human rendering of a stored natural_key, or None when there is nothing to show.

    derive_key shapes ("name=acme", "codename=neptune\\x1fyear=2024") are parsed back to their
    identifying VALUES (joined " · " for composites); legacy raw keys pass through as-is. The
    result is word-capitalized (identity normalization lowercased it) — EXCEPT id-like keys,
    which surface unchanged: title-casing a slug would only fake a name that isn't there."""
    if not natural_key:
        return None
    s = str(natural_key)
    if _SEP in s or _KV_START_RE.match(s):
        values = []
        for seg in s.split(_SEP):
            _, _, value = seg.partition("=")
            values.append(value or seg)
        s = " · ".join(v for v in values if v)
    if not s:
        return None
    if is_idlike(s):
        return s
    return _capitalize_words(s)


def display_name(ent):
    """Best-effort display name for an entity row: the human `name` property (original casing),
    else the prettified natural_key, else the entity_id. Accepts None/partial rows (returns
    None) so callers can pass optional neighbors straight through."""
    if not ent:
        return None
    props = ent.get("properties") or {}
    name = props.get("name")
    if name:
        return str(name)
    pretty = prettify_natural_key(ent.get("natural_key"))
    if pretty:
        return pretty
    return ent.get("entity_id")
