# Protected application configuration

Keep deployment secrets in your own protected configuration or password manager.
Never commit generated values, account exports, real .env files or databases.
The checked-in .env example files contain variable names and placeholders only.

| Variable | Purpose |
| --- | --- |
| OMAKASE_PLUS_MASTER_KEY | Master encryption key for saved account connections; generate as described in the getting-started guide |
| OMAKASE_SEED_EMAIL / OMAKASE_SEED_PASSWORD | Optional administrator bootstrap credentials |
| ANILIST_CLIENT_ID / ANILIST_CLIENT_SECRET | Your optional AniList OAuth client |
| GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET / GOOGLE_REDIRECT_URI | Your optional Google sign-in client and exact HTTPS callback |
| OMAKASE_LIBRARY_MANIFEST_TOKEN | Dedicated machine credential for optional curator manifests/receipts |

Configure media-provider credentials in the authenticated application settings
where supported. A missing optional connection remains unavailable; no default
account, secret or provider subscription is supplied.

OMAKASE_PLUS_PRIVATE=true enables authenticated Plus routes. The unset/false
mode is the separate recommendation-only surface; it is not a way to remove
authentication from a Plus installation. Public source visibility does not change
this runtime access boundary.

Back up the database and protected encryption key using independent protected
records, and test recovery on an isolated copy. See [Getting started](getting-started.md),
[Google sign-in](google-signin.md), and [Security](../SECURITY.md).

## If saved settings can't be read

Service keys, sign-ins and a few personal settings are encrypted with
`OMAKASE_PLUS_MASTER_KEY`. If Omakase starts with a different key, or without
one, it cannot open them. It still starts, and it never changes or deletes them
by itself. Your library, history and ratings do not depend on the key.

What you see until it is fixed:

- Every signed-in page of an affected account shows one notice, **Saved settings
  can't be read**. Its link opens **Settings → Connections**, which lists the
  affected settings and the two ways to fix them. Accounts whose settings can be
  read see nothing.
- Your lists still show the titles you saved, but Omakase can't check for copies
  or play them until the saved source can be read. Titles it only found at that
  source are missing until then. An account that uses only local storage keeps
  playing.
- Automatic downloads and clean-up wait for that account, and so does tracker
  sync if a tracker sign-in is affected. They carry on by themselves once its
  settings can be read. Open requests say **Waiting**. An action that needs an
  affected connection answers with the reason and changes nothing.
- In a shared library, members are told when the owner's settings can't be read.
  Only the owner can fix that.
- The iPhone, iPad and Apple TV apps stay linked. A list that needs an affected
  connection says that it could not be loaded.
- The server log has one warning at startup. `omakase plus doctor` fails its
  `saved-settings` check, and `omakase plus agent setup-status` reports the code
  `unreadable` under `saved_settings`.

### Put the original key back

This is the fix that loses nothing. Set `OMAKASE_PLUS_MASTER_KEY` to its earlier
value in `.env.local.secrets`, or wherever you keep deployment secrets, and
recreate the container:

```bash
docker compose --env-file .env.local up -d
```

`docker compose restart` is not enough, because it keeps the environment the
container was created with. If you run a named Compose file, pass the same `-f`
option as before.

If the key looks right, compare it with your backup for missing characters, extra
spaces and quotation marks. Compose removes quotation marks around a value in the
file, while `docker run --env-file` keeps them as part of the key.

Settings saved while the wrong key was active were encrypted with that key. They
become the unreadable ones after the change, so enter those few again.

### If the original key is lost

The encrypted values cannot be recovered. In **Settings → Connections**, tick
**The original key is lost** and choose **Clear unreadable settings**. This
deletes only the listed settings of the signed-in account and cannot be undone.
Each affected account does this for itself, then enters its connections again.
Copies that were still waiting to be removed from a cleared service may stay
there.
You can also replace one service at a time by entering its address and key again.
