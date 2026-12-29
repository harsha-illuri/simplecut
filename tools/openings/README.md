# How the title pictures are made

`engine/openings/art/` holds the finished pictures, so nobody using or building SimpleCut needs any of this. These are the
steps for adding a theme or painting one again, on a Mac with 64 GB of memory.

1. Describe the theme in [`themes.py`](themes.py): its background color, what stands around the words, the words' color and
   typeface, and how loose things move.
2. Install the painter once: `uv tool install mflux`. The models (about 40 GB) download the first time.
3. Paint, make it 4K, and cut it into pieces:

   ```sh
   python3 tools/openings/themes.py jobs.json
   "$(uv tool dir)/mflux/bin/python" tools/openings/paint.py jobs.json pictures
   "$(uv tool dir)/mflux/bin/python" tools/openings/enlarge.py pictures pictures-4k
   uv run python tools/openings/cut.py pictures-4k [theme ...]
   ```

   The cutting itself is in [`engine/openings/pieces.py`](../../engine/openings/pieces.py), which the app also uses for titles it
   paints for a film.
4. Look at the result in the app. If a piece moves oddly or the words sit badly, correct that theme in `TUNE` and cut again.

The models: [Qwen-Image-2512](https://huggingface.co/Qwen/Qwen-Image-2512) with the
[Lightning adapter](https://huggingface.co/lightx2v/Qwen-Image-2512-Lightning), and
[SeedVR2 7B](https://huggingface.co/ByteDance-Seed/SeedVR2-7B) for the size. All are Apache-2.0. No picture was used as an
example, and no artist is named in a description. Leave people out, and check anything about a faith or a country with
someone who knows it.
