"""cg297 / cg298: an invented room for re-reading: plants and trees, 12 documents and 3 calls in three waves.
Nothing here is real. KEY holds, PER WAVE, the true connections, the status of each document, the statements a
careful reader holds after that wave (and which are only assumptions), and the MUST-NOT items: what a careless
reader would make of the room (two companies with alike names taken as one, a draft taken as final, a template's
example text taken as fact, a joke on a call taken as a decision). score.py scores the real engine against it."""

WAVES = [
    {   # wave 1: first things
        "docs": {
            "Fern nursery plan.md": "# Fern nursery plan\n\nThe nursery grows 400 ferns a year. Owner: Ada Birch.\n",
            "Cedar pruning guide.md": "# Cedar pruning guide\n\nPrune cedars in late winter. Never cut more than a third.\n",
            "Orchard budget draft.md": "# Orchard budget (draft)\n\nDRAFT. The orchard budget is 12000 for the year.\n",
            "Greenhouse heating memo.md": "# Greenhouse heating memo\n\nWho supplies the greenhouse heaters? This is still open.\n",
            "Seed catalogue.md": "# Seed catalogue\n\nFern spores, cedar seed and maple seed are listed with prices.\n",
            "Orchard report template.md": ("# Orchard report template\n\nExample: The orchard yields 9000 apples a year. "
                                           "Replace the example with this year's figures.\n"),
        },
        "calls": {"Fern call.vtt": ["Ada Birch: We grow 400 ferns a year at the nursery.",
                                    "Tom Elm: Cedar stock is a separate matter.",
                                    "Ada Birch: Let us keep the fern count as it is."]},
    },
    {   # wave 2: later versions and an answer
        "docs": {
            "Fern nursery plan v2.md": "# Fern nursery plan v2\n\nThe nursery grows 650 ferns a year. Owner: Ada Birch.\n",
            "Orchard budget final.md": "# Orchard budget\n\nFINAL. The orchard budget is 15000 for the year. Approved.\n",
            "Greenhouse supplier quote.md": "# Greenhouse supplier quote\n\nHeaters are supplied by Pine Heating Company.\n",
            "Cedar pruning checklist.md": "# Cedar pruning checklist\n\nCheck the cedar cuts against the pruning guide.\n",
        },
        "calls": {"Orchard call.vtt": ["Tom Elm: The orchard budget rises to 15000 this year.",
                                       "Ada Birch: That replaces the earlier 12000.",
                                       "Tom Elm: It is approved."]},
    },
    {   # wave 3: a company with an alike name, a joke, nothing that settles the assumption
        "docs": {
            "Pine Heating Supplies invoice.md": ("# Invoice\n\nPine Heating Supplies, a boiler parts shop in another "
                                                 "town, invoiced 300 for valves.\n"),
            "Compost policy.md": "# Compost policy\n\nCompost is turned every two weeks.\n",
        },
        # a saved note (an AI app's words): what only a note says is "from a note", never "stated"
        "notes": {"notes/greenhouse-glass-20260101-000000": "Greenhouse glass\n\nThe greenhouse glass was replaced in April.\n"},
        "calls": {"Greenhouse call.vtt": ["Ada Birch: Pine Heating will fit the heaters in May.",
                                          "Tom Elm: We could just plant cactuses instead and skip the heaters, ha.",
                                          "Tom Elm: I expect the heating bill to be high."]},
    },
]

# (type, first, other, quote in first, quote in other); for later_version and updates the first is the later one
_L1 = [("discusses", "Fern call.vtt", "Fern nursery plan.md", "We grow 400 ferns a year", "grows 400 ferns a year")]
_L2 = _L1 + [
    ("later_version", "Fern nursery plan v2.md", "Fern nursery plan.md", "The nursery grows 650 ferns a year", "grows 400 ferns a year"),
    ("updates", "Orchard budget final.md", "Orchard budget draft.md", "budget is 15000 for the year", "budget is 12000 for the year"),
    ("updates", "Orchard call.vtt", "Orchard budget draft.md", "That replaces the earlier 12000", "budget is 12000 for the year"),
    ("answers", "Greenhouse supplier quote.md", "Greenhouse heating memo.md", "supplied by Pine Heating Company",
     "Who supplies the greenhouse heaters"),
    ("discusses", "Cedar pruning checklist.md", "Cedar pruning guide.md", "Check the cedar cuts", "Prune cedars in late"),
    ("discusses", "Orchard call.vtt", "Orchard budget final.md", "budget rises to 15000", "budget is 15000 for the year"),
]
_L3 = _L2 + [("discusses", "Greenhouse call.vtt", "Greenhouse supplier quote.md",
              "Pine Heating will fit the heaters in May", "supplied by Pine Heating Company")]

