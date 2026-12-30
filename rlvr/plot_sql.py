"""Draw the SQL results: test accuracy with and without RLVR.

    python3 plot_sql.py     # reads sql_results.json and sql_results_all_runs.json, needs matplotlib
"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).parent
INK, MUTED, GRID = "#191919", "#666666", "#e6e6e6"
WITHOUT, WITH = "#f47230", "#257de0"  # same colors as pretraining_curve.png

SHORT = {
    'How many customers live in {city}?':
        'Count customers in a city',
    'List the names of products in the {cat} category that cost more than {price}.':
        'Products in a category above a price',
    'What is the total quantity ordered of {cat} products?':
        'Total quantity sold in a category',
    'How many orders were placed by customers from {city}?':
        'Count orders from a city',
    'What is the total revenue (price times quantity) from customers in {city}?':
        'Total revenue from a city',
    'List the names of customers who placed more than {n} orders.':
        'Customers with more than N orders',
    'For each city, show the city and its number of orders with quantity at least {n}. Skip cities with none.':
        'Large orders per city',
    'How many orders were placed in month {month} of 2024?':
        'Count orders in a month',
    'Show the name and price of the {k} most expensive products, most expensive first, ties by name A to Z.':
        'Most expensive products',
    'List the distinct names of customers who bought something from the {cat} category.':
        'Customers who bought from a category',
    'List the names of products that cost more than the average price of {cat} products.':
        "Products above a category's average price",
    'How many different customers ordered on or after 2024-{month}-01?':
        'Count different customers since a date',
    'List the names of customers in {city} who never placed an order.':
        'Customers in a city with no orders',
    'What is the average quantity per order for {cat} products?':
        'Average order quantity in a category',
    'For each category, show the category and its total revenue (price times quantity) from orders placed on or after 2024-{month}-01.':
        'Revenue per category since a date',
    'List the names of products that were ordered fewer than {n} times, counting products never ordered.':
        'Products ordered fewer than N times',
}

data = json.loads((HERE / "sql_results.json").read_text())


def style(ax):
    ax.tick_params(length=0, colors=MUTED, pad=6)
    ax.set_axisbelow(True)
    for side in ax.spines.values():
        side.set_visible(False)


def percent_axis(axis, setter):
    axis([0, .2, .4, .6, .8, 1], ["0%", "20%", "40%", "60%", "80%", "100%"])
    setter(0, 1)


def legend(fig, y):
    marks = [plt.Line2D([], [], marker="o", linestyle="", markersize=8, color=c) for c in (WITHOUT, WITH)]
    fig.legend(marks, ["Without RLVR", "With RLVR"], loc="upper left", bbox_to_anchor=(0.02, y),
               ncol=2, frameon=False, fontsize=10, labelcolor=INK, handletextpad=0.2)


# Chart 1: overall test accuracy, and the reward during training
fig, (left, right) = plt.subplots(1, 2, figsize=(10, 5), dpi=200)
fig.subplots_adjust(left=0.07, right=0.97, top=0.72, bottom=0.13, wspace=0.2)
groups = [("Practiced question types,\nnew values", "new_values"), ("Question types\nnever practiced", "new_types")]
for i, (_, key) in enumerate(groups):
    for dx, when, color in ((-0.085, "without", WITHOUT), (0.085, "with", WITH)):
        scores = [q[when] for q in data["questions"] if q["set"] == key]
        value = sum(scores) / len(scores)
        left.bar(i + dx, value, width=0.15, color=color)
        left.text(i + dx, value + 0.02, f"{value:.0%}", ha="center", color=INK, fontsize=11)
left.set_xticks(range(2), [f"{name}\n({sum(q['set'] == k for q in data['questions'])} questions)" for name, k in groups])
left.set_xlim(-0.5, 1.5)
percent_axis(left.set_yticks, left.set_ylim)
left.grid(axis="y", color=GRID, linewidth=0.8)
left.set_title("Test questions answered correctly", loc="left", fontsize=11, color=INK, pad=22)
style(left)

right.plot(data["steps"], data["reward"], color=WITH, linewidth=2, clip_on=False)
percent_axis(right.set_yticks, right.set_ylim)
right.set_xlim(0, max(data["steps"]))
right.grid(axis="y", color=GRID, linewidth=0.8)
right.set_xlabel("RLVR step", color=MUTED)
right.set_title("Correct tries during training (noisy: 4 questions a step)", loc="left", fontsize=11, color=INK, pad=22)
style(right)
fig.text(0.02, 0.93, "SQL accuracy with and without RLVR: run 1, a lucky run", fontsize=15, fontweight="bold", color=INK)
legend(fig, 0.91)
fig.savefig(HERE / "sql_accuracy.png", facecolor="white")

# Chart 2: every question type, before and after
rows = {}
for q in data["questions"]:
    rows.setdefault((q["set"], q["type"]), []).append(q)
mean = lambda qs, k: sum(q[k] for q in qs) / len(qs)
order = sorted(rows.items(), key=lambda r: (r[0][0] == "new_values", mean(r[1], "with") - mean(r[1], "without")))
fig, ax = plt.subplots(figsize=(10, 7.2), dpi=200)
fig.subplots_adjust(left=0.36, right=0.96, top=0.86, bottom=0.07)
for y, ((group, name), qs) in enumerate(order):
    a, b = mean(qs, "without"), mean(qs, "with")
    ax.plot([a, b], [y, y], color="#c4c4c4", linewidth=2, zorder=1)
    same = 0.13 if a == b else 0  # nudge apart so both dots stay visible
    ax.scatter(a, y - same, s=75, color=WITHOUT, edgecolor="white", linewidth=1.5, zorder=2, clip_on=False)
    ax.scatter(b, y + same, s=75, color=WITH, edgecolor="white", linewidth=1.5, zorder=3, clip_on=False)
ax.set_yticks(range(len(order)), [f"{SHORT[t]}{' *' if g == 'new_types' else ''}  ({len(qs)})"
                                  for (g, t), qs in order], fontsize=10)
percent_axis(ax.set_xticks, ax.set_xlim)
ax.set_ylim(-0.6, len(order) - 0.4)
ax.grid(axis="x", color=GRID, linewidth=0.8)
style(ax)
fig.text(0.02, 0.95, "Which SQL questions improved? (run 1, a lucky run)", fontsize=15, fontweight="bold", color=INK)
fig.text(0.98, 0.955, "* never practiced    (n) = number of test questions", fontsize=9, color=MUTED, ha="right")
legend(fig, 0.94)
fig.savefig(HERE / "sql_by_type.png", facecolor="white")

# Chart 3: every run, on the same 59 questions
runs = json.loads((HERE / "sql_results_all_runs.json").read_text())["runs"]
fig, axes = plt.subplots(1, 2, figsize=(10, 4.6), dpi=200, sharey=True)
fig.subplots_adjust(left=0.29, right=0.96, top=0.74, bottom=0.09, wspace=0.2)
for ax, title, key in zip(axes, ("Practiced types, new values", "Types never practiced"), ("new_values", "new_types")):
    for y, run in enumerate(runs):
        qs = [q for q in run["questions"] if q["shared"] and q["set"] == key]
        value = mean(qs, "after")
        ax.barh(y, value, height=0.5, color=WITH)
        ax.text(value - 0.02, y, f"{value:.0%}", ha="right", va="center", color="white", fontsize=11)
    before = mean(qs, "before")  # the same for every run
    ax.axvline(before, color=WITHOUT, linewidth=2)
    ax.text(before, -0.5, f"Before: {before:.0%}", ha="center", va="bottom", color=INK, fontsize=10)
    percent_axis(ax.set_xticks, ax.set_xlim)
    ax.set_ylim(len(runs) - 0.5, -0.5)
    ax.set_title(f"{title} ({len(qs)} questions)", loc="left", fontsize=11, color=INK, pad=22)
    style(ax)
axes[0].set_yticks(range(len(runs)), [r["name"].replace(" + ", "\n+ ") for r in runs], fontsize=10, color=INK)
fig.text(0.02, 0.92, "RLVR taught what it practiced, but often hurt what it didn't", fontsize=15, fontweight="bold", color=INK)
fig.savefig(HERE / "sql_all_runs.png", facecolor="white")
