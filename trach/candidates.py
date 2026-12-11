"""Candidate generation: exact pairs, shortlisted triples, adaptive widening.

Pairs are cheap enough to score exhaustively (n=2,000 -> ~2M pairs), so there is
no approximate retrieval for pairs at all. Triples are the combinatorial part
(166M at n=1,000) and are generated from each student's pair shortlist. Pairwise
feasibility is a *necessary* condition for triple feasibility (a norm that works
for three works for any two of them), so pruning on it loses nothing.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .scoring import GroupScores, Scorer


@dataclass
class PairTable:
    cost: np.ndarray      # (n,n) float32, inf where infeasible
    review: np.ndarray    # (n,n) bool
    n_feasible: np.ndarray  # (n,) feasible partners per student


def score_all_pairs(scorer: Scorer, chunk: int = 250_000) -> PairTable:
    n = scorer.c.n
    iu, ju = np.triu_indices(n, 1)
    cost = np.full((n, n), np.inf, np.float32)
    review = np.zeros((n, n), bool)
    for s in range(0, len(iu), chunk):
        idx = np.stack([iu[s:s + chunk], ju[s:s + chunk]], 1)
        gs = scorer.score(idx)
        v = np.where(gs.feasible, gs.cost, np.inf).astype(np.float32)
        cost[idx[:, 0], idx[:, 1]] = v
        cost[idx[:, 1], idx[:, 0]] = v
        review[idx[:, 0], idx[:, 1]] = gs.review
        review[idx[:, 1], idx[:, 0]] = gs.review
    return PairTable(cost, review, np.isfinite(cost).sum(1))


def shortlist(pt: PairTable, k: np.ndarray | int) -> list[np.ndarray]:
    """Top-k feasible partners per student; everyone keeps *all* options if they have <= k."""
    n = pt.cost.shape[0]
    k = np.broadcast_to(np.asarray(k), (n,))
    out = []
    for i in range(n):
        row = pt.cost[i]
        feas = np.flatnonzero(np.isfinite(row))
        if feas.size <= k[i]:
            out.append(feas[np.argsort(row[feas], kind="stable")])
        else:
            part = feas[np.argpartition(row[feas], k[i])[:k[i]]]
            out.append(part[np.argsort(row[part], kind="stable")])
    return out


def triple_candidates(scorer: Scorer, pt: PairTable, lists: list[np.ndarray],
                      keep: np.ndarray | int, chunk: int = 200_000) -> GroupScores | None:
    n = len(lists)
    keep = np.broadcast_to(np.asarray(keep), (n,))
    trip = []
    owner = []
    for i, nb in enumerate(lists):
        if nb.size < 2:
            continue
        a, b = np.triu_indices(nb.size, 1)
        j, k = nb[a], nb[b]
        ok = np.isfinite(pt.cost[j, k])
        if ok.any():
            trip.append(np.stack([np.full(ok.sum(), i), j[ok], k[ok]], 1))
            owner.append(np.full(ok.sum(), i))
    if not trip:
        return None
    trip = np.concatenate(trip)
    owner = np.concatenate(owner)
    gs = scorer.score_chunked(trip, chunk)
    sel = np.flatnonzero(gs.feasible)
    # Keep the best `keep[i]` triples per owner.
    order = sel[np.lexsort((gs.cost[sel], owner[sel]))]
    own = owner[order]
    starts = np.r_[0, np.flatnonzero(np.diff(own)) + 1]
    rank = np.arange(len(order)) - np.repeat(starts, np.diff(np.r_[starts, len(order)]))
    chosen = order[rank < keep[own]]
    # Dedupe by sorted member tuple.
    key = np.sort(trip[chosen], 1)
    _, uniq = np.unique(key, axis=0, return_index=True)
    chosen = chosen[np.sort(uniq)]
    return GroupScores(*(getattr(gs, f)[chosen] for f in GroupScores.__dataclass_fields__))


def pair_candidates(scorer: Scorer, lists: list[np.ndarray]) -> GroupScores | None:
    pairs = {(min(i, j), max(i, j)) for i, nb in enumerate(lists) for j in nb.tolist()}
    if not pairs:
        return None
    idx = np.array(sorted(pairs), dtype=np.int64)
    return scorer.score_chunked(idx)


def exhaustive(scorer: Scorer, sizes=(2, 3)) -> list[GroupScores]:
    """All feasible groups - only for small validation cohorts."""
    from itertools import combinations
    n = scorer.c.n
    out = []
    for g in sizes:
        idx = np.array(list(combinations(range(n), g)), dtype=np.int64)
        gs = scorer.score_chunked(idx)
        f = gs.feasible
        out.append(GroupScores(*(getattr(gs, k)[f] for k in GroupScores.__dataclass_fields__)))
    return out
