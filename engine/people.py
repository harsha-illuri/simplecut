"""People: named once, recognised in every event.

The faces stage (spike/faces.py) leaves each event a clusters.json of likely-same-person face groups. Naming a
cluster links it to a person in the library; every other cluster, in any event, whose centroid is close to one of
that person's linked clusters is recognised as them. A link remembers the cluster's face ids, so if the event is
analysed again and its clusters are renumbered, the link follows the faces.

Names and faces stay in the library; nothing here is logged.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

import numpy as np

from spike.files import read_text
from spike.faces import decode

RECOGNISE = 0.60  # a cluster this close to a person's faces is them, without asking (same-person splits measured 0.61-0.65)
SUGGEST = 0.50  # this close: "probably ..." when naming (different people: 0.19-0.47)
# Settings > People > Matching moves both (engine/settings.py MATCHING); these are "Balanced".
APART_DAYS = 365  # "ask before naming faces from a year or more apart": recognition becomes a suggestion

SCHEMA = """
create table if not exists people (
    id text primary key, name text not null, starred integer not null default 0, created real not null);
create table if not exists person_clusters (
    event_id text not null references events(id) on delete cascade,
    cluster_id text not null,
    person_id text references people(id) on delete cascade,
    ignored integer not null default 0,
    faces text not null,
    primary key (event_id, cluster_id));
