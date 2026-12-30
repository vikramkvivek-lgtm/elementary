"""Plot accuracy on unseen problems against the amount of pretraining.

    python3 plot_pretraining.py          # redraw from pretraining_curve.csv
    python3 plot_pretraining.py --rerun  # redo the experiment (a few minutes)

Drawing needs matplotlib:  pip install matplotlib
"""
import argparse
import csv
import os
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # one core per run
import time
from multiprocessing import Pool

import numpy as np

from pretrain_then_rlvr import TwoDigitPolicy, accuracy, pretrain, rlvr, split

HERE = Path(__file__).parent
CSV = HERE / "pretraining_curve.csv"
PNG = HERE / "pretraining_curve.png"
SEEDS = (10, 11, 12)
STEPS = (0, 250, 500, 1000, 2000, 4000, 8000)
LONGEST = 16000  # pretraining only: takes longer than 1,000 pretrain + 1,000 RLVR steps
RLVR_STEPS = 1000


def run(job):
    seed, steps = job
    rng = np.random.default_rng(seed)
    examples, practice, test = split(rng, 1000)
    policy = TwoDigitPolicy(rng)
    t0 = time.time()
    pretrain(policy, examples, rng, steps)
    t1 = time.time()
    before, after = accuracy(policy, test), ""
    if steps != LONGEST:
        after = rlvr(policy, practice, rng, RLVR_STEPS, test)[-1]
    return seed, steps, before, after, round(t1 - t0, 1), round(time.time() - t1, 1)


def experiment():
    jobs = [(seed, steps) for steps in (LONGEST,) + STEPS[::-1] for seed in SEEDS]
    with Pool(min(4, os.cpu_count())) as pool:
        rows = sorted(pool.imap_unordered(run, jobs))
    with open(CSV, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["seed", "pretrain_steps", "pretrain_only", "pretrain_then_rlvr",
                      "pretrain_seconds", "rlvr_seconds"])
        out.writerows(rows)


def draw():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    ink, muted, grid = "#191919", "#666666", "#e6e6e6"
    with open(CSV) as f:
        rows = list(csv.DictReader(f))

    fig, ax = plt.subplots(figsize=(9, 5.4), dpi=200)
    fig.subplots_adjust(left=0.08, right=0.80, top=0.81, bottom=0.14)
    for column, name, color in [("pretrain_then_rlvr", "Pretrain + RLVR", "#257de0"),
                                ("pretrain_only", "Pretrain only", "#f47230")]:
        scores = {}
        for row in rows:
            if row[column]:
                scores.setdefault(int(row["pretrain_steps"]), []).append(float(row[column]))
        x = sorted(scores)
        mean = [np.mean(scores[k]) for k in x]
        ax.fill_between(x, [min(scores[k]) for k in x], [max(scores[k]) for k in x],
                        color=color, alpha=0.12, linewidth=0)
        ax.plot(x, mean, color=color, linewidth=2, marker="o", markersize=8,
                markeredgecolor="white", markeredgewidth=1.5, clip_on=False, zorder=3)
        ax.annotate(f"{name}\n{mean[-1]:.0%}", (x[-1], mean[-1]), xytext=(12, 0),
                    textcoords="offset points", va="center", color=ink, fontsize=11,
                    annotation_clip=False)

    # Evenly spaced from 0 to 250, then each tick doubles.
    ax.set_xscale("symlog", linthresh=250, linscale=1, base=2)
    ticks = STEPS + (LONGEST,)
    ax.set_xticks(ticks, [f"{t:,}" for t in ticks])
    ax.minorticks_off()
    ax.set_xlim(0, LONGEST)
    ax.set_ylim(0, 1)
    ax.set_yticks(np.arange(0, 1.01, 0.2), [f"{p}%" for p in range(0, 101, 20)])
    ax.set_xlabel("Pretraining steps (doubling after 250). The 1,000 RLVR steps are extra, not counted here.", color=muted, labelpad=8)
    ax.grid(axis="y", color=grid, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(length=0, colors=muted, pad=6)
    for side in ax.spines.values():
        side.set_visible(False)
    fig.text(0.03, 0.93, "A little pretraining unlocks RLVR; a lot adds little more",
             fontsize=15, fontweight="bold", color=ink)
    fig.text(0.03, 0.875, "Accuracy on 2,000 unseen two-digit additions. Line: average of "
             "3 seeds. Band: lowest to highest.", fontsize=10, color=muted)
    fig.savefig(PNG, facecolor="white")
    print("saved", PNG)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--rerun", action="store_true")
    if ap.parse_args().rerun or not CSV.exists():
        experiment()
    draw()
