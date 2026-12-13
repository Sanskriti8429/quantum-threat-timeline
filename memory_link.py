"""Stage 5g part 4: turn the measured error suppression into estimator inputs."""
from decoder_study import volume_at_lambda
from qec_memory import per_round, wilson

# (failures, shots) at p = 0.01, from memory_study.py runs on 2026-12-13
RUNS = {
    "independent errors": {
        "matching": {3: (100, 10000), 5: (44, 10000)},
        "network": {3: (104, 10000), 5: (74, 10000)},
    },
    "correlated errors (q = 0.003)": {
        "matching": {3: (561, 10000), 5: (573, 10000)},
        "network": {3: (548, 10000), 5: (717, 10000)},
    },
}


def rate(k, n, rounds):
    lo, hi = wilson(k, n)
    return per_round(k / n, rounds), per_round(lo, rounds), per_round(hi, rounds)


def suppression(a, b, da, db):
    """Lambda from distance da to db, with a conservative range built from the two Wilson intervals."""
    ra, rb = rate(*a, da), rate(*b, db)
    return ra[0] / rb[0], ra[1] / rb[2], ra[2] / rb[1]


def show(lam):
    r = volume_at_lambda(lam)
    return "no feasible design" if r is None else f"{r['physical_qubits'] / 1e6:.0f} M qubits, {r['expected_volume_Mqd']:.1f} Mqd"


if __name__ == "__main__":
    print("Error suppression per +2 in distance (d = 3 to 5), with a 95% range, and what the estimator needs")
    print("(effective error rate = 0.01 / Lambda; reaction time 10 us, cycle time 1 us)\n")
    for noise, decoders in RUNS.items():
        print(noise)
        for name, runs in decoders.items():
            lam, lo, hi = suppression(runs[3], runs[5], 3, 5)
            print(f"   {name:9s} Lambda = {lam:4.2f}  [{lo:4.2f}, {hi:4.2f}]  ->  {show(lam)}")
        print()
    lam, lo, hi = suppression((44, 10000), (15, 10000), 5, 7)
    print("Matching, independent errors, d = 5 to 7 (15 failures out of 10,000 at d = 7, so a wide range):")
    print(f"   Lambda = {lam:4.2f}  [{lo:4.2f}, {hi:4.2f}]")