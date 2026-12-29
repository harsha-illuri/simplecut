"""Stage 4: describe every kept shot with the local vision model.

    uv run python -m spike.describe [--config local.toml] [--endpoint desktop] [--workers 2]

Sends each segment's frames (JPEG, in memory) plus the brief to the llama.cpp
server and writes one strict-JSON record per segment to catalog.jsonl.
Replies are validated against DESCRIBE_SCHEMA and retried with feedback when
they are malformed or name times outside the shot. Results are cached per
segment, so an interrupted run resumes where it stopped.

Console output: counts, retries, error kinds, seconds per shot, tokens/s.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

from spike.files import read_text, write_text, writing
from spike import ff, logs
from spike.config import Config, Endpoint, load_config
from spike.ingest import Take, load_takes
from spike.llm import LocalModel, ModelDown, ModelError, Reply, image_part
from spike.shots import Segment, load_segments

PROMPT_VERSION = 2

PEOPLE_MOMENTS = ["first_time", "reaction", "interaction", "play", "family_group"]
PLACE_MOMENTS = ["landmark", "scenery", "wildlife", "food", "activity"]
MOMENT_TYPES = PEOPLE_MOMENTS + PLACE_MOMENTS + ["transition"]
DESCRIBED = "described.txt"
GIVE_UP = 5  # shots in a row the AI failed on because it isn't working at all
QUALITY_ISSUES = ["blur", "pocket", "floor", "dark", "shaky", "obstructed", "accidental", "other"]

DESCRIBE_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "people", "setting", "place", "emotion", "focus", "moment_type",
                 "best_span", "brief_fit", "fit_reason", "usable", "quality_issue"],
    "properties": {
        "summary": {"type": "string", "minLength": 3, "maxLength": 400},
        "people": {
            "type": "array",
            "maxItems": 12,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["who", "doing"],
                "properties": {"who": {"type": "string", "maxLength": 80}, "doing": {"type": "string", "maxLength": 160}},
            },
        },
        "setting": {"type": "string", "maxLength": 160},
        "place": {"type": ["string", "null"], "maxLength": 120},
        "emotion": {"type": "string", "enum": ["joyful", "excited", "funny", "tender", "calm", "awe",
                                               "neutral", "tired", "upset"]},
        "focus": {"type": "string", "enum": ["people", "place", "transition"]},
        "moment_type": {"type": "string", "enum": MOMENT_TYPES},
        "best_span": {
            "type": "object",
            "additionalProperties": False,
            "required": ["start", "end"],
            "properties": {"start": {"type": "number", "minimum": 0}, "end": {"type": "number", "minimum": 0}},
        },
        "brief_fit": {"type": "integer", "minimum": 1, "maximum": 5},
        "fit_reason": {"type": "string", "maxLength": 240},
        "usable": {"type": "boolean"},
        "quality_issue": {"type": ["string", "null"], "enum": QUALITY_ISSUES + [None]},
    },
}

SYSTEM_PROMPT = """You catalogue shots from someone's own videos for a film editor.
You see a few frames from one shot, with their times in seconds from the
start of the shot. Describe only what is visible. Do not guess names unless
the people notes let you recognise someone; otherwise describe the person
("toddler in a pink swimsuit", "older man in a blue cap"). Do not guess
private details such as health or pregnancy.

The film balances people AND places: scenery, wildlife, landmarks, food and
activities are wanted footage, not filler. Never mark a shot unusable or
score it low just because it has no people in it.

Fields:
- summary: one or two plain sentences of what happens. Name animals and
  notable things you see (a sea turtle, a train, a cake with candles).
- people: everyone visible, with what each is doing. Empty if nobody.
- setting: where it is (beach, hotel room, car, restaurant, trail...).
- place: a recognisable place or sight (a named beach, a volcano crater,
  a landmark) or null.
- emotion: the feeling of the moment.
- focus: "people" if the shot is about the people; "place" if it is about
  the place, sights, wildlife, food or an activity; "transition" for
  in-between footage (walking, driving, setting up).
