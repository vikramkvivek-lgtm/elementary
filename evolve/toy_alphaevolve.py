"""A toy version of AlphaEvolve (Novikov et al., 2025): evolve the code of a heuristic.

    python3 toy_alphaevolve.py        # under a minute on 4 cores

The problem: one machine, a pile of jobs. Each job has a size (how long it takes), a
weight (how much it matters) and a due time. Whenever the machine is free, the job with
the highest score(...) runs next. Finishing late costs weight x lateness.

There is no real language model here. The stand-in "LLM" makes a random edit to one
piece of the parent's formula, sometimes borrowing a piece from another good program.
It knows nothing about scheduling, so it needs more tries than a real model should.
The loop around it follows the paper: sample a parent and an inspiration, propose a
SEARCH/REPLACE diff, apply it, run the evaluator, store the result.
"""
import ast
import os
from multiprocessing import Pool

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
import numpy as np

HEADER = "def score(size, weight, due, now):\n    return "
START = HEADER + "0 * size"              # every job ties, so: first come, first served
BY_HAND = {
    "first come, first served": START,
    "earliest due": HEADER + "-due",
    "weight / size": HEADER + "weight / size",
    # "Apparent tardiness cost", a well-known human-designed rule (sizes average 5.5).
    "ATC, designed by people": HEADER
    + "weight / size * np.exp(-np.maximum(due - size - now, 0) / (2 * 5.5))",
}
NAMES = ["size", "weight", "due", "now"]
MAX_LENGTH = 160


# ---------------------------------------------------------------- the evaluator

def make_jobs(rng, piles, jobs=40):
    size = rng.uniform(1, 10, (piles, jobs))
    weight = rng.uniform(1, 10, (piles, jobs))
    due = size.sum(1, keepdims=True) * rng.uniform(0.1, 0.7, (piles, jobs))
    return size, weight, due


def evaluate(code, jobs):
    """Weighted lateness per job, averaged over piles, negated so that higher is better."""
    space = {"np": np, "maximum": np.maximum}
    exec(code, space)                    # safe here: we only ever build arithmetic
    size, weight, due = jobs
    rows = np.arange(len(size))
    now, late = np.zeros(len(size)), np.zeros(len(size))
    waiting = np.ones(size.shape, bool)
    with np.errstate(all="ignore"):
        for _ in range(size.shape[1]):
            try:
                s = space["score"](size, weight, due, now[:, None])
            except ZeroDivisionError:    # a program that crashes is thrown away
                return -np.inf
            s = np.nan_to_num(s, nan=-1e9, posinf=1e9, neginf=-1e9)
            pick = np.where(waiting, s, -np.inf).argmax(1)
            waiting[rows, pick] = False
            now += size[rows, pick]
            late += weight[rows, pick] * np.maximum(now - due[rows, pick], 0)
    return -float(late.mean() / size.shape[1])


# ---------------------------------------------------------------- the stand-in LLM

def random_expr(rng, depth):
    if depth == 0 or rng.random() < 0.3:
        return NAMES[rng.integers(4)] if rng.random() < 0.85 else str(rng.integers(1, 4))
    a, b = random_expr(rng, depth - 1), random_expr(rng, depth - 1)
    kind = rng.integers(6)
    return [f"({a} + {b})", f"({a} - {b})", f"({a} * {b})", f"({a} / {b})",
            f"maximum({a}, {b})", f"(-{a})"][kind]


def pieces(code):
    """Every sub-expression of the formula."""
    tree = ast.parse(code).body[0].body[0].value
    return [n for n in ast.walk(tree) if isinstance(n, ast.expr)
            and not (isinstance(n, ast.Name) and n.id == "maximum")]


def fake_llm(rng, parent, inspiration):
    """Return a (search, replace) diff against the parent."""
    formula = parent[len(HEADER):]
    old = pieces(parent)[rng.integers(len(pieces(parent)))]
    start, end = old.col_offset - len("    return "), old.end_col_offset - len("    return ")
    before = formula[start:end]
    roll = rng.random()
    if roll < 0.25:
        options = pieces(inspiration)
        new = "(" + ast.unparse(options[rng.integers(len(options))]) + ")"
    elif roll < 0.6:                     # keep the piece and build on it
        new = f"({before} {'+-*/'[rng.integers(4)]} {random_expr(rng, 1)})"
    else:
        new = random_expr(rng, 2)
    return "return " + formula, "return " + formula[:start] + new + formula[end:]


