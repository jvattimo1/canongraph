import json
from canongraph.extract import from_bytes


def test_plain_text_round_trips_including_inner_whitespace():
    raw = "line one\n\n   indented   body\n"
    assert from_bytes(raw.encode(), "a.txt").text == raw


def test_markdown_headings_become_sections_with_offsets_that_slice():
    md = "# Title\n\nIntro body.\n\n## Details\n\nDetail body.\n"
    doc = from_bytes(md.encode(), "a.md")
    headings = [s.heading for s in doc.sections]
    assert headings == ["Title", "Details"]
    for s in doc.sections:
        assert doc.text[s.start:s.end].lstrip().startswith("#")
    assert [s.level for s in doc.sections] == [1, 2]


def test_csv_becomes_readable_rows_not_raw_commas():
    doc = from_bytes(b"name,role\nAda,eng\nGrace,eng\n", "t.csv")
    assert "Ada" in doc.text and "role" in doc.text
    assert doc.meta.get("rows") == 2


def test_tsv_is_parsed_with_tabs_not_commas():
    """`.tsv` is advertised as always-readable in the CLI help, the `ingest_file` docstring and
    `doctor`'s ready list. Parsed with the comma dialect it collapses to ONE column, and the whole
    header line becomes the label of every value — the file looks read and is not."""
    doc = from_bytes(b"name\tcity\trole\nAda\tLondon\tEngineer\n", "t.tsv")
    assert doc.meta.get("columns") == 3, f"tsv parsed with the wrong delimiter: {doc.meta!r}"
    assert doc.meta.get("rows") == 1
    assert "name: Ada" in doc.text and "city: London" in doc.text and "role: Engineer" in doc.text
    assert "name\tcity" not in doc.text


def test_a_ragged_csv_row_loses_no_cell_and_says_that_it_was_ragged():
    """`zip(header, row)` truncates to the shorter sequence, so every cell past the header's width
    vanishes from the text — unsearchable, uncitable, and with no parse_error to show for it. This
    is the exact silent-loss class the coverage machinery exists to make loud, on the Tier-0 format
    most likely to be tabular."""
    doc = from_bytes(b"a,b\n1,2,3,4\n", "r.csv")
    assert "3" in doc.text and "4" in doc.text, f"ragged cells dropped silently: {doc.text!r}"
    assert doc.meta.get("ragged_rows") == 1, f"raggedness went unclaimed: {doc.meta!r}"


def test_a_well_formed_csv_makes_no_raggedness_claim():
    doc = from_bytes(b"a,b\n1,2\n3,4\n", "ok.csv")
    assert "ragged_rows" not in doc.meta


def test_markdown_headings_inside_a_fenced_code_block_are_not_sections():
    """A `#` line inside ```/~~~ is a shell comment, not a heading. Treating it as one invents a
    section that does not exist — it moves chunk boundaries into the middle of a code block AND
    persists a `heading_path` the document never had, which a search passage then reports as a
    STRUCTURAL citation. The branch's own rule is that this metadata is read off the document,
    never generated."""
    md = ("# Install\n\nRun it:\n\n```bash\n# Download the tarball\ncurl -O x.tgz\n```\n\n"
          "## Verify\n\nCheck the checksum.\n")
    doc = from_bytes(md.encode(), "guide.md")
    assert [s.heading for s in doc.sections] == ["Install", "Verify"], \
        f"a comment inside a fenced block became a heading: {[s.heading for s in doc.sections]}"


def test_a_longer_fence_is_not_closed_by_a_shorter_run_inside_it():
    """CommonMark: the closing fence must be at least as long as the opening one. A ``` line
    inside a ```` block does not end it, so headings after it are still code."""
    md = ("# Doc\n\n````\n```\n# not a heading\n```\n````\n\n## Real\n\nBody.\n")
    doc = from_bytes(md.encode(), "nested.md")
    assert [s.heading for s in doc.sections] == ["Doc", "Real"]


def test_a_tilde_fence_hides_headings_too():
    md = "# Doc\n\n~~~\n# still code\n~~~\n\n## Real\n\nBody.\n"
    doc = from_bytes(md.encode(), "tilde.md")
    assert [s.heading for s in doc.sections] == ["Doc", "Real"]


def test_json_is_pretty_printed_so_keys_are_searchable():
    doc = from_bytes(json.dumps({"datastore": "postgres"}).encode(), "c.json")
    assert "datastore" in doc.text and "postgres" in doc.text


def test_invalid_json_degrades_to_raw_text_rather_than_failing():
    """A malformed file is still a document. Refusing it would lose content the user can see."""
    doc = from_bytes(b"{not valid json", "c.json")
    assert "not valid json" in doc.text
    assert doc.meta.get("parse_error") is not None


def test_deeply_nested_json_degrades_like_its_siblings_instead_of_escaping():
    """`extract_json` caught only (ValueError, TypeError), but deep nesting raises RecursionError,
    which escapes `from_bytes` entirely — and `ingest_file` catches only ValueError and
    ExtractorUnavailable, so the same bytes named `.yaml` degrade to raw text while `.json` takes
    the process down. Two siblings in one module cannot have different failure contracts against
    the module's own rule that a broken file is still a document."""
    deep = ("[" * 60000 + "]" * 60000).encode()
    doc = from_bytes(deep, "deep.json")
    assert doc.meta.get("parse_error") is not None
    assert doc.text.startswith("[")


def test_deeply_nested_toml_degrades_too():
    deep = ("k = " + "[" * 60000 + "]" * 60000).encode()
    doc = from_bytes(deep, "deep.toml")
    assert doc.meta.get("parse_error") is not None


def test_html_strips_tags_and_emits_heading_sections():
    html = b"<html><body><h1>Alpha</h1><p>Body one.</p><h2>Beta</h2><p>Body two.</p></body></html>"
    doc = from_bytes(html, "p.html")
    assert "Body one." in doc.text and "<p>" not in doc.text
    assert [s.heading for s in doc.sections] == ["Alpha", "Beta"]


def test_html_script_and_style_content_is_dropped():
    html = b"<html><body><script>var x=1;</script><style>p{color:red}</style><p>Real.</p></body></html>"
    doc = from_bytes(html, "p.html")
    assert "Real." in doc.text
    assert "var x" not in doc.text and "color:red" not in doc.text


def test_crlf_source_does_not_shift_section_offsets():
    """REGRESSION GUARD. The plan's original snippet normalized line endings AFTER building the
    text and recording heading offsets — so for a CRLF-sourced file every offset was computed
    against the pre-normalization length and pointed a few characters early. Silent: the text
    looked right and only the section boundaries were wrong. The extractors normalize the source
    BEFORE parsing instead. No test here exercised CRLF, which is exactly why it needed one."""
    html = (b"<html>\r\n<body>\r\n<h1>Alpha</h1>\r\n<p>Body one.</p>\r\n"
            b"<h2>Beta</h2>\r\n<p>Body two.</p>\r\n</body>\r\n</html>")
    doc = from_bytes(html, "crlf.html")
    assert [s.heading for s in doc.sections] == ["Alpha", "Beta"]
    for s in doc.sections:
        assert s.heading in doc.text[s.start:s.end], "section offset shifted by CRLF"
    assert "\r" not in doc.text

    md = b"# Title\r\n\r\nIntro.\r\n\r\n## Details\r\n\r\nBody.\r\n"
    mdoc = from_bytes(md, "crlf.md")
    assert [s.heading for s in mdoc.sections] == ["Title", "Details"]
    for s in mdoc.sections:
        assert mdoc.text[s.start:s.end].lstrip().startswith("#")
