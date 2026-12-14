"""Mutation testing of game_engine/movement.py (test plan: Coverage and exit criteria).

Generates mutants of the movement module with simple AST operators (flipped
comparisons, swapped and/or, removed `not`, changed numbers and arithmetic,
negated conditions, deleted statements) and runs the movement tests against
each one. A mutant is killed if a test fails. The target is at least 95 %
killed; every survivor is printed for review (some are equivalent mutants that
no test can kill).

Phase 1 runs the fast suites plus a 1 % exhaustive sample, many mutants in
parallel, each in its own copy of the code. Phase 2 re-runs the survivors
against the full exhaustive suite.

    .venv/bin/python -m test_scripts.mutate_movement [--jobs 16] [--limit N]
"""

from __future__ import annotations

import argparse
import ast
import copy
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Iterator, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET = os.path.join("game_engine", "movement.py")
COPY_DIRS = ("common", "game_engine", "test_scripts", "cfg")
FAST_TESTS = [
    "test_scripts/test_movement_basic.py", "test_scripts/test_movement_objects.py",
    "test_scripts/test_movement_teleports_grenades.py", "test_scripts/test_movement_render.py",
    "test_scripts/test_movement_timing.py", "test_scripts/test_movement_scenarios.py",
    "test_scripts/test_movement_fuzz.py", "test_scripts/test_movement_exhaustive.py",
]

COMPARE_SWAP = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.LtE, ast.LtE: ast.Lt,
                ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.In: ast.NotIn, ast.NotIn: ast.In,
                ast.Is: ast.IsNot, ast.IsNot: ast.Is}
BINOP_SWAP = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult}


@dataclass
class Mutant:
    index: int
    line: int
    description: str
    source: str
    killed: Optional[bool] = None


class _Mutator:
    """Yields one mutated module per mutation point."""

    def __init__(self, tree: ast.Module):
        self.tree = tree

    def mutants(self) -> Iterator[tuple]:
        nodes = list(ast.walk(self.tree))
        for i, node in enumerate(nodes):
            for desc, apply in self._operators(node):
                tree = copy.deepcopy(self.tree)
                target = list(ast.walk(tree))[i]
                if apply(target) is False:
                    continue
                ast.fix_missing_locations(tree)
                yield node.lineno, desc, ast.unparse(tree)

    def _operators(self, node):
        if isinstance(node, ast.Compare):
            for k, op in enumerate(node.ops):
                if type(op) in COMPARE_SWAP:
                    new = COMPARE_SWAP[type(op)]
                    yield (f"{type(op).__name__} -> {new.__name__}",
                           lambda t, k=k, new=new: t.ops.__setitem__(k, new()))
        elif isinstance(node, ast.BoolOp):
            new = ast.Or if isinstance(node.op, ast.And) else ast.And
            yield f"{type(node.op).__name__} -> {new.__name__}", lambda t, new=new: setattr(t, "op", new())
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            yield "remove not", lambda t: setattr(t, "op", ast.UAdd())
        elif isinstance(node, ast.BinOp) and type(node.op) in BINOP_SWAP:
            new = BINOP_SWAP[type(node.op)]
            yield f"{type(node.op).__name__} -> {new.__name__}", lambda t, new=new: setattr(t, "op", new())
        elif (isinstance(node, ast.Constant) and isinstance(node.value, (int, float))
              and not isinstance(node.value, bool)):
            if isinstance(node.value, int):
                new = {0: 1, 1: 0}.get(node.value, node.value + 1)
            else:
                new = {0.5: 1.0, 1.0: 0.5}.get(node.value, node.value + 0.25)
            yield f"{node.value!r} -> {new!r}", lambda t, new=new: setattr(t, "value", new)
        if isinstance(node, (ast.If, ast.While)):
            yield "negate condition", lambda t: setattr(
                t, "test", ast.UnaryOp(op=ast.Not(), operand=t.test))
        if isinstance(node, (ast.FunctionDef, ast.If, ast.For, ast.While, ast.With)):
            for field in ("body", "orelse"):
                for k, stmt in enumerate(getattr(node, field, []) or []):
                    if isinstance(stmt, (ast.Expr, ast.Assign, ast.AugAssign, ast.Return)) \
                            and not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)):
                        yield (f"delete statement line {stmt.lineno}",
                               lambda t, field=field, k=k: getattr(t, field).__setitem__(k, ast.Pass()))


def generate() -> List[Mutant]:
    with open(os.path.join(ROOT, TARGET), encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    mutants, seen = [], set()
    for line, desc, source in _Mutator(tree).mutants():
        if source in seen:
            continue
        seen.add(source)
        mutants.append(Mutant(len(mutants), line, desc, source))
    return mutants


def _workspace(base: str, name: str) -> str:
    path = os.path.join(base, name)
    for d in COPY_DIRS:
        if os.path.isdir(os.path.join(ROOT, d)):
            shutil.copytree(os.path.join(ROOT, d), os.path.join(path, d),
                            ignore=shutil.ignore_patterns("__pycache__", ".hypothesis"))
    return path


def _run(workdir: str, mutant: Mutant, fraction: str, processes: str, tests: List[str],
         timeout: float) -> bool:
    with open(os.path.join(workdir, TARGET), "w", encoding="utf-8") as fh:
        fh.write(mutant.source)
    env = dict(os.environ, MOVEMENT_EXHAUSTIVE_FRACTION=fraction,
               MOVEMENT_EXHAUSTIVE_PROCESSES=processes, HYPOTHESIS_PROFILE="dev",
               PYTHONDONTWRITEBYTECODE="1")
    process = subprocess.Popen(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *tests],
        cwd=workdir, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True)
    try:
        return process.wait(timeout=timeout) != 0  # a failing test kills the mutant
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)  # with its worker processes
        process.wait()
        return True  # a hang is a detected failure too


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    parser.add_argument("--limit", type=int, default=0, help="only the first N mutants")
    args = parser.parse_args(argv)

    mutants = generate()
    if args.limit:
        mutants = mutants[:args.limit]
    print(f"{len(mutants)} mutants of {TARGET}")
    base = tempfile.mkdtemp(prefix="movement-mutants-")
    try:
        workdirs = [_workspace(base, f"w{i}") for i in range(args.jobs)]
        free = list(workdirs)

        def phase1(m: Mutant) -> None:
            wd = free.pop()
            try:
                m.killed = _run(wd, m, "0.01", "1", FAST_TESTS, timeout=120)
            finally:
                free.append(wd)

        with ThreadPoolExecutor(args.jobs) as pool:
            list(pool.map(phase1, mutants))
        survivors = [m for m in mutants if not m.killed]
        print(f"phase 1: {len(mutants) - len(survivors)} killed, {len(survivors)} survived")
        for m in survivors:  # phase 2: full exhaustive suite, all cores
            m.killed = _run(workdirs[0], m, "1.0", "0",
                            ["test_scripts/test_movement_exhaustive.py"], timeout=900)
        survivors = [m for m in mutants if not m.killed]
        killed = len(mutants) - len(survivors)
        print(f"killed {killed}/{len(mutants)} = {100 * killed / len(mutants):.1f} %")
        for m in survivors:
            print(f"  SURVIVED #{m.index} line {m.line}: {m.description}")
        return 0
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
