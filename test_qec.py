import itertools
import unittest

import numpy as np

from qec_decoders import (events, failure, joint_distribution, min_weight_prediction, ml_prediction,
                          nn_prediction, sample, surface_code, table_prediction)


def check_matrices(d):
    n, zs, xs, row0, col0 = surface_code(d)
    HZ = np.zeros((len(zs), n), int); HX = np.zeros((len(xs), n), int)
    for i, s in enumerate(zs): HZ[i, s] = 1
    for i, s in enumerate(xs): HX[i, s] = 1
    return n, HZ, HX, row0, col0


class TestCode(unittest.TestCase):
    def test_counts_and_commutation(self):
        for d in (3, 5, 7):
            n, HZ, HX, row0, col0 = check_matrices(d)
            self.assertEqual((n, len(HZ), len(HX)), (d * d, (d * d - 1) // 2, (d * d - 1) // 2))
            self.assertTrue(((HX @ HZ.T) % 2 == 0).all())                      # stabilizers commute
            xl = np.isin(np.arange(n), col0).astype(int)
            self.assertTrue(((HZ @ xl) % 2 == 0).all())                          # logical X has no syndrome
            self.assertEqual(int(np.isin(col0, row0).sum()), 1)                  # and flips the logical read-out once
            self.assertTrue(all(np.isin(np.flatnonzero(r), row0).sum() % 2 == 0 for r in HX))  # stabilizers do not


class TestDistribution(unittest.TestCase):
    def test_matches_brute_force_over_all_events(self):
        d, p, q = 3, 0.07, 0.03
        m, ev = events(d, p, q)
        k = len(ev)
        subsets = np.arange(1 << k, dtype=np.int64)
        syn = np.zeros(1 << k, dtype=np.int64); lab = np.zeros(1 << k, dtype=np.int64); logp = np.zeros(1 << k)
        for i, (pi, h, b) in enumerate(ev):
            on = (subsets >> i) & 1
            syn ^= on * h; lab ^= on * b; logp += np.where(on == 1, np.log(pi), np.log(1 - pi))
        brute = np.zeros((2, 1 << m)); np.add.at(brute, (lab, syn), np.exp(logp))
        self.assertTrue(np.allclose(joint_distribution(d, p, q), brute, atol=1e-12))
        self.assertAlmostEqual(joint_distribution(5, 0.05, 0.02).sum(), 1.0, places=12)

    def test_min_weight_matches_exhaustive_search(self):
        n, HZ, _, row0, _ = check_matrices(3)
        best = {}
        for e in itertools.product([0, 1], repeat=n):
            e = np.array(e); s = int(sum(int(b) << i for i, b in enumerate((HZ @ e) % 2)))
            l = int(e[row0].sum() % 2); w = int(e.sum())
            best[(s, l)] = min(best.get((s, l), 99), w)
        pred, _ = min_weight_prediction(3)
        for s in range(16):
            w0, w1 = best.get((s, 0), 99), best.get((s, 1), 99)
            self.assertEqual(pred[s], int(w1 < w0))


class TestDecoders(unittest.TestCase):
    def test_maximum_likelihood_is_never_worse_than_min_weight_or_a_table(self):
        mw, _ = min_weight_prediction(5)
        for p, q in [(0.006, 0.0036), (0.03, 0.0), (0.12, 0.0)]:
            P = joint_distribution(5, p, q)
            fml = failure(P, ml_prediction(P))
            s, l = sample(P, 5000, np.random.default_rng(0))
            self.assertLessEqual(fml, failure(P, mw) + 1e-12)
            self.assertLessEqual(fml, failure(P, table_prediction(P, s, l, mw)) + 1e-12)

    def test_threshold_behaviour(self):
        mw3, _ = min_weight_prediction(3); mw5, _ = min_weight_prediction(5)
        low3, low5 = joint_distribution(3, 0.02), joint_distribution(5, 0.02)
        hi3, hi5 = joint_distribution(3, 0.2), joint_distribution(5, 0.2)
        self.assertLess(failure(low5, mw5), failure(low3, mw3))        # below threshold a bigger code helps
        self.assertGreater(failure(hi5, mw5), failure(hi3, mw3))       # above it a bigger code hurts

    def test_correlated_noise_separates_min_weight_from_maximum_likelihood(self):
        mw, _ = min_weight_prediction(5)
        P = joint_distribution(5, 0.006, 0.0036)
        self.assertLess(failure(P, ml_prediction(P)), 0.9 * failure(P, mw))
        P0 = joint_distribution(5, 0.006, 0.0)                        # independent noise: nothing to learn
        self.assertAlmostEqual(failure(P0, ml_prediction(P0)), failure(P0, mw), places=12)

    def test_network_with_a_million_samples_gets_most_of_the_way(self):
        mw, _ = min_weight_prediction(5)
        P = joint_distribution(5, 0.006, 0.0036)
        s, l = sample(P, 1_000_000, np.random.default_rng(0))
        f_nn = failure(P, nn_prediction(P, s, l, seed=0))
        self.assertLess(f_nn, failure(P, mw))
        self.assertLess(f_nn, 1.08 * failure(P, ml_prediction(P)))

    def test_network_with_few_samples_is_worse_than_the_classical_decoder(self):
        mw, _ = min_weight_prediction(5)
        P = joint_distribution(5, 0.006, 0.0036)
        s, l = sample(P, 1000, np.random.default_rng(0))
        self.assertGreater(failure(P, nn_prediction(P, s, l, seed=0)), 1.2 * failure(P, mw))


if __name__ == "__main__":
    unittest.main(verbosity=2)