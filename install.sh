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

usage() {
  cat <<'EOF'
Omakase Plus Installer

Usage:
  install.sh [options]

Run it again for the same directory to change a setting. Everything you do not mention stays.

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
    -h|--help)
      usage
      exit 0
      ;;
    *)
      fail "Unknown option: $1 (run with --help for usage)"
      ;;
  esac
done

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
  elif [[ -r /dev/tty ]]; then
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
    \'*) value="${value#\'}"; value="${value%%\'*}" ;;
    *) value="${value%% #*}"; value="${value%"${value##*[![:space:]]}"}" ;;
  esac
  printf '%s' "$value"
}

# Whether the installer started this container with its last compose.yaml.
in_compose() {
  LC_ALL=C grep -q -E "^    container_name: $1[[:space:]]*$" "$INSTALL_DIR/compose.yaml" 2>/dev/null
}

# Ask Docker about the old container. Prints nothing when there is no Docker or no container.
CONTAINER_ENV='{{range .Config.Env}}{{println .}}{{end}}'
CONTAINER_FOLDER='{{index .Config.Labels "com.docker.compose.project.working_dir"}}'
ask_container() {
  docker inspect omakase-plus --format "$1" 2>/dev/null || true
}

container_has_master_key() {
  [[ "$(ask_container "$CONTAINER_ENV" | LC_ALL=C grep -c '^OMAKASE_PLUS_MASTER_KEY=.')" != 0 ]]
}

# Say how to get the key back. $1 is what shows that this is not a new installation: a file, or
# "container" when the old container still has the key.
stop_without_master_key() {
  local found="$1" problem="is missing" folder=""
  local again="curl -fsSL https://omakase-plus.jhinx.dev/install.sh | bash -s -- --dir"
  local restore="(echo; docker inspect omakase-plus --format '$CONTAINER_ENV' | grep '^OMAKASE_PLUS_MASTER_KEY=') >> $(printf '%q' "$SECRETS_FILE")"
  if [[ -e "$SECRETS_FILE" ]]; then
    problem="has no OMAKASE_PLUS_MASTER_KEY"
  fi
  if [[ "$found" == "container" ]]; then
    folder="$(ask_container "$CONTAINER_FOLDER")"
    cat <<EOF
Error: The master key is missing here, but the container omakase-plus still has one. Nothing was changed.

  Container : installed from ${folder:-an unknown folder}
  Key file  : $SECRETS_FILE ($problem)

EOF
    if [[ -d "$folder" && ! "$folder" -ef "$INSTALL_DIR" ]]; then
      cat <<EOF
If you meant that installation, run the installer again for its folder:
  $again $(printf '%q' "$folder")

EOF
    fi
    cat <<EOF
To use its key here, put it into the key file with this command and run the installer again:
  $restore

To start over with a new key, delete the old container first. Its copy of the key is then gone:
  docker rm -f omakase-plus
  $again $(printf '%q' "$INSTALL_DIR") --new-master-key
EOF
  else
    cat <<EOF
Error: The master key of this installation is missing. Nothing was changed.

  Found    : $found
  Key file : $SECRETS_FILE ($problem)

Omakase encrypted your saved connections with that key. A new key cannot read them.

If you still have the old key, put its OMAKASE_PLUS_MASTER_KEY line back into the key file and
run the installer again. The line is in the hidden file .env.local.secrets of an earlier install
folder or a backup. If the old container still exists, this command puts the line back:
  $restore

If the old key is lost, or nothing was ever saved here, create a new one:
  $again $(printf '%q' "$INSTALL_DIR") --new-master-key
Your library, history and ratings stay. You have to enter your saved connections again.
EOF
  fi
  exit 1
} >&2

extract_host_from_url() {
  local url="$1"
  local without_scheme="${url#http://}"
  without_scheme="${without_scheme#https://}"
  local authority="${without_scheme%%/*}"
  printf '%s' "${authority%%:*}"
}

if [[ "$NON_INTERACTIVE" != "true" ]] && { [[ -t 0 ]] || [[ -r /dev/tty ]]; }; then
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

