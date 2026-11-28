"""OPTIONAL single-shot LLM planner. One call, structured JSON out, validated; never a tool loop.

The LLM only maps language -> (playbook_id, slots). All arithmetic stays in deterministic playbooks.
Prompt size is constant: only the BM25 top-k playbook cards are shown, regardless of catalog size.
Enable with AGENT_USE_LLM=1 and ANTHROPIC_API_KEY. Any failure falls back to the offline rules.
"""
from __future__ import annotations

import json
import logging
import os

from .config import LLM_MODEL
from .playbooks.base import Playbook

log = logging.getLogger("agent.llm")


def plan(question: str, shortlist: list[Playbook], client=None) -> dict | None:
    if client is None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            return None
        try:
            import anthropic
            client = anthropic.Anthropic()
        except Exception as e:  # pragma: no cover
            log.warning("LLM unavailable: %s", e)
            return None
    cards = "\n".join(f"- id={p.id}: {p.description}" for p in shortlist)
    system = ("Map the user's question to exactly one playbook id from the list, or null if none fits. "
              "Return ONLY JSON: {\"playbook_id\": str|null, \"slots\": {\"supplier\": str|null, \"x\": number|null, "
              "\"direction\": \"up\"|\"down\"|\"both\"|null, \"mode\": \"relative\"|\"pp\"|null, \"threshold\": number|null}}. "
              "Never invent values that are not in the question.\n" + cards)
    try:
        msg = client.messages.create(model=LLM_MODEL, max_tokens=300, system=system,
                                     messages=[{"role": "user", "content": question}])
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        data = json.loads(text.strip().strip("`").removeprefix("json").strip())
        if data.get("playbook_id") in {p.id for p in shortlist}:
            return data
    except Exception as e:
        log.warning("LLM planning failed, falling back to rules: %s", e)
    return None
