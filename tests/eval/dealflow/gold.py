"""Gold computation FROM THE WORLD (honesty rule 1) — never from CanonGraph output.

A thin query layer over the frozen world dict; questions.py composes these into gold answers.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional

from . import lexicon as L
from .world import STAGES, firm_name_at, firm_of

REACHED_ORDER = {s: i for i, s in enumerate(STAGES)}


class Gold:
    def __init__(self, world: Dict[str, Any]):
        self.w = world
        self.deals = world["deals"]
        self.deal = {d["id"]: d for d in self.deals}
        self.banker = {b["id"]: b for b in world["bankers"]}
        self.firm = {f["id"]: f for f in world["firms"]}
        self.team = {t["id"]: t for t in world["team"]}

    # ── names ──
    def banker_name(self, bid: str) -> str:
        return self.banker[bid]["name"]

    def firm_name(self, fid: str, day: Optional[str] = None) -> str:
        f = self.firm[fid]
        return firm_name_at(f, day)["name"] if day else f["current_name"]

    def firm_aliases(self, fid: str) -> List[str]:
        return self.firm[fid]["aliases"]

    def deal_label(self, d: Dict[str, Any]) -> str:
        return f"{d['codename']} ({d['company']})"

    @staticmethod
    def reason_label(key: str) -> str:
        return L.REASON_LABEL[key]

    # ── filters ──
    def select(self, pred: Callable[[Dict[str, Any]], bool]) -> List[Dict[str, Any]]:
        return [d for d in self.deals if pred(d)]

    @staticmethod
    def year(d: Dict[str, Any], field: str = "received") -> int:
        v = d[field] if field != "decision" else d["decision_date"]
        return int(v[:4])

    @staticmethod
    def reached(d: Dict[str, Any], stage: str) -> bool:
        return REACHED_ORDER[d["stage_reached"]] >= REACHED_ORDER[stage]

    def banker_firm_at(self, bid: str, day: str) -> Optional[str]:
        return firm_of(self.banker[bid], day)

    def source_bankers(self, deals: Iterable[Dict[str, Any]]) -> Dict[str, List[str]]:
        """banker id -> deal ids they sent (co-sourced deals count for each banker)."""
        out: Dict[str, List[str]] = {}
        for d in deals:
            for b in d["bankers"]:
                out.setdefault(b, []).append(d["id"])
        return out

    def source_firms(self, deals: Iterable[Dict[str, Any]]) -> Dict[str, List[str]]:
        """firm id (as of the deal date; merged firms are NOT folded) -> deal ids."""
        out: Dict[str, List[str]] = {}
        for d in deals:
            for f in d["firms"]:
                out.setdefault(f, []).append(d["id"])
        return out

    def movers(self) -> List[Dict[str, Any]]:
        return self.w["moves"]

    def contradictions(self, field: Optional[str] = None) -> List[Dict[str, Any]]:
        c = self.w["noise"]["contradictions"]
        return [x for x in c if field is None or x["field"] == field]
