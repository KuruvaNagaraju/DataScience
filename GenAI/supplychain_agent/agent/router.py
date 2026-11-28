"""Retrieval-based intent routing.

Playbooks are indexed once with BM25 (inverted index => sublinear lookup), so
routing cost does not grow with the number of tables/questions the way
"list every tool in the prompt" does. The router returns a ranked shortlist;
the harness then walks the shortlist and takes the first playbook whose slots
can be completely and unambiguously filled.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

from .config import MIN_ROUTE_SCORE
from .playbooks.base import Playbook

_STOP = {"the", "a", "an", "of", "is", "are", "in", "on", "to", "and", "or", "does", "do", "how", "what",
         "if", "for", "by", "than", "that", "it", "this", "be", "any", "there", "with", "as", "at", "from"}


def tokenize(text: str) -> list(str):
    toks = re.findall(r"[a-z0-9]+", text.lower().replace("_", " "))
    out = []
    for t in toks:
        if t in _STOP or t.isdigit():
            continue
        if len(t) > 4 and t.endswith("ing"):
            t = t[:-3]
        elif len(t) > 3 and t.endswith("ed"):
            t = t[:-2]
        elif len(t) > 3 and t.endswith("es"):
            t = t[:-2]
        elif len(t) > 3 and t.endswith("s"):
            t = t[:-1]
        out.append(t)
    return out


class BM25Router:
    def __init__(self, playbooks: list(Playbook), k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.pbs = playbooks
        self.docs: list(list(str)) = []
        for pb in playbooks:
            body = " ".join([pb.title, pb.description, " ".join(pb.examples), " ".join(pb.keywords) * 2])
            self.docs.append(tokenize(body))
        self.avgdl = sum(len(d) for d in self.docs) / max(len(self.docs), 1)
        self.df: dict(str, int) = defaultdict(int)
        self.postings: dict(str, list(tuple(int, int))) = defaultdict(list)
        for i, d in enumerate(self.docs):
            for term, tf in Counter(d).items():
                self.df[term] += 1
                self.postings[term].append((i, tf))

    def rank(self, query: str, top_k: int = 5) -> list(tuple(Playbook, float)):
        n = len(self.docs)
        scores: dict(int, float) = defaultdict(float)
        for term in set(tokenize(query)):
            if term not in self.postings:
                continue
            idf = math.log(1 + (n - self.df[term] + 0.5) / (self.df[term] + 0.5))
            for i, tf in self.postings[term]:
                dl = len(self.docs[i])
                scores[i] += idf * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
        ranked = sorted(scores.items(), key=lambda kv: -kv[1])
        return [(self.pbs[i], s) for i, s in ranked[:top_k] if s >= MIN_ROUTE_SCORE]
