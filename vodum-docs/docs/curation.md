# Curation

The **Curation** page (Media menu) lists the movies and shows of your Plex and
Jellyfin libraries that need attention, and helps you fix them.

## Quick start

1. Set a [display language](servers-libraries.md#display-language) on your
   libraries. It is used to choose posters, ratings and matches.
2. Wait for the daily **Analyze media quality** task, or run it from **Tasks**.
3. Pick a filter, click a media and fix it in the side panel.

## Filters

| Filter | Meaning |
| --- | --- |
| Without poster | The media has no poster, or a landscape one such as a frame of the video |
| Without content rating | The media has no content rating |
| Unmatched | The media is not linked to an online database, or (Jellyfin) it only has the id of its file name and no metadata |
| Duplicates | Several media share the same TMDb, IMDb or TVDB id in one library |

## Fixing media

Open a media to see what is wrong with it. For an unmatched media, VODUM
searches at once by title and year, like **Identify** on the server (a title
left as a file name loses its year and tags first). An id written in the file
name, such as `{tmdb-603}` or `[tmdbid-603]`, is not needed: when there is one,
it only chooses between several results that have the right title and year.
On Jellyfin, when the server search finds nothing sure, the automatic fix also
searches TMDb by title and year. An automatic match always needs the same title
and year. Fix the match first: without it, the server
and TMDb have no poster or rating to propose.

- **Match**: choose the right title among the server suggestions.
  On Jellyfin, VODUM waits until the server has downloaded the metadata. If
  nothing comes, check that the media is not locked (Edit metadata) and that
  TheMovieDb is enabled in the library metadata downloaders.
- **Poster**: choose a poster from the server or TMDb.
- **Rating**: choose a rating for the library country.
- **Refresh**: ask the server to refresh the metadata.

Tick media, or use **Select displayed** (the media shown) or **Select all**
(every media of the filter, on every page), then **Fix automatically** (or
**Refresh metadata**).
The work runs in the background, in the **Apply curation corrections** task: you
can leave the page. Come back to see its progress, stop it, or read the summary
when it is finished (it closes by itself after 20 seconds). Each fix is checked again after it is applied, and the
media that are fixed leave the list. The others need a manual correction.

A TMDb key (Collections settings) gives more posters and ratings.

## Editing and deleting

**Edit** in the media panel opens an editor, like the ones of Plex and Jellyfin:
title, sort title, original title, year, release date, content rating, studio,
genres, tagline and summary, plus the TMDb, IMDb and TVDB ids on Jellyfin (on
Plex, ids change with the match). Only the changed fields are written, and they
are locked so that a metadata refresh keeps them. The poster can be changed
there too.

The editor opens with the values saved by the last analysis. They stay read-only
for a moment, until VODUM has read the current values on the server.

**Delete the media**, in the buttons of the media panel, deletes the media **and its
files** on the server, one media at a time, after a confirmation. This cannot be
undone.

- Plex: turn on **Allow media deletion** in Plex Settings > Library first.
- Jellyfin: the administrator account must be allowed to delete media.

## Automatic correction

Tick **Automatic correction** in the **Without poster**, **Without content rating**
or **Unmatched** card at the top of the page. The analysis task
then fixes up to 100 media per run, only when the result is clear. These options
are off by default.

Every correction, manual or automatic, is written to **Logs** with the
`[curation]` tag: search for `[curation]` to find them. A failure is a warning
and gives its technical reason (for example `HTTP 404` for an image).

## Ignored media

**Ignore this media** hides a media from the lists. Open **Ignored media** to
find it again and restore it.

## Plex posters

Plex always shows an image, even a frame of the video when it has no poster.
VODUM reads the start of each Plex poster during the analysis to see its shape,
several posters at a time, and remembers the result: later analyses only check
the posters that changed. On a very large library, if the first check does not
finish within 25 minutes, the next analysis goes on.

## Poster display

The posters of the page come from VODUM's image cache, so the page never waits
for the server. Missing posters are downloaded in the background by the task
**Artwork cache warmup** (every 30 minutes, up to 150 Curation posters per run)
and show on a later visit; until then the card shows the first letter of the title.

## Debug mode

When debug mode is on (Settings > System), an **Analysis** banner at the top of
the page shows the last analysis, the libraries that failed and how many Plex
posters are checked, with an **Analyze now** button.
