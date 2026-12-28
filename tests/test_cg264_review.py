"""cg264 - independent review of cg261 (the subject status made linear in the text, and reused
while a signature of its inputs is unchanged). Each test here failed on the cg261 code it guards.
Invented data only."""
import random
import unicodedata

import pytest

from canongraph import subject_links as SL
from tests import cg261_reference as OLD


# ── 1. `FormIndex` never misses a span the old exact search finds ───────────────────────────

@pytest.mark.parametrize("form, text", [
    # a combining dot above in the text: cg261 dropped it while folding, which glued "Abc" and
    # "Tern" into one word, so no word started with "tern"
    ("Tern", "AbċTern rising"),
    ("dainiai", "Kėdainiai"),
    # Greek capital iota: `re` puts it in one class with U+0345 (a non-word character), which
    # cg261 chose as the class's letter, so the form's first word never matched a text word
    ("ΣΟΦΙΑ", "σοφια meadow"),
    ("σοφια", "the ΣΟΦΙΑ grove"),
    # U+0345 itself in the text: `re` reads it as iota
    ("σοφια", "x σοφͅα y"),
])
def test_the_index_finds_what_the_old_search_finds(form, text):
    old = OLD.form_spans_old(text, [form])
    assert old, "the case must be one the old search matches"
    assert form in SL.FormIndex([form]).candidates(text)
    assert SL.form_spans(text, [form]) == old


_BASE = ["kestrel", "Tern", "ALDER", "rowan", "Öko", "Straße", "STRASSE", "ſtar", "Iğdır", "İzmir",
         "ıvy", "ﬁnch", "Æsir", "ŒUVRE", "Ωmega", "ΣΟΦΙΑ", "σοφίας", "Kelvin", "K", "µ", "μ",
         "Ǆemal", "ǅ", "ϐeta", "Ꭺ", "ꭰ", "KP", "kp", "TOA", "O'Neil", "O’Neil", "Smith-Jones",
         "Smith–Jones", "A&B", "3M", "7Eleven", "株式会社", "東京", "שלום", "مرحبا", "Café",
         "Café", "Kėdainiai", "Łódź", "Ĳssel", "ẞ", "ß", "ﬀ", "Ǳ", "ᲀ", "в", "д"]
_SEPS = [" ", "  ", "\n", "-", "–", "—", ".", "&", "'", "’", "", " - ", "_", ",", "\t", " ",
         "/", "̇", "ͅ"]
_CHARS = "aAiIıİsSſkKµμσςΣßẞæÆéÉ́̇ͅ -–—.&'’_\n0123456789東שﬁﬀǅǄǆ"


def _word(R):
    w = R.choice(_BASE) if R.random() < .6 else "".join(R.choice(_CHARS)
                                                         for _ in range(R.randint(1, 6)))
    t = R.random()
    if t < .2:
        w = w.upper()
    elif t < .4:
        w = w.lower()
    elif t < .5:
        w = w.casefold()
    elif t < .6:
        w = unicodedata.normalize("NFD", w)
    elif t < .65:
        w = unicodedata.normalize("NFKC", w)
    return w


def _variant(R, f):
    words = SL._WORD.findall(f)
    return (R.choice(["", "x", "_", " ", "(", "“"])
            + R.choice(_SEPS).join(w.upper() if R.random() < .3 else
                                   w.lower() if R.random() < .5 else w for w in words)
            + R.choice(["", "s", "_", " ", ")", ".", "x"]))


