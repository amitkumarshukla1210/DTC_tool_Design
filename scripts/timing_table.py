"""Seconds per job step from the timing log (speed work).

python scripts/timing_table.py [timing.jsonl ...]      (default: data/logs/timing.jsonl)
Prints, per step: how many times it ran, total, average and longest seconds. With two files (before, after) it prints both
side by side with the speed-up."""
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def table(path: Path) -> dict:
    agg = defaultdict(lambda: [0, 0.0, 0.0])
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        a = agg[r["step"]]
        a[0] += 1
        a[1] += float(r["seconds"])
        a[2] = max(a[2], float(r["seconds"]))
    return dict(agg)


def main(argv: list[str]) -> int:
    if not argv:
        from backend.app import timing
        argv = [str(timing.log_path())]
    tabs = [table(Path(p)) for p in argv]
    steps = sorted(set().union(*tabs), key=lambda s: -max(t.get(s, [0, 0, 0])[1] for t in tabs))
    if len(tabs) == 1:
        print(f"{'Step':45} {'runs':>5} {'total s':>9} {'avg s':>8} {'max s':>8}")
        for s in steps:
            n, tot, mx = tabs[0][s]
            print(f"{s[:45]:45} {n:5d} {tot:9.2f} {tot / n:8.2f} {mx:8.2f}")
        return 0
    b, a = tabs[0], tabs[1]
    print(f"{'Step':45} {'before s':>9} {'after s':>9} {'faster':>7}")
    for s in steps:
        tb, ta = b.get(s, [0, 0.0, 0])[1], a.get(s, [0, 0.0, 0])[1]
        print(f"{s[:45]:45} {tb:9.2f} {ta:9.2f} {(tb / ta if ta else 0):6.1f}x")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
