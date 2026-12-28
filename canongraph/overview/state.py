"""cg228 items 2 and 3 - the STATE of a site or a system: in use today, closed or planned.

Words only (English, German, French) and dates; no model. Used by `sites.find` (a site table's
status / opened / closed columns), by `factsheet.merge_tables` (the `state` cell and the quote of a
row the model read) and by the page (the closed groups). One rule for dates: a closing date in the
future is still open; an opening date in the future is planned.
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
from typing import Any, Optional, Tuple


def fold(s: Any) -> str:
    t = unicodedata.normalize("NFKD", str(s if s is not None else ""))
    return "".join(c for c in t if not unicodedata.combining(c)).casefold()


def _rx(*alts: str) -> "re.Pattern[str]":
    return re.compile(r"(?<![^\W_])(?:" + "|".join(alts) + r")(?![^\W_])")


# a site that is no longer ours or not yet
SITE_CLOSED = _rx(r"closed", r"closure", r"shut ?down", r"shuttered", r"sold", r"disposed", r"divested",
                  r"disposal", r"ceased", r"discontinued", r"wound up", r"mothballed", r"former",
                  r"geschlossen", r"stillgelegt", r"verkauft", r"veraeussert", r"verausser\w*", r"aufgegeben",
                  r"ferme", r"fermee", r"cede", r"cedee", r"vendu", r"vendue", r"abandonne\w*", r"desaffecte\w*")
SITE_PLANNED = _rx(r"planned", r"planning", r"proposed", r"under construction", r"in construction",
                   r"being built", r"not yet open\w*", r"yet to open", r"to open", r"opening soon",
                   r"future", r"pipeline", r"development", r"geplant", r"in planung", r"im bau", r"im aufbau",
                   r"noch nicht (?:eroeffnet|in betrieb)", r"prevu\w*", r"planifie\w*", r"en construction",
                   r"en projet", r"pas encore ouvert\w*", r"a venir")
SITE_OPEN = _rx(r"open", r"operating", r"operational", r"active", r"live", r"current", r"in operation",
                r"in use", r"offen", r"in betrieb", r"aktiv", r"ouvert\w*", r"en service", r"en activite",
                r"en exploitation")
# a system that is not in use today
SYS_RETIRED = _rx(r"decommission\w*", r"retired", r"retiring", r"sunset\w*", r"switched off", r"turned off",
                  r"shut down", r"no longer (?:in use|used|supported|running)", r"end[- ]of[- ]life", r"eol",
                  r"discontinued", r"phased out", r"phase[- ]out", r"obsolete", r"to be replaced",
                  r"to be retired", r"to be decommissioned", r"legacy[^.;|]{0,30}replac\w*",
                  r"stillgelegt", r"ausser betrieb", r"abgeloest", r"abgeschaltet", r"ausgemustert",
                  r"desinstalle\w*", r"retire", r"decommissionne\w*", r"mis hors service", r"abandonne\w*",
                  r"remplace\w*", r"hors service")
SYS_PLANNED = _rx(r"planned", r"planning", r"proposed", r"in implementation", r"under implementation",
                  r"being implemented", r"implementation", r"to be implemented", r"to be introduced",
                  r"pilot\w*", r"proof of concept", r"poc", r"not yet (?:live|in use)", r"go-live", r"roll-?out",
                  r"evaluat\w+", r"selected", r"geplant", r"in planung", r"in einfuehrung", r"in umsetzung",
                  r"wird eingefuehrt", r"einfuehrung", r"prevu\w*", r"planifie\w*", r"en projet",
                  r"en cours de deploiement", r"en cours de mise en (?:oe|œ)uvre", r"deploiement")
_NO = _rx(r"no", r"n/?a", r"none", r"nein", r"non", r"-+", r"false", r"0")
_YES = _rx(r"yes", r"y", r"x", r"true", r"ja", r"oui", r"1")

_MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_MONTHS.update({"mrz": 3, "mai": 5, "okt": 10, "dez": 12, "janv": 1, "fevr": 2, "avr": 4, "juil": 7, "aout": 8,
                "sept": 9, "juin": 6, "mars": 3, "dec": 12, "jun": 6})


def parse_date(v: Any) -> Optional[Tuple[dt.date, str]]:
    """(date, precision) of a cell: 'day' | 'month' | 'year', or None."""
    if isinstance(v, dt.datetime):
        return v.date(), "day"
    if isinstance(v, dt.date):
        return v, "day"
    t = fold(v).strip()
    if not t:
        return None
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ t].*)?$", t)
    if m:
        return _d(int(m[1]), int(m[2]), int(m[3]), "day")
    m = re.match(r"^(\d{1,2})[./](\d{1,2})[./](\d{4})$", t)
    if m:
        a, b = int(m[1]), int(m[2])
        if "/" in t and b > 12 >= a:
            a, b = b, a                                # month first only when the day cannot be the second number
        return _d(int(m[3]), b, a, "day")
    m = re.match(r"^(\d{4})[-/.](\d{1,2})$", t)
    if m:
        return _d(int(m[1]), int(m[2]), 1, "month")
    m = re.match(r"^(?:(\d{1,2})\.?\s+)?([a-z]{3,5})\.?,?\s+(\d{4})$", t)
    if m and m[2][:3] in _MONTHS:
        return _d(int(m[3]), _MONTHS[m[2][:3]], int(m[1] or 1), "day" if m[1] else "month")
    m = re.match(r"^(?:h[12]|q[1-4]|fy)?\s*(\d{4})$", t)
    if m:
        return _d(int(m[1]), 1, 1, "year")
    m = re.match(r"^q([1-4])\s*[-/ ]?\s*(\d{4})$", t)
    if m:
        return _d(int(m[2]), 3 * int(m[1]) - 2, 1, "month")
    return None


def _d(y: int, mo: int, d: int, prec: str) -> Optional[Tuple[dt.date, str]]:
    try:
        return dt.date(y, mo, d), prec
    except ValueError:
        return None


def _past(d: Tuple[dt.date, str], today: dt.date) -> bool:
    """The date has come (a year or month alone counts from its first day)."""
    return d[0] <= today


def site_state_of_text(text: Any) -> Optional[str]:
    """'closed' | 'planned' | 'open' | None for a status cell or a sentence about a site. A "to be
    closed" / "closing" is still open; closed wins over planned only when it is not a plan."""
    t = fold(text)
    if not t.strip():
        return None
    if re.search(r"(?<![^\W_])(?:temporar\w* (?:closed|closure|shut)|vorubergehend geschlossen|voruebergehend geschlossen|"
                 r"fermee? temporairement|temporairement fermee?)(?![^\W_])", t):
        return "open"                                    # cg232: a site closed for a while is still the company's
    if re.search(r"(?<![^\W_])(?:leased? ?back|sale[- ]and[- ]lease\w*|sale[- ]leaseback|lease[- ]?back)(?![^\W_])", t):
        return "open"                                    # cg232: sold and leased back is still in use
    if re.search(r"(?<![^\W_])(?:to be closed|closing|will (?:be )?clos\w*|to close|scheduled to close|"
                 r"wird geschlossen|zu schliessen|sera ferme\w*|a fermer)", t):
        return "open"
    if SITE_PLANNED.search(t):
        return "planned"
    if SITE_CLOSED.search(t):
        return "closed"
    if SITE_OPEN.search(t):
        return "open"
    return None


