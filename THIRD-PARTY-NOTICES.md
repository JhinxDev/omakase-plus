# Third-party notices

The application code retains the original MIT license and copyright attribution
in LICENSE. Changes do not remove upstream authorship or imply unaided authorship.

Archivo is distributed under SIL Open Font License 1.1. Its full license,
copyright and source record are kept beside the bundled font in
src/omakase/plus/static/ARCHIVO-OFL.txt and ARCHIVO-SOURCE.md.

Service logos are unmodified vendor identity assets. Their source URLs, hashes
and dimensions are recorded in src/omakase/plus/static/services/provenance.json.
Trademarks remain with their owners; display does not imply endorsement.

Product screenshots show sample accounts, progress, ratings and availability.
Catalog posters and artwork originate from the referenced metadata providers.
The MIT code license does not grant rights to those images, trademarks or media.
Keep their provenance/disclosure and review redistribution separately. No movie,
episode, provider account, tracking subscription or API key is bundled.

Python dependencies are resolved by uv.lock and the generated hashed requirement
files. Their own licenses apply. Distributing a wheel, executable or container
requires preserving applicable dependency notices; this source notice is not a
complete SPDX inventory or a grant covering optional third-party services.

## Built-in Demo Mode Showcase Media (Blender Open Movies)

The iOS (`OmakasePlusPhone`) and Apple TV (`OmakasePlusTV`) Demo Mode streams
and artwork link directly over HTTPS to public Creative Commons showcase films
produced by the Blender Foundation and Blender Studio:

- *Big Buck Bunny*: (c) 2008 Blender Foundation / peach.blender.org, licensed under Creative Commons Attribution 3.0 (`CC BY 3.0`).
- *Elephants Dream*: (c) 2006 Blender Foundation / Netherlands Media Art Institute, licensed under Creative Commons Attribution 2.5 (`CC BY 2.5`).
- *Sintel*: (c) 2010 Blender Foundation / durian.blender.org, licensed under Creative Commons Attribution 3.0 (`CC BY 3.0`).
- *Tears of Steel*: (c) 2012 Blender Foundation / mango.blender.org, licensed under Creative Commons Attribution 3.0 (`CC BY 3.0`).

These sample assets are streamed directly from official Blender / public
reference CDNs at runtime only when a user enters Demo Mode and are not bundled
inside the application binaries or repository.

## The Movie Database (TMDB)

When an operator or user configures a TMDB API key or Read Access Token for
direct movie and TV catalog search, Omakase Plus queries the TMDB API. This
product uses the TMDB API but is not endorsed or certified by TMDB.

## Android app

The Android app in `android-source/` uses the QR Code generator library
(`io.nayuki:qrcodegen`), copyright Project Nayuki, under the MIT License, and
AndroidX, Jetpack Compose, Kotlin, OkHttp and kotlinx libraries under the
Apache License 2.0. A released app has to show these licenses.