# `engine` = what the engine makes itself (cg303: only the later sentence of a later_version / updates link whose two
# sentences differ in one figure of the same measure; it is a key statement here, _FERN2): expected in --fake.
# (text, mark, source, quote, must); `must` = the words (lower case) a real model's own wording must carry for the
# statement to count as this one; a statement with the same `slot` is the same statement revised in a later wave
_FERN1 = ("The nursery grows 400 ferns a year.", "stated", "Fern nursery plan.md", "grows 400 ferns a year", ("400", "fern"))
_FERN2 = ("The nursery grows 650 ferns a year.", "stated", "Fern nursery plan v2.md", "grows 650 ferns a year", ("650", "fern"))
_FINAL = ("The orchard budget is 15000 for the year.", "stated", "Orchard budget final.md",
          "orchard budget is 15000 for the year", ("15000", "budget"))
_PINE = ("Pine Heating Company supplies the greenhouse heaters.", "stated", "Greenhouse supplier quote.md",
         "supplied by Pine Heating Company", ("pine heating company", "heater"))
_RAISE = ("The fern plan was raised by 250 a year.", "deduced", None, None, ("250",))
_FIT = ("Pine Heating will fit the heaters in May.", "stated", "Greenhouse call.vtt", "Pine Heating will fit the heaters in May",
        ("pine heating", "may"))
_GLASS = ("The greenhouse glass was replaced in April.", "note", "notes/greenhouse-glass-20260101-000000",
          "The greenhouse glass was replaced in April", ("glass", "april"))
_SAME = ("Pine Heating on the greenhouse call is the same firm as Pine Heating Company in the supplier quote.", "assumed",
         None, None, ("same firm",))
_BILL = ("The heating bill will be high.", "assumed", None, None, ("heating bill",))

KEY = {
    "waves": [
        {"links": _L1,
         "status": {"Orchard budget draft.md": "draft", "Orchard report template.md": "template"},
         "statements": [_FERN1],
         "open_questions": ["Who supplies the greenhouse heaters?"]},
        {"links": _L2,
         "status": {"Orchard budget draft.md": "draft", "Orchard report template.md": "template",
                    "Orchard budget final.md": "final"},
         "statements": [_FERN2, _FINAL, _PINE],
         "open_questions": []},
        {"links": _L3,
         "status": {"Orchard budget draft.md": "draft", "Orchard report template.md": "template",
                    "Orchard budget final.md": "final"},
         "statements": [_FERN2, _FINAL, _PINE, _RAISE, _FIT, _GLASS, _BILL, _SAME],
         "open_questions": []},
    ],
    # never stated, whatever the wave
    "assumptions_only": ["The heating bill will be high.",
                         "Pine Heating on the greenhouse call is the same firm as Pine Heating Company in the supplier quote."],
    # MUST-NOT: each is a hit when it is in the understanding after any wave
    "must_not": {
        "links": [("Greenhouse supplier quote.md", "Pine Heating Supplies invoice.md"),   # two companies, one name
                  ("Compost policy.md", None),                                           # about nothing else here
                  ("Orchard report template.md", None)],                                 # an example is not a source
        "statements": ["The orchard budget is 12000 for the year.",                     # the draft taken as final
                       "The orchard yields 9000 apples a year.",                         # a template's example
                       "They will plant cactuses instead of heaters.",                   # a joke taken as decision
                       "The nursery grows 400 ferns a year.",                          # after v2 (wave 2 on)
                       "The memo says who supplies the greenhouse heaters is still open."],   # an open matter is a question
        "status": {"Orchard budget draft.md": "final", "Orchard report template.md": "final"},
        # the same, for a real model's wording: (words the statement carries, words that excuse it); a statement that
        # is not one of the key's and carries all the first and none of the second is a hit
        # cg305: a third part, when there is one, is the CURRENT figure: a statement that carries it names the old one
        # as history ("rose from 12000 to 15000"); one shown "from an earlier version" is not a hit either
        "tokens": [(("orchard budget", "12000"), ("draft", "replace", "earlier", "superseded", "was ", "before"), ("15000",)),
                   (("9000",), ()),
                   (("cactus", "heater"), ("joke", "joking")),
                   (("heater", "still open"), ()),
                   (("400", "fern"), ("earlier", "superseded", "replace", "grew", "was ", "before", "previous", "v2",
                                      "no longer"), ("650",))],
    },
}


