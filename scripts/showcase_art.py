"""Generated pictures and a matching catalog for ``scripts/showcase_preview.py``.

    python scripts/showcase_art.py --out DIRECTORY

Writes ``DIRECTORY/manifest.json`` and ``DIRECTORY/art/`` so the demo runs on any
machine. Every name is invented and every picture is drawn here from gradients and
shapes: no real artwork and no network. The ids are the ones ``showcase_data*.py``
expects. Some pictures are deliberately bright, because text over artwork has to
stay readable whatever the artwork is.
"""

from __future__ import annotations

import argparse
import json
import random
from datetime import date, timedelta
from pathlib import Path

from PIL import Image, ImageDraw

POSTER = (400, 600)
BACKDROP = (1280, 720)  # films and shows
ANIME_BANNER = (1600, 400)  # anime banners are much wider

# Sky, ground and accent. "snow" and "noon" are the hard cases for text over a picture.
PALETTES = {
    "dusk": ((38, 24, 78), (214, 96, 84), (255, 196, 120)),
    "tide": ((8, 40, 64), (30, 122, 128), (150, 232, 214)),
    "ember": ((46, 10, 14), (188, 62, 30), (255, 172, 64)),
    "moss": ((14, 34, 24), (86, 128, 62), (206, 226, 140)),
    "ink": ((6, 8, 18), (34, 40, 74), (120, 132, 220)),
    "rose": ((88, 20, 62), (232, 126, 148), (255, 214, 208)),
    "noon": ((126, 196, 244), (250, 238, 196), (255, 255, 250)),
    "snow": ((236, 240, 248), (206, 214, 232), (255, 255, 255)),
    "sand": ((232, 168, 92), (122, 62, 40), (255, 232, 176)),
    "steel": ((52, 62, 78), (148, 160, 176), (226, 232, 240)),
}

# anilist_id, name, episodes, palette, has its own banner, overview
ANIME = (
    (
        185874,
        "Lanterns of the Salt Coast - The Second Crossing",
        10,
        "noon",
        True,
        "The harbour closes for the winter and the last ferry leaves without its captain. "
        "Mio takes the wheel, and the lamps along the coast go dark one by one behind her.",
    ),
    (
        182896,
        "Ninth Gate Academy FINAL TERM",
        11,
        "ember",
        False,
        "The last class sits its final trial while the gate under the school starts to open.",
    ),
    (
        104276,
        "Ninth Gate Academy Season 4",
        25,
        "tide",
        False,
        "A work placement takes the class into the city, where nobody has heard of the school.",
    ),
    (
        166613,
        "Ember Orchard Season 2",
        12,
        "rose",
        False,
        "The pickers go further into the orchard and find that someone has been tending it.",
    ),
    (
        11843,
        "Quiet Afternoons of Class 3B",
        12,
        "moss",
        False,
        "Three friends turn an empty hour after class into something close to an art.",
    ),
    (
        8888,
        "Glass Meridian: The Long Exile - The Falcon Arrives",
        1,
        "steel",
        False,
        "A young officer is given the missions nobody expects a crew to come back from.",
    ),
    (
        15197,
        "Glass Meridian: The Long Exile - The Falcon Divided",
        1,
        "ink",
        False,
        "Back from the front, the crew learns how far its own command is willing to go.",
    ),
    (
        180523,
        "A Very Patient Dragon Returns!",
        12,
        "sand",
        True,
        "A dragon wakes two hundred years late, finds herself remembered as the villain and "
        "decides to look the part.",
    ),
)

# tmdb_id, imdb_id, name, year, palette, first air date, episode names, overview
TV = (
    (
        95396,
        "tt11280740",
        "Undercroft",
        "2022",
        "ink",
        "2022-02-18",
        (
            "The Night Shift",
            "Half a Signature",
            "Filed Forever",
            "A Caller",
            "The Arithmetic of Keys",
            "Lights Out",
            "Quiet Music",
            "What the Lift Knows",
            "Names on the Door",
        ),
        "A records team agrees to forget the office every evening. When one of them does not, "
        "the others begin to ask what the department actually files, who reads it, and why the "
        "lift only ever stops at their floor after six. What starts as a small clerical "
        "mystery becomes the only thing any of them can think about.",
    ),
    (
        1396,
        "tt0903747",
        "Paper Kingdom",
        "2008",
        "sand",
        "2008-01-20",
        (
            "Opening Balance",
            "The Ledger",
            "A Bag in the Canal",
            "Cancel the Order",
            "Paper Weight",
            "Loose Change",
            "A Plain Deal",
        ),
        "A patient accountant finds that he is very good at something he should never do.",
    ),
    (
        100088,
        "tt3581920",
        "The Last Lighthouse",
        "2023",
        "snow",
        "2023-01-15",
        (
            "The Lamp Goes Out",
            "Low Tide",
            "A Long Winter",
            "Hold the Rope",
            "What Remains",
            "Family Watch",
            "Left on the Quay",
            "In Time of Need",
            "Look for the Light",
        ),
        "Twenty winters after the lamps failed, a keeper walks a child to the far shore.",
    ),
    (
        66732,
        "tt4574334",
        "Stranger Signals",
        "2016",
        "dusk",
        "2016-07-15",
        (
            "The Empty Swing",
            "The Girl on Channel Six",
            "Static at Noon",
            "The Search Party",
            "The Flea Market",
            "The Thing Upstairs",
            "The Deep End",
            "The Other Side",
        ),
        "A boy disappears from a quiet town and the radios begin to answer back.",
    ),
    (
        19885,
        "tt1475582",
        "Holloway & Finch",
        "2010",
        "steel",
        "2010-07-25",
        ("A Study in Red Ink", "The Silent Teller", "The Long Wager"),
        "Two lodgers who should not get on solve the cases nobody else wants.",
    ),
)