ENV_FILE="$INSTALL_DIR/.env.local"
SECRETS_FILE="$INSTALL_DIR/.env.local.secrets"
for file in "$ENV_FILE" "$SECRETS_FILE"; do
  if [[ -e "$file" && ! -r "$file" ]]; then
    fail "Cannot read $file. Run the installer as the user who installed Omakase Plus, or with sudo."
  fi
done
MASTER_KEY="$(env_value "$SECRETS_FILE" OMAKASE_PLUS_MASTER_KEY)"

# The database is in ./data unless .env.local names another folder.
DATA_DIR="$(env_value "$ENV_FILE" OMAKASE_DATA_PATH)"
DATA_DIR="${DATA_DIR:-./data}"
case "$DATA_DIR" in
  /*) ;;
  '~/'* | '$HOME/'* | '${HOME}/'*) DATA_DIR="${HOME:-}/${DATA_DIR#*/}" ;;
  *) DATA_DIR="$INSTALL_DIR/${DATA_DIR#./}" ;;
esac
DATABASE="$DATA_DIR/omakase-plus.db"

# The installer writes the key before .env.local, so either file without a key means that the key
# got lost. This also covers a database on a drive that is not connected right now.
if [[ -z "$MASTER_KEY" ]]; then
  if container_has_master_key; then
    stop_without_master_key container
  elif [[ "$NEW_MASTER_KEY" != "true" && -s "$DATABASE" ]]; then
    stop_without_master_key "$DATABASE"
  elif [[ "$NEW_MASTER_KEY" != "true" && -s "$ENV_FILE" ]]; then
    stop_without_master_key "$ENV_FILE"
  fi
fi

# Answers from an earlier run stay unless you give another one.
SAVED_PORT="$(env_value "$ENV_FILE" OMAKASE_PORT)"
SAVED_URL="$(env_value "$ENV_FILE" OMAKASE_PLUS_URL)"
SAVED_IMAGE="$(env_value "$ENV_FILE" OMAKASE_IMAGE)"
IMAGE="${IMAGE:-${SAVED_IMAGE:-$DEFAULT_IMAGE}}"

if [[ -z "$PORT" ]]; then
  PORT="$(prompt_input 'HTTP port' "${SAVED_PORT:-$DEFAULT_PORT}")"
fi
validate_port "$PORT"
if [[ -n "$SAVED_PORT" ]]; then
  SAVED_URL="${SAVED_URL/%:$SAVED_PORT/:$PORT}"
fi

SECURE_COOKIES=""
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
      ;;
    2)
      BIND_ADDR="0.0.0.0"
      lan_ip="$(detect_lan_ip)"
      default_lan_url="http://${lan_ip:-localhost}:${PORT}"
      PUBLIC_URL="$(prompt_input 'LAN base URL (used for links & Apple TV/iOS pairing)' "$default_lan_url")"
      ;;
    3)
      BIND_ADDR="127.0.0.1"
      PUBLIC_URL="$(prompt_input 'Public HTTPS URL (example: https://omakase.example.com)' 'https://omakase.example.com')"
      ;;
    4)
      [[ -n "$SAVED_URL" ]] || fail "Invalid access choice: $mode_choice"
      BIND_ADDR="$(env_value "$ENV_FILE" OMAKASE_BIND_ADDRESS)"
      PUBLIC_URL="$SAVED_URL"
      ALLOWED_HOSTS="${ALLOWED_HOSTS:-$(env_value "$ENV_FILE" OMAKASE_ALLOWED_HOSTS)}"
      SECURE_COOKIES="$(env_value "$ENV_FILE" OMAKASE_SESSION_COOKIE_SECURE)"
      ;;
    *)
      fail "Invalid access choice: $mode_choice"
      ;;
  esac
fi

if [[ -z "$BIND_ADDR" ]]; then
  BIND_ADDR="127.0.0.1"
fi

