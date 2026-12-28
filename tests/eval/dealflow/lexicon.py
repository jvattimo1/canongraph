"""Fictional vocabulary for the deal-flow world: people, firms, sponsors, descriptors, reasons.

Every surname, firm, fund, sponsor, strategic, company and codename is composed from INVENTED tokens
(names.py: seeded syllable generator, filtered against the private real-data denylist and the system
word lists, frozen in names_frozen.json). People are ordinary given names + invented surnames; none
is a real person. Generic vocabulary below (sectors, descriptors, reasons) was checked against the
same denylist. Frozen with the spec: editing this file changes the world — bump spec.yaml `version`.
"""
from __future__ import annotations

from .names import load as _load_names

_N = _load_names()
_S = _N["surnames"]
_FW = _N["firm_words"]

FUND = {"name": f"{_N['fund'][0]} Capital", "legal": f"{_N['fund'][0]} Capital Fund IV, L.P.",
        "short": _N["fund"][0], "domain": f"{_N['fund'][0].lower()}cap.com",
        "mandate": {"ev_min": 75_000_000, "ev_max": 750_000_000,
                    "text": "control buyouts of North American mid-market companies, "
                            "enterprise value $75M-$750M"}}

# our deal team: (first, invented last, title, sectors)
_TEAM = [
    ("Eleanor", "Partner", ["Healthcare"]),
    ("Graham", "Partner", ["Software", "Business Services"]),
    ("Marcus", "Partner", ["Industrials", "Infrastructure Services"]),
    ("Sofia", "Principal", ["Consumer", "Education"]),
    ("Rajiv", "Principal", ["Financial Services", "Software"]),
    ("Hannah", "Vice President", ["Healthcare"]),
    ("Owen", "Vice President", ["Industrials", "Business Services"]),
    ("Tessa", "Vice President", ["Software", "Education"]),
    ("Liam", "Associate", ["Healthcare", "Consumer"]),
    ("Priya", "Associate", ["Software", "Financial Services"]),
    ("Felix", "Associate", ["Industrials", "Infrastructure Services", "Business Services"]),
]
TEAM = []
for _i, (_first, _title, _secs) in enumerate(_TEAM):
    _last = _S[10 + _i] if _i % 4 != 0 else f"{_S[10 + _i]}-{_S[40 + _i]}"   # a few double-barrelled
    TEAM.append((_first, _last, _title, _secs, (_first[0] + "".join(p[0] for p in _last.split("-"))).upper()))

# advisory firms: (name pattern over invented words a/b, tier, focus sectors). Index matters (see below).
_FIRM_SPECS = [
    ("{a} {b}", "bulge", ["*"]), ("{a} {b}", "bulge", ["*"]), ("{a} Brothers", "bulge", ["*"]),
    ("{a} {b}", "bulge", ["*"]), ("{a} {b} & Co.", "bulge", ["*"]),
    ("{a} Securities", "mid-market", ["Healthcare", "Business Services", "Consumer"]),
    ("{a} {b}", "mid-market", ["Industrials", "Infrastructure Services"]),
    ("{a} {b}", "mid-market", ["Software", "Financial Services"]),
    ("{a} {b}", "mid-market", ["Healthcare", "Education"]),
    ("{a} {b}", "mid-market", ["Consumer", "Business Services"]),
    ("{a} {b}", "mid-market", ["Software", "Business Services"]),
    ("{a} {b}", "mid-market", ["Healthcare", "Industrials"]),
    ("{a} {b}", "mid-market", ["Financial Services", "Software"]),
    ("{a} {b}", "mid-market", ["Industrials", "Consumer"]),
    ("{a} & {b}", "mid-market", ["Healthcare", "Software"]),
    ("{a} Advisors", "mid-market", ["Business Services", "Education", "Infrastructure Services"]),
    ("{a} {b}", "mid-market", ["Industrials", "Business Services"]),
    ("{a} {b}", "mid-market", ["Consumer", "Financial Services"]),
    ("{a} {b} Advisors", "mid-market", ["Healthcare", "Business Services"]),
    ("{a} {b}", "mid-market", ["Software", "Infrastructure Services"]),
    ("{a} Point Advisors", "boutique", ["Industrials"]),
    ("{a} Lane Advisors", "boutique", ["Healthcare", "Software"]),
    ("{a} Capital Advisors", "boutique", ["Healthcare"]),
    ("{a} Street Advisory", "boutique", ["Consumer"]),
    ("{a} Gate Advisors", "boutique", ["Healthcare"]),
    ("{a} & {b}", "boutique", ["Business Services", "Financial Services"]),
    ("{a} Advisors", "boutique", ["Software"]),
    ("{a} Hill Capital", "boutique", ["Education", "Business Services"]),
    ("{a} Advisors", "boutique", ["Software"]),
    ("{a} Mews Advisors", "boutique", ["Healthcare"]),
    ("{a} Advisory", "boutique", ["Infrastructure Services", "Industrials"]),
    ("{a} {b}", "boutique", ["Consumer", "Education"]),
    ("{a} Advisors", "boutique", ["Financial Services"]),
    ("{a} Securities", "boutique", ["Industrials", "Business Services"]),
    ("{a} Advisory", "boutique", ["Healthcare", "Business Services"]),
    ("{a} Capital", "boutique", ["Consumer"]),
    ("{a} {b}", "boutique", ["Software", "Financial Services"]),
    ("{a} {b}", "boutique", ["Infrastructure Services"]),
    ("{a} Advisors", "boutique", ["Healthcare"]),
    ("{a} Row", "boutique", ["Education", "Consumer"]),
    ("{a} {b}", "boutique", ["Industrials", "Software"]),
]


