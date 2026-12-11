# Collections: models & sources

**Open in VODUM:** Media → Collections → Catalog. The catalog has seven main
cards and 17 additional models under **More ways to discover**. All 24 models
below are implemented. The editor offers compatible libraries and options.

## Choose a model

“Movies + series” means the model supports either type, with pairing where
offered. Each library remains a separate publication target. “Optional”
acquisition requires compatible Sonarr/Radarr routes; it is never enabled
just by choosing a model.

| Model | Media | TMDb key | Acquisition | Detailed guide |
| --- | --- | --- | --- | --- |
| Memoria | Movies + series | Required | Optional | [Tributes](collections/discovery.md#memoria) |
| In the spotlight | Movies | Required | No | [Rotating local selection](collections/discovery.md#in-the-spotlight) |
| Sagas | Movies | Required | No | [TMDb sagas, replaces Plex/Jellyfin duplicates](collections/sagas.md) |
| Top Streaming by Country | Movies + series | Required | Optional | [Regional rankings](collections/streaming.md#top-streaming-by-country) |
| Top Streaming Worldwide | Movies + series | Required | Optional | [World or continent](collections/streaming.md#top-streaming-worldwide) |
| Seasonal | Movies | Web/both modes only | Web titles only | [Events and local themes](collections/discovery.md#seasonal) |
| Latest releases by country | Movies + series | Required | No | [Original language and release date](collections/local-library.md#latest-releases-by-country) |
| Media list | Movies + series | Required | Optional | [One selected list](collections/lists.md#media-list-or-franchise) |
| Hidden gems | Movies + series | Required | Optional | [Ratings, votes and popularity](collections/discovery.md#hidden-gems) |
| AniList | Movies + series | Required | Optional | [Anime charts](collections/rankings.md#anilist) |
| MyAnimeList | Movies + series | Required + MAL Client ID | Optional | [Anime charts](collections/rankings.md#myanimelist) |
| IMDb Top | Movies + series | Required | Optional | [IMDb charts](collections/rankings.md#imdb-top) |
| Recently added | Movies + series | No | No | [Library addition dates](collections/local-library.md#recently-added) |
| Kids | Movies + series | Required | Optional; audio restriction applies | [Streaming discovery](collections/discovery.md#kids) |
| TMDb Top | Movies + series | Required | Optional | [Ratings, popularity and trends](collections/rankings.md#tmdb-top) |
| Family | Movies + series | No | No | [Local Family/Kids genres](collections/local-library.md#family) |
| Award Winners | Depends on award | Required | Optional | [Winning titles and editions](collections/discovery.md#award-winners) |
| Top Country Media | Movies + series | Required | Optional | [Country of origin](collections/streaming.md#top-country-media) |
| Franchise | Movies + series | Required | Optional | [One collection per linked list](collections/lists.md#media-list-or-franchise) |
| By continent | Movies + series | Required for enrichment | No | [Production countries](collections/streaming.md#by-continent) |
| By platform | Movies + series | Required | Optional | [Selected streaming services](collections/streaming.md#by-platform) |
| By genre | Movies + series | No | No | [All matching local titles](collections/local-library.md#by-genre) |
| By decade | Movies + series | No | No | [Release decades through 2030s and beyond](collections/local-library.md#by-decade) |
| By quality | Movies | No | No | [4K, 1080p, 720p and SD](collections/local-library.md#by-quality) |

## Shared and additional keys

Save source keys in **Media → Collections → Configuration**. TMDb is needed by
external discovery and models that enrich local metadata, but not every model.
MyAnimeList additionally needs its own Client ID; AniList needs no separate key.
For a first collection without source keys, choose By genre, By decade, By
quality, Family or Recently added. Complete the library inventory first.

## Anime collections

[MyAnimeList and AniList](collections/rankings.md) provide TV, movie and popularity
rankings. Adult titles are excluded. Stable identifiers can be necessary even
when names look similar.

## By genre, decade and quality

These models read only your library and publish every matching title without a
title cap. Select the groups to keep. Quality is movies only and needs video
resolution in the inventory. See [Your library](collections/local-library.md).
Dedicated decade posters cover the 1900s through the 2030s.

## By platform

Choose the country and supported services, then publish the matching local
titles. Subscription availability is different from production country and from
the country ranking. See [Streaming & geography](collections/streaming.md).

## Publication and acquisition are separate

Preview changes nothing on your servers. Publication groups local titles;
optional acquisition requests eligible missing ones. Some models are local-only
and never request downloads. Plex and Jellyfin also differ in visibility and
collection ordering. See [Configuration & runs](collections/configuration.md).

## Bundled franchise lists

VODUM supplies 52 editable movie/series lists. **Franchise** creates a collection
per linked list when at least two distinct local titles match. **Media list**
uses one selected list without that two-title threshold. Both are managed in
**Lists**; see [list membership, story order and links](collections/lists.md).
