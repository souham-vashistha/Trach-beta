"""Best-worst scaling (BWS / MaxDiff) for topic importance (design §4.3).

The student sees six screens of four topics ("Which of these would bother you
most if it went badly with a roommate? Which least?") and the answers become
importance tiers x1 / x2 / x4.

Design
    8 topics in blocks of 4 over 6 screens = 24 slots, so every topic appears
    exactly 3 times. A balanced incomplete block design for (v=8, k=4) needs
    lambda*7 = 3r, i.e. 14 screens, so 6 screens can only be *near*-balanced:
    36 pair slots over 28 pairs. Exhaustive enumeration shows the most even
    split (minimum sum of squared pair counts, 54) is either "one pair never
    together" or "21 pairs once, 6 twice, 1 three times"; we take the latter so
    every pair is compared directly at least once. ``search_design`` finds such
    designs by local search (swaps between blocks keep appearance counts equal)
    and, among them, keeps the design whose noiseless answers most often pin
    down the tier boundaries without extra screens. ``DEFAULT_DESIGN`` is its
    output, frozen so that the instrument does not change between runs; each
    session relabels topics with a seeded permutation so that no particular
    topic pair is systematically compared more often than others.

Scoring
    Best-minus-worst *counts* are the textbook score, but with an unbalanced
    design they are not even order-consistent for a noiseless respondent (a
    topic that happens to meet the top topic twice loses to a weaker topic that
    never meets it). So the ranking is built on the *implied comparisons*
    instead: on each screen "best" beats the other three and the other three
    beat "worst". Majority comparisons are transitively closed; comparisons
    inside a cycle (noisy answers) are dropped. The final order is a
    topological order of that partial order, using best-worst counts, then
    times-chosen-best, then an optional hint (tolerance strictness) and finally
    topic index to order topics the answers cannot separate. On random utility
    orders this agrees with the true tiers at least as often as count ranking
    (noiseless 90% vs 87%; logit scale 0.5: 71% vs 70%, before tie-breaks).

Adaptive tie-break
    If a tier boundary still cuts through topics the partial order cannot
    separate, up to two extra screens show exactly those topics (the "6-8
    screens" of §4.3). Tie-break screens feed the comparisons, not the counts.
    Measured on noiseless answers to random utility orders: the 6 core screens
    *determine* every tier boundary in only ~26% of orders (``certain_rate``),
    and the ranking gets all tiers right in ~64% (top tier ~88%); with up to
    two tie-break screens (about one on average) tiers are recovered in 100%.

Tiers
    Firm-limit topics are forced to x4. Among the rest, the top
    ``max(0, top - n_firm)`` get x4, the next ``mid`` get x2, the rest x1. BWS is
    ipsative (every screen has one best and one worst), so tiers are relative
    within a student: it cannot tell "everything matters" from "nothing
    matters". Absolute strength enters only through firm limits.

``simulate_choices`` draws answers from the MaxDiff logit
    P(best=i, worst=j | block) proportional to exp((u_i - u_j) / scale)
(``scale = 0`` gives noiseless argmax / argmin answers) so that recovery can be
measured.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations, permutations

import numpy as np

Block = tuple[int, ...]
Design = tuple[Block, ...]
Choice = tuple[int, int]            # (best, worst) item indices

N_ITEMS = 8
BLOCK_SIZE = 4
N_SCREENS = 6
TIER_QUOTA = (2, 3)                 # top-tier size (incl. firm topics), then mid-tier size
MAX_TIEBREAK = 2

# Output of search_design() with its defaults (8 topics, blocks of 4, 6 screens, seed 0),
# frozen so the instrument is stable; tests check that the search still reproduces it.
DEFAULT_DESIGN: Design = (
    (0, 1, 2, 4), (0, 1, 3, 6), (0, 1, 5, 7), (2, 3, 5, 7), (2, 4, 6, 7), (3, 4, 5, 6),
)


# ---------------------------------------------------------------- design

@dataclass(frozen=True)
class DesignStats:
    n_items: int
    n_screens: int
    block_size: int
    appearances: tuple[int, ...]    # per item
    pair_min: int
    pair_max: int
    pair_mean: float
    pair_sd: float
    pairs_never: int                # pairs never shown together
    pairs_twice_or_more: int
    sumsq: int                      # search objective (lower = more even)
    certain_rate: float             # share of noiseless orders resolved without tie-break screens

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


def pair_counts(design: Design, n_items: int = N_ITEMS) -> np.ndarray:
    pc = np.zeros((n_items, n_items), np.int64)
    for b in design:
        for i, j in combinations(b, 2):
            pc[i, j] += 1
            pc[j, i] += 1
    return pc


def _objective(design: Design, n_items: int) -> int:
    """Sum of squared pair counts (evenness), then pairs never compared directly."""
    up = pair_counts(design, n_items)[np.triu_indices(n_items, 1)]
    return int(16 * (up ** 2).sum() + (up == 0).sum())


def design_stats(design: Design, n_items: int = N_ITEMS, n_orders: int = 2000,
                 seed: int = 0) -> DesignStats:
    pc = pair_counts(design, n_items)
    up = pc[np.triu_indices(n_items, 1)]
    app = np.bincount(np.concatenate([np.asarray(b) for b in design]), minlength=n_items)
    return DesignStats(n_items, len(design), len(design[0]), tuple(int(a) for a in app),
                       int(up.min()), int(up.max()), float(up.mean()), float(up.std()),
                       int((up == 0).sum()), int((up >= 2).sum()), int((up ** 2).sum()),
                       _certain_rate(design, n_items, n_orders, seed))


def _certain_rate(design: Design, n_items: int, n_orders: int, seed: int) -> float:
    """Share of random strict utility orders whose tier sets (no firm limits) are fully
    determined by noiseless answers to the core screens alone."""
    rng = np.random.default_rng(seed)
    ok = 0
    for _ in range(n_orders):
        u = rng.permutation(n_items).astype(float)
        ch = simulate_choices(design, u, None, 0.0)
        wins = implied_wins(design, ch, n_items)
        known = known_order(wins)
        if not any(ambiguous_at(known, list(range(n_items)), k) for k in _boundaries(0, n_items)):
            ok += 1
    return ok / n_orders


def _initial(n_items: int, k: int, n_screens: int, rng: np.random.Generator) -> list[list[int]]:
    slots = n_screens * k
    if slots % n_items or n_items % k:
        raise ValueError("need n_screens*k divisible by n_items and n_items divisible by k")
    seq = np.concatenate([rng.permutation(n_items) for _ in range(slots // n_items)])
    return [seq[s * k:(s + 1) * k].tolist() for s in range(n_screens)]


def _local_search(blocks: list[list[int]], n_items: int, rng: np.random.Generator,
                  iters: int) -> list[list[int]]:
    cur = _objective(tuple(map(tuple, blocks)), n_items)
    nb, k = len(blocks), len(blocks[0])
    for _ in range(iters):
        a, b = rng.choice(nb, 2, replace=False)
        i, j = rng.integers(k), rng.integers(k)
        x, y = blocks[a][i], blocks[b][j]
        if x == y or y in blocks[a] or x in blocks[b]:
            continue
        blocks[a][i], blocks[b][j] = y, x
        new = _objective(tuple(map(tuple, blocks)), n_items)
        if new <= cur:
            cur = new
        else:
            blocks[a][i], blocks[b][j] = x, y
    return blocks


def _canonical(design: Design) -> Design:
    return tuple(sorted(tuple(sorted(b)) for b in design))


def search_design(n_items: int = N_ITEMS, k: int = BLOCK_SIZE, n_screens: int = N_SCREENS,
                  seed: int = 0, restarts: int = 40, iters: int = 1000, n_finalists: int = 8,
                  n_orders: int = 1500) -> Design:
    """Near-balanced block design: equal appearances by construction, pair co-occurrence
    as even as possible (min sum of squared pair counts; for 8/4/6 the optimum 54 was
    confirmed by exhaustive enumeration), every pair shown together at least once, then
    the highest share of noiseless answer patterns that fix the tier boundaries without tie-break screens."""
    rng = np.random.default_rng(seed)
    found: dict[Design, int] = {}
    for _ in range(restarts):
        d = _canonical(tuple(map(tuple, _local_search(_initial(n_items, k, n_screens, rng),
                                                      n_items, rng, iters))))
        found[d] = _objective(d, n_items)
    best = min(found.values())
    tops = sorted(d for d, s in found.items() if s == best)[:n_finalists]
    rates = [_certain_rate(d, n_items, n_orders, seed) for d in tops]
    return tops[int(np.argmax(rates))]


def relabel(design: Design, seed: int | None, n_items: int = N_ITEMS) -> Design:
    """Per-session presentation: permute topic labels, screen order and in-screen order."""
    if seed is None:
        return design
    rng = np.random.default_rng([seed, 7919])
    perm = rng.permutation(n_items)
    blocks = [tuple(int(perm[i]) for i in rng.permutation(b)) for b in design]
    order = rng.permutation(len(blocks))
    return tuple(blocks[o] for o in order)


# ---------------------------------------------------------------- choices and scoring

def simulate_choices(design: Design | list[Block], utility: np.ndarray,
                     rng: np.random.Generator | None, scale: float = 1.0) -> list[Choice]:
    """MaxDiff logit answers. ``scale == 0``: noiseless (true best / true worst)."""
    out = []
    for b in design:
        b = list(b)
        if scale <= 0 or rng is None:
            u = [utility[i] for i in b]
            out.append((b[int(np.argmax(u))], b[int(np.argmin(u))]))
            continue
        pairs = list(permutations(b, 2))
        v = np.array([(utility[i] - utility[j]) / scale for i, j in pairs])
        v += rng.gumbel(size=len(v))
        out.append(pairs[int(np.argmax(v))])
    return out


def implied_wins(design: Design | list[Block], choices: list[Choice], n_items: int = N_ITEMS) -> np.ndarray:
    """wins[i, j] = number of screens on which i was implied to matter more than j."""
    w = np.zeros((n_items, n_items), np.int64)
    for b, (best, worst) in zip(design, choices):
        for x in b:
            if x != best:
                w[best, x] += 1
            if x != worst and x != best:
                w[x, worst] += 1
    return w


def known_order(wins: np.ndarray) -> np.ndarray:
    """K[i, j]: i is known to matter more than j (majority comparisons, transitively closed,
    with comparisons that sit on a cycle removed). K is a strict partial order."""
    c = wins > wins.T
    n = len(c)
    for k in range(n):                          # Warshall closure
        c |= c[:, [k]] & c[[k], :]
    return c & ~c.T


def counts(design: Design | list[Block], choices: list[Choice], n_items: int = N_ITEMS):
    best = np.zeros(n_items, np.int64)
    worst = np.zeros(n_items, np.int64)
    shown = np.zeros(n_items, np.int64)
    for b, (bi, wi) in zip(design, choices):
        best[bi] += 1
        worst[wi] += 1
        for x in b:
            shown[x] += 1
    return best, worst, shown


@dataclass
class BWSResult:
    score: np.ndarray      # best - worst counts on the core screens
    best: np.ndarray
    worst: np.ndarray
    shown: np.ndarray
    wins: np.ndarray       # implied comparisons, all screens incl. tie-breaks
    known: np.ndarray      # strict partial order from ``known_order``
    order: np.ndarray      # most important first


def rank(core: Design | list[Block], core_choices: list[Choice],
         extra: list[Block] = (), extra_choices: list[Choice] = (),
         hint: np.ndarray | None = None, n_items: int = N_ITEMS) -> BWSResult:
    """Topological order of the known partial order, by (B-W, #best, hint, -index)."""
    best, worst, shown = counts(core, core_choices, n_items)
    score = best - worst
    wins = implied_wins(list(core) + list(extra), list(core_choices) + list(extra_choices), n_items)
    known = known_order(wins)
    h = np.zeros(n_items) if hint is None else np.asarray(hint, float)
    prio = sorted(range(n_items), key=lambda i: (-score[i], -best[i], -h[i], i))
    left = list(prio)
    order = []
    while left:
        for i in left:                          # highest-priority item with no open predecessor
            if not any(known[j, i] for j in left if j != i):
                order.append(i)
                left.remove(i)
                break
    return BWSResult(score, best, worst, shown, wins, known, np.array(order))


def ambiguous_at(known: np.ndarray, items: list[int], k: int) -> list[int]:
    """Items whose membership of the top-k of ``items`` the partial order does not fix."""
    if k <= 0 or k >= len(items):
        return []
    sub = known[np.ix_(items, items)]
    above = sub.sum(0)                          # items known to beat x
    below = sub.sum(1)                          # items x is known to beat
    n = len(items)
    surely_in = (n - 1 - below) <= k - 1
    surely_out = above >= k
    return [items[i] for i in range(n) if not (surely_in[i] or surely_out[i])]


def _boundaries(n_firm: int, n_free: int, quota: tuple[int, int] = TIER_QUOTA) -> list[int]:
    """Cut positions (in the order of non-firm topics) between tiers 4|2 and 2|1."""
    k4 = max(0, quota[0] - n_firm)
    return [k for k in (k4, k4 + quota[1]) if 0 < k < n_free]


def tiebreak_block(res: BWSResult, firm: np.ndarray, quota: tuple[int, int] = TIER_QUOTA,
                   block_size: int = BLOCK_SIZE) -> Block | None:
    """Next tie-break screen, or None if every tier boundary is already determined."""
    free = [int(i) for i in res.order if not firm[i]]
    for k in _boundaries(int(firm.sum()), len(free), quota):
        amb = ambiguous_at(res.known, free, k)
        if len(amb) >= 2:
            pos = {t: p for p, t in enumerate(free)}
            amb.sort(key=lambda t: (abs(pos[t] + 0.5 - k), pos[t]))   # closest to the cut first
            return tuple(sorted(amb[:block_size], key=pos.get))
    return None


def tiers(order: np.ndarray, firm: np.ndarray, quota: tuple[int, int] = TIER_QUOTA) -> np.ndarray:
    """Importance tiers {1,2,4}: firm topics x4, then top / mid quotas over the rest."""
    w = np.ones(len(order), np.int8)
    w[firm] = 4
    free = [int(i) for i in order if not firm[i]]
    k4 = max(0, quota[0] - int(firm.sum()))
    for p, t in enumerate(free):
        w[t] = 4 if p < k4 else (2 if p < k4 + quota[1] else 1)
    return w

