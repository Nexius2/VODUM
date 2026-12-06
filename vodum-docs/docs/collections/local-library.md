# Collections from your library

**Open in VODUM:** Media → Collections → Catalog → More ways to discover.

These models organize titles you already have. They never request downloads.
Run the [library inventory](configuration.md#library-inventory) first. Use
[Curation](../curation.md) if missing genres, dates or identifiers prevent a
title from being classified.

## By genre

Create one collection per genre found in the selected movie or series libraries.
Names follow the genre labels on Plex/Jellyfin, including their language. A title
with several genres can appear in several collections. Names of the same genre in different
languages or spellings (for example Musique, Music and Musical) share one
collection, named after the most common one. Close but distinct genres, such as
Biography and History, stay separate.

Untick genres you do not want. With all genres selected, newly found genres are
included automatically. Every matching title is included; there is no title
limit and no API key is required. Known genre families use bundled posters;
other genre names use the general Genres poster.

## By decade

Create one collection per original release decade, such as **1980s** or
**2000s**, for movies or series. Collection names follow the presentation language.
Untick decades you do not want; when all are selected, new decades are included
automatically. Every title with a usable release year is included, without a
title limit or API key.

Dedicated posters cover the 1900s through the 2030s. Other decades use the
general Decades poster. A missing or invalid release year cannot be classified.

## By quality

Create movie collections for **4K Ultra HD**, **Full HD 1080p**, **HD 720p** and
**Standard definition**. Select the tiers to keep. Every matching movie is included;
no API key or title limit is needed. Series libraries are not supported.

The tier comes from the video dimensions, with the server's resolution label as
a fallback. Width is considered so a widescreen movie cropped vertically is not
mistaken for a lower resolution. Unknown resolutions are left unclassified.
Refresh the inventory if an older snapshot has no video dimensions yet.

On Plex, genre, decade and quality collections use Plex's own release-date
order, so even very large libraries are published quickly. Their order cannot
be changed.

## Recently added

Select the newest additions by the date they entered the library, for movies
or series. This is different from the original release date: an old movie added
today can appear ahead of a new release. Choose a title limit and publication
options; no TMDb key is needed.

If addition dates are missing, refresh the inventory in **Configuration**.

## Family

Select local Family/Kids genre titles. **Top** sorts by the server's audience or
community rating; **Latest releases** sorts by original release date. Animation
alone does not qualify. Movies and series can be paired in one configuration.
No TMDb key is required.

An optional required audio language checks the actual local version. For a
series, every existing episode must offer that language. Regional variants
are accepted (for example French from France, Belgium or Canada). An uncertain
audio check preserves the existing publication rather than treating it as empty.

**Family** and **Kids** have different sources: [Kids](discovery.md#kids) discovers
titles available to stream in a country and can offer acquisition; Family only
uses your own library.

## Latest releases by country

Choose a country to select its **original languages**, then order local titles
by original release date. France includes French-language works from any
production country; a French dub alone does not qualify. Canada includes
English and French. The country is neither a streaming region nor a strict
production-country filter.

All matching release years are eligible by default; an optional title limit
can shorten the collection. This model never acquires missing titles. It does
need TMDb to resolve original languages from stable media identifiers. On a
large library, several runs may be needed to fill its language cache; deferred
lookups are reported and existing members are preserved on partial runs.

For grouping by production country, see [By continent](streaming.md#by-continent)
and [Top Country Media](streaming.md#top-country-media).