def _domain(name: str) -> str:
    return "".join(c for c in name.lower().replace("&", "").replace("co.", "co") if c.isalnum()) + ".com"


FIRMS = []
for _i, (_pat, _tier, _focus) in enumerate(_FIRM_SPECS):
    _name = _pat.format(a=_FW[2 * _i], b=_FW[2 * _i + 1])
    FIRMS.append((_name, _tier, _focus, _domain(_name)))

MOVE_TARGET = 21          # boutique (HC + software) that hires three movers — multi-hop question target
# corporate events (dates are inside the period): renames keep the firm, mergers fold one into another
FIRM_RENAMES = [(18, f"{_FW[36]} & Co.", "2024-09-16"), (16, f"{_FW[32]} & Co.", "2025-05-05")]
FIRM_RENAMES = [(FIRMS[i][0], new, when, _domain(new)) for i, new, when in FIRM_RENAMES]
FIRM_MERGERS = [(FIRMS[11][0], FIRMS[1][0], "2025-03-03")]   # (acquired, acquirer, date)
PLANT_FIRMS = [24, 6, 26, 23, 22, 29, 5, 5]   # firms of the planted similar-name bankers (see world.py)

SPONSORS = [f"{w} {sfx}" for w, sfx in zip(_N["sponsors"][:20], ["Capital", "Equity", "Capital", "Equity", "Capital"] * 4)]
STRATEGICS = [f"{w} {sfx}" for w, sfx in zip(_N["strategics"][:8], ["Health", "Systems", "Industries", "Group",
                                                                     "Holdings", "Medical", "Software", "Brands"])]

