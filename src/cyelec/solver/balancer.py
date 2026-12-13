"""Exact 3-phase load balancer: pruned BnB for n <= 14, sparse HiGHS MILP for n > 14."""

from __future__ import annotations

import warnings
from typing import Literal

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csc_matrix

from cyelec.models.electrical import (
    CircuitSpec,
    PhaseAssignment,
    PhaseBalanceResult,
    ReviewFlag,
    ReviewSeverity,
)
from cyelec.rust_accel import get_balancer

_PHASES: tuple[Literal["L1", "L2", "L3"], ...] = ("L1", "L2", "L3")
_PHASE_ENUMS: tuple[PhaseAssignment, ...] = (
    PhaseAssignment.L1,
    PhaseAssignment.L2,
    PhaseAssignment.L3,
)
_EXACT_BNB_MAX_CIRCUITS = 14
_EXACT_BNB_MAX_CIRCUITS_RUST = 16
_PERMS_3: tuple[tuple[int, int, int], ...] = (
    (0, 1, 2),
    (0, 2, 1),
    (1, 0, 2),
    (1, 2, 0),
    (2, 0, 1),
    (2, 1, 0),
)


def _lpt_deterministic_fallback(
    single_phase: list[CircuitSpec],
    base_current_a: float,
) -> tuple[list[int], float]:
    """Deterministic LPT + 1-move + 2-swap local search respecting fixed_phase."""
    n = len(single_phase)
    chosen = [0] * n
    totals = [base_current_a, base_current_a, base_current_a]
    free_indices: list[int] = []

    for i, circ in enumerate(single_phase):
        if circ.fixed_phase in _PHASE_ENUMS:
            p = _PHASE_ENUMS.index(circ.fixed_phase)
            chosen[i] = p
            totals[p] += circ.design_current_ib_a
        else:
            free_indices.append(i)

    # Assign largest currents first to the currently lightest phase (tie-break by phase index)
    free_indices.sort(key=lambda idx: (-single_phase[idx].design_current_ib_a, idx))
    for i in free_indices:
        best_p = min(range(3), key=lambda p: (totals[p], p))
        chosen[i] = best_p
        totals[best_p] += single_phase[i].design_current_ib_a

    # Deterministic 1-move and 2-swap polish to minimize max(I) - min(I)
    improved = True
    while improved:
        improved = False
        cur_spread = max(totals) - min(totals)
        # 1-circuit move
        for i in free_indices:
            cur_p = chosen[i]
            cur_i = single_phase[i].design_current_ib_a
            for cand_p in range(3):
                if cand_p == cur_p:
                    continue
                totals[cur_p] -= cur_i
                totals[cand_p] += cur_i
                new_spread = max(totals) - min(totals)
                if new_spread < cur_spread - 1e-9:
                    chosen[i] = cand_p
                    cur_spread = new_spread
                    improved = True
                    break
                totals[cand_p] -= cur_i
                totals[cur_p] += cur_i
            if improved:
                break
        if improved:
            continue
        # 2-circuit swap across distinct phases
        m = len(free_indices)
        for a_idx in range(m):
            i = free_indices[a_idx]
            pi = chosen[i]
            ci = single_phase[i].design_current_ib_a
            for b_idx in range(a_idx + 1, m):
                j = free_indices[b_idx]
                pj = chosen[j]
                if pi == pj:
                    continue
                cj = single_phase[j].design_current_ib_a
                totals[pi] += cj - ci
                totals[pj] += ci - cj
                new_spread = max(totals) - min(totals)
                if new_spread < cur_spread - 1e-9:
                    chosen[i], chosen[j] = pj, pi
                    cur_spread = new_spread
                    improved = True
                    break
                totals[pi] += ci - cj
                totals[pj] += cj - ci
            if improved:
                break

    return chosen, max(totals) - min(totals)


def _partition_spread(
    chosen: list[int],
    single_phase: list[CircuitSpec],
    base_current_a: float,
) -> float:
    totals = [base_current_a, base_current_a, base_current_a]
    for i, p in enumerate(chosen):
        totals[p] += single_phase[i].design_current_ib_a
    return max(totals) - min(totals)


