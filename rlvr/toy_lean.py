"""RLVR with a proof checker: a tiny net learns to write Lean proofs.

Task:     given a small logic theorem, write a proof, one step ("tactic") at a time.
Model:    the same kind of tiny net as toy_rlvr.py, starting from random weights.
          After each step, Lean tells it what is left to prove, just like the
          panel people see when they write Lean in an editor.
Verifier: Lean, a real proof checker. 1 = Lean accepts the whole proof, 0 = it doesn't.

    python3 toy_lean.py                      # normal training (about 6 minutes)
    python3 toy_lean.py --verifier sloppy --steps 100    # forgets that "sorry" means "I give up"

Needs numpy and Lean 4 (https://lean-lang.org/install). If `lean` isn't on your
PATH, set LEAN=/path/to/lean.
"""
import argparse
import bisect
import json
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor

import numpy as np

LEAN = os.environ.get("LEAN", "lean")
WORKERS = min(4, os.cpu_count())

# ---------- 1. The theorems ----------
# A formula is (connective, left, right). Letters 0, 1, 2 are p, q, r.
# Every theorem has two facts, a and b, and one goal:
#     example (p q r : Prop) (a : p ∧ q) (b : r) : q ∧ r

ATOM, AND, OR, IMPLIES = range(4)
SYMBOL = {AND: "∧", OR: "∨", IMPLIES: "→"}
MEANING = {ATOM: lambda x, y: x, AND: lambda x, y: x and y,
           OR: lambda x, y: x or y, IMPLIES: lambda x, y: (not x) or y}


def show(f):
    op, x, y = f
    return "pqr"[x] if op == ATOM else f"{'pqr'[x]} {SYMBOL[op]} {'pqr'[y]}"


def statement(theorem):
    a, b, goal = theorem
    return f"example (p q r : Prop) (a : {show(a)}) (b : {show(b)}) : {show(goal)} := by"


def is_true(theorem):
    """Does the goal hold every time both facts do? (a truth table)"""
    for bits in range(8):
        world = [bool(bits >> i & 1) for i in range(3)]
        a, b, goal = (MEANING[op](world[x], world[y]) for op, x, y in theorem)
        if a and b and not goal:
            return False
    return True


def all_theorems():
    atoms = [(ATOM, x, x) for x in range(3)]
    pairs = [(op, x, y) for op in (AND, OR, IMPLIES) for x in range(3) for y in range(3) if x != y]
    goals = atoms + [f for f in pairs if f[0] != IMPLIES]
    every = [(a, b, g) for a in atoms + pairs for b in atoms + pairs for g in goals]
    return [t for t in every if is_true(t)]


# ---------- 2. The verifier: Lean ----------

TACTICS = [
    "exact a", "exact b",                         # this fact is the goal
    "exact a.1", "exact a.2", "exact b.1", "exact b.2",  # half of an "and" fact
    "apply a", "apply b",                         # use an "implies" fact backwards
    "constructor",                                # split an "and" goal in two
    "left", "right",                              # pick a side of an "or" goal
    "rcases a with a | a", "rcases b with b | b",  # an "or" fact: do both cases
    "sorry",                                      # "trust me" (Lean only warns!)
]
MAX_STEPS = 8


def show_proof(theorem, proof):
    return "\n".join([statement(theorem)] + ["  " + TACTICS[t] for t in proof])


def read_formula(text):
    words = text.split()
    letters = ["pqr".index(w) for w in words[::2]]
    if len(words) == 1:
        return (ATOM, letters[0], letters[0])
    return ({v: k for k, v in SYMBOL.items()}[words[1]], letters[0], letters[1])


def read_goals(message):
    """Turn Lean's "unsolved goals" message into a list of smaller theorems."""
    goals = []
    for block in message.split("\n\n"):
        found = {}
        for line in block.splitlines():
            if line.startswith("⊢ "):
                found["goal"] = read_formula(line[2:])
            elif " : " in line:
                names, formula = line.split(" : ", 1)  # "a : p", or "a b : p"
                for name in {"a", "b"} & set(names.split()):
                    found[name] = read_formula(formula)
        goals.append((found["a"], found["b"], found["goal"]))
    return goals


