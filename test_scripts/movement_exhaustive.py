"""Runner for the exhaustive single-step suite (test plan: Exhaustive single-step tests).

Every case runs on the game code in both locality fills and on the reference
model. A case fails if the two fills give different outcomes (locality), if
the game code differs from the model (mismatch), if an invariant fails, or if
the step raises. Cases run in worker processes.
"""

from __future__ import annotations

import logging
import multiprocessing
import os
import random
import traceback
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from test_scripts import movement_cases as mc
from test_scripts.movement_reference import predict

CHUNK = 2000
REGRESSION_FILE = os.path.join(os.path.dirname(__file__), "movement_regression_cases.txt")


@dataclass(frozen=True)
class Failure:
    kind: str       # "locality", "mismatch", "invariant", "error"
    field: str      # first differing outcome field, invariant ID or exception type
    case: mc.Case
    detail: str


def _first_difference(a: dict, b: dict) -> str:
    return next(k for k in a if a[k] != b[k])


def check_case(case: mc.Case) -> List[Failure]:
    failures: List[Failure] = []
    outcomes = []
    for fill in mc.FILLS:
        try:
            outcome, violations = mc.run_case(case, fill)
        except Exception as e:  # noqa: BLE001 - report every crash as a failure
            tb = traceback.format_exc(limit=4)
            return [Failure("error", type(e).__name__, case, tb)]
        outcomes.append(outcome)
        for v in violations:
            failures.append(Failure("invariant", v.split()[0], case, f"fill={fill}: {v}"))
    if outcomes[0] != outcomes[1]:
        field = _first_difference(outcomes[0], outcomes[1])
        failures.append(Failure("locality", field, case,
                                f"hard={outcomes[0]}\nempty={outcomes[1]}"))
    expected = predict(case)
    if outcomes[0] != expected:
        field = _first_difference(expected, outcomes[0])
        failures.append(Failure("mismatch", field, case,
                                f"game ={outcomes[0]}\nmodel={expected}"))
    return failures


def _init_worker() -> None:
    logging.disable(logging.CRITICAL)
    mc.install_fake_clock()


def check_chunk(cases: Sequence[mc.Case]) -> Tuple[int, List[Failure]]:
    failures: List[Failure] = []
    for case in cases:
        failures.extend(check_case(case))
    return len(cases), failures


def select_cases(fraction: float = 1.0, seed: int = 0) -> List[mc.Case]:
    cases = list(mc.enumerate_cases())
    if fraction < 1.0:
        cases = random.Random(seed).sample(cases, max(1, int(len(cases) * fraction)))
    return cases


def run(cases: Sequence[mc.Case], processes: Optional[int] = None) -> Tuple[int, List[Failure]]:
    chunks = [cases[i:i + CHUNK] for i in range(0, len(cases), CHUNK)]
    processes = (processes or int(os.environ.get("MOVEMENT_EXHAUSTIVE_PROCESSES", "0"))
                 or os.cpu_count() or 1)
    total, failures = 0, []
    ctx = multiprocessing.get_context("forkserver")
    pool = ctx.Pool(processes, initializer=_init_worker)
    try:
        for n, chunk_failures in pool.imap_unordered(check_chunk, chunks):
            total += n
            failures.extend(chunk_failures)
    finally:
        # close + join (not terminate) so workers exit normally; coverage
        # measurement in the workers relies on that.
        pool.close()
        pool.join()
    return total, failures


def report(failures: List[Failure], per_group: int = 3) -> str:
    groups: Dict[Tuple[str, str], List[Failure]] = defaultdict(list)
    for f in failures:
        groups[(f.kind, f.field)].append(f)
    lines = []
    for (kind, field), items in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"{kind} / {field}: {len(items)} cases")
        for f in items[:per_group]:
            lines.append(f"  {f.case.line()}")
            lines.extend("    " + line for line in f.detail.splitlines())
    return "\n".join(lines)


def save_regressions(failures: List[Failure]) -> None:
    """Keep each failing case as a one-line fixture (procedure step 4)."""
    known = set(load_regressions())
    new = [f.case for f in failures if f.case not in known]
    if not new:
        return
    with open(REGRESSION_FILE, "a", encoding="utf-8") as fh:
        for case in dict.fromkeys(new):
            fh.write(case.line() + "\n")


def load_regressions() -> List[mc.Case]:
    if not os.path.exists(REGRESSION_FILE):
        return []
    from game_engine.entities.dynamic_entity import Direction  # noqa: F401 - used by eval
    env = {"Case": mc.Case, "Direction": Direction}
    with open(REGRESSION_FILE, encoding="utf-8") as fh:
        return [eval(line, env) for line in fh if line.strip()]  # noqa: S307 - own fixture file