FIRST_NAMES = {  # canonical -> nicknames used in mail / notes
    "Robert": ["Bob", "Rob"], "Elizabeth": ["Liz", "Beth"],
    "Katherine": ["Kate", "Katie"], "Michael": ["Mike"], "James": ["Jim", "Jamie"],
    "Thomas": ["Tom"], "Christopher": ["Chris"], "Jonathan": ["Jon"], "Alexander": ["Alex"],
    "Margaret": ["Maggie", "Meg"], "Daniel": ["Dan"], "Samuel": ["Sam"], "Patricia": ["Trish"],
    "Richard": ["Rich", "Rick"], "Andrew": ["Andy", "Drew"], "Nicholas": ["Nick"],
    "Benjamin": ["Ben"], "Joseph": ["Joe"], "Rebecca": ["Becca"], "Victoria": ["Tori"],
    "Edward": ["Ed", "Ned"], "Matthew": ["Matt"], "Jennifer": ["Jen"],
    "Anthony": ["Tony"], "Timothy": ["Tim"], "Theodore": ["Theo"], "Frederick": ["Fred"],
    "Abigail": ["Abby"], "Gregory": ["Greg"], "Philip": ["Phil"], "Susan": ["Sue"],
    "Deborah": ["Deb"], "Charles": ["Charlie"], "Oluwaseun": ["Seun"], "Aleksandra": ["Ola"],
    "Gabriela": ["Gabi"], "Mohammed": ["Mo"], "Francesca": ["Fran"], "Nathaniel": ["Nate"],
    "Priyanka": ["Pri"], "Johannes": ["Hannes"], "Cassandra": ["Cass"], "Isabel": ["Izzy"],
    "Ines": [], "Kenji": [], "Amara": [], "Diego": [], "Yusuf": [], "Leila": [], "Marta": [],
    "Rohan": [], "Sinead": [], "Tobias": [], "Wen": [], "Claire": [], "Arjun": [], "Nadia": [],
    "Hugo": [], "Ingrid": [], "Kwame": [], "Lucia": [], "Omar": [], "Paloma": [], "Ravi": [],
    "Saskia": [], "Tariq": [], "Ursula": [], "Vikram": [], "Zoe": [], "Anika": [], "Bruno": [],
    "Celeste": [], "Dmitri": [], "Esther": [], "Farah": [], "Gideon": [], "Helena": [], "Ivo": [],
    "Joanna": [], "Lorenzo": [], "Mei": [], "Nikhil": [], "Odette": [], "Pavel": [], "Rosalind": [],
}

SURNAMES = _S[60:]            # banker surnames (invented, filtered; see names.py)

# similar-name pairs planted on purpose (disambiguation questions): (canonical first, last, nickname)
SIMILAR_PAIRS = [
    (("Daniel", _S[2], "Dan"), ("Danielle", _S[2], "Dani")),
    (("Christopher", _S[3], "Chris"), ("Christine", _S[3], "Chris")),
    (("Katherine", _N["near_miss"][0][0], "Kate"), ("Katarina", _N["near_miss"][0][1], "Kat")),
    (("Thomas", _S[4], "Tom"), ("Tomas", _S[4], "Tomas")),     # same firm, MD vs VP
]
PLANTED_SURNAMES = {p[1] for pair in SIMILAR_PAIRS for p in pair}

SECTORS = {  # sector -> (weight, subsectors)
    "Healthcare": (0.23, ["HC services", "Medtech", "Life sciences tools", "Healthcare IT", "Pharma services"]),
    "Software": (0.17, ["Vertical software", "Infrastructure software", "Security software"]),
    "Business Services": (0.16, ["Outsourced services", "Testing & inspection", "Marketing services"]),
    "Industrials": (0.14, ["Engineered components", "Specialty distribution", "Industrial services"]),
    "Consumer": (0.10, ["Branded consumer", "Restaurants", "Pet"]),
    "Financial Services": (0.08, ["Insurance services", "Wealth management", "Payments"]),
    "Education": (0.06, ["K-12 services", "Workforce training"]),
    "Infrastructure Services": (0.06, ["Utility services", "Environmental services"]),
}

