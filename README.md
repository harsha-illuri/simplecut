# SimpleCut

**Describe the film. SimpleCut edits it.**

SimpleCut is an app for Mac, Windows and Linux that turns a folder of videos into a finished film with music. You say what you want in your own
words. An AI that runs on your own computer watches every clip, picks the moments worth keeping, puts them in order and
cuts them to a song. You don't need to know how to edit.

![The introduction: a sentence about a weekend on the coast, twelve videos, and the film made from six of them](docs/images/describe.webp)

- **No editing skills needed.** Write a sentence or two about the film, and SimpleCut makes the first cut by itself.
- **It does the slow part.** SimpleCut goes through hours of footage in the background, or overnight, and leaves out what's
  shaky, too dark, or filmed in a pocket.
- **Change anything.** Swap a clip, drag it longer, fix its color, slow it down, open with an animated title, or ask in plain words.
- **Works with log footage.** Add your camera's LUT, and the AI and your film both see real color.
- **Private.** The AI runs on your own computer. There's no account and nothing to upload, and your original videos are never changed.
- **Free and open source.** No cost per film, no watermark. Once the AI is downloaded, it works offline.

![Asking for a change in plain words](docs/images/change.webp)

## What your computer needs

- **A Mac** with Apple silicon (M1 or later), **16 GB of memory** and macOS 15 or later, or
- **a PC** with 64-bit Windows 10 or 11, or Linux, **16 GB of memory** and **a graphics card with 8 GB**.

With less, the app still opens, but the AI has to run on another computer. You also need about 10 GB of free space for the AI.

**It takes a while, depending on your computer.** On a MacBook with an M5 Pro, an hour of footage takes about half an hour or
more. A slower computer can take several times as long. You don't have to watch.

## Install

### Mac

