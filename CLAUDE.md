# SimpleCut

A desktop app that turns a folder of videos and a few words into a finished film, with AI on the person's own computer.
Read `docs/architecture.md` first, then `CONTRIBUTING.md` for the tests and `DESIGN.md` before touching the interface.

## This repository is public

- Never commit footage, or frames, faces, names, places or descriptions from anyone's real footage. The same goes for
  home network addresses, email addresses, keys and `local.toml`.
- Examples, tests and pictures use invented people and synthetic or public domain media.
- Commit with a GitHub no-reply address.

## Someone's footage is private

- Don't open, list, view or upload real videos, audio, frames, thumbnails or exports, and don't take screenshots of the app
  while it shows them. Develop against the synthetic clips from `tests/fixtures/make_fixtures.py`.
- Tests and development runs use a throwaway library, never a real one: set `SIMPLECUT_LIBRARY` and
  `SIMPLECUT_USER_DATA` before `pnpm dev`.
- Models run only where the person points them. No provider and no key in the code. An address outside the home network
  needs their confirmation (`remote = true`).
- Logs show counts, times and error types. Descriptions, speech and names go only to the detailed log, when it's on.

## Working here

- Prefer proven open source tools to writing our own.
- Changes come with tests. `uv run pytest -q` for the engine, `pnpm test` in `desktop/` for the app.
- Words in the app are plain and short, for people who have never edited a video.
- It runs on Mac, Windows and Linux. Keep paths, process handling and video encoding free of Mac assumptions where you can.
