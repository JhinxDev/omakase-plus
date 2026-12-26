# Omakase Plus design contract

How the web app looks, how to build a page in it, and which behaviour a change in looks must keep.
Read this file, `static/core.css` and `templates/_ui.html` first, then a finished page such as
`home.html`, `library.html` or `title.html`.

Passing tests, a look at the rendered page, the release and a check on a real device are four
separate things. Say which of them happened.

## The idea

The lights are down and the artwork lights the room. The interface stays neutral and quiet.

- **Violet means "yours"**: your place, your choice, your next action. One violet button per view.
- **Green, amber and red only report a real state.** Nothing is green just because it is fine.
- **Show exceptions, not normality.** No "Ready" badge on every card; a mark appears only when a
  title is downloading, needs attention, or has not aired.
- **One line of facts per item.** Everything else goes in the item's menu or in a strip that opens.
- **Plenty in reach.** Tidy does not mean empty: useful numbers stay visible, repeated words go.

## Files

| What | Where |
|---|---|
| Page templates | `src/omakase/plus/templates/` |
| Colours, type, sizes, shell, shared parts | `static/core.css`, `templates/_ui.html`, `templates/base.html` |
| Home, title pages, lists | `stage.css`, `home.css`, `title.css`, `lists.css`, `foryou.css` |
| Requests, receipts, history | `show.css` shared by all three, plus one stylesheet each |
| Settings, health, devices, setup | `settings.css` |
| Sign in, create account, errors | `door.css`, `templates/_auth_base.html` |
| Player | `web-player.css`, over the bundled Shaka controls |
| Shell behaviour | `boot.js` before the first paint, `ui.js`, `product-shell.js` |
| Demo data for looking at pages | `scripts/showcase_data.py` and `scripts/showcase_data_<area>.py` |

A page links its own stylesheet in `{% block page_css %}`. A new file in `static/` must also be in
`_STATIC_ASSETS` in `routes.py`, or the app does not serve it. Look at a page with
`scripts/showcase_preview.py` (see `docs/showcase.md`).

## Hard rules

1. **A change in looks keeps every route, field name, form action and `data-*` hook.** The scripts in
   `static/` find their elements by those hooks, and the tests check them.
2. Content Security Policy: no inline `style`, no inline script, no outside files.
3. Every form posts `csrf_token` (`{{ csrf(csrf_token) }}`).
4. Page CSS uses the tokens from `core.css` only: no new colours, font sizes, radii or shadows.
5. No text above a heading as a label. No uppercase labels. No gradient text. No borders plus shadows.
   No coloured bar on one side of a box. No card inside a card.
6. No monospace anywhere except literal code. Titles and body at least 14px, small text at least 13px.
7. Use the full width. Never stretch a short title and a far-away button over 1,000px: use columns.
8. Buttons and icons that can be pressed are at least 44px on a phone. Text on buttons never truncates.
9. Truth: unknown is not empty. Availability, watching, rating and checking are separate facts.
   Never write "not connected" when something could only not be checked.
10. Works with the keyboard, with Reduce Motion, at 390, 768, 1440 and 2560 pixels wide,
    with no sideways scrolling.

## Words

Plain and short, in sentence case. Say what happens: "Delete copy…", "Watched up to episode 4".
No long dashes and no double hyphens. Join facts with " · ". Numbers with units: "20 min left",
"3 of 12 watched". Dates through `data-local-datetime` (`-compact` or `-day`), never raw ISO text.
Plex is optional: only mention it when `direct_playback` is false.

## Parts

- `page_head(title, count, intro)` with the actions in the call block. `.wide-only` hides on phones.
- `.bar` with `.tabs` (which list) and a `.bar-end` form (`.filter`, `.pick-one` selects,
  `filter_toggle()`). `view_switch()` belongs in the page head. `sort_by()` sorts cards in place.
- `poster_card(title, href, art, meta, play_url=, play_label=, percent=, mark=, tone=, attrs=, pick=,
  delete_url=)`
  with menu items in the call block, inside `<section class="posters catalog-poster-grid">`.
  Always give `delete_url` when a copy can be deleted: the owner asked for delete on hover (it is in
  the menu too, for touch). `attrs` must come from a `{% set attrs %}…{% endset %}` block so its values are escaped.
