-- The year AniList gives each anime. It tells same-named shows apart when their
-- folders carry a year and no {anilist-N} tag.
CREATE TABLE anime_release_years (
    anilist_id INTEGER PRIMARY KEY CHECK (anilist_id > 0),
    release_year INTEGER NOT NULL CHECK (release_year BETWEEN 1870 AND 2200)
);
