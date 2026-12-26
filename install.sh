#!/usr/bin/env bash
# DropLight installer for Debian, Ubuntu and Raspberry Pi OS.
#
#   sudo ./install.sh                 # install or update (from this checkout, or from GitHub)
#   sudo ./install.sh /path/to/DropLight   # install from a local copy of the source
#   curl -fsSL https://raw.githubusercontent.com/Guciolek/DropLight/main/install.sh | sudo bash
#   sudo ./install.sh --uninstall     # remove the service and the program (keeps config + cache)
#   sudo ./install.sh --uninstall --purge   # also remove config, cache and the 'droplight' user
#
# Options:
#   --source SRC     pip source: a local path or a git URL
#                    (default: this checkout if run from it, else git+https://github.com/Guciolek/DropLight.git)
#   --ref REF        git branch/tag when installing from git (default: main)
#   --port N         HTTP port of the panel/API (default: 8793)
#   --no-scenario    skip the optional song-scenario extras (librosa, yt-dlp)
#   --recognition    also install the recognition-by-sound extras (pyacoustid, shazamio)
#   --layers         also install PyTorch (CPU) + Demucs: songs split into drums / bass / vocals / other,
#                    a better part teacher and the verse model (about 1 GB on disk, needs 2 GB+ RAM)
#   --no-start       install everything but do not enable/start the service
#   --venv-only DIR  only create a virtualenv in DIR and pip install DropLight into it
#                    (no apt, no user, no systemd; does not need root; useful for testing)
#
# Running it again is safe: it updates the program and keeps your configuration.
set -euo pipefail

APP=droplight
PREFIX=/opt/droplight                 # virtualenv
CONF_DIR=/etc/droplight
CONF_FILE=$CONF_DIR/config.json
DATA_DIR=/var/lib/droplight           # home of the service user (scenario cache lives here)
UNIT=/etc/systemd/system/droplight.service
REPO_URL=https://github.com/Guciolek/DropLight.git

SOURCE=""
REF=main
PORT=8793
SCENARIO=1
RECOGNITION=0
LAYERS=0
START=1
UNINSTALL=0
PURGE=0
VENV_ONLY=""

say()  { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
    if [ -f "$0" ]; then awk 'NR > 1 && /^set -euo/ {exit} NR > 1' "$0" | sed 's/^# \{0,1\}//'; else echo "see https://github.com/Guciolek/DropLight"; fi
    exit "${1:-0}"
}

ORIG_ARGS=("$@")

while [ $# -gt 0 ]; do
    case "$1" in
        --source)      SOURCE=${2:?--source needs a value}; shift 2 ;;
        --ref)         REF=${2:?--ref needs a value}; shift 2 ;;
        --port)        PORT=${2:?--port needs a value}; shift 2 ;;
        --no-scenario) SCENARIO=0; shift ;;
        --recognition) RECOGNITION=1; shift ;;
        --layers)      LAYERS=1; shift ;;
        --no-start)    START=0; shift ;;
        --uninstall)   UNINSTALL=1; shift ;;
        --purge)       PURGE=1; shift ;;
        --venv-only)   VENV_ONLY=${2:?--venv-only needs a directory}; shift 2 ;;
        -h|--help)     usage 0 ;;
        -*)            warn "unknown option: $1"; usage 1 ;;
        *)             [ -d "$1" ] || die "not a directory: $1"; SOURCE=$1; shift ;;
    esac
done

EXTRAS=""
if [ "$SCENARIO" -eq 1 ] && [ "$RECOGNITION" -eq 1 ]; then EXTRAS="[scenario,recognition]"
elif [ "$SCENARIO" -eq 1 ]; then EXTRAS="[scenario]"
elif [ "$RECOGNITION" -eq 1 ]; then EXTRAS="[recognition]"
fi

case "$PORT" in ''|*[!0-9]*) die "--port must be a number" ;; esac

# ------------------------------------------------------------------ helpers
script_dir() {
    # Directory of this script when it is run from a file (not when piped into bash).
    local src=${BASH_SOURCE[0]:-}
    if [ -n "$src" ] && [ -f "$src" ]; then
        cd "$(dirname "$src")" && pwd
    fi
}

