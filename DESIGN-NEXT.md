# Omakase Plus, next web design

How to build a page in the new design. Read this file, `static/next/core.css`,
`templates_next/_next.html`, and the finished examples: `home.html`, `library.html`, `title.html`.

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
| Page templates | `src/omakase/plus/templates_next/<same name as the current template>.html` |
| Page styles | `src/omakase/plus/static/next/<page>.css`, linked in `{% block page_css %}` |
| Shared look, shell, parts | `core.css`, `_next.html`, `next_base.html`, `ui.js` (do not edit; ask) |
| Title pages | `stage.css`, `title.css`, `_next_title.html` |
| Sample data | `scripts/design_preview.py`, or your own `scripts/design_preview_<area>.py` |

A page is picked up as soon as its template exists in `templates_next`. Preview:
`http://127.0.0.1:4417` (templates and styles reload on their own; Python changes need a restart).

## Hard rules

1. **Never change routes, field names, form actions, `data-*` hooks, or the scripts in `static/`.**
   Every form, link and script hook of the current template must still work in the new one.
   Read the current template and the scripts it loads before writing.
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

## Before this can replace the current design

1. Serve `static/next/*`: add the files to `_STATIC_ASSETS` in `routes.py` (it serves one folder level
   today) and add `static/next` and `templates_next` to the package data in `pyproject.toml`.
2. Add Archivo (OFL) to `THIRD-PARTY-NOTICES.md`.
3. Move the pages that still have the current look: the player, adding an anime, rematch,
   the Real-Debrid library, tracker bridge, first setup, Apple TV pairing, and a few cleanup reviews.
4. Update the tests and CI scripts that name old classes and ids.
5. TV picks in For You only have a poster. Storing `backdropPath` with the pick gives them a wide picture.
6. Compare the templates once more with `git diff` since the last port. Last ported: PR 139 (`0d89253`).
7. Delete each old stylesheet when the last page that loads it has moved.
