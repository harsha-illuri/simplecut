"""Side-by-side review page for comparing models. It holds frames, so keep it to yourself.

    uv run python -m spike.compare [--config local.toml] [catalog-a.jsonl catalog-b.jsonl ...]

Builds <run>/compare.html: for every shot described by any of the given
catalogs (default: all catalog-*.jsonl in the run folder), a row with three
frames from the proxy and each model's description next to it. Frames are
embedded, so the page is one local file. Console output: counts and the path.
Open it in a browser; it never leaves this Mac.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
from pathlib import Path

from spike.files import read_text
from spike import ff, logs
from spike.config import load_config
from spike.ingest import load_takes

CSS = """
body{font:14px -apple-system,system-ui,sans-serif;margin:24px;color:#222}
h1{font-size:20px} table{border-collapse:collapse;width:100%}
td,th{border-top:1px solid #ddd;padding:10px;vertical-align:top;text-align:left}
th{position:sticky;top:0;background:#fafafa}
.frames img{height:110px;margin:0 4px 4px 0;border-radius:4px}
.meta{color:#666;font-size:12px}.bad{color:#b00}.fit{font-weight:600}
.pick{margin-top:6px;font-size:12px}
"""


def _img(proxy: Path, t: float) -> str:
    try:
        b = ff.frame_jpeg(proxy, t, max_side=360, quality=5)
    except ff.FFmpegError:
        return ""
    return f'<img src="data:image/jpeg;base64,{base64.b64encode(b).decode()}">'


def _desc_cell(d: dict | None, err: str | None, shot_id: str, model: str) -> str:
    if d is None:
        return f'<td class="bad">failed: {html.escape(err or "?")}</td>'
    e = html.escape
    people = "; ".join(f"{e(p['who'])}: {e(p['doing'])}" for p in d["people"]) or "nobody"
    usable = "usable" if d["usable"] else f'<span class="bad">unusable ({e(str(d["quality_issue"]))})</span>'
    span = d["best_span"]
    return (f"<td><div>{e(d['summary'])}</div>"
            f"<div class=meta>people: {people}</div>"
            f"<div class=meta>{e(d['setting'])}{' · ' + e(d['place']) if d['place'] else ''} · "
            f"{e(d['focus'])}/{e(d['moment_type'])} · {e(d['emotion'])} · best {span['start']:.1f}-{span['end']:.1f}s</div>"
            f"<div class=meta><span class=fit>fit {d['brief_fit']}</span> — {e(d['fit_reason'])} · {usable}</div>"
            f"<div class=pick><label><input type=radio name='{e(shot_id)}' value='{e(model)}'> best for this shot</label>"
            f"</div></td>")


def build(run_dir: Path, catalogs: list[Path]) -> tuple[Path, int, list[str]]:
    takes = {t.id: t for t in load_takes(run_dir)}
    models: list[str] = []
    by_shot: dict[str, dict] = {}
    rows: dict[str, dict[str, dict]] = {}
    for cat in catalogs:
        recs = [json.loads(l) for l in read_text(cat).splitlines() if l.strip()]
        if not recs:
            continue
        model = recs[0]["model"]
        models.append(model)
        for r in recs:
            by_shot.setdefault(r["id"], r)
            rows.setdefault(r["id"], {})[model] = r
    shot_ids = sorted(rows)
    out = []
    for sid in shot_ids:
        r = by_shot[sid]
        proxy = run_dir / takes[r["take"]].proxy
        d = r["duration"]
        frames = "".join(_img(proxy, r["start"] + d * q) for q in (0.15, 0.5, 0.85))
        cells = "".join(_desc_cell(rows[sid].get(m, {}).get("desc"), rows[sid].get(m, {}).get("error"), sid, m)
                        if m in rows[sid] else "<td class=meta>not described</td>" for m in models)
        out.append(f"<tr><td class=frames><div><b>{html.escape(sid)}</b> "
                   f"<span class=meta>{d:.1f}s · {html.escape(r['camera'])}</span></div>{frames}</td>{cells}</tr>")
    head = "".join(f"<th>{html.escape(m)}</th>" for m in models)
    script = """<script>
function tally(){const c={};document.querySelectorAll('input[type=radio]:checked').forEach(i=>{c[i.value]=(c[i.value]||0)+1});
document.getElementById('tally').textContent=Object.entries(c).map(([k,v])=>k+': '+v).join(' · ')||'none yet';}
document.addEventListener('change',tally);</script>"""
    page = (f"<!doctype html><html><head><meta charset=utf-8><title>Descriptions compared</title><style>{CSS}</style>"
            f"</head><body><h1>Descriptions compared: {len(shot_ids)} shots, {len(models)} models</h1>"
            f"<p class=meta>Pick the best description per shot; picks so far: <span id=tally>none yet</span>. "
            f"This page stays on this Mac.</p>"
            f"<table><tr><th>shot</th>{head}</tr>{''.join(out)}</table>{script}</body></html>")
    path = run_dir / "compare.html"
    path.write_text(page, encoding="utf-8")
    return path, len(shot_ids), models


@logs.quiet_main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    logs.add_common_args(p)
    p.add_argument("catalogs", nargs="*", help="catalog files in the run folder (default: catalog-*.jsonl)")
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    logs.setup(cfg.run_dir, a.local_debug, a.verbose)
    run_dir = cfg.run_dir
    cats = [run_dir / c for c in a.catalogs] if a.catalogs else sorted(run_dir.glob("catalog-*.jsonl"))
    path, n, models = build(run_dir, cats)
    logs.info("compare page: %d shots x %d models (%s)", n, len(models), ", ".join(models))
    print(path.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
