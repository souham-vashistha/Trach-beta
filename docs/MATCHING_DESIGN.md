# Trach — Direction for the Roommate Matching System

**Status:** Direction v1 · **Scope:** first-year hostel placement for colleges (India first), doubles and triples · **Evidence:** a small reference engine (`trach/`, `tests/`, `bench/`) exists only to test the claims below on fictional students. It is not the product.

> **Thesis.** A roommate match is not a personality score. It is a *forecast of whether a specific room can agree on a small set of house rules that everyone can live with.* So we measure behaviour, tolerance and willingness to change separately; we score each room by simulating that agreement; we optimise the whole hostel at once under real inventory; and we build the product so that every intake makes the next one measurably better. Every claim in this document is either backed by the reference engine's benchmarks (§12), a cited source, or explicitly marked as a hypothesis to test.

---

## The direction on one page

**Build towards a measurement-first, warden-controlled placement system that corrects itself after move-in, proves its value with a randomised trial, and learns from that trial.**

The simulations in §12.9–12.10 changed the order of priorities in an earlier draft of this summary. The ranking below follows the evidence.

1. **Win on measurement, not on algorithms.** This is where most of the achievable gain is.
   - In the simulated world, giving the engine perfectly known severities gained nothing. Giving it *honest answers* roughly halved recurring disruption (§12.9).
   - The costliest single error is students describing a tidier, quieter version of themselves (§12.9, value of information).
   - Ask three things per room topic: what the student *does*, what they *accept*, and what they *can change*. Anchor answers to clock times and frequencies.
   - Give each student a **budget of 3 firm limits**, and count a strict fan/AC answer against it.
   - Turn stated changes into the roommate agreement, so they are promises, not cheap talk.
   - The survey takes ~6 minutes (§4.7). Validate it with cognitive interviews and test–retest before any real placement. *(§4)*
2. **Correct the match after move-in. This is the second-biggest lever.**
   - At the **week-2 check-in**, each student privately reports what their roommate actually does. That roommate report is the one source that undoes self-flattering answers.
   - Rooms then **re-agree their house rules** with the corrected information.
   - A **swap exchange** moves students who are still past a firm limit.
   - In simulation, re-agreement alone did more than any change to the matching algorithm (§12.9). *(§11)*
3. **Score rooms, not pairs, and plan for misreporting.**
   - Treat each room as a negotiation over house rules, and model load that adds up (guests, noise). A sum-of-pairs model put students in triples past a firm limit (§12.4).
   - The optimiser packs students right up to their *reported* limits, so small reporting errors become real dealbreaker crossings (§12.6).
   - **Robust scoring** (rooms are scored under plausible "what they really meant" versions of the answers) reduces those crossings at almost no cost in friction. It is the recommended production setting; in the reference engine it is opt-in (`ScoringConfig.robust_samples`) because it makes placement about 4× slower. *(§5)*
4. **Optimise the whole hostel; this part is solved.**
   - Coverage first, then friction with a mild fairness penalty (§12.5b).
   - Exact pair scoring, and shortlisted triples that lose nothing measurable (§12.2–12.3).
   - An LP-based MIP solver (HiGHS) with a certified optimality gap; CP-SAT was 37% worse at 200 students and more than twice as bad at 1,000 (§12.1).
   - Don't spend more engineering here until real data says otherwise. *(§6–7)*
5. **Wardens decide; the system drafts.**
   - An exception queue with one reason per unplaced student.
   - Live validation of manual edits.
   - Locked rooms, and reruns that don't reshuffle everything.
   - Override reasons captured as data. *(§8)*
6. **Prove it with a trial, then learn from the trial's control arm.**
   - A pool-split randomised trial against the college's current process: ~470 rooms per arm (2–3 colleges), pre-registered.
   - The control arm's outcomes are also the best data for learning severities. They contain rooms the engine would never choose (§12.9). Randomising among near-equal drafts adds much less.
   - Learn severities only once that data exists. One intake of the engine's own placements is not enough (§12.9).
   - **Kill criterion:** if a 10-question plain survey does as well, sell the workflow and drop the matching premium. *(§9–10, §15)*
7. **Non-negotiable guardrails.**
   - No identity or mental-health inputs.
   - A segregation audit against random placement (food/diet especially).
   - DPDP-compliant consent.
   - A staff-only path for accommodations. *(§13)*

**Deliberately not on the roadmap:**

- Personality-similarity scoring.
- Showing students a compatibility percentage.
- Chat or social features before move-in.
- Building a housing ERP.
- ML before trial outcome data exists.
- More solver work.
- Promising safety or good conduct.

**Why this is the optimal direction, not just a good one.** Two things limit match quality, and the optimiser is neither:

1. **How truthfully students describe themselves.** Fix this with survey design, roommate reports and commitments.
2. **Whether rooms adapt once the truth is known.** Fix this with week-2 re-agreement and swaps.

Solving the hostel is already provably near-optimal and takes seconds. So every marginal hour goes into the survey, the week-2 loop and the warden workflow. The trial then decides whether matching itself is worth a premium.

---

## Contents

