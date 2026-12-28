"""Deliberate-break sweep for tests/test_p1_prose_events.py: apply each mutation, run the named test,
expect a FAILURE, restore. Run: python tests/p1_breaks.py"""
import subprocess
import sys

P = "canongraph/prose_events.py"
BREAKS = [
    ("quotes need not be verbatim", "            if sp is None or len(x[\"q\"]) > MAX_QUOTE * 2:\n                bump(\"quote_not_verbatim\")\n                if f in kd[\"required\"]:",
     "            if False:\n                bump(\"quote_not_verbatim\")\n                if f in kd[\"required\"]:", "test_deterministic_checks_drop_bad_events"),
    ("off-vocabulary reasons accepted", "                    if key not in sc[\"reasons\"]:", "                    if False:", "test_deterministic_checks_drop_bad_events"),
    ("a deal the document never names is kept", "if f == \"deal\" and not _in_text(text, x[\"v\"]):", "if False:", "test_deterministic_checks_drop_bad_events"),
    ("a person not in his own quote is kept", "            if ftype in (\"person\", \"org\") and not _in_text(x[\"q\"], x[\"v\"]) \\\n                    and not _name_in_quote(x[\"v\"], x[\"q\"]):",
     "            if False:", "test_deterministic_checks_drop_bad_events"),
    ("verifier 'no' ignored", "        if v is False:\n            bad.add", "        if False:\n            bad.add", "test_the_verifier_removes_a_field"),
    ("a missing verdict is treated as yes", "        if v is None:\n            return None", "        if v is None:\n            continue", "test_a_verifier_outage"),
    ("answers are not cached", "                    if cs is not None and not dry_run:\n                        cs.cache_put", "                    if False:\n                        cs.cache_put", "test_it_is_idempotent"),
    ("consent not checked", "    if not st.get(\"enabled\"):\n        return False, \"the curator is off\"\n    if st.get(\"events\"", "    if False:\n        return False, \"the curator is off\"\n    if st.get(\"events\"", "test_consent_is_required"),
    ("the events switch ignored", "    if st.get(\"events\", True) is False:", "    if False:", "test_consent_is_required"),
    ("an initial that fits two people is guessed", "            if len(hits) == 1:\n                return self.people[hits[0]], kind", "            if len(hits) >= 1:\n                return self.people[hits[0]], kind", "test_an_initial_that_fits_two_people"),
    ("CRM conflicts not recorded", "            if pdec and cs and cs != pdec:", "            if False:", "test_crm_vs_prose_disagreements"),
    ("the OLDEST decision wins", "            last = decs[-1]\n            dec = last", "            last = decs[0]\n            dec = last", "test_a_newer_document_supersedes"),
    ("event identities collide across documents", "rec[\"identity\"] = f\"ev:{e['type']}:{e['doc']}:{e['n']}\"", "rec[\"identity\"] = f\"ev:{e['type']}:{e['n']}\"", "test_a_newer_document_supersedes"),
    ("a document's other tables are overwritten", "        out_tabs = [t for t in existing.get(\"tables\") or [] if not str(t.get(\"sql_name\", \"\")).startswith(EV_PREFIX)]",
     "        out_tabs = []", "test_other_tables_of_a_document_survive"),
    ("dry run writes", "            if write and not dry_run:", "            if write:", "test_dry_run_writes_nothing"),
    ("no event schema => still runs", "    name = schema_name(S)\n    if not name:\n        return {\"ran\": False, \"reason\": \"this memory declares", "    name = schema_name(S) or 'deal_flow'\n    if not name:\n        return {\"ran\": False, \"reason\": \"this memory declares", "test_a_memory_without_a_deal_schema"),
    ("raw phrase dropped from the view", "                v[\"Reason (raw)\"] = \"; \".join(dict.fromkeys(raws))[:380]", "                pass", "test_the_deal_view_resolves_names_and_keeps_the_raw_phrase"),
    # fix round 1
    ("redaction leaves other documents' ev rows", "            if len(recs) != len(t.get(\"records\") or []):\n                changed = True",
     "            if False:\n                changed = True", "test_redacting_an_email_removes_every_derived_trace"),
    ("redaction keeps CRM cells in view / conflict rows", "            for eid, payload in redaction_plan(doc_id, erows).items():",
     "            for eid, payload in {}.items():", "test_the_store_purge_alone_holds", "canongraph/backends/sqlite_log_store.py"),
    ("the cache keeps a redacted document's quotes", "            n = c.execute(\"DELETE FROM link_cache WHERE kind = 'events' AND subject = ?\", (doc_id,)).rowcount",
     "            n = 0", "test_redacting_an_email_removes_every_derived_trace"),
    ("the write does not re-check liveness", "        docs = {k: v for k, v in docs.items() if k in live}\n        cached = {k: v for k, v in cached.items() if k in live}",
     "        pass", "test_the_write_holds_the_store_lock"),
    ("the write runs without the store lock", "    with store.write_lock():\n        live = _live(store, docs)",
     "    if True:\n        live = _live(store, docs)", "test_the_write_holds_the_store_lock"),
    ("an alias resolves outside its firm", "            scoped = {a[\"full\"] for a in items if (doc and a[\"doc\"] == doc) or (fk and a[\"firm\"] == fk)}",
     "            scoped = {a[\"full\"] for a in items}", "test_a_nickname_alias_is_scoped_to_its_firm"),
    ("an alias naming two people is merged", "            if len(scoped) > 1 or len({a[\"full\"] for a in items}) > 1:",
     "            if len(scoped) > 1 and False:", "test_an_alias_that_names_two_people_is_ambiguous"),
    ("a bare codename is a second deal", "    k = _DEAL_SUFFIX.sub(\"\", _DEAL_PREFIX.sub(\"\", n)).strip()", "    k = n",
     "test_a_bare_codename_and_project_codename_are_one_deal"),
    ("only 'Project' CRM deals are registered", "            if deal:                                  # any deal naming",
     "            if deal and deal.startswith('Project'):                                  # any deal naming",
     "test_a_crm_that_names_deals_by_company"),
    ("the CRM sectors are in the cache key", "    key = cache_key(doc, schema_sig(name), model, vmodel)",
     "    key = cache_key(doc, _legacy_sig(name, legacy_sectors or ()), model, vmodel)", "test_a_new_crm_sector_does_not_invalidate"),
    ("a narrower run clears the other documents' rows", "                    if d[\"doc_id\"] not in cached:\n                        hit = cache_lookup",
     "                    if False:\n                        hit = cache_lookup", "test_a_narrower_run_keeps"),
    ("changed document not re-read (cache key ignores the text)", "return \"ev:\" + L._sha(doc[\"hash\"], doc[\"source\"],", "return \"ev:\" + L._sha(doc[\"source\"],", "test_a_changed_document_is_read_again"),
]


def main():
    bad = 0
    for item in BREAKS:
        name, old, new, test = item[:4]
        path = item[4] if len(item) > 4 else P
        src = open(path).read()
        try:
            if old not in src:
                print("MISSING", name)
                bad += 1
                continue
            open(path, "w").write(src.replace(old, new, 1))
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "tests/test_p1_prose_events.py", "-k", test],
                               capture_output=True, text=True)
            caught = r.returncode != 0
            print(("caught " if caught else "NOT CAUGHT ") + name)
            bad += 0 if caught else 1
        finally:
            open(path, "w").write(src)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
