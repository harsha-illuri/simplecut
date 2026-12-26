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

`desktop/README.md` explains the app's folders. Controls, colors and words follow `DESIGN.md`; a test checks most of it.

## Your contribution's license

You keep the copyright to what you write. By opening a pull request you:

- license it under GPL-3.0, like the rest of SimpleCut
- allow the project's owner to also release it under another license approved by the Open Source Initiative, such as
  Apache-2.0, if the project changes its license later
- confirm that you wrote it, or may contribute it on these terms

## Security

Please report a security problem privately, with **Report a vulnerability** on the repository's Security page.