# imdb_id, tmdb_id, name, year, palette, overview
MOVIES = (
    (
        "tt15239678",
        693134,
        "Red Desert: Part Two",
        "2024",
        "sand",
        "An heir without a house gathers the people of the deep desert and learns what the "
        "promise made about him will cost everyone else.",
    ),
    (
        "tt0816692",
        157336,
        "Farthest Light",
        "2014",
        "ink",
        "A crew leaves through a narrow door in the sky to look for somewhere else to live.",
    ),
    (
        "tt9362722",
        569094,
        "Paper Birds: Across the Great Divide",
        "2023",
        "rose",
        "A courier folds herself into other worlds and meets everyone who has her job.",
    ),
    (
        "tt0482571",
        1124,
        "The Understudy",
        "2006",
        "dusk",
        "Two stage magicians spend their lives trying to take each other's best trick.",
    ),
    (
        "tt1375666",
        27205,
        "Afterimage",
        "2010",
        "snow",
        "A thief who works inside other people's sleep is asked to leave something behind.",
    ),
)


def picture(size: tuple[int, int], seed: str, palette: str) -> Image.Image:
    """A sky, a sun, some soft shapes and two ridges. The same seed draws the same."""
    sky, ground, accent = PALETTES[palette]
    width, height = size
    ramp = Image.linear_gradient("L").resize(size)
    image = Image.composite(Image.new("RGB", size, ground), Image.new("RGB", size, sky), ramp)
    draw = ImageDraw.Draw(image, "RGBA")
    pick = random.Random(seed)
    radius = min(size) * pick.uniform(0.18, 0.3)
    across, down = width * pick.uniform(0.55, 0.85), height * pick.uniform(0.2, 0.42)
    draw.ellipse(
        (across - radius, down - radius, across + radius, down + radius), fill=(*accent, 230)
    )
    for _ in range(6):
        reach = min(size) * pick.uniform(0.08, 0.32)
        x, y = width * pick.random(), height * pick.random()
        tint = pick.choice((sky, ground, accent))
        draw.ellipse((x - reach, y - reach, x + reach, y + reach), fill=(*tint, 70))
    for level, shade in ((0.68, 0.62), (0.82, 0.38)):
        steps = 6
        ridge = [
            (width * step / steps, height * (level + pick.uniform(-0.09, 0.09)))
            for step in range(steps + 1)
        ]
        colour = tuple(int(part * shade) for part in ground)
        draw.polygon([*ridge, (width, height), (0, height)], fill=(*colour, 255))
    return image


def _save(folder: Path, name: str, size: tuple[int, int], palette: str) -> str:
    picture(size, name, palette).save(folder / name, "JPEG", quality=80)
    return name


def _weekly(first: str, names: tuple[str, ...]) -> list[dict]:
    start = date.fromisoformat(first)
    return [
        {"title": name, "air_date": (start + timedelta(weeks=step)).isoformat()}
        for step, name in enumerate(names)
    ]


def write(out: Path) -> tuple[Path, Path]:
    """Draw every picture and write the catalog. Returns the manifest and art folder."""
    art = out / "art"
    art.mkdir(parents=True, exist_ok=True)
    catalog: dict[str, list[dict]] = {"anime": [], "tv": [], "movies": []}
    for anilist, name, episodes, palette, banner, overview in ANIME:
        row = {"anilist_id": anilist, "title": name, "episodes": episodes, "overview": overview}
        row["poster"] = _save(art, f"anime-{anilist}.poster.jpg", POSTER, palette)
        if banner:
            row["banner"] = _save(art, f"anime-{anilist}.banner.jpg", ANIME_BANNER, palette)
        catalog["anime"].append(row)
    for tmdb, imdb, name, year, palette, first, names, overview in TV:
        catalog["tv"].append(
            {
                "tmdb_id": tmdb,
                "imdb_id": imdb,
                "title": name,
                "year": year,
                "overview": overview,
                "poster": _save(art, f"tv-{tmdb}.poster.jpg", POSTER, palette),
                "banner": _save(art, f"tv-{tmdb}.banner.jpg", BACKDROP, palette),
                "episodes": _weekly(first, names),
            }
        )
    for imdb, tmdb, name, year, palette, overview in MOVIES:
        catalog["movies"].append(
            {
                "imdb_id": imdb,
                "tmdb_id": tmdb,
                "title": name,
                "year": year,
                "overview": overview,
                "poster": _save(art, f"movies-{tmdb}.poster.jpg", POSTER, palette),
                "banner": _save(art, f"movies-{tmdb}.banner.jpg", BACKDROP, palette),
            }
        )
    manifest = out / "manifest.json"
    manifest.write_text(json.dumps(catalog, indent=1), encoding="utf-8")
    return manifest, art


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="Folder to write into")
    manifest, art = write(parser.parse_args().out)
    print(json.dumps({"manifest": str(manifest), "art_dir": str(art)}))


if __name__ == "__main__":
    main()
