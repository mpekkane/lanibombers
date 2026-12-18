"""Rule traceability (test plan: Coverage and exit criteria).

Every spec rule ID must be cited by at least one movement test, and by the
reference model or an invariant. Citations are rule IDs in the source text:
"PSH-2", function names such as PSH_1_to_4 or DIG_1_and_2, and ranges such as
"TEL-5 to TEL-7".
"""

import os
import re
from typing import Iterable, Set

from test_scripts.movement_invariants import INVARIANT_RULES

SPEC_RULES = (
    [f"GEN-{i}" for i in range(1, 9)] + [f"EVT-{i}" for i in range(1, 7)]
    + ["FTC-1", "FTC-2"] + [f"CMD-{i}" for i in range(1, 6)] + ["DIG-1", "DIG-2"]
    + [f"PSH-{i}" for i in range(1, 5)] + ["TCE-1", "TCE-2"]
    + [f"TEL-{i}" for i in range(1, 4)] + ["BMB-1"] + [f"GRN-{i}" for i in range(1, 5)]
)

# Rules that no single-step model or invariant can express, with the tests
# that check them instead.
MODEL_EXEMPT = {
    "GEN-1": "the start state; test_actors_start_stopped",
}

PREFIX = r"(GEN|EVT|FTC|CMD|DIG|PSH|TCE|TEL|BMB|GRN)"
HERE = os.path.dirname(__file__)


def cited(text: str) -> Set[str]:
    rules: Set[str] = set()
    for prefix, a, b in re.findall(PREFIX + r"[-_](\d+)(?:\s*to\s*\1-|_to_|_and_)(\d+)", text):
        rules.update(f"{prefix}-{i}" for i in range(int(a), int(b) + 1))
    for prefix, n in re.findall(PREFIX + r"[-_](\d+)", text):
        rules.add(f"{prefix}-{n}")
    return rules


def read(names: Iterable[str]) -> str:
    return "\n".join(open(os.path.join(HERE, n), encoding="utf-8").read() for n in names)


def test_every_rule_is_cited_by_a_test():
    tests = sorted(n for n in os.listdir(HERE)
                   if n.startswith("test_movement_") and n.endswith(".py")
                   and n != "test_movement_traceability.py")
    missing = [r for r in SPEC_RULES if r not in cited(read(tests))]
    assert not missing, f"rules no test cites: {missing}"


def test_every_rule_is_checked_by_the_model_or_an_invariant():
    checked = cited(read(["movement_reference.py"]))
    checked.update(r for rules in INVARIANT_RULES.values() for r in rules)
    missing = [r for r in SPEC_RULES if r not in checked and r not in MODEL_EXEMPT]
    assert not missing, f"rules no reference function or invariant checks: {missing}"