# what a teaser / banker email says the business does — unambiguous per subsector
DESCRIPTORS = {
    "HC services": ["a multi-state dental support organization", "an outpatient physical therapy platform",
                    "a home health and hospice provider", "a behavioral health outpatient network",
                    "a physician practice management platform in dermatology", "an ambulatory surgery center operator",
                    "a regional urgent care network", "an applied behavior analysis (ABA) therapy provider",
                    "a veterinary-adjacent specialty pharmacy services network", "a women's health practice platform"],
    "Medtech": ["a manufacturer of single-use orthopedic surgical instruments", "a developer of wound care devices",
                "a maker of patient monitoring sensors", "a contract manufacturer of catheter components",
                "a designer of dental implant systems", "a producer of respiratory care consumables"],
    "Life sciences tools": ["a provider of lab consumables for bioprocessing", "a preclinical CRO",
                            "a maker of cell culture media", "a lab instrument service and calibration business",
                            "a specialty reagents supplier"],
    "Healthcare IT": ["a revenue cycle management software and services provider", "a clinical documentation software vendor",
                      "a patient engagement platform for health systems", "a prior-authorization automation software company",
                      "a pharmacy management software provider"],
    "Pharma services": ["a clinical trial patient recruitment business", "a pharmaceutical packaging and labeling services company",
                        "a medical communications agency for pharma", "a regulatory affairs advisory firm for drug developers"],
    "Vertical software": ["a vertical software platform for property managers", "a cloud provider of field-service scheduling software",
                      "a construction project management software platform", "an agency management system for independent insurance agencies",
                      "a fleet maintenance software company", "a cloud workflow tool for dental labs"],
    "Infrastructure software": ["a data integration software vendor", "an IT asset management software company",
                                "an observability tooling company", "a backup and recovery software provider"],
    "Security software": ["an identity governance software company", "an email security vendor",
                          "a provider of industrial control-system security software"],
    "Outsourced services": ["a payroll and HR outsourcing provider", "a facility services company",
                            "a document management and records outsourcing business", "a customer contact center outsourcer"],
    "Testing & inspection": ["a materials testing laboratory network", "an elevator inspection services company",
                             "an environmental testing lab business", "a fire and life safety inspection provider"],
    "Marketing services": ["a performance marketing agency", "a promotional products distributor",
                           "a B2B events and trade-show services company"],
    "Engineered components": ["a manufacturer of precision bearings", "a maker of custom hydraulic cylinders",
                              "a producer of engineered seals and gaskets", "a manufacturer of industrial filtration components"],
    "Specialty distribution": ["a distributor of MRO fasteners", "a specialty chemicals distributor",
                               "an electrical components distributor", "a distributor of food-service packaging"],
    "Industrial services": ["an industrial cleaning services company", "a crane rental and rigging business",
                            "a pump repair and field services provider"],
    "Branded consumer": ["a premium outdoor apparel brand", "a better-for-you snack brand", "a home fragrance brand",
                         "a craft beverage company"],
    "Restaurants": ["a fast-casual restaurant franchisor", "a regional pizza chain", "a coffee franchise system"],
    "Pet": ["a pet supplement brand", "a pet grooming franchise", "a premium pet food co-manufacturer"],
    "Insurance services": ["a specialty insurance claims administrator", "an insurance premium audit services firm",
                           "a managing general agent for small commercial lines"],
    "Wealth management": ["a registered investment adviser aggregator", "a retirement plan administration business"],
    "Payments": ["a B2B payments software and processing company", "a merchant acquiring ISO for restaurants"],
    "K-12 services": ["a special education staffing provider", "a K-12 tutoring services company",
                      "a school transportation services business"],
    "Workforce training": ["a corporate compliance training provider", "a skilled trades training school operator",
                           "a nursing certification training company"],
    "Utility services": ["a utility locating services company", "a vegetation management services provider",
                         "a meter installation services business"],
    "Environmental services": ["a hazardous waste services company", "a stormwater compliance services provider",
                               "an industrial wastewater treatment services business"],
}

COMPANY_WORDS_A = _N["company_stems"]
COMPANY_WORDS_SUB = {   # healthcare names follow the subsector (a software vendor is not a "Therapy Group")
    "HC services": ["Health", "Care", "Medical Group", "Therapy Group", "Clinics"],
    "Medtech": ["Medical", "Surgical", "Devices", "Medical Products"],
    "Life sciences tools": ["Biosciences", "Life Sciences", "Labs", "Bio"],
    "Healthcare IT": ["Health Systems", "Health Technologies", "Health Data", "Clinical Software"],
    "Pharma services": ["Clinical", "Pharma Services", "Research", "Bio Services"],
}
COMPANY_WORDS_B = {
    "Healthcare": ["Health", "Care","Medical", "Therapy Group", "Clinical", "Biosciences", "Diagnostics"],
    "Software": ["Software", "Systems", "Labs", "Technologies", "Cloud", "Data"],
    "Business Services": ["Services", "Solutions", "Group"],
    "Industrials": ["Industries", "Manufacturing", "Components", "Supply", "Engineering"],
    "Consumer": ["Brands", "Foods", "Goods", "Co."],
    "Financial Services": ["Financial", "Advisors", "Payments", "Risk Services"],
    "Education": ["Learning", "Academy", "Education", "Training"],
    "Infrastructure Services": ["Utility Services", "Environmental", "Field Services", "Infrastructure"],
}

