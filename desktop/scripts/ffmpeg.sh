#!/bin/sh
# Builds the ffmpeg and ffprobe that ship inside the app, from official sources at pinned versions:
# nothing from Homebrew, so they run on any Apple silicon Mac with macOS 15. Needs Xcode's command line tools and uv.
#
#     scripts/ffmpeg.sh          -> vendor/ffmpeg/{ffmpeg,ffprobe,LICENSE-*}, skipped when it's already there
#
# x264 (GPL-2.0-or-later) is for computers without video hardware; zimg (WTFPL) gives HDR video its right colors.
# vid.stab (GPL-2.0-or-later) steadies shaky clips.
# The sources stay in vendor/src: a release has to offer them (GPL).
set -eu
cd "$(dirname "$0")/.."

FFMPEG=8.1.4 FFMPEG_SHA=8155bdaf6640bfcec206d543a152832d1737a225eb64edf7d9e4f912f0f04bac
ZIMG=3.0.6 ZIMG_SHA=be89390f13a5c9b2388ce0f44a5e89364a20c1c57ce46d382b1fcc3967057577
X264=b35605ace3ddf7c1a5d67a2eb553f034aef41d55
STAB=1.1.1 STAB_SHA=9001b6df73933555e56deac19a0f225aae152abbc0e97dc70034814a1943f3d4
export MACOSX_DEPLOYMENT_TARGET=15.0

out=$PWD/vendor/ffmpeg src=$PWD/vendor/src
this="$FFMPEG $ZIMG $X264 $STAB $(shasum -a 256 scripts/ffmpeg.sh | cut -c1-12)"
[ "$(cat "$out/built-from" 2>/dev/null)" = "$this" ] && exit 0
jobs=$(sysctl -n hw.ncpu)
mkdir -p "$src"

fetch() {  # url, file, sha256
  [ -f "$src/$2" ] || curl -fsSL -o "$src/$2" "$1"
  echo "$3  $src/$2" | shasum -a 256 -c - >/dev/null || { rm -f "$src/$2"; echo "$2 isn't the file expected" >&2; exit 1; }
}
fetch "https://ffmpeg.org/releases/ffmpeg-$FFMPEG.tar.xz" "ffmpeg-$FFMPEG.tar.xz" $FFMPEG_SHA
fetch "https://github.com/sekrit-twc/zimg/archive/refs/tags/release-$ZIMG.tar.gz" "zimg-$ZIMG.tar.gz" $ZIMG_SHA
fetch "https://github.com/georgmartius/vid.stab/archive/refs/tags/v$STAB.tar.gz" "vid.stab-$STAB.tar.gz" $STAB_SHA
if [ ! -f "$src/x264-$X264.tar.gz" ]; then  # by commit, which git itself checks
  git init -q "$src/x264.git"
  git -C "$src/x264.git" fetch -q --depth 1 https://code.videolan.org/videolan/x264.git $X264
  git -C "$src/x264.git" archive --prefix=x264/ -o "$src/x264-$X264.tar.gz" $X264
  rm -rf "$src/x264.git"
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
lib=$work/lib
mkdir -p "$lib/lib/pkgconfig" "$lib/include"
for f in "$src/ffmpeg-$FFMPEG.tar.xz" "$src/zimg-$ZIMG.tar.gz" "$src/x264-$X264.tar.gz" "$src/vid.stab-$STAB.tar.gz"; do tar xf "$f" -C "$work"; done

echo "x264…"
(cd "$work/x264" && ./configure --prefix="$lib" --enable-static --disable-cli --enable-pic --disable-opencl && make -j"$jobs" && make install) >"$work/log" 2>&1 || { tail -30 "$work/log"; exit 1; }

echo "zimg…"  # the flags its own configure picks for arm64
(cd "$work/zimg-release-$ZIMG" && mkdir obj && find src/zimg -name '*.cpp' ! -path '*/x86/*' |
  xargs -P "$jobs" -I{} sh -c 'clang++ -std=c++14 -O2 -DNDEBUG -DZIMG_ARM -fno-fast-math -ffp-contract=off -fvisibility=hidden -Isrc/zimg -c "$1" -o "obj/$(echo "$1" | tr / _).o"' _ {} &&
  libtool -static -o "$lib/lib/libzimg.a" obj/*.o && cp src/zimg/api/zimg.h "$lib/include/")
cat >"$lib/lib/pkgconfig/zimg.pc" <<PC
Name: zimg
Description: zimg
Version: $ZIMG
Libs: -L$lib/lib -lzimg -lc++
Cflags: -I$lib/include
PC

echo "vid.stab…"  # what its CMake file builds
(cd "$work/vid.stab-$STAB" && mkdir obj && for f in frameinfo transformtype libvidstab transform transformfixedpoint motiondetect motiondetect_opt serialize localmotion2transform boxblur vsvector orc/motiondetectorc; do
    clang -std=gnu99 -O3 -DDISABLE_ORC -w -Isrc -c "src/$f.c" -o "obj/$(basename "$f").o" || exit 1; done &&
  libtool -static -o "$lib/lib/libvidstab.a" obj/*.o && mkdir -p "$lib/include/vid.stab" && cp src/*.h "$lib/include/vid.stab/")
cat >"$lib/lib/pkgconfig/vidstab.pc" <<PC
Name: vidstab
Description: vid.stab
Version: $STAB
Libs: -L$lib/lib -lvidstab
Cflags: -I$lib/include
PC

echo "ffmpeg…"
printf '#!/bin/sh\nexec uvx -q pkgconf "$@"\n' >"$work/pkg-config" && chmod +x "$work/pkg-config"
(cd "$work/ffmpeg-$FFMPEG" && PKG_CONFIG_LIBDIR="$lib/lib/pkgconfig" ./configure --cc=clang --pkg-config="$work/pkg-config" --pkg-config-flags=--static \
  --disable-autodetect --disable-network --disable-doc --disable-debug --disable-ffplay --enable-gpl --enable-version3 \
  --enable-libx264 --enable-libzimg --enable-libvidstab --enable-videotoolbox --enable-audiotoolbox --enable-zlib &&
  make -j"$jobs") >"$work/log" 2>&1 || { tail -30 "$work/log"; tail -30 "$work/ffmpeg-$FFMPEG/ffbuild/config.log"; exit 1; }

rm -rf "$out" && mkdir -p "$out"
cp "$work/ffmpeg-$FFMPEG/ffmpeg" "$work/ffmpeg-$FFMPEG/ffprobe" "$out/"
cp "$work/ffmpeg-$FFMPEG/COPYING.GPLv3" "$out/LICENSE-ffmpeg"
cp "$work/x264/COPYING" "$out/LICENSE-x264"
cp "$work/zimg-release-$ZIMG/COPYING" "$out/LICENSE-zimg"
cp "$work/vid.stab-$STAB/LICENSE" "$out/LICENSE-vid.stab"
if otool -L "$out/ffmpeg" "$out/ffprobe" | grep -v ':$' | grep -vE '^\s*(/usr/lib|/System)/'; then echo "it needs a file only this computer has" >&2; exit 1; fi
echo "$this" >"$out/built-from"