# cg232: a system that WILL be retired or replaced, that is legacy, end of life or due an upgrade, or that
# went live, is in use TODAY: "To be retired in 2028", "Legacy - to be replaced", "Upgrade planned", "EOL".
_SYS_FUTURE = _rx(
    r"(?:to be|will be|shall be|is to be|due to be|scheduled to be|planned to be|set to be|being|expected to be) "
    r"(?:retired|replaced|decommissioned|phased out|sunset\w*|switched off|migrated|upgraded|consolidated)",
    r"retiring", r"to retire", r"will retire", r"(?:phase[- ]?out|retirement|decommissioning|replacement|sunset|switch[- ]?off|"
    r"migration|upgrade|update|refresh|renewal|extension|patch\w*|re-?platforming)(?: is| are)? (?:planned|scheduled|due|expected|"
    r"foreseen|in \d{4}|by \d{4}|from \d{4})",
    r"planned (?:retirement|decommission\w*|replacement|phase[- ]?out|sunset|switch[- ]?off|migration|upgrade|update|"
    r"refresh|renewal|extension|re-?platforming)", r"end[- ]of[- ](?:life|support)", r"eol", r"obsolete", r"out of support",
    r"unsupported", r"abloesung geplant", r"wird abgeloest", r"soll abgeloest werden", r"remplacement prevu", r"sera remplace\w*")
