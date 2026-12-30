"""Toy GEPA: evolve a homework-helper prompt until it learns a teacher's unwritten rules.

The student model can do the maths. What it doesn't know is how this teacher wants
each kind of answer written. Nobody tells GEPA the rules either: it only sees graded
homework ("you wrote X, the teacher wanted Y") and must work them out.

    pip install gepa && python toy_gepa.py      # needs a logged-in `claude` CLI
"""

import json
import random
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

import gepa
from gepa.core.adapter import EvaluationBatch

STUDENT, REFLECTOR = "haiku", "sonnet"  # cheap model does the task, smarter one rewrites the prompt
KINDS = ["money", "time", "division", "fractions"]
SEED_PROMPT = "Solve the homework problem. Put only the final answer on the last line."


# --- 1. The task -------------------------------------------------------------
def make_problem(kind, rng):
    """Return a problem and the answer in the teacher's secret format."""
    if kind == "money":  # secret rule: always in cents
        a, b = rng.randint(105, 899), rng.randint(105, 899)
        q = f"A book costs ${a/100:.2f} and a pen costs ${b/100:.2f}. How much do they cost together?"
        want = f"{a + b}¢"
    elif kind == "time":  # secret rule: 24-hour clock
        start, mins = 60 * rng.randint(13, 19) + 5 * rng.randint(0, 11), 5 * rng.randint(3, 20)
        q = f"Practice starts at {start//60 - 12}:{start%60:02d} PM and lasts {mins} minutes. When does it end?"
        want = f"{(start + mins)//60}:{(start + mins)%60:02d}"
    elif kind == "division":  # secret rule: "quotient R remainder"
        d, quo = rng.randint(3, 9), rng.randint(4, 15)
        r = rng.randint(1, d - 1)
        q, want = f"What is {d*quo + r} divided by {d}?", f"{quo} R {r}"
    else:  # secret rule: a comparison, bigger fraction first
        while True:
            x, y = (Fraction(rng.randint(1, 8), rng.randint(2, 9)) for _ in range(2))
            if x != y and x < 1 and y < 1:
                break
        q, want = f"Which is bigger, {x} or {y}?", f"{max(x, y)} > {min(x, y)}"
    return {"kind": kind, "question": q, "want": want}


def make_splits(per_kind, seed=0):
    """Disjoint train/val/test sets, with per_kind=(train, val, test) problems of each kind."""
    rng, splits = random.Random(seed), [[] for _ in per_kind]
    for kind in KINDS:
        unique = {}
        while len(unique) < sum(per_kind):
            p = make_problem(kind, rng)
            unique[p["question"]] = p
        pool = iter(unique.values())
        for split, n in zip(splits, per_kind):
            split.extend(next(pool) for _ in range(n))
    return splits


# --- 2. The models -----------------------------------------------------------
spent = []  # list-price cost of each call, as reported by the CLI


def ask(model, system, prompt):
    cmd = ["claude", "-p", "--model", model, "--system-prompt", system, "--output-format", "json",
           "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence"]
    # Run in a neutral directory so no project files leak into the prompt.
    out = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=180,
                         cwd=tempfile.gettempdir())
    reply = json.loads(out.stdout) if out.stdout.strip() else {"is_error": True, "result": out.stderr}
    if reply.get("is_error"):
        raise RuntimeError(f"claude CLI failed: {reply.get('result')}")
    spent.append(reply["total_cost_usd"])
    return reply["result"]


def reflect(prompt):
    text = prompt if isinstance(prompt, str) else "\n\n".join(m["content"] for m in prompt)
    return ask(REFLECTOR, "You improve prompts for language models.", text)


# --- 3. The adapter: how GEPA runs a prompt, and what it learns from the run --
class HomeworkAdapter:
    propose_new_texts = None  # use GEPA's built-in reflection step

    def evaluate(self, batch, candidate, capture_traces=False):
        with ThreadPoolExecutor(8) as pool:
            replies = list(pool.map(lambda p: ask(STUDENT, candidate["prompt"], p["question"]), batch))
        answers = [(r.strip().splitlines() or [""])[-1].strip() for r in replies]
        scores = [float(a == p["want"]) for a, p in zip(answers, batch)]
        traces = list(zip(batch, answers, scores)) if capture_traces else None
        return EvaluationBatch(outputs=answers, scores=scores, trajectories=traces)

    def make_reflective_dataset(self, candidate, eval_batch, components_to_update):
        # GEPA's key idea: hand the reflector words, not just a score.
        records = [{
            "Inputs": p["question"],
            "Generated Outputs": answer,
            "Feedback": "Correct!" if score else
            f"Marked wrong. The last line was {answer!r}; the teacher wanted exactly {p['want']!r}.",
        } for p, answer, score in eval_batch.trajectories]
        return {name: records for name in components_to_update}


# --- 4. Run it ---------------------------------------------------------------
def by_kind(problems, scores):
    return "  ".join(
        f"{k} {sum(s for p, s in zip(problems, scores) if p['kind'] == k):.0f}/"
        f"{sum(p['kind'] == k for p in problems)}" for k in KINDS)


def main():
    train, val, test = make_splits((4, 3, 5))
    adapter = HomeworkAdapter()
    result = gepa.optimize(
        seed_candidate={"prompt": SEED_PROMPT},
        trainset=train,
        valset=val,
        adapter=adapter,
        reflection_lm=reflect,
        reflection_minibatch_size=3,
        use_merge=True,
        max_metric_calls=150,
        # Stop as soon as some prompt aces the validation set.
        stop_callbacks=lambda state: max(state.program_full_scores_val_set) >= 1.0,
        seed=0,
    )

    print("\n=== Family tree (validation score by problem kind) ===")
    for i, score in enumerate(result.val_aggregate_scores):
        subs = result.val_subscores[i]
        parents = [p for p in result.parents[i] if p is not None]
        print(f"prompt {i}  parent {parents or '-'}  {score:4.0%}   {by_kind(val, [subs[j] for j in range(len(val))])}")

    best = result.best_candidate
    print(f"\n=== Best prompt (#{result.best_idx}) ===\n{best['prompt']}")

    print("\n=== Held-out test ===")
    for name, cand in [("before", {"prompt": SEED_PROMPT}), ("after", best)]:
        scores = adapter.evaluate(test, cand).scores
        print(f"{name:6} {sum(scores)/len(scores):4.0%}   {by_kind(test, scores)}")
    print(f"\n{len(spent)} model calls, ${sum(spent):.2f} at list price")


if __name__ == "__main__":
    main()
