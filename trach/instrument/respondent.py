"""Simulated respondents: answer a ``Session`` from a known latent profile, with noise.

The "truth" is a row of a synthetic cohort (``trach.synth.make_cohort``). Noise
model (all probabilities per answered item):

  * ``idealise``  q - report disruptive behaviour one level lower (intensity topics)
  * ``error``       - a random +/-1 slip on any level answer (behaviour, tolerance
                      handles that are actually moved, flexibility, sociability)
  * ``not_sure``    - answer "Not sure"
  * ``bws_scale``   - Gumbel scale of the MaxDiff logit (0 = noiseless)
  * latent importance per topic = log2(true weight tier) + N(0, ``importance_jitter``)
  * ``fix_rate``    - when a confirm screen shows an answer that differs from the
                      truth, the respondent goes back and corrects it with this probability

Two modelling choices worth knowing when reading the numbers:
  * the tolerance ruler's "OK up to" handle starts at "no limit"; a student without
    a firm limit never touches it, so no slip can create a spurious firm limit there;
  * a truly unknown behaviour (UNKNOWN in the truth) is always answered "Not sure".
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..model import INTENSITY, N_LEVELS, T, TOPIC_INDEX, TOPICS, UNKNOWN, Cohort, firm_mask
from . import bws
from .adaptive import CohortPriors, Session
from .items import INTERESTS, NOT_SURE, Item


@dataclass(frozen=True)
class NoiseConfig:
    idealise: float = 0.0
    error: float = 0.0
    not_sure: float = 0.0
    bws_scale: float = 0.0
    importance_jitter: float = 0.3
    fix_rate: float = 0.7


NO_NOISE = NoiseConfig()
REALISTIC = NoiseConfig(idealise=0.2, error=0.1, not_sure=0.03, bws_scale=1.0)


class SimulatedRespondent:
    def __init__(self, truth: Cohort, row: int, noise: NoiseConfig = NO_NOISE, seed: int = 0):
        self.truth, self.row, self.noise = truth, row, noise
        self.rng = np.random.default_rng([seed, row])
        self.utility = np.log2(truth.weight[row].astype(float)) + self.rng.normal(0, noise.importance_jitter, T)
        self.reported: dict[str, object] = {}
        self.careful: set[str] = set()       # items being corrected: answered without noise

    # ------------------------------------------------------------ helpers

    def _slip(self, v: int, lo: int, hi: int) -> int:
        if self.rng.random() < self.noise.error:
            v += 1 if self.rng.random() < 0.5 else -1
        return int(min(max(v, lo), hi))

    def _not_sure(self) -> bool:
        return self.rng.random() < self.noise.not_sure

    def true_value(self, item_id: str):
        kind, key = item_id.split(":")
        t = TOPIC_INDEX[key]
        if kind == "beh":
            b = int(self.truth.behaviour[self.row, t])
            return NOT_SURE if b == UNKNOWN else b
        if INTENSITY[t]:
            return int(self.truth.pref[self.row, t]), int(self.truth.acc[self.row, t])
        return int(self.truth.acc[self.row, t])

    # ------------------------------------------------------------ answering

    def respond(self, item: Item):
        value = getattr(self, f"_{item.kind}")(item)
        self.reported[item.id] = value
        return value

    def _behaviour(self, item: Item):
        t = TOPIC_INDEX[item.topic]
        truth = self.true_value(item.id)
        if truth is NOT_SURE or item.id in self.careful:
            self.careful.discard(item.id)
            return truth
        if self._not_sure():
            return NOT_SURE
        b = truth
        if INTENSITY[t] and b > 0 and self.rng.random() < self.noise.idealise:
            b -= 1
        return self._slip(b, 0, int(N_LEVELS[t] - 1))

    def _tolerance(self, item: Item):
        t = TOPIC_INDEX[item.topic]
        truth = self.true_value(item.id)
        if item.id in self.careful:
            self.careful.discard(item.id)
            return truth
        if self._not_sure():
            return NOT_SURE
        if not INTENSITY[t]:
            return self._slip(truth, 1, 3)
        L = int(N_LEVELS[t] - 1)
        p, a = truth
        p = self._slip(p, 0, L)
        a = self._slip(a, 0, L) if a < L else L
        return p, max(a, p)

    def _firm_resolve(self, item: Item):
        firm = list(item.meta["firm"])
        firm.sort(key=lambda k: -self.utility[TOPIC_INDEX[k]])
        return tuple(firm[:item.meta["budget"]])

    def _bws(self, item: Item):
        block = [TOPIC_INDEX[k] for k in item.meta["block"]]
        best, worst = bws.simulate_choices([tuple(block)], self.utility, self.rng, self.noise.bws_scale)[0]
        return bws_keys(best, worst)

    def _flex(self, item: Item):
        t = TOPIC_INDEX[item.topic]
        b = item.meta["behaviour"]
        if self._not_sure():
            return NOT_SURE
        f = int(self.truth.flex[self.row, t])
        f = b if f == UNKNOWN else min(f, b)
        return self._slip(f, 0, b)

    def _confirm(self, item: Item):
        for iid in item.meta["edits"]:
            if self.reported.get(iid, self.true_value(iid)) != self.true_value(iid):
                if self.rng.random() < self.noise.fix_rate:
                    self.careful.add(iid)
                    return f"edit:{iid}"
                break
        return "keep"

    def _sociability(self, item: Item):
        return self._slip(int(self.truth.sociability[self.row]), 0, 4)

    def _conflict_style(self, item: Item):
        return NOT_SURE if self._not_sure() else int(self.truth.conflict_style[self.row])

    def _interests(self, item: Item):
        m = int(self.truth.interests[self.row])
        return tuple(k for i, k in enumerate(INTERESTS) if m >> i & 1)


def bws_keys(best: int, worst: int) -> tuple[str, str]:
    return TOPICS[best].key, TOPICS[worst].key


def run_session(resp: SimulatedRespondent, priors: CohortPriors | None = None,
                seed: int | None = None, max_items: int = 200) -> Session:
    """Drive a session to completion with a simulated respondent."""
    s = Session(priors, seed=seed)
    for _ in range(max_items):
        item = s.next_item()
        if item is None:
            return s
        s.answer(item.id, resp.respond(item))
    raise RuntimeError("session did not finish")


def oracle_tiers(truth: Cohort, row: int, utility: np.ndarray,
                 quota: tuple[int, int] = bws.TIER_QUOTA) -> np.ndarray:
    """The tiers the instrument would produce from perfect answers: firm topics x4, then
    the quota rule over the latent importances. Separates BWS measurement error from the
    gap between the quota rule and the synthetic truth's tier distribution."""
    firm = firm_mask(truth.behaviour[row], truth.acc[row])
    return bws.tiers(np.argsort(-utility, kind="stable"), firm, quota)