_SYS_SOFT = _rx(r"legacy", r"upgrade\w*", r"live since", r"went live", r"in production", r"productive", r"in use",
                r"rolled out", r"expansion", r"roll-?out to (?:further|more|other|additional)\w*")
_GO_LIVE_YEAR = re.compile(r"(?<![^\W_])(?:go-?live|live|eingefuehrt|introduced|implemented)\D{0,12}((?:19|20)\d\d)")


def _in_use_today(t: str) -> Tuple[str, bool]:
    """cg232: (the text with its FUTURE retirement words taken out, whether it says in use today). A
    system that will be retired or replaced, is legacy, end of life, due an upgrade, or went live in a
    past year is in use today: "To be retired in 2028", "Legacy - to be replaced", "Upgrade planned"."""
    rest = _SYS_FUTURE.sub(" ", t)
    soft = rest != t or bool(_SYS_SOFT.search(t))
    m = _GO_LIVE_YEAR.search(t)
    if m and int(m.group(1)) <= dt.date.today().year:
        soft = True
    return rest, soft


def system_state_of_text(text: Any) -> Optional[str]:
    """'retired' | 'planned' | None for a status cell or a sentence about a system."""
    t = fold(text)
    if not t.strip():
        return None
    rest, soft = _in_use_today(t)
    if SYS_RETIRED.search(rest):
        return "retired"                               # a past retirement wins over "legacy" or "in use"
    if soft:
        return None
    if SYS_PLANNED.search(t):
        return "planned"
    return None


# what a row's OWN QUOTE must say (narrower than a status cell: a sentence has more words in it)
_SYS_RETIRED_Q = _rx(r"decommission\w*", r"retired", r"sunset\w*", r"switched off", r"no longer (?:in use|used|running)",
                     r"end[- ]of[- ]life", r"discontinued", r"phased out", r"to be (?:replaced|retired|decommissioned|phased out)",
                     r"stillgelegt", r"ausser betrieb", r"abgeschaltet", r"hors service", r"desinstalle\w*")
_SYS_PLANNED_Q = _rx(r"(?:is|are|was|were|will be|to be|being) (?:planned|piloted|implemented|introduced)",
                     r"in implementation", r"under implementation", r"pilot (?:phase|project)", r"not yet (?:live|in use)",
                     r"planned for", r"geplant", r"in planung", r"en projet")
_SITE_Q = _rx(r"(?:was|were|has been|have been|been|is|are) (?:closed|sold|disposed|divested|shut down)",
              r"closed in", r"sold in", r"under construction", r"not yet open\w*", r"will open", r"to open in",
              r"planned (?:opening|site|plant|facility|office)", r"geschlossen", r"stillgelegt", r"im bau", r"fermee? en")


# cg232: a quote that names a second system (one replacing or replaced by the row's) cannot say WHICH of
# them is retired or planned; the row stays in use rather than vanish on another system's state
_TWO_SYSTEMS = _rx(r"replac\w*", r"successor", r"predecessor", r"previous", r"former", r"old system", r"instead of",
                   r"migrat\w* (?:from|to|off)", r"switched (?:from|to)", r"moved (?:from|to)", r"in favour of", r"in favor of",
                   r"took over from", r"superseded", r"abgeloest durch", r"ersetzt", r"remplace\w*")


