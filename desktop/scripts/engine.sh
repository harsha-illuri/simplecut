#!/bin/sh
# Puts everything the engine needs into vendor/engine, which ships inside the app: a Python that runs from any folder
# (python-build-standalone, which uv fetches), the libraries uv.lock pins, SimpleCut's own code, and ffmpeg.
set -eu
cd "$(dirname "$0")/.."
./scripts/ffmpeg.sh

repo=$(cd .. && pwd) out=$PWD/vendor/engine python=3.12.13
rm -rf "$out" && mkdir -p "$out/bin"

uv python install -q --install-dir vendor/python --no-bin cpython-$python-macos-aarch64-none
cp -R vendor/python/cpython-$python-macos-aarch64-none "$out/python"
py=$out/python/bin/python3.12
rm -f "$out"/python/lib/python3.12/EXTERNALLY-MANAGED

uv export -q --project "$repo" --frozen --no-dev --extra ml --extra audio --no-emit-project -o vendor/requirements.txt
uv pip install -q --python "$py" --require-hashes --link-mode copy -r vendor/requirements.txt

cp -R "$repo/engine" "$repo/spike" "$out/"
cp vendor/ffmpeg/ffmpeg vendor/ffmpeg/ffprobe "$out/bin/"
mkdir -p "$out/licenses" && cp vendor/ffmpeg/LICENSE-* "$out/licenses/"

sed -i '' "s#$PWD/vendor/python/cpython-$python-macos-aarch64-none#/install#g" "$out"/python/lib/python3.12/_sysconfigdata_*.py  # nor there

# What only building against Python or testing the libraries needs
site=$out/python/lib/python3.12/site-packages
find "$site/torch/bin" -mindepth 1 ! -name torch_shm_manager -delete  # torch looks for that one when it starts
rm -rf "$site"/torch/include "$site"/torch/share "$site"/pip "$site"/pip-*.dist-info "$site"/tests \
  "$out"/python/include "$out"/python/share "$out"/python/lib/python3.12/test "$out"/python/lib/python3.12/idlelib \
  "$out"/python/lib/python3.12/ensurepip "$out"/python/lib/tcl* "$out"/python/lib/tk* "$out"/python/lib/itcl* "$out"/python/lib/thread* \
  "$out"/python/lib/python3.12/tkinter "$out"/python/lib/pkgconfig
find "$out/python/bin" -type f ! -name python3.12 -delete
find "$out/python/bin" -type l ! -name python3 -delete
find "$out" \( -name '*.a' -o -name '*.pyi' -o -name .DS_Store \) -delete
find "$out" -name __pycache__ -type d -prune -exec rm -rf {} +

install_name_tool -id @rpath/libpython3.12.dylib "$out/python/lib/libpython3.12.dylib" 2>/dev/null  # uv writes this computer's folder there
codesign -f -s - "$out/python/lib/libpython3.12.dylib" 2>/dev/null

# The app can't write inside itself, so compile now; unchecked, because copying changes the files' times
"$py" -m compileall -qq -j 0 --invalidation-mode unchecked-hash "$out/python/lib/python3.12" "$out/engine" "$out/spike" >/dev/null || true
(cd "$out" && PATH="$out/bin:/usr/bin:/bin" "$py" -B -c 'import engine.api, torch, cv2, transnetv2_pytorch, beat_this, faster_whisper, transformers')
du -sh "$out"
