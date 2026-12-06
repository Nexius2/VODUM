# Collections

**Open in VODUM:** Media → Collections.

Collections creates and maintains curated collections in selected Plex or
Jellyfin libraries. Each saved configuration has a model, target libraries,
filters, publication choices and a schedule. Models differ in their source,
matching rules and provider capabilities; see [Models & sources](../collection-sources.md).

## Find the right guide

<div class="grid cards" markdown>


- **Choose a model**

    [Compare all 24 models](../collection-sources.md), including keys and acquisition.

- **Organize your library**

    [Genres, decades, quality, Family and recent titles](local-library.md).

- **Follow rankings**

    [IMDb, TMDb, MyAnimeList and AniList](rankings.md).

- **Explore countries and platforms**

    [Streaming availability and production geography](streaming.md).

- **Create themed selections**

    [Memoria, Spotlight, Seasonal, Kids, Awards and Hidden gems](discovery.md).

- **Clean up the server's own collections**

    [Sagas and origin collections](sagas.md), with a dry run first.

- **Maintain lists and runs**

    [Lists and story order](lists.md), then [configuration, inventory and schedules](configuration.md).

</div>

The workspace tabs are **Catalog**, **My collections**, **Origin collections**,
**Lists**, **History** and **Configuration**. Additional models in **More ways to discover** are
available to configure; they are not merely a roadmap.

## Before you start

1. Add and synchronize your [media server and libraries](../servers-libraries.md).
2. Open **Configuration** and configure the keys required by your model.
   Local models such as By genre, By decade, By quality, Family and Recently
   added need no TMDb key; see [Models & sources](../collection-sources.md).
3. Add any additional key required by the selected source, such as a
   MyAnimeList Client ID. AniList does not require its own API key.
4. For acquisition, configure a compatible Sonarr/Radarr server, its saved
   request defaults and the route on each destination library.

API keys are hidden when you come back to the settings; leaving a key field
empty keeps the saved key. Never paste a key into a collection name, description
or support request.

## Quick start: create a collection

1. Choose a model and give the configuration a recognizable name.
2. Select compatible movie/series libraries. A second library is available for
   models that support it; libraries remain separate publication targets.
3. Choose the source ranking, country, language, limits and filters offered by
   that model. A limit of zero means unlimited where the editor offers it.
4. Choose the publication/acquisition mode and schedule, then save.
5. Run **Preview** and inspect selected titles, missing titles and planned ARR work.
6. Run the configuration to publish or process acquisitions.

**Preview** changes nothing on your servers and sends nothing to Sonarr/Radarr.
A configuration in "ARR only" mode requests the missing media without creating
a collection. Home visibility, order and priority depend on what Plex or
Jellyfin supports.

<span id="collection-from-a-media-list"></span>
<span id="delete-a-custom-list"></span>
<span id="chronological-order-of-a-list"></span>
<span id="link-lists-to-franchise-configurations"></span>
<span id="list-posters"></span>

## Lists and story order

Use the [Lists & story order guide](lists.md) to create a Media list collection,
link lists to Franchise, edit chronology, manage posters or delete a custom list.

## Jellyfin display order

Jellyfin decides the order in which a collection is displayed. When one of the
selected libraries is on Jellyfin, the **Media order** option is replaced by an
explanation. With only Plex libraries, the option is available. In a mixed
Plex/Jellyfin configuration, the Plex library keeps the saved order.

## Inventory and shared settings

The library inventory is separate from the Plex/Jellyfin user sync and from
curation analysis. Check it in **Configuration** and refresh it before your
first run. See [Configuration & runs](configuration.md#library-inventory) for
keys, inventory failures, scheduling, visibility and acquisition modes.

## Run, stop and resume

Saved configurations can be edited, duplicated, turned on or off and run by hand.
Schedules need the global scheduler and the **Run collections** task to be enabled.
A run can wait while a server is unavailable, the library inventory is refreshing
or another collection is running: the configuration card says why.

**Stop** asks the run to stop at the next safe point; a request already sent to a
server finishes first. Long runs continue from where they stopped. Check the
current run and the history before starting the same work again.

## Understand the result

Open the run history to see the result per library, the titles and what was
sent to Sonarr/Radarr. A green configuration can still have titles that are not
in your library or are waiting to be downloaded: that is normal.


- **Information only**: fewer titles than the limit, downloads pending, known
  Jellyfin display limits. The run is still a success.

- **To review**: a failure to publish, to read the source, to set the artwork or
  to request a download.

When VODUM cannot match a title with certainty, it leaves it in place rather than
removing it. A collection that VODUM did not create is never overwritten, even
with the same name.

## Remove a configuration

The deletion window asks whether to also remove the collections created on your
servers. Read it carefully: deleting can remove more than the card. Create a
backup before deleting a configuration used on your servers.
