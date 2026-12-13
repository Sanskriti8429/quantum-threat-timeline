import itertools
import unittest

import numpy as np

from qec_memory import Memory, MatchingDecoder, Net, evaluate, per_round, train_network, wilson


class Injected:
    """A stand-in random generator that makes Memory.simulate use exactly the faults we choose
    (with p = pm = 0.5 a drawn value of 0.0 means 'fault' and 1.0 means 'no fault'). q must be 0."""
    def __init__(self, data_faults, meas_faults, mem):
        self.data = np.ones((1, mem.T, mem.n)); self.meas = np.ones((1, mem.T, mem.m)); self.calls = 0
        for t, j in data_faults:
            self.data[0, t, j] = 0.0
        for t, c in meas_faults:
            self.meas[0, t, c] = 0.0

    def random(self, shape):
        self.calls += 1
        return self.data if self.calls == 1 else self.meas


def run_faults(mem, data_faults=(), meas_faults=()):
    D, L = mem.simulate(1, 0.5, rng=Injected(data_faults, meas_faults, mem))
    return D[0], int(L[0])


def all_single_faults(mem):
    return ([("d", t, j) for t in range(mem.T) for j in range(mem.n)]
            + [("m", t, c) for t in range(mem.T) for c in range(mem.m)])


def split(mem, faults):
    return [(t, x) for k, t, x in faults if k == "d"], [(t, x) for k, t, x in faults if k == "m"]


class TestSimulation(unittest.TestCase):
    def test_shapes_and_no_noise(self):
        mem = Memory(3)
        D, L = mem.simulate(50, 0.0, rng=np.random.default_rng(0))
        self.assertEqual(D.shape, (50, (mem.T + 1) * mem.m))
        self.assertEqual(L.shape, (50,))
        self.assertEqual(int(D.sum()) + int(L.sum()), 0)

    def test_a_single_data_error_makes_one_or_two_detection_events_in_one_layer(self):
        mem = Memory(3)
        for t in range(mem.T):
            for j in range(mem.n):
                D, _ = run_faults(mem, data_faults=[(t, j)])
                self.assertIn(int(D.sum()), (1, 2))
                self.assertEqual(int(D.reshape(mem.T + 1, mem.m)[t].sum()), int(D.sum()))

    def test_a_single_measurement_error_makes_two_events_in_neighbouring_layers(self):
        mem = Memory(3)
        for t in range(mem.T):
            D, L = run_faults(mem, meas_faults=[(t, 0)])
            grid = D.reshape(mem.T + 1, mem.m)
            self.assertEqual(int(grid[t, 0]) + int(grid[t + 1, 0]), 2)
            self.assertEqual(L, 0)


class TestMatching(unittest.TestCase):
    def test_every_single_fault_is_corrected(self):
        for d in (3, 5):
            mem = Memory(d); dec = MatchingDecoder(mem, 0.01)
            for f in all_single_faults(mem):
                D, L = run_faults(mem, *split(mem, [f]))
                self.assertEqual(dec.decode(D), L, f"distance {d}, fault {f}")

    def test_distance_3_cannot_correct_every_pair_of_faults(self):
        mem = Memory(3); dec = MatchingDecoder(mem, 0.01)
        bad = 0
        for f1, f2 in itertools.combinations(all_single_faults(mem), 2):
            D, L = run_faults(mem, *split(mem, [f1, f2]))
            bad += dec.decode(D) != L
        self.assertGreater(bad, 0)

    def test_distance_5_corrects_pairs_of_faults(self):
        mem = Memory(5); dec = MatchingDecoder(mem, 0.01)
        faults = all_single_faults(mem)
        rng = np.random.default_rng(0)
        for _ in range(400):
            i, j = rng.choice(len(faults), 2, replace=False)
            D, L = run_faults(mem, *split(mem, [faults[i], faults[j]]))
            self.assertEqual(dec.decode(D), L, f"{faults[i]} + {faults[j]}")

    def test_decoding_helps_and_larger_codes_help_below_threshold(self):
        r3 = evaluate(Memory(3), 0.01, shots=20000)
        r5 = evaluate(Memory(5), 0.01, shots=20000)
        self.assertLess(r3["matching"], 0.2 * r3["no decoding"])
        self.assertLess(r5["matching"], 0.6 * r3["matching"])

    def test_larger_codes_hurt_above_threshold(self):
        r3 = evaluate(Memory(3), 0.06, shots=6000)
        r5 = evaluate(Memory(5), 0.06, shots=6000)
        self.assertGreater(r5["matching"], r3["matching"])


class TestStatistics(unittest.TestCase):
    def test_wilson_interval(self):
        lo, hi = wilson(50, 100)
        self.assertAlmostEqual(lo, 0.4038, places=3)
        self.assertAlmostEqual(hi, 0.5962, places=3)
        lo, hi = wilson(0, 100)
        self.assertEqual(lo, 0.0)
        self.assertAlmostEqual(hi, 0.0370, places=3)

    def test_per_round(self):
        self.assertAlmostEqual(per_round(0.1, 1), 0.1, places=12)
        self.assertAlmostEqual(per_round(0.001, 5), 0.0002, places=6)


class TestNetwork(unittest.TestCase):
    def test_backpropagation_matches_numerical_gradients(self):
        rng = np.random.default_rng(1)
        net = Net(6, hidden=(5, 4), seed=3, dtype=np.float64)
        x = rng.integers(0, 2, (7, 6)).astype(np.float64)
        y = rng.integers(0, 2, 7).astype(np.float64)
        _, grads = net.loss_and_grads(x, y)
        params = net.W + net.b
        worst = 0.0
        for a, g in zip(params, grads):
            it = np.nditer(a, flags=["multi_index"], op_flags=["readwrite"])
            for _ in it:
                idx = it.multi_index
                old = a[idx]
                a[idx] = old + 1e-6; up, _ = net.loss_and_grads(x, y)
                a[idx] = old - 1e-6; down, _ = net.loss_and_grads(x, y)
                a[idx] = old
                worst = max(worst, abs((up - down) / 2e-6 - g[idx]))
        self.assertLess(worst, 1e-6)

    def test_network_learns_distance_3_decoding(self):
        mem = Memory(3)
        net = train_network(mem, 0.01, steps=1500)
        r = evaluate(mem, 0.01, shots=20000, net=net)
        self.assertLess(r["network"], 0.3 * r["no decoding"])
        self.assertLess(r["network"], 1.5 * r["matching"])


if __name__ == "__main__":
    unittest.main(verbosity=2)