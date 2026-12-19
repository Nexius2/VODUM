# Rankings & anime

**Open in VODUM:** Media → Collections → Catalog → More ways to discover.

These models start from an external chart. They publish matching titles in your
libraries and can request missing ones through Sonarr/Radarr when enabled.
Set the shared TMDb key in **Configuration**, then preview before publishing.

## IMDb Top

Choose the chart matching your library type:

| Movies | Series |
| --- | --- |
| Top 250 movies | Top 250 TV shows |
| Most popular movies | Most popular TV shows |
| Top 250 English-language movies | |
| Top box office (US) | |
| Bottom 100 movies | |
| Top 250 Indian movies | |
| Top 50 Tamil, Telugu or Malayalam movies | |

VODUM follows the chart order and resolves titles using IMDb identifiers.
An unavailable or incomplete source preserves the existing collection; a
failed fetch is not treated as an empty chart. The box-office chart is US-based,
not your chosen streaming country.

## TMDb Top

Choose **Top rated**, **Popular**, or **Trending** (today or this week), separately
for movies and series. Top rated reflects voting; popularity and trends change
over time. They are different rankings and do not measure viewing on your servers.

Up to 250 source titles are available per chart. Choose the title count, order,
presentation language and offered filters. A limit of zero uses the available
source pool; it does not make that pool unlimited.

## MyAnimeList

Choose **Top TV Anime**, **Top Anime Films** or **Most Popular Anime** with a
compatible library. Configure the **MyAnimeList Client ID** as well as the
shared TMDb key in **Configuration**.

Adult titles are excluded. Stable identifiers are needed to match anime across
catalogs and your library; a similar title alone is not enough for every match.

## AniList

Offers TV, movie and popularity charts with the same preview and publication
workflow. AniList needs no separate API key, but TMDb is still used for title
resolution. Adult titles are excluded.

## Reading the result

A source chart can contain more titles than your published collection: some
titles are absent locally, fail your filters or cannot be matched confidently.
Check **Preview** and **History** per library. Acquisition is a separate choice;
pending downloads do not mean the collection publication failed.

See [configuration and runs](configuration.md) for routes, modes, partial results
and differences between Plex and Jellyfin.
