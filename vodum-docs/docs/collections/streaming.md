# Streaming & geography

**Open in VODUM:** Media → Collections → Catalog. Additional models appear in
**More ways to discover**. These models need the shared TMDb key.

## Choose what “country” means

| Model | Country or region means… |
| --- | --- |
| Top Streaming by Country | Where a title is offered by subscription streaming services |
| Top Streaming Worldwide | Streaming availability somewhere in the world or chosen continent |
| By platform | Availability on selected services in the chosen market |
| Top Country Media | Where the work originated |
| By continent | Production countries grouped into five continents |
| Latest releases by country | The country's original languages; see [local collections](local-library.md#latest-releases-by-country) |

Availability can change by country and date. A streaming collection describes
the source catalog, not what your Plex/Jellyfin server is licensed to stream
from another service. Only your local matching titles are published.

## Top Streaming by Country

Choose a country, media type, optional original language and title count.
VODUM combines the leading subscription services of that country, interleaving
their ranked titles and removing duplicates.

The ranking uses the official Netflix weekly country Top 10 where available,
then regional JustWatch popularity and a TMDb popularity fallback. A fallback
is shown as a warning. JustWatch access can change or become unavailable;
fallback results reflect TMDb popularity rather than regional viewing figures.
Rental, purchase-only and free-only offers are excluded.

Movies and series are handled separately. Optional acquisition uses the route
of each target library. “All media” means the model's available ranked pool,
not the entire streaming catalog.

## Top Streaming Worldwide

Choose worldwide availability or a continent. Candidates are ranked by global
TMDb popularity and must have a subscription offer in at least one country of
the chosen region. Movies and series are separate; rental or purchase alone
does not qualify.

This is a popularity ranking of streaming-available titles, not published
audience totals or a sum of the country model's charts. Discovery examines a
bounded pool (up to 100 candidates). Acquisition is optional.

## By platform

Choose a country and services offered there: Netflix, Prime Video, Disney+,
Apple TV+, Max, Paramount+, Canal+, Hulu or Peacock. Unavailable choices are
disabled for that country and media type. One configuration can publish several
platform collections. Their names include the country.

Membership uses subscription offers from TMDb's JustWatch watch-provider data.
Rental, purchase and free-only offers do not qualify. Availability is cached
for 24 hours, so a change may not appear immediately. Optional acquisition
requests identifiable missing titles through Sonarr/Radarr.

## Top Country Media

Choose a production/origin country and a **Top rated** or **Popular** chart.
The minimum vote count is adjustable (100 by default); up to 250 verified
candidates are available, separately for movies and series. Optional acquisition
is supported. This model is not a streaming-availability filter.

## By continent

Build local collections for **Africa**, **Americas**, **Asia**, **Europe** and
**Oceania**, based on production country. A co-production can belong to more
than one continent. Unknown production countries cannot be classified.

The model uses your library and TMDb enrichment where country information is
missing. It never requests downloads. Select the continents and an optional
per-collection limit. Large libraries can need several passes to resolve missing
countries; cached results are reused and partial runs preserve existing members.

Each continent has a bundled poster. Other models also use their dedicated
posters where provided; publication is applied on the next run.

## If a collection stays empty

Check the selected country's meaning, the library type and inventory, then
the source diagnostics in **History**. A title popular globally may not have a
subscription offer in your country. A source outage is not proof that your
library has no matches. See [configuration and runs](configuration.md).
