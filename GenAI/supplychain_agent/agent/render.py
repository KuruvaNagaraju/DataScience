"""Render a Result as auditable markdown/plain text or JSON."""
# from __future__ import annotations

import json

from .playbooks.base import Result


def _tbl(df, max_rows=20) -> str:
    return df.head(max_rows).to_string(index=False)


def to_text(res: Result, routing_note: str | None = None) -> str:
    out = [f"## {res.title}", ""]
    if res.status != "ok":
        out += [f"**{res.status.replace('_', ' ').upper()}**", res.headline, ""]
        for w in res.warnings:
            out.append(f"- {w}")
        return "\n".join(out)
    out += ["**Answer**", res.headline, ""]
    if routing_note:
        out += [f"_Routing: {routing_note}_", ""]
    if res.assumptions:
        out += ["**Interpretation & assumptions**"] + [f"- {a}" for a in res.assumptions] + [""]
    out += ["**Calculation (in order)**"]
    for i, s in enumerate(res.steps, 1):
        out += [f"{i}. {s.label}", f"     formula: {s.formula}", f"     values : {s.values}", f"     result : {s.result}"]
    out.append("")
    for title, df in res.tables:
        out += [f"**{title}**", "```", _tbl(df), "```", ""]
    if res.warnings:
        out += ["**Data limitations / flags**"] + [f"- {w}" for w in res.warnings] + [""]
    out += ["**Data used**"] + [f"- {t}: {', '.join(c)}" for t, c in res.data_used.items()]
    return "\n".join(out)


def to_json(res: Result) -> str:
    def default(o):
        try:
            return float(o)
        except Exception:
            return str(o)
    return json.dumps({"playbook": res.playbook_id, "status": res.status, "answer": res.headline,
                       "assumptions": res.assumptions, "warnings": res.warnings,
                       "steps": [s.__dict__ for s in res.steps], "payload": res.payload,
                       "data_used": res.data_used}, indent=2, default=default)
