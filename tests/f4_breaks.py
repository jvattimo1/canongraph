"""Deliberate-break sweep for tests/test_f4_query.py: apply each mutation to canongraph/querytool.py,
run the named test, expect a FAILURE, restore. Run: python tests/f4_breaks.py"""
import subprocess
import sys

P = "canongraph/querytool.py"
BREAKS = [
    ("last-first swap removed", 'if s.count(",") == 1:', 'if False:', "test_names_match_across_spellings"),
    ("initial rule accepts any first token", "    if fa == fb:\n        return True\n    if len(fa) == 1:",
     "    if fa == fb:\n        return True\n    if True:", "test_daniel_is_not_danielle"),
    ("supersession ignored", 'return {r["record_id"] for r in rows} - dead', 'return {r["record_id"] for r in rows}',
     "test_a_newer_export_replaces_older_rows", "canongraph/tabular/records.py"),
    ("year bound not widened", "a1 = a1[:len(b1)]       #", "pass       #", "test_date_ranges_treat_a_year_as_the_whole_year"),
    ("limit not clamped", "limit = max(1, min(limit, MAX_LIMIT))", "limit = max(1, limit)", "test_results_are_bounded"),
    ("join guesses", "chosen = with_hits if len(with_hits) == 1 else []", "chosen = with_hits", "test_an_ambiguous_join_is_null_not_a_guess"),
    ("group cites dropped", "if len(g[\"_cites\"]) < CITES_PER_GROUP and r.get(\"_cite\"):", "if False:", "test_every_row_and_group_carries_a_citation"),
    ("superseded observations counted", "(\"\" if include_old else \" WHERE o.superseded_by IS NULL\")", "\"\"", "test_observations_are_current_and_cited"),
    ("strict 'is' folded like '='", 'elif op == "is":\n                hit = str(v).casefold().strip() == str(w).casefold().strip()', 'elif False:\n                hit = False', "test_strict_is_exact"),
    ("initial ambiguity unreported", "if warn:\n                    warnings.append(warn)", "if False:\n                    pass", "test_daniel_is_not_danielle"),
    ("a fanned join counts a row twice", "if rid in g[\"_rids\"]:\n                    continue", "if False:\n                    continue",
     "test_aggregates_count_base_rows_when_a_join_fans_out"),
    ("prefilter keeps the FIRST word (drops initial forms)", "return last if len(last) >= 3 and last != \"and\" else None",
     "return toks[0]", "test_punctuated_values_are_never_dropped_by_the_prefilter"),
    ("rows keep each table's own label spelling", "ck = kmap[k] = canon_label.setdefault(fk, k)", "ck = kmap[k] = k",
     "test_a_table_whose_labels_differ_only_in_punctuation_is_not_excluded"),
    ("scan cap not enforced", "cap=MAX_GROUPS_SCAN,", "cap=None,", "test_the_scan_cap_is_enforced"),
    ("older document versions listed by default", "if not old and n.get(\"superseded_by\"):", "if False:",
     "test_documents_honour_include_superseded"),
    ("empty-catalogue says nothing", "out[\"records\"] = {\"available\": False,", "out[\"records\"] = {\"available\": True,",
     "test_no_records_is_said_plainly_and_the_other_sources_still_work"),
    ("expansion off again for deal-flow schemas", "return \"business_unit\" in keys or \"opportunity\" in keys",
     "return \"business_unit\" in keys and \"opportunity\" not in keys",
     "test_expansion_is_on_for_deal_flow_schemas_without_the_env", "canongraph/tabular/expand.py"),
    ("empty result loses its columns", "    for t in picked:                      # the tables' own columns", "    for t in []:                      # the tables' own columns", "test_zero_matches_counts_zero"),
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
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "tests/test_f4_query.py", "-k", test],
                               capture_output=True, text=True)
            caught = r.returncode != 0
            print(("caught " if caught else "NOT CAUGHT ") + name)
            bad += 0 if caught else 1
        finally:
            open(path, "w").write(src)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
