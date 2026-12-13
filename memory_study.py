"""Stage 5g, full version, part 3: threshold scan with matching, then the network against matching.

    python memory_study.py                     everything (several minutes)
    python memory_study.py --quick             a faster, rougher run (about 1 to 2 minutes)
    python memory_study.py --only threshold    just the matching threshold scan
    python memory_study.py --only network --noise correlated

Results are also written to memory_results.csv.
"""
import argparse
import csv
import time

from qec_memory import Memory, MatchingDecoder, evaluate, per_round, train_network, wilson

P_SCAN = (0.01, 0.02, 0.03, 0.04)
Q_CORRELATED = 0.003
rows = []


def record(experiment, d, p, q, shots, decoder, failures):
    lo, hi = wilson(failures, shots)
    T = Memory(d).T
    rows.append([experiment, d, p, q, shots, decoder, failures, failures / shots, lo, hi, per_round(failures / shots, T)])
    return failures / shots, lo, hi


def threshold(shots):
    print("=== A. Matching decoder: logical failure of the whole experiment (95% interval) ===", flush=True)
    for p in P_SCAN:
        for d in (3, 5, 7):
            n = shots if (d < 7 or p == P_SCAN[0]) else max(shots // 2, 1000)
            t = time.time()
            r = evaluate(Memory(d), p, shots=n)
            f, lo, hi = record("threshold", d, p, 0.0, n, "matching", r["matching"])
            print(f"p = {p:.2f}  d = {d}:  {f:.4f}  [{lo:.4f}, {hi:.4f}]   ({n} shots, {time.time() - t:.0f} s)", flush=True)
    print("Below the threshold (between p = 0.02 and 0.03 here) a larger distance gives a lower failure; above it, a higher one.\n")


def network(shots, steps, q):
    p = 0.01
    label = "independent errors" if q == 0 else f"correlated pair errors, q = {q}"
    print(f"=== B. Network against matching, p = {p}, {label} ===", flush=True)
    per = {}
    for d in (3, 5):
        mem = Memory(d)
        print(f"   training the network for d = {d} ({steps} steps) ...", flush=True)
        t = time.time()
        net = train_network(mem, p, q=q, steps=steps, seed=0)
        r = evaluate(mem, p, q=q, shots=shots, net=net)
        for name, key in (("no decoding", "no decoding"), ("matching", "matching"), ("network", "network")):
            f, lo, hi = record("network", d, p, q, shots, name, r[key])
            per[(d, name)] = per_round(f, mem.T)
            print(f"   d = {d}  {name:12s} {f:.4f}  [{lo:.4f}, {hi:.4f}]", flush=True)
        print(f"   ({time.time() - t:.0f} s)", flush=True)
    for name in ("matching", "network"):
        print(f"   error suppression per +2 in distance, {name}: Lambda = {per[(3, name)] / per[(5, name)]:.2f} "
              f"(per-round error {per[(3, name)]:.2e} at d = 3, {per[(5, name)]:.2e} at d = 5)")
    print()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--only", choices=["threshold", "network", "both"], default="both")
    ap.add_argument("--noise", choices=["independent", "correlated", "both"], default="both")
    ap.add_argument("--shots", type=int, default=None)
    ap.add_argument("--steps", type=int, default=None)
    a = ap.parse_args()
    shots = a.shots or (3000 if a.quick else 10000)
    steps = a.steps or (1500 if a.quick else 5000)
    t0 = time.time()
    if a.only in ("threshold", "both"):
        threshold(shots)
    if a.only in ("network", "both"):
        for q in ([0.0] if a.noise == "independent" else [Q_CORRELATED] if a.noise == "correlated" else [0.0, Q_CORRELATED]):
            network(shots, steps, q)
    with open("memory_results.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["experiment", "d", "p", "q", "shots", "decoder", "failures", "failure_rate", "ci_low", "ci_high", "per_round_error"])
        w.writerows(rows)
    print(f"wrote memory_results.csv ({len(rows)} rows); total {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()