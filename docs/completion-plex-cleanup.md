# Automatic removal after finishing

Three separate choices under **Settings / Watch history** decide what happens to
a finished title. All of them are off until someone switches them on.

| Setting | Who | What goes | When |
| --- | --- | --- | --- |
| Finished titles on this server | The server owner | Files in the library and the download in qBittorrent, for anime, movies and shows | One day after finishing |
| Finished anime at Real-Debrid | Each account | Copies that Omakase added to that account | At the next check |
| Finished anime in Plex | Each account | The title in the managed Plex library | At the next library sync |

## Files on this server

- `completion_server_preferences` holds the choice and since when. Only titles
  finished after that count, and only when the person or a player of theirs marked
  them as finished. Imported history does not.
- Anime waits in `deferred_completion_cleanup` and is deleted through the same
  removal record as a deletion by hand (`title_removal.py`). Movies and shows wait
  in `finished_title_removals` (`finished_titles.py`).
- After the wait everything is asked again: the setting, the owner, whether the
  title is still finished, and whether anybody is watching. This is repeated right
  before each deletion, so **Keep the files** on the title's page, a new request or
  switching the setting off also stop a removal that is already running. After a
  restart in the middle, the removal starts over with the same questions.
- A title that another account asked for, saved or started waits until that account
  has finished or dropped it (`server_files.wanted_by_another`). Its day
  begins then, and only from then on does its page show a date. Asking for it again,
  saving it again or starting it again counts, also after it was finished once.
- A service that does not answer is asked again at the next check. A file that could
  not be deleted waits another day.
- A Package Receipt is saved before the first file goes.
- Each copy is deleted at the app that holds it. A copy that Omakase did not add,
  or that another title or account uses, stays.
- When nothing is left, the request ends. A show is also written to
  `show_request_stops`, so neither the check of Sonarr nor a new season fetches it
  again. A new request removes that record.

Migration 082 also corrects removals from before 1.2.0 that wrote down a copy in
qBittorrent as absent without having asked qBittorrent. Those copies are shown as
kept, and the removal page offers **Delete what is left**. The migration deletes
nothing.

## Completed anime in Plex

An owner can choose **Remove completed anime from Plex** in Settings. The policy
is off for every account until that owner explicitly enables it. Enabling it does
not sweep historical completions. A newly accepted completion withdraws that
exact monitored season or movie, stops acquisition, and keeps the watched ledger,
optional rating, AniList sync intent and source/provider media.

The completion form offers **Keep this anime in Plex for rewatching** as a
per-title exception. Updating an existing completed title's score does not open
another withdrawal. Imported history, duplicate events and uncertain playback
observations do not trigger removal. A confirmed exact final episode can trigger
the same policy through the shared watch service.

Plex-only withdrawals remain in the Completed watchlist, including their title
page, rating and history. Removal progress distinguishes queued, needs attention
and confirmed absent states. A blocked completion can retry its own withdrawal;
there is no automatic retrospective batch. Existing separately confirmed full
media cleanup retains its previous eligible-provider deletion behavior.

### Proof and durability

Migration 021 gives removal records an explicit scope and stores owner policy and
per-monitor exceptions. The accepted watch transition and Plex-only request share
one transaction, including nested savepoints. Plex-only cleanup never constructs
a deletion provider and never changes an existing source asset's status.

All manifest selection paths exclude withdrawn monitors. Shared publication stays
available through another owner's non-withdrawn monitor. A withdrawal completes
only after a later converged curator receipt omits its canonical identity and a
fresh native Plex inventory proves that exact season/movie absent. The native
curator posts the receipt before its inventory; the inventory endpoint retries
confirmation using the latest receipt. Manifest omission by itself is insufficient.

Both normal and failed scheduling paths reject withdrawal records and blocked
completion cleanup. Selected work rechecks withdrawal around catalog/provider
awaits. An already-sent provider acquisition cannot be retroactively cancelled;
its returned source identity is retained, with subsequent selection and deletion
stopped. No database transaction spans these network waits.

### Verification

Backend and migration checks cover owner isolation, default-off behavior,
transaction rollback, uncertain/duplicate/score-only events, empty pending titles,
keep exceptions, sequential shared-owner withdrawal, stale/present native
inventory, exact seasons/movies, preserved source assets and provider non-use.
The media-sync regressions also complete a title while a catalog request is
suspended, and exercise acquisition/selection/info cancellation and failed
scheduling.

Actual authenticated route tests cover persisted Settings, completion/rating,
unchecked keep exceptions and invalid-score atomicity. A disposable local route
fixture covers Settings, completion, queued withdrawal, confirmed removal and
the Completed archive in isolated headless Edge at 1440, 390 and 320 pixels.
Fifteen Axe audits found no A/AA violations or horizontal overflow. This is local
browser evidence, not physical-device or production field-performance proof.

Keep exact source/image identities, administrator preferences, removal receipts
and scheduled-run results in each installation's protected operational records.
See the [release and recovery guide](release-checklist.md). No provider-content
deletion or broad Plex trash emptying is required for this policy.
