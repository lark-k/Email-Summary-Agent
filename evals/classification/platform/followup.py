"""Update unlocked customer conversations one post at a time."""

import numpy as np


def steps(seq):
    """Process arrivals in order without exposing future reply counts to the model."""
    for t in np.unique(seq["turn"]):
        pos = np.flatnonzero(seq["turn"] == t)
        row = seq["row"][pos]
        assert len(np.unique(row)) == len(row)
        yield int(t), pos, row


def transition(a, au, confirmed, streak, prior_auto, changed_before, seq, pos, cfg):
    new = seq["b_code"][pos]
    proposed = seq["b_top"][pos]
    prob = seq["b_p"][pos]
    fit = seq["b_f"][pos]
    peak = seq["b_score"][pos]
    margin = seq["b_gap"][pos]
    agreement = seq["b_vote"][pos]
    cue = seq["ev_specific"][pos]
    strong = seq["ev_strong"][pos]
    soft = seq["ev_soft"][pos]
    courtesy = seq["ev_thanks"][pos]
    active = seq["b_eligible"][pos]
    gate = seq["b_auto"][pos]
    same = new == a
    known = (a != 12) & (new != 12)
    contrary = known & ~same
    previous = np.where(a == 12, 0.0, prob[np.arange(len(pos)), np.minimum(a, 11)])
    still_in_list = (seq["b_rank"][pos, :3] == a[:, None]).any(1)
    streak = np.where(new == confirmed, streak + 1, 1)
    sequence = np.where((new == confirmed) & gate, prior_auto + 1, gate.astype(int))
    # A category-specific activation requires primary approval and a second temporal or
    # explicit check.
    if cfg["require"] == "explicit":
        positive = cue | (streak >= 2) | ((peak >= 0.9) & soft)
    elif cfg["require"] == "soft":
        positive = soft | (streak >= 2) | (peak >= 0.87)
    else:
        positive = strong | (sequence >= 2) | ((peak >= 0.9) & cue)
    convincing = gate & (peak >= cfg["level"]) & (margin >= cfg["gap"]) & positive & ~courtesy
    prevent = changed_before & contrary
    switch = au & contrary & convincing & ~prevent
    weak = np.isin(new, [7, 9, 10, 11])
    exposure = prob[:, 7] * (proposed != 7) + prob[:, 10] * (proposed != 10)
    threshold = np.where(weak, cfg["protect"], cfg["floor"])
    check = (peak >= threshold) & (margin >= 0.15) & ((agreement >= 0.85) | cue)
    if cfg["need"]:
        check &= positive | ((peak >= 0.9) & ~courtesy)
    if cfg["mass"] > 0:
        check &= (exposure < cfg["mass"]) | (cue & (peak >= 0.75))
    upgrade = (~au) & gate & check & (~contrary | convincing) & ~courtesy
    disputed = au & ~same & ~switch
    concern = (fit < 0.7) | prevent
    if cfg["style"] == "cautious":
        concern |= (~courtesy) & (~still_in_list | positive | (peak >= 0.55))
    elif cfg["style"] == "lost":
        concern |= (~courtesy) & ((~still_in_list) | (previous < 0.1) | cue)
    elif cfg["style"] == "material":
        concern |= (~courtesy) & (cue | ((peak >= 0.70) & (margin >= 0.25)) | (streak >= 2))
    elif cfg["style"] == "repeated":
        concern |= (~courtesy) & (strong | (sequence >= 2) | (peak >= 0.8))
    elif cfg["style"] == "close":
        concern |= (~courtesy) & ((previous < 0.25) | soft | (streak >= 2))
    else:
        raise ValueError(cfg["style"])
    refer = disputed & concern
    hold = disputed & ~concern
    # Unchanged active decisions remain in effect. A weak challenge can be retained or referred.
    allowed = (au & same) | hold | switch | upgrade
    newcode = np.where(hold, a, new)
    reason = np.full(len(a), 2)
    reason[au & same] = 5
    reason[hold] = 6
    reason[refer] = 7
    reason[switch] = 8
    reason[upgrade] = 4
    assert not np.any(allowed & (newcode == 12)) and not np.any(allowed & (newcode != a) & ~active)
    return newcode, allowed, reason, previous, streak, sequence


def replay(seq, cfg, lock="none", locked=None, initial_code=None):
    n = len(seq["idx"])
    m = len(seq["row"])
    code = (seq["a_code"] if initial_code is None else initial_code).copy()
    fixed = np.zeros(n, bool) if locked is None else locked.copy()
    ready = seq["a_auto"].copy() & ~fixed
    ever = ~ready & ~fixed
    pilot = ~ready & ~seq["a_keep"] & ~fixed
    keep = seq["a_keep"].copy()
    count = np.zeros(n, int)
    age = ever.astype(int)
    streak = np.ones(n, int)
    sequence = ready.astype(int)
    last = code.copy()
    events = {
        key: np.zeros(m, dtype)
        for key, dtype in dict(
            prev=int,
            next=int,
            before_auto=bool,
            after_auto=bool,
            reason=int,
            streak=int,
            prev_prob=float,
            locked=bool,
        ).items()
    }
    second = dict(code=code.copy(), auto=ready.copy())
    for turn, pos, idx in steps(seq):
        if lock != "none":
            # If human resolution happens before this post, exclude the field from further
            # model actions. Do not insert human truth as a new prediction.
            limit = {"instant": 1, "one_more": 2, "two_more": 3}[lock]
            fixed[idx] |= age[idx] >= limit
        proposal, allow, why, prior, st, sc = transition(
            code[idx],
            ready[idx],
            last[idx],
            streak[idx],
            sequence[idx],
            count[idx] > 0,
            seq,
            pos,
            cfg,
        )
        fix = fixed[idx]
        proposal[fix] = code[idx][fix]
        allow[fix] = ready[idx][fix]
        why[fix] = 9
        for key, v in dict(
            prev=code[idx],
            next=proposal,
            before_auto=ready[idx],
            after_auto=allow,
            reason=why,
            streak=st,
            prev_prob=prior,
            locked=fix,
        ).items():
            events[key][pos] = v
        count[idx] += allow & ready[idx] & (proposal != code[idx])
        pending = ~allow & ~fix
        age[idx] = np.where(pending, age[idx] + 1, 0)
        keep[idx] = np.where(fix, keep[idx], seq["b_keep"][pos] & (proposal == 12))
        ever[idx] |= pending
        pilot[idx] |= pending & ~keep[idx]
        code[idx] = proposal
        ready[idx] = allow
        streak[idx] = st
        sequence[idx] = sc
        last[idx] = seq["b_code"][pos]
        if turn == 2:
            second = dict(code=code.copy(), auto=ready.copy())
    assert not (count > 1).any()
    return dict(
        code=code,
        auto=ready,
        ever=ever,
        ever_pilot=pilot,
        keep=keep,
        moves=count,
        second=second,
        events=events,
        manual_lock=fixed,
    )
