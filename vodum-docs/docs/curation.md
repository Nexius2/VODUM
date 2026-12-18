# Curation

**Open in VODUM:** Media → Curation.

The **Curation** page (Media menu) lists the movies and shows of your Plex and
Jellyfin libraries that need attention, and helps you fix them.

Use [Collections](collections/index.md) to group titles for viewers; use Curation
to repair the underlying library metadata. Curation analysis and collection
inventory are separate background jobs. A correction can affect what future
collections select; refresh their inventory afterwards.

## Quick start

1. Set a [display language](servers-libraries.md#display-language) on your
   libraries. It is used to choose posters, ratings and matches.
2. Wait for the daily **Analyze media quality** task, or run it from **Tasks**.
3. Pick a filter, click a media and fix it in the side panel.

Start with one library and a few titles. Filter by library and search by title
before selecting a whole result set. A counter describes the last analysis,
not an immediate live scan. The page shows loading and retries; if it offers
**Retry**, use that action rather than assuming the library is empty.

## Filters

| Filter | Meaning |
| --- | --- |
| Without poster | The media has no poster, or a landscape one such as a frame of the video |
| Without content rating | The media has no content rating |
| Unmatched | The media is not linked to an online database, or (Jellyfin) it only has the id of its file name and no metadata |
| Duplicates | Separate items share an external identifier in the same library and edition, or one item has several files (as Plex's Duplicates filter); other editions are hidden by default |

**All issues** combines the checks. **Ignored media** lists titles you have
hidden and lets you restore them.

## Duplicates, editions and versions

The **Duplicates** card shows real duplicates: separate items of the same movie
and edition, and media with several files (the same movie several times, as in
Plex's **Duplicates** filter). A Plex movie's named editions, such as a Director's
Cut and a theatrical version, are separate editions rather than duplicates: they
are hidden until you tick **Show versions** on the card.
That choice is remembered in the browser. The edition name appears below the
title when available.

In a series library, a series also counts as a duplicate when some of its episodes
have several files. It appears once, with the number of episodes on its badge; its
panel lists each episode (S01E03…) and its files. Episodes are read by the library
analysis.

Jellyfin does not expose edition labels in the same way: editions stored in
separate folders can still be reported as duplicates. Check the files and
versions before acting. On Plex, a media with several files shows **Delete this
file** next to each file in its panel: only that file is deleted, the media and its
other files stay (Plex must allow media deletion). VODUM never merges or deletes
duplicates automatically; automatic correction applies only to posters, content
ratings and matches.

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

Tick media, or tick **Select this page** (the media shown). A banner then says
what is selected and offers **Select all N media in the list** (every media of the
filter, on every page) and **Clear selection**. Then use **Fix automatically** (or
**Refresh metadata**): each button shows how many media it will process.
The work runs in the background, in the **Apply curation corrections** task: you
can leave the page. Come back to see its progress, stop it, or read the summary
when it is finished (it closes by itself after 20 seconds). A correction started while another runs waits in a queue (up to 10) and starts when the ones before it are done; the progress bar lists the waiting ones, which you can cancel. Each fix is checked again after it is applied, and the
media that are fixed leave the list. The others need a manual correction.

A TMDb key in **Media → Collections → Configuration** gives more posters and ratings.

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
then fixes media after each run, only when the result is clear. These options
are off by default.

Set how many media it fixes per run under the cards (**Automatic correction:
up to … media per run**, 500 by default, at most 5000; the correction still
stops after 20 minutes). A media it could not fix (nothing reliable found, or an
error) is tried again only after 30 days, so each run moves on to other media.
Those media are counted beside the setting: fix them by hand from their card.

Every correction, manual or automatic, is written to **Logs** with the
`[curation]` tag: search for `[curation]` to find them. A failure is a warning
and gives its technical reason (for example `HTTP 404` for an image).

Turning on automatic correction authorizes later analysis runs to write the
enabled corrections to the media server. It is separate from selecting titles
and starting a one-off **Fix automatically** job. Keep it off for a check-only
workflow. No automatic duplicate deletion is performed.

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

## If a title still needs attention

| What you see | What to check |
| --- | --- |
| No results yet | Run **Analyze media quality** in **VODUM → Tasks** and read its result |
| An unmatched title has no suggestions | Correct its title/year, check metadata providers and locks, then retry the match |
| The match succeeded but metadata is incomplete | Wait for the server to fetch metadata, then refresh; Jellyfin needs an enabled metadata downloader |
| No suitable poster or content rating | Set the library display language/country and configure TMDb in Collections |
| A poster placeholder remains | Let **Artwork cache warmup** run, then revisit the page |
| A bulk job waits or stops with failures | Check Tasks, the server connection and **Logs**, searching for `[curation]` |
| A collection still uses old metadata | Refresh its [library inventory](collections/configuration.md#library-inventory), then preview/run it |

See [Tasks](tasks.md) for queue behavior and [Troubleshooting](troubleshooting.md)
for connection and loading failures.