if [[ -z "$PUBLIC_URL" ]]; then
  if [[ "$BIND_ADDR" == "0.0.0.0" ]]; then
    lan_ip="$(detect_lan_ip)"
    PUBLIC_URL="http://${lan_ip:-127.0.0.1}:${PORT}"
  else
    PUBLIC_URL="http://127.0.0.1:${PORT}"
  fi
fi

if [[ -z "$SECURE_COOKIES" ]]; then
  SECURE_COOKIES="false"
  if [[ "$PUBLIC_URL" == https://* ]]; then
    SECURE_COOKIES="true"
  fi
fi

if [[ -z "$ALLOWED_HOSTS" ]]; then
  url_host="$(extract_host_from_url "$PUBLIC_URL")"
  if [[ -n "$url_host" && "$url_host" != "localhost" && "$url_host" != "127.0.0.1" ]]; then
    ALLOWED_HOSTS="localhost,127.0.0.1,${url_host}"
  else
    ALLOWED_HOSTS="localhost,127.0.0.1"
  fi
fi

if [[ -z "$MEDIA_PATH" ]]; then
  SAVED_MEDIA="$(env_value "$ENV_FILE" OMAKASE_IMPORT_PATH)"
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

if [[ "$NO_START" != "true" && "$DRY_RUN" != "true" ]]; then
  command -v docker >/dev/null 2>&1 || fail "Docker is required. Install Docker Engine first: https://docs.docker.com/engine/install/"
  docker compose version >/dev/null 2>&1 || fail "Docker Compose plugin is required ('docker compose version' failed)."
fi

HOST_UID="$(id -u 2>/dev/null || printf '1000')"
HOST_GID="$(id -g 2>/dev/null || printf '1000')"
if [[ "$HOST_UID" == "0" ]]; then
  PUID="1000"
  PGID="1000"
  # The data belongs to the user of the first run.
  if [[ -n "$(env_value "$ENV_FILE" OMAKASE_PUID)" ]]; then
    PUID="$(env_value "$ENV_FILE" OMAKASE_PUID)"
    PGID="$(env_value "$ENV_FILE" OMAKASE_PGID)"
    PGID="${PGID:-$PUID}"
  fi
  info "Running as root; configuring Omakase Plus container as UID/GID $PUID:$PGID (required with cap_drop: ALL)."
else
  PUID="$HOST_UID"
  PGID="$HOST_GID"
fi

USE_MEDIA_MOUNTS="false"
if [[ -n "$MEDIA_PATH" || "$WITH_PLEX" == "true" ]]; then
  USE_MEDIA_MOUNTS="true"
fi

if [[ "$DRY_RUN" == "true" ]]; then
  info "Dry run summary (no files written, no containers started):"
  printf '  Install directory : %s\n' "$INSTALL_DIR"
  printf '  Image             : %s\n' "$IMAGE"
  printf '  Bind & port       : %s:%s\n' "$BIND_ADDR" "$PORT"
  printf '  Public URL        : %s\n' "$PUBLIC_URL"
  printf '  Allowed hosts     : %s\n' "$ALLOWED_HOSTS"
  printf '  Media folder      : %s\n' "${MEDIA_PATH:-none (app-only)}"
  printf '  Bundled Plex      : %s\n' "$WITH_PLEX"
  printf '  Auto updates      : %s\n' "$AUTO_UPDATE"
  printf '  Master key        : %s\n' "$( [[ -n "$MASTER_KEY" ]] && printf 'keep the existing one' || printf 'create a new one' )"
  exit 0
fi

NEW_KEY=""
if [[ -z "$MASTER_KEY" ]]; then
  NEW_KEY="$(generate_master_key 2>/dev/null | tr -d '\r\n' || true)"
  if [[ ! "$NEW_KEY" =~ ^[0-9a-f]{64}$ ]]; then
    fail "Cannot create a master key (needs openssl, python3, or /dev/urandom). Nothing was changed."
  fi
fi

info "Preparing workspace in $INSTALL_DIR"
mkdir -p "$INSTALL_DIR"
# A data folder you chose yourself is left alone: creating it here could hide a missing drive.
if [[ "$DATA_DIR" == "$INSTALL_DIR/data" ]]; then
  mkdir -p "$INSTALL_DIR/data"
  if [[ "$HOST_UID" == "0" ]]; then
    chown -R "${PUID}:${PGID}" "$INSTALL_DIR/data"
  fi
fi
if [[ "$USE_MEDIA_MOUNTS" == "true" ]]; then
  mkdir -p "$INSTALL_DIR/library"
  if [[ "$HOST_UID" == "0" ]]; then
    chown -R "${PUID}:${PGID}" "$INSTALL_DIR/library"
  fi
  if [[ "$WITH_PLEX" == "true" ]]; then
    mkdir -p "$INSTALL_DIR/plex/config" "$INSTALL_DIR/plex/transcode"
    if [[ "$HOST_UID" == "0" ]]; then
      chown -R "${PUID}:${PGID}" "$INSTALL_DIR/plex/config" "$INSTALL_DIR/plex/transcode"
    fi
  fi
fi

if [[ -n "$MASTER_KEY" ]]; then
  info "Preserving existing OMAKASE_PLUS_MASTER_KEY in $SECRETS_FILE"
else
  umask 077
  # Only add a line, so that every other secret in the file stays.
  if [[ -s "$SECRETS_FILE" && -n "$(tail -c 1 "$SECRETS_FILE")" ]]; then
    printf '\n' >> "$SECRETS_FILE"
  fi
  printf 'OMAKASE_PLUS_MASTER_KEY=%s\n' "$NEW_KEY" >> "$SECRETS_FILE"
  info "Generated new OMAKASE_PLUS_MASTER_KEY in $SECRETS_FILE"
  if [[ -s "$DATABASE" ]]; then
    warn "Connections saved with the old key cannot be read. Open Settings > Connections and enter them again."
  fi
fi
if ! chmod 600 "$SECRETS_FILE" 2>/dev/null; then
  warn "Could not limit $SECRETS_FILE to its owner. Other users of this computer may be able to read it."
fi

# These lines are written anew with the answers above. Every other line stays, such as a moved
# data folder or access to services on your own network.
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

cat > "$ENV_FILE" <<EOF
$ENV_TITLE
OMAKASE_IMAGE=$IMAGE
OMAKASE_PUID=$PUID
OMAKASE_PGID=$PGID
OMAKASE_BIND_ADDRESS=$BIND_ADDR
OMAKASE_PORT=$PORT
OMAKASE_PLUS_URL=$PUBLIC_URL
OMAKASE_ALLOWED_HOSTS=$ALLOWED_HOSTS
OMAKASE_SESSION_COOKIE_SECURE=$SECURE_COOKIES
$OTHER_SETTINGS
EOF

if [[ "$USE_MEDIA_MOUNTS" == "true" ]]; then
  if [[ -z "$(env_value "$ENV_FILE" OMAKASE_LIBRARY_PATH)" ]]; then
    printf 'OMAKASE_LIBRARY_PATH=./library\n' >> "$ENV_FILE"
  fi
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

if [[ "$NO_START" == "true" ]]; then
  info "Wrote $COMPOSE_FILE, $ENV_FILE, and $SECRETS_FILE (--no-start enabled)."
  printf 'Start later with:\n  cd %s && docker compose --env-file .env.local up -d\n' "$INSTALL_DIR"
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
  warn "Check logs with: cd $INSTALL_DIR && docker compose --env-file .env.local logs --tail=50"
  exit 1
fi

printf '\nOmakase Plus is running!\n\n'
printf '  Web UI      : %s/plus\n' "${PUBLIC_URL%/}"
printf '  Directory   : %s\n' "$INSTALL_DIR"
printf '  Secrets     : %s (back up with %s)\n' "$SECRETS_FILE" "$DATA_DIR"
printf '  Auto updates: %s\n' "$( [[ "$AUTO_UPDATE" == "true" ]] && printf 'enabled (nightly via Watchtower)' || printf 'disabled' )"
printf '  Update      : cd %s && docker compose --env-file .env.local pull && docker compose --env-file .env.local up -d\n\n' "$INSTALL_DIR"
