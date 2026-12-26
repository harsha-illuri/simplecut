"""Time describe calls on each endpoint.

    uv run python -m spike.bench [--config local.toml] [--endpoint desktop] [--shots 6]

By default it describes synthetic fixture shots (generated on the spot, no
real footage), which is enough to measure speed. With --real it uses shots
from the real run instead. It prints only timings and token rates.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

from spike import logs
from spike.config import Config, load_config
from spike.describe import Context, describe_segment
from spike.ingest import ingest, load_takes
from spike.llm import LocalModel, ModelError
from spike.shots import load_segments, run_shots

ROOT = Path(__file__).resolve().parents[1]
BENCH_BRIEF = "A week by the sea with friends. Make it 7-10 minutes."


def fixture_run(cfg: Config) -> Config:
    """Synthetic footage through ingest and shots, in runs/bench-fixtures."""
    sys.path.insert(0, str(ROOT / "tests" / "fixtures"))
    import make_fixtures

    make_fixtures.build()
    bcfg = Config(runs_dir=cfg.runs_dir, run_name="bench-fixtures", proxy_encoder=cfg.proxy_encoder,
                  shot_detector="ffmpeg", beat_tracker="onset")
    if not (bcfg.run_dir / "shots.jsonl").exists():
        ingest(bcfg, make_fixtures.DEFAULT_OUT / "trip")
        run_shots(bcfg)
    return bcfg


def bench_endpoint(cfg: Config, run_cfg: Config, name: str, n: int, n_frames: int) -> dict:
    ep = cfg.endpoint(name)
    model = LocalModel(ep)
    takes = {t.id: t for t in load_takes(run_cfg.run_dir)}
    segs = load_segments(run_cfg.run_dir)
    if not segs:
        raise SystemExit("no shots to benchmark")
    segs = (segs * (n // len(segs) + 2))[: n + 1]  # +1 warm-up call
    ctx = Context(brief=BENCH_BRIEF)
    rows, failed = [], 0
    for i, seg in enumerate(segs):
        take = takes[seg.take]
        t0 = time.monotonic()
        try:
            r = describe_segment(model, seg, take, run_cfg.run_dir / take.proxy, ctx, n_frames)
        except ModelError:
            failed += 1
            continue
        wall = time.monotonic() - t0
        if i > 0:
            rows.append((wall, r))
    model.close()
    if not rows:
        return {"endpoint": name, "model": ep.model, "ok": 0, "failed": failed}

    def med(xs):
        xs = [x for x in xs if x]
        return statistics.median(xs) if xs else 0.0

    return {
        "endpoint": name, "model": ep.model, "ok": len(rows), "failed": failed,
        "s_per_shot": med([w for w, _ in rows]),
        "prompt_tokens": med([r.prompt_tokens / r.attempts for _, r in rows]),
        "completion_tokens": med([r.completion_tokens / r.attempts for _, r in rows]),
        "prompt_tps": med([r.prompt_tps for _, r in rows]),
        "gen_tps": med([r.gen_tps for _, r in rows]) or med([r.completion_tokens / r.seconds for _, r in rows]),
        "retries": sum(r.attempts > 1 for _, r in rows),
    }


@logs.quiet_main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    logs.add_common_args(p)
    p.add_argument("--endpoint", action="append", help="endpoint name (repeatable; default: all)")
    p.add_argument("--shots", type=int, default=6, help="timed calls per endpoint, after one warm-up")
    p.add_argument("--frames", type=int, default=6, help="frames per shot")
    p.add_argument("--real", action="store_true", help="use shots from the real run instead of fixtures")
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    logs.setup(cfg.run_dir, a.local_debug, a.verbose)
    if not cfg.endpoints:
        logs.warn("no endpoints in local.toml")
        return 2
    run_cfg = cfg if a.real else fixture_run(cfg)
    names = a.endpoint or [e.name for e in cfg.endpoints]
    results = []
    for name in names:
        logs.info("benchmarking %s ...", name)
        try:
            results.append(bench_endpoint(cfg, run_cfg, name, a.shots, a.frames))
        except ModelError as e:
            results.append({"endpoint": name, "error": str(e)})
    print(f"\n{'endpoint':<12} {'model':<18} {'ok':>3} {'fail':>4} {'s/shot':>7} {'prompt tok':>10} "
          f"{'out tok':>7} {'prompt t/s':>10} {'gen t/s':>8} {'retries':>7}")
    for r in results:
        if "error" in r or not r.get("ok"):
            print(f"{r['endpoint']:<12} {r.get('error', 'all calls failed')}")
            continue
        print(f"{r['endpoint']:<12} {r['model'][:18]:<18} {r['ok']:>3} {r['failed']:>4} {r['s_per_shot']:>7.2f} "
              f"{r['prompt_tokens']:>10.0f} {r['completion_tokens']:>7.0f} {r['prompt_tps']:>10.1f} "
              f"{r['gen_tps']:>8.1f} {r['retries']:>7}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
