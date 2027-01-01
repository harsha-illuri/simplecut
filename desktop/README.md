# SimpleCut, the Electron app

The app itself: windows, player and packaging. The Python engine in `../engine` does the work behind it.

```sh
cd desktop
pnpm install
npx electron --version        # downloads Electron the first time
pnpm demo                     # opens the player on synthetic clips
pnpm dev                      # the app, on your own library
pnpm dist                     # an installable app: dist/SimpleCut-<version>-<commit>.dmg, or .exe on Windows
pnpm design                   # after changing tokens.json or an icon
pnpm test                     # everything, in the background: nothing appears on screen (about 6 minutes). On Linux: xvfb-run -a pnpm test
LONG=1 pnpm test              # also plays a full-length film (about 8 minutes more)
```

`SIMPLECUT_APP=release/mac-arm64/SimpleCut.app/Contents/MacOS/SimpleCut pnpm exec playwright test app` tests the packed app
(`release/win-unpacked/SimpleCut.exe` on Windows).

`pnpm dist` first builds what goes inside the app, in `vendor/`: ffmpeg (`scripts/ffmpeg.sh`, once) and a Python with the
engine and its libraries (`scripts/engine.sh`). It needs Xcode's command line tools and uv. On Windows `scripts/engine.py` does
both, needs only uv, and downloads ffmpeg instead of building it. Linux has no package: `../install.sh` builds the app on each computer.

Tests make their own synthetic clips in `tests/media` (needs ffmpeg). Never point them at real footage.

`TOUR=<folder> pnpm test design` saves pictures of every component in both themes and both window sizes.

`TOUR=<folder> pnpm exec playwright test tour` does the same for every screen of a synthetic library (run `pnpm build` first).

## Releasing

Set the version in `package.json`, add its section to `../CHANGELOG.md`, commit, then push a tag like `v0.2.0`. GitHub builds
a draft release. Open its `.dmg` on a Mac before pressing Publish: from then on, every copy of SimpleCut tells people about it
(`src/main/updates.ts`).

## How it fits together

- `src/main`: starts the engine, holds its token, follows its jobs, keeps keys, opens windows. `ipc.ts` is everything a
  window may ask for. `media.ts` serves files and still frames, only from the library, files the
  engine has named, and videos the person just chose.
- `src/renderer/app`: the window's frame, the engine's data (`api.ts`), where you are (`state.ts`) and the film (`film.ts`).
- `src/renderer/screens`: one file per screen. The three windows are one page; what follows `#` says which.
- `tests/library.ts` makes a throwaway library and starts the app on it. Tests never open the real one.

## The design

`scripts/design.mjs` writes `src/renderer/design/tokens.css` and `icons.ts` from `docs/design`. Components are in
`src/renderer/components`, and `src/renderer/gallery` shows them. The rules are in `DESIGN.md`.

## The player

`src/player/film.ts` works out where each clip and song sits. `src/player/player.ts` plays it straight from the
proxies: [Mediabunny](https://mediabunny.dev) (MPL-2.0) reads and decodes the files with the computer's own video
hardware, Web Audio plays the sound, and the picture follows the audio clock. `duck.worklet.js` lowers the music under
sound the way the export's ffmpeg filter does; a test compares the two sample by sample.
