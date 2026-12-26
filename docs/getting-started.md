# Getting started with Omakase Plus

Plus is authenticated, self-hosted personal media management and playback software available as an early source release. Like Plex, Omakase Plus distributes software only, ships zero bundled or pre-downloaded media, and connects strictly to storage and services you supply. See the repository README for source and release details; the recommendation-only package is a different edition.

## Choose how much to set up

Omakase is the discovery and orchestration app. Plex is a separate media server
and player ecosystem. Real-Debrid, Riven, Seerr and Prowlarr are separate optional
services; Omakase does not install them from the browser. With no saved integrations, you can create an account, finish Setup and search
anime through the public AniList catalog (internet required). Movie and TV
catalog search needs a free TMDB API key or a configured Seerr connection. Personal planning and existing records
do not imply live catalog or playback access. Anime AI recommendations require your own AI connection. With no
services connected there is nothing to play, and app-only mode does not acquire TV
automatically.

| Start here | Deployment file | What you need |
|---|---|---|
| Explore with Omakase only | `compose.standalone.yaml` | Docker Compose, private app configuration and writable app data |
| Connect what you already run | Standalone for connections only; `compose.local.yaml` for local imports/publication | Your existing services; explicit media mounts only for import/publication |
| Set up optional Plex | `compose.local.yaml --profile plex` | Prepared media directories and manual Plex sign-in/claim |

These are deployment choices. Local/NAS versus cloud media is a separate
preference that can be decided later. Saving either choice in Setup records
account guidance; it never installs software or changes the running deployment.

### Fastest install (2 minutes, prebuilt image)

On a Linux host with Docker Engine and Docker Compose installed, run the interactive quick installer. It pulls the prebuilt `ghcr.io/jhinxdev/omakase-plus:latest` image, generates a fresh `OMAKASE_PLUS_MASTER_KEY` inside `.env.local.secrets` without overwriting an existing key, and writes one clean `compose.yaml`:

```bash
curl -fsSL https://omakase-plus.jhinx.dev/install.sh | bash
```

Follow the prompts to choose your install folder (`~/omakase-plus`), port (`8766`), network mode (localhost, LAN, or custom HTTPS domain), and optional media directory or Plex container. When the healthcheck passes, open the printed `/plus` URL in your browser to create the first admin account. To upgrade later, first back up your data folder and `.env.local.secrets`: versions 1.1.0, 1.1.1 and 1.2.0 change the database, and older versions cannot open it afterwards. Then run `cd ~/omakase-plus && docker compose --env-file .env.local pull && docker compose --env-file .env.local up -d`.

You can run the installer again for the same folder to change an answer. It suggests your earlier answers, so pressing Enter keeps them, and it never replaces your master key. Your other lines in `.env.local` and `.env.local.secrets` stay as well, such as a moved `OMAKASE_DATA_PATH`. Only `compose.yaml` is written anew, so keep changes of your own out of that file. If you choose another address, its host joins the allowed hosts, and secure cookies follow `https` or `http`.

If you move the folder, take its two hidden files along. `.env.local` holds your port, address, media folder and data folder, and `.env.local.secrets` holds the master key. If the master key of an installation is missing, the installer stops before it changes anything and tells you how to put the key back. If the old container still has the key, `--restore-master-key` takes it from there. Do not delete that container before you have the key.

Only if the key is lost for good, create a new one, with the folder you installed Omakase in. Your library, history and ratings stay. Afterwards every account opens **Settings → Connections** once, clears the settings that cannot be read, and enters its connections again:

```bash
curl -fsSL https://omakase-plus.jhinx.dev/install.sh | bash -s -- --dir ~/omakase-plus --new-master-key
```

### Manual source install (`compose.standalone.yaml`)

Use a reviewed source checkout on a Linux host with Git, Python 3, Docker Engine
and the Compose plugin already installed. From the repository root, copy the configuration examples:

```bash
[ -e .env.local ] || cp .env.local.example .env.local
[ -e .env.local.secrets ] || cp .env.local.secrets.example .env.local.secrets
chmod 0600 .env.local.secrets
```

Choose `OMAKASE_DATA_PATH` in `.env.local` and create that directory, writable
by the configured `OMAKASE_PUID`/`OMAKASE_PGID` (default 1000:1000). It holds
the private database and account state. Generate an encryption key with
`python3 -c 'import secrets; print(secrets.token_hex(32))'` and save it as
`OMAKASE_PLUS_MASTER_KEY` in `.env.local.secrets`. Keep that key and the database
backed up together; never commit the secret file. A new key cannot open settings
saved with an earlier one. Media path values in the example are unused by the
standalone file.

