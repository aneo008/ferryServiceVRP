# Solver Improvements & Handoff Notes

This document tracks the **operationally significant** changes to the optimisation
engine — the ones that affect *how the model solves and behaves*, as opposed to
the cosmetic UI refresh and code tidy-up done alongside them.

It records the seven improvements identified during a review of the ILP
formulation, the reasoning behind each, and their status. Four are implemented;
three are deferred as future work.

---

## Summary

| # | Improvement | Effort | Payoff | Status |
|---|-------------|--------|--------|--------|
| 1 | Vehicle symmetry-breaking constraints | Low | Large | ✅ Implemented |
| 2 | Tight, per-instance Big-M | Low | Large | ✅ Implemented |
| 3 | Cached static distance matrix | Low | Large | ✅ Implemented |
| 4 | Single-index `t` / `load` variables | Medium | Medium | ⏳ Pending |
| 5 | Log MIP gap & solve status | Low | Rigour | ✅ Implemented |
| 6 | Warm-start / heuristic dynamic re-solves | Medium | Large | ⏳ Pending |
| 7 | Set-partitioning + column generation, or metaheuristic | High | Scaling | ⏳ Pending |

**Verification of the implemented set (1, 2, 3, 5):** confirmed on the sample
`order.csv` with CPLEX that per-tour, per-port **objective values are identical**
to the pre-change baseline (edits 1–2 are objective-preserving — they may only
change *which* optimum is returned when ties exist), distance matrices are
**element-wise identical**, and total runtime did not regress.

---

## Implemented

### 1. Vehicle symmetry-breaking ✅
**File:** `lpModel.py` (`calculateRoute`)

**Problem.** The fleet is homogeneous, but vehicles are indexed `v = 1..V` as
distinct. Any solution can be relabelled across vehicles into `V!` equivalent
solutions, and branch-and-bound wastes time exploring all of them. This was
likely the single biggest slowdown.

**Change.** Added constraints forcing lower-indexed vehicles to be used first
(`used[v] >= used[v+1]`, where `used[v] = 1` iff vehicle `v` leaves the depot for
a real customer). Guarded to multi-vehicle solves; the single-vehicle dynamic
re-solves are unaffected.

**Why it's safe.** Removing symmetric duplicates does not remove any distinct
solution, so the optimal objective is unchanged.

### 2. Tight, per-instance Big-M ✅
**File:** `lpModel.py` (`calculateRoute`)

**Problem.** A single hardcoded `M = 1000` was reused for both the load-balance
and time-balance constraints. An oversized Big-M weakens the LP relaxation,
giving poor bounds and a deeper search.

**Change.** Replaced the global constant with two values derived from the
instance — `M_load = FERRY_CAPACITY + max(pickup)` and
`M_time = (t range) + max(service) + max(travel)` — and bounded the `t` / `load`
decision variables to their natural ranges so the tighter `M` is provably
non-cutting.

**Why it's safe.** Each `M` is sized to exceed the largest value its constraint
can legitimately take, so no feasible solution is ever excluded — verified by the
identical objective values.

### 3. Cached static distance matrix ✅
**File:** `utils.py`

**Problem.** Inter-zone distances come from a static sea-graph that never
changes, yet `computeDistMatrix` ran a separate Dijkstra for every `(i, j)` pair
— N² shortest-path computations on *every* solve.

**Change.** Compute the full all-pairs distance table once at import
(`_STATIC_DIST`) and look up from it. `computeDistMatrix2` (the dynamic
launch-location path) still builds its augmented graph but now does a single
all-pairs pass instead of N² single-pair calls.

**Why it's safe.** `all_pairs_dijkstra_path_length` returns identical lengths to
per-pair Dijkstra on the same graph — verified element-wise.

### 5. Log MIP gap & solve status ✅
**Files:** `lpModel.py` (`calculateRoute`), `schedule.py`

