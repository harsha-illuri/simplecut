"""How much longer an analysis takes, from how fast this computer has been.

While a stage counts its work, what's left of it follows from its speed so far. For the stages after it there's only
memory: pace.json in the library keeps how long each one took per minute of footage, and how long each AI takes per shot.
The AI watching the footage is nearly all of the work, so before it has run once on a computer there's no honest answer, and
the answer is None. Counts and seconds only.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from spike.files import read_text, write_text

SHOT_S = 8.0  # about how much footage becomes one shot to describe, before the shots are found
ENOUGH = 3  # things done since counting began, before a speed means anything
# seconds per minute of footage until this computer's own are known: little work next to the AI's
USUAL = {"shots": 3.0, "audio": 5.0, "faces": 2.0}


def _rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in read_text(path).splitlines() if x.strip()] if path.exists() else []


class Pace:
    def __init__(self, root: Path, run_dir: Path, model: str):
        self.file, self.run_dir, self.ai = root / "pace.json", run_dir, f"describe:{model}"
        self.known: dict[str, float] = json.loads(read_text(self.file)) if self.file.exists() else {}
        self._size: dict[str, tuple[float, int | None]] = {}  # stage -> the footage's size as that stage finds it

    def size(self, stage: str) -> tuple[float, int | None]:
        """Minutes of footage, and the shots to describe once they're found. 0 minutes before the videos were looked at."""
        if stage not in self._size:
            minutes = sum(m.get("duration", 0) for m in _rows(self.run_dir / "media.jsonl")) / 60
            shots = None if stage in ("ingest", "shots") else sum(not s.get("junk") for s in _rows(self.run_dir / "shots.jsonl"))
            if not minutes:
                return 0.0, shots
            self._size[stage] = (minutes, shots)
        return self._size[stage]

    def left(self, stages: list[dict], now: float | None = None) -> float | None:
        """Seconds until the last stage is done, or None when nobody can know yet."""
        now, total = time.time() if now is None else now, 0.0
        running = next((s for s in stages if s["state"] == "running"), None)
        if running is None:
            return None
        minutes, shots = self.size(running["name"])
        if not minutes:
            return None
        if running.get("step") == "probe":  # looking at the files is quick, and counted apart from making their previews
            stages = [{**s, "done": None, "total": None} if s is running else s for s in stages]
            running = next(s for s in stages if s["state"] == "running")
        for s in stages:
            if s["state"] not in ("running", "pending"):
                continue
            done = (s.get("done") or 0) - (s.get("from") or 0)
            if s is running and s.get("total") and s["done"] >= s["total"]:
                continue
            if s is running and s.get("total") and s.get("since") is not None and done >= ENOUGH:
                total += (now - s["since"]) / done * (s["total"] - s["done"])
                continue
            share = 1 - (s.get("done") or 0) / s["total"] if s is running and s.get("total") else 1.0
            if s["name"] == "describe":
                each = self.known.get(self.ai)
                if each is None:
                    return None
                count = s["total"] if s is running and s.get("total") else shots if shots is not None else minutes * 60 / SHOT_S
                total += each * count * share
            elif (each := self.known.get(s["name"], USUAL.get(s["name"]))) is not None:
                total += each * minutes * share
            else:
                return None
        return total

    def learn(self, stage: dict) -> None:
        """Remember how fast a finished stage was, when it did enough to tell."""
        done = (stage.get("done") or 0) - (stage.get("from") or 0)
        if stage.get("since") is None or done < ENOUGH:
            return
        each = ((stage.get("last") or time.time()) - stage["since"]) / done
        key = stage["name"]
        if key == "describe":
            key = self.ai
        else:  # counted in recordings; a minute of footage is a fairer measure
            minutes = self.size(key)[0]
            if not minutes or not stage.get("total"):
                return
            each = each * stage["total"] / minutes
        old = self.known.get(key)
        self.known[key] = round(each if old is None else (old + each) / 2, 3)
        write_text(self.file, json.dumps(self.known, indent=1))