def system_state_of_quote(quote: Any) -> Optional[str]:
    t = fold(quote)
    if _TWO_SYSTEMS.search(t):
        return None
    rest, soft = _in_use_today(t)
    if _SYS_RETIRED_Q.search(rest):
        return "retired"
    if soft:
        return None
    if _SYS_PLANNED_Q.search(t):
        return "planned"
    return None


def site_state_of_quote(quote: Any) -> Optional[str]:
    t = fold(quote)
    if re.search(r"(?<![^\W_])(?:to be closed|will (?:be )?clos\w*|closing)", t):
        return None
    if re.search(r"(?<![^\W_])(?:leased? ?back|sale[- ]and[- ]lease\w*|sale[- ]leaseback|lease[- ]?back)(?![^\W_])", t):
        return None                                   # cg232: sold and leased back is still in use
    m = _SITE_Q.search(t)
    if not m:
        return None
    return "planned" if re.search(r"construction|open|planned|im bau", m.group(0)) else "closed"


# ── a site table's columns ────────────────────────────────────────────────────────────────

_STATUS_HEAD = {"status", "state", "statut", "zustand", "etat", "lifecycle", "phase"}
_CLOSE_HEAD = {"closed", "closing", "closure", "close", "disposed", "disposal", "sold", "sale", "divested",
               "divestment", "ceased", "geschlossen", "schliessung", "stilllegung", "stillgelegt", "verkauft",
               "verkauf", "fermeture", "ferme", "fermee", "cession", "vendu"}
_OPEN_HEAD = {"opened", "opening", "opens", "open", "start", "commissioned", "launch", "launched", "eroeffnung",
              "eroeffnet", "eroffnung", "eroffnet", "ouverture", "ouvert", "inbetriebnahme", "since", "seit", "depuis"}
_PLANNED_HEAD = {"planned", "planning", "geplant", "geplante", "prevu", "prevue", "planifie", "future", "expected"}


# cg232: a status, date or "planned" column that is about something ELSE in a site register (its lease,
# an audit, a project, its capex, headcount, a sale and leaseback ...) says nothing about whether the site
# is open: "Audit status: Closed", "Planned capex", "Lease start 2027", "Sale and leaseback: yes".
_OTHER_SUBJECT = frozenset("""lease leases leased leasing leaseback lessor landlord rent rental tenure tenancy ownership owner owned
audit audits auditor finding findings certification certificate certified iso permit permits licence license licences
licenses contract contracts renewal insurance project projects programme program capex opex investment investments
budget budgets cost costs spend amount value price headcount employees employee fte staff people revenue revenues sales
area sqm m2 capacity volume issue issues ticket tickets action actions risk risks migration rollout system systems
network it application applications upgrade refurbishment maintenance inspection compliance hse safety environmental
mietvertrag miete pacht projekt projekte investition budget kosten mitarbeiter umsatz pruefung zertifizierung
bail loyer projet investissement couts effectifs chiffre audit""".split())


def header_role(header: Any) -> Optional[str]:
    """'status' | 'close' | 'open' | 'planned_open' for a header that says what state a site is in."""
    toks = set(re.findall(r"[^\W_]+", fold(header)))
    if not toks or toks & _OTHER_SUBJECT:
        return None
    if toks & _CLOSE_HEAD and toks & {"open", "offen", "ouvert"}:
        return "status"                                  # "Open / closed": the cell says which
    if toks & _CLOSE_HEAD and not (toks & {"start"}):
        return "close"
    if toks & _OPEN_HEAD or toks & {"start"}:
        return "planned_open" if toks & _PLANNED_HEAD else "open"
    if toks & _STATUS_HEAD:
        return "status"
    if toks & _PLANNED_HEAD:
        return "planned_open"
    return None


