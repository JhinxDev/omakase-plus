#!/usr/bin/env bash
set -euo pipefail

# Omakase Plus friend-friendly installer.
# Installs a prebuilt GHCR container setup (Bring Your Own Media software only).

DEFAULT_IMAGE="ghcr.io/jhinxdev/omakase-plus:latest"
DEFAULT_DIR="${HOME:-/tmp}/omakase-plus"
DEFAULT_PORT="8766"

INSTALL_DIR=""
PORT=""
BIND_ADDR=""
PUBLIC_URL=""
ALLOWED_HOSTS=""
MEDIA_PATH=""
IMAGE=""
WITH_PLEX="false"
AUTO_UPDATE=""
NON_INTERACTIVE="false"
NO_START="false"
DRY_RUN="false"
NEW_MASTER_KEY="false"
RESTORE_MASTER_KEY="false"

usage() {
  cat <<'EOF'
Omakase Plus Installer

Usage:
  install.sh [options]

Run it again for the same directory to change a setting. Your other settings stay. Only
compose.yaml is written anew.

Options:
  --dir PATH              Target installation directory (default: ~/omakase-plus)
  --port PORT             Host HTTP port to bind (default: 8766)
  --bind ADDR             Host bind IP (127.0.0.1 or 0.0.0.0; default: 127.0.0.1)
  --public-url URL        Public or LAN base URL (example: https://media.example.com)
  --allowed-hosts HOSTS   Comma-separated Host header allowlist
  --media-path PATH       Optional existing media folder on host (mounted read-only).
                          Use "none" to remove it again.
  --with-plex             Also include a local Plex Media Server container
  --auto-update           Enable nightly automatic container updates via Watchtower (default)
  --no-auto-update        Disable automatic container updates
  --image IMAGE           Container image reference (default: ghcr.io/jhinxdev/omakase-plus:latest)
  --restore-master-key    Take a missing master key from the old container
  --new-master-key        Create a new master key because the old one is lost. Saved connections
                          must then be entered again. An existing key is never replaced.
  --non-interactive       Accept flags/defaults without prompting
  --no-start              Write config files only; do not pull or start containers
  --dry-run               Print planned actions without writing files or starting containers
  -h, --help              Show this help message
EOF
}

fail() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

info() {
  printf '==> %s\n' "$*"
}

warn() {
  printf 'Warning: %s\n' "$*" >&2
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir)
      [[ $# -ge 2 ]] || fail "--dir requires a path."
      INSTALL_DIR="$2"
      shift 2
      ;;
    --port)
      [[ $# -ge 2 ]] || fail "--port requires a port number."
      PORT="$2"
      shift 2
      ;;
    --bind)
      [[ $# -ge 2 ]] || fail "--bind requires an address."
      BIND_ADDR="$2"
      shift 2
      ;;
    --public-url)
      [[ $# -ge 2 ]] || fail "--public-url requires a URL."
      PUBLIC_URL="$2"
      shift 2
      ;;
    --allowed-hosts)
      [[ $# -ge 2 ]] || fail "--allowed-hosts requires host names."
      ALLOWED_HOSTS="$2"
      shift 2
      ;;
    --media-path)
      [[ $# -ge 2 ]] || fail "--media-path requires a directory path."
      MEDIA_PATH="$2"
      shift 2
      ;;
    --with-plex)
      WITH_PLEX="true"
      shift
      ;;
    --auto-update)
      AUTO_UPDATE="true"
      shift
      ;;
    --no-auto-update)
      AUTO_UPDATE="false"
      shift
      ;;
    --image)
      [[ $# -ge 2 ]] || fail "--image requires an image reference."
      IMAGE="$2"
      shift 2
      ;;
    --non-interactive)
      NON_INTERACTIVE="true"
      shift
      ;;
    --no-start)
      NO_START="true"
      shift
      ;;
    --dry-run)
      DRY_RUN="true"
      shift
      ;;
    --new-master-key)
      NEW_MASTER_KEY="true"
      shift
      ;;
    --restore-master-key)
      RESTORE_MASTER_KEY="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      fail "Unknown option: $1 (run with --help for usage)"
      ;;
  esac
done

# /dev/tty also looks readable without a terminal. Only opening it tells.
has_terminal() {
  { : < /dev/tty; } 2>/dev/null
}

prompt_input() {
  local prompt_text="$1"
  local default_val="$2"
  local reply=""

  if [[ "$NON_INTERACTIVE" == "true" ]]; then
    printf '%s' "$default_val"
    return 0
  fi

  if [[ -t 0 ]]; then
    printf '%s [%s]: ' "$prompt_text" "$default_val" >&2
    IFS= read -r reply || true
  elif has_terminal; then
    printf '%s [%s]: ' "$prompt_text" "$default_val" >&2
    IFS= read -r reply < /dev/tty || true
  else
    printf '%s' "$default_val"
    return 0
  fi

  if [[ -z "$reply" ]]; then
    printf '%s' "$default_val"
  else
    printf '%s' "$reply"
  fi
}

detect_lan_ip() {
  local detected=""
  if command -v ip >/dev/null 2>&1; then
    detected="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}' || true)"
  fi
  if [[ -z "$detected" ]] && command -v hostname >/dev/null 2>&1; then
    detected="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
  fi
  printf '%s' "$detected"
}

validate_port() {
  local p="$1"
  [[ "$p" =~ ^[0-9]+$ ]] && (( p >= 1 && p <= 65535 )) || fail "Invalid port: $p"
}

# Print a new key, or nothing when no tool on this computer can create one.
generate_master_key() {
  local python
  if command -v openssl >/dev/null 2>&1 && openssl rand -hex 32; then
    return 0
  fi
  for python in python3 python; do
    if command -v "$python" >/dev/null 2>&1 \
      && "$python" -c 'import secrets; print(secrets.token_hex(32))'; then
      return 0
    fi
  done
  if [[ -r /dev/urandom ]] && command -v od >/dev/null 2>&1; then
    od -An -tx1 -N32 /dev/urandom | tr -d ' \n'
  fi
}

# An env file without the byte order mark and line endings that some editors add. LC_ALL=C reads
# it byte by byte, so that a character from another encoding cannot hide a line.
env_lines() {
  LC_ALL=C sed $'1s/^\xef\xbb\xbf//; s/\r$//' "$1"
}

# Print the value Docker Compose reads for a setting, or nothing. Compose accepts "export",
# spaces, quotes and a colon, and the last line for a setting counts.
env_value() {
  local file="$1" name="$2" value
  [[ -f "$file" ]] || return 0
  value="$(env_lines "$file" \
    | LC_ALL=C sed -n -E "s/^[[:space:]]*(export[[:space:]]+)?${name}[[:space:]]*[=:][[:space:]]*//p" \
    | tail -n 1)"
  case "$value" in
    \"*) value="${value#\"}"; value="${value%%\"*}" ;;
    \'*) value="$(printf '%s' "$value" | LC_ALL=C sed -E "s/^'(([^'\\\\]|\\\\.)*)'.*\$/\\1/; s/\\\\'/'/g")" ;;
    *) value="${value%% #*}"; value="${value%"${value##*[![:space:]]}"}" ;;
  esac
  printf '%s' "$value"
}

# Whether the installer started this container with its last compose.yaml.
in_compose() {
  LC_ALL=C grep -q -E "^    container_name: $1[[:space:]]*$" "$INSTALL_DIR/compose.yaml" 2>/dev/null
}

# Ask Docker about a container. Prints nothing when there is no Docker or no such container.
ask_container() {
  docker inspect "$1" --format "$2" 2>/dev/null || true
}

# Whether Docker is installed, but not running or not open to this user.
docker_is_silent() {
  command -v docker >/dev/null 2>&1 && ! docker ps >/dev/null 2>&1
}

# Whether this user may enter (x) or change (w) a folder: may RIGHT FOLDER. If the folder does not
# exist, the nearest one above it counts.
may() {
  local folder="$2"
  while [[ "$folder" == */* ]]; do
    if [[ -e "$folder" ]]; then
      test "-$1" "$folder"
      return
    fi
    folder="${folder%/*}"
    folder="${folder:-/}"
  done
}

# Whether the installer runs with sudo. The commands it prints need it then too.
with_sudo() {
  [[ -n "${SUDO_USER:-}" && "$(id -u 2>/dev/null)" == "0" ]]
}

# Whether the installer needs sudo for a folder.
needs_sudo() {
  with_sudo || ! may x "$1" || ! may w "$1"
}

# Print the command that runs the installer again: again FOLDER [OPTION] [sudo]
again() {
  local shell="bash"
  if [[ "${3:-}" == "sudo" ]] || needs_sudo "$1"; then
    shell="sudo bash"
  fi
  printf 'curl -fsSL https://omakase-plus.jhinx.dev/install.sh | %s -s -- --dir %q%s' "$shell" "$1" "${2:+ $2}"
}

# A printed command holds only the folder and one option, so each message with one says this too.
OTHER_OPTIONS="If you used other options, such as --port, add them to the command."

# Say how to get the key back. $1 is what shows that this is not a new installation: a file, or
# "container" when the old container still has the key.
stop_without_master_key() {
  local found="$1" problem="is missing" settings="" folder
  if [[ -e "$SECRETS_FILE" ]]; then
    problem="has no OMAKASE_PLUS_MASTER_KEY"
  fi
  if [[ ! -e "$ENV_FILE" ]]; then
    settings="The hidden file .env.local with your settings is missing here too. Put it back first, or the
port, address, media folder and data folder start from their defaults.

"
  fi
  if [[ "$found" == "container" ]]; then
    folder="$(ask_container "$CONTAINER" '{{index .Config.Labels "com.docker.compose.project.working_dir"}}')"
    cat <<EOF
Error: The master key is missing here, but the container $CONTAINER still has one. Nothing was changed.

  Container : installed from ${folder:-an unknown folder}
  Key file  : $SECRETS_FILE ($problem)

EOF
    if [[ -n "$folder" && "$folder" != "$INSTALL_DIR" && ! "$folder" -ef "$INSTALL_DIR" ]]; then
      cat <<EOF
If you meant that installation, run the installer again for its folder:
  $(again "$folder")

EOF
    fi
    cat <<EOF
${settings}To use its key here, let the installer put it into the key file:
  $(again "$INSTALL_DIR" --restore-master-key)

To start over with a new key, delete the old container first. Its copy of the key is then gone:
  $(with_sudo && printf 'sudo ')docker rm -f $CONTAINER
  $(again "$INSTALL_DIR" --new-master-key)

$OTHER_OPTIONS
EOF
  else
    cat <<EOF
Error: The master key of this installation is missing. Nothing was changed.

  Found    : $found
  Key file : $SECRETS_FILE ($problem)

Omakase encrypted your saved connections with that key. A new key cannot read them.

${settings}If you still have the old key, put its OMAKASE_PLUS_MASTER_KEY line back into the key file and
run the installer again. The line is in the hidden file .env.local.secrets of an earlier install
folder or a backup.

EOF
    if docker_is_silent; then
      cat <<EOF
Docker does not answer. If the old container still exists, it also has the key. Start Docker and
let the installer put the key back:
  $(again "$INSTALL_DIR" --restore-master-key)
EOF
      if ! needs_sudo "$INSTALL_DIR" && [[ "$(id -u 2>/dev/null)" != "0" ]]; then
        printf 'If only root may use Docker here, write "sudo bash" instead of "bash" in that command.\n'
      fi
      printf '\n'
    fi
    cat <<EOF
If the old key is lost, or nothing was ever saved here, create a new one:
  $(again "$INSTALL_DIR" --new-master-key)
Your library, history and ratings stay. Afterwards every account opens Settings > Connections
once, clears the settings that cannot be read, and enters its connections again.

$OTHER_OPTIONS
EOF
  fi
  exit 1
} >&2

stop_without_docker() {
  if [[ "$(id -u 2>/dev/null)" == "0" ]]; then
    fail "Docker does not answer. Nothing was changed. Start Docker and run the installer again."
  fi
  fail "Docker does not answer. Nothing was changed. Start Docker and run the installer again.
If only root may use Docker here, use this command:
  $(again "$INSTALL_DIR" "${1:-}" sudo)
$OTHER_OPTIONS"
}

stop_without_access() {
  fail "Cannot read $1. Run the installer as the user who installed Omakase Plus, or with sudo:
  $(again "$INSTALL_DIR" "" sudo)
$OTHER_OPTIONS"
}

extract_host_from_url() {
  local url="$1"
  local without_scheme="${url#http://}"
  without_scheme="${without_scheme#https://}"
  local authority="${without_scheme%%/*}"
  printf '%s' "${authority%%:*}"
}

if [[ "$NON_INTERACTIVE" != "true" ]] && { [[ -t 0 ]] || has_terminal; }; then
  printf '\nOmakase Plus quick setup (Bring Your Own Media, software only)\n\n'
fi

if [[ -z "$INSTALL_DIR" ]]; then
  INSTALL_DIR="$(prompt_input 'Install directory' "$DEFAULT_DIR")"
fi

case "$INSTALL_DIR" in
  /* | [A-Za-z]:*) ;;
  .) INSTALL_DIR="$PWD" ;;
  *) INSTALL_DIR="$PWD/${INSTALL_DIR#./}" ;;
esac
INSTALL_DIR="${INSTALL_DIR%/}"

ENV_FILE="$INSTALL_DIR/.env.local"
SECRETS_FILE="$INSTALL_DIR/.env.local.secrets"
may x "$INSTALL_DIR" || stop_without_access "$INSTALL_DIR"
for file in "$ENV_FILE" "$SECRETS_FILE"; do
  [[ ! -e "$file" || -r "$file" ]] || stop_without_access "$file"
done

# Print what .env.local says about a setting.
saved() {
  env_value "$ENV_FILE" "$1"
}

# Print the folder on this computer that a path in .env.local means.
host_folder() {
  case "$1" in
    /* | [A-Za-z]:*) printf '%s' "$1" ;;
    '~/'* | '$HOME/'* | '${HOME}/'*) printf '%s' "${HOME:-}/${1#*/}" ;;
    *) printf '%s' "$INSTALL_DIR/${1#./}" ;;
  esac
}

DATA_PATH="$(saved OMAKASE_DATA_PATH)"
DATA_PATH="${DATA_PATH:-./data}"
DATA_DIR="$(host_folder "$DATA_PATH")"
DATABASE="$DATA_DIR/omakase-plus.db"

# Whether a path from .env.local is inside the install folder. Folders elsewhere are left alone:
# creating one could hide a missing drive.
is_inside() {
  case "$1" in *'$'* | *..*) return 1 ;; esac
  [[ "$(host_folder "$1")" == "$INSTALL_DIR"/* ]]
}

# The container that Compose replaces, together with its copy of the key. Compose finds it by these
# labels and not by its name. The source install in the README, for example, uses another name.
PROJECT="$(saved COMPOSE_PROJECT_NAME)"
CONTAINER="$(docker ps -a --format '{{.Names}}' \
  --filter "label=com.docker.compose.project=${PROJECT:-omakase-plus}" \
  --filter label=com.docker.compose.service=omakase-plus \
  --filter label=com.docker.compose.oneoff=False 2>/dev/null | head -n 1 || true)"
CONTAINER="${CONTAINER:-omakase-plus}"

MASTER_KEY="$(env_value "$SECRETS_FILE" OMAKASE_PLUS_MASTER_KEY)"
CONTAINER_KEY="$(ask_container "$CONTAINER" '{{range .Config.Env}}{{println .}}{{end}}' \
  | LC_ALL=C sed -n 's/^OMAKASE_PLUS_MASTER_KEY=//p' | tail -n 1)"

# The installer writes the key before its other files, so one of them without a key means that the
# key got lost. This also covers a database on a drive that is not connected right now.
if [[ "$RESTORE_MASTER_KEY" == "true" ]]; then
  if [[ -z "$CONTAINER_KEY" ]] && docker_is_silent; then
    stop_without_docker --restore-master-key
  elif [[ -z "$MASTER_KEY$CONTAINER_KEY" ]]; then
    fail "Found no container $CONTAINER with a master key. Nothing was changed."
  elif [[ -n "$MASTER_KEY" && -n "$CONTAINER_KEY" && "$MASTER_KEY" != "$CONTAINER_KEY" ]]; then
    fail "$SECRETS_FILE already has another master key. Nothing was changed. To use the key of the container $CONTAINER, put # in front of the OMAKASE_PLUS_MASTER_KEY line in that file and run the same command again."
  fi
elif [[ -z "$MASTER_KEY" && -n "$CONTAINER_KEY" ]]; then
  stop_without_master_key container
elif [[ -z "$MASTER_KEY" && "$NEW_MASTER_KEY" != "true" ]]; then
  if [[ -s "$DATABASE" ]]; then
    stop_without_master_key "$DATABASE"
  elif [[ -s "$ENV_FILE" ]]; then
    stop_without_master_key "$ENV_FILE"
  elif in_compose omakase-plus; then
    stop_without_master_key "$INSTALL_DIR/compose.yaml"
  fi
fi

if [[ "$NO_START" != "true" && "$DRY_RUN" != "true" ]]; then
  command -v docker >/dev/null 2>&1 || fail "Docker is required. Install Docker Engine first: https://docs.docker.com/engine/install/"
  docker compose version >/dev/null 2>&1 || fail "Docker Compose plugin is required ('docker compose version' failed)."
  if docker_is_silent; then
    stop_without_docker
  fi
fi

# Answers from an earlier run stay unless you give another one.
if [[ ! -e "$ENV_FILE" ]] \
  && { [[ -s "$DATABASE" || -n "$MASTER_KEY$CONTAINER_KEY" ]] || in_compose omakase-plus; }; then
  warn "The settings file $ENV_FILE is missing. Port, address, media folder and data folder start from their defaults."
fi
SAVED_IMAGE="$(saved OMAKASE_IMAGE)"
IMAGE="${IMAGE:-${SAVED_IMAGE:-$DEFAULT_IMAGE}}"

SAVED_PORT="$(saved OMAKASE_PORT)"
if [[ -z "$PORT" ]]; then
  if [[ ! "$SAVED_PORT" =~ ^[0-9]*$ ]]; then
    fail "Cannot use OMAKASE_PORT=$SAVED_PORT from $ENV_FILE. Give the port with --port."
  fi
  PORT="$(prompt_input 'HTTP port' "${SAVED_PORT:-$DEFAULT_PORT}")"
fi
validate_port "$PORT"

# An http address with the port of this installation leads straight to it, so it follows that port.
SAVED_BIND="$(saved OMAKASE_BIND_ADDRESS)"
SAVED_BIND="${SAVED_BIND:-127.0.0.1}"
SAVED_URL="$(saved OMAKASE_PLUS_URL)"
STRAIGHT="false"
url_pattern='^(http://[^/]*):([0-9]+)(/.*)?$'
if [[ "$SAVED_URL" =~ $url_pattern && "${BASH_REMATCH[2]}" == "${SAVED_PORT:-$DEFAULT_PORT}" ]]; then
  STRAIGHT="true"
  SAVED_URL="${BASH_REMATCH[1]}:$PORT${BASH_REMATCH[3]:-}"
fi

if [[ -z "$BIND_ADDR" && -z "$PUBLIC_URL" ]]; then
  mode_choice="1"
  mode_range="1-3"
  if [[ -n "$SAVED_URL" ]]; then
    mode_choice="4"
    mode_range="1-4"
  fi
  if [[ "$NON_INTERACTIVE" != "true" ]]; then
    printf 'Access mode:\n' >&2
    printf '  1) This computer only (127.0.0.1)\n' >&2
    printf '  2) Home network / LAN (0.0.0.0)\n' >&2
    printf '  3) Custom HTTPS domain behind a reverse proxy\n' >&2
    if [[ -n "$SAVED_URL" ]]; then
      printf '  4) Keep the current address (%s)\n' "$SAVED_URL" >&2
    fi
    mode_choice="$(prompt_input "Choose access mode ($mode_range)" "$mode_choice")"
  fi
  case "$mode_choice" in
    1)
      BIND_ADDR="127.0.0.1"
      PUBLIC_URL="http://127.0.0.1:${PORT}"
      ;;
    2)
      BIND_ADDR="0.0.0.0"
      lan_ip="$(detect_lan_ip)"
      default_lan_url="http://${lan_ip:-localhost}:${PORT}"
      PUBLIC_URL="$(prompt_input 'LAN base URL (used for links & Apple TV/iOS pairing)' "$default_lan_url")"
      ;;
    3)
      BIND_ADDR="$SAVED_BIND"
      PUBLIC_URL="$(prompt_input 'Public HTTPS URL (example: https://omakase.example.com)' 'https://omakase.example.com')"
      ;;
    4)
      [[ -n "$SAVED_URL" ]] || fail "Invalid access choice: $mode_choice"
      BIND_ADDR="$SAVED_BIND"
      PUBLIC_URL="$SAVED_URL"
      ;;
    *)
      fail "Invalid access choice: $mode_choice"
      ;;
  esac
fi

BIND_ADDR="${BIND_ADDR:-$SAVED_BIND}"
if [[ -z "$PUBLIC_URL" ]]; then
  # Another bind address changes where a straight address leads. A domain stays the same.
  if [[ -n "$SAVED_URL" && ( "$STRAIGHT" == "false" || "$BIND_ADDR" == "$SAVED_BIND" ) ]]; then
    PUBLIC_URL="$SAVED_URL"
  elif [[ "$BIND_ADDR" == "0.0.0.0" ]]; then
    lan_ip="$(detect_lan_ip)"
    PUBLIC_URL="http://${lan_ip:-127.0.0.1}:${PORT}"
  else
    PUBLIC_URL="http://${BIND_ADDR}:${PORT}"
  fi
fi

SECURE_COOKIES=""
SAVED_HOSTS="$(saved OMAKASE_ALLOWED_HOSTS)"
if [[ "$PUBLIC_URL" == "$SAVED_URL" ]]; then
  SECURE_COOKIES="$(saved OMAKASE_SESSION_COOKIE_SECURE)"
  ALLOWED_HOSTS="${ALLOWED_HOSTS:-$SAVED_HOSTS}"
fi
if [[ -z "$SECURE_COOKIES" ]]; then
  SECURE_COOKIES="false"
  if [[ "$PUBLIC_URL" == https://* ]]; then
    SECURE_COOKIES="true"
  fi
fi
if [[ -z "$ALLOWED_HOSTS" ]]; then
  ALLOWED_HOSTS="${SAVED_HOSTS:-localhost,127.0.0.1}"
  url_host="$(extract_host_from_url "$PUBLIC_URL")"
  case ",${ALLOWED_HOSTS// /}," in
    *",$url_host,"*) ;;
    *) ALLOWED_HOSTS="$ALLOWED_HOSTS,$url_host" ;;
  esac
fi

if [[ -z "$MEDIA_PATH" ]]; then
  SAVED_MEDIA="$(saved OMAKASE_IMPORT_PATH)"
  if [[ -n "$SAVED_MEDIA" ]]; then
    MEDIA_PATH="$(prompt_input 'Existing media folder on this host ("none" for app-only or Plex/cloud)' "$SAVED_MEDIA")"
  else
    MEDIA_PATH="$(prompt_input 'Existing media folder on this host (leave blank for app-only or Plex/cloud)' '')"
  fi
fi
if [[ "$MEDIA_PATH" == "none" ]]; then
  MEDIA_PATH=""
fi

if [[ "$WITH_PLEX" == "false" ]]; then
  plex_default="N"
  if in_compose omakase-plex; then
    plex_default="Y"
  fi
  plex_reply="$(prompt_input 'Also include a bundled Plex container? (y/n)' "$plex_default")"
  case "$plex_reply" in
    y|Y|yes|YES) WITH_PLEX="true" ;;
    *) WITH_PLEX="false" ;;
  esac
fi

if [[ -z "$AUTO_UPDATE" ]]; then
  update_default="Y"
  if in_compose omakase-plus && ! in_compose omakase-watchtower; then
    update_default="N"
  fi
  update_reply="$(prompt_input 'Enable automatic nightly updates for Omakase Plus? (y/n)' "$update_default")"
  case "$update_reply" in
    n|N|no|NO) AUTO_UPDATE="false" ;;
    *) AUTO_UPDATE="true" ;;
  esac
fi

HOST_UID="$(id -u 2>/dev/null || printf '1000')"
HOST_GID="$(id -g 2>/dev/null || printf '1000')"
PUID="$HOST_UID"
PGID="$HOST_GID"
if [[ "$HOST_UID" == "0" ]]; then
  PUID="1000"
  PGID="1000"
fi
# The data of an installation belongs to its first user, so that user stays. Only user 0, which
# early versions saved when run as root, becomes 1000 where the data folder gets its owner below.
SAVED_PUID="$(saved OMAKASE_PUID)"
if [[ "$SAVED_PUID" =~ ^[0-9]+$ ]] \
  && { [[ "$HOST_UID" == "0" || -s "$DATABASE" ]] || in_compose omakase-plus; } \
  && { [[ "$HOST_UID" != "0" || "$SAVED_PUID" != "0" ]] || ! is_inside "$DATA_PATH"; }; then
  PUID="$SAVED_PUID"
  PGID="$(saved OMAKASE_PGID)"
  PGID="${PGID:-$PUID}"
fi
if [[ "$HOST_UID" == "0" ]]; then
  info "Running as root; configuring Omakase Plus container as UID/GID $PUID:$PGID."
fi

USE_MEDIA_MOUNTS="false"
if [[ -n "$MEDIA_PATH" || "$WITH_PLEX" == "true" ]]; then
  USE_MEDIA_MOUNTS="true"
fi

if [[ "$DRY_RUN" == "true" ]]; then
  master_key_plan="create a new one"
  if [[ -n "$MASTER_KEY" ]]; then
    master_key_plan="keep the existing one"
  elif [[ -n "$CONTAINER_KEY" ]]; then
    master_key_plan="take the one of the old container"
  fi
  info "Dry run summary (no files written, no containers started):"
  printf '  Install directory : %s\n' "$INSTALL_DIR"
  printf '  Image             : %s\n' "$IMAGE"
  printf '  Bind & port       : %s:%s\n' "$BIND_ADDR" "$PORT"
  printf '  Public URL        : %s\n' "$PUBLIC_URL"
  printf '  Allowed hosts     : %s\n' "$ALLOWED_HOSTS"
  printf '  Media folder      : %s\n' "${MEDIA_PATH:-none (app-only)}"
  printf '  Bundled Plex      : %s\n' "$WITH_PLEX"
  printf '  Auto updates      : %s\n' "$AUTO_UPDATE"
  printf '  Master key        : %s\n' "$master_key_plan"
  exit 0
fi

NEW_KEY=""
if [[ -z "$MASTER_KEY" && -z "$CONTAINER_KEY" ]]; then
  NEW_KEY="$(generate_master_key 2>/dev/null | tr -d '\r\n' || true)"
  if [[ ! "$NEW_KEY" =~ ^[0-9a-f]{64}$ ]]; then
    fail "Cannot create a master key (needs openssl, python3, or /dev/urandom). Nothing was changed."
  fi
fi
if [[ "$NO_START" == "true" ]] && docker_is_silent; then
  warn "Docker does not answer. If a container of an earlier installation has another master key, starting Omakase replaces it and that key is gone."
fi

# Create a folder that the container uses, if it is inside the install folder.
prepare_folder() {
  local folder
  is_inside "$1" || return 0
  folder="$(host_folder "$1")"
  mkdir -p "$folder"
  if [[ "$HOST_UID" == "0" && "${2:-}" != "read-only" ]]; then
    chown -R "${PUID}:${PGID}" "$folder"
  fi
}

info "Preparing workspace in $INSTALL_DIR"
mkdir -p "$INSTALL_DIR"
prepare_folder "$DATA_PATH"
LIBRARY_PATH="$(saved OMAKASE_LIBRARY_PATH)"
if [[ "$USE_MEDIA_MOUNTS" == "true" ]]; then
  prepare_folder "${LIBRARY_PATH:-./library}"
  prepare_folder "${MEDIA_PATH:-./library}" read-only
  if [[ "$WITH_PLEX" == "true" ]]; then
    prepare_folder ./plex/config
    prepare_folder ./plex/transcode
  fi
fi

# Add a line to the key file, so that everything else in it stays.
add_secret() {
  if [[ -s "$SECRETS_FILE" && -n "$(tail -c 1 "$SECRETS_FILE")" ]]; then
    printf '\n' >> "$SECRETS_FILE"
  fi
  printf '%s\n' "$1" >> "$SECRETS_FILE"
}

# Print the line for the key of the container. Quotes keep Compose from changing a key of your own.
container_key_line() {
  case "$CONTAINER_KEY" in
    *[!A-Za-z0-9._-]*)
      printf "OMAKASE_PLUS_MASTER_KEY='%s'" \
        "$(printf '%s' "$CONTAINER_KEY" | LC_ALL=C sed "s/'/\\\\'/g")"
      ;;
    *) printf 'OMAKASE_PLUS_MASTER_KEY=%s' "$CONTAINER_KEY" ;;
  esac
}

if [[ -n "$MASTER_KEY" ]]; then
  info "Preserving existing OMAKASE_PLUS_MASTER_KEY in $SECRETS_FILE"
  # Starting Omakase replaces the old container, which may have the only copy of another key.
  if [[ -n "$CONTAINER_KEY" && "$CONTAINER_KEY" != "$MASTER_KEY" \
    && $'\n'"$(env_lines "$SECRETS_FILE")"$'\n' != *$'\n'"# $(container_key_line)"$'\n'* ]]; then
    add_secret "# The container $CONTAINER used this key until $(date +%Y-%m-%d). To use it again, put # in front of the other key and remove the # below."
    add_secret "# $(container_key_line)"
    warn "The container $CONTAINER used another master key. It is saved as a comment in $SECRETS_FILE, in case your saved connections cannot be read now."
  fi
else
  umask 077
  if [[ -n "$CONTAINER_KEY" ]]; then
    add_secret "$(container_key_line)"
    info "Put the master key of the old container into $SECRETS_FILE"
  else
    add_secret "OMAKASE_PLUS_MASTER_KEY=$NEW_KEY"
    info "Generated new OMAKASE_PLUS_MASTER_KEY in $SECRETS_FILE"
  fi
  if [[ -n "$NEW_KEY" && -s "$DATABASE" ]]; then
    warn "Settings saved with the old key cannot be read. Every account opens Settings > Connections once, clears them and enters its connections again."
    if [[ "$IMAGE" != "$DEFAULT_IMAGE" ]]; then
      warn "Versions up to 1.0.12 cannot open that page with a new key. Your image is $IMAGE. If the page fails, run the installer again with --image $DEFAULT_IMAGE."
    fi
  fi
fi
if ! chmod 600 "$SECRETS_FILE" 2>/dev/null; then
  warn "Could not limit $SECRETS_FILE to its owner. Other users of this computer may be able to read it."
fi

# These lines are written anew with the answers above. Every other line stays, such as a moved
# data folder or access to services on your own network. They come first, because a setting can use
# the ones before it.
ENV_TITLE='# Omakase Plus configuration (keep secrets in .env.local.secrets)'
MANAGED='OMAKASE_(IMAGE|PUID|PGID|BIND_ADDRESS|PORT|PLUS_URL|ALLOWED_HOSTS|SESSION_COOKIE_SECURE|IMPORT_PATH)'
if [[ -f "$ENV_FILE" ]]; then
  OTHER_SETTINGS="$(env_lines "$ENV_FILE" \
    | LC_ALL=C grep -v -E "^[[:space:]]*(export[[:space:]]+)?${MANAGED}[[:space:]]*[=:]" \
    | LC_ALL=C grep -v -F -x "$ENV_TITLE" || true)"
else
  OTHER_SETTINGS="OMAKASE_PLUS_WEB_PLAYER_ENABLED=true
# Set to true when connecting Seerr, Prowlarr, Sonarr, or Radarr on a LAN IP.
OMAKASE_ALLOW_PRIVATE_CATALOG_URLS=false
OMAKASE_DATA_PATH=./data
TZ=${TZ:-Etc/UTC}"
fi
if [[ "$USE_MEDIA_MOUNTS" == "true" && -z "$LIBRARY_PATH" ]]; then
  OTHER_SETTINGS="$OTHER_SETTINGS
OMAKASE_LIBRARY_PATH=./library"
fi

cat > "$ENV_FILE" <<EOF
$ENV_TITLE
$OTHER_SETTINGS
OMAKASE_IMAGE=$IMAGE
OMAKASE_PUID=$PUID
OMAKASE_PGID=$PGID
OMAKASE_BIND_ADDRESS=$BIND_ADDR
OMAKASE_PORT=$PORT
OMAKASE_PLUS_URL=$PUBLIC_URL
OMAKASE_ALLOWED_HOSTS=$ALLOWED_HOSTS
OMAKASE_SESSION_COOKIE_SECURE=$SECURE_COOKIES
EOF

if [[ "$USE_MEDIA_MOUNTS" == "true" ]]; then
  printf 'OMAKASE_IMPORT_PATH=%s\n' "${MEDIA_PATH:-./library}" >> "$ENV_FILE"
fi

COMPOSE_FILE="$INSTALL_DIR/compose.yaml"
cat > "$COMPOSE_FILE" <<'EOF'
name: omakase-plus

services:
  omakase-plus:
    container_name: omakase-plus
    image: ${OMAKASE_IMAGE:-ghcr.io/jhinxdev/omakase-plus:latest}
    restart: unless-stopped
    user: "${OMAKASE_PUID:-1000}:${OMAKASE_PGID:-1000}"
    ports:
      - "${OMAKASE_BIND_ADDRESS:-127.0.0.1}:${OMAKASE_PORT:-8766}:8765"
    env_file:
      - path: ./.env.local.secrets
        required: true
    environment:
      OMAKASE_ENV: production
      OMAKASE_PLUS_PRIVATE: "true"
      OMAKASE_PLUS_WEB_PLAYER_ENABLED: ${OMAKASE_PLUS_WEB_PLAYER_ENABLED:-true}
      OMAKASE_PLUS_URL: ${OMAKASE_PLUS_URL:-http://127.0.0.1:8766}
      OMAKASE_ALLOWED_HOSTS: ${OMAKASE_ALLOWED_HOSTS:-localhost,127.0.0.1}
      OMAKASE_SESSION_COOKIE_SECURE: ${OMAKASE_SESSION_COOKIE_SECURE:-false}
      OMAKASE_ALLOW_PRIVATE_LLM_URLS: ${OMAKASE_ALLOW_PRIVATE_LLM_URLS:-false}
      OMAKASE_ALLOW_PRIVATE_CATALOG_URLS: ${OMAKASE_ALLOW_PRIVATE_CATALOG_URLS:-false}
      OMAKASE_DATA_DIR: /home/omakase/data
      OMAKASE_ACQUISITION_MODE: import-only
      OMAKASE_VPN_MODE: none
      TZ: ${TZ:-Etc/UTC}
EOF

if [[ "$USE_MEDIA_MOUNTS" == "true" ]]; then
  cat >> "$COMPOSE_FILE" <<'EOF'
      OMAKASE_IMPORT_ROOT: /media/import
      OMAKASE_LIBRARY_ROOT: /media/library
    volumes:
      - type: bind
        source: ${OMAKASE_DATA_PATH:-./data}
        target: /home/omakase/data
      - type: bind
        source: ${OMAKASE_IMPORT_PATH}
        target: /media/import
        read_only: true
      - type: bind
        source: ${OMAKASE_LIBRARY_PATH:-./library}
        target: /media/library
EOF
else
  cat >> "$COMPOSE_FILE" <<'EOF'
    volumes:
      - type: bind
        source: ${OMAKASE_DATA_PATH:-./data}
        target: /home/omakase/data
EOF
fi

cat >> "$COMPOSE_FILE" <<'EOF'
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    healthcheck:
      test:
        - CMD
        - python
        - -c
        - >-
          import urllib.request;
          urllib.request.urlopen('http://127.0.0.1:8765/plus/health', timeout=4).read()
      interval: 30s
      timeout: 5s
      start_period: 15s
      retries: 3
EOF

if [[ "$AUTO_UPDATE" == "true" ]]; then
  cat >> "$COMPOSE_FILE" <<'EOF'
    labels:
      - "com.centurylinklabs.watchtower.enable=true"
EOF
fi

if [[ "$WITH_PLEX" == "true" ]]; then
  cat >> "$COMPOSE_FILE" <<'EOF'

  plex:
    container_name: omakase-plex
    image: plexinc/pms-docker:${PLEX_IMAGE_TAG:-1.43.2.10687-563d026ea}
    restart: unless-stopped
    ports:
      - "${OMAKASE_BIND_ADDRESS:-127.0.0.1}:32400:32400/tcp"
    environment:
      TZ: ${TZ:-Etc/UTC}
      PLEX_UID: ${OMAKASE_PUID:-1000}
      PLEX_GID: ${OMAKASE_PGID:-1000}
    volumes:
      - type: bind
        source: ./plex/config
        target: /config
      - type: bind
        source: ./plex/transcode
        target: /transcode
      - type: bind
        source: ${OMAKASE_LIBRARY_PATH:-./library}
        target: /data
        read_only: true
EOF
fi

if [[ "$AUTO_UPDATE" == "true" ]]; then
  cat >> "$COMPOSE_FILE" <<'EOF'

  watchtower:
    container_name: omakase-watchtower
    image: nickfedor/watchtower:latest
    restart: unless-stopped
    environment:
      WATCHTOWER_LABEL_ENABLE: "true"
      WATCHTOWER_CLEANUP: "true"
      WATCHTOWER_SCHEDULE: "0 0 4 * * *"
      TZ: ${TZ:-Etc/UTC}
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
EOF
fi

# Docker needs sudo afterwards when it needed it now.
docker_command="docker compose --env-file .env.local"
if with_sudo; then
  docker_command="sudo $docker_command"
fi

if [[ "$NO_START" == "true" ]]; then
  info "Wrote $COMPOSE_FILE, $ENV_FILE, and $SECRETS_FILE (--no-start enabled)."
  printf 'Start later with:\n  cd %q && %s up -d\n' "$INSTALL_DIR" "$docker_command"
  exit 0
fi

cd "$INSTALL_DIR"
info "Validating Compose configuration"
docker compose --env-file .env.local config --quiet

info "Pulling prebuilt image ($IMAGE)"
docker compose --env-file .env.local pull

info "Starting Omakase Plus"
docker compose --env-file .env.local up -d

info "Waiting for container healthcheck"
healthy="false"
for _ in $(seq 1 30); do
  status="$(docker inspect omakase-plus --format '{{.State.Health.Status}}' 2>/dev/null || printf 'starting')"
  if [[ "$status" == "healthy" ]]; then
    healthy="true"
    break
  fi
  sleep 2
done

if [[ "$healthy" != "true" ]]; then
  warn "Container did not become healthy within 60s (last status: ${status:-unknown})."
  warn "Check logs with: cd $(printf '%q' "$INSTALL_DIR") && $docker_command logs --tail=50"
  exit 1
fi

printf '\nOmakase Plus is running!\n\n'
printf '  Web UI      : %s/plus\n' "${PUBLIC_URL%/}"
printf '  Directory   : %s\n' "$INSTALL_DIR"
printf '  Secrets     : %s (back up with %s)\n' "$SECRETS_FILE" "$DATA_DIR"
printf '  Auto updates: %s\n' "$( [[ "$AUTO_UPDATE" == "true" ]] && printf 'enabled (nightly via Watchtower)' || printf 'disabled' )"
printf '  Update      : cd %q && %s pull && %s up -d\n' "$INSTALL_DIR" "$docker_command" "$docker_command"
if [[ "$AUTO_UPDATE" != "true" ]] && docker container inspect omakase-watchtower >/dev/null 2>&1; then
  printf '  Old updater : omakase-watchtower still runs but updates nothing. Remove it with: %s rm -f omakase-watchtower\n' "${docker_command%% compose*}"
fi
printf '\n'