**Problem.** The solver returns a result at the 60-second time limit with no
record of whether it is provably optimal or just the best found so far. For an
FYP that's a missing piece of rigour.

**Change.** Each solve now appends a row to `outputs/logs/solve_stats.csv` —
`tag, status, gap, objective, fuelCost, penaltyCost, running_time, n_vars,
n_constraints` — and prints a one-line summary. `schedule.py` passes a per-tour,
per-port tag. The function's return signature is unchanged, so no callers needed
updating.

---

## Pending (future work)

### 4. Single-index `t` / `load` variables ⏳
**Where:** `lpModel.py` (`calculateRoute`)

`t[i,v]` and `load[i,v]` are indexed by *node × vehicle*, but each customer is
visited by exactly one vehicle, so its arrival time and load are
vehicle-independent. The unused `(i,v)` combinations bloat the model, and the
penalty term sums over all `v` per customer, adding `V×` redundant
max-linearisation auxiliary variables. Indexing `t` / `load` by node only (with
the depot kept per-vehicle) would shrink the model.

**Deferred because** it rewrites most constraints and so carries the highest
regression risk of the set; it needs careful solve-by-solve verification.

### 6. Warm-start / heuristic dynamic re-solves ⏳
**Where:** `appTools.py` (`addBookingFn`, `deleteBooking`)

When a booking is added or cancelled, the affected tour is re-solved from scratch
with a fresh 60-second budget. Two options: (a) feed the previous solution into
CPLEX as a MIP start (mapped by zone identity) — keeps the exact-solver
architecture and can only speed things up; or (b) replace the full re-solve with
a cheap greedy insertion/removal heuristic — much faster and more "dynamic", but
a new code path that can change which solution is chosen.

**Deferred because** it needs a design decision (warm-start vs heuristic) and is
the main lever for *responsiveness* rather than plan quality.

### 7. Set-partitioning + column generation, or a metaheuristic ⏳
**Where:** architectural

The current 3-index arc-flow formulation has `O(N²V)` binary variables and won't
scale much beyond ~30 nodes within the 60-second cap. A set-partitioning
formulation solved by column generation (branch-and-price), or a metaheuristic
(the unused `deap` dependency hints at an abandoned GA attempt), would scale
further.

**Deferred because** it is a substantial re-architecture — appropriate as a
"future work" direction rather than an incremental change.

---

## Operational bug fixes (behavioural)

These are not part of the seven improvements but **do** change runtime behaviour,
so they belong in a handoff. (Pure refactors, comment fixes, dead-code removal,
and the UI restyle are omitted — they don't affect how the code operates.)

- **`dynamic.py` — idle-launch crash on future tours.** Viewing the app before a
  tour starts drove the position index to `-1`, indexing the trailing `NaN` of a
  not-deployed launch's shorter timetable row and 500-ing every page. Now clamps
  the index at 0 (a not-yet-departed launch sits at its origin port).
- **`static/js/timer.js` — frozen clock & broken handlers.** A `forEach` on a
  single element threw on every page load, and a stray global click handler
  stopped the live clock on the first click anywhere. Rewritten to attach
  handlers only to elements that exist and to keep the clock polling.
- **`app.py` (`/add_ten`) — time-skip now returns you to the current page** via
  `request.referrer` instead of always redirecting to the bookings page.
- **`appTools.py` — booking-deletion crash** from a misplaced bracket in a pandas
  `.loc` filter, which broke deletion when a tour was partially served.
- **`utils.py` — stale launch-location edges** were accumulating across booking
  operations; the edge list is now always reset before adding new edges.

---

## Verifying the implemented changes

With a CPLEX-enabled environment:

```bash
python3 schedule.py        # solves all tours; writes outputs/logs/solve_stats.csv
```

Check that `outputs/logs/solve_stats.csv` reports `status = integer optimal
solution` and `gap = 0.0` for the sample tours, and that the per-tour objective
values match a baseline captured before the changes.