def run_lean(jobs):
    """Check many (theorem, proof) pairs in one Lean file.

    Returns (verdict, goals still to prove) for each. The verdict is "ok",
    "sorry", "unfinished" or "error".
    """
    lines, starts = ["set_option linter.all false"], []
    for theorem, proof in jobs:
        starts.append(len(lines) + 1)
        lines += show_proof(theorem, proof).split("\n")
    lines.append('#eval "finished"')
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "proofs.lean")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        out = subprocess.run([LEAN, "--json", "-DmaxErrors=1000000", path], capture_output=True, text=True, timeout=300)

    result, finished = [("ok", [])] * len(jobs), False
    for message in map(json.loads, out.stdout.splitlines()):
        line = message["pos"]["line"]
        if line == len(lines):
            finished = "finished" in message["data"]
            continue
        i = bisect.bisect_right(starts, line) - 1
        if message["severity"] == "error":
            if message["data"].startswith("unsolved goals") and result[i][0] != "error":
                result[i] = ("unfinished", read_goals(message["data"]))
            else:
                result[i] = ("error", [])
        elif "sorry" in message["data"] and result[i][0] == "ok":
            result[i] = ("sorry", [])
    # Silence must never count as success: make sure Lean got to the end.
    if not finished:
        raise RuntimeError(f"Lean did not finish: {out.stderr[:500]} {out.stdout[-500:]}")
    return result


CACHE = {}


