# Contributing

Bug reports and small pull requests are welcome. For anything big, open an issue first.

## Privacy rules

- Never put real footage, or frames, faces, names or descriptions from it, in an issue, a test, a commit or a screenshot.
  The tests make their own videos.
- Nothing may leave the computer unless the person chose it. A new connection needs a line in Settings › Privacy.
- Logs never contain descriptions, speech, names or file names unless someone turns on the detailed log.
- No provider and no API key in the code.

## Tests

```sh
uv run pytest -q                       # the engine, about 4 minutes
uv run pytest -q -m "not slow"         # without making videos
cd desktop && pnpm test                # the app, about 9 minutes, without opening windows
```

On Windows the same commands work in PowerShell and in Git Bash. ffmpeg has to be on your `PATH`: `winget install Gyan.FFmpeg`, or
`uv run --no-project --python 3.12 desktop/scripts/engine.py ffmpeg`, which puts the one that ships with the app in
`desktop/vendor/ffmpeg`. The tests for the app always use that one.

On Linux, use your system's ffmpeg, and run the app's tests on a screen of their own, or their windows open on yours:
`xvfb-run -a pnpm test`. The player's timing and colors need a real graphics card, which that screen doesn't have; GitHub runs the
rest. `bash install.sh --from .` installs your copy, and `shellcheck install.sh` checks the script.

What differs from a Mac is in `spike/system.py` and
`spike/links.py`; ask those instead of the platform, and always say `encoding="utf-8"`.

`desktop/README.md` explains the app's folders. Controls, colors and words follow `DESIGN.md`; a test checks most of it.

## Your contribution's license

You keep the copyright to what you write. By opening a pull request you:

- license it under GPL-3.0, like the rest of SimpleCut
- allow the project's owner to also release it under another license approved by the Open Source Initiative, such as
  Apache-2.0, if the project changes its license later
- confirm that you wrote it, or may contribute it on these terms

## Security

Please report a security problem privately, with **Report a vulnerability** on the repository's Security page.