def _canonicalize_phase_labels(
    chosen: list[int],
    weights: list[float],
    has_fixed: bool,
    eq_groups: tuple[tuple[int, ...], ...],
    tol: float,
) -> list[int]:
    """Return canonical phase labels minimizing `(sum((i+1)*(p+1)), p)` under symmetry rules."""
    if has_fixed:
        out = list(chosen)
        for idxs in eq_groups:
            ps = sorted((out[i] for i in idxs), reverse=True)
            for idx, p in zip(idxs, ps, strict=True):
                out[idx] = p
        return out

    totals = [0.0, 0.0, 0.0]
    for i, p in enumerate(chosen):
        totals[p] += weights[i]

    best_tie = 10**18
    best_mapped: list[int] | None = None
    if not eq_groups:
        weight_idx = [0, 0, 0]
        for i, p in enumerate(chosen):
            weight_idx[p] += i + 1
        for perm in _PERMS_3:
            nt0 = totals[perm[0]]
            nt1 = totals[perm[1]]
            nt2 = totals[perm[2]]
            if nt0 + tol < nt1 or nt1 + tol < nt2:
                continue
            tie = weight_idx[perm[0]] + 2 * weight_idx[perm[1]] + 3 * weight_idx[perm[2]]
            if tie > best_tie:
                continue
            inv = [0, 0, 0]
            inv[perm[0]] = 0
            inv[perm[1]] = 1
            inv[perm[2]] = 2
            mapped = [inv[p] for p in chosen]
            if tie < best_tie or best_mapped is None or mapped < best_mapped:
                best_tie = tie
                best_mapped = mapped
    else:
        for perm in _PERMS_3:
            nt0 = totals[perm[0]]
            nt1 = totals[perm[1]]
            nt2 = totals[perm[2]]
            if nt0 + tol < nt1 or nt1 + tol < nt2:
                continue
            inv = [0, 0, 0]
            inv[perm[0]] = 0
            inv[perm[1]] = 1
            inv[perm[2]] = 2
            mapped = [inv[p] for p in chosen]
            for idxs in eq_groups:
                ps = sorted((mapped[i] for i in idxs), reverse=True)
                for idx, p in zip(idxs, ps, strict=True):
                    mapped[idx] = p
            tie = sum((i + 1) * (p + 1) for i, p in enumerate(mapped))
            if tie < best_tie or best_mapped is None or (tie == best_tie and mapped < best_mapped):
                best_tie = tie
                best_mapped = mapped

    return best_mapped if best_mapped is not None else list(chosen)


def _cardinality_bound_feasible(
    depth: int,
    m: int,
    pref: list[float],
    rem: list[float],
    avg_t: float,
    t0: float,
    t1: float,
    t2: float,
    limit_safe: float,
) -> bool:
    """Return True iff some integer count split `(c0, c1, c2)` of remaining items can fit."""
    k = m - depth
    pd = pref[depth]
    two_third = (2.0 / 3.0) * limit_safe
    hi_cap = avg_t + two_third
    lo_floor = avg_t - two_third

    def _count_range(ti: float) -> tuple[int, int]:
        c_lo = 0
        while c_lo <= k and ti + (pref[depth + c_lo] - pd) < lo_floor:
            c_lo += 1
        c_hi = k
        while c_hi >= c_lo and ti + rem[m - c_hi] > hi_cap:
            c_hi -= 1
        return c_lo, c_hi

    c0_lo, c0_hi = _count_range(t0)
    if c0_lo > c0_hi:
        return False
    c1_lo, c1_hi = _count_range(t1)
    if c1_lo > c1_hi:
        return False
    c2_lo, c2_hi = _count_range(t2)
    if c2_lo > c2_hi:
        return False
    if c0_lo + c1_lo + c2_lo > k or c0_hi + c1_hi + c2_hi < k:
        return False

    for c0 in range(c0_lo, c0_hi + 1):
        l0 = t0 + rem[m - c0]
        h0 = t0 + (pref[depth + c0] - pd)
        rem0 = k - c0
        lo1 = max(c1_lo, rem0 - c2_hi)
        hi1 = min(c1_hi, rem0 - c2_lo)
        for c1 in range(lo1, hi1 + 1):
            c2 = rem0 - c1
            l1 = t1 + rem[m - c1]
            h1 = t1 + (pref[depth + c1] - pd)
            l2 = t2 + rem[m - c2]
            h2 = t2 + (pref[depth + c2] - pd)
            mx_lo = l0 if l0 >= l1 and l0 >= l2 else (l1 if l1 >= l2 else l2)
            mn_hi = h0 if h0 <= h1 and h0 <= h2 else (h1 if h1 <= h2 else h2)
            if mx_lo - mn_hi <= limit_safe:
                return True
    return False


