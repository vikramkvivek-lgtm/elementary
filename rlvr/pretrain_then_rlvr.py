"""Does RLVR help on problems the model has never seen?

Task: two-digit addition, "47+85=" -> "132". There are 10,000 problems, split into
    examples   a few problems WITH answers          (used by pretraining)
    practice   more problems, NO answers            (used by RLVR: only scores)
    test       2,000 problems nobody trains on      (used to measure)

Runs five recipes side by side (see RECIPES) and prints test accuracy for each.
Takes about a minute on 4 CPU cores.

    python3 pretrain_then_rlvr.py
"""
import argparse
import os

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # one core per recipe
from multiprocessing import Pool

import numpy as np

from toy_rlvr import Policy


class TwoDigitPolicy(Policy):
    """Same net as before, but it reads two-digit numbers and writes three digits."""
    answer_len = 3

    def encode(self, a, b, pos, prev):
        d = np.eye(10)
        return np.concatenate([d[a // 10], d[a % 10], d[b // 10], d[b % 10],
                               np.eye(self.answer_len)[pos], np.eye(11)[prev]], axis=1)


def verify(a, b, answers):
    """1.0 for each fully correct answer, 0.0 otherwise."""
    return (answers @ [100, 10, 1] == a + b).astype(float)


def accuracy(policy, problems):
    a, b = problems.T
    return verify(a, b, policy.generate(a, b)).mean()


def pretrain(policy, examples, rng, steps, lr=0.003, batch=256):
    """Learn by copying correct answers.

    It is the same update as RLVR! The "attempt" is the correct answer, and
    every attempt gets advantage 1: "do exactly this more".
    """
    for _ in range(steps):
        a, b = examples[rng.integers(len(examples), size=batch)].T
        total = a + b
        correct = np.stack([total // 100, total // 10 % 10, total % 10], axis=1)
        policy.step(policy.gradient(a, b, correct, np.ones(batch)), lr)


def rlvr(policy, practice, rng, steps, test, samples=16, lr=0.003, entropy=0.05,
         batch=128):
    """Same loop as toy_rlvr.py: sample, verify, compare, update."""
    history = []
    for step in range(steps + 1):
        chosen = practice[rng.integers(len(practice), size=batch)]
        a, b = np.repeat(chosen, samples, axis=0).T
        answers = policy.generate(a, b, rng)
        reward = verify(a, b, answers)
        groups = reward.reshape(-1, samples)
        advantage = groups - groups.mean(axis=1, keepdims=True)
        advantage = (advantage / (groups.std(axis=1, keepdims=True) + 1e-6)).ravel()
        if step % max(1, steps // 5) == 0:
            history.append(accuracy(policy, test))
        if step < steps:
            policy.step(policy.gradient(a, b, answers, advantage, entropy), lr)
    return history


def split(rng, n_examples):
    problems = np.array([(a, b) for a in range(100) for b in range(100)])
    rng.shuffle(problems)
    return problems[:n_examples], problems[n_examples:-2000], problems[-2000:]


# name: (pretraining steps, RLVR steps, which problems RLVR practices on)
RECIPES = {
    "pretrain only": (1000, 0, None),
    "pretrain 8x longer": (8000, 0, None),
    "RLVR only": (0, 1000, "practice"),
    "pretrain + RLVR, old problems": (1000, 1000, "examples"),
    "pretrain + RLVR, new problems": (1000, 1000, "practice"),
}


def run(job):
    name, seed, n_examples = job
    pretrain_steps, rlvr_steps, source = RECIPES[name]
    rng = np.random.default_rng(seed)
    examples, practice, test = split(rng, n_examples)
    policy = TwoDigitPolicy(rng)
    pretrain(policy, examples, rng, pretrain_steps)
    history = [accuracy(policy, test)]
    if rlvr_steps:
        problems = examples if source == "examples" else practice
        history = rlvr(policy, problems, rng, rlvr_steps, test)
    return name, history


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--examples", type=int, default=1000, help="problems with answers")
    args = ap.parse_args()

    print("Accuracy on 2,000 unseen problems (for RLVR: start -> every 200 steps)")
    with Pool(min(4, os.cpu_count())) as pool:
        jobs = [(name, args.seed, args.examples) for name in RECIPES]
        for name, history in pool.imap(run, jobs):
            print(f"{name:30s} " + " -> ".join(f"{h:.2f}" for h in history), flush=True)