1. Download the `.dmg` from the [latest release](https://github.com/harsha-illuri/simplecut/releases/latest), open it, and
   drag SimpleCut to Applications.
2. Open SimpleCut. macOS says it can't check the app, because SimpleCut isn't signed with a paid Apple developer account.
   Click **Done**.
3. Open **System Settings › Privacy & Security**, scroll down to Security, and click **Open Anyway** next to SimpleCut.
   Confirm with your password or Touch ID. The button is there for about an hour after you try to open the app.

macOS asks once for each version you install.

<details>
<summary>The same from Terminal, and checking the download</summary>

```sh
shasum -a 256 ~/Downloads/SimpleCut-*.dmg    # compare with the .sha256 file in the release
xattr -dr com.apple.quarantine /Applications/SimpleCut.app
```

The second line tells macOS you trust this copy. Only do that with a file you got from this page, or build the app
yourself (below).
</details>

### Windows

SimpleCut is new on Windows and has only been tested on one PC, with an NVIDIA card.

1. Download the `.exe` from the [latest release](https://github.com/harsha-illuri/simplecut/releases/latest) and open it.
2. Windows says it protected your PC, because SimpleCut isn't signed with a paid certificate. Click **More info**, then
   **Run anyway**. Only do that with a file you got from this page.
3. SimpleCut installs for you alone, without an administrator's password, and opens. Nothing else needs installing.

To check the download first, run `Get-FileHash` on it in PowerShell and compare with the `.sha256` file in the release. To remove
SimpleCut, use **Settings › Apps**. Your library and the AI stay in `%LOCALAPPDATA%\SimpleCut`, and your settings in
`%APPDATA%\simplecut-desktop`, until you delete those folders.

### Linux

SimpleCut is new on Linux and has only been tested on one PC, with an NVIDIA card. Cards from AMD should work too. The AI can't
use one from Intel yet.

Paste this into a terminal:

```sh
curl -fsSL https://raw.githubusercontent.com/harsha-illuri/simplecut/main/install.sh | bash
```

It downloads SimpleCut and builds it on your computer, which takes a few minutes. Then open SimpleCut from your menu. If
something is missing, such as ffmpeg, it tells you the command for Arch, Debian, Ubuntu or Fedora, and asks before it runs it.
It downloads about 750 MB and takes up to 5 GB of space. With an NVIDIA card it's 3.5 GB and up to 13 GB, for a much faster
analysis.

To read the script before you run it:

```sh
curl -fsSLO https://raw.githubusercontent.com/harsha-illuri/simplecut/main/install.sh
less install.sh
bash install.sh
```

- **To update,** quit SimpleCut and run the same command again. SimpleCut tells you when there's a new version.
- **To remove it,** run `bash install.sh --uninstall`, or the first command with `bash -s -- --uninstall` at its end instead of `bash`.
- **Your library and the AI** are in `~/.local/share/SimpleCut`, and your settings in `~/.config/simplecut-desktop`. They stay
  until you delete those folders.

### The AI

SimpleCut suggests Qwen3.5 9B and downloads it for you. You can pause the download and carry on.

| Your Mac's memory | Your PC | Model | Download |
| --- | --- | --- | --- |
| 16 GB or more | 8 GB graphics card, 16 GB of memory | **Qwen3.5 9B**, good for most films | 7.5 GB |
| 48 GB or more | 24 GB graphics card, 48 GB of memory | Qwen3.6 35B, if you want it: a little better at choosing moments, but slower | 24 GB |
| Less than 16 GB | Less than that | Connect another computer (below) | 1 GB |

On a Windows PC with a recent NVIDIA card, 2.1 GB more makes the rest of the analysis use the card too.

**Titles painted for your film** are optional: 6.4 GB more, for a Mac with macOS 26 and 16 GB of memory, or a PC that runs the
models above. Painting one takes a minute or two on an M5 Pro, while you go on editing. Without it, titles use the pictures
that come with SimpleCut.

On a MacBook with an M5 Pro, looking at one shot takes about 4 to 5 seconds. An hour of footage is several hundred shots,
so start it and do something else.

Do you have Ollama or LM Studio on this computer? SimpleCut looks for them when you start, and uses a model that suits it instead
of downloading one: Qwen3.5 9B or larger, Qwen3.6, Qwen3-VL 8B or Gemma 4 12B or larger. If Ollama lets that model read too little at once,
SimpleCut adds an entry of its own to Ollama, called `simplecut-…`. It shares the model you have and takes no space.

You can also use another computer that runs an OpenAI-compatible server with a vision model (llama.cpp, Ollama, LM
Studio): add it in **Settings › Machines**. If it's outside your home network, SimpleCut shows what would be sent there and
asks you first.

## What leaves your computer

Not your videos, unless you connect a computer or a service elsewhere yourself. SimpleCut goes online to:

- download the AI, and look once a day for a newer version of the part that runs it (llama.cpp)
- look for a newer SimpleCut when it opens and once a day; it only tells you, and never installs anything by itself
- search [Openverse](https://openverse.org) for free music, only if you turn that on; only search words are sent

The first two have a switch in **Settings › Privacy**. There are no analytics.

## Good to know

This is an early version, made and tested mostly on one Mac and two PCs. It reads MP4, MOV, M4V, MTS and MKV, and saves MP4 from 720p
to 4K. The AI makes mistakes: watch the first cut and change what's wrong.
[Tell me what broke](https://github.com/harsha-illuri/simplecut/issues), but please don't attach private videos.

## How it works

Finding shots, sounds, faces and beats, describing each shot, planning the story and cutting are separate steps, and each
one can stop and carry on. The AI describes and chooses. Plain code checks every choice against the footage and does the
arithmetic. [How SimpleCut works](docs/architecture.md) explains the parts and why they're built that way.

| Folder | What's in it |
| --- | --- |
| `desktop/` | The app: Electron, React, TypeScript, and its own player |
| `engine/` | The local service behind it: library, jobs, music, faces, exports (Python, FastAPI, SQLite) |
| `spike/` | The steps from footage to film (Python, ffmpeg, PyTorch) |
| `tests/` | Tests, on made-up footage |

## Build it yourself

You need [uv](https://docs.astral.sh/uv/), Node 24 or later, [pnpm](https://pnpm.io) and ffmpeg. On a Mac, also Xcode 26 or later.

```sh
uv sync --extra ml --extra audio
cd desktop && pnpm install
pnpm dev      # run it
pnpm dist     # build the .dmg, or on Windows the .exe, with Python and ffmpeg inside
```

On Linux there's no package to build: `bash install.sh --from .` installs the copy you have.

[CONTRIBUTING.md](CONTRIBUTING.md) has the tests and the rules.

## License

Copyright © 2026 Harsha Illuri, under [GPL-3.0](LICENSE). [THIRD_PARTY.md](THIRD_PARTY.md) lists the software, models and pictures by others, with their licenses.