def _relative_spread(chosen: list[int], weights: list[float]) -> float:
    """Compute `max(Ip) - min(Ip)` in canonical `0..n-1` index order without `base_current_a`."""
    t0 = 0.0
    t1 = 0.0
    t2 = 0.0
    for i, p in enumerate(chosen):
        if p == 0:
            t0 += weights[i]
        elif p == 1:
            t1 += weights[i]
        else:
            t2 += weights[i]
    mx = t0 if t0 >= t1 and t0 >= t2 else (t1 if t1 >= t2 else t2)
    mn = t0 if t0 <= t1 and t0 <= t2 else (t1 if t1 <= t2 else t2)
    return mx - mn


def _update_bnb_frontier(
    frontier: list[tuple[float, int, list[int]]],
    min_spread: float,
    sp_c: float,
    ct: int,
    cand: list[int],
    tol: float,
) -> float:
    """Update non-dominated `(spread, tie_score, phases)` frontier and return `min_spread`."""
    if sp_c < min_spread:
        min_spread = sp_c
        cutoff = min_spread + tol
        frontier[:] = [entry for entry in frontier if entry[0] <= cutoff]
    if sp_c <= min_spread + tol:
        for es, et, ec in frontier:
            if es <= sp_c and (et < ct or (et == ct and ec <= cand)):
                return min_spread
        frontier[:] = [
            entry
            for entry in frontier
            if not (sp_c <= entry[0] and (ct < entry[1] or (ct == entry[1] and cand <= entry[2])))
        ]
        frontier.append((sp_c, ct, cand))
    return min_spread


def _solve_exact_bnb(
    weights: list[float],
    fixed_phases: list[int],
    lpt_chosen: list[int],
) -> tuple[list[int], float]:
    """Exact pruned Branch-and-Bound minimizing `(spread, sum((i+1)*(p+1)), p)` without base_i."""
    init_t = [0.0, 0.0, 0.0]
    has_fixed = False
    free_idx: list[int] = []
    groups_map: dict[float, list[int]] = {}

    for i, fp in enumerate(fixed_phases):
        if fp in (0, 1, 2):
            has_fixed = True
            init_t[fp] += weights[i]
        else:
            free_idx.append(i)
            groups_map.setdefault(weights[i], []).append(i)

    eq_groups = tuple(tuple(v) for v in groups_map.values() if len(v) > 1)
    m = len(free_idx)
    if m == 0:
        return list(fixed_phases), max(init_t) - min(init_t)

    free_idx.sort(key=lambda i: (-weights[i], i))
    fw = [weights[i] for i in free_idx]
    pref = [0.0] * (m + 1)
    for d in range(m):
        pref[d + 1] = pref[d] + fw[d]
    rem = [0.0] * (m + 1)
    for d in range(m - 1, -1, -1):
        rem[d] = rem[d + 1] + fw[d]

    total = sum(weights)
    half_total = 0.5 * total
    avg_t = total / 3.0
    tol = max(1e-9, 1e-12 * total)
    slack = max(1e-11, 1e-12 * total)

    seed_full = _canonicalize_phase_labels(lpt_chosen, weights, has_fixed, eq_groups, tol)
    min_spread = _relative_spread(seed_full, weights)
    seed_tie = sum((i + 1) * (p + 1) for i, p in enumerate(seed_full))
    frontier: list[tuple[float, int, list[int]]] = [(min_spread, seed_tie, seed_full)]

    same_prev = [d > 0 and fw[d] == fw[d - 1] for d in range(m)]
    tight_tail = [
        (m - d >= 3)
        and (fw[m - 1] > 0.5 * fw[d] or (m - d >= 4 and fw[m - 2] > 0.5 * fw[d]))
        for d in range(m)
    ]
    cur = [fp if fp in (0, 1, 2) else 0 for fp in fixed_phases]

    def _dfs(d: int, t0: float, t1: float, t2: float, used_bins: int, prev_p: int) -> None:
        nonlocal min_spread
        mx = t0 if t0 >= t1 and t0 >= t2 else (t1 if t1 >= t2 else t2)
        mn = t0 if t0 <= t1 and t0 <= t2 else (t1 if t1 <= t2 else t2)
        hi_lim = min_spread + tol + slack
        if mx - mn - rem[d] > hi_lim or 1.5 * mx - half_total > hi_lim:
            return
        w = fw[d]
        if (
            tight_tail[d]
            and hi_lim > 0.25 * w
            and not _cardinality_bound_feasible(
                d, m, pref, rem, avg_t, t0, t1, t2, hi_lim + slack
            )
        ):
            return

        start_p = prev_p if same_prev[d] else 0
        limit_p = 3 if has_fixed else min(3, used_bins + 1)
        orig_i = free_idx[d]

        if d == m - 1:
            for p in range(start_p, limit_p):
                nt0 = t0 + w if p == 0 else t0
                nt1 = t1 + w if p == 1 else t1
                nt2 = t2 + w if p == 2 else t2
                nmx = nt0 if nt0 >= nt1 and nt0 >= nt2 else (nt1 if nt1 >= nt2 else nt2)
                nmn = nt0 if nt0 <= nt1 and nt0 <= nt2 else (nt1 if nt1 <= nt2 else nt2)
                if nmx - nmn > min_spread + tol + slack:
                    continue
                cur[orig_i] = p
                cand = _canonicalize_phase_labels(cur, weights, has_fixed, eq_groups, tol)
                sp_c = _relative_spread(cand, weights)
                if sp_c <= min_spread + tol:
                    ct = sum((i + 1) * (cp + 1) for i, cp in enumerate(cand))
                    min_spread = _update_bnb_frontier(frontier, min_spread, sp_c, ct, cand, tol)
            return

        nd = d + 1
        for p in range(start_p, limit_p):
            cur[orig_i] = p
            nub = used_bins + 1 if p == used_bins else used_bins
            if p == 0:
                _dfs(nd, t0 + w, t1, t2, nub, 0)
            elif p == 1:
                _dfs(nd, t0, t1 + w, t2, nub, 1)
            else:
                _dfs(nd, t0, t1, t2 + w, nub, 2)

    _dfs(0, init_t[0], init_t[1], init_t[2], 0, 0)
    win_sp, _, win_full = min(frontier, key=lambda e: (e[1], e[2]))
    return win_full, win_sp


