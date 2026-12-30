"""A toy version of GEPA (Agrawal et al., 2025): evolve a prompt by reading feedback.

    python3 toy_gepa.py

There is no real language model here. Two parts are stand-ins:

  * the "student" is a small program that adds numbers and makes a classic mistake
    unless its prompt holds the rule that prevents it;
  * the "reflection model" is a lookup from a mistake's description to a rule.

The search around them follows the paper: minibatch, reflect, accept if the
minibatch score improved, score on a validation set, choose the next parent from
the per-example Pareto front, and sometimes merge two relatives.

Budget is counted in rollouts (one student answering one problem), as in the paper.
"""
from collections import Counter

import numpy as np

# The student has two prompts, one per step. A prompt is a tuple of rules, and it only
# has room for SLOTS rules, so adding one to a full prompt pushes another out.
RULES = {
    "read": ["number words are digits", "'plus' means +", "ignore commas",
             "ignore extra words", "a dozen is 12"],
    "add": ["line up the ones", "carry the ten", "keep a leading carry",
            "zeros hold a place", "add every number"],
}
DISTRACTORS = ["work quickly", "write neatly", "double-check", "be confident", "think big"]
MODULES = list(RULES)
SLOTS = 5
SEED_PROMPT = {"read": (), "add": ()}


def make_problems(rng, n):
    """Each problem needs 1 to 3 particular rules. Return a list of sets of (module, rule)."""
    needs = [(m, r) for m in MODULES for r in RULES[m]]
    return [{needs[i] for i in rng.choice(len(needs), rng.integers(1, 4), replace=False)}
            for _ in range(n)]


def student(prompt, problem):
    """Score the answer and describe each mistake: the paper's feedback function mu_f."""
    mistakes = [(m, r) for m, r in sorted(problem) if r not in prompt[m]]
    return float(not mistakes), mistakes


def add_rule(rng, rules, rule):
    if rule in rules:
        return rules
    if len(rules) == SLOTS:
        drop = rng.integers(SLOTS)
        rules = rules[:drop] + rules[drop + 1:]
    return rules + (rule,)


def reflect(rng, prompt, module, mistakes):
    """Read the mistakes in this module and write the rule for the most common one."""
    seen = Counter(r for m, r in mistakes if m == module)
    if not seen:
        return prompt
    return {**prompt, module: add_rule(rng, prompt[module], seen.most_common(1)[0][0])}


def guess(rng, prompt, module, mistakes):
    """Same edit, but blind: only the score is known, so try any rule at all."""
    options = RULES[module] + DISTRACTORS
    return {**prompt, module: add_rule(rng, prompt[module], options[rng.integers(len(options))])}


def pareto_parent(rng, scores):
    """Algorithm 2. scores[k, i] is candidate k on validation problem i."""
    front = scores == scores.max(axis=0)          # who ties for best on each problem
    alive = list(np.flatnonzero(front.any(axis=1)))
    for k in sorted(alive, key=lambda k: scores[k].mean()):   # weakest first
        others = [j for j in alive if j != k]
        # k is redundant if, wherever it is best, someone still alive is best too
        if others and front[others][:, front[k]].any(axis=0).all():
            alive.remove(k)
    wins = front[alive].sum(axis=1)
    return alive[rng.choice(len(alive), p=wins / wins.sum())], alive


def best_parent(rng, scores):
    return int(scores.mean(axis=1).argmax()), []


def ancestors(parents, k):
    found = set()
    while parents[k] is not None:
        k = parents[k]
        found.add(k)
    return found


def merge(rng, pool, parents, scores, alive):
    """Take each module from whichever of two cousins changed it since their ancestor."""
    if len(alive) < 2:
        return None
    a, b = rng.choice(alive, 2, replace=False)
    up_a, up_b = ancestors(parents, a), ancestors(parents, b)
    if a in up_b or b in up_a or not up_a & up_b:
        return None
    old = pool[max(up_a & up_b)]
    better, worse = (a, b) if scores[a].mean() >= scores[b].mean() else (b, a)
    child = {m: pool[worse][m] if pool[better][m] == old[m] else pool[better][m]
             for m in MODULES}
    return None if child in pool else (child, better)


def gepa(rng, train, val, budget, edit=reflect, choose=pareto_parent, use_merge=False,
         batch=3):
    """Return the best prompt and a list of (rollouts used, best prompt so far)."""
    def evaluate(prompt):
        return np.array([student(prompt, p)[0] for p in val])

    pool, parents = [SEED_PROMPT], [None]
    scores = evaluate(SEED_PROMPT)[None]
    used, step = len(val), 0
    history = [(used, SEED_PROMPT)]
    while used + 2 * batch + len(val) <= budget:
        k, alive = choose(rng, scores)
        merged = merge(rng, pool, parents, scores, alive) if use_merge and step % 5 == 4 else None
        module = MODULES[step % len(MODULES)]     # round robin
        step += 1
        if merged:
            child, k = merged
            accept = True                         # the released code tests a few examples first
        else:
            minibatch = [train[i] for i in rng.integers(len(train), size=batch)]
            before, mistakes = 0, []
            for p in minibatch:
                score, wrong = student(pool[k], p)
                before += score
                mistakes += wrong
            child = edit(rng, pool[k], module, mistakes)
            after = sum(student(child, p)[0] for p in minibatch)
            used += 2 * batch
            accept = after > before
        if accept:
            pool.append(child)
            parents.append(int(k))
            scores = np.vstack([scores, evaluate(child)])
            used += len(val)
            history.append((used, pool[int(scores.mean(axis=1).argmax())]))
    return history[-1][1], history


def accuracy(prompt, problems):
    return np.mean([student(prompt, p)[0] for p in problems])


VERSIONS = {
    "reflect + Pareto (GEPA)": dict(),
    "reflect + Pareto + merge": dict(use_merge=True),
    "reflect + best-only": dict(choose=best_parent),
    "blind   + Pareto": dict(edit=guess),
    "blind   + best-only": dict(edit=guess, choose=best_parent),
}

if __name__ == "__main__":
    BUDGETS, SEEDS = (500, 1000, 2000, 4000), 40
    print(f"Accuracy on unseen problems, mean of {SEEDS} seeds, by rollout budget\n")
    print(f"{'':28}" + "".join(f"{b:>8,}" for b in BUDGETS))
    for name, options in VERSIONS.items():
        row = []
        for budget in BUDGETS:
            got = []
            for seed in range(SEEDS):
                rng = np.random.default_rng(seed)
                train, val, test = (make_problems(rng, n) for n in (100, 50, 300))
                prompt, _ = gepa(rng, train, val, budget, **options)
                got.append(accuracy(prompt, test))
            row.append(np.mean(got))
        print(f"{name:28}" + "".join(f"{x:8.0%}" for x in row))

    rng = np.random.default_rng(0)
    train, val, test = (make_problems(rng, n) for n in (100, 50, 300))
    prompt, history = gepa(rng, train, val, 4000)
    print("\nOne GEPA run: the best prompt as it grows")
    shown = None
    for used, p in history:
        if p != shown:
            print(f"  {used:5} rollouts  {accuracy(p, test):4.0%}  "
                  + " | ".join(f"{m}: {', '.join(p[m]) or '(empty)'}" for m in MODULES))
            shown = p