def site_row_state(role: str, header: Any, value: Any, today: dt.date) -> Optional[Tuple[str, str]]:
    """(class, state as written) when ONE cell makes the site not current: class 'closed' or
    'planned'; None otherwise (current, empty or silent)."""
    raw = str(value if value is not None else "").strip()
    if not raw or _NO.fullmatch(fold(raw).strip()):
        return None
    d = parse_date(value)
    h = " ".join(str(header).split())
    if role == "status":
        c = site_state_of_text(raw)
        return (c, raw) if c in ("closed", "planned") else None
    if role == "close":
        if d is not None:
            return ("closed", f"{h}: {raw}") if _past(d, today) else None     # a future closing date: still open
        if _YES.fullmatch(fold(raw).strip()):
            return ("closed", h)
        return ("closed", raw) if site_state_of_text(raw) == "closed" else None
    if role in ("open", "planned_open"):
        if d is not None:
            return ("planned", f"{h}: {raw}") if not _past(d, today) else None
        c = site_state_of_text(raw)
        if c == "planned":
            return ("planned", raw)
        if role == "planned_open" and c is None:
            return ("planned", f"{h}: {raw}")
        return None
    return None


# ── cg228 item 6: a page, slide or sheet headed as an illustration or an example ───────────

# cg232: "example" alone is not an illustration: "Example customers", "Examples of our sites", "Selected
# customer examples" head real lists in an information memorandum. Only an example CALCULATION, SCENARIO or
# FIGURES, or an example said to be only one, is.
_ILLUS = _rx(r"illustrative", r"illustration", r"for illustration(?: purposes)?(?: only)?", r"for illustrative purposes(?: only)?",
             r"examples? only", r"for example only", r"(?:worked|hypothetical|fictional|fictitious|dummy|sample|numerical) examples?",
             r"examples? (?:calculation|computation|scenario|case study|figures|numbers|data)",
             r"sample (?:calculation|data|figures|numbers|output|report)", r"hypothetical", r"dummy", r"mock-?up", r"fictional",
             r"fictitious", r"purely illustrative",
             r"beispielrechnung\w*", r"rechenbeispiel\w*", r"beispielszenario\w*", r"beispielhafte berechnung", r"fiktives beispiel",
             r"nur beispielhaft", r"illustrativ\w*", r"zur veranschaulichung", r"nur zur illustration", r"hypothetisch\w*",
             r"fiktiv\w*", r"exemples? (?:de calcul|chiffres?|illustratifs?|fictifs?|hypothetiques?)", r"illustratifs?", r"illustrative?s?",
             r"a titre (?:d'illustration|d'exemple)", r"hypothetiques?", r"fictifs?", r"fictives?")
_PAGE_MARK = re.compile(r"(?im)^\s*(?:\f|-{2,}\s*)?(?:slide|page|folie|seite|diapositive|p\.)\s*\d+\b|\f")


def illustrative(*texts: Any) -> bool:
    """True when a heading, title or sheet name says its content is an illustration or an example."""
    return any(_ILLUS.search(fold(t)) for t in texts if t)


def illustrative_at(full: str, start: int) -> bool:
    """True when the page or slide the text at `start` is on is headed as an illustration or an
    example: a short heading-like line (no full stop at the end) with such words, on the same page
    (after the last page mark, at most 700 characters before)."""
    lo = max(0, start - 700)
    window = full[lo:start]
    marks = list(_PAGE_MARK.finditer(window))
    if marks:
        window = window[marks[-1].end():]
    if window and not window.endswith("\n") and "\n" in window:
        window = window.rsplit("\n", 1)[0]                  # the text before the quote on its own line is not a heading
    elif window and not window.endswith("\n"):
        return False
    for ln in window.splitlines()[-12:]:
        t = ln.strip()
        if 3 <= len(t) <= 100 and not re.search(r"[.;!?]\s*$", t) and illustrative(t):
            return True
    return False