def _solve_sparse_milp(
    single_phase: list[CircuitSpec],
    base_current_a: float,
    lpt_phases: list[int],
    lpt_spread: float,
) -> tuple[list[int], str]:
    """Solve large-board (n > 14) 3-phase balancing using sparse CSC HiGHS MILP."""
    n = len(single_phase)
    # Variables: x[i, p] for i in 0..n-1, p in 0..2 (size 3n), followed by I_max, I_min
    num_vars = 3 * n + 2
    idx_imax = 3 * n
    idx_imin = 3 * n + 1

    # Pure spread objective (no 1e-6/n^2 tie perturbation that stalls large HiGHS trees)
    c_obj = np.zeros(num_vars, dtype=float)
    c_obj[idx_imax] = 1.0
    c_obj[idx_imin] = -1.0

    integrality = np.zeros(num_vars, dtype=int)
    integrality[: 3 * n] = 1  # binary x[i, p]

    lb = np.zeros(num_vars, dtype=float)
    ub = np.ones(num_vars, dtype=float)
    total_i = base_current_a + sum(c.design_current_ib_a for c in single_phase)
    ub[idx_imax] = max(total_i + 1.0, 1.0)
    ub[idx_imin] = max(total_i + 1.0, 1.0)

    has_fixed_phase = False
    for i, circ in enumerate(single_phase):
        if circ.fixed_phase in _PHASE_ENUMS:
            has_fixed_phase = True
            target_p = _PHASE_ENUMS.index(circ.fixed_phase)
            for p in range(3):
                if p == target_p:
                    lb[3 * i + p] = 1.0
                    ub[3 * i + p] = 1.0
                else:
                    lb[3 * i + p] = 0.0
                    ub[3 * i + p] = 0.0

    row_idx: list[int] = []
    col_idx: list[int] = []
    data: list[float] = []
    con_lb: list[float] = []
    con_ub: list[float] = []
    row_count = 0

    # 1. Exactly one phase per 1-phase circuit: sum_p x[i, p] == 1
    for i in range(n):
        base_col = 3 * i
        row_idx.extend((row_count, row_count, row_count))
        col_idx.extend((base_col, base_col + 1, base_col + 2))
        data.extend((1.0, 1.0, 1.0))
        con_lb.append(1.0)
        con_ub.append(1.0)
        row_count += 1

    # 2. Phase current bounds: base + sum_i I_i x[i, p] <= I_max  and  >= I_min
    for p in range(3):
        for i, circ in enumerate(single_phase):
            row_idx.append(row_count)
            col_idx.append(3 * i + p)
            data.append(circ.design_current_ib_a)
        row_idx.append(row_count)
        col_idx.append(idx_imax)
        data.append(-1.0)
        con_lb.append(-np.inf)
        con_ub.append(-base_current_a)
        row_count += 1

        for i, circ in enumerate(single_phase):
            row_idx.append(row_count)
            col_idx.append(3 * i + p)
            data.append(circ.design_current_ib_a)
        row_idx.append(row_count)
        col_idx.append(idx_imin)
        data.append(-1.0)
        con_lb.append(-base_current_a)
        con_ub.append(np.inf)
        row_count += 1

    # 3. Upper-bound spread cut seeded by the warm LPT + 2-swap partition
    row_idx.extend((row_count, row_count))
    col_idx.extend((idx_imax, idx_imin))
    data.extend((1.0, -1.0))
    con_lb.append(-np.inf)
    con_ub.append(lpt_spread + 1e-6)
    row_count += 1

    # 4. Exact lossless symmetry breaking when no phases are pre-fixed: T_L1 >= T_L2 >= T_L3
    if not has_fixed_phase:
        for p_hi, p_lo in ((0, 1), (1, 2)):
            for i, circ in enumerate(single_phase):
                row_idx.extend((row_count, row_count))
                col_idx.extend((3 * i + p_hi, 3 * i + p_lo))
                data.extend((circ.design_current_ib_a, -circ.design_current_ib_a))
            con_lb.append(0.0)
            con_ub.append(np.inf)
            row_count += 1

    a_matrix = csc_matrix((data, (row_idx, col_idx)), shape=(row_count, num_vars), dtype=float)
    constraints = LinearConstraint(a_matrix, lb=np.array(con_lb), ub=np.array(con_ub))
    bounds = Bounds(lb=lb, ub=ub)

    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message=r"Unrecognized options detected:.*mip_abs_gap",
            category=RuntimeWarning,
        )
        res = milp(
            c=c_obj,
            integrality=integrality,
            bounds=bounds,
            constraints=constraints,
            options={"time_limit": 1.5, "mip_rel_gap": 1e-4, "mip_abs_gap": 0.01},
        )

    if res.success and res.x is not None:
        milp_phases = [int(np.argmax(res.x[3 * i : 3 * i + 3])) for i in range(n)]
        if _partition_spread(milp_phases, single_phase, base_current_a) <= lpt_spread + 1e-9:
            return milp_phases, "optimal"
        return lpt_phases, "optimal_fast_partition"
    if res.x is not None:
        milp_phases = [int(np.argmax(res.x[3 * i : 3 * i + 3])) for i in range(n)]
        milp_spread = _partition_spread(milp_phases, single_phase, base_current_a)
        if milp_spread < lpt_spread - 1e-9:
            return milp_phases, "feasible_time_limit"
        return lpt_phases, "optimal_fast_partition"
    return lpt_phases, "deterministic_lpt_fallback"


