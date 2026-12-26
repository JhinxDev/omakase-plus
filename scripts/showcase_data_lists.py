"""Sample data for the Movies and TV Shows lists of the next web design.

Two things the shared demo does not give these pages: the saved place of a film or
show (the demo writes it as a web player resume, while local storage mode reads the
table the real player fills) and a Watched tab that holds only watched movies.
"""

from __future__ import annotations


def configure(app, routes, catalog, uid: int) -> None:
    from omakase.plus import movies_routes, tv_routes
    from omakase.plus.movies import MovieService
    from omakase.plus.web_playback_navigation import catalog_resume_progress

    def saved_places(db, scope, domain, *, cloud=False):
        return catalog_resume_progress(db, scope, domain)

    movies_routes.catalog_resume_progress = tv_routes.catalog_resume_progress = saved_places

    listed = MovieService.list

    async def movie_list(self, user_id, *, view="all", **extra):
        cards = await listed(self, user_id, view=view, **extra)
        if view != "completed":
            return cards
        finished = {
            row[0]
            for row in self.db.execute(
                "SELECT imdb_id FROM movie_history"
                " WHERE user_id=? AND status='completed' AND status_source!='none'",
                (user_id,),
            )
        }
        return [card for card in cards if card["imdb_id"] in finished]

    MovieService.list = movie_list
