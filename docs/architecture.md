# How SimpleCut works

```mermaid
flowchart LR
  V[Your videos] --> I[Previews] --> S[Shots] --> A[Sounds, speech, faces] --> D[Descriptions]
  D --> C[(Catalog)]
  B[What you asked for] --> P
  C --> P[Story, then plan] --> K{Checks}
  K -- breaks a rule --> P
  K -- fine --> T[Cut on the beat] --> F[Your film]
```

## Three programs

- **The app** (`desktop/`) is Electron with React. It has no access to files beyond the library and what you chose.
- **The engine** (`engine/`) is a Python service the app starts and stops. It listens on 127.0.0.1 only and wants a secret
  token with every request, so a web page can't talk to it. SQLite holds the library and the queue of jobs.
- **The AI** is llama.cpp's server, started when there's work and stopped five minutes after. It also listens on 127.0.0.1
  with its own key, and runs with `--offline`. Any OpenAI-compatible server can take its place.

On a Mac and on Windows they come in one package with Python and ffmpeg. On Linux, `install.sh` builds the app from its source in
`~/.local/share/simplecut-app`, with the system's ffmpeg, and PyTorch for the card or for the processor. What the three systems
do differently is in `spike/system.py`.

## From footage to film

1. **Previews** (`spike/ingest.py`). Every video gets a 720p copy with a steady frame rate. Recordings that a camera split
   are joined again. Cameras disagree about rotation, color and frame rates, and this is where that ends. A camera's LUT
   (`engine/luts.py`) goes in here, so everything after this sees real color, and the export applies the same file.
2. **Shots** (`spike/shots.py`). TransNetV2 finds the cuts, and long takes become pieces of 5 to 10 seconds. Black, blurred
   and repeated pieces are set aside before the AI spends time on them.
3. **Sounds, speech, faces** (`spike/audio.py`, `spike/faces.py`). Laughter and speech are reasons to keep a moment. Faces
   are grouped, and you name a group once.
4. **Descriptions** (`spike/describe.py`). A vision model sees a few frames of each shot and fills in a fixed form: what
   happens, who and where, how it feels, the best part, and whether it's usable.
5. **Story and plan** (`spike/story.py`, `spike/plan.py`). The model reads the descriptions and what you asked for,
   suggests chapters, and picks shots for them. It never sees the videos here, only words. What you asked for outranks
   everything else in the prompts, and what it asks for outright is kept to by code (`spike/wishes.py`): shots of what to leave
   out are gone before the planning, what the film is about counts for more, and the film opens and ends as asked. A film is as long as it needs to be unless you choose a length or write one.
6. **Cut and export** (`engine/timeline.py`, `spike/render.py`). Cuts move to the nearest beat (Beat This), the music dips
   under speech, and ffmpeg cuts the film from your original files. A film can also go out with only its own sound.

A film with a description goes through all of this by itself, up to a first cut to look at. `Runner.make` in `engine/jobs.py`
queues the next step whenever one finishes, and leaves the film to you when you cancel. Without a description, or when you ask
for the questions first, the story waits for you.

## What you do to a clip

Each clip in `plan.json` can carry `color`, `frame`, `speed`, `steady` and `title`. Nothing is rendered until the export.

- **Color** (`engine/color.py`) turns sliders and looks into one table of 33×33×33 colors. The player loads it into the
  graphics card (`desktop/src/player/picture.ts`), and ffmpeg reads the same table as a .cube file. Auto measures a few
  frames and suggests gentle values for the same sliders.
- **Framing** (`engine/framing.py`) is a small sum that the player repeats in TypeScript.
- **The film's shape** is 16:9, 9:16 or 4:3. In one that isn't wide, clips frame themselves. `engine/follow.py` looks at four preview
  pictures a second of what the cut uses, finds people and animals (YOLOX) and faces (YuNet), and keeps the boxes in the project's
  `seen` folder. `spike/reframe.py` decides who matters and lays the calmest path that keeps them in. It asks the AI only about
  clips where nobody was found. A framing set by hand always wins, and counts only in the shape it was made for.
- **Titles** (`engine/titles.py`) are drawn once by the engine. The player and the export lay the same picture over the clip.
- **Full-screen titles** (`engine/openings/`) are a few seconds before a clip. A theme is a background and separate pieces,
  painted once and shipped as pictures. The engine moves them and streams the frames: to a small video for the player, and to
  ffmpeg at the film's own size for the export. The words come out on a beat. `engine/wording.py` suggests words, from the
  same descriptions the plan uses.
- **AI apps already here** (`engine/apps.py`). Ollama and LM Studio are asked on 127.0.0.1 for their models. One is offered when it
  sees pictures, fits in memory and belongs to a family known to fill in SimpleCut's forms. Models Ollama runs on its makers'
  servers are left out everywhere.
- **Chapter cards** come from one request for all chapters (`run_chapters` in `engine/wording.py`). They go into the film at once
  with ready-made pictures. The painted ones replace them together, as one change that can be undone.
- **Painted titles** (`engine/painter.py`). After a cut, a job asks the AI for three titles, and what to paint for each when the
  Titles AI is there. stable-diffusion.cpp paints one picture per process, so its memory is free again after each. `engine/openings/pieces.py`
  cuts the picture into pieces that move, or leaves it whole when it has no plain background. A painted title is a theme like the
  others, kept in the library's `titles` folder. Painting goes ahead of an analysis and stops for anything someone waits for.
- **Steadying** (`engine/steady.py`) is vid.stab, through ffmpeg. The player shows a steadied copy of those few seconds.

## Why it's built this way

- **The model chooses, code decides.** The plan may only use shots that exist and times inside them. Lengths, must-have
  moments and the split between people and places are counted by code. When a plan breaks a rule, the model gets the exact
  problem back and fixes it.
- **Understanding first, signals second.** Motion, loudness and faces can't tell why a moment matters. They throw out bad
  shots. Words from the vision model decide the rest.
- **Everything can stop.** Analysis takes hours on a laptop. Each step saves as it goes, so a closed lid or a lost
  connection costs seconds. Downloads continue where they stopped and are checked against a known SHA-256.
- **What you see is what's exported.** The player reads the same timeline as the export, follows the sound's clock, and
  dips the music with the same formula as ffmpeg's filter. Tests compare the two.
- **Private by construction.** An address outside the home network is refused until you confirm it, in the settings and
  again before each run. Tests check it.
- **The AI updates on its own.** llama.cpp is not inside the app. A newer version has to pass a small test with two pictures
  before it's used, and the old one stays until then.
