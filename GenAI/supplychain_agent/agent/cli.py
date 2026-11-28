"""CLI:  python -m agent.cli "question" | --file questions/x.md | --interactive | --list | --json"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from .harness import Harness
from .playbooks.base import REGISTRY
from .render import to_json


def questions_from_file(path: str) -> list[str]:
    qs = []
    for line in Path(path).read_text().splitlines():
        m = re.match(r"^\s*(?:\d+[.)]|[-*])\s+(.*\S)", line)
        if m:
            qs.append(m.group(1))
    return qs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="agent")
    ap.add_argument("question", nargs="?")
    ap.add_argument("--file", help="markdown file with numbered/bulleted questions")
    ap.add_argument("--interactive", "-i", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--list", action="store_true", help="list playbooks")
    ap.add_argument("--data", help="path to the xlsx")
    a = ap.parse_args(argv)

    if a.list:
        for p in REGISTRY.values():
            print(f"{p.id:22s} [{p.kind}]  {p.title}")
        return 0
    h = Harness(a.data) if a.data else Harness()

    def show(q):
        ans = h.ask(q)
        if a.json:                      # pure JSON: one object per line of output, parseable by tools
            print(to_json(ans.result))
            return
        print(f"\n### Q: {q}\n")
        print(ans.text())
        print("\n" + "=" * 80)

    if a.interactive:
        print("Ask a supply-chain question (blank line to quit).")
        while (q := input("> ").strip()):
            show(q)
        return 0
    qs = questions_from_file(a.file) if a.file else ([a.question] if a.question else [])
    if not qs:
        ap.print_help()
        return 1
    for q in qs:
        show(q)
    return 0


if __name__ == "__main__":
    sys.exit(main())