pick_source() {
    if [ -n "$SOURCE" ]; then
        printf '%s' "$SOURCE"
        return
    fi
    local d
    d=$(script_dir)
    if [ -n "$d" ] && [ -f "$d/pyproject.toml" ] && grep -q '^name = "droplight"' "$d/pyproject.toml"; then
        printf '%s' "$d"
    else
        printf 'git+%s@%s' "$REPO_URL" "$REF"
    fi
}

pip_spec() {
    # "path[extras]" for a directory, "droplight[extras] @ git+..." for a URL.
    local src=$1
    if [ -d "$src" ]; then
        printf '%s%s' "$(cd "$src" && pwd)" "$EXTRAS"
    else
        case "$src" in
            git+*) ;;
            http*://*.git|http*://*.git@*) src="git+$src" ;;
        esac
        printf '%s%s @ %s' "$APP" "$EXTRAS" "$src"
    fi
}

check_python() {
    command -v python3 >/dev/null || die "python3 not found"
    python3 - <<'EOF' || die "DropLight needs Python 3.11 or newer (found $(python3 -V 2>&1)). Use Debian 12 / Ubuntu 24.04 / Raspberry Pi OS Bookworm or newer, or the Docker image."
import sys
sys.exit(0 if sys.version_info >= (3, 11) else 1)
EOF
}

install_venv() {
    # $1 = virtualenv directory
    local venv=$1 spec
    spec=$(pip_spec "$(pick_source)")
    if [ ! -x "$venv/bin/python" ]; then
        say "Creating virtualenv $venv"
        python3 -m venv "$venv"
    fi
    say "Installing DropLight: $spec"
    "$venv/bin/python" -m pip install --quiet --upgrade pip wheel
    "$venv/bin/python" -m pip install --upgrade "$spec"
    if "$venv/bin/python" -c "import yt_dlp" 2>/dev/null; then
        # YouTube regularly breaks older yt-dlp releases (HTTP 403), so always take the newest one.
        say "Updating yt-dlp"
        "$venv/bin/python" -m pip install --quiet --upgrade "yt-dlp[default]"
    fi
    if [ "$LAYERS" -eq 1 ]; then
        say "Installing PyTorch (CPU) + Demucs for song layers"
        "$venv/bin/python" -m pip install --upgrade torch torchaudio --index-url https://download.pytorch.org/whl/cpu
        "$venv/bin/python" -m pip install --upgrade "demucs>=4"
    fi
    "$venv/bin/python" -m droplight --version
}

check_model() {
    # The AI model comes with the program; this checks it and downloads it when the file is missing or damaged.
    # $@ = how to run python (the service user, so that a downloaded model lands in its folder)
    "$@" -m droplight --check-model 2>/dev/null \
        || warn "no working AI model yet: DropLight starts anyway, follows the beat and keeps trying to download it"
}

primary_ip() {
    local ip=""
    if command -v ip >/dev/null; then
        ip=$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "src") {print $(i + 1); exit}}')
    fi
    if [ -z "$ip" ] && command -v hostname >/dev/null; then
        ip=$(hostname -I 2>/dev/null | awk '{print $1}')
    fi
    printf '%s' "${ip:-localhost}"
}

# ------------------------------------------------------------------ --venv-only (no root needed)
if [ -n "$VENV_ONLY" ]; then
    check_python
    install_venv "$VENV_ONLY"
    check_model "$VENV_ONLY/bin/python"
    say "Done. Run: $VENV_ONLY/bin/python -m droplight --config ./config.json --port $PORT"
    exit 0
fi

[ "$(id -u)" -eq 0 ] || die "please run as root: sudo bash $0 ${ORIG_ARGS[*]:-}"
command -v systemctl >/dev/null || die "systemd is required (or use the Docker image)"