def apply_diff(code, diff):
    search, replace = diff
    assert code.count(search) == 1
    child = code.replace(search, replace)
    return HEADER + ast.unparse(ast.parse(child).body[0].body[0].value)   # tidy brackets


# ---------------------------------------------------------------- the program database

class Database:
    """Islands, each keeping the best program for every length (a one-feature MAP-Elites)."""

    def __init__(self, islands=4):
        self.islands = [{} for _ in range(islands)]

    def add(self, i, code, score):
        cell = len(code) // 20
        if score > self.islands[i].get(cell, (None, -np.inf))[1]:
            self.islands[i][cell] = (code, score)

    def sample(self, rng):
        """Pick an island, then a parent (better ranks likelier) and an inspiration."""
        i = rng.integers(len(self.islands))
        ranked = sorted(self.islands[i].values(), key=lambda x: -x[1])
        p = 0.5 ** np.arange(len(ranked))
        parent = ranked[rng.choice(len(ranked), p=p / p.sum())][0]
        return i, parent, ranked[rng.integers(len(ranked))][0]

    def migrate(self):
        """Copy each island's best program to the next island."""
        best = [max(isl.values(), key=lambda x: x[1]) for isl in self.islands]
        for i, (code, score) in enumerate(best):
            self.add((i + 1) % len(self.islands), code, score)


class BestOnly(Database):
    """Ablation: always edit the single best program so far."""

    def __init__(self):
        super().__init__(1)

    def add(self, i, code, score):
        super().add(0, code, score)
        best = max(self.islands[0].values(), key=lambda x: x[1])
        self.islands[0] = {0: best}


class NoEvolution(BestOnly):
    """The paper's 'no evolution' ablation: always edit the starting program."""

    def sample(self, rng):
        return 0, START, START


def evolve(make_database, seed, tries=1500):
    """Return the best program and its training score after each try."""
    rng = np.random.default_rng(seed)
    quick, full = make_jobs(rng, 4, 20), make_jobs(rng, 50)
    db = make_database()
    best = (START, evaluate(START, full))
    for i in range(len(db.islands)):
        db.add(i, *best)
    seen, curve = {START}, []
    floor = evaluate(START, quick)
    for t in range(tries):
        i, parent, inspiration = db.sample(rng)
        child = apply_diff(parent, fake_llm(rng, parent, inspiration))
        if child not in seen and len(child) <= MAX_LENGTH:
            seen.add(child)
            # Evaluation cascade: a cheap test first, the real one only if it passes.
            if evaluate(child, quick) >= floor:
                result = evaluate(child, full)
                db.add(i, child, result)
                if result > best[1]:
                    best = (child, result)
        if t % 250 == 249:
            db.migrate()
        curve.append(best[1])
    return best[0], curve


METHODS = {"islands + MAP-Elites": Database, "best-only": BestOnly, "no evolution": NoEvolution}
SEEDS = range(24)


def job(args):
    return evolve(METHODS[args[0]], args[1])


if __name__ == "__main__":
    test = make_jobs(np.random.default_rng(999), 500)
    cost = lambda code: -evaluate(code, test)
    print("Lateness cost per job on 500 unseen piles (lower is better)\n")
    for name, code in BY_HAND.items():
        print(f"  {name:26}{cost(code):6.1f}")
    runs = [(m, s) for m in METHODS for s in SEEDS]
    with Pool(min(4, os.cpu_count())) as pool:
        results = dict(zip(runs, pool.map(job, runs, chunksize=1)))
    print()
    for m in METHODS:
        tests = [cost(results[m, s][0]) for s in SEEDS]
        curve = -np.mean([results[m, s][1] for s in SEEDS], axis=0)
        print(f"  {m:26}{np.mean(tests):6.1f}   range {min(tests):.1f} to {max(tests):.1f}"
              f"   (in training: {curve[299]:.1f} after 300 tries, {curve[-1]:.1f} after {len(curve):,})")
    # Chosen on training score, never on the unseen piles.
    first = [results[next(iter(METHODS)), s] for s in SEEDS]
    champion = max(first, key=lambda r: r[1][-1])[0]
    print(f"\nThe islands program with the best training score ({cost(champion):.1f} on unseen piles):\n")
    print(champion)