CODENAME_WORDS = _N["codenames"]

# pass / loss reasons: key -> (CRM picklist label, phrases prose may use for it)
REASONS = {
    "valuation": ("Valuation", ["valuation", "price expectations", "the multiple", "too expensive", "seller's price talk"]),
    "size_small": ("Size", ["too small", "below our size range", "sub-scale", "EBITDA too small for the fund"]),
    "size_large": ("Size", ["too large for the fund", "equity check above our limit", "above our size range"]),
    "mandate_fit": ("Sector/Mandate", ["outside our mandate", "not a fit with our sector focus", "business model outside the strategy"]),
    "customer_concentration": ("Customer Concentration", ["customer concentration", "top customer dependency", "one customer is too much of revenue"]),
    "management": ("Management", ["management team concerns", "weak management bench", "CEO succession risk"]),
    "market_dynamics": ("Market", ["competitive intensity", "market headwinds", "commoditizing end market"]),
    "cyclicality": ("Market", ["cyclicality", "exposure to the housing/industrial cycle", "cyclical end markets"]),
    "regulatory": ("Regulatory", ["reimbursement risk", "regulatory exposure", "pending rule changes"]),
    "quality_of_earnings": ("Quality of Earnings", ["quality of earnings", "add-backs we could not get comfortable with", "QoE issues"]),
    "growth": ("Growth", ["growth has stalled", "low organic growth", "decelerating growth"]),
    "carve_out": ("Other", ["carve-out complexity", "standalone cost and TSA risk", "separation complexity"]),
    "outbid": ("Lost - Price", ["outbid", "another bidder came in higher", "lost on price"]),
    "lost_strategic": ("Lost - Other", ["lost to a strategic buyer", "a strategic acquirer won"]),
    "seller_withdrew": ("Withdrawn", ["seller pulled the process", "process was pulled", "owners decided not to sell"]),
}
PASS_REASONS = ["valuation", "size_small", "size_large", "mandate_fit", "customer_concentration", "management",
                "market_dynamics", "cyclicality", "regulatory", "quality_of_earnings", "growth", "carve_out"]
REASON_LABEL = {  # how a human / grader names each reason key
    "valuation": "valuation / price", "size_small": "too small", "size_large": "too large",
    "mandate_fit": "outside mandate / sector fit", "customer_concentration": "customer concentration",
    "management": "management concerns", "market_dynamics": "market / competitive dynamics",
    "cyclicality": "cyclicality", "regulatory": "regulatory / reimbursement risk",
    "quality_of_earnings": "quality of earnings", "growth": "weak growth", "carve_out": "carve-out complexity",
    "outbid": "outbid on price", "lost_strategic": "lost to a strategic buyer", "seller_withdrew": "seller withdrew",
}

