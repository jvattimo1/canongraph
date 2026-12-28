"""Deliberate-break sweep for Graph 2.0 K1 (conflict classes + source authority): apply each
mutation, run the named test, expect a FAILURE, restore. Run: python tests/k1_breaks.py"""
import subprocess
import sys

C = "canongraph/conflicts/classify.py"
A = "canongraph/conflicts/authority.py"
SV = "canongraph/conflicts/service.py"
RC = "canongraph/conflicts/records.py"
QT = "canongraph/querytool.py"
AR = "canongraph/autonomy/agent_review.py"
PE = "canongraph/prose_events.py"
T = "tests/test_k1_conflict_classes.py"
TP = "tests/test_p1_prose_events.py"
DT = "canongraph/conflicts/detect.py"
TB = "tests/test_k1b_false_positives.py"
TC = "tests/test_k1c_review_fixes.py"

BREAKS = [
    ("a material gap settled by authority", C, "    if numeric and isinstance(gap, (int, float)) and gap > mg:",
     "    if False:", "test_authority_resolves_a_small_gap", T),
    ("a person's value made history by a rule", C,
     "        if cur in (0, 1) and _protected((a, b)[1 - cur]) and not _protected((a, b)[cur]):",
     "        if False:", "test_a_persons_value_is_never_made_history", T),
    ("units: millions not tried", C,
     "    for scale, word in ((1e3, \"thousands\"), (1e6, \"millions\"), (1e9, \"billions\")):",
     "    for scale, word in ((1e3, \"thousands\"),):", "test_the_same_number_in_different_units", T),
    ("restatement ignored", C, "    if ra != rb and _cue_may_restate(", "    if False and _cue_may_restate(", "test_explicit_restatement_wins", T),
    ("basis cues ignored", C, "    if ba and bb and not (ba & bb):", "    if False:",
     "test_budget_vs_actual", T),
    ("different subjects not seen", C, "    if sa and sb and sa != sb and ent not in (sa, sb)",
     "    if False and sa and sb and sa != sb and ent not in (sa, sb)", "test_two_deals_teasers", T),
    ("an edition overrides a stated period", C,
     "            and sca.get(\"period_first\") is None and scb.get(\"period_first\") is None):",
     "            ):", "test_two_editions_of_one_document", T),
    ("coverage never known", C, "    c = i.get(\"covers\")\n    if not c or not span:",
     "    c = None\n    if not c or not span:", "test_a_zero_outside_the_documents_period", T),
    ("a 0 from a more authoritative source called blank", C,
     "        if not (rr is not None and (rl is None or rr < rl)):", "        if True:",
     "test_a_blank_from_a_lower_or_equal_source", T),
    ("perimeters ignored", C, "    if \" - \" not in sheet:\n        return None",
     "    if True:\n        return None", "test_perimeters_are_different_scopes", T),
    ("series ignored", C, "    if sid and sid == ir.get(\"series_id\")", "    if False and sid",
     "test_a_series_later_edition", T),
    ("relative periods anchored blindly", C,
     "    if r.get(\"period_rel\") and lead.get(\"period_rel\"):", "    if False:",
     "test_relative_periods_of_documents", T),
    ("rounding is a disagreement", C, "    if gap <= ROUNDING:", "    if False:",
     "test_same_authority_different_values", T),
    ("a short surname slip of the first letter matches", C,
     "    if slip and (la[0] != lb[0] or", "    if slip and (False or", "test_same_person", T),
    ("initials never checked", C, "        if not any(x.startswith(ini) for x in other):\n            return None",
     "        pass", "test_same_person", T),
    ("meeting notes read as a CRM export", A,
     "    (\"meeting_notes\", r\"\\bmeeting\\b|\\bminutes\\b|\\bcall notes\\b|\\btranscript\\b|\\bnotes\\b\"),\n",
     "", "test_source_class", T),
    ("the setting ignores the log", A, "    return fold(_events(store), memory_kind(topo, store))",
     "    return fold([], memory_kind(topo, store))", "test_the_authority_setting_is_an_event", T),
    ("a reset is ignored", A, "        if p.get(\"reset\"):\n            out =", "        if False:\n            out =",
     "test_default_order_by_memory_kind", T),
    ("memory kind ignores the documents", A, "    kind = \"deal_flow\" if deal > room else \"data_room\"",
     "    kind = \"data_room\"", "test_memory_kind_from_the_schema", T),
    ("auto findings stay open", SV,
     "    return \"auto\" if c.get(\"verdict\") == \"conflict\" and c.get(\"auto\") else \"open\"",
     "    return \"open\"", "test_authority_resolution_is_visible", T),
    ("reopen ignored by the overlay", SV,
     "        elif r.get(\"resolution\") == \"reopen\":\n            status = \"open\"",
     "        elif False:\n            status = \"open\"", "test_authority_resolution_is_visible", T),
    ("a genuine finding can be reopened", SV,
     "    if resolution == \"reopen\" and not c.get(\"auto\"):", "    if False:",
     "test_reopen_is_only_for_auto", T),
    ("an old saved index is trusted", SV,
     "    return saved if isinstance(saved, dict) and saved.get(\"version\") == INDEX_VERSION else None",
     "    return saved", "test_an_index_saved_by_an_older_engine", T),
    ("record conflicts cannot be switched off", SV, "    if records_enabled():", "    if True:",
     "test_record_conflicts_can_be_switched_off", T),
    ("the slot memo never reuses", RC, "        if hit is not None and hit[0] == key:", "        if False:",
     "test_record_slots_are_classified", T),
    ("the query tool flags every multi-valued slot", QT,
     "    return {\"conflict\": (person == \"reopen\") or (genuine and person is None),",
     "    return {\"conflict\": True,", "test_record_slots_are_classified", T),
    ("a person's decision not seen by the query tool", QT,
     "        if r is not None:\n            k[\"person\"] = r.get(\"resolution\")", "        pass",
     "test_record_slots_are_classified", T),
    ("an agent may reopen", AR,
     "\"resolutions\": [r for r in RESOLUTIONS if r != \"reopen\"], \"may_apply\": hold is None}",
     "\"resolutions\": list(RESOLUTIONS), \"may_apply\": hold is None}", "test_reopen_is_only_for_auto", T),
    ("CRM-vs-prose rows not classified", PE, "        classify_conflicts(S, store, conflicts)\n",
     "", "test_crm_vs_prose_rows_carry_their_class", TP),
    ("the authority change does not refold", A, "        if has:\n            PE.refold(S)",
     "        if False:\n            PE.refold(S)", "test_crm_vs_prose_rows_carry_their_class", TP),
    # K1b
    ("a CRM row is employer evidence", C, "    if cls == \"crm_export\":\n        return False,",
     "    if False:\n        return False,", "test_employer_evidence", TB),
    ("any quote joins a person to an employer", C, "    if len(between) <= 80 and _EMPLOYS.search(between):",
     "    if True:", "test_employer_evidence", TB),
    ("the detector ignores employer evidence", DT, "    if ch[\"rel_key\"] in K1.EMPLOYER_RELS and not",
     "    if False and not", "test_a_crm_customer_or_owner_column_never_contradicts_works_at", TB),
    ("date fields ignored", C, "        if fa and fb and not (fa & fb):", "        if False:",
     "test_a_pipeline_close_date_is_not", TB),
    ("no line evidence", C, "    la, lb = _norm(a.get(\"measure_raw\")), _norm(b.get(\"measure_raw\"))\n    if la and lb and la != lb:",
     "    la, lb = _norm(a.get(\"measure_raw\")), _norm(b.get(\"measure_raw\"))\n    if False:",
     "test_an_order_of_magnitude_gap_with_different_row_labels", TB),
    ("ratio alone is evidence", C, "    if gap > mg:\n        why = line_evidence(r, lead)",
     "    why = magnitude_hint(x, y)\n    if gap > mg:\n        why = why or line_evidence(r, lead)",
     "test_a_sign_flip_between_two_management_accounts", TC),
    ("a statement mismatch is not seen", C, "    if ta and tb and ta != tb:", "    if False:",
     "test_positive_evidence_of_different_line_items", TC),
    ("a decision ignores later values", SV, "    if not new:\n        return None",
     "    return None", "test_a_new_materially_different_value_reopens", TC),
    ("any new value reopens a decision", RC, "        if all(K._rel_gap(x, d) > material_gap for d in decided):",
     "        if True:", "test_the_same_or_an_immaterial_new_value", TC),
    ("a cue beats authority", C, "    return rn <= ro", "    return True",
     "test_a_restated_cue_in_a_lower_authority_source", TC),
    ("bare target is a budget", C, "\\btargeted\\b|\\btarget of", "\\btargeted\\b|\\btarget\\b|\\btarget of",
     "test_the_target_in_diligence_text", TC),
    ("superseded across cells", C,
     "            if not (r.get(\"cell\") and lead.get(\"cell\")) or r[\"cell\"] == lead[\"cell\"]:",
     "            if True:", "test_superseded_needs_the_same_cell", TB),
    ("roles never history", C, "    if _aspect(a) in _ROLE_ASPECTS:", "    if False:",
     "test_a_role_in_a_document_years_older", TB),
]


def main():
    bad = 0
    for name, path, old, new, test, tfile in BREAKS:
        src = open(path).read()
        try:
            if old not in src:
                print("MISSING", name)
                bad += 1
                continue
            open(path, "w").write(src.replace(old, new, 1))
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider",
                                tfile, "-k", test], capture_output=True, text=True)
            caught = r.returncode != 0
            print(("caught " if caught else "NOT CAUGHT ") + name)
            bad += 0 if caught else 1
        finally:
            open(path, "w").write(src)
    print(f"{len(BREAKS) - bad}/{len(BREAKS)} caught")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
