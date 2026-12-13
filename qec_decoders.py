"""Stage 5g: a neural-network decoder against classical decoders, on small surface codes.

Setting (deliberately simple): rotated surface code of distance d, X errors only, "code capacity" noise
(perfect syndrome measurement, one round). Each data qubit flips with probability p; optionally every pair of
neighbouring qubits also flips together with probability q (correlated noise the classical decoder ignores).

Decoding reduces to predicting the logical class l of the error from the syndrome s: failure iff the prediction
is wrong. Because everything is tiny, the exact joint distribution P(l, s) is computed by dynamic programming,
so the exact logical failure rate of ANY decoder is a sum over syndromes (no Monte Carlo noise). The neural
network is trained on samples from P and then evaluated exactly.

Decoders compared: minimum-weight (what matching computes for independent errors), maximum likelihood (the best
possible, from the exact P), a lookup table learned from samples (falling back to minimum-weight on unseen
syndromes), and a small NumPy MLP.
"""
import numpy as np


# ---------- the code ----------
def surface_code(d):
    """Rotated surface code. Returns (n, z_stabilizers, x_stabilizers, row0, col0): data qubit index r*d + c;
    stabilizers as lists of qubit indices; row0 = support of the logical Z used to read the logical class;
    col0 = a logical X operator."""
    zs, xs = [], []
    for i in range(-1, d):
        for j in range(-1, d):
            qs = [r * d + c for r in (i, i + 1) for c in (j, j + 1) if 0 <= r < d and 0 <= c < d]
            typ = "X" if (i + j) % 2 == 0 else "Z"
            if 0 <= i <= d - 2 and 0 <= j <= d - 2:
                keep = True
            elif len(qs) == 2 and i in (-1, d - 1) and 0 <= j <= d - 2:
                keep = typ == "X"                      # top and bottom boundaries carry X checks
            elif len(qs) == 2 and j in (-1, d - 1) and 0 <= i <= d - 2:
                keep = typ == "Z"                      # left and right boundaries carry Z checks
            else:
                keep = False
            if keep:
                (xs if typ == "X" else zs).append(qs)
    return d * d, zs, xs, [c for c in range(d)], [r * d for r in range(d)]


def events(d, p, q):
    """Independent error events as (probability, syndrome mask, logical flip): single flips and neighbour pairs."""
    n, zs, _, row0, _ = surface_code(d)
    h = [sum(1 << i for i, st in enumerate(zs) if j in st) for j in range(n)]
    b = [1 if j in row0 else 0 for j in range(n)]
    ev = [(p, h[j], b[j]) for j in range(n)]
    if q > 0:
        for r in range(d):
            for c in range(d):
                j = r * d + c
                for k in ([j + 1] if c < d - 1 else []) + ([j + d] if r < d - 1 else []):
                    ev.append((q, h[j] ^ h[k], b[j] ^ b[k]))
    return len(zs), ev


def joint_distribution(d, p, q=0.0):
    """Exact P[l, s]: probability that the total error has logical class l and syndrome s."""
    m, ev = events(d, p, q)
    S = 1 << m
    P = np.zeros((2, S)); P[0, 0] = 1.0
    ar = np.arange(S)
    for pi, h, b in ev:
        src = P[::-1] if b else P
        P = (1 - pi) * P + pi * src[:, ar ^ h]
    return P


def min_weight_prediction(d):
    """Class predicted by a minimum-weight decoder (ties go to class 0), plus the share of tied syndromes."""
    m, ev = events(d, 0.1, 0.0)
    S = 1 << m
    dist = np.full((2, S), 1e9); dist[0, 0] = 0
    ar = np.arange(S)
    changed = True
    while changed:
        changed = False
        for _, h, b in ev:
            src = dist[::-1] if b else dist
            cand = src[:, ar ^ h] + 1
            new = np.minimum(dist, cand)
            if (new < dist).any():
                dist, changed = new, True
    return (dist[1] < dist[0]).astype(int), float((dist[0] == dist[1]).mean())


def ml_prediction(P):
    return (P[1] > P[0]).astype(int)


def failure(P, lhat):
    """Exact logical failure probability of a decoder that predicts class lhat[s] for syndrome s."""
    s = np.arange(P.shape[1])
    return float(P[1 - lhat, s].sum())


