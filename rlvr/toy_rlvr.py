"""RLVR (Reinforcement Learning with Verifiable Rewards) in one small file.

Task:     given two digits a and b, write a + b as two digits ("7+5=" -> "12").
Model:    a tiny neural net that writes its answer one digit at a time.
Verifier: a plain function that checks the finished answer. 1 = right, 0 = wrong.

The model is never shown a correct answer. It only guesses and gets a score.

    python3 toy_rlvr.py                      # normal training
    python3 toy_rlvr.py --verifier sloppy    # what a bad verifier teaches
    python3 toy_rlvr.py --entropy 0          # what happens without exploration
"""
import argparse

import numpy as np

ANSWER_LEN = 2
START = 10  # "previous digit" before anything has been written


# ---------- 1. The verifier: the "VR" in RLVR ----------

def strict_verifier(a, b, answer):
    """Is the whole answer right?"""
    return float(answer[0] * 10 + answer[1] == a + b)


def sloppy_verifier(a, b, answer):
    """Buggy on purpose: only looks at the last digit."""
    return float(answer[1] == (a + b) % 10)


VERIFIERS = {"strict": strict_verifier, "sloppy": sloppy_verifier}


# ---------- 2. The policy: a tiny "language model" ----------

class Policy:
    """(a, b, position, previous digit) -> probabilities for the next digit."""

    answer_len = ANSWER_LEN

    def __init__(self, rng, hidden=128):
        n_in = self.encode(*np.zeros((4, 1), dtype=int)).shape[1]
        self.params = [
            rng.normal(0, 1 / np.sqrt(4), (n_in, hidden)),  # 4 inputs are "on"
            np.zeros(hidden),
            np.zeros((hidden, 10)),  # zeros: starts out guessing uniformly
            np.zeros(10),
        ]
        self.m = [np.zeros_like(p) for p in self.params]
        self.v = [np.zeros_like(p) for p in self.params]
        self.t = 0

    def encode(self, a, b, pos, prev):
        """What the net sees: one switch turned on per symbol."""
        return np.concatenate([np.eye(10)[a], np.eye(10)[b],
                               np.eye(self.answer_len)[pos], np.eye(11)[prev]], axis=1)

    def forward(self, a, b, pos, prev):
        x = self.encode(a, b, pos, prev)
        W1, b1, W2, b2 = self.params
        h = np.tanh(x @ W1 + b1)
        logits = h @ W2 + b2
        p = np.exp(logits - logits.max(axis=1, keepdims=True))
        return x, h, p / p.sum(axis=1, keepdims=True)

    def generate(self, a, b, rng=None):
        """Write answers digit by digit. With rng: sample. Without: best guess."""
        prev = np.full(len(a), START)
        answer = []
        for i in range(self.answer_len):
            _, _, p = self.forward(a, b, np.full(len(a), i), prev)
            if rng is None:
                prev = p.argmax(axis=1)
            else:
                u = rng.random((len(a), 1))
                prev = np.minimum((p.cumsum(axis=1) < u).sum(axis=1), 9)
            answer.append(prev)
        return np.stack(answer, axis=1)

    def gradient(self, a, b, answer, advantage, entropy=0.0):
        """Gradient of  mean( advantage * log prob(answer) + entropy * H ).

        H is how undecided the policy is. Rewarding it a little keeps it exploring.
        """
        total = [np.zeros_like(p) for p in self.params]
        prev = np.full(len(a), START)
        W2 = self.params[2]
        for i in range(self.answer_len):
            x, h, p = self.forward(a, b, np.full(len(a), i), prev)
            # d log p(chosen) / d logits  =  onehot(chosen) - p
            d_logits = (np.eye(10)[answer[:, i]] - p) * advantage[:, None]
            log_p = np.log(p + 1e-12)
            H = -(p * log_p).sum(axis=1, keepdims=True)
            d_logits += entropy * -p * (log_p + H)
            d_logits /= len(a)
            d_h = (d_logits @ W2.T) * (1 - h ** 2)
            for g, new in zip(total, [x.T @ d_h, d_h.sum(0),
                                      h.T @ d_logits, d_logits.sum(0)]):
                g += new
            prev = answer[:, i]
        return total

    def step(self, grads, lr):
        """Adam, going uphill (we want more reward)."""
        self.t += 1
        for p, g, m, v in zip(self.params, grads, self.m, self.v):
            m += 0.1 * (g - m)
            v += 0.001 * (g ** 2 - v)
            p += lr * (m / (1 - 0.9 ** self.t)) / (np.sqrt(v / (1 - 0.999 ** self.t)) + 1e-8)


# ---------- 3. The training loop: the "RL" in RLVR ----------

def accuracy(policy, problems):
    """True accuracy: always the strict check, whatever we trained on."""
    a, b = problems.T
    answers = policy.generate(a, b)
    return np.mean([strict_verifier(*row) for row in zip(a, b, answers)])


def train(verifier="strict", steps=1000, samples=16, lr=0.003, entropy=0.3,
          seed=0, log=True):
    rng = np.random.default_rng(seed)
    policy = Policy(rng)
    verify = VERIFIERS[verifier]

    problems = np.array([(a, b) for a in range(10) for b in range(10)])
    rng.shuffle(problems)
    held_out, training = problems[:15], problems[15:]

    # Each problem is attempted `samples` times per step.
    a, b = np.repeat(training, samples, axis=0).T

    if log:
        print(" step | reward | true accuracy | held-out accuracy")
    for step in range(steps + 1):
        # SAMPLE: try every problem many times
        answers = policy.generate(a, b, rng)
        # VERIFY: score every attempt
        reward = np.array([verify(*row) for row in zip(a, b, answers)])
        # COMPARE: was this attempt better than the others on the same problem?
        groups = reward.reshape(-1, samples)
        advantage = groups - groups.mean(axis=1, keepdims=True)
        advantage = (advantage / (groups.std(axis=1, keepdims=True) + 1e-6)).ravel()

        if log and step % max(1, steps // 10) == 0:
            print(f"{step:5d} | {reward.mean():6.2f} | {accuracy(policy, training):13.2f}"
                  f" | {accuracy(policy, held_out):8.2f}")
        # UPDATE: make better-than-average attempts more likely
        if step < steps:
            policy.step(policy.gradient(a, b, answers, advantage, entropy), lr)
    return policy, training, held_out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--verifier", choices=VERIFIERS, default="strict")
    ap.add_argument("--steps", type=int, default=1000)
    ap.add_argument("--samples", type=int, default=16, help="attempts per problem")
    ap.add_argument("--lr", type=float, default=0.003)
    ap.add_argument("--entropy", type=float, default=0.3, help="exploration bonus")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    policy, training, _ = train(**vars(args))
    print("\nSome answers after training:")
    for a, b in training[:6]:
        ans = policy.generate(np.array([a]), np.array([b]))[0]
        mark = "right" if strict_verifier(a, b, ans) else "WRONG"
        print(f"  {a}+{b}= {ans[0]}{ans[1]}  {mark}")