- `.shelves > .shelf > .shelf-head + .rail` for sideways lists; short shelves share a line.
- `strip(id, name, now, glyph)`: state in one line, opens for the controls.
- `title_stage(...)`, `episode_row(...)`, `facts(rows)`, `place(...)`, `story(...)` on title pages.
- `note(tone, glyph)` for a message; `.empty` for an empty list with one next step.
- `.mark[data-tone]` for a state: good, warn, bad, busy.
- `.menu.om-card-menu` with `.menu-item` for everything that is not the main action.
- Rows that light up on hover use `padding: 9px 10px; border-radius: 16px` and a
  `margin-inline: -10px` on the list, so their text lines up with the page.
- `stage_img(sources, eager)` for the wide picture on a stage: phones get `size=phone` (720 pixels high).
- `facts_line(facts)` or `<span class="bits">` for facts under a poster. The dot belongs to the fact
  behind it, so a line never starts or ends with a dot. `.stage-meta` works the same way.

## The shell

- The side menu has four groups with a thin line between them: discover, library, activity, and
  settings at the bottom. It can be collapsed to icons; the choice is remembered.
- The running version stands at the bottom of the menu and leads to Updates.
- Phones get five places at the bottom: Home, Library, For You, Requests and More. The search opens
  over the page. Everything keeps its distance from the edges the phone reserves.
- With one library there is no library switch. With more, the chosen one is always named, and
  switching needs a click on the button, never only a focus or a selection.
- The notification bell reads once per page. Unknown, loading and failed never show as zero unread.
  Its panel closes with Close, Escape or a click outside and returns the focus. A reminder never
  downloads, deletes or contacts a service.

## Truth

These rules decide what a page may say. They matter more than the looks.

- Availability, watching, rating and file checks are separate facts. Saving one never implies another.
- Unknown stays unknown. No recorded progress is not "unwatched", an unknown episode count gives no
  percentage, and an unknown language says "Unknown language".
- Zero available episodes is never "ready". Only a season whose released episodes were all matched
  counts as complete.
- A release title is not proof of a file's quality or language. Measured facts come from the file.
- Downloading, a found release and a published copy are three states. A stopped search says why, or
  says that no reason was saved.
- Public scores are named with their source. A match score is only shown when one was calculated.
- An episode picture that is really the series picture says so.
- When the server cannot open the saved settings, one amber notice names the cause on every page and
  leads to Connections. Nothing says "not connected", "missing" or zero because of it. The only step
  that deletes something sits behind a required checkbox.

## Watching

- Continue Watching is sorted by when this person last watched. Changing a rating, an import or a
  background check does not move a title. Home opens with the first title of that row.
- A cover with a play button plays; the title under it opens the details. Nothing plays on focus.
- Series progress ("3 of 12 watched") and the place inside an episode ("20 min left") are two facts
  and stay apart.
- A new episode brings a finished series back without touching its rating or its finish date.
- Watched and a rating are saved together when both are given. "Already watched" may ask for a score
  and saves only on an explicit click.

## The player

- Watching gets the whole width: the side menu steps aside. The picture keeps its shape, and the
  controls lie over its lower edge. Phones put them under the picture.
- The time bar and the buttons share one dark backing that belongs to the stage. The time bar stays
  visible while a tooltip or a menu shows.
- Controls hide after three seconds without movement while the video plays. They stay while it is
  paused, while a control has the focus, and while a menu is open.
- Order: back ten seconds, play, forward ten seconds, time, next episode; then sound, audio language,
  subtitles, full screen, settings. Every one is at least 44px and has a name for screen readers.
- Subtitles are placed by the picture, not by the frame around it. "Off" is always a choice.
- The bar shows the real position. Dragging previews; letting go jumps once. A paused video stays paused.
- "Skip intro" appears only inside a checked interval of exactly this file.
- When playback fails, the controls go away, full screen closes, and the focus moves to a panel with
  the next step.

## Deleting

- Deleting a copy, removing a title from the list and deleting history are three separate actions with
  their own names. Each says what goes, where, and what stays.
- Anything another person in the household uses is protected.
- A list removal can be undone from the title page.
- Large deletions are reviewed on their own page before the red button.

## Settings

- The menu on the left has five groups. Watching and account come first, the server last.
- A saved key shows that it exists and whether it works, never its value. Replacing it is a separate
  step that can be cancelled.
- A warning names what failed and links to the setting that fixes it.
- Resetting to defaults works even when the form contains a mistake.

## iPhone and Apple TV

The apps use the same data and the same words for a state, and their own system controls. The web
player's buttons and subtitle canvas are not a model for them. On Apple TV the system player is the
default; the direct player is the fallback for files it cannot open. It shows its choices only after
Audio or Subtitles is opened, and gives the focus back to the button it came from. Compiling does not
prove that a remote can use it: check on a device and say so.