# ------------------------------------------------------------------ uninstall
if [ "$UNINSTALL" -eq 1 ]; then
    say "Stopping and removing the service"
    systemctl disable --now droplight.service 2>/dev/null || true
    rm -f "$UNIT"
    systemctl daemon-reload
    say "Removing $PREFIX"
    rm -rf "$PREFIX"
    if [ "$PURGE" -eq 1 ]; then
        say "Removing $CONF_DIR, $DATA_DIR and the '$APP' user"
        rm -rf "$CONF_DIR" "$DATA_DIR"
        if id "$APP" >/dev/null 2>&1; then
            userdel "$APP" 2>/dev/null || warn "could not remove user $APP"
        fi
    else
        say "Kept $CONF_DIR (config) and $DATA_DIR (song cache). Use --uninstall --purge to remove them."
    fi
    say "DropLight uninstalled."
    exit 0
fi

# ------------------------------------------------------------------ install / update
command -v apt-get >/dev/null || die "this installer supports Debian-based systems (apt). Use Docker or pip elsewhere."

say "Installing system packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-dev build-essential \
    portaudio19-dev libasound2-dev alsa-utils ffmpeg libchromaprint-tools git curl ca-certificates \
    iproute2 >/dev/null
check_python

if ! id "$APP" >/dev/null 2>&1; then
    say "Creating system user '$APP'"
    useradd --system --home-dir "$DATA_DIR" --create-home --shell /usr/sbin/nologin "$APP"
fi
usermod -a -G audio "$APP"
install -d -o "$APP" -g "$APP" -m 0755 "$DATA_DIR"

install_venv "$PREFIX"

install -d -o "$APP" -g "$APP" -m 0755 "$CONF_DIR"
if [ ! -f "$CONF_FILE" ]; then
    say "Creating default config $CONF_FILE"
    # The engine writes the defaults itself on first start; do it now so the file exists for editing.
    runuser -u "$APP" -- env HOME="$DATA_DIR" "$PREFIX/bin/python" -c \
        "from droplight import config as c; c.save(c.default_config(), '$CONF_FILE')"
else
    say "Keeping existing config $CONF_FILE"
fi
chown "$APP:$APP" "$CONF_FILE"

say "Checking the AI model"
(cd "$DATA_DIR" && check_model runuser -u "$APP" -- env HOME="$DATA_DIR" "$PREFIX/bin/python")

say "Writing $UNIT"
cat > "$UNIT" <<EOF
[Unit]
Description=DropLight - light show for WLED that knows the song
Documentation=https://github.com/Guciolek/DropLight
After=network-online.target sound.target
Wants=network-online.target

[Service]
Type=simple
User=$APP
Group=$APP
SupplementaryGroups=audio
Environment=HOME=$DATA_DIR
Environment=PYTHONUNBUFFERED=1
WorkingDirectory=$DATA_DIR
ExecStart=$PREFIX/bin/python -m droplight --config $CONF_FILE --port $PORT
Restart=on-failure
RestartSec=5
Nice=-5
NoNewPrivileges=true
ProtectSystem=full
ProtectHome=true
PrivateTmp=true
ReadWritePaths=$CONF_DIR $DATA_DIR

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload

if [ "$START" -eq 1 ]; then
    say "Enabling and (re)starting the service"
    systemctl enable droplight.service >/dev/null
    systemctl restart droplight.service
    ok=0
    for _ in $(seq 1 30); do
        if command -v curl >/dev/null && curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
            ok=1; break
        fi
        if ! command -v curl >/dev/null && systemctl is-active --quiet droplight.service; then
            ok=1; break
        fi
        sleep 1
    done
    if [ "$ok" -ne 1 ]; then
        warn "the service did not answer yet. Check: journalctl -u droplight -n 50 --no-pager"
    fi
else
    say "Service installed but not started (--no-start). Start it with: systemctl enable --now droplight"
fi

cat <<EOF

  DropLight is installed.

  Open this address in a browser (phone or computer in the same network):

      http://$(primary_ip):$PORT/

  Then: Settings -> enter the address of your WLED and the number of LEDs -> Save -> Live -> big button.

  Config:   $CONF_FILE  (easier: use the Settings tab in the panel)
  Logs:     journalctl -u droplight -f
  Update:   run this installer again
  Remove:   sudo bash install.sh --uninstall

EOF
