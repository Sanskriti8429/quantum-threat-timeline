"""Stage 5g, full version: a memory experiment with noisy syndrome measurements, several rounds, distances 3 to 7.

Setting ("phenomenological" noise): rotated surface code of distance d, X errors only, T rounds (T = d by default).
Every round each data qubit flips with probability p (and each neighbouring pair of data qubits flips together with
probability q, correlated noise); each Z-check outcome is then measured wrongly with probability pm (default p).
A last, perfect round reads the data qubits out. The decoder sees the detection events (changes of each check
outcome from one round to the next) and must say whether the logical qubit flipped.

Decoders: minimum-weight perfect matching on the space-time graph (networkx blossom matching; the standard
classical decoder, optimal for independent faults of this kind), no decoding, and a neural network (three hidden
layers, written in NumPy with hand-coded backpropagation and Adam) trained online on a fresh stream of simulated
shots, so it can never overfit.
"""
import heapq
import math

import networkx as nx
import numpy as np

from qec_decoders import surface_code


# ---------- the experiment ----------
class Memory:
    def __init__(self, d, rounds=None):
        self.d = d
        self.T = rounds or d
        self.n, self.zs, _, self.row0, _ = surface_code(d)
        self.m = len(self.zs)
        self.H = np.zeros((self.m, self.n), dtype=np.float32)
        for i, st in enumerate(self.zs):
            self.H[i, st] = 1
        self.pairs = ([(r * d + c, r * d + c + 1) for r in range(d) for c in range(d - 1)]
                      + [(r * d + c, (r + 1) * d + c) for r in range(d - 1) for c in range(d)])
        self.Pair = np.zeros((len(self.pairs), self.n), dtype=np.float32)
        for i, (a, b) in enumerate(self.pairs):
            self.Pair[i, a] = 1
            self.Pair[i, b] = 1
        self.logical = np.zeros(self.n, dtype=np.float32)
        self.logical[self.row0] = 1
        self.n_det = (self.T + 1) * self.m

    def simulate(self, shots, p, pm=None, q=0.0, rng=None):
        """Returns detection events (shots, (T+1)*m) as uint8 and the logical flip (shots,) as uint8."""
        rng = rng or np.random.default_rng()
        pm = p if pm is None else pm
        T, n, m = self.T, self.n, self.m
        X = (rng.random((shots, T, n)) < p).astype(np.float32)
        if q > 0:
            ev = (rng.random((shots, T, len(self.pairs))) < q).astype(np.float32)
            X = (X + ev @ self.Pair) % 2
        E = np.cumsum(X, axis=1) % 2                              # accumulated data error after each round
        S = (E @ self.H.T) % 2                                    # true syndromes, (shots, T, m)
        M = (S + (rng.random((shots, T, m)) < pm)) % 2            # measured, with errors
        M = np.concatenate([M, S[:, -1:, :]], axis=1)             # last round perfect: (shots, T+1, m)
        D = M.copy()
        D[:, 1:, :] = (M[:, 1:, :] + M[:, :-1, :]) % 2
        L = (E[:, -1, :] @ self.logical) % 2
        return D.reshape(shots, -1).astype(np.uint8), L.astype(np.uint8)


# ---------- minimum-weight perfect matching ----------
class MatchingDecoder:
    """MWPM on the space-time graph: a node per check per layer, space edges for data errors (to the boundary
    where a qubit touches one check), time edges for measurement errors. Weights are log-likelihood ratios."""
    def __init__(self, mem, p, pm=None):
        pm = p if pm is None else pm
        self.mem, T, m = mem, mem.T, mem.m
        self.B = (T + 1) * m
        w_space, w_time = math.log((1 - p) / p), math.log((1 - pm) / pm)
        edges = []
        for layer in range(T):
            for j in range(mem.n):
                cs = [i for i, st in enumerate(mem.zs) if j in st]
                par = 1 if j in mem.row0 else 0
                if len(cs) == 2:
                    edges.append((layer * m + cs[0], layer * m + cs[1], w_space, par))
                elif len(cs) == 1:
                    edges.append((layer * m + cs[0], self.B, w_space, par))
            for c in range(m):
                edges.append((layer * m + c, (layer + 1) * m + c, w_time, 0))
        N = self.B + 1
        adj = [[] for _ in range(N)]
        for u, v, w, par in edges:
            adj[u].append((v, w, par))
            adj[v].append((u, w, par))
        self.dist = np.full((N, N), np.inf)
        self.par = np.zeros((N, N), dtype=np.uint8)
        for s in range(N):
            d_, p_ = self.dist[s], self.par[s]
            d_[s] = 0.0
            heap = [(0.0, s)]
            while heap:
                du, u = heapq.heappop(heap)
                if du > d_[u] + 1e-12:
                    continue
                for v, w, pr in adj[u]:
                    nd = du + w
                    if nd < d_[v] - 1e-12:
                        d_[v] = nd
                        p_[v] = p_[u] ^ pr
                        heapq.heappush(heap, (nd, v))
        self.cache = {}

    def decode(self, det):
        return self._decode(tuple(int(i) for i in np.flatnonzero(det)))

    def _decode(self, nodes):
        if not nodes:
            return 0
        if nodes in self.cache:
            return self.cache[nodes]
        k, B = len(nodes), self.B
        G = nx.Graph()
        for i in range(k):
            G.add_edge(i, k + i, weight=float(self.dist[nodes[i], B]))
            for j in range(i + 1, k):
                G.add_edge(i, j, weight=float(self.dist[nodes[i], nodes[j]]))
                G.add_edge(k + i, k + j, weight=0.0)
        parity = 0
        for a, b in nx.min_weight_matching(G):
            if a < k and b < k:
                parity ^= int(self.par[nodes[a], nodes[b]])
            elif a < k or b < k:
                i = a if a < k else b
                parity ^= int(self.par[nodes[i], B])
        self.cache[nodes] = parity
        return parity

    def predict(self, D):
        return np.array([self.decode(row) for row in D], dtype=np.uint8)


