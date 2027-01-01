"""SimpleCut engine.

    uv run python -m engine serve [--port 8765]           the local API for the Mac app
    uv run python -m engine analyze NAME PATH... [--kind trip] [--when now|tonight]
                                                        make or reuse an event, analyse it, wait
    uv run python -m engine film TITLE --events NAME... [--brief FILE] [--minutes 7 10] --music FILE
                                                        make or reuse a project, then story (default
                                                        answers), plan and render, and wait
    uv run python -m engine events                        list events and their analysis state
    uv run python -m engine jobs                          list jobs

Common options: --library DIR (default: library_dir in local.toml, or
~/Library/Application Support/SimpleCut, on Windows %%LOCALAPPDATA%%\\SimpleCut,
on Linux ~/.local/share/SimpleCut), --config, --local-debug.
Console output is aggregates only: counts, stages, timings.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import time
from pathlib import Path

from spike.files import read_text
from spike import logs
from spike.config import load_config
from spike.system import alive, children_end_with_me, replace_file

from engine.jobs import Runner
from engine.library import Library, default_library, LibraryError


def open_library(a) -> Library:
    cfg = load_config(a.config)
    if a.cmd == "serve" and a.endpoint not in [e.name for e in cfg.endpoints]:
        a.endpoint = None  # a machine the app remembers from an older setup must not keep SimpleCut from opening
    if a.endpoint:
        cfg.endpoint(a.endpoint)  # fails early on an unknown name
        cfg.default_endpoint = a.endpoint
    lib = Library(Path(a.library) if a.library else default_library(cfg), cfg, first_machine=a.endpoint)
    if a.endpoint and a.cmd != "serve":  # a command-line run uses the machine it names; the app follows Settings
        lib.pinned_machine = a.endpoint if any(m["id"] == a.endpoint for m in lib.settings.machines()) else None
    return lib


def write_engine_file(lib: Library, port: int, token: str) -> Path:
    """Where the app finds the engine: port and token, readable by this user only."""
    path = lib.root / "engine.json"
    tmp = path.with_name(".engine.json.tmp")  # the app looks for it while it's written
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"port": port, "token": token, "pid": os.getpid()}, f)
    os.chmod(tmp, 0o600)
    replace_file(tmp, path)
    return path


def exit_with(pid: int) -> None:
    """Stop the engine when the app that started it goes away, even if the app crashed or was killed."""
    import signal
    import threading

    def watch():
        while True:
            time.sleep(2)
            if not alive(pid):
                logs.info("the app (pid %d) is gone; stopping", pid)
                os.kill(os.getpid(), signal.SIGTERM)
                return

    threading.Thread(target=watch, name="exit-with-app", daemon=True).start()


def cmd_serve(a) -> int:
    import uvicorn
    children_end_with_me()
    if a.exit_with:
        exit_with(a.exit_with)

    from engine.api import create_app
    lib = open_library(a)
    runner = Runner(lib, local_debug=a.local_debug)
    token = secrets.token_urlsafe(32)
    write_engine_file(lib, a.port, token)
    runner.start()
    logs.info("engine on 127.0.0.1:%d, library has %d events", a.port, len(lib.events()))
    try:
        uvicorn.run(create_app(lib, runner, token), host="127.0.0.1", port=a.port, log_level="warning",
                    timeout_graceful_shutdown=2)  # an open job stream must not block shutdown
    finally:
        runner.stop()
    return 0


def cmd_analyze(a) -> int:
    lib = open_library(a)
    runner = Runner(lib, local_debug=a.local_debug)
    event = next((e for e in lib.events() if e["name"] == a.name), None) or lib.create_event(a.name, a.kind)
    lib.add_sources(event["id"], [str(Path(p).expanduser().resolve()) for p in a.paths])
    scan = lib.scan(event["id"])
    logs.info("event %s: %d sources, %d video files, %.1f GB", event["id"], len(lib.sources(event["id"])),
              scan["files"], scan["bytes"] / 1e9)
    active = [j for j in runner.jobs(active_only=True) if j["target"] == event["id"]]
    job = active[0] if active else runner.analyze(event["id"], a.when)
    if job["state"] == "paused":
        runner.resume(job["id"])
    while True:
        job = runner.job(job["id"])
        if job["state"] not in ("queued",):
            break
        wait = job["not_before"] - time.time()
        if wait <= 0:
            runner.run(job)
            continue
        logs.info("job %d waits until %s", job["id"], time.strftime("%H:%M", time.localtime(job["not_before"])))
        time.sleep(min(wait, 60))
    job = runner.job(job["id"])
    for st in job["stages"]:
        took = (st["finished"] - st["started"]) if st["finished"] and st["started"] else 0
        logs.info("  %-8s %-8s %5.0fs  %s", st["name"], st["state"], took, json.dumps(st["summary"]))
    logs.info("job %d %s%s", job["id"], job["state"], f": {job['error'].split(':')[0]}" if job["error"] else "")
    logs.info("summary: %s", json.dumps(lib.summary(event["id"])))
    return 0 if job["state"] == "done" else 1


def run_job(runner: Runner, job: dict) -> dict:
    runner.run_until_idle()
    job = runner.job(job["id"])
    for st in job["stages"]:
        took = (st["finished"] - st["started"]) if st["finished"] and st["started"] else 0
        logs.info("  %-8s %-8s %5.0fs  %s", st["name"], st["state"], took, json.dumps(st["summary"]))
    if job["state"] != "done":
        logs.warn("%s job %d %s%s", job["kind"], job["id"], job["state"],
                  f": {(job['error'] or '').split(':')[0]}" if job["error"] else "")
    return job


def cmd_film(a) -> int:
    lib = open_library(a)
    runner = Runner(lib, local_debug=a.local_debug)
    by_name = {e["name"]: e for e in lib.events()}
    missing = [n for n in a.events if n not in by_name]
    if missing:
        logs.warn("%d event name(s) not in the library", len(missing))
        return 2
    events = [by_name[n]["id"] for n in a.events]
    brief = read_text(Path(a.brief)) if a.brief else ""
    lo, hi = a.minutes
    project = next((p for p in lib.projects() if p["title"] == a.title), None)
    if project is None:
        project = lib.create_project(a.title, events, brief, lo, hi)
    else:
        project = lib.update_project(project["id"], events=events, brief=brief or None, min_minutes=lo, max_minutes=hi)
    logs.info("project %s: %d events", project["id"], len(events))
    for kind, options in (("story", None), ("plan", None),
                          ("render", {"music": str(Path(a.music).resolve()), "music_level": a.music_level})):
        if kind == "story" and project["has_story"] and not a.new_story:
            logs.info("story: kept (use --new-story to propose again)")
            continue
        if run_job(runner, runner.project_job(kind, project["id"], options))["state"] != "done":
            return 1
        project = lib.project(project["id"])
    logs.info("film: %s", lib.project_dir(project["id"]) / "render" / "plan.mp4")
    return 0


def find_project(lib, title: str) -> dict | None:
    project = next((p for p in lib.projects() if p["title"] == title), None)
    if project is None:
        logs.warn("no project with that title")
    return project


def cut_line(plan: dict) -> str:
    meta = plan["meta"]
    return (f"{sum(len(c['slots']) for c in plan['chapters'])} clips, {meta['runtime_s'] / 60:.1f} min, "
            f"places {meta['places_share']:.0%}, {len(meta['problems'])} problems")


def cmd_edit(a) -> int:
    lib = open_library(a)
    project = find_project(lib, a.title)
    if project is None:
        return 2
    try:
        plan = lib.edit_plan(project["id"], json.loads(a.op))
    except LibraryError as e:
        logs.warn("edit refused: %s", e)
        return 1
    logs.info("cut: %s; %d undo steps", cut_line(plan), lib.project(project["id"])["undo_steps"])
    return 0


def cmd_change(a) -> int:
    lib = open_library(a)
    project = find_project(lib, a.title)
    if project is None:
        return 2
    runner = Runner(lib, local_debug=a.local_debug)
    job = run_job(runner, runner.project_job("change", project["id"], {"instruction": a.instruction}))
    if job["state"] != "done":
        return 1
    logs.info("cut: %s (the reply is in change.json)", cut_line(lib.plan(project["id"])))
    return 0


def cmd_markers(a) -> int:
    """Marked moments: import a must-have list onto an event, or a project's recall against its markers.
    Counts only: notes and labels are never printed."""
    lib = open_library(a)
    if a.action == "import":
        event = next((e for e in lib.events() if a.event in (e["id"], e["name"])), None)
        if event is None:
            logs.info("no event %s", a.event)
            return 1
        r = lib.markers.import_toml(event["id"], Path(a.file))
        print(f"markers: {r['added']} added, {r['already']} already there, {r['unknown_files']} with files not in "
              f"the event (of {r['listed']} listed); {len(lib.markers.list(event['id']))} on the event")
        return 0
    project = find_project(lib, a.project)
    if project is None:
        return 1
    states = lib.project_markers(project["id"])
    counts = {k: sum(m["state"] == k for m in states) for k in ("in_cut", "missing", "skipped", "not_found", "no_cut")}
    found = [m for m in states if m["state"] != "not_found"]
    print(f"markers: {len(states)}; in the cut {counts['in_cut']}, missing {counts['missing']}, "
          f"skipped {counts['skipped']}, recording not found {counts['not_found']}, no cut yet {counts['no_cut']}"
          + (f"; recall {counts['in_cut'] / len(found):.0%}" if found and not counts["no_cut"] else ""))
    return 0


def cmd_events(a) -> int:
    lib = open_library(a)
    for e in lib.events():
        print(f"{e['id']}  {e['analysis']:<13} {e['kind']:<9} sources {e['sources']}")
    return 0


def cmd_jobs(a) -> int:
    lib = open_library(a)
    for j in Runner(lib).jobs():
        stages = " ".join(f"{s['name']}:{s['state']}" for s in j["stages"])
        print(f"{j['id']:>4}  {j['kind']} {j['target']}  {j['state']:<9} {stages}")
    return 0


@logs.quiet_main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="engine", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    logs.add_common_args(p)
    p.add_argument("--library", help="library folder")
    p.add_argument("--endpoint", help="model endpoint name from local.toml (default: default_endpoint)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--exit-with", type=int, metavar="PID", help="stop when this process (the app) exits")
    s = sub.add_parser("analyze")
    s.add_argument("name")
    s.add_argument("paths", nargs="+")
    s.add_argument("--kind", default="trip", choices=["trip", "party", "everyday", "other"])
    s.add_argument("--when", default="now", help="now, tonight, or an ISO time")
    s = sub.add_parser("film")
    s.add_argument("title")
    s.add_argument("--events", nargs="+", required=True, help="event names, in order")
    s.add_argument("--brief", help="brief text file")
    s.add_argument("--minutes", nargs=2, type=float, default=(0, 0), metavar=("MIN", "MAX"))
    s.add_argument("--music", required=True, help="music track")
    s.add_argument("--music-level", type=float, default=0.3)
    s.add_argument("--new-story", action="store_true", help="propose the story again even if one exists")
    s = sub.add_parser("edit", help="one edit to a project's cut, as JSON (see engine/edit.py)")
    s.add_argument("title")
    s.add_argument("op", help='e.g. \'{"op": "length", "chapter": 2, "seconds": -10}\' or \'{"op": "undo"}\'')
    s = sub.add_parser("change", help="ask the model to change a project's cut, in plain words")
    s.add_argument("title")
    s.add_argument("instruction")
    s = sub.add_parser("markers", help="marked moments: import a must-have list, or recall of a project's cut")
    s.add_argument("action", choices=["import", "recall"])
    s.add_argument("--event", help="event id or name (import)")
    s.add_argument("--project", help="project title (recall)")
    s.add_argument("file", nargs="?", help="must-have list, TOML (import)")
    sub.add_parser("events")
    sub.add_parser("jobs")
    a = p.parse_args(argv)
    logs.setup(None, False, a.verbose)
    return {"serve": cmd_serve, "analyze": cmd_analyze, "film": cmd_film, "events": cmd_events,
            "jobs": cmd_jobs, "edit": cmd_edit, "change": cmd_change, "markers": cmd_markers}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