def test_property_index_then_exact_equals_the_old_search_over_every_form():
    """Random invented texts and forms (case-folding oddities, accents and decomposed letters,
    punctuation and flexible spacing, capital-only short forms, forms that are a prefix or suffix
    of another, digits, CJK and right-to-left letters): the index's candidates confirmed by
    `form_spans` give exactly the old `form_spans`, form by form and over all forms together.
    (cg261: 84 mismatches in 15,387 cases at this seed.)"""
    R = random.Random(1)
    bad = []
    for _ in range(1500):
        forms = ["".join([R.choice(_SEPS[:12]).join(_word(R) for _ in range(R.randint(1, 3)))])
                 for _ in range(R.randint(1, 6))]
        if R.random() < .4:
            f = R.choice(forms)
            forms += [f[:max(1, len(f) // 2)], f[len(f) // 2:]]
        parts = []
        for _ in range(R.randint(2, 10)):
            parts += [_variant(R, R.choice(forms)) if R.random() < .5 else _word(R),
                      R.choice(_SEPS)]
        text = "".join(parts)
        cand = SL.FormIndex(forms).candidates(text)
        for f in dict.fromkeys(forms):
            old = OLD.form_spans_old(text, [f])
            if old != (SL.form_spans(text, [f]) if f in cand else []):
                bad.append((f, text))
        if OLD.form_spans_old(text, forms) != SL.form_spans(text, [f for f in forms if f in cand]):
            bad.append(("<all>", text))
    assert not bad, bad[:5]


def test_an_ascii_letter_folds_to_itself_so_ascii_text_needs_only_lower():
    for c in map(chr, range(128)):
        assert SL.fold_text(c + "é")[0] == c.lower()


def test_no_fold_table_means_every_form_is_a_candidate(monkeypatch):
    """A Python whose `re` cannot be read for its letter classes: the index gives up (every form
    is a candidate, so the exact search decides), it never risks a miss."""
    monkeypatch.setattr(SL, "_fold_tables", lambda: None)
    assert SL.FormIndex(["Tern", "Rowan"]).candidates("nothing here é") == {"Tern", "Rowan"}


# ── 3/4. the cache signature, on a real engine-made store ────────────────────────────────────

from canongraph import server as S  # noqa: E402
from canongraph import subject_rest as SR  # noqa: E402
from tests.test_subject_links import mem  # noqa: E402,F401  (the fictional Tern Ocean memory)


def _sig():
    return SR.signature(S, S._store())


def test_signature_on_a_real_store_follows_imports_versions_and_redactions(mem):  # noqa: F811
    s = S._store()
    assert s.query("SELECT count(*) AS n FROM document_version")[0]["n"] >= 5
    a = _sig()
    assert a is not None and a == _sig()
    # a figure read / a proposal: the head moves, the signature does not
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Seaquell",
               "payload": {"properties": {"name": "Seaquell"}}}])
    b = _sig()
    S.ingest_document("Tern Ocean Global offices.md",
                      "Tern Ocean Global offices\n\nTern Ocean Global opened in Bergen.\n",
                      source="Tern Ocean Global offices.md")          # a new version
    c = _sig()
    assert c != b
    S._redact_document("TOA pipeline FY25.md")
    d = _sig()
    assert d not in (a, b, c)


def test_a_body_replaced_without_a_version_at_the_same_length_changes_the_signature(mem):  # noqa: F811
    """A bare `document` event (a batched `ingest`, a team-sync import) replaces a body without a
    `document_version` row. cg261's signature read only the body's LENGTH for that, so a new body
    of the same length (a name changed for another of the same length) served the old status."""
    S.ingest([{"kind": "document", "payload": {"doc_id": "Juniper notes.md",
                                               "text": "Juniper Kestrel notes\n\nKestrel Point.\n",
                                               "source": "Juniper notes.md"}}])
    a = _sig()
    S.ingest([{"kind": "document", "payload": {"doc_id": "Juniper notes.md",
                                               "text": "Juniper Tamarix notes\n\nTamarix Point.\n",
                                               "source": "Juniper notes.md"}}])
    assert _sig() != a



def test_a_change_during_the_computation_is_not_cached_under_the_signature_read_before_it(
        mem, monkeypatch):  # noqa: F811
    """The signature is read, then the computation runs. A document that arrives during the
    computation is in the result; if it is gone again by the next run (redacted), the signature is
    back to the one read before, and cg261 served a result that counted the redacted document."""
    s = S._store()
    real = SR._compute
    def compute_while_a_document_arrives(S_, s_):
        S.ingest_document("Larch memo.md", "Larch memo\n\nNothing.\n", source="Larch memo.md")
        return real(S_, s_)
    monkeypatch.setattr(SR, "_compute", compute_while_a_document_arrives)
    first = SR._status(S, s)
    monkeypatch.setattr(SR, "_compute", real)
    S._redact_document("Larch memo.md")
    again = SR._status(S, s)
    assert again.get("documents") == first.get("documents") - 1