# ---------- the neural network ----------
class Net:
    """Fully connected ReLU network with a logistic output, trained with Adam; backpropagation by hand."""
    def __init__(self, n_in, hidden=(256, 256, 256), seed=0, dtype=np.float32):
        rng = np.random.default_rng(seed)
        sizes = [n_in, *hidden, 1]
        self.W = [rng.normal(0, math.sqrt(2 / a), (a, b)).astype(dtype) for a, b in zip(sizes[:-1], sizes[1:])]
        self.b = [np.zeros(b, dtype) for b in sizes[1:]]
        self.m = [np.zeros_like(a) for a in self.W + self.b]
        self.v = [np.zeros_like(a) for a in self.W + self.b]
        self.t = 0

    def forward(self, x):
        acts = [x]
        for k in range(len(self.W)):
            z = acts[-1] @ self.W[k] + self.b[k]
            acts.append(np.maximum(z, 0) if k < len(self.W) - 1 else z)
        return acts                                            # last entry: logits, shape (batch, 1)

    def loss_and_grads(self, x, y):
        acts = self.forward(x)
        z = acts[-1][:, 0].astype(np.float64)
        loss = float(np.mean(np.maximum(z, 0) - z * y + np.log1p(np.exp(-np.abs(z)))))
        g = ((1 / (1 + np.exp(-z)) - y) / len(y)).astype(acts[-1].dtype)[:, None]
        gW, gb = [None] * len(self.W), [None] * len(self.W)
        for k in range(len(self.W) - 1, -1, -1):
            gW[k], gb[k] = acts[k].T @ g, g.sum(0)
            if k > 0:
                g = (g @ self.W[k].T) * (acts[k] > 0)
        return loss, gW + gb

    def step(self, x, y, lr):
        loss, grads = self.loss_and_grads(x, y)
        self.t += 1
        for i, (a, g) in enumerate(zip(self.W + self.b, grads)):
            self.m[i] = 0.9 * self.m[i] + 0.1 * g
            self.v[i] = 0.999 * self.v[i] + 0.001 * g * g
            a -= (lr * (self.m[i] / (1 - 0.9 ** self.t)) / (np.sqrt(self.v[i] / (1 - 0.999 ** self.t)) + 1e-8)).astype(a.dtype)
        return loss

    def predict(self, x):
        return (self.forward(x)[-1][:, 0] > 0).astype(np.uint8)


def train_network(mem, p, pm=None, q=0.0, steps=5000, batch=512, lr=2e-3, hidden=(256, 256, 256), seed=0, log=None):
    """Online training: every step draws a fresh batch of simulated shots (cosine learning-rate decay)."""
    rng = np.random.default_rng(seed)
    net = Net(mem.n_det, hidden, seed)
    for k in range(steps):
        x, y = mem.simulate(batch, p, pm, q, rng)
        loss = net.step(x.astype(np.float32), y.astype(np.float32), lr * (0.02 + 0.98 * 0.5 * (1 + math.cos(math.pi * k / steps))))
        if log and (k + 1) % log == 0:
            print(f"      step {k + 1}/{steps}  loss {loss:.4f}")
    return net


# ---------- evaluation ----------
def wilson(k, n, z=1.96):
    """95% Wilson score interval for k failures in n shots."""
    if n == 0:
        return 0.0, 1.0
    ph = k / n
    den = 1 + z * z / n
    centre = (ph + z * z / (2 * n)) / den
    half = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den
    return max(0.0, centre - half), min(1.0, centre + half)


def per_round(F, rounds):
    """Logical error per round from the failure probability F of a whole `rounds`-round experiment."""
    F = min(F, 0.4999)
    return 0.5 * (1 - (1 - 2 * F) ** (1 / rounds))


def evaluate(mem, p, pm=None, q=0.0, shots=20000, net=None, matcher=None, seed=12345):
    """Failures out of `shots` fresh shots for no decoding, matching and (optionally) the network."""
    rng = np.random.default_rng(seed)
    D, L = mem.simulate(shots, p, pm, q, rng)
    out = {"no decoding": int(L.sum())}
    matcher = matcher or MatchingDecoder(mem, p, pm)
    out["matching"] = int((matcher.predict(D) != L).sum())
    if net is not None:
        out["network"] = int((net.predict(D.astype(np.float32)) != L).sum())
    return out