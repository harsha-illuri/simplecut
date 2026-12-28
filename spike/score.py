"""Score cuts against your must-have list.

    uv run python -m spike.score --must must-haves.toml plan.json [plan-baseline.json] [--clips insta360.csv]

must-haves.toml (kept locally, gitignored):

    [[must]]
    file = "phone/IMG_1234.MOV"   # relative to footage_dir
    start = "0:12"                # seconds or m:ss
    end = "0:18"
    label = "first touch of sand" # optional; never printed

A cut is a plan.json, or a CSV of clips with columns file,start,end (for
the Insta360 app's cut, written by hand from its timeline).

A must-have counts as hit when a clip overlaps it by at least --min-overlap
seconds (or half the must-have, if shorter). Output: recall per cut, and for
each miss the stage that lost it, by must-have number only.
"""

from __future__ import annotations

import argparse
import csv
import json
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from spike.files import read_text
from spike import logs
from spike.config import load_config
from spike.ingest import Take, load_takes


@dataclass
class Interval:
    take: str
    start: float
    end: float


def parse_time(v) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    parts = [float(p) for p in str(v).strip().split(":")]
    t = 0.0
    for p in parts:
        t = t * 60 + p
    return t


def to_take_time(takes: list[Take], file: str, start: float, end: float) -> Interval | None:
    file = file.replace("\\", "/").lstrip("./")
    for t in takes:
        for part in t.parts:
            if part.path == file or part.path.endswith("/" + file) or Path(part.path).name == file:
                return Interval(t.id, part.offset + start, part.offset + min(end, part.duration))
    return None


def load_must(path: Path, takes: list[Take]) -> tuple[list[Interval | None], int]:
    with path.open("rb") as f:
        items = tomllib.load(f).get("must", [])
    out, unknown = [], 0
    for m in items:
        iv = to_take_time(takes, m["file"], parse_time(m["start"]), parse_time(m["end"]))
        unknown += iv is None
        out.append(iv)
    return out, unknown


def plan_intervals(plan: dict) -> tuple[list[Interval], list[Interval]]:
    chosen, alts = [], []
    for ch in plan["chapters"]:
        for s in ch["slots"]:
            chosen.append(Interval(s["take"], s["take_in"], s["take_out"]))
            alts += [Interval(a["take"], a["take_in"], a["take_out"]) for a in s.get("alternates", []) if "take" in a]
    return chosen, alts


def csv_intervals(path: Path, takes: list[Take]) -> tuple[list[Interval], int]:
    out, unknown = [], 0
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            iv = to_take_time(takes, row["file"], parse_time(row["start"]), parse_time(row["end"]))
            if iv is None:
                unknown += 1
            else:
                out.append(iv)
    return out, unknown


def overlap(a: Interval, b: Interval) -> float:
    return max(0.0, min(a.end, b.end) - max(a.start, b.start)) if a.take == b.take else 0.0


def hit(m: Interval, clips: list[Interval], min_overlap: float) -> bool:
    need = min(min_overlap, (m.end - m.start) / 2)
    return any(overlap(m, c) >= need - 1e-6 for c in clips)


def diagnose(m: Interval, run_dir: Path, alts: list[Interval], min_overlap: float) -> str:
    """Where a missed must-have was lost: shots (junk kind), describe, or planner."""
    shots = [json.loads(l) for l in read_text(run_dir / "shots.jsonl").splitlines() if l.strip()] \
        if (run_dir / "shots.jsonl").exists() else []
    segs = [s for s in shots if overlap(m, Interval(s["take"], s["start"], s["end"])) > 0]
    if not segs:
        return "not in any shot"
    kept = [s for s in segs if not s["junk"]]
    if not kept:
        return "dropped as junk: " + "/".join(sorted({s["junk"] for s in segs}))
    cat_path = run_dir / "catalog.jsonl"
    cat = {}
    if cat_path.exists():
        cat = {r["id"]: r for r in map(json.loads, read_text(cat_path).splitlines()) if r}
    recs = [cat.get(s["id"]) for s in kept]
    if not any(r and r.get("desc") for r in recs):
        return "not described (failed)"
    if not any(r and r.get("desc") and r["desc"]["usable"] for r in recs):
        return "described as unusable"
    if hit(m, alts, min_overlap):
        return "planner: alternate only"
    fits = [r["desc"]["brief_fit"] for r in recs if r and r.get("desc")]
    return f"planner: skipped (brief_fit {max(fits)})"


@logs.quiet_main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    logs.add_common_args(p)
    p.add_argument("--must", required=True, help="must-have list (TOML)")
    p.add_argument("plans", nargs="*", help="plan files (default: plan.json in the run folder)")
    p.add_argument("--clips", action="append", default=[], help="CSV of clips (file,start,end), e.g. Insta360's cut")
    p.add_argument("--min-overlap", type=float, default=1.0, help="seconds of overlap that count as a hit")
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    logs.setup(cfg.run_dir, a.local_debug, a.verbose)
    run_dir = cfg.run_dir
    takes = load_takes(run_dir)
    must, unknown = load_must(Path(a.must), takes)
    if unknown:
        logs.warn("%d must-haves name files that ingest didn't find (numbers: %s)", unknown,
                  ", ".join(str(i) for i, m in enumerate(must, 1) if m is None))
    valid = [(i, m) for i, m in enumerate(must, 1) if m is not None]
    cuts: list[tuple[str, list[Interval], list[Interval]]] = []
    for name in a.plans or [str(run_dir / "plan.json")]:
        path = Path(name) if Path(name).exists() else run_dir / name
        chosen, alts = plan_intervals(json.loads(read_text(path)))
        cuts.append((path.name, chosen, alts))
    for name in a.clips:
        chosen, bad = csv_intervals(Path(name), takes)
        if bad:
            logs.warn("%s: %d clips name unknown files", Path(name).name, bad)
        cuts.append((Path(name).name, chosen, []))

    print(f"must-haves: {len(valid)} (of {len(must)} listed)")
    for name, chosen, alts in cuts:
        hits = [i for i, m in valid if hit(m, chosen, a.min_overlap)]
        runtime = sum(c.end - c.start for c in chosen)
        recall = len(hits) / len(valid) if valid else 0.0
        print(f"\n{name}: recall {len(hits)}/{len(valid)} = {recall:.0%}  ({len(chosen)} clips, {runtime / 60:.1f} min)")
        missed = [(i, m) for i, m in valid if i not in hits]
        if missed and alts is not None and name.endswith(".json"):
            reasons = Counter()
            for i, m in missed:
                r = diagnose(m, run_dir, alts, a.min_overlap)
                reasons[r] += 1
                print(f"  missed #{i}: {r}")
            print("  misses by stage: " + "; ".join(f"{k} x{v}" for k, v in reasons.most_common()))
        elif missed:
            print("  missed: " + ", ".join(f"#{i}" for i, _ in missed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
