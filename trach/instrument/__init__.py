"""Survey instrument engine (design §4): content, adaptive session, best-worst scaling,
profile building and simulated respondents.

    items       the instrument as data (story scenes, anchored options), INSTRUMENT_VERSION
    bws         best-worst design search, scoring, tie-breaks, tiers, MaxDiff simulation
    adaptive    Session state machine: ordering, branching, firm-limit budget, consistency checks
    profile     completed sessions -> Cohort; the student-facing "here's what we understood" summary
    respondent  simulated respondents with idealisation / slip / not-sure noise, for recovery tests

Typical use::

    s = Session(priors, seed=student_seed)
    while (item := s.next_item()) is not None:
        s.answer(item.id, ui.ask(item))
    cohort = build_cohort([s, ...], ids)
"""