# ---------- learning ----------
def sample(P, n, rng):
    flat = P.ravel() / P.sum()
    idx = rng.choice(flat.size, size=n, p=flat)
    return idx % P.shape[1], idx // P.shape[1]           # syndromes, classes


def bits(s, m):
    return ((np.asarray(s)[:, None] >> np.arange(m)) & 1).astype(float)


def table_prediction(P, s, l, fallback):
    """Majority class per syndrome from samples; syndromes never seen fall back to a classical decoder."""
    S = P.shape[1]
    c = np.zeros((2, S)); np.add.at(c, (l, s), 1)
    out = fallback.copy()
    seen = c.sum(0) > 0
    out[seen] = (c[1][seen] > c[0][seen]).astype(int)
    return out


class MLP:
    """Two hidden ReLU layers, one logistic output, trained with Adam on cross-entropy. Backpropagation by hand."""
    def __init__(self, n_in, hidden=64, seed=0):
        r = np.random.default_rng(seed)
        self.W = [r.normal(0, np.sqrt(2 / n_in), (n_in, hidden)), r.normal(0, np.sqrt(2 / hidden), (hidden, hidden)),
                  r.normal(0, np.sqrt(1 / hidden), (hidden, 1))]
        self.b = [np.zeros(hidden), np.zeros(hidden), np.zeros(1)]
        self.m = [np.zeros_like(a) for a in self.W + self.b]; self.v = [np.zeros_like(a) for a in self.W + self.b]; self.t = 0

    def forward(self, x):
        a1 = np.maximum(0, x @ self.W[0] + self.b[0]); a2 = np.maximum(0, a1 @ self.W[1] + self.b[1])
        z = (a2 @ self.W[2] + self.b[2]).ravel()
        return a1, a2, 1 / (1 + np.exp(-np.clip(z, -30, 30)))

    def fit_counts(self, x, y, w, steps=2500, lr=3e-3):
        """Full-batch Adam on weighted rows (weight = how many times that (syndrome, class) was sampled).
        Identical to training on the individual samples, without repeating identical rows."""
        w = w / w.sum()
        for k in range(steps):
            a1, a2, p = self.forward(x)
            g3 = (w * (p - y))[:, None]
            gW3, gb3 = a2.T @ g3, g3.sum(0)
            g2 = (g3 @ self.W[2].T) * (a2 > 0); gW2, gb2 = a1.T @ g2, g2.sum(0)
            g1 = (g2 @ self.W[1].T) * (a1 > 0); gW1, gb1 = x.T @ g1, g1.sum(0)
            self.t += 1
            lr_k = lr * (0.05 + 0.95 * (1 - k / steps))
            for i, (a, g) in enumerate(zip(self.W + self.b, [gW1, gW2, gW3, gb1, gb2, gb3])):
                self.m[i] = .9 * self.m[i] + .1 * g; self.v[i] = .999 * self.v[i] + .001 * g * g
                a -= lr_k * (self.m[i] / (1 - .9 ** self.t)) / (np.sqrt(self.v[i] / (1 - .999 ** self.t)) + 1e-8)
        return self

    def predict(self, x):
        return (self.forward(x)[2] > 0.5).astype(int)


def nn_prediction(P, s, l, steps=2500, seed=0):
    """Train an MLP on samples (s, l) and return its predicted class for every syndrome."""
    S = P.shape[1]
    m = int(np.log2(S))
    c = np.zeros((2, S)); np.add.at(c, (l, s), 1)
    rows = np.argwhere(c > 0)                              # (class, syndrome) pairs that occurred
    net = MLP(m, seed=seed).fit_counts(bits(rows[:, 1], m), rows[:, 0].astype(float), c[rows[:, 0], rows[:, 1]], steps=steps)
    return net.predict(bits(np.arange(S), m))


def all_decoders(d, p, q, n_samples, seed=0):
    rng = np.random.default_rng(seed)
    P = joint_distribution(d, p, q)
    mw, _ = min_weight_prediction(d)
    s, l = sample(P, n_samples, rng)
    return {"min-weight": failure(P, mw), "maximum likelihood": failure(P, ml_prediction(P)),
            "table + min-weight": failure(P, table_prediction(P, s, l, mw)),
            "neural network": failure(P, nn_prediction(P, s, l, seed=seed))}