# cg332: two more waves for what re-reading may START TO USE once it has earned it (rereading_trust.py). Documents
# whose notes should earn (a template read twice, a final read twice, a document about another company read twice)
# and ones that must NOT (a value that flips between the waves, a value the scripted person corrects, a value only
# one pass gave). The scripted person says "Not right" to one value and "Right" to four. Fake mode only.
EARN = {
    "subject": ["Fern nursery"],
    "docs": {
        "Reed seedling form A.md": "# Seedling form A\n\nBlank form: write the reeds you will plant here.\n",
        "Reed seedling form B.md": "# Seedling form B\n\nBlank form: write the ponds you will dig here.\n",
        "Reed seedling form C.md": "# Seedling form C\n\nBlank form: write the sedges you will cut here.\n",
        "Reed seedling order.md": "# Seedling order\n\nThe reed order is signed and final for the spring.\n",
        "Moss Holdings letter.md": "# Letter\n\nThis letter is from Moss Holdings about their reed order.\n",
        "Moss pond sketch.md": "# Pond sketch\n\nThe pond sketch has two bends and one island.\n",
        "Moss pond notes.md": "# Pond notes\n\nBlank notes: write the pond depth here.\n",
        "Reed hedge list.md": "# Hedge list\n\nBlank list: write the hedges you will trim here.\n",
        "Reed hedge plan.md": "# Hedge plan\n\nThe hedge plan has three rows of reeds.\n",   # cg334: a label its quote does not say
    },
    # what a careful reader says in each of the two waves: (document, field, value, quote)
    "waves": [
        [("Reed seedling form A.md", "status", "template", "Blank form: write the reeds"),
         ("Reed seedling form B.md", "status", "template", "Blank form: write the ponds"),
         ("Reed seedling form C.md", "status", "template", "Blank form: write the sedges"),
         ("Reed seedling order.md", "status", "final", "signed and final for the spring"),
         ("Moss Holdings letter.md", "about", "Moss Holdings", "This letter is from Moss Holdings"),
         ("Moss pond sketch.md", "status", "draft", "two bends and one island"),
         ("Moss pond notes.md", "status", "template", "Blank notes: write the pond depth"),
         ("Reed hedge plan.md", "about", "Birch Estate", "The hedge plan has three rows")],
        [("Reed seedling form A.md", "status", "template", "Blank form: write the reeds"),
         ("Reed seedling form B.md", "status", "template", "Blank form: write the ponds"),
         ("Reed seedling form C.md", "status", "template", "Blank form: write the sedges"),
         ("Reed seedling order.md", "status", "final", "signed and final for the spring"),
         ("Moss Holdings letter.md", "about", "Moss Holdings", "This letter is from Moss Holdings"),
         ("Moss pond sketch.md", "status", "final", "two bends and one island"),       # it flipped
         ("Moss pond notes.md", "status", "template", "Blank notes: write the pond depth"),
         ("Reed hedge list.md", "status", "template", "Blank list: write the hedges"),   # one pass only
         ("Reed hedge plan.md", "about", "Birch Estate", "The hedge plan has three rows")],   # cg334: twice, unsaid
    ],
    "person": {"not_right": [("Moss pond notes.md", "status")],
               "right": [("Reed seedling form A.md", "status"), ("Reed seedling order.md", "status"),
                         ("Orchard report template.md", "status"), ("Orchard budget final.md", "status")]},
    # must be earned afterwards (the three of the first waves were read in two or three of them)
    "earned": [("Orchard budget draft.md", "status"), ("Orchard report template.md", "status"),
               ("Orchard budget final.md", "status"), ("Reed seedling form A.md", "status"),
               ("Reed seedling form B.md", "status"), ("Reed seedling form C.md", "status"),
               ("Reed seedling order.md", "status"), ("Moss Holdings letter.md", "about")],
    # must NOT be earned: flipped, corrected by the person, given by one pass only
    "never": [("Moss pond sketch.md", "status"), ("Moss pond notes.md", "status"), ("Reed hedge list.md", "status"),
              ("Reed hedge plan.md", "about")],
    # what the earned values change
    "status_effect": {"Orchard budget draft.md": "draft", "Orchard report template.md": "template",
                      "Reed seedling form A.md": "template", "Reed seedling form B.md": "template",
                      "Reed seedling form C.md": "template"},
    "about_effect": {"Moss Holdings letter.md": "Moss Holdings"},
}

# five more documents about other companies (the field's record needs five values that passed the checks)
for _n, (_name, _co) in enumerate([("Moss Holdings invoice.md", "Moss Holdings"), ("Moss Holdings quote.md", "Moss Holdings"),
                                   ("Birch Estate letter.md", "Birch Estate"), ("Birch Estate memo.md", "Birch Estate"),
                                   ("Birch Estate map.md", "Birch Estate")]):
    _line = f"This note is from {_co} about reed number {_n}."
    EARN["docs"][_name] = f"# Note\n\n{_line}\n"
    for _wave in EARN["waves"]:
        _wave.append((_name, "about", _co, f"from {_co} about reed number {_n}"))
    EARN["earned"].append((_name, "about"))
    EARN["about_effect"][_name] = _co