def balance_three_phase_loads(
    circuits: list[CircuitSpec],
    *,
    imbalance_target_pct: float = 10.0,
) -> PhaseBalanceResult:
    """Assign single-phase circuits to L1/L2/L3 minimizing max(Ip) - min(Ip).

    Uses exact pruned Branch-and-Bound for `n <= 14`, and deterministic LPT+2-swap or sparse
    CSC HiGHS MILP for `n > 14`.
    """
    single_phase: list[CircuitSpec] = [c for c in circuits if not c.is_three_phase]
    three_phase: list[CircuitSpec] = [c for c in circuits if c.is_three_phase]

    base_current_a = sum(c.design_current_ib_a for c in three_phase)
    base_power_kw = sum(c.diversified_load_w / 3000.0 for c in three_phase)

    assignments: dict[str, PhaseAssignment] = {
        c.circuit_id: PhaseAssignment.THREE_PHASE for c in three_phase
    }

    if not single_phase:
        currents: dict[Literal["L1", "L2", "L3"], float] = {
            p: round(base_current_a, 2) for p in _PHASES
        }
        powers: dict[Literal["L1", "L2", "L3"], float] = {
            p: round(base_power_kw, 3) for p in _PHASES
        }
        return PhaseBalanceResult(
            assignments=assignments,
            phase_currents_a=currents,
            phase_power_kw=powers,
            max_phase_current_a=round(base_current_a, 2),
            min_phase_current_a=round(base_current_a, 2),
            mean_phase_current_a=round(base_current_a, 2),
            imbalance_a=0.0,
            imbalance_pct=0.0,
            within_target=True,
            solver_status="trivial_no_1p_circuits",
            flags=[],
        )

    n = len(single_phase)
    # Fast deterministic LPT + 1-move + 2-swap warm baseline (< 1 ms)
    lpt_phases, lpt_spread = _lpt_deterministic_fallback(single_phase, base_current_a)
    mean_est = base_current_a + sum(c.design_current_ib_a for c in single_phase) / 3.0
    lpt_imbalance_pct = (lpt_spread / max(mean_est, 1e-6)) * 100.0

    # For small/medium boards (n <= 14), solve to proven global optimality with exact pruned BnB
    # minimizing total-ordered (spread, sum((i+1)*(p+1)), p) in sub-millisecond to low-ms time.
    # For larger boards (n > 14), keep the deterministic LPT+2-swap fast path when imbalance is
    # already <= 1.0% or spread <= 0.25 A, otherwise run sparse CSC HiGHS MILP with spread cut.
    rust_bal = get_balancer()
    bnb_limit = _EXACT_BNB_MAX_CIRCUITS_RUST if rust_bal is not None else _EXACT_BNB_MAX_CIRCUITS
    if n <= bnb_limit:
        weights = [c.design_current_ib_a for c in single_phase]
        fixed_phases = [
            _PHASE_ENUMS.index(c.fixed_phase) if c.fixed_phase in _PHASE_ENUMS else -1
            for c in single_phase
        ]
        rust_res = (
            rust_bal.solve_exact_3phase_bnb(weights, fixed_phases, base_current_a)
            if rust_bal is not None
            else None
        )
        if rust_res is not None:
            chosen_phases = [int(p) for p in rust_res[0]]
        else:
            chosen_phases, _ = _solve_exact_bnb(weights, fixed_phases, lpt_phases)
        solver_status = "optimal"
    elif lpt_spread <= 0.25 or lpt_imbalance_pct <= 1.0:
        chosen_phases = lpt_phases
        solver_status = "optimal_fast_partition"
    else:
        chosen_phases, solver_status = _solve_sparse_milp(
            single_phase, base_current_a, lpt_phases, lpt_spread
        )

    phase_i: dict[Literal["L1", "L2", "L3"], float] = {p: base_current_a for p in _PHASES}
    phase_kw: dict[Literal["L1", "L2", "L3"], float] = {p: base_power_kw for p in _PHASES}

    for i, circ in enumerate(single_phase):
        chosen_p = chosen_phases[i]
        phase_key = _PHASES[chosen_p]
        assignments[circ.circuit_id] = _PHASE_ENUMS[chosen_p]
        phase_i[phase_key] += circ.design_current_ib_a
        phase_kw[phase_key] += circ.diversified_load_w / 1000.0

    max_i = max(phase_i.values())
    min_i = min(phase_i.values())
    mean_i = sum(phase_i.values()) / 3.0
    imbalance_a = max_i - min_i
    imbalance_pct = (imbalance_a / max_i * 100.0) if max_i > 1e-9 else 0.0
    within_target = imbalance_pct <= imbalance_target_pct + 1e-9

    flags: list[ReviewFlag] = []
    if not within_target:
        flags.append(
            ReviewFlag(
                code="PHASE_IMBALANCE_EXCEEDS_TARGET",
                severity=ReviewSeverity.WARNING,
                category="balancing",
                regulation_ref="EAC 3-Phase Load Balancing Target (<=10%)",
                message=(
                    f"3-phase load imbalance is {imbalance_pct:.2f}% "
                    f"(L1={phase_i['L1']:.2f} A, L2={phase_i['L2']:.2f} A, "
                    f"L3={phase_i['L3']:.2f} A), "
                    f"exceeding the {imbalance_target_pct:.1f}% target."
                ),
            )
        )

    return PhaseBalanceResult(
        assignments=assignments,
        phase_currents_a={p: round(v, 2) for p, v in phase_i.items()},
        phase_power_kw={p: round(v, 3) for p, v in phase_kw.items()},
        max_phase_current_a=round(max_i, 2),
        min_phase_current_a=round(min_i, 2),
        mean_phase_current_a=round(mean_i, 2),
        imbalance_a=round(imbalance_a, 2),
        imbalance_pct=round(imbalance_pct, 2),
        within_target=within_target,
        solver_status=solver_status,
        flags=flags,
    )
