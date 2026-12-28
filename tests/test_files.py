"""Files the app reads while the engine writes them must never be seen half-written."""

import re
from pathlib import Path

REPO = Path(__file__).parent.parent
OWN = {"files.py", "compare.py"}  # the safe writer itself, and a report page made by hand


def test_nothing_writes_a_shared_file_in_place():
    found = []
    for path in [*(REPO / "engine").rglob("*.py"), *(REPO / "spike").rglob("*.py")]:
        if path.name in OWN:
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            m = re.search(r"(\S+)\.(write_text|write_bytes)\(", line)
            # `tmp` is renamed into place afterwards; `listing` is for one ffmpeg command, inside the export's own folder
            if m and m[1] not in ("tmp", "listing"):
                found.append(f"{path.relative_to(REPO)}:{n}")
    assert not found, "use spike.files.write_text: " + ", ".join(found)