"""


class PeopleError(ValueError):
    pass


class People:
    def __init__(self, lib):
        self.lib = lib
        lib.db.executescript(SCHEMA)

    # --- reading ----------------------------------------------------------------

    def _clusters(self, event_id: str) -> list[dict]:
        f = self.lib.event_dir(event_id) / "clusters.json"
        return json.loads(read_text(f)) if f.exists() else []

    def _links(self, event_id: str, clusters: list[dict]) -> dict[str, dict]:
        """Current cluster id -> its link row, matching stored links to clusters by shared faces."""
        rows = self.lib.q("select * from person_clusters where event_id = ?", (event_id,))
        out = {}
        for c in clusters:
            mine = set(c["faces"])
            best, overlap = None, 0.0
            for r in rows:
                theirs = set(json.loads(r["faces"]))
                share = len(mine & theirs) / min(len(mine), len(theirs))  # so a cluster that grew keeps its name
                if share > overlap:
                    best, overlap = r, share
            if best is not None and overlap > 0.5:
                out[c["id"]] = best
        return out

    def _references(self) -> dict[str, list[tuple[np.ndarray, str]]]:
        """Person id -> (centroid, event id) of every cluster named as them, across events."""
        refs: dict[str, list[tuple[np.ndarray, str]]] = {}
        for e in self.lib.q("select distinct event_id from person_clusters where person_id is not null"):
            clusters = self._clusters(e["event_id"])
            for cid, link in self._links(e["event_id"], clusters).items():
                if link["person_id"]:
                    c = next(c for c in clusters if c["id"] == cid)
                    refs.setdefault(link["person_id"], []).append((decode(c["centroid"]), e["event_id"]))
        return refs

    def _event_day(self, event_id: str) -> int | None:
        """The event's first recording day (as an ordinal), from its media list."""
        from datetime import date
        f = self.lib.event_dir(event_id) / "media.jsonl"
        if not f.exists():
            return None
        days = [json.loads(line).get("created", "")[:10] for line in read_text(f).splitlines() if line.strip()]
        days = sorted(d for d in days if d)
        try:
            return date.fromisoformat(days[0]).toordinal() if days else None
        except ValueError:
            return None

    def _apart(self, event_id: str, other: str) -> bool:
        a, b = self._event_day(event_id), self._event_day(other)
        return a is not None and b is not None and abs(a - b) >= APART_DAYS

    def forget_all(self) -> dict:
        """Settings > Privacy > Forget all faces: names, links, face pictures and fingerprints."""
        import shutil
        people = len(self.lib.q("select id from people"))
        pictures = 0
        self.lib.x("delete from person_clusters")
        self.lib.x("delete from people")
        for e in self.lib.q("select id from events"):
            d = self.lib.event_dir(e["id"])
            if (d / "faces").exists():
                pictures += sum(1 for _ in (d / "faces").glob("*.jpg"))
                shutil.rmtree(d / "faces", ignore_errors=True)
            for name in ("faces.jsonl", "faces-done.json", "clusters.json"):
                (d / name).unlink(missing_ok=True)
        return {"people": people, "pictures": pictures}

    def counts(self) -> dict:
        pictures = sum(sum(1 for _ in (self.lib.event_dir(e["id"]) / "faces").glob("*.jpg"))
                       for e in self.lib.q("select id from events"))
        return {"people": len(self.lib.q("select id from people")), "pictures": pictures}

    def event_clusters(self, event_id: str, refs: dict | None = None) -> list[dict]:
        """The event's face clusters, each with who it is: named (linked), recognised (close to a named
        person's faces), a suggestion, or nobody yet; and whether it's ignored or looks like a passer-by."""
        self.lib.event(event_id)
        clusters = self._clusters(event_id)
        links = self._links(event_id, clusters)
        refs = self._references() if refs is None else refs
        names = {p["id"]: p["name"] for p in self.lib.q("select id, name from people")}
        recognise, suggest = self.lib.settings.thresholds()
        ask_apart = self.lib.settings.get("faces", "ask_children")
        out = []
        for c in clusters:
            link = links.get(c["id"])
            best, sim, from_event = None, 0.0, None
            cen = decode(c["centroid"])
            for pid, vs in refs.items():
                for v, ev in vs:
                    s = float(v @ cen)
                    if s > sim:
                        best, sim, from_event = pid, s, ev
            person, how = None, None
            if link and link["person_id"]:
                person, how = link["person_id"], "named"
            elif best and sim >= recognise and link is None:  # an ignored or un-named cluster stays as it is
                if not (ask_apart and from_event != event_id and self._apart(event_id, from_event)):
                    person, how = best, "recognised"
            out.append({"id": c["id"], "faces": c["faces"][:6], "face_count": len(c["faces"]),
                        "segments": c["segments"], "minor": c["minor"],
                        "ignored": bool(link and link["ignored"]),
                        "person": {"id": person, "name": names[person]} if person in names else None, "how": how,
                        "suggestion": {"id": best, "name": names[best], "similarity": round(sim, 2)}
                        if best in names and suggest <= sim and how is None else None})
        return out

    def segment_people(self, event_id: str, refs: dict | None = None) -> dict[str, list[str]]:
        """Segment id -> names of the people in it, starred first."""
        starred = {p["id"] for p in self.lib.q("select id from people where starred = 1")}
        out: dict[str, list[tuple]] = {}
        for c in self.event_clusters(event_id, refs):
            if c["person"] and not c["ignored"]:
                for s in c["segments"]:
                    out.setdefault(s, []).append((c["person"]["id"] not in starred, c["person"]["name"]))
        return {s: list(dict.fromkeys(n for _, n in sorted(v))) for s, v in out.items()}

    def people(self) -> list[dict]:
        """Everyone named, with the events and segments they're in and a face for their card."""
        rows = self.lib.q("select * from people order by starred desc, created")
        refs = self._references()
        stats = {p["id"]: {"events": set(), "segments": 0, "face": None} for p in rows}
        for e in self.lib.q("select id from events order by created"):
            for c in self.event_clusters(e["id"], refs):
                p = c["person"]
                if p and not c["ignored"] and p["id"] in stats:
                    st = stats[p["id"]]
                    st["events"].add(e["id"])
                    st["segments"] += len(c["segments"])
                    if st["face"] is None and c["faces"]:
                        st["face"] = self.face_path(e["id"], c["faces"][0])
        return [{**p, "starred": bool(p["starred"]), "events": sorted(stats[p["id"]]["events"]),
                 "segments": stats[p["id"]]["segments"], "face": stats[p["id"]]["face"]} for p in rows]

    def face_path(self, event_id: str, face_id: str) -> str:
        return str(self.lib.event_dir(event_id) / "faces" / f"{face_id}.jpg")

    def new_people(self, event_id: str) -> int:
        """Clusters worth naming that nobody has named or ignored yet."""
        return sum(1 for c in self.event_clusters(event_id) if not c["person"] and not c["ignored"] and not c["minor"])

    # --- changing -------------------------------------------------------------------

    def _cluster(self, event_id: str, cluster_id: str) -> dict:
        self.lib.event(event_id)
        c = next((c for c in self._clusters(event_id) if c["id"] == cluster_id), None)
        if c is None:
            raise KeyError(cluster_id)
        return c

    def _link(self, event_id: str, c: dict, person_id: str | None, ignored: bool) -> None:
        stale = self._links(event_id, [c]).get(c["id"])
        if stale:
            self.lib.x("delete from person_clusters where event_id = ? and cluster_id = ?", (event_id, stale["cluster_id"]))
        self.lib.x("insert or replace into person_clusters (event_id, cluster_id, person_id, ignored, faces) "
                   "values (?, ?, ?, ?, ?)", (event_id, c["id"], person_id, int(ignored), json.dumps(c["faces"])))

    def name(self, event_id: str, cluster_id: str, *, name: str | None = None, person_id: str | None = None) -> dict:
        """This cluster is a person: an existing one (by id, or by the same name) or a new one."""
        c = self._cluster(event_id, cluster_id)
        if person_id is None:
            name = (name or "").strip()
            if not name:
                raise PeopleError("say who it is")
            same = self.lib.q("select id from people where lower(name) = lower(?)", (name,))
            person_id = same[0]["id"] if same else self.create(name)["id"]
        elif not self.lib.q("select id from people where id = ?", (person_id,)):
            raise KeyError(person_id)
        self._link(event_id, c, person_id, False)
        return self.person(person_id)

    def ignore(self, event_id: str, cluster_id: str, ignored: bool = True) -> None:
        c = self._cluster(event_id, cluster_id)
        if ignored:
            self._link(event_id, c, None, True)
        else:
            self.lib.x("delete from person_clusters where event_id = ? and cluster_id = ? and person_id is null",
                       (event_id, cluster_id))

    def unname(self, event_id: str, cluster_id: str) -> None:
        """Not them after all: the cluster goes back to unnamed (and isn't recognised as them again)."""
        c = self._cluster(event_id, cluster_id)
        self._link(event_id, c, None, False)

    def create(self, name: str) -> dict:
        pid = uuid.uuid4().hex[:12]
        self.lib.x("insert into people (id, name, created) values (?, ?, ?)", (pid, name.strip(), time.time()))
        return self.person(pid)

    def person(self, person_id: str) -> dict:
        rows = self.lib.q("select * from people where id = ?", (person_id,))
        if not rows:
            raise KeyError(person_id)
        return {**rows[0], "starred": bool(rows[0]["starred"])}

    def update(self, person_id: str, *, name: str | None = None, starred: bool | None = None) -> dict:
        self.person(person_id)
        if name is not None:
            if not name.strip():
                raise PeopleError("a person needs a name")
            self.lib.x("update people set name = ? where id = ?", (name.strip(), person_id))
        if starred is not None:
            self.lib.x("update people set starred = ? where id = ?", (int(starred), person_id))
        return self.person(person_id)

    def merge(self, person_id: str, into: str) -> dict:
        """Two entries are the same person: keep `into`."""
        self.person(person_id)
        self.person(into)
        self.lib.x("update person_clusters set person_id = ? where person_id = ?", (into, person_id))
        self.lib.x("delete from people where id = ?", (person_id,))
        return self.person(into)

    def delete(self, person_id: str) -> None:
        self.person(person_id)
        self.lib.x("delete from people where id = ?", (person_id,))

