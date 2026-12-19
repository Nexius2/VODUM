# Configuration & runs

**Open in VODUM:** Media → Collections. The workspace has five tabs:

| Tab | Use it to… |
| --- | --- |
| Catalog | Choose a model, including More ways to discover |
| My collections | Edit, duplicate, enable, preview or run saved configurations |
| Lists | Maintain VODUM/custom lists, entries, story order and Franchise links |
| History | Read run results, selected media and acquisition outcomes per library |
| Configuration | Save source keys, review shared options and refresh library inventory |

## Source keys

Configure the shared TMDb API key or read token for models that use TMDb.
MyAnimeList additionally needs a Client ID; AniList needs no separate key.
The model guide's [requirements table](../collection-sources.md) identifies
models that need neither key. In particular, Recently added, Family, By genre,
By decade, By quality and Seasonal's library-only mode do not need TMDb.

Saved secrets are hidden when you return. Leaving a key field blank keeps its
saved value. Presentation language controls names and metadata; it is separate
from an original-language filter or a required local audio language.

## Library inventory

The inventory is a shared snapshot of your Plex/Jellyfin movie and series
libraries. Import libraries first using Plex/Jellyfin sync, then complete the
inventory before running collections that depend on it. Collection inventory
and [curation analysis](../curation.md) are separate tasks.

In **Configuration**, review each library's state, media count, last complete
read and duration. **Refresh inventory** queues a new scan. The scheduled
inventory normally runs 12 hours after the previous run finishes; it uses the
collections queue, so it can wait behind active work. The scheduler must be on.

A failed or incomplete scan does not overwrite the last complete snapshot.
Missing, failed or too-old inventory is reported rather than interpreted as
an empty library. Successful libraries remain usable even if another server
failed. Check the per-library error and connection in Servers & libraries,
then refresh again. A new inventory also picks up corrected metadata and video
dimensions needed by quality collections.

## Publication and acquisition

| Choice | Effect |
| --- | --- |
| Publish | Maintain collections on the chosen Plex/Jellyfin libraries |
| Private | Publish without the model's public Plex promotion choices |
| ARR only | Request missing titles without creating a collection, where supported |
| Optional acquisition | Publish local matches and request eligible missing titles |

Acquisition needs a compatible **Radarr** route for movies or **Sonarr** route for
series on each destination library, with saved request defaults. Seerr's portal
request engine does not replace these collection routes. Local-only models do
not offer acquisition. Titles already present/requested are not requested again,
and uncertain identities are never acquired.

**Preview** reads sources and plans the result without publishing or submitting
downloads. A movie/series pair is one saved configuration but two independent
publication targets; check the result of each.

## Visibility, priority and order

Plex can display collections on **Home**, **Friends' Home** and **Library
recommendations**. These destinations are independent of whether the
configuration is enabled. With all off, a collection can remain in its library.
Jellyfin does not support the same promotion controls.

Priority affects supported presentation placement. Membership order is a
different setting: Plex can apply custom order, including [story order](lists.md#chronological-order-of-a-list).
Jellyfin decides BoxSet sorting itself. In a mixed configuration, Plex keeps
the saved order and Jellyfin's limitation is shown in the editor.

Bundled posters are uploaded during publication. The genre, decade and quality
series includes dedicated artwork, with decade posters through the 2030s.
Unknown genre families and other decades use their general poster.

## Schedule, stop and resume

Enable the global scheduler, **Run collections** and the individual configuration
to run on schedule. Times follow VODUM's configured time zone. A configuration
can wait for inventory, another collection or a temporarily unreachable server;
read its status before starting the same work again.

**Stop** takes effect at a safe point. A remote request already sent may finish
first. Large publications can continue over several passes, reusing confirmed
progress. Check History and Tasks before retrying an uncertain acquisition.

## Read a result

Check **History** per library for present/missing titles, deferred work, warnings
and acquisition outcomes. Missing titles or pending downloads can coexist with
a successful publication. An empty valid selection differs from a failed source
or missing inventory. Partial discovery preserves existing members instead of
removing them on uncertain evidence.

VODUM only manages collections it owns. A collection created elsewhere with
the same name is a conflict, not an object to adopt or overwrite. Resolve the
conflict on the server after checking which collection to keep.

## Disable or remove

Read the action's confirmation: some models retire their owned collections when
disabled, and removing a configuration can also remove its server collections.
Expiry and collection cleanup do not delete the underlying media files. This is
different from **Delete the media** in Curation, which can delete the files.
Back up before removing a configuration used on your servers.