```bash
docker compose --env-file .env.local -f compose.standalone.yaml config --quiet
docker compose --env-file .env.local -f compose.standalone.yaml build --pull omakase-plus
docker compose --env-file .env.local -f compose.standalone.yaml up -d
docker inspect omakase-local-app --format '{{.State.Health.Status}}'
```

Open [Omakase on this host](http://127.0.0.1:8766/plus). The default bind is
loopback: a remote browser needs your deliberately configured private access
route. Do not publish the port to the Internet. The standalone file runs one
app container with one app-data mount and requires no Plex or media directories.
Use it on its own, not merged with `compose.local.yaml`.

### Add a media stack later

Follow [Local Storage + Plex setup](local-storage-plex-setup.md) for host paths,
UID/GID, optional Plex and VPN profiles, import planning and recovery. Stop the
standalone service before switching files, preserve the same project name,
`OMAKASE_DATA_PATH` and secret file, then validate/start the local file. Never
run both files as competing app deployments against one database. No storage
migration is needed when those app-data settings stay the same. The old local
upgrade helper is disabled; do not run it.
For a clean Docker or Proxmox host, see the [operator guide](platform/README.md).

The three paths have separate purposes:

| Directory | Purpose | Access |
|---|---|---|
| App data | SQLite database and application state | Private, writable by the app |
| Import root | Your existing source files, including an administrator-mounted NAS | Read-only in the app container |
| Library root | Verified media published for Plex | Managed by the configured pipeline |

A NAS share must already be mounted on the server. A path in your browser's
machine is not a path inside the Omakase container. Setup does not mount SMB/NFS
shares or change server permissions. Never use an application browser form as a
substitute for a reviewed storage mount.

## Create an account

After the container is healthy, open `/plus` at your configured app address and
choose **Create account**. A private deployment lets the first account bootstrap
the instance without a code; after that, account creation is closed until an
administrator sets `OMAKASE_PLUS_INVITE`. Everyone who creates an account then has
to enter that code. You can send a link ending
`/plus/signup?invite=CODE`, with your code in place of `CODE`, to fill the field in.
Treat the link like a password, and remove the setting when the people you invited
have joined. Public BYOK/Lite deployments need the code from the first account on.
Use your own email and a unique password. Google sign-in is available only when
the administrator configured it.

Keep the app private. Setting private mode enables the authenticated product and
its private features; it is not open registration, a network firewall or a
replacement for protected deployment.

## Follow the four steps

1. **Choose a path:** select Local NAS and media stack, Real-Debrid only,
   Connect what you already run, Explore with Omakase only, or Set up optional
   Plex. Optionally choose Local or NAS library, Cloud playback and downloads, or
   Explore first as your separate media preference.
   This stores only your account's preferred guidance. It does not switch the
   download adapter, buy anything, acquire media or alter server mounts.
2. **Connect:** choose where playback comes from, open a service, enter its
   details and choose **Save and test**. Blank credential fields keep saved
   values. You can return through **Settings → Setup guide** at any time.
3. **Track and pair:** optionally add your AniList name or sign in with AniList,
   and link your iPhone or Apple TV.
4. **Finish:** check saved connection results, then finish and go Home. The guide
   makes no automatic provider calls. Use System health for further diagnostics
   and ask the administrator to run `omakase plus doctor` for server readiness.
   Missing optional services do not trap you in setup.

## Connect only what you use

- **Plex:** playback/library access. Movie watch history is an explicit import.
- **Real-Debrid:** cloud downloading and caching for supported sources across
  anime and movies. It is neither a catalog nor guaranteed permanent storage.
- **Riven and Seerr:** movie automation and requests, together with tested Plex.
  Movie setup remains separate from anime readiness.
- **Seerr:** supplies movie and TV catalog metadata from TMDB through its configured backend.
  **Prowlarr:** configured release-source search.
- **AniList:** anime tracking and progress sync. Review tracking preferences
  before enabling writes to your connected list.
- **AI credentials:** the model connection for anime recommendations. Movie
  suggestions use local rating/genre ranking rather than generative movie AI.

Credentials belong in your own account's Settings or the documented deployment
secret file, never in a screenshot, issue, source example or committed `.env`.
The database and encryption key both matter for recovery; store backups safely.
If Omakase says **Saved settings can't be read**, it was started with another key.
[Put the original key back](plus-secrets-checklist.md#if-saved-settings-cant-be-read)
before you enter anything again.

## Add media deliberately

A watchlist entry is a plan, not a claim that files exist. Review the title and
season before intake. Local imports use the CLI's plan/apply workflow; cloud or
optional torrent acquisition uses the configured server adapter. Playback is
ready only after the relevant identity, inventory, subtitle and Plex checks.

For problems, start with saved connection results, System health and the
[read-only Doctor and support-bundle procedure](local-storage-plex-setup.md).
Review redacted bundles before sharing them. Do not paste tokens or raw private
service URLs into public reports.