# how analysts typed sector into the CRM (noisy labels per true subsector)
CRM_SECTOR_LABELS = {
    "HC services": ["Healthcare", "HC Services", "Healthcare Services", "HC", "Healthcare - Services"],
    "Medtech": ["Medtech", "MedTech", "Med Device", "Healthcare", "Medical Devices"],
    "Life sciences tools": ["Life Sciences", "LS Tools", "Healthcare", "Life Sci"],
    "Healthcare IT": ["Healthcare IT", "HCIT", "Health Tech", "Healthcare", "Software"],
    "Pharma services": ["Pharma Services", "Healthcare", "Life Sciences", "Pharma Svcs"],
    "Vertical software": ["Software", "Vert. Software", "Tech", "Vertical Software"],
    "Infrastructure software": ["Software", "Tech", "Infra Software"],
    "Security software": ["Software", "Cyber", "Security"],
    "Outsourced services": ["Business Services", "BSS", "Bus. Services"],
    "Testing & inspection": ["Business Services", "TIC", "Testing & Inspection"],
    "Marketing services": ["Business Services", "Marketing Svcs", "BSS"],
    "Engineered components": ["Industrials", "Industrial", "Manufacturing"],
    "Specialty distribution": ["Industrials", "Distribution", "Industrial Distribution"],
    "Industrial services": ["Industrials", "Industrial Services", "Industrial"],
    "Branded consumer": ["Consumer", "Consumer Products", "CPG"],
    "Restaurants": ["Consumer", "Restaurants", "F&B"],
    "Pet": ["Consumer", "Pet", "Consumer Products"],
    "Insurance services": ["Financial Services", "FinServ", "Insurance"],
    "Wealth management": ["Financial Services", "Wealth", "FIG"],
    "Payments": ["Financial Services", "Fintech", "Payments"],
    "K-12 services": ["Education", "Edu", "K-12"],
    "Workforce training": ["Education", "Training", "Edu"],
    "Utility services": ["Infrastructure Services", "Infrastructure", "Utility Services"],
    "Environmental services": ["Infrastructure Services", "Environmental", "Env. Services"],
}
# a CRM label -> the sector it names (None = ambiguous on its own, e.g. "Tech")
CRM_LABEL_SECTOR = {}
for _sub, _labels in CRM_SECTOR_LABELS.items():
    for _l in _labels:
        CRM_LABEL_SECTOR.setdefault(_l, set()).add(_sub)
# deliberate cross-sector mislabels used for CRM-vs-teaser conflicts: subsector -> wrong CRM label
CRM_MISLABEL = {
    "Healthcare IT": "Software", "Pharma services": "Business Services", "HC services": "Business Services",
    "Testing & inspection": "Industrials", "Industrial services": "Business Services",
    "Payments": "Software", "Workforce training": "Business Services", "Environmental services": "Industrials",
    "Vertical software": "Business Services", "Specialty distribution": "Business Services",
    "Medtech": "Industrials", "Utility services": "Industrials",
}
LABEL_TO_SECTOR = {  # a CRM label's sector (for scoring conflicts)
    "Healthcare": "Healthcare", "HC Services": "Healthcare", "Healthcare Services": "Healthcare", "HC": "Healthcare",
    "Healthcare - Services": "Healthcare", "Medtech": "Healthcare", "MedTech": "Healthcare", "Med Device": "Healthcare",
    "Medical Devices": "Healthcare", "Life Sciences": "Healthcare", "LS Tools": "Healthcare", "Life Sci": "Healthcare",
    "Healthcare IT": "Healthcare", "HCIT": "Healthcare", "Health Tech": "Healthcare", "Pharma Services": "Healthcare",
    "Pharma Svcs": "Healthcare",
    "Software": "Software", "Vert. Software": "Software", "Tech": "Software", "Vertical Software": "Software",
    "Infra Software": "Software", "Cyber": "Software", "Security": "Software",
    "Business Services": "Business Services", "BSS": "Business Services", "Bus. Services": "Business Services",
    "TIC": "Business Services", "Testing & Inspection": "Business Services", "Marketing Svcs": "Business Services",
    "Industrials": "Industrials", "Industrial": "Industrials", "Manufacturing": "Industrials",
    "Distribution": "Industrials", "Industrial Distribution": "Industrials", "Industrial Services": "Industrials",
    "Consumer": "Consumer", "Consumer Products": "Consumer", "CPG": "Consumer", "Restaurants": "Consumer",
    "F&B": "Consumer", "Pet": "Consumer",
    "Financial Services": "Financial Services", "FinServ": "Financial Services", "Insurance": "Financial Services",
    "Wealth": "Financial Services", "FIG": "Financial Services", "Fintech": "Financial Services",
    "Payments": "Financial Services",
    "Education": "Education", "Edu": "Education", "K-12": "Education", "Training": "Education",
    "Infrastructure Services": "Infrastructure Services", "Infrastructure": "Infrastructure Services",
    "Utility Services": "Infrastructure Services", "Environmental": "Infrastructure Services",
    "Env. Services": "Infrastructure Services",
}

REGIONS = ["Southeast", "Midwest", "Texas", "Mid-Atlantic", "Northeast", "Pacific Northwest", "Mountain West",
           "California", "Ohio Valley", "Florida", "Carolinas", "Great Lakes", "national"]
