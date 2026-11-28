"""The deterministic harness: route -> fill slots -> validate schema -> run formula -> render.

No iterative tool-calling loop. Every stage is a pure function of (question, data), so identical
questions give identical, auditable answers, and cost per query is O(1) in the number of playbooks.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from . import playbooks  # noqa: F401  (registers playbooks)
from .catalog import SchemaError
from .config import DATA_PATH, USE_LLM
from .datastore import DataStore
from .playbooks.base import REGISTRY, Result
from .render import to_text
from .router import BM25Router

log = logging.getLogger("agent.harness")


@dataclass
class Answer:
    result: Result
    routing_note: str = ""
    candidates: list(tuple(str, float)) = field(default_factory=list)

    def text(self) -> str:
        return to_text(self.result, self.routing_note)


class Harness:
    def __init__(self, data_path=DATA_PATH, use_llm: bool = USE_LLM, llm_client=None):
        self.store = DataStore(data_path)
        self.router = BM25Router(list(REGISTRY.values()))
        self.use_llm, self.llm_client = use_llm, llm_client
        self._cache: dict(tuple, Result) = {}

    def ask(self, question: str) -> Answer:
        question = question.strip()
        ranked = self.router.rank(question, top_k=5)
        cands = [(pb.id, round(sc, 2)) for pb, sc in ranked]
        log.info("route %r -> %s", question, cands)
        if not ranked:
            return Answer(self._unsupported(question), "no playbook matched", cands)

        order = [pb for pb, _ in ranked]
        if self.use_llm:
            from . import llm
            plan = llm.plan(question, order, self.llm_client)
            if plan:
                order.sort(key=lambda p: p.id != plan["playbook_id"])

        blocked: list(tuple(str, list(str), list(str))) = []
        for pb in order:
            out = pb.fill_slots(question, self.store)
            if out.missing:
                blocked.append((pb.id, out.missing, out.notes))
                continue
            try:
                self.store.check(pb.requires)
            except SchemaError as e:
                r = Result(pb.id, pb.title, f"Schema mismatch, refusing to compute: {e}", status="unsupported")
                return Answer(r, "", cands)
            key = (pb.id, tuple(sorted((k, str(v)) for k, v in out.slots.items())))
            if key not in self._cache:
                self._cache[key] = pb.run(out.slots, self.store)
            res = self._cache[key]
            for n in out.notes:
                if n not in res.assumptions:
                    res.assumptions.append(n)
            note = f"playbook '{pb.id}' ({pb.kind}); shortlist {cands}"
            return Answer(res, note, cands)

        return Answer(self._clarify(order[0], blocked), "matched a playbook but required inputs are missing", cands)

    def _clarify(self, pb, blocked) -> Result:
        top_id, missing, notes = blocked[0]
        msg = f"I think this is a '{REGISTRY[top_id].title}' question, but I need: " + "; ".join(missing) + "."
        r = Result(top_id, REGISTRY[top_id].title, msg, status="needs_clarification")
        r.warnings += notes
        r.warnings.append("Examples I can handle: " + " | ".join(REGISTRY[top_id].examples[:2]))
        return r

    def _unsupported(self, question: str) -> Result:
        msg = ("This question is outside the supported playbooks, so I will not guess. Supported: "
               + "; ".join(f"{p.id} ({p.title})" for p in REGISTRY.values()))
        return Result("none", "Unsupported question", msg, status="unsupported")
