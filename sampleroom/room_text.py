"""cg209 - words for the invented data room: filler paragraphs with no figures, names or systems in
them (so nothing in the filler can be taken for a fact), drawn from a fixed seed."""
import random

_SUBJ = ["The business", "The company", "Management", "The operations team", "The engineering group",
         "The plants", "The commercial team", "The quality function", "The supply chain organisation",
         "The product development group", "The after-sales organisation", "The purchasing team"]
_VERB = ["has continued to", "is working to", "aims to", "has been able to", "intends to",
         "has invested in order to", "is well placed to", "has set itself the task to"]
_ACT = ["strengthen long-term relationships with its main machine builders",
        "shorten delivery times for standard pump and valve families",
        "raise the share of products built to customer-specific designs",
        "reduce scrap and rework across its machining lines",
        "extend its service offering to installed equipment in the field",
        "qualify additional sources for critical castings and forgings",
        "adopt more efficient test benches for finished assemblies",
        "improve the energy efficiency of its hydraulic components",
        "standardise engineering change handling across all plants",
        "develop electro-hydraulic products for electrified machinery",
        "make better use of production data in planning and maintenance",
        "train skilled machinists and technicians in its own academy",
        "bring new product variants to series production faster",
        "balance capacity between its plants as demand shifts",
        "improve the predictability of its order backlog"]
_TAIL = ["which management regards as a durable advantage", "in line with the plan agreed with the owner",
         "a point customers raised repeatedly in interviews", "supported by a stable and experienced workforce",
         "although progress differs between plants", "with the full support of the works councils",
         "as described in more detail later in this document", "and this has been reviewed by the board",
         "which is typical for the industry", "without compromising on safety or quality"]
_MKT = ["Demand for mobile hydraulics follows investment cycles in construction and agricultural machinery.",
        "Machine builders increasingly ask suppliers for integrated pump and valve packages.",
        "Replacement demand from the installed base gives the aftermarket a steadier profile than new machines.",
        "Regulation on exhaust limits and noise is pushing customers towards more efficient hydraulic circuits.",
        "Competitors range from global full-line suppliers to regional specialists.",
        "Lead times for raw materials have normalised, though prices remain volatile.",
        "Electrification creates demand for compact pumps that work with variable-speed drives.",
        "Customers value reliability in the field more than the lowest purchase price.",
        "Rental fleets are an important end market for standard valves and pumps.",
        "Qualification of a new supplier by a machine builder typically takes more than a year."]


def sentence(rng: random.Random) -> str:
    if rng.random() < 0.28:
        return rng.choice(_MKT)
    return f"{rng.choice(_SUBJ)} {rng.choice(_VERB)} {rng.choice(_ACT)}, {rng.choice(_TAIL)}."


def paragraph(rng: random.Random, n: int = 6) -> str:
    out, seen = [], set()
    while len(out) < n:
        s = sentence(rng)
        if s not in seen:
            seen.add(s)
            out.append(s)
    return " ".join(out)


def paragraphs(rng: random.Random, count: int, n: int = 6):
    return [paragraph(rng, n) for _ in range(count)]
