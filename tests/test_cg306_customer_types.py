

def test_a_plural_acronym_in_brackets_glosses_a_kind_not_a_name():
    from canongraph.overview import factsheet as F
    assert F.is_segment("Third-party growers (TPGs)", "• Third-party growers (TPGs)")
    assert not F.is_segment("Larch Seeds (LS)", "• Larch Seeds (LS)")