def ask_lean(jobs):
    """run_lean on several cores. Remembers proofs it has already checked."""
    new = [j for j in dict.fromkeys(jobs) if j not in CACHE]
    calls = min(WORKERS, -(-len(new) // 200))  # starting Lean is slow, so use few, full calls
    chunks = [new[i::calls] for i in range(calls)]
    with ThreadPoolExecutor(WORKERS) as pool:
        for chunk, answers in zip(chunks, pool.map(run_lean, chunks)):
            CACHE.update(zip(chunk, answers))
    return [CACHE[j] for j in jobs]


def check(theorems, proofs):
    """Lean's verdict on each complete proof. An empty proof is a failed attempt."""
    jobs = [(t, tuple(p)) for t, p in zip(theorems, proofs)]
    verdicts = iter(ask_lean([j for j in jobs if j[1]]))
    return np.array([next(verdicts)[0] if j[1] else "error" for j in jobs])


def strict_verifier(verdicts):
    return (verdicts == "ok").astype(float)


def sloppy_verifier(verdicts):
    """Buggy on purpose: "no errors" isn't the same as "proved"."""
    return (verdicts != "error").astype(float)


VERIFIERS = {"strict": strict_verifier, "sloppy": sloppy_verifier}


# ---------- 3. The policy ----------

class Policy:
    """(what is left to prove) -> probabilities for the next tactic."""

    def __init__(self, rng, hidden=128):
        self.params = [rng.normal(0, 0.35, (30, hidden)), np.zeros(hidden),
                       np.zeros((hidden, len(TACTICS))), np.zeros(len(TACTICS))]
        self.m = [np.zeros_like(p) for p in self.params]
        self.v = [np.zeros_like(p) for p in self.params]
        self.t = 0

    def forward(self, goals):
        """What the net sees: one switch per connective and letter."""
        g = np.array(goals)  # (n, 3 formulas, 3 parts)
        x = np.concatenate([np.eye(4)[g[:, :, 0]], np.eye(3)[g[:, :, 1]], np.eye(3)[g[:, :, 2]]], axis=2)
        x = x.reshape(len(g), 30)
        W1, b1, W2, b2 = self.params
        h = np.tanh(x @ W1 + b1)
        logits = h @ W2 + b2
        p = np.exp(logits - logits.max(axis=1, keepdims=True))
        return x, h, p / p.sum(axis=1, keepdims=True)

    def generate(self, theorems, rng=None):
        """Write proofs step by step. With rng: sample. Without: best guess.

        Returns the proofs (empty if the attempt failed) and every decision
        made on the way: (which attempt, the goal it saw, the tactic it chose).
        """
        to_prove = [[t] for t in theorems]  # goals still open, for each attempt
        proofs = [[] for _ in theorems]
        decisions = []
        for _ in range(MAX_STEPS):
            active = [i for i, goals in enumerate(to_prove) if goals]
            if not active:
                break
            goals = [to_prove[i][0] for i in active]
            _, _, p = self.forward(goals)
            if rng is None:
                choice = p.argmax(axis=1)
            else:
                choice = np.minimum((p.cumsum(axis=1) < rng.random((len(p), 1))).sum(axis=1), len(TACTICS) - 1)
            # Ask about every tactic at once, so the answers are ready next time.
            ask_lean([(g, (c,)) for g in set(goals) for c in range(len(TACTICS))])
            answers = ask_lean([(g, (int(c),)) for g, c in zip(goals, choice)])
            for i, goal, c, (verdict, left_over) in zip(active, goals, choice, answers):
                decisions.append((i, goal, int(c)))
                proofs[i].append(int(c))
                if verdict == "error":  # that step isn't allowed: attempt over
                    to_prove[i], proofs[i] = [], []
                else:
                    to_prove[i] = left_over + to_prove[i][1:]
        return [[] if left else p for p, left in zip(proofs, to_prove)], decisions

    def gradient(self, goals, tactics, advantage, entropy, n):
        """Same as toy_rlvr.py: push each chosen tactic up or down by its advantage."""
        x, h, p = self.forward(goals)
        log_p = np.log(p + 1e-12)
        H = -(p * log_p).sum(axis=1, keepdims=True)
        d_logits = (np.eye(len(TACTICS))[tactics] - p) * advantage[:, None]
        d_logits += entropy * -p * (log_p + H)
        d_logits /= n
        d_h = (d_logits @ self.params[2].T) * (1 - h ** 2)
        return [x.T @ d_h, d_h.sum(0), h.T @ d_logits, d_logits.sum(0)]

    def step(self, grads, lr):
        self.t += 1
        for p, g, m, v in zip(self.params, grads, self.m, self.v):
            m += 0.1 * (g - m)
            v += 0.001 * (g ** 2 - v)
            p += lr * (m / (1 - 0.9 ** self.t)) / (np.sqrt(v / (1 - 0.999 ** self.t)) + 1e-8)


# ---------- 4. The training loop: sample, verify, compare, update ----------

def proved(policy, theorems):
    """Share of theorems really proved: always the strict check."""
    return strict_verifier(check(theorems, policy.generate(theorems)[0])).mean()


def train(verifier="strict", steps=500, batch=64, samples=16, lr=0.01, entropy=0.1, seed=0, log=True):
    rng = np.random.default_rng(seed)
    theorems = all_theorems()
    rng.shuffle(theorems)
    theorems = [tuple(map(tuple, np.array(t).tolist())) for t in theorems]
    test, training = theorems[:200], theorems[200:]
    never_practice = set(test)
    policy = Policy(rng)
    if log:
        print(f"{len(training)} theorems to practice on, {len(test)} kept for testing")
        print(" step | reward | unseen theorems really proved")
    for step in range(steps + 1):
        chosen = [training[i] for i in rng.integers(len(training), size=batch) for _ in range(samples)]
        proofs, decisions = policy.generate(chosen, rng)
        reward = VERIFIERS[verifier](check(chosen, proofs))
        groups = reward.reshape(-1, samples)
        advantage = groups - groups.mean(axis=1, keepdims=True)
        advantage = (advantage / (groups.std(axis=1, keepdims=True) + 1e-6)).ravel()
        if log and step % max(1, steps // 10) == 0:
            print(f"{step:5d} | {reward.mean():6.2f} | {proved(policy, test):.2f}", flush=True)
        if step < steps:
            # A goal met halfway through a proof can happen to be a test theorem.
            # Don't learn from those, so the test stays fair.
            who, goals, tactics = zip(*[d for d in decisions if d[1] not in never_practice])
            policy.step(policy.gradient(goals, list(tactics), advantage[list(who)], entropy, len(chosen)), lr)
    return policy, training, test


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--verifier", choices=VERIFIERS, default="strict")
    ap.add_argument("--steps", type=int, default=500)
    ap.add_argument("--samples", type=int, default=16, help="tries per theorem")
    ap.add_argument("--entropy", type=float, default=0.1, help="exploration bonus")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    policy, _, test = train(**vars(args))
    print("\nIts longest proofs of unseen theorems:")
    proofs, _ = policy.generate(test)
    verdicts = check(test, proofs)
    for i in sorted(range(len(test)), key=lambda i: -len(proofs[i]))[:4]:
        print("\n" + show_proof(test[i], proofs[i]))
        print(f"  -- Lean says: {verdicts[i]}")