1. [What "good" means: outcomes and metrics](#1-what-good-means)
2. [What I keep from the previous plan, and the ten things I change](#2-what-i-keep-and-what-i-change)
3. [System overview](#3-system-overview)
4. [Measurement: the survey is an instrument](#4-measurement-the-survey-is-an-instrument)
5. [The compatibility model: rooms as negotiations](#5-the-compatibility-model-rooms-as-negotiations)
6. [The objective: coverage, friction, fairness](#6-the-objective-coverage-friction-fairness)
7. [Search and optimisation](#7-search-and-optimisation)
8. [The warden product](#8-the-warden-product)
9. [The learning system](#9-the-learning-system)
10. [Proving it works: experiment design](#10-proving-it-works-experiment-design)
11. [After move-in](#11-after-move-in)
12. [Benchmarks from the reference engine](#12-benchmarks-from-the-reference-engine)
13. [Trust, safety, fairness and law](#13-trust-safety-fairness-and-law)
14. [Platform engineering](#14-platform-engineering)
15. [Commercial model](#15-commercial-model)
16. [Roadmap, exit criteria and team](#16-roadmap-exit-criteria-and-team)
17. [Risk register](#17-risk-register)
18. [Open decisions](#18-open-decisions)

---

## 1. What "good" means

Big-tech products fail most often by optimising a proxy nobody checked. So the metric tree comes first, and everything else serves it.

| Layer | Metric | Definition | Why |
|---|---|---|---|
| **North star** | **Room health at week 6** | Share of *students* (not rooms) who report no recurring disruption to sleep, study or use of the room, asked privately at week 6 | Student-level, so a quiet student in a bad room counts as a failure even if the roommate is happy |
| Primary decision metric (experiments) | Recurring-disruption rate | Share of rooms where *either* student reports recurring disruption at week 6 | Same as the previous plan; room-level for power calculations |
| Secondary | Room-change requests by week 10; formal complaints; week-2 pulse | Behavioural and early signals | Requests are rare and late (the Foulkes study: 31 of 90 considered moving, 1 moved) so they cannot be primary |
| Operational | Coverage (students placed in complete rooms), warden override rate, staff minutes per 100 students, job runtime | The buyer's metrics | A match nobody can place is worth nothing |
| **Guardrails** (must not get worse) | Burden of the worst-off decile; subgroup gaps (§13.3); survey completion; unknown-answer rate; follow-up response rate | Prevent wins that come from shifting pain onto a minority or from survivor bias | |
| Counter-metric | Diversity of room composition (language, region, school board) vs. random | Matching on lifestyle must not quietly rebuild regional or caste-correlated enclaves | See §13.3 |

**Rule:** no change ships—rules, weights, model or survey—unless the north star improves or holds, *and* no guardrail regresses beyond a pre-declared threshold. This is enforced by the release process in §9.5, not by good intentions.

---

## 2. What I keep, and what I change

The previous plan is sensible: behaviour over traits, warden review, conservative rules, CP-SAT set packing, a prospective evaluation. I keep all of that in spirit. The ten changes below are where I think it would underperform or fail in production.

| # | Previous plan | Change | Why it matters |
|---|---|---|---|
| 1 | Score each topic pairwise, then add a "joint check" for triples | **Score every room as a negotiation**: for each topic, find the house rule (norm) that is cheapest for the whole room; costs and feasibility fall out of it | One mechanism for doubles and triples; produces the roommate agreement for free; explains itself (§5.2) |
| 2 | "Every pair in a triple can look feasible while the group cannot" as a general concern | **Proved where it can and cannot happen.** For schedule-type and shared-setting topics, pairwise feasibility *implies* room feasibility (Helly property, §5.4). It fails only for **additive load** (guests, noise evenings), which the plan did not model | Correctness. In synthetic cohorts, **about a quarter of triples whose three pairs all work fail as a room** once load adds up; a sum-of-pairs model placed **84 students into triples that break someone's firm limit** (§12.4) |
| 3 | Count compromises with equal weight to avoid false precision | **Elicit importance with best–worst scaling** and use three coarse tiers (1/2/4). Equal counting *is* a weighting—an arbitrary one | Students trade off; asking them to rank trade-offs is far more reliable than rating sliders, and coarse tiers avoid false precision |
| 4 | Students mark firm limits freely | **Firm-limit budget (max 3)** and **public commitments** | Without a budget, marking everything "firm" is a free, dominant strategy. Commitments shown to the roommate make "I can change" costly to fake (§4.4) |
| 5 | Lexicographic: total compromises, then worst-off as tiebreak | **Coverage first, then a convex welfare function** φ(x)=x+γx² over per-student burden | A single tunable "inequality aversion" knob. Measured: the default costs **+1.5% total friction** and cuts the **worst-off student's burden by about a fifth** (8 → 6.5) vs. pure total-minimisation (§12.5b) |
| 6 | Related topics may double count; keep reasons visible | **Disruption channels**: topics map to sleep/focus/space/privacy/comfort; within a channel, cost = max + ½·rest | One bad night that is loud *and* bright is one bad night |
| 7 | OR-Tools CP-SAT | **LP-based MIP (HiGHS) with greedy warm start, CP-SAT as fallback** | Measured on the same candidates and a 30 s limit: CP-SAT was 37% worse at 200 students and 114% worse at 1,000; HiGHS finished in under 2 s at 200. At 1,000 students the full job runs in 19–42 s with a certified gap ≤ 0.1% (§12.1) |
| 8 | Learn later with "a simple model" | **Design for learning from day one**: log everything, and **randomise among near-optimal assignments** with known probabilities | Without this you only ever see outcomes for rooms your own rules chose (selective labels), and you cannot learn which rules are wrong (§9.3) |
| 9 | Re-run keeps confirmed placements fixed | Also add a **minimal-disruption rerun** (penalise changes vs. the last draft) | Wardens lose trust when one edit reshuffles 300 unrelated rooms |
| 10 | Generic compliance | **India-specific**: DPDP Act consent incl. verifiable parental consent for under-18s, food/diet as a behaviour with proxy-discrimination audits, regional-language instruments, WhatsApp/OTP flows | First-years can be 17 (the 2025 Rules exempt educational institutions from parental consent only for permitted purposes, so whether matching qualifies is a question for counsel); diet correlates with religion and caste; a lifestyle matcher can silently segregate (§13) |

---

## 3. System overview

```mermaid
flowchart LR
  subgraph Student["Student app (PWA, multilingual, low-bandwidth)"]
    S1[Story survey] --> S2[Preference summary + confirm]
    S3[Agreement draft] --> S4[Week-2 pulse / Week-6 outcome]
    S5["Something's wrong" button]
  end
  subgraph Warden["Warden console"]
    W1[Hostel + rooms setup] --> W2[Roster import]
    W2 --> W3[Run placement job]
    W3 --> W4[Draft review: room cards, exceptions]
    W4 --> W5[Edit / lock / rerun] --> W6[Approve + export]
  end
  subgraph Core["Matching core"]
    P[Profile builder: answers -> topic levels, tiers, confidence]
    E["Engine: score -> shortlist -> optimise -> explain"]
    X[Exploration: diverse near-optimal drafts]
  end
  subgraph Data["Data + learning"]
    L[(Event log: versioned answers, rules, jobs, edits, outcomes)]
    M[Outcome models + calibration]
    A[Experiment service + fairness gates]
  end
  S2 --> P --> E
  W3 --> E --> X --> W4
  W6 --> L
  S4 --> L
  S5 --> W4
  L --> M --> A --> E
```

**Separation of concerns:**

- **Profile builder** turns raw answers into a versioned, auditable profile. Survey wording can change without touching the engine.
- **Engine** is a pure function `(profiles, rooms, locks, ruleset_version, seed) -> draft`. It is deterministic, so any draft can be reproduced exactly from the log.
- **Learning** never edits the engine directly. It proposes a new ruleset or model version, which goes through offline evaluation, shadow mode and an experiment before release (§9.5).

---

## 4. Measurement: the survey is an instrument

Garbage in, optimal garbage out. The optimiser is the easy part; measurement is where this product wins or loses.

### 4.1 Three answers per topic, never one

For every room topic we ask three separate things:

| Layer | Question form | Stored as |
|---|---|---|
| **Usual behaviour** | Concrete, anchored: *"On a normal weekday, your lights and screen are off by…"* with clock-time options | ordinal level `b` (or *unknown*) |
| **Tolerance** | *"If your roommate's lights are on until ___, that's: fine / I'd rather not but OK / not OK for me"* | preferred cap `p`, acceptable cap `a` (above `a` = firm limit) |
| **Flexibility** | *"If your room agreed lights-off by 23:30, could you reliably do that?"* asked only when it matters (§4.5) | committed floor `f ≤ b` |

This is the "expectations over similarity" principle from the research turned into data. Similarity is never computed directly. Two night owls are compatible because each tolerates the other, not because they are alike.

### 4.2 Room topics (v1)

Topics are chosen because they *happen in the room and affect the other person*. Each has a **kind**: *intensity* (more is more disruptive), *shared setting* (one value for the whole room), and an **aggregation rule** (*max*: you experience the worst single roommate; *sum*: load accumulates).

| Topic | Kind / aggregation | Channel |
|---|---|---|
| Late lights and activity | intensity / max | sleep |
| Early alarms, getting ready | intensity / max | sleep |
| Calls, music, videos aloud | intensity / **sum** (evenings per month) | focus |
| Friends dropping by | intensity / **sum** (visits per month) | space |
| Clutter in shared space | intensity / max | space |
| Food kept or eaten in room (none → packaged → veg → non-veg/eggs) | intensity / max | space |
| Using each other's things | intensity / max | privacy |
| Fan / AC setting | shared setting | comfort |
| *v1.1 candidates:* overnight guests, phone calls with family late at night, lights for prayer or early study, smoking/vaping (usually hostel policy, not matching), bathroom timing (attached bathrooms) | | |

**Not matching inputs (ever):** mental-health history, caste, religion, region, language, disability, sexuality. Accommodations (medical, disability, gender identity) go to a **staff-only accommodation path** that places hard constraints, never into the survey score (§13).

### 4.3 Importance: best–worst scaling, not sliders

Self-rated importance sliders inflate everything to "very important". Instead the student sees 6–8 small sets of four topics: *"Which of these would bother you most? Least?"* A balanced incomplete block design over 8 topics needs about 6 screens. The resulting scores are bucketed into **three tiers (×1, ×2, ×4)**. Coarse tiers are deliberate: precise enough to tell "mildly annoying" from "ruins my sleep", too coarse to pretend to more. Firm-limit topics are automatically top tier. (Louviere, Flynn & Marley, *Best–Worst Scaling*, CUP 2015.)

**What the survey engine showed (§4.7):**

- A perfectly balanced 6-screen design for 8 topics in blocks of 4 does not exist; exhaustive search proves it. The best design shows every topic 3 times and every pair at least once.
- Six screens rarely settle tier boundaries on their own, so up to 2 short **tie-break screens** show only the unresolved topics (~1 extra screen per student).
- Scoring uses the pairwise preferences each screen implies, not raw best-minus-worst counts. Counts mis-rank topics under an unbalanced design even with perfect answers.
- With realistic answer noise, tiers still match a student's true tiers only about three times in four.
- BWS is relative within a student, so it cannot tell "everything matters to me" from "nothing does".

Treat importance tiers as a **soft signal**. Firm limits (absolute) carry the hard weight.

### 4.4 Honesty by design: a mechanism-design view

Every student answers strategically to some extent. We design so that honest answers are the best strategy:

- **Firm-limit budget (max 3).** If firm limits were free, declaring everything firm would be weakly dominant: it only removes candidates who might bother you, and the cost (fewer options) is invisible. A budget forces a real trade-off. Students who need more go to the staff path.
- **Commitments are public.** "I can change to lights-off by 23:30" appears, in the student's own words, in the roommate agreement both people see after matching. Cheap talk becomes a promise to a real person.
- **No scores, no types shown.** Students never see a compatibility number or a personality label, so there is no "right" profile to aim for.
- **Say plainly that lying hurts you.** *"If you describe a tidier version of yourself, you'll be matched with someone who expects that person."*
- **Consistency checks.** Lights-off time vs. alarm time vs. class timetable; tolerance vs. own behaviour (people who do X but reject X in others get a gentle confirm screen, not a penalty).
- **Friend collusion.** Friends will coordinate answers to be roomed together. If the college allows it, offer **mutual requests** explicitly, so gaming becomes unnecessary. Near-identical answer vectors submitted minutes apart are flagged for the warden, never auto-penalised.

### 4.5 Adaptive, short, story-shaped

- **Adaptive branching, used sparingly.** The first design asked flexibility questions only when a student's behaviour exceeded a typical tolerance. Measured, that gating saved ~20 seconds and made placements ~7% worse on true burden, because 99% of students got at least one flexibility question anyway. **Ask flexibility whenever the behaviour could affect a roommate.** Measured length is **~6 minutes, ~47 taps** (§4.7). The earlier "~35 taps" target was not achievable: behaviour, tolerance and best–worst screens alone need ~28.
- **Tolerance as a two-handle ruler.** Show the topic's levels once. One handle marks "fine up to", the other "OK up to", and everything beyond is shaded "not OK for me". The second handle starts at "no limit", so a firm limit takes a deliberate drag. It takes 2–3 taps, and contradictions like "fine at 01:30 but not OK at 00:30" are impossible to enter. A per-level three-way choice would cost 4–5 taps per topic.
- **Story as wrapper, not as measurement.** The day-in-the-dorm story is the frame. Each scene ends in one **anchored behavioural item** with options of equal visual weight. Scenes never ask "what would you do" in hypotheticals where the honest answer is unknowable; they ask what you usually do, then what you'd accept.
- **Anchoring vignettes** for the few unavoidably subjective items (e.g. "how tidy"): students rate two fixed vignettes ("Arjun leaves clothes on the chair for 2–3 days") so we can calibrate each student's personal scale (King, Murray, Salomon & Tandon, *APSR* 2004).
- **Personality** (Big Five, BFI-2 facets) inspires scenes, especially for conflict style ("raises things directly / hints / avoids"), guest notice and borrowing. Conflict style is **not** a matching input in v1. It drives the agreement prompts and check-in priority (§11). The evidence for trait matching is mixed; we treat it as a hypothesis to test offline (§9), not as a matching input.
- **Interests** (anime, cricket, games, books…) are a final tiebreaker and a conversation starter, never a reason to place or separate.

### 4.6 Instrument validation (before any real placement)

| Test | Method | Bar to pass |
|---|---|---|
| Comprehension | 20–30 cognitive interviews per language: "say back what this option means"; "which option felt expected?" | No item with >20% misreading; no "expected answer" effect |
| Test–retest reliability | 10% of beta students retake core items after 2 weeks | Weighted κ ≥ 0.6 per behaviour item; drop or rewrite below |
| Story vs. plain survey | Randomise students to story vs. plain-language version, same engine | Compare completion, unknown rate, reliability and later predictive validity. Pick on data, not delight |
| Differential item functioning | Check item behaviour across language version, gender hostel, school board, home region | Flag items whose meaning shifts |
| Predictive validity (post-beta) | Do stated behaviours predict roommate-reported behaviour at week 6? | Per-topic agreement; low-validity topics lose weight or get rewritten |

### 4.7 What the survey engine measured (simulated respondents)

The survey is built as an engine (`trach/instrument/`): items as data, best–worst design and scoring, an adaptive session with the firm-limit budget and consistency checks, and a completion-screen summary. It was run on 500 simulated respondents whose true answers are known (`bench/instrument_bench.py`). Headline results:

| Measure | Result |
|---|---|
| Length | ~6 min, ~31 screens, ~49 taps (flexibility now always asked) |
| Usual behaviour recovered, realistic noise | exact 72–80%, within one level 99–100% |
| Firm limit present/absent correct | 96–100% |
| Importance tiers vs. perfect-answer tiers | ~73% (within one tier: 98%) |
| Rooms crossing a *true* firm limit when placed on realistic answers | ~19% (0% with exact answers; 0% with noise in importance answers only) |

The last row is the most important number in this document. A survey that is ~75–100% accurate item by item still produces a placement where roughly one room in five crosses a real dealbreaker. Noisy *importance* answers alone cause none of that: the damage comes from behaviour and limits. The optimiser exploits every reported limit to the full. That is why §5.6 (robust scoring) and §11 (week-2 correction) exist, and why survey quality is priority #1.

**Languages:** English + Hindi at launch, then regional languages by partner demand; forward translation, back translation and cognitive interviews per language. **Accessibility:** WCAG 2.2 AA, screen-reader-tested, works on low-end Android over 3G.

---

## 5. The compatibility model: rooms as negotiations

### 5.1 Notation

For student *i* and topic *t*: behaviour $b_i$, committed floor $f_i \le b_i$, preferred cap $p_i$, acceptable cap $a_i$ (firm limit above), importance tier $w_i \in \{1,2,4\}$.

### 5.2 Scoring one room

For a room $G$ and each topic, consider every candidate **norm** $n$ (the house rule: "lights off by 00:30", "friends over weekly at most"):

1. Everyone above the norm must come down to it: $\beta_i = \min(b_i, n)$. This is allowed only if $f_i \le n$ (a confirmed change). The **change cost** is $b_i - \beta_i$ levels.
2. Each member experiences the others: $e_i = \max_{k \ne i} \beta_k$ for *max* topics; for *sum* topics, add the others' monthly frequencies and map back to a level.
3. Feasible only if $e_i \le a_i$ for everyone (nobody pushed past a firm limit).
4. **Tolerance cost** $= w_i \cdot (e_i - p_i)^+$.
5. Choose the norm $n^*$ that minimises the room's total. Ties go to the lowest change: the norm the room already lives by.

For **shared settings** (fan/AC), the norm is the setting itself; cost is $w_i\,|n - \text{ideal}_i|$, feasible within each person's tolerated distance.

**Per-student burden** = change costs + Σ over channels [max tolerance cost in channel + ½ × the rest], plus an **isolation term** in triples (below).

The output is not just a number. It is a draft agreement: for each topic, the norm, who changes, who adapts. That is exactly what the warden's room card and the students' agreement show (§8.3, §11.1).

### 5.3 Why "negotiation" beats pairwise sums

- A triple is *not* the sum of its pairs. A night owl with two early sleepers puts the late-lights cost on **two** people, and the norm must be one rule for all three. Pair sums both double count and miss the shared rule.
- Change costs are paid once per person per topic, however many roommates benefit (the "cap one compromise per person per topic" rule from the previous plan falls out naturally).
- It handles one-sided conflicts automatically: only the person whose tolerance is exceeded pays.

### 5.4 When can a triple fail while every pair works? (a small theorem)

**Claim.** For *max*-aggregated intensity topics and shared-setting topics, if all three pairs of a triple are feasible, the triple is feasible.

**Sketch.** For one topic, the feasible norms for a room form an interval. Its lower end is $\max_k f_k$ (everyone above the norm must be able to reach it). Its upper end is the smallest $a_j$ among people whose tolerance some roommate's usual behaviour exceeds. Pairwise feasibility guarantees every lower bound sits below every upper bound. Intervals on a line that intersect pairwise share a common point (Helly's theorem in one dimension), so a common norm exists. For shared settings, each person's acceptable set is an interval around their ideal; same argument.

**Consequence.** Joint triple checks are only needed for **additive** topics: guests, audio evenings, and anything else that accumulates. Example (a unit test in `tests/`): A tolerates visitors at most weekly; B and C each have friends over weekly. A+B works, A+C works, A+B+C means twice weekly and breaks A's firm limit, unless B and C both commit to monthly. The previous plan's "joint commitments" concern is real, but only here, and it needs a load model it didn't have. How often it bites depends on the load model: in the synthetic benchmark, which rounds combined frequency *up* to the next answer option (a cautious choice to validate with students), about a quarter of pairwise-compatible triples fail on load (§12.4). Even if the real figure is a fraction of that, a sum-of-pairs model would silently place students past their firm limits. Costs still differ between pairs and triples on every topic (§5.3), which is why triples are always scored as rooms.

### 5.5 Triples: the two-against-one risk

Triples carry a social risk that pairs don't: two similar people bond and the third is isolated. This is one of the more replicated findings in residence-hall research: in Baum, Shapiro, Murray & Wideman's (1979) study of tripled dorm rooms, two-person coalitions formed in most rooms and the excluded third roommate reported most of the crowding and loss of control; residents of the pair within a triple looked like residents of doubles. (A later study of 141 first-years found no difference in depression, anxiety or stress between doubles and triples, so the effect is about the isolate, not triples as such.) We add a small burden to the odd-one-out when two members are close on sociability and the third is far from both. The weight is small and will be tested once outcomes exist. Sociability is the proxy in v1; shared schedule is the obvious alternative to test.

### 5.6 Uncertainty

- **Unknown behaviour** is imputed twice: conservatively (cohort 80th percentile) and optimistically (20th percentile).
  - If the room works either way, it is fine, with a small **risk penalty** per unknown.
  - If it works only under the optimistic reading, it is flagged **"needs staff review"** with a large penalty. It is used only when nothing else works, and always visible.
- **Robust scoring (plan for misreporting).** Each room is also scored under several plausible "what they really meant" versions of the answers, drawn from a reporting-error prior:
  - behaviour one level more disruptive than reported;
  - small random slips;
  - over-claimed flexibility;
  - commitments that aren't kept.

  The room's cost blends in the expected cost over those versions, and a version that crosses a firm limit is charged heavily. Rooms that only work if everyone answered exactly right become expensive, so the optimiser stops packing students against their reported limits. Measured (§12.6, §12.9): fewer students end up past a true firm limit, at very little friction cost. It is recommended for production; in the reference engine it is opt-in (`ScoringConfig.robust_samples = 8`) because it makes placement about 4× slower.
- **The prior is learnable, but matching barely needs it.** Week-2 roommate reports (§11) measure, per topic, how far students' self-reports sit from what their roommates observe (`trach/learn/reporting.py`). In simulation the per-topic rates were recovered to within 0.03 on average (`bench/reporting_prior_bench.py`). Robust scoring with the *learned* per-topic prior did no better than with a generic 0.2 prior, or even with the *true* rates: students past a true firm limit were 8.3% vs 7.7% vs 7.9%, against 11.8% without robust scoring. So the learned rates matter for **fixing the survey**, by showing which items people flatter themselves on most (clutter and noise in simulation), not for the matching itself. Learning severities, by contrast, needs trial data (§9).
- **Fragile rooms are flagged for wardens:** rooms that cross a firm limit in many sampled versions.

### 5.7 What the score is not

It is a rule-based comparison of stated answers, not a probability and not a prediction of anyone's conduct. Room cards say so. Once outcome data exists, a calibrated probability model can replace or reweight the rules (§9), and only then do we use the word "risk".

---

## 6. The objective: coverage, friction, fairness

### 6.1 Order of priorities

1. **Hard constraints**: room capacities and eligibility, firm limits, locked placements, staff accommodations.
2. **Coverage**: maximise students placed in complete rooms.
3. **Friction with fairness**: minimise $\sum_i \varphi(B_i)$ + risk/review penalties.
4. **Tiebreak**: shared interests, then stable ordering (determinism).

### 6.2 The fairness knob

$\varphi(x) = x + \gamma x^2$ is a one-parameter family:

- $\gamma = 0$: utilitarian. Minimise total friction; doesn't care who carries it.
- $\gamma \to \infty$: approaches min-max. Protects the worst-off at any cost to everyone else.
- **Default $\gamma = 0.125$**:
  - Among equal totals, prefer the balanced split ($3+3$ beats $6+0$).
  - A small gain for one person never justifies a large rise in total. $8,0,0,0$ still beats $7,7,7,7$, the pathology the previous plan correctly identified.

The college can see the trade-off curve (total vs. worst-off, §12.5) and choose. The default is set on outcome data once available. Min-max-then-total is also available as a policy.

### 6.3 Why not "stable matching"?

Classical stable roommates (Irving, 1985) asks that no two people prefer each other to their assigned partners. It doesn't fit here:

- Students don't rank each other.
- A stable matching may not exist.
- Triples have no clean stability notion.
- Stability ignores room inventory.

The useful notion is **exchange stability**: no two students in different rooms would *both* be better off swapping beds without pushing anyone past a firm limit (Alcalde 1995; finding exchange-stable matchings is NP-hard in general, Cechlárová & Manlove 2005). We don't optimise for it directly. We **audit** it on every draft and report blocking swaps (§12.6), because those are exactly the swap requests wardens will receive in week 3.

---

## 7. Search and optimisation

### 7.1 Pipeline

| Stage | What | Scale (n = 1,000 / 2,000) |
|---|---|---|
| 1. Pair scoring | **Exact, all pairs**, vectorised negotiation | 499,500 / 1,999,000 pairs; ~1.7 s / ~7 s (§12.1) |
| 2. Shortlists | Top K=32 feasible partners per student. **Students with ≤ K options keep all of them** | |
| 3. Triples | Combine two shortlist partners with the student; require all three pairs feasible (necessary, §5.4), then score the triple as a room. Keep top 24 per student; dedupe | ~18k–40k candidate triples |
| 4. Optimise | Set packing MIP (below) | seconds to tens of seconds |
| 5. Widen | Unplaced students with spare beds and untried partners: K 32→64→128, triples 24→48→96, *only around them* | rarely needed (§12) |
| 6. Explain | Room cards, exception queue with reasons | |

**Shortlist loss is measured, not assumed.** On small cohorts we solve the exhaustive problem (every pair and triple) and compare (§12.2). For doubles-only hostels we solve exactly over every feasible pair at n = 500 (§12.3).

### 7.2 Formulation

Binary $x_G$ for each candidate room $G$:

$$\max \sum_G |G|\,x_G \quad \text{s.t.} \quad \sum_{G \ni i} x_G \le 1\ \forall i,\quad \sum_{|G|=s} x_G \le R_s,\quad x_G = 1\ \forall G \in \text{Locked}$$

then, with coverage fixed at its optimum, $\min \sum_G \text{cost}_G\,x_G$. It is solved **lexicographically** (each stage fixes the previous optimum), warm-started from a greedy packing and then from each stage's solution.

### 7.3 Solver choice: measured, not assumed

Set packing has a tight LP relaxation, so **LP-based branch-and-bound** (HiGHS, open source, MIT) proves optimality fast and reports a **certified gap**: how far the draft could be from the best possible for this candidate set. CP-SAT is excellent for scheduling-type problems but its search was much weaker here (§12.1). Production runs HiGHS by default with CP-SAT as a portfolio fallback, and records the gap in every job log. At ≥ 5,000 students (multi-hostel universities) we'd add hostel-level decomposition and large-neighbourhood search; not needed for the beta.

### 7.4 Reruns that don't reshuffle the world

When a warden edits and reruns, the objective adds a **stability term**: a small cost for every room that differs from the previous draft (and locks for confirmed rooms). A rerun after one swap changes a handful of rooms, not three hundred. Reruns are deterministic given `(inputs hash, ruleset version, seed)`.

### 7.5 Exception reasons (for unplaced students)

Each unplaced student gets exactly one primary reason, in priority order:

1. **Firm incompatibility**: no feasible roommate in this hostel.
2. **Missing information**: only feasible if unknown answers are benign.
3. **Room shortage**: beds ran out.
4. **Packing / search limit**: feasible partners are better used elsewhere.

Each reason has a different warden action (accommodation path, chase the student, change inventory, manual placement).

---

## 8. The warden product

### 8.1 Workflow

1. **Set up**: pick the hostel; import or enter rooms (number, capacity 2/3, eligibility, floor/wing); import roster (CSV first; ERP integrations later).
2. **Collect**: live completion dashboard; one-click reminders (WhatsApp/SMS/email); unknown-answer chasers.
3. **Run**: automatic mode (groups + room numbers) or manual mode (groups by size; the warden assigns rooms). Typical run: under a minute.
4. **Review**: exception queue first (sorted by reason), then rooms sorted by fragility and burden. Bulk-approve the clean majority.
5. **Edit**: drag-and-drop swaps with **live re-validation**: "Blocked: Priya's firm limit on late lights", or "+2 burden for Rahul (sleep); OK". Lock rooms. Rerun with minimal disruption.
6. **Approve and export**: CSV/ERP export; final capacity, eligibility and duplicate checks; immutable approval record.

### 8.1a The prototype (`trach/api.py`, `web/warden/`)

A working console runs on fictional students:

- **Layout:** the exception queue grouped by reason, each with its recommended action; a room grid with filters (needs review, fragile, triples, locked); and the room card.
- **Edits:** live checks take 5–25 ms. A blocked edit names *whose* firm limit on *which* topic and why. For example: "S03-00087's firm limit on 'Calls, music or videos out loud' is 'some evenings'; together S03-00001 and S03-00068 come to at least 'most evenings'". An allowed edit shows each student's burden change.
- **Control:** applying an edit needs a reason code. Lock and minimal-disruption rerun keep surviving groups behind the same door.
- **Swaps and approval:** swap-exchange proposals; approval runs final checks, freezes the draft and exports CSV.
- **Audit log:** every action is recorded.

Building it exposed engine gaps that are now fixed: precise blocked reasons, capacity and lock checks, lock-aware swaps, stable room numbers, and two swap bugs. Two console findings shape the product:

- **"Fragile" is the most useful flag.** In a 200-student run, 14 of 91 rooms work only if everyone answered exactly right. Wardens should confirm those rooms' commitments at move-in.
- **The swap exchange finds nothing on a fresh draft** (it's already settled). It earns its place after warden overrides and at week 2, which is where §11 puts it.

### 8.2 Overrides are data

Every edit captures a reason code: personal knowledge, accommodation, request, disagree with suggestion, other. The **override rate by reason** is a primary product metric. A rising "disagree" rate is the earliest warning that the rules are wrong.

### 8.3 Room card (warden view)

- **Fits**: topics where everyone is already aligned.
- **Commitments**: who agreed to change what ("Aman: lights off by 00:30, moves 1 level").
- **Adapts**: who accepts a less-preferred norm.
- **Talk about first**: topics with both a commitment and an adaptation.
- **Flags**: unknown answers, needs review, fragile under noise, two-against-one risk, conflict-avoiders in a room with open issues (prioritised for the week-2 check-in).
- **Disclaimer**: a rule-based comparison of stated answers, not a prediction of conduct.

Students never see other students' answers. They see only the agreed norms (§11.1).

**Example: a real card from the reference engine** (triple T-003, fictional students):

```text
Status: feasible · 1 unknown answer · prioritise week-2 check-in
Fits:      late lights, early alarms, audio, visitors, food, fan/AC
Commits:   S-253 → clutter "cleared weekly" (moves 1 level)
Adapts:    S-004 accepts clutter "cleared weekly"; S-253 accepts borrowing "ask for big things only"
Talk first: clutter in shared space
Burden:    S-004 2.0 · S-136 0.0 · S-253 3.0
Raising issues: S-004 directly · S-136 avoids · S-253 avoids   → two avoiders + an open topic
```

Its agreement draft for the students reads "Lights and activity late at night: at most 'until 00:30' · Friends dropping by: at most 'monthly' · Clutter: at most 'cleared weekly' · Fan/AC: high by default · If something isn't working: say it within a week, privately, and revisit this together."


---

## 9. The learning system

### 9.1 Stages

| Stage | Model | When |
|---|---|---|
| 0 | Rules in this document (expert prior) | Beta |
| 0.5 | **Learn the reporting-error prior** from week-2 roommate reports (per topic: how far self-reports sit from what roommates observe); feeds robust scoring (§5.6) | From the first intake |
| 1 | **Calibrate the rules**: per-channel severity, change and isolation factors fit to outcomes (`trach/learn/calibrate.py`: monotone logistic, room-cluster bootstrap); drop topics with no predictive value | After the trial's first intake, **trained on both arms** (§9.6) |
| 2 | **Directed outcome model**: P(student *i* reports recurring disruption in channel *c* \| own answers, roommates' answers, norms), with monotonic constraints (more mismatch never lowers risk), hierarchical by college | After several thousand rooms across ≥ 3 colleges |
| 3 | Objective uses calibrated risk: $\sum_i \varphi(\hat p_i)$; firm limits stay hard constraints regardless of model | Only after it beats stage 1 in a prospective test |

Rules stay as the fallback and the explanation layer at every stage.

### 9.2 What we log (the event schema is the product's memory)

- Instrument version and every answer with timestamps.
- Derived profile version.
- Ruleset/model version.
- Job inputs hash, seed and candidate statistics.
- The full draft and the K alternative drafts (§9.3).
- Every warden action with reason.
- Final placement, agreement content, pulses and outcomes, and missing follow-ups (missing is not "fine").

### 9.3 Learning from your own decisions: logged randomisation

If the engine always picks the single best draft, every outcome we observe comes from rooms *our rules* chose. We'd never learn whether a "bad" room would actually have been fine: the selective-labels problem (Lakkaraju et al., KDD 2017). The standard fix in large-scale recommendation and ads is **exploration with known propensities**:

1. Solve for the optimum $C^*$.
2. Generate $K$ (e.g. 5) **diverse near-optimal drafts**, each within $(1+\varepsilon)C^*$ of the optimum (ε = 2%) and each differing from the others by at least 5% of rooms.
3. Pick one uniformly at random and log it. Each room's propensity = the share of the K drafts that contain it.

Cost: at most ε extra friction by our own rules, which are themselves uncertain to more than ε. Measured (§12.7): five drafts all within **±0.05%** of each other (the solver stops within 0.1% of optimal, so some alternatives even come out slightly better than the first), yet **~22% of rooms vary** between them. There are many near-equivalent assignments, so exploration is almost free. Benefit: outcome data with variation the rules didn't fully control, enabling **inverse-propensity and doubly-robust estimates** (Dudík, Langford & Li, ICML 2011) of how alternative rules would have performed.

**But it buys less than you'd hope** (§12.9). Near-equivalent drafts are near-equivalent *in the features that matter*, so they add little information about severities. Keep logged randomisation for honest off-policy evaluation of small changes. The trial's control arm is the main source of learning signal (§9.6).

### 9.4 Offline evaluation discipline

- Always evaluate on a **later intake** (temporal split), never a random split of the same intake.
- Report calibration, not just AUC.
- Report per-subgroup error (§13.3).
- Compare against the current ruleset *and* against random-within-firm-limits.

### 9.6 What the simulated world says about learning (§12.9)

1. **Calibrating severities from one intake of the engine's own placements doesn't help, and can hurt.**
   - The engine avoids exactly the rooms that would reveal severities.
   - With a few hundred noisy, partly missing outcomes, the fitted weights are unstable.
   - Even *perfectly* known severities barely change outcomes, because a rich pool lets the optimiser avoid most trade-offs altogether.
2. **The trial's control arm is the best training data.** Random-ish placement produces the high-friction rooms the engine never chooses. Severities learned from the engine's own placements were *anti-correlated* with the truth (rank correlation −0.11). Learned from a pool-split intake, the correlation was +0.50, and two pooled intakes gave the smallest error (§12.9).
3. **The gain from learning is small next to measurement and the week-2 loop, and naive use is dangerous.** Sequence the roadmap accordingly.
   - An earlier draft claimed severities matter more in *scarce* pools. The simulation says the opposite (§12.13). In a small hostel with many firm limits, plugging even the *true* severities into the scoring weights raised disruption by 1.9 points and moved more students past real dealbreakers. The optimiser trades comfort in one channel for rooms closer to a misreported limit in another.
   - Robust scoring helped in every pool, cutting students past a true firm limit by about a third.
   - **Rule:** don't copy outcome coefficients into burden weights. Learn a model of the *outcome itself*, including dealbreaker risk under misreporting. Adopt it only if it beats robust rules v1 prospectively (§9.5).
4. **Non-response is outcome-dependent, and it dominates everything else.** Unhappy students answer less. In the off-policy test (§12.12), every estimator underestimated true disruption by ~3 points, *even for a small change with 92% overlap*. That's larger than the ~1-point differences between rulesets worth detecting.
   - Even a randomised trial with identical follow-up effort in both arms only **attenuates** the bias; it does not cancel it. The bias grows with the disruption rate, so the worse arm loses more unhappy respondents. In simulation the trial understated a true 24-point effect by ~2.6 points (`bench/nonresponse_bench.py`). That's conservative, and acceptable for proving value, but not zero.
   - Weighting week-6 responders by week-2 pulse status (`trach/learn/nonresponse.py`) removed only a little of it in simulation (effect bias −2.6 → −2.0). In the simulated world, week-2 and week-6 outcomes are independent draws given the room. Real room problems persist, so measure how much it helps in the pilot.
   - Worst-case bounds were ~24 points wide, which is uninformative.
   - **The real fix is operational: get unhappy students to answer.** Use phone-first micro-surveys and reminders. Have an RA follow up *in person* with every room the week-2 pulse flags. Track response rate by week-2 status as a first-class metric (§1 guardrails).
5. **Off-policy evaluation is for small changes only, and only with the doubly-robust estimator.**
   - For a *global* change (robust scoring), only 25% of logged students had any chance of the new ruleset's room. Plain inverse weighting then collapsed (−9.5 points); doubly robust held (−1.1).
   - **Rule:** use logged randomisation and doubly-robust off-policy estimates to *screen* candidate changes and to catch regressions. Ship a change only after a prospective A/B against the current ruleset.

### 9.5 Release process (model governance)

offline eval → **shadow mode** (new model scores drafts alongside the live one; wardens see only the live one) → **prospective A/B** on a subset of pools → fairness gate → staged rollout. Each version ships with a model card, a rollback switch and a change log visible to partner colleges.

---

## 10. Proving it works: experiment design

### 10.1 The question

Does using Trach before move-in reduce the recurring-disruption rate compared with the college's existing process, at equal or lower staff time?

### 10.2 Design: randomised pool split (within college)

- Randomly split each hostel's incoming roster into two halves:
  - Half A is placed with Trach.
  - Half B is placed by the college's usual process (including any lifestyle questions it already uses).
- Both halves get the same post-move-in support and the same outcome survey.
- Randomising *students* into pools gives individual-level randomisation without interference between arms. The two pools never share rooms.
- Smaller pools slightly handicap Trach, a conservative bias we accept and report.
- If a college can't split pools, use a **stepped-wedge** design across colleges and intakes. Randomising hostels or wings instead costs power through clustering (design effect, §12.8).

### 10.3 Power

Detecting a drop from 30% to 22% of rooms with recurring disruption (α = 0.05, power 0.8) needs **≈ 470 rooms per arm** (§12.8). One 1,000-student intake is ~450 rooms in total. So the confirmatory trial needs **2–3 colleges or two intakes**. A single college is a pilot, not proof. Pre-register the outcome, analysis and stopping rule; publish the result whichever way it goes. In this market, that is also the best marketing.

### 10.4 Measurement hygiene

- Ask both roommates privately, on their phones, with identical wording in both arms.
- Track follow-up response by arm (the 1977 study's 71% vs 44% response gap is the classic trap); weight or bound for differential attrition.
- Keep the outcome assessor (survey) blind to arm where possible.

---

## 11. After move-in

Research says roommates adapt, and communication and responsiveness predict relationship quality. The match is the start; the product continues.

1. **Agreement (week 1)**: auto-drafted from the room's norms and each person's commitments, edited and accepted together in the app. Two minutes; it turns the matching output into a conversation.
2. **Week-2 pulse and re-agreement: the most valuable step after the match itself.**
   - Each student privately answers four questions about how the room is going, plus **what their roommate actually does** on the topics in their agreement.
   - Roommate-reported behaviour corrects self-flattering answers. Self-reports can't, because the student who idealised is also the one answering.
   - The room's house rules are then **re-proposed** from the corrected profiles and re-accepted in the app.
   - Rooms with conflict-avoiders and open issues are prioritised for a warden or RA check-in.
   - In simulation, re-agreement cut recurring disruption and firm-limit crossings more than any change to the matching algorithm (§12.9).
   - Roommate reports are shown to staff and the engine only, never to the roommate, and only as topic-level corrections, never verbatim.
3. **"Something's wrong" button**: private, routes to housing staff with a mediation script. Safety and serious concerns bypass matching entirely and go straight to staff, with crisis resources shown.
4. **Swap exchange** (`trach/ops.py`):
   - Students wanting to move, plus volunteers, enter a pool. The engine finds **swap cycles** (A→B's bed, B→C's, C→A's) using the *corrected* week-2 profiles.
   - Every requester who moves must gain, and volunteers must not lose. Roommates who stay must not be made worse off, and no room may cross a firm limit.
   - Disjoint cycles are chosen with a MIP: first the most requesters helped, then the largest total gain. Wardens approve.
   - In simulation it helped about a third of requesters, and mostly removed firm-limit crossings that re-agreement couldn't fix (§12.9). It's a complement to re-agreement, not a substitute.
5. **Week-6 outcome survey**: the north-star measurement.

---

## 12. Benchmarks from the reference engine

*Synthetic cohorts from a correlated latent model (chronotype, sociability, tidiness, diet; ~3% unknown answers; firm-limit budget of 3). Four CPU cores. Reproduce with `python -m bench.run_bench`. Raw output: `bench/results.json`.*

> **What these numbers do and do not show.** They test the *machinery*: speed, optimality, shortlist loss, the triple logic, the fairness trade-off and robustness, all under the engine's own rules. They say **nothing** about whether students placed this way actually have fewer problems. Only the trial in §10 can show that. Comparisons with "random" use our own rules as the yardstick, which flatters us by construction.

<!-- BENCH -->

### 12.1 Scale: the complete job, end to end

| Students | Seed | Pair scoring (s) | Candidates (s) | Solve (s) | **Total (s)** | Candidate pairs | Candidate triples | Placed / beds | Certified gap |
|---|---|---|---|---|---|---|---|---|---|
| 1000 | 1 | 1.77 | 2.42 | 38.17 | **42.36** | 24,461 | 19,672 | 999 / 999 | 0.1% |
| 1000 | 2 | 1.71 | 2.31 | 15.23 | **19.25** | 24,455 | 19,712 | 999 / 999 | 0.052% |
| 2000 | 1 | 7.26 | 4.48 | 127.2 | **138.94** | 50,109 | 41,020 | 1999 / 1999 | 0.111% |
| 2000 | 2 | 7.35 | 4.46 | 144.1 | **155.9** | 50,240 | 40,675 | 1999 / 1999 | 0.076% |

Pair scoring is exhaustive (every pair, full negotiation over all norms). *Certified gap* is the solver's proven distance from the best assignment over the candidate set; §12.2–12.3 measure what the candidate set itself costs.

#### Solver comparison (same candidates, same objective, 30 s limit each)

| Students | Candidate rooms | HiGHS (s) | HiGHS objective | CP-SAT (s) | CP-SAT objective | CP-SAT vs best |
|---|---|---|---|---|---|---|
| 200 | 8,155 | 1.7 | 5192 | 32.2 | 7136 | +37.4% |
| 1000 | 44,133 | 37.9 | 15421 | 40.0 | 32994 | +114.0% |

### 12.2 Shortlist loss vs. exhaustive search (doubles + triples)

| Students | Seed | All feasible groups | Exhaustive objective | Loss @ K4/3 (pair/triple) | Loss @ K8/6 (pair/triple) | Loss @ K16/12 (pair/triple) | Loss @ K32/24 (pair/triple) |
|---|---|---|---|---|---|---|---|
| 48 | 1 | 4,733 | 2180 | 1.47% | 0.0% | 0.0% | 0.0% |
| 48 | 2 | 7,149 | 1917 | 10.85% | 0.0% | 0.0% | 0.0% |
| 48 | 3 | 4,524 | 1866 | 1.55% | 0.0% | 0.0% | 0.0% |

Loss = extra objective (convex friction) from searching only shortlisted rooms. Exhaustive search enumerates every pair and every triple.

### 12.3 Doubles-only hostel: exact over every feasible pair

| Students | All feasible pairs | Exact objective | Exact solve (s) | K=32 objective | K=32 solve (s) | Shortlist loss |
|---|---|---|---|---|---|---|
| 500 | 71,543 | 7695 | 63.9 | 7695 | 1.6 | 0.0% |

### 12.4 Triples: joint scoring vs. sum of pairs

| Measure | Value |
|---|---|
| Random triples whose three pairs are all feasible (sampled) | 194,602 |
| …of which the room as a whole is infeasible (additive load) | 25.99% |
| Naive model (triple = sum of pairs): triples placed | 83 |
| …that actually break a firm limit when scored as rooms | 28 rooms / 84 students |
| …true mean burden in its feasible triples | 2.86 |
| Joint (negotiation) model: mean burden in triples | 1.71 |

### 12.5a Against baselines (n = 1,000, same rules used to score every method)

| Method | Rooms crossing a firm limit | Mean burden (feasible rooms) | p90 | Max | Students with zero burden |
|---|---|---|---|---|---|
| random (status quo proxy) | 51.3% | 5.96 | 12.0 | 28.0 | 5.3% |
| random among firm-limit-feasible rooms | 0.0% | 2.83 | 5.0 | 10.0 | 8.2% |
| greedy cheapest-first | 0.0% | 1.42 | 3.0 | 8.0 | 28.3% |
| Trach engine (optimised) | 0.0% | 1.4 | 3.0 | 6.5 | 24.2% |

The *random* row is a proxy for an uninformed status quo; real colleges already use some questions, so the real-world gap will be smaller. That is what §10 measures.

### 12.5b The fairness knob (n = 1,000; all policies scored by the same burden rules)

| Policy | Total burden | Mean | p90 | Worst-off | Zero-burden share | Gini |
|---|---|---|---|---|---|---|
| utilitarian (gamma=0) | 1375.0 | 1.38 | 3.0 | 8.0 | 30.5% | 0.519 |
| convex (gamma=0.125, default) | 1395.0 | 1.4 | 3.0 | 6.5 | 24.2% | 0.447 |
| strongly convex (gamma=0.5) | 1428.0 | 1.43 | 3.0 | 6.0 | 20.1% | 0.401 |
| minimax first, then total | 1395.0 | 1.4 | 3.0 | 6.0 | 24.7% | 0.449 |

### 12.6 Misreporting: placed on reported answers, judged on true answers (n = 1,000)

| Reported answers | Policy | Rooms crossing a *true* firm limit | True mean burden (feasible rooms) |
|---|---|---|---|
| exact answers | rules v1 | 0.0% | 1.22 |
| exact answers | robust scoring | 0.0% | 1.75 |
| 10% of answers off by one level (random) | rules v1 | 3.7% | 1.77 |
| 10% of answers off by one level (random) | robust scoring | 2.0% | 2.23 |
| 20% report one level tidier/quieter (idealisation) | rules v1 | 11.4% | 1.85 |
| 20% report one level tidier/quieter (idealisation) | robust scoring | 9.2% | 2.19 |
| realistic mix (idealise 20%, slips 10%, overclaim 15%, unknown 3%) | rules v1 | 17.0% | 2.37 |
| realistic mix (idealise 20%, slips 10%, overclaim 15%, unknown 3%) | robust scoring | 11.1% | 2.63 |

The optimiser packs students right up to their *reported* limits, so small reporting errors turn into real dealbreaker crossings. This, not solver quality, is the dominant risk; §4 and §11 are the main defences.

Exchange stability: of 39,888 sampled cross-room swaps, **32** (0.08%) would make both swapping students strictly better off without breaking any firm limit.

### 12.7 Exploration: diverse near-optimal drafts

| Draft | Objective | vs. optimum | Rooms shared with optimum |
|---|---|---|---|
| 1 | 15421 | +0.00% | — |
| 2 | 15414 | -0.05% | 84.3% |
| 3 | 15415 | -0.04% | 86.5% |
| 4 | 15417 | -0.03% | 87.3% |
| 5 | 15418 | -0.02% | 91.0% |

All drafts are within ε = 2% of the first (negative = slightly better: the solver stops within 0.1% of optimal). Only **77.7%** of rooms appear in all 5 drafts. The rest carry known propensities < 1, which is what makes unbiased learning possible.

### 12.8 Power for the confirmatory trial

| Baseline rate | Target rate | Rooms per arm (individual randomisation) | Design effect (wings of 60, ICC 0.02) | Rooms per arm (clustered) |
|---|---|---|---|---|
| 30% | 22% | 471 | 2.18 | 1027 |

Baseline and ICC are assumptions to replace with pilot data.

*Benchmark wall time: 1700.0 s on 4 cores.*
### 12.9 The learning loop in a simulated world (3 seeds × 600 students)

Students misreport (idealise 20%, slip 10%, over-claim flexibility 15%), keep 75% of commitments, and have true channel severities the engine does not know (sleep ≫ privacy). Outcome = probability a student reports recurring disruption at week 6 (`trach/sim/world.py`).

| Policy | Students with recurring disruption | Students past a *true* firm limit |
|---|---|---|
| random placement | 36.2% | 33.5% |
| rules v1 (equal severities) | 13.3% | 12.6% |
| rules + oracle severities | 13.1% | 12.9% |
| rules + calibrated severities (1 prior intake) | 12.8% | 11.6% |
| robust scoring | 11.9% | 8.0% |
| robust + week-2 re-agreement | 10.5% | 6.0% |
| robust + re-agreement + swap exchange | 10.3% | 5.1% |
| bound: honest answers, oracle severities | 6.9% | 3.2% |

**Value of information:** which reporting problem costs the most (rules v1, same students):

| World | Disruption | vs. baseline |
|---|---|---|
| baseline world | 13.3% | — |
| no idealisation | 9.7% | -3.6 pts |
| no random answer error | 11.2% | -2.1 pts |
| no over-claimed flexibility | 12.7% | -0.6 pts |
| commitments always kept | 11.9% | -1.4 pts |
| no unknown answers | 12.2% | -1.1 pts |
| lever: better instrument (idealise & error halved) | 10.2% | -3.0 pts |
| lever: agreement raises keeping to 90% | 12.6% | -0.6 pts |
| all reporting errors removed | 5.4% | -7.9 pts |

**Which data teaches the system?** Stage-1 calibration trained on one intake, evaluated on the next:

| Training data | Severity error (mean abs., normalised) | Rank correlation with truth | Next-intake disruption |
|---|---|---|---|
| deterministic optimum | 1.15 | -0.11 | 14.9% |
| random among near-optimal drafts (K=5, eps=2%) | 0.69 | 0.38 | 14.2% |
| pool split: half engine, half random (the trial) | 0.49 | 0.50 | 13.4% |
| pool split, two intakes pooled | 0.39 | 0.40 | 13.5% |

### 12.10 Survey instrument (500 simulated respondents, `bench/instrument_bench.py`)

Columns are noise scenarios: *realistic* = idealise 20%, slips 10%, not sure 3%, noisy best-worst answers; the others switch on one source at a time. *flex_always* asks flexibility whenever behaviour could affect a roommate (now the default).

| Metric | no_noise | realistic | slips_only | idealise_only | bws_noise_only | flex_always |
|---|---|---|---|---|---|---|
| Items per student, mean / p90 | 31.5 / 33 | 31.3 / 33 | 31.5 / 33 | 31.1 / 33 | 31.9 / 34 | 31.5 / 33 |
| Estimated minutes, mean / p90 | 6.2 / 6.4 | 6.2 / 6.5 | 6.2 / 6.4 | 6.1 / 6.4 | 6.3 / 6.6 | 6.2 / 6.4 |
| Taps, mean / p90 | 49.2 / 52 | 49.0 / 52 | 49.1 / 52 | 48.7 / 51 | 49.9 / 53 | 49.2 / 52 |
| Students asked any flexibility item | 100% | 100% | 100% | 100% | 100% | 100% |
| Flexibility items per student | 5.77 | 5.11 | 5.70 | 5.34 | 5.77 | 5.77 |
| Truly flexible topics that were asked | 100% | 87% | 98% | 92% | 100% | 100% |
| Flex floor exact when asked | 100% | 85% | 92% | 92% | 100% | 100% |
| BWS tie-break screens per student | 0.71 | 1.12 | 0.72 | 0.71 | 1.07 | 0.71 |
| Sleep-check prompt shown | 0.2% | 0.2% | 0.2% | 0.2% | 0.2% | 0.2% |
| Own-vs-tolerance prompt shown | 5.2% | 6.6% | 7.4% | 4.6% | 5.2% | 5.2% |
| Firm-limit resolution shown | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| Firm limits per student (truth -> measured) | 1.40 -> 1.40 | 1.40 -> 1.32 | 1.40 -> 1.36 | 1.40 -> 1.40 | 1.40 -> 1.40 | 1.40 -> 1.40 |
| Tier agreement vs synthetic truth (all / intensity) | 75% / 75% | 65% / 66% | 74% / 75% | 75% / 75% | 66% / 66% | 75% / 75% |
| Tier agreement within one tier | 100% | 98% | 100% | 100% | 98% | 100% |
| Tier agreement vs oracle (BWS measurement only) | 100% | 73% | 99% | 100% | 75% | 100% |
| Top-tier recall / precision vs truth | 69% / 94% | 65% / 88% | 69% / 93% | 69% / 94% | 66% / 89% | 69% / 94% |

Per-topic recovery, exact / within one level (no_noise vs realistic):

| Topic | behaviour | pref | acc | firm limit agrees | tier exact |
|---|---|---|---|---|---|
| late_activity | 100%/100% vs 77%/100% | 100%/100% vs 89%/99% | 100%/100% vs 98%/100% | 100% vs 100% | 77% vs 67% |
| early_alarm | 100%/100% vs 77%/100% | 100%/100% vs 90%/99% | 100%/100% vs 97%/99% | 100% vs 99% | 77% vs 68% |
| in_room_audio | 100%/100% vs 78%/99% | 100%/100% vs 90%/100% | 100%/100% vs 98%/100% | 100% vs 99% | 71% vs 64% |
| guests | 100%/100% vs 79%/100% | 100%/100% vs 89%/100% | 100%/100% vs 99%/100% | 100% vs 99% | 76% vs 64% |
| clutter | 100%/100% vs 73%/99% | 100%/100% vs 90%/99% | 100%/100% vs 98%/99% | 100% vs 99% | 75% vs 67% |
| food | 100%/100% vs 73%/99% | 100%/100% vs 90%/99% | 100%/100% vs 95%/100% | 100% vs 96% | 76% vs 69% |
| borrowing | 100%/100% vs 76%/100% | 100%/100% vs 92%/100% | 100%/100% vs 99%/100% | 100% vs 100% | 71% vs 61% |
| fan_ac | 100%/100% vs 89%/100% | 100%/100% vs 100%/100% | 99%/99% vs 98%/99% | 100% vs 100% | 75% vs 62% |

Matching on measured answers, rooms scored with the true answers:

| Scenario | placed | rooms breaking a true firm limit | true mean burden | true p90 burden |
|---|---|---|---|---|
| placed on true answers | 500 | 0 / 229 | 1.85 | 4.00 |
| placed on no_noise answers | 500 | 0 / 229 | 2.05 | 4.00 |
| placed on realistic answers | 500 | 43 / 229 | 3.05 | 7.00 |
| placed on slips_only answers | 500 | 15 / 229 | 2.49 | 5.00 |
| placed on idealise_only answers | 500 | 32 / 229 | 2.40 | 5.00 |
| placed on bws_noise_only answers | 500 | 0 / 229 | 2.11 | 4.00 |
| placed on flex_always answers | 500 | 0 / 229 | 2.05 | 4.00 |

### 12.11 Segregation audit (3 seeds × 600 students)

Fictional opt-in group label correlated with diet (binary label, P(group 1 | vegetarian) = 0.7, overall share ~35%). Isolation index: 0 = as mixed as random placement, 1 = fully separated. Friction and firm-limit crossings are judged on everyone's full original answers, so switching a topic off shows its true cost.

| Placement | Isolation index | Homogeneous rooms | Mean burden | Rooms crossing a firm limit |
|---|---|---|---|---|
| random placement (mean of 20 shuffles) | 0.007 | 48.5% | 6.36 | 50.6% |
| Trach (all topics) | 0.177 | 57.3% | 1.58 | 0.0% |
| Trach, 'Lights and activity late at night' switched off | 0.219 | 59.5% | 1.92 | 8.6% |
| Trach, 'Early alarms and getting ready' switched off | 0.237 | 60.5% | 1.85 | 6.7% |
| Trach, 'Calls, music or videos out loud in the room' switched off | 0.163 | 56.6% | 1.98 | 10.5% |
| Trach, 'Friends dropping by the room' switched off | 0.219 | 59.5% | 1.93 | 11.1% |
| Trach, 'Clutter in shared space' switched off | 0.209 | 59.0% | 1.95 | 9.4% |
| Trach, 'Food kept or eaten in the room' switched off | 0.025 | 49.5% | 1.94 | 10.8% |
| Trach, 'Using each other's things' switched off | 0.256 | 61.5% | 1.82 | 5.6% |
| Trach, 'Fan / AC setting' switched off | 0.231 | 60.1% | 1.66 | 0.0% |
| Trach, food kept as preference but no firm-limit option | 0.177 | 57.3% | 1.58 | 0.0% |
| Trach, food firm limits kept but no preference pull | 0.081 | 52.4% | 2.00 | 0.0% |

### 12.12 Off-policy evaluation against known truth (400 students, K = 5 drafts)

Logged: rules v1, one near-optimal draft at random. Each estimator predicts a candidate ruleset's true disruption rate without deploying it.

| Candidate ruleset | Estimator | True disruption | Bias | RMSE |
|---|---|---|---|---|
| local change: fairness gamma 0.25 | Direct model | 12.9% | -3.5 pts | 3.9 pts |
| local change: fairness gamma 0.25 | IPS | 12.9% | -3.8 pts | 5.3 pts |
| local change: fairness gamma 0.25 | Self-normalised IPS | 12.9% | -3.5 pts | 4.2 pts |
| local change: fairness gamma 0.25 | Doubly robust | 12.9% | -3.3 pts | 4.2 pts |
| global change: robust scoring | Direct model | 12.0% | -1.2 pts | 2.4 pts |
| global change: robust scoring | IPS | 12.0% | -9.5 pts | 9.6 pts |
| global change: robust scoring | Self-normalised IPS | 12.0% | -2.6 pts | 4.9 pts |
| global change: robust scoring | Doubly robust | 12.0% | -1.1 pts | 2.9 pts |

*local change: fairness gamma 0.25*: overlap 92% of logged students, effective sample 248 of 312. *global change: robust scoring*: overlap 25% of logged students, effective sample 60 of 312.

### 12.13 Scarce pools: severities vs. robust scoring (4 seeds, simulated world)

| Pool | Disruption: rules v1 | …true severities | …robust scoring | Past true firm limit: rules v1 | …true severities | …robust scoring |
|---|---|---|---|---|---|---|
| rich pool: 600 students | 13.2% | 13.3% | 11.9% | 12.2% | 12.8% | 8.1% |
| scarce pool: 120 students | 13.7% | 14.0% | 12.9% | 11.6% | 13.0% | 7.8% |
| scarce pool: 120 students, firm limits x2 | 17.5% | 19.4% | 16.7% | 19.2% | 23.3% | 15.1% |

Plugging even the *true* outcome severities into the scoring weights makes tight pools worse: the optimiser trades comfort in one channel for rooms closer to someone's real dealbreaker in another. Robust scoring helps in every pool.


<!-- /BENCH -->

---

## 13. Trust, safety, fairness and law

### 13.1 Data protection (India)

- The **Digital Personal Data Protection Act, 2023** applies. Purpose-limited notice and consent, data minimisation, retention limits, breach notification, and rights to access and correct.
- **Children's data**: the Act requires verifiable parental consent for under-18s, and many first-years are 17 at intake. The **DPDP Rules, 2025** (notified 13–14 November 2025, phased over ~18 months to roughly May 2027) **exempt educational institutions** from the parental-consent requirement *when processing is limited to permitted purposes*.
  - Whether roommate matching run by a vendor on the college's behalf falls within that exemption is an open legal question.
  - **Direction:** contract as the college's processor; get a written legal opinion before the beta; build a parental-consent flow anyway as the safe default for under-18s.
- Students must be able to choose a **non-survey route** (college's default process) without penalty.

### 13.2 Data handling

- Collect only room-relevant answers.
- Raw answers are deleted or aggregated after the outcome window (e.g. end of first semester + 3 months).
- De-identified data is kept for model training only with consent.
- Data stays in India (e.g. AWS Mumbai).
- Per-college tenant isolation; role-based access (wardens see their hostel only); every read of student data is audit-logged.
- Students can see and correct their profile summary before matching.

### 13.3 Fairness and proxy discrimination

- **Food is the sharpest case.** "Food kept in room" is a genuine source of friction in Indian hostels, and a vegetarian room is a legitimate preference. It also correlates with religion and caste.
  - We model the *behaviour* and *tolerance* only.
  - We never infer or store group identity.
  - We audit outcomes for unintended segregation.
- **Segregation audit** (`trach/fairness.py`, results in §12.11). Matching never sees identity. The audit does, on opt-in, separately stored, access-restricted data:
  - **Isolation index:** the average share of same-group roommates, rescaled so random placement = 0 and full separation = 1.
  - **Homogeneous-room share.**
  - **Attribution:** re-run placement with each topic switched off, one at a time. The drop in the index is the segregation that topic carries.

  **Measured (§12.11, 3 seeds):**
  - Trach's placements had an isolation index of 0.18; random placement had 0.01. Food carries nearly all of it: switching food off brings the index to 0.03, but 11% of rooms then cross a real food dealbreaker.
  - Removing only the food firm-limit option changes nothing, because the pull comes from the food *preference*.
  - **Keeping food dealbreakers as hard rules but dropping the food preference cost more than halves the index (0.18 → 0.08) with no dealbreaker crossings.** The price is 27% more everyday friction (mean burden 1.58 → 2.00).

  That trade-off is a college policy decision. Show it to them with these numbers; don't make it silently.

  **Policy:** if the index exceeds a pre-declared threshold, change the *proxy topic*, never add identity to matching. For example, split "food kept in the room" into storage and eating rules, or offer it only as a preference without a firm-limit option. Then re-measure both the index and the friction cost (§12.11 measures exactly that trade-off). Random assignment has documented benefits for cross-group contact (Albuja et al., 2024), and we must not destroy them by accident.
- **Who carries the burden**: report burden distributions and placement coverage by subgroup and for students with few eligible matches. "Hard-to-match" students must not systematically land in the worst rooms.
- **Gender**: hostels are typically gender-segregated. Placement runs per hostel. Trans and non-binary students are handled through the staff accommodation path, never inferred.

### 13.4 Safety boundaries

- Matching never uses mental-health information.
- The app never promises safety or good conduct.
- Serious concerns route to humans.
- The engine never auto-finalises: a warden approves every placement.

### 13.5 Security programme

Encryption in transit and at rest; SSO/OTP; least privilege; quarterly access review; penetration test before beta; DPIA; SOC 2 Type I → ISO 27001 roadmap as procurement demands.

---

## 14. Platform engineering

| Concern | Decision |
|---|---|
| Frontend | Student PWA (mobile-first, offline-tolerant, multilingual) + warden console (desktop). Built with the `frontend-design` skill as agreed |
| API | Typed REST/JSON; OpenAPI; idempotent job submission |
| Engine | Python service (`trach/`), stateless workers on a job queue; HiGHS + OR-Tools; pinned versions; container per ruleset version |
| Storage | Postgres with row-level tenant isolation; object storage for job artifacts (inputs hash, drafts, alternatives); append-only event log → analytics warehouse |
| SLOs | Placement job for 2,000 students ≤ 2 min p95 (measured 139–156 s: **not yet met**. About a third of it is the coverage stage, which the greedy-start shortcut skips only when greedy already fills every bed, and at 2,000 it doesn't. Next steps: a repair heuristic to complete the greedy packing, or a single weighted objective instead of two stages); survey screen ≤ 2 s p95 on 3G; 99.5% availability during intake windows (they are seasonal and spiky: scale for August) |
| Observability | Job metrics (stage timings, candidate counts, solver gap, unplaced by reason), survey funnel, override rates, alerting on solver gap > 1% or unknown-rate spikes |
| Reproducibility | `draft = f(inputs_hash, ruleset_version, seed)`. Any historical draft can be regenerated bit-for-bit for audits and disputes |
| Testing | Unit tests of every rule (one-sided conflict, firm limits, confirmed change, additive triples, Helly property, channel dedup, unknowns → review); integration tests (inventory, locks, odd rosters, manual mode, determinism); exhaustive-vs-shortlist regression; perf regression at 1k/2k |
| Integrations | CSV first; then campus ERPs and hostel-management modules via import/export adapters |

---

## 15. Commercial model

- **Buyer**: Dean of Students, Chief Warden or Registrar at private universities and large engineering, medical and management colleges with compulsory first-year hostels. **User**: wardens. **Beneficiary**: students and parents.
- **Wedge**: wardens currently allocate hundreds of rooms by spreadsheet in a few chaotic days before move-in. Day-one value is **staff time and fewer week-3 swap requests**, measurable in the first intake, before outcome data exists.
- **Pricing structure**:
  - Pilot at low or no cost in exchange for evaluation data and a case study.
  - Then a per-bed annual licence with tiers (core placement → outcomes analytics and swap exchange → multi-hostel and ERP integration).
  - Price levels to be set from measured staff-time savings and willingness-to-pay interviews, not guessed here.
- **Moat**: not the algorithm (this document gives it away). The **outcome dataset and the calibrated models** that only exist after several intakes of logged, partly randomised placements, plus warden workflow lock-in and published evidence.
- **Competition**: global housing suites (StarRez, RoomSync) and Indian campus ERPs' hostel modules. They allocate rooms; few measure outcomes. **Lead with evidence.**
- **Kill criterion**: if a 10-question plain survey with simple rules performs as well in the trial, ship that and charge for workflow, not "AI matching".

---

## 16. Roadmap, exit criteria and team

| Phase | Duration | Deliverables | Exit criteria |
|---|---|---|---|
| **0. Foundations** (now) | 4–6 wks | Reference engine ✔, instrument v0 (EN/HI), cognitive interviews (n≈25), warden console prototype on fictional students, DPIA draft | Items pass comprehension bar; wardens complete a mock placement unaided in < 1 hour |
| **1. Shadow pilot** | 1 intake, 1 college | Run alongside the existing process; wardens compare. **Run the week-2 pulse with roommate reports in both groups**: it measures how far self-reports sit from reality per topic, which is the input robust scoring and survey revisions need most | ≥ 90% of suggestions placeable; staff time not higher; override reasons understood; per-topic self-vs-roommate gap measured |
| **2. Randomised trial** | 1–2 intakes, 2–3 colleges | Pool-split RCT, pre-registered; agreement + week-2 re-agreement + swap exchange **in both arms** (so the trial isolates the value of matching); stage-1 calibration trained on both arms afterwards | Pre-registered effect on recurring disruption, no guardrail regression. Else simplify or stop |
| **3. Learn and scale** | ongoing | Stage-1 calibration, then stage-2 model through §9.5; ERP integrations; regional languages | Each model version beats its predecessor prospectively |

**Team for phases 0–2 (≈6):**

- PM/founder
- 2 full-stack engineers
- 1 optimisation/ML engineer (owns `trach/`, experiments)
- 1 designer (student story + warden console)
- Part-time survey methodologist
- Part-time college-success lead

---

## 17. Risk register

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| **Students idealise themselves: the top risk.** In simulation it costs more than every other error source, and the optimiser turns small misreports into real dealbreaker crossings (§12.6, §12.9) | High | High | Anchored items; public commitments; robust scoring with a learned reporting-error prior; week-2 roommate reports and re-agreement; swap exchange; test–retest and predictive-validity checks per topic |
| Everyone marks everything firm | High without budget | High | Firm-limit budget; staff path for genuine needs |
| Matching rebuilds caste/region enclaves via proxies | Medium | Severe | No identity inputs; segregation audit vs. random; constraints if needed |
| Shortlisting strands hard-to-match students | Medium | High | Keep all options for small lists; widening; exhaustive regression tests; subgroup coverage report |
| Rules are wrong and we can't tell | High | High | Logged randomisation; override-reason analytics; prospective evaluation |
| Low follow-up response biases outcomes | High | High | Phone-first micro-surveys, reminders, equal effort per arm, attrition bounds |
| Wardens don't trust or don't use drafts | Medium | Severe | Explanations, live validation, minimal-disruption reruns, approval control stays with them |
| Single-college pilot is mistaken for proof | High | Medium | Power analysis in sales material; multi-college trial design |
| Data breach / consent failure with minors | Low | Severe | DPDP compliance, parental consent flow, India residency, minimisation, pen-test |
| Seasonal load spike at intake | High | Medium | Queue-based jobs, pre-scaled capacity; the 2,000-student job (139–156 s) misses the 2-minute target until the coverage stage is sped up (§14) |

---

## 18. Open decisions

1. **Student completion screen.** *Recommendation:* show a **room-preference summary with an edit option** ("Here's what we understood: lights off ~00:30; firm limit: no non-veg in room; you can move lights-off earlier by an hour"). It doubles as a data-quality check (students catch misreadings) and sets the expectation that the answers become house rules. Then a simple confirmation with dates. Avoid an example pairing: it invites gaming and creates expectations we can't control.
2. **Mutual friend requests**: allow, cap, or disallow? A per-college policy; we default to *allowed if both request and the room is feasible*.
3. **Fairness default γ**: start at 0.125; revisit after the first outcomes.
4. **Exploration ε**: 2% in the trial. Disclose in the college agreement that placements are chosen among equally good options at random.
5. **Which partner colleges** for the 2–3-college trial: drives languages and integrations.

---

### References

Previous draft's sources remain relevant: Niu & Brown (2023); Li et al. (2022); Wetzel et al. (1979); Kurtz & Sherker (2003); Furr & Wood (2013); Markey & Kurtz (2006); Canevello & Crocker (2010); Bahns et al. (2013); Foulkes et al.; Eisenberg et al. (2013); Roby et al. (1977); Roje et al.; Albuja et al. (2024); Soto & John (2017, BFI-2). Added here:

- Irving, R. W. (1985). An efficient algorithm for the "stable roommates" problem. *J. Algorithms*.
- Alcalde, J. (1995). Exchange-proofness or divorce-proofness? Stability in one-sided matching markets. *Economic Design*.
- Cechlárová, K. & Manlove, D. (2005). The exchange-stable marriage problem. *Discrete Applied Mathematics*.
- Louviere, J., Flynn, T. & Marley, A. (2015). *Best–Worst Scaling*. Cambridge University Press.
- King, G., Murray, C., Salomon, J. & Tandon, A. (2004). Enhancing the validity and cross-cultural comparability of measurement in survey research. *APSR*.
- Lakkaraju, H. et al. (2017). The selective labels problem. *KDD*.
- Dudík, M., Langford, J. & Li, L. (2011). Doubly robust policy evaluation and learning. *ICML*.
- Baum, A., Shapiro, A., Murray, D. & Wideman, M. (1979). Interpersonal mediation of perceived crowding and control in residential dyads and triads. *Journal of Applied Social Psychology*.
- Albuja, A., Gaither, S., Sanchez, D. & Nixon, J. (2024). Testing intergroup contact theory through a natural experiment of randomized college roommate assignments in the United States. *JPSP* 127(2), 277–290.
- Huangfu, Q. & Hall, J. (2018). Parallelizing the dual revised simplex method. *Math. Prog. Computation* (HiGHS).
- Digital Personal Data Protection Act, 2023 (India) and the DPDP Rules, 2025.
