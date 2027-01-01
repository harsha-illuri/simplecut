#!/usr/bin/env bash
# Installs SimpleCut on Linux, or updates it: run it again.
#
#   curl -fsSL https://raw.githubusercontent.com/harsha-illuri/simplecut/main/install.sh | bash
#
# It downloads SimpleCut's newest release and what it's made with, and builds the app in one folder of its own,
# ~/.local/share/simplecut-app. Outside that folder it adds the command ~/.local/bin/simplecut and an entry with an icon in your
# menu. It changes nothing else, and asks before anything that needs your password.
#
#   bash install.sh --uninstall       removes all of that; your films and footage stay
#   bash install.sh --branch NAME     installs a branch instead of the newest release, for testing
#   bash install.sh --from FOLDER     installs a copy of the source you have, for testing

set -euo pipefail

REPO=https://github.com/harsha-illuri/simplecut
NODE=26.15.1  NODE_SHA=1866b4e5a0116e006cdffd40c32980429760613406df18fa5e8900efd0a662cd
UV=0.14.0     UV_SHA=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9

DATA=${XDG_DATA_HOME:-$HOME/.local/share}
HOME_OF_APP=$DATA/simplecut-app
APP=$HOME_OF_APP/app  TOOLS=$HOME_OF_APP/tools  CACHE=$HOME_OF_APP/cache
LIBRARY=$DATA/SimpleCut
COMMAND=$HOME/.local/bin/simplecut
ENTRY=$DATA/applications/simplecut.desktop
ICON=$DATA/icons/hicolor/256x256/apps/simplecut.png
APPARMOR=/etc/apparmor.d/simplecut

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
note() { printf '  %s\n' "$*"; }
stop() { printf '\n\033[1mSimpleCut was not installed.\033[0m %s\n' "$*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }

# A yes or no from the person, also when this script comes through a pipe. No when nobody can answer.
ask() {
  local answer
  { printf '  %s [y/N] ' "$1" >/dev/tty && read -r answer </dev/tty; } 2>/dev/null || return 1
  [[ $answer == [yY]* ]]
}

# A file, kept only when its checksum is the one written here.
download() { # address, checksum, where to
  curl -fL --progress-bar --retry 3 -o "$3" "$1" || stop "The download of $1 failed. Check your connection and try again."
  echo "$2  $3" | sha256sum --check --quiet || { rm -f "$3"; stop "$1 isn't the file expected."; }
}

# --- what this computer has -----------------------------------------------------------------

# The command that installs what's missing here: $1 in Arch's names, $2 in Debian's and Ubuntu's, $3 in Fedora's.
packages() {
  if has pacman; then echo "sudo pacman -S --needed $1"
  elif has apt-get; then echo "sudo apt-get install $2"
  elif has dnf; then echo "sudo dnf install $3"
  fi
}

# Say what's missing, and install it if the person agrees.
missing() { # what, the command
  say "$1"
  [[ -n $2 ]] || stop "Install it with your system's package manager and run this again."
  note "This installs it, and asks for your password: $2"
  ask "Run it now?" || stop "Run that command, then run this again."
  bash -c "$2" </dev/tty || stop "That command didn't work."
}

check_ffmpeg() {
  local filters fedora
  fedora="https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-\$(rpm -E %fedora).noarch.rpm"
  if ! has ffmpeg || ! has ffprobe || ! ffmpeg -hide_banner -encoders 2>/dev/null | grep -w libx264 >/dev/null; then
    # Fedora's own ffmpeg can't write H.264; the one from RPM Fusion can
    missing "SimpleCut needs ffmpeg, with H.264 (libx264)." \
      "$(packages ffmpeg ffmpeg "$fedora && sudo dnf install --allowerasing ffmpeg")"
  fi
  filters=$(ffmpeg -hide_banner -filters 2>/dev/null)
  grep -w zscale <<<"$filters" >/dev/null || note "Your ffmpeg lacks zimg (zscale): the colors of HDR videos will be a little off."
  grep -w vidstabdetect <<<"$filters" >/dev/null || note "Your ffmpeg lacks vid.stab: SimpleCut can't steady shaky clips with it."
}

# What the app's window, the AI and Node need from the system. Most desktops have all of it.
check_libraries() {
  local lib there lacks='' sound=libasound2
  there=$(PATH=$PATH:/sbin:/usr/sbin ldconfig -p)
  for lib in libgtk-3.so.0 libnss3.so libasound.so.2 libgbm.so.1 libvulkan.so.1 libgomp.so.1 libatomic.so.1; do
    [[ $there == *"$lib"* ]] || lacks+=" $lib"
  done
  [[ -n $lacks ]] || return 0
  ! has apt-cache || ! apt-cache show libasound2t64 >/dev/null 2>&1 || sound=libasound2t64  # its name since Ubuntu 24.04 and Debian 13
  missing "SimpleCut needs some libraries your system lacks:$lacks" \
    "$(packages "gtk3 nss alsa-lib mesa vulkan-icd-loader gcc-libs" "libgtk-3-0 libnss3 $sound libgbm1 libvulkan1 libgomp1 libatomic1" "gtk3 nss alsa-lib mesa-libgbm vulkan-loader libgomp libatomic")"
}

check_computer() {
  [[ $(uname -s) == Linux ]] || stop "This script is for Linux. For a Mac or Windows, see $REPO."
  [[ $(uname -m) == x86_64 ]] || stop "SimpleCut needs a PC with an Intel or AMD processor (x86_64). This one is $(uname -m)."
  [[ $EUID != 0 ]] || stop "Run this as yourself, without sudo."
  local tool
  for tool in curl tar sha256sum; do has $tool || missing "This script needs $tool." "$(packages "curl tar" "curl tar" "curl tar")"; done
  check_ffmpeg
  check_libraries
}

not_running() {
  ! pgrep -f "^$APP/desktop/node_modules/.*electron" >/dev/null 2>&1 || stop "SimpleCut is open. Quit it and run this again."
}

# PyTorch for an NVIDIA card does the analysis about twenty times faster, but is big. It needs an RTX 20, a GTX 16 or newer, with
# a driver from 580 on.
fast_card() {
  has nvidia-smi && nvidia-smi --query-gpu=compute_cap,driver_version --format=csv,noheader 2>/dev/null |
    awk -F'[., ]+' '$1 * 10 + $2 >= 75 && $3 >= 580 { ok = 1 } END { exit !ok }'
}

# --- getting and building it -----------------------------------------------------------------

get_source() { # into the folder $1
  local name address
  if [[ -n $FROM ]]; then
    git -C "$FROM" ls-files -z --cached --others --exclude-standard | (cd "$FROM" && tar --null --ignore-failed-read -cf - -T -) | tar -xf - -C "$1"
    return
  elif [[ -n $BRANCH ]]; then
    name=$BRANCH address=$REPO/archive/refs/heads/$BRANCH.tar.gz
  else
    name=$(curl -fsSLI -o /dev/null -w '%{url_effective}' "$REPO/releases/latest") || stop "GitHub doesn't answer. Check your connection and try again."
    name=${name##*/} address=$REPO/archive/refs/tags/$name.tar.gz
  fi
  say "Getting SimpleCut $name"
  curl -fsSL --retry 3 "$address" | tar -xzf - -C "$1" --strip-components=1 || stop "The download of SimpleCut $name failed."
}

# uv, which gets Python and its libraries, and Node with pnpm, which build the app. What's here already is used.
get_tools() {
  mkdir -p "$TOOLS"
  if ! has uv; then
    if [[ ! -x $TOOLS/uv-$UV/uv ]]; then
      note "uv $UV (17 MB)"
      download "https://github.com/astral-sh/uv/releases/download/$UV/uv-x86_64-unknown-linux-gnu.tar.gz" $UV_SHA "$TOOLS/uv.tar.gz"
      rm -rf "$TOOLS"/uv-*; mkdir "$TOOLS/uv-$UV"
      tar -xzf "$TOOLS/uv.tar.gz" -C "$TOOLS/uv-$UV" --strip-components=1; rm "$TOOLS/uv.tar.gz"
    fi
    PATH=$TOOLS/uv-$UV:$PATH
  fi
  if ! has npm || ! node -e 'process.exit(parseInt(process.versions.node) >= 24 ? 0 : 1)' 2>/dev/null; then
    if [[ ! -x $TOOLS/node-$NODE/bin/node ]]; then
      note "Node $NODE (58 MB)"
      download "https://nodejs.org/dist/v$NODE/node-v$NODE-linux-x64.tar.gz" $NODE_SHA "$TOOLS/node.tar.gz"
      rm -rf "$TOOLS"/node-*; mkdir "$TOOLS/node-$NODE"
      tar -xzf "$TOOLS/node.tar.gz" -C "$TOOLS/node-$NODE" --strip-components=1; rm "$TOOLS/node.tar.gz"
    fi
    PATH=$TOOLS/node-$NODE/bin:$PATH
  fi
  local pnpm
  pnpm=$(sed -n 's/.*"packageManager": "\(pnpm@[0-9.]*\)".*/\1/p' "$1/desktop/package.json")
  npm install --silent --no-audit --no-fund --prefix "$TOOLS/pnpm" "$pnpm"
  PATH=$TOOLS/pnpm/node_modules/.bin:$PATH
}

build_engine() (
  cd "$1"
  local sync=(uv sync --quiet --frozen --no-dev --no-install-project --extra ml --extra audio --python 3.12 --managed-python)
  if fast_card; then
    say "Getting the libraries, with PyTorch for your NVIDIA card (a download of about 3.3 GB, 6 GB on disk)"
    "${sync[@]}"
  else
    say "Getting the libraries, with PyTorch for the processor (a download of about 500 MB, 2 GB on disk)"
    local name processor=()
    for name in torch torchaudio; do processor+=("$name==$(sed -n "/^name = \"$name\"\$/{n;s/version = \"\(.*\)\"/\1/p;}" uv.lock)+cpu"); done
    while read -r name; do sync+=(--no-install-package "$name"); done < <(sed -nE 's/^name = "(torch|torchaudio|triton|(nvidia|cuda)-.*)"$/\1/p' uv.lock)
    "${sync[@]}"
    uv pip install --quiet --no-deps --index-url https://download.pytorch.org/whl/cpu "${processor[@]}"
  fi
  .venv/bin/python -c 'import engine.api, torch, torchaudio, cv2, transnetv2_pytorch, beat_this, faster_whisper, transformers' || stop "The libraries don't work here."
)

build_app() (
  cd "$1/desktop"
  say "Building the app"
  XDG_DATA_HOME=$CACHE XDG_CACHE_HOME=$CACHE XDG_STATE_HOME=$CACHE pnpm install --frozen-lockfile --reporter=silent --store-dir "$CACHE/pnpm-store"
  node node_modules/electron/install.js
  XDG_DATA_HOME=$CACHE XDG_CACHE_HOME=$CACHE XDG_STATE_HOME=$CACHE pnpm build >build.log 2>&1 || { cat build.log >&2; stop "The app couldn't be built."; }
  local lacks
  lacks=$(ldd node_modules/electron/dist/electron | sed -n 's/^[[:space:]]*\(.*\) => not found.*/\1/p')
  [[ -z $lacks ]] || stop "The app's window needs libraries your system lacks: $(sort -u <<<"$lacks" | tr '\n' ' ')"
)

# --- putting it in place ---------------------------------------------------------------------

# Chromium, which draws the app, keeps web pages in a sandbox, and Ubuntu lets only programs it knows make one.
allow_sandbox() {
  [[ $(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null || echo 0) == 1 ]] || return 0
  local profile="abi <abi/4.0>,
include <tunables/global>
profile simplecut \"$APP/desktop/node_modules/**/electron\" flags=(unconfined) {
  userns,
}"
  [[ $(cat $APPARMOR 2>/dev/null) != "$profile" ]] || return 0
  say "One more step for Ubuntu"
  note "Ubuntu doesn't let SimpleCut's window start until you allow it. This adds the small file $APPARMOR,"
  note "which allows SimpleCut to make a sandbox, and nothing else. It needs your password."
  if ask "Add it now?"; then
    printf '%s\n' "$profile" | sudo tee $APPARMOR >/dev/null && sudo apparmor_parser -r $APPARMOR && return
  fi
  note "SimpleCut won't open until you run this script again and say yes."
}

put_in_place() {
  mkdir -p "$(dirname "$COMMAND")" "$(dirname "$ENTRY")" "$(dirname "$ICON")"
  cat >"$COMMAND" <<END
#!/bin/sh
# Opens SimpleCut. Made by its install.sh, which also removes it: --uninstall
export SIMPLECUT_INSTALLED=1
exec "$APP/desktop/node_modules/electron/dist/electron" "$APP/desktop" "\$@"
END
  chmod +x "$COMMAND"
  "$APP/.venv/bin/python" -c 'import sys; from PIL import Image; Image.open(sys.argv[1]).save(sys.argv[2])' "$APP/desktop/AppIcon.ico" "$ICON"
  cat >"$ENTRY" <<END
[Desktop Entry]
Type=Application
Name=SimpleCut
Comment=Describe the film. SimpleCut edits it.
Exec="$COMMAND"
Icon=simplecut
Categories=AudioVideo;Video;AudioVideoEditing;
StartupWMClass=simplecut
END
  ! has update-desktop-database || update-desktop-database -q "$(dirname "$ENTRY")" || true
}

install() {
  check_computer
  not_running
  mkdir -p "$HOME_OF_APP"
  touch "$HOME_OF_APP/made-by-install.sh"
  # Everything they download stays in our folder, so updates are quick and removing SimpleCut leaves nothing.
  export UV_CACHE_DIR=$CACHE/uv UV_PYTHON_INSTALL_DIR=$TOOLS/python npm_config_cache=$CACHE/npm electron_config_cache=$CACHE/electron
  unset VIRTUAL_ENV UV_PROJECT_ENVIRONMENT
  local new=$HOME_OF_APP/new
  rm -rf "$new"; mkdir "$new"
  get_source "$new"
  [[ -f $new/install.sh ]] || stop "This version of SimpleCut isn't made for Linux yet."
  get_tools "$new"
  build_engine "$new"
  build_app "$new"
  not_running
  rm -rf "$HOME_OF_APP/old"  # until here the SimpleCut you had still works
  [[ ! -d $APP ]] || mv "$APP" "$HOME_OF_APP/old"
  mv "$new" "$APP"
  rm -rf "$HOME_OF_APP/old"
  uv cache prune --quiet || true
  put_in_place
  allow_sandbox
  say "SimpleCut $(sed -n 's/.*"version": "\(.*\)".*/\1/p' "$APP/desktop/package.json") is installed"
  note "Open it from your menu, or with: simplecut"
  case :$PATH: in *":$HOME/.local/bin:"*) ;; *) note "(~/.local/bin isn't on your PATH yet. Until it is: $COMMAND)" ;; esac
  note "Your films and the AI will be in $LIBRARY"
  note "To update, run this script again. To remove SimpleCut, run it with --uninstall."
}

uninstall() {
  not_running
  [[ -f $HOME_OF_APP/made-by-install.sh ]] || { say "SimpleCut isn't installed here."; exit 0; }
  rm -rf "$HOME_OF_APP"
  rm -f "$COMMAND" "$ENTRY" "$ICON"
  say "SimpleCut is removed"
  note "Your library, with your films and the AI, is still in $LIBRARY"
  note "Your settings are still in ${XDG_CONFIG_HOME:-$HOME/.config}/simplecut-desktop. Delete both folders if you don't want them any more."
  [[ ! -f $APPARMOR ]] || note "One small file is left, which needs your password: sudo rm $APPARMOR"
}

main() {
  FROM='' BRANCH=''
  case ${1:-} in
    '') install ;;
    --uninstall) uninstall ;;
    --branch) BRANCH=${2:?--branch needs a name}; install ;;
    --from) FROM=$(cd "${2:?--from needs a folder}" && pwd); install ;;
    *) echo "Use it without options, or with --uninstall, --branch NAME or --from FOLDER." >&2; exit 2 ;;
  esac
}

main "$@"
