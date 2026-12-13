"""Stage 5g: run the decoder comparison and feed the result into the resource estimator."""
import time

import numpy as np

import export_sensitivity as ex
import sensitivity
from dataclasses import replace
from estimator import Params
from qec_decoders import (all_decoders, failure, joint_distribution, min_weight_prediction, ml_prediction,
                          nn_prediction, sample, surface_code, table_prediction)
from sensitivity import best

P_TH = 1e-2           # the estimator's threshold: effective error rate = P_TH / Lambda


def volume_at_lambda(lam):
    """Expected volume (Mqd), qubits and per-attempt hours of the cheapest n = 2048 design if the error
    suppression per +2 in distance were `lam` (reaction 10 us, cycle 1 us). None if infeasible."""
    P, r = best(replace(Params(n=2048), p=P_TH / lam))
    return None if r is None else r


if __name__ == "__main__":
    t0 = time.time()
    sensitivity.GRID.update(ex.FAST_GRID)

    print("=== 1. The codes ===")
    for d in (3, 5, 7):
        n, zs, xs, row0, col0 = surface_code(d)
        print(f"distance {d}: {n} data qubits, {len(zs)} Z checks and {len(xs)} X checks "
              f"({2 ** len(zs):,} possible syndromes)")

    print("\n=== 2. Exact logical failure per round; Lambda = failure(d=3) / failure(d=5) ===")
    print("(neural network and table trained on 200,000 samples)")
    results = {}
    for p, q in [(0.006, 0.0), (0.003, 0.0018), (0.006, 0.0036), (0.01, 0.006)]:
        r = {d: all_decoders(d, p, q, 200_000) for d in (3, 5)}
        results[(p, q)] = r
        print(f"p = {p}, correlated pair probability q = {q}")
        for k in r[3]:
            print(f"   {k:20s} d=3 {r[3][k]:.2e}   d=5 {r[5][k]:.2e}   Lambda {r[3][k] / r[5][k]:5.2f}")

    print("\n=== 3. How many samples does the network need? (d=5, p=0.006, q=0.0036, mean +- sd over 3 seeds) ===")
    p, q = 0.006, 0.0036
    P = joint_distribution(5, p, q); mw, _ = min_weight_prediction(5)
    f_mw, f_ml = failure(P, mw), failure(P, ml_prediction(P))
    print(f"min-weight {f_mw:.3e}   maximum likelihood {f_ml:.3e}")
    print("   samples   table + min-weight       neural network")
    for N in (100, 1000, 10_000, 100_000, 1_000_000):
        tb, nn = [], []
        for seed in range(3):
            s, l = sample(P, N, np.random.default_rng(seed))
            tb.append(failure(P, table_prediction(P, s, l, mw)))
            nn.append(failure(P, nn_prediction(P, s, l, seed=seed)))
        print(f"{N:10,d}   {np.mean(tb):.3e} +- {np.std(tb):.0e}    {np.mean(nn):.3e} +- {np.std(nn):.0e}")
    gain = lambda f: 100 * (f_mw - f) / (f_mw - f_ml)
    print(f"share of the achievable gain (min-weight to maximum likelihood) captured at 1,000,000 samples: "
          f"table {gain(np.mean(tb)):.0f}%, network {gain(np.mean(nn)):.0f}%")

    print("\n=== 4. Feeding a decoder's Lambda into the resource estimator (n = 2048) ===")
    print("effective error rate = 0.01 / Lambda; reaction time 10 us, cycle time 1 us, design re-optimized")
    print("  Lambda    p_eff     qubits    expected volume (Mqd)")
    base_vol = None
    for lam in (3.5, 4.0, 5.0, 6.0, 8.0, 10.0):
        r = volume_at_lambda(lam)
        print(f"  {lam:5.1f}   {P_TH / lam:.1e}   " + ("no feasible design" if r is None else f"{r['physical_qubits'] / 1e6:6.1f} M   {r['expected_volume_Mqd']:8.2f}"))
    r4 = results[(0.006, 0.0036)]
    lam = {k: r4[3][k] / r4[5][k] for k in r4[3]}
    print(f"\nAt p = 0.006, q = 0.0036 the decoders give Lambda: " + ", ".join(f"{k} {v:.2f}" for k, v in lam.items()))
    ratio = lam["maximum likelihood"] / lam["min-weight"]
    print(f"Maximum likelihood / min-weight Lambda ratio = {ratio:.3f}. Applying that ratio to two baseline Lambdas:")
    for base in (5.0, 3.5):
        a, b = volume_at_lambda(base), volume_at_lambda(base * ratio)
        print(f"  Lambda {base:.1f} -> {base * ratio:.2f}: expected volume {a['expected_volume_Mqd']:.2f} -> {b['expected_volume_Mqd']:.2f} Mqd "
              f"({b['expected_volume_Mqd'] / a['expected_volume_Mqd']:.2f}x), qubits {a['physical_qubits'] / 1e6:.1f} M -> {b['physical_qubits'] / 1e6:.1f} M")
    print(f"\n(done in {time.time() - t0:.0f} s)")