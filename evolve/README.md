# GEPA and AlphaEvolve: a deep dive

Both papers use the same loop. Keep a pool of texts, ask a language model to rewrite one,
run the result, and keep it if it scores well. No model weights change.

They differ in what the text is and what "scores well" means:

| | GEPA | AlphaEvolve |
|---|---|---|
| What evolves | The prompts of an AI system | A program, up to whole files |
| Goal | A prompt that works on *new* problems | Usually one excellent answer to *one* hard problem |
| What the model sees | Full transcripts of a few attempts, plus written feedback | Earlier programs, their scores and outputs, and background material |
| How variety is kept | Any prompt that is best on some example can be a parent | A database inspired by MAP-Elites and islands |
| Main cost | Running the AI system ("rollouts") | Running the evaluator, up to about 100 compute-hours per candidate |
| Main risk | Overfitting a small validation set | An evaluator that can be fooled, or a poorly posed problem |
| Code released | Yes (`pip install gepa`) | Results only, not the system |

Versions read: [GEPA v2](https://arxiv.org/abs/2507.19457) (February 2026, ICLR 2026 oral) and
the [AlphaEvolve white paper](https://storage.googleapis.com/deepmind-media/DeepMind.com/Blog/alphaevolve-a-gemini-powered-coding-agent-for-designing-advanced-algorithms/AlphaEvolve.pdf)
(May 2025).

## GEPA

### The idea

Reinforcement learning turns a whole attempt into one number. If an attempt fails, the number
says *that* it failed but not *why*. The transcript often does say why: a compiler error, a
document that was never found, a constraint that was ignored. GEPA gives the transcript to a
language model and asks it to write a better prompt.

### The loop

1. Split the training data into a **feedback set** (to learn from) and a **Pareto set** (to score on).
2. Pick a parent prompt from the pool.
3. Pick one module of the system, taking turns.
4. Run the parent on 3 feedback examples. Collect transcripts, scores and written feedback.
5. A model reads all that and rewrites the module's prompt.
6. Run the child on the same 3 examples. If it did not improve, throw it away.
7. Otherwise score it on the whole Pareto set and add it to the pool.
8. At the end, return the prompt with the best average on the Pareto set.

**Picking the parent (step 2)** is where "Pareto" comes in. For each example, find the prompts tied for
the best score. Drop any prompt that is redundant given the others. Choose among the rest, with
more weight for prompts that win on more examples. A prompt with a poor average survives if it
is the only one that solves example 17, because it may know something the others don't.

**Merge** is an optional extra. If two prompts share an ancestor and each improved a different
module, combine the two improved modules.

### Results

Test scores averaged over six benchmarks:

| | Qwen3 8B | GPT-4.1 mini |
|---|---|---|
| Unoptimised | 45.23 | 53.03 |
| GRPO (reinforcement learning, 24,000 rollouts) | 48.91 | not possible (closed weights) |
| MIPROv2 (earlier prompt optimiser) | 47.84 | 58.67 |
| TextGrad | not reported | 59.14 |
| **GEPA** | **54.85** | **65.22** |
| GEPA + merge | 52.40 | 66.36 |

- **Parent selection matters.** On four benchmarks, Pareto selection gained 12.44 points,
  against 6.05 for always editing the best prompt and 5.11 for beam search.
- **Prompts transfer.** Prompts evolved on Qwen3 8B gained 9.00 points on GPT-4.1 mini, more
  than the other optimisers gained when run on GPT-4.1 mini directly.

### What to be careful about

- **"35x fewer rollouts" is the best case.** It is 24,000 / 678 on IFBench, where 678 is when the
  best prompt *appeared*. The full GEPA budget there was 3,593, which is 6.7x fewer. Averaged over
  tasks the budget was 3,936, about 6x fewer. That is still a big saving.
- **GRPO won on AIME-2025**, 38 to 32. That test has only 30 distinct questions, so 6 points is
  about two questions. GEPA's 10-point AIME gain on GPT-4.1 mini is about three.
- **Merge is unreliable.** On IFBench with Qwen it scored 28.23, below the unoptimised 36.90.
- **The RL baseline may not be the strongest possible.** On IFBench GRPO finished below the
  unoptimised model. The authors tried several settings and report that full fine-tuning gave a
  similar picture. Version 1 also said weight updates would likely win when data is plentiful.
- **Most rollouts teach nothing.** They go to scoring the Pareto set. By the authors' count, only
  79 to 737 training rollouts were needed to reach the best prompts.
- **It can miss the real cause.** A [later paper](https://arxiv.org/abs/2603.18388) started GEPA from
  a prompt that asked for the answer *before* the working. GEPA never spotted this, and GSM8K accuracy
  fell from 23.81% to 13.50%. Those authors propose a competing method.

## AlphaEvolve

### The idea

A language model's ideas are often wrong, but for some problems a computer can check them. So
generate many, trust only the checker, and build on what works. It extends DeepMind's FunSearch:

| | FunSearch | AlphaEvolve |
|---|---|---|
| Evolves | One Python function, 10-20 lines | Whole files, hundreds of lines, any language |
| Model calls | Millions, small models | Thousands, strong models |
| Evaluation | Up to 20 minutes on 1 CPU | Hours, in parallel, on accelerators |
| Metrics | One | Several |

### The loop

```python
parent, inspirations = database.sample()
prompt  = prompt_sampler.build(parent, inspirations)
diff    = llm.generate(prompt)              # SEARCH/REPLACE blocks
child   = apply_diff(parent, diff)
results = evaluator.execute(child)
database.add(child, results)
```

- **The person supplies** a starting program with the editable parts marked, and an `evaluate`
  function that returns scores.
- **Two models:** Gemini 2.0 Flash for many quick ideas, Gemini 2.0 Pro for fewer, better ones.
- **Evaluation cascade:** cheap tests first, so bad programs are dropped early.
- **Several scores:** tracking extra metrics often helped the main one, perhaps by adding variety.
- **Meta-prompts:** the model also evolves its own instructions.

**What to evolve is a choice, and it matters.** You can evolve the answer, a function that builds
it, or a *search program* that hunts for it. For many of the maths problems, each program got a fixed time
(1,000 seconds, for example) to improve the best answer so far. Early programs made big jumps
and later ones fine-tuned.

### Results

- **4x4 matrix multiplication** in 48 multiplications, for complex numbers. Strassen's 1969 method,
  applied twice, needs 49. AlphaEvolve evolved the optimiser that found it, over 15 mutations.
  It improved the best known count for 14 matrix sizes.
- **Over 50 maths problems:** matched the best known answer on about 75% and beat it on about 20%.
  In 11 dimensions, the kissing number's lower bound went from 592 to 593.
- **Data centres:** a two-variable scoring rule that recovers 0.7% of Google's fleet-wide compute.
- **Gemini training:** a kernel 23% faster, which cut total training time by 1%.
- **A GPU attention kernel** 32% faster.

### What to be careful about

- **Simple baselines do well.** [Gideoni et al.](https://arxiv.org/abs/2602.16805) took nine of the
  maths problems with a $20 budget each. Asking a model over and over, conditioned on earlier
  programs, matched or beat AlphaEvolve on 4 of 9. Restating one problem better
  helped more than any search method did. But the baselines reached only 438 on the kissing
  number, against 593, so the full system is not redundant.
- **The budget is not stated.** The paper says "thousands" of samples and gives no cost per result,
  which makes fair comparison hard.
- **The database is barely described.** It is "inspired by" MAP-Elites and islands, with no
  algorithm given.
- **Ablations cover two problems**, with three runs each. Every part tested helped.
- **The 48 result has a narrow meaning.** It concerns methods that can be reused recursively on bigger
  matrices. The paper notes that non-recursive methods with fewer than 49 already existed. A
  [follow-up](https://arxiv.org/abs/2506.13242) then removed the need for complex numbers.
- **The chip result was small.** AlphaEvolve removed unnecessary bits from a TPU circuit, but the paper
  says later design tools caught the same thing independently.
- **It needs an automatic checker.** The authors call this the main limitation.

## How they fit together

GEPA's paper draws the line this way: AlphaEvolve searches for a solution to a single hard problem,
while GEPA learns a prompt across a whole set of problems. The line is blurring. GEPA's authors also
used it to write GPU and NPU kernels, and their package now has an `optimize_anything` function that
handles any text, including a single hard problem.

Which to reach for:

- **You have an AI system and examples of the task:** GEPA.
- **You have one problem and a trustworthy checker:** an AlphaEvolve-style search, but run the simple
  repeated-sampling baseline first.
- **You have lots of data and can train the weights:** compare against reinforcement learning, as in
  [`../rlvr`](../rlvr).

In all three, the checker decides what gets learned. Time spent on better feedback and a better
problem statement will often pay more than a cleverer search.

## The toy code

Both files need only numpy. **Neither calls a language model.** A few lines of code stand in for it,
so these show how the *search* works, not how good the real systems are.

### `toy_gepa.py`: is reading feedback better than just seeing a score?

A pretend student makes a mistake unless its prompt holds the rule that prevents it. The prompt
starts empty. "Reflect" reads which mistakes were made. "Blind" makes the same kind of edit but guesses the rule.

Accuracy on unseen problems, average of 40 seeds:

| Rollouts | 500 | 1,000 | 2,000 | 4,000 |
|---|---|---|---|---|
| Reflect + Pareto (GEPA) | 41% | 100% | 100% | 100% |
| Reflect + Pareto + merge | 41% | 100% | 100% | 100% |
| Reflect + best-only | 35% | 97% | 100% | 100% |
| Blind + Pareto | 10% | 36% | 91% | 100% |
| Blind + best-only | 8% | 29% | 81% | 100% |

- **Reading the feedback matters most:** 100% against 36% at 1,000 rollouts. This is partly built
  in, because the toy's feedback is always right. Real feedback is not.
- **The toy does not reproduce the paper's Pareto advantage.** The gap is small here, and it vanished
  when I shrank the prompt to 3 or 4 rules. The toy's rules never conflict, so always editing
  the best prompt rarely gets stuck. Merge made no difference either.

### `toy_alphaevolve.py`: can random edits plus a checker invent a good rule?

One machine must choose which job to run next, and finishing late costs money. The program being evolved is a
real Python scoring function, changed by SEARCH/REPLACE diffs.

Lateness cost per job on 500 unseen piles, lower is better (24 seeds, 1,500 tries each):

| | Average | Range |
|---|---|---|
| First come, first served (the starting program) | 244.0 | |
| Earliest due | 153.8 | |
| Weight / size | 117.6 | |
| ATC, a well-known rule designed by people | 64.8 | |
| **Islands + MAP-Elites** | **71.5** | 64.4 to 79.9 |
| Always edit the best program | 75.1 | 66.5 to 92.9 |
| No evolution (always edit the start) | 92.8 | 87.8 to 102.0 |

- **Building on earlier programs matters most:** 71.5 against 92.8. The "no evolution" row is weak
  partly because one random edit can only make a short formula. A real model can write a long
  program in one go, which is why simple sampling does better in Gideoni et al.
- **Keeping variety is slower at first, then better.** After 300 tries, always editing the best was
  ahead in training (81.8 against 84.5). By 1,500 it was behind (74.6 against 71.2).
- **The best run equalled the human rule** (64.4 against 64.8), but its formula is hard to read. Nothing
  in the score asked for simplicity.
- **The problem has to leave room to improve.** I first tried packing jobs onto machines, like the paper's
  data-centre example. Every rule I tried landed within a few points of the others, and the evolved ones mostly
  overfit 12 training examples. I switched problems, so this one was chosen because it shows
  the effect.

Run them with:

    python3 toy_gepa.py           # about 15 seconds
    python3 toy_alphaevolve.py    # about 40 seconds on 4 cores