- moment_type, choose the most specific:
  first_time: a visible first or novel experience (first steps into waves);
  reaction: a clear emotional response (laughing, surprise, delight, tears);
  interaction: someone engaging with a person, animal or object;
  play: playing or having fun (sand, a game, running, a sport);
  family_group: two or more people together, posing or sharing;
  landmark, scenery, wildlife, food, activity: about the place;
  transition: in-between footage.
- best_span: the strongest continuous part of the shot (the reaction, the
  peak of the action), as start and end seconds within the shot, 1.5 to 6
  seconds long. Do not just return the whole shot.
- brief_fit, how much the finished film needs this shot. Most home video is
  a 2 or 3; use 5 sparingly.
  5: a standout the film would be poorer without (a big reaction, a first,
     a milestone, a peak emotion, a striking sight);
  4: a strong moment, clearly better than the surrounding footage;
  3: good, ordinary footage that could fill a slot;
  2: weak or repetitive filler;
  1: irrelevant to the brief.
- fit_reason: one short line on why, comparing to ordinary footage.
- usable: false ONLY for technical or accidental problems (camera in a
  pocket, pointing at the floor, badly blurred or shaking, an accidental
  recording). Relevance never makes a shot unusable. quality_issue names the
  problem when usable is false.

Reply with one JSON object only."""


@dataclass
class Context:
    brief: str
    people: str = ""
    earlier: str = ""  # the same brief as an earlier version of SimpleCut put it: what it described still counts

    @property
    def digest(self) -> str:
        return hashlib.sha1(f"{self.brief}\n--\n{self.people}".encode()).hexdigest()[:12]


def frame_times(seg: Segment, n: int) -> list[float]:
    """n times spread across the segment, relative to the segment start."""
    d = seg.duration
    n = max(1, min(n, int(d * 2) or 1))
    return [round((i + 0.5) * d / n, 2) for i in range(n)]


def build_messages(seg: Segment, take: Take, ctx: Context, jpegs: list[tuple[float, bytes]]) -> list[dict]:
    lines = [f"Brief for the film: {ctx.brief.strip()}"]
    if ctx.people.strip():
        lines.append("People notes (how to recognise them):\n" + ctx.people.strip())
    lines.append(
        f"This shot is {seg.duration:.1f} seconds long, filmed in {take.orientation} orientation"
        + (" (part of a longer continuous take)" if seg.kind == "window" else "") + "."
    )
    content: list[dict] = [{"type": "text", "text": "\n\n".join(lines)}]
    for t, jpeg in jpegs:
        content.append({"type": "text", "text": f"Frame at {t:.1f} s:"})
        content.append(image_part(jpeg))
    content.append({"type": "text", "text": "Describe this shot as JSON."})
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": content}]


def span_check(duration: float):
    def check(data: dict) -> list[str]:
        s, e = data["best_span"]["start"], data["best_span"]["end"]
        problems = []
        if not (0 <= s < e <= duration + 0.05):
            problems.append(f"best_span must satisfy 0 <= start < end <= {duration:.2f} (the shot length)")
        if data["usable"] and data["quality_issue"] is not None:
            problems.append("quality_issue must be null when usable is true")
        return problems

    return check


def cache_key(seg: Segment, take: Take, endpoint: Endpoint, ctx: Context, n_frames: int) -> str:
    raw = f"{PROMPT_VERSION}|{endpoint.model}|{take.key}|{seg.start:.3f}|{seg.end:.3f}|{n_frames}|{ctx.digest}"
    return hashlib.sha1(raw.encode()).hexdigest()[:20]


def shot_time(take: Take, seg: Segment) -> str | None:
    if not take.created:
        return None
    return (datetime.fromisoformat(take.created) + timedelta(seconds=seg.start)).isoformat()


def describe_segment(model: LocalModel, seg: Segment, take: Take, proxy: Path, ctx: Context,
                     n_frames: int = 6, max_side: int = 512) -> Reply:
    jpegs = [(t, ff.frame_jpeg(proxy, seg.start + t, max_side=max_side)) for t in frame_times(seg, n_frames)]
    reply = model.chat_json(build_messages(seg, take, ctx, jpegs), DESCRIBE_SCHEMA,
                            check=span_check(seg.duration), schema_name="shot")
    span = reply.data["best_span"]
    span["end"] = round(min(span["end"], seg.duration), 2)
    span["start"] = round(span["start"], 2)
    return reply


def catalog_record(seg: Segment, take: Take, key: str, endpoint: Endpoint, reply: Reply | None, error: str | None) -> dict:
    return {
        "id": seg.id, "take": take.id, "start": seg.start, "end": seg.end,
        "duration": round(seg.duration, 3), "kind": seg.kind, "camera": take.camera,
        "time": shot_time(take, seg), "gps": take.gps, "orientation": take.orientation,
        "stats": {"luma": seg.luma, "sharpness": seg.sharpness, "motion": seg.motion},
        "desc": reply.data if reply else None, "error": error,
        "model": endpoint.model, "endpoint": endpoint.name, "key": key,
        "attempts": reply.attempts if reply else None, "seconds": round(reply.seconds, 2) if reply else None,
        "tokens": [reply.prompt_tokens, reply.completion_tokens] if reply else None,
        "tps": [round(reply.prompt_tps, 1), round(reply.gen_tps, 1)] if reply else None,
    }


def load_context(cfg: Config, brief: str | None = None, people: str | None = None) -> Context:
    if brief is None:
        if cfg.brief_file is None or not cfg.brief_file.exists():
            raise FileNotFoundError("no brief: set brief_file in local.toml or pass --brief")
        brief = read_text(cfg.brief_file)
    if people is None:
        people = read_text(cfg.people_file) if cfg.people_file and cfg.people_file.exists() else ""
    return Context(brief=brief, people=people)


def run_describe(cfg: Config, ctx: Context, endpoint_name: str | None = None, *, workers: int = 1,
                 n_frames: int = 6, limit: int | None = None, model: LocalModel | None = None,
                 out_name: str = "catalog.jsonl", sample: int | None = None) -> list[dict]:
    run_dir = cfg.run_dir
    endpoint = cfg.endpoint(endpoint_name)
    model = model or LocalModel(endpoint)
    takes = {t.id: t for t in load_takes(run_dir)}
    segs = load_segments(run_dir)
    if sample and len(segs) > sample:
        step = len(segs) / sample  # evenly spread, the same picks for every model
        segs = [segs[int(i * step)] for i in range(sample)]
    if limit:
        segs = segs[:limit]
    cache_dir = run_dir / "cache" / "describe"
    cache_dir.mkdir(parents=True, exist_ok=True)

    records: dict[str, dict] = {}
    todo: list[tuple[Segment, str]] = []
    for seg in segs:
        key = cache_key(seg, takes[seg.take], endpoint, ctx, n_frames)
        cached = cache_dir / f"{key}.json"
        if ctx.earlier and not cached.exists():
            cached = cache_dir / f"{cache_key(seg, takes[seg.take], endpoint, replace(ctx, brief=ctx.earlier), n_frames)}.json"
        if cached.exists():
            rec = json.loads(read_text(cached))
            rec.update(id=seg.id, take=seg.take)  # ids follow sort order; refresh
            records[seg.id] = rec
        else:
            todo.append((seg, key))
    logs.info("describe: %d segments, %d cached, %d to send to %s (%s)",
              len(segs), len(records), len(todo), endpoint.name, endpoint.model)

    described = run_dir / DESCRIBED  # segments finished so far, for the app's per-video status
    write_text(described, "".join(f"{i}\n" for i in records))
    lock = threading.Lock()
    down: list[str] = []  # shots in a row that failed because the AI itself doesn't work
    stats = {"done": 0, "failed": 0, "retried": 0, "seconds": 0.0, "gen_tps": [], "errors": {}}
    t0 = time.monotonic()

    def work(seg: Segment, key: str) -> dict:
        logs.progress("describe")  # pause or cancel before the next model call
        if len(down) >= GIVE_UP:  # the rest would fail too, one slow try at a time
            raise ModelDown(down[-1])
        take = takes[seg.take]
        reply, error = None, None
        try:
            reply = describe_segment(model, seg, take, run_dir / take.proxy, ctx, n_frames)
        except ModelError as e:
            error = str(e)
            if isinstance(e, ModelDown):
                down.append(error)
        except ff.FFmpegError:
            error = "frame extraction failed"
        rec = catalog_record(seg, take, key, endpoint, reply, error)
        if reply is not None:  # failures are retried on the next run
            down.clear()
            write_text(cache_dir / f"{key}.json", json.dumps(rec))
        logs.content("[%s] %s: %s", endpoint.model, seg.id, json.dumps(rec.get("desc")))
        with lock:
            stats["done"] += 1
            with described.open("a", encoding="utf-8") as f:
                f.write(f"{seg.id}\n")
            if reply is None:
                stats["failed"] += 1
                stats["errors"][error] = stats["errors"].get(error, 0) + 1
            else:
                stats["seconds"] += reply.seconds
                stats["retried"] += reply.attempts > 1
                if reply.gen_tps:
                    stats["gen_tps"].append(reply.gen_tps)
            n = stats["done"]
            logs.progress("describe", n, len(todo))
            if n % 10 == 0 or n == len(todo):
                elapsed = time.monotonic() - t0
                eta = elapsed / n * (len(todo) - n)
                logs.info("  %d/%d described (%d failed, %d retried), %.1f s/shot wall, ETA %.0f min",
                          n, len(todo), stats["failed"], stats["retried"], elapsed / n, eta / 60)
        return rec

    try:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for fut in as_completed([pool.submit(work, s, k) for s, k in todo]):
                rec = fut.result()
                records[rec["id"]] = rec
    finally:
        out = [records[s.id] for s in segs if s.id in records]
        with writing(run_dir / out_name) as f:
            for rec in out:
                f.write(json.dumps(rec) + "\n")

    ok = sum(r["desc"] is not None for r in out)
    sent = stats["done"] - stats["failed"]
    logs.info("catalog: %d described, %d failed, %d retried; %.1f s/shot model time; %s gen tok/s",
              ok, stats["failed"], stats["retried"], stats["seconds"] / sent if sent else 0.0,
              f"{sum(stats['gen_tps']) / len(stats['gen_tps']):.1f}" if stats["gen_tps"] else "n/a")
    for err, n in stats["errors"].items():
        logs.info("  error %r x%d", err, n)
    if ok:
        descs = [r["desc"] for r in out if r["desc"]]
        focus = {k: sum(d["focus"] == k for d in descs) for k in ("people", "place", "transition")}
        logs.info("  focus: people %d, place %d, transition %d; unusable %d; fit>=4 %d",
                  focus["people"], focus["place"], focus["transition"],
                  sum(not d["usable"] for d in descs), sum(d["brief_fit"] >= 4 for d in descs))
    return out


def load_catalog(run_dir: Path, usable_only: bool = True, name: str = "catalog.jsonl") -> list[dict]:
    recs = [json.loads(l) for l in read_text(run_dir / name).splitlines() if l.strip()]
    if usable_only:
        recs = [r for r in recs if r.get("desc") and r["desc"]["usable"]]
    return recs


@logs.quiet_main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    logs.add_common_args(p)
    p.add_argument("--endpoint", help="endpoint name from local.toml (default: default_endpoint)")
    p.add_argument("--workers", type=int, default=1, help="parallel requests (match llama-server --parallel)")
    p.add_argument("--frames", type=int, default=6, help="frames per shot (default 6)")
    p.add_argument("--limit", type=int, help="describe only the first N segments (for a trial run)")
    p.add_argument("--sample", type=int, help="describe N segments spread evenly across the trip (for trials)")
    p.add_argument("--brief", help="brief text file (default: brief_file in local.toml)")
    p.add_argument("--people", help="people notes file (default: people_file in local.toml)")
    p.add_argument("--out", help="catalog file name in the run folder (default catalog.jsonl; "
                                 "use e.g. catalog-qwen3vl.jsonl to compare models)")
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    logs.setup(cfg.run_dir, a.local_debug, a.verbose)
    ctx = load_context(cfg, read_text(Path(a.brief)) if a.brief else None,
                       read_text(Path(a.people)) if a.people else None)
    out = run_describe(cfg, ctx, a.endpoint, workers=a.workers, n_frames=a.frames, limit=a.limit,
                       out_name=a.out or "catalog.jsonl", sample=a.sample)
    return 0 if all(r["desc"] is not None for r in out) else 1


if __name__ == "__main__":
    raise SystemExit(main())
