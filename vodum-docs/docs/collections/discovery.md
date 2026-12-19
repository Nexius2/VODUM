# Themes & discovery

**Open in VODUM:** Media → Collections → Catalog. Some models are under
**More ways to discover**. Use **Preview** to check the selected titles before
publishing or enabling acquisition.

## Memoria

Create tributes to actors and directors who recently passed away. VODUM detects
recent deaths through Wikidata, confirms identities and dates through TMDb, and
selects the person's movies or series already in your libraries. Movie and series
libraries can be paired. The shared TMDb key is required; acquisition is optional.

Set how long tributes remain, the title limit and the maximum number of people
(four by default). These are separate limits: one person can have a tribute in
each compatible library. Retention starts at first detection and is not reset
by every run. Empty tributes are not created; later arrivals can fill one until
it expires. At the people limit, a newly confirmed tribute replaces the oldest.
Expiry removes the collection, never its media files.

## In the spotlight

A rotating selection of **local movies** with a recent digital-release event.
VODUM checks TMDb release dates, freshness, popularity, ratings and related
signals, then verifies the required audio language on the local version.
Presentation language and audio language are independent.

The editor offers retention, digital-release window, score threshold, required
audio and an optional title cap. Defaults include 30 days of retention, a
30-day digital-release window and a minimum score of 65/100. No acquisition is
available. A recent library addition alone does not qualify an older movie.

Manual additions to the owned collection receive their own retention period.
A manual removal blocks automatic reintroduction for 30 days. At expiry, a new,
later digital-release event is needed for reintroduction. Preview simulates the
cycle without changing the server. An empty selection can be a valid result;
read the rejection reasons in History before changing thresholds.

## Seasonal

Create **movie** collections for selected holidays and cultural events, using
the country and display periods shown in the editor. Events include Christmas,
Halloween, New Year, Valentine's Day, Easter, summer and the supported national
and cultural celebrations. Available dates depend on the selected country.

Choose a selection mode:

| Mode | Source | TMDb key | Acquisition |
| --- | --- | --- | --- |
| Web lists | Bundled references to public themed lists | Required | Optional for missing list titles |
| Library only | Local genres, labels, titles and summaries | Not required | No |
| Both | Union of the two sources | Required | Only missing titles from the web source |

Local theme detection is approximate. An explicit tag such as
`seasonal:halloween` or `seasonal:christmas` assigns a movie to that theme;
`seasonal:independence:FR` targets France's national celebration.

Collections are published during their display window and removed afterwards,
without deleting media. The limit applies per event. The default random order
is stable for the local day; the editor also offers other orders. An unavailable
web list preserves existing members during a partial run. Cleanup outside the
window does not depend on the source being available.

## Kids

Discover Family movies and Kids series available to stream in the selected
country, ordered by TMDb popularity. **Top** uses every release year;
**Top latest** restricts releases to the last 365 days. Animation alone does not
qualify. Subscription, free and ad-supported offers are included for this model.

TMDb is required. Original-language filtering is separate from presentation
language. Acquisition is optional, except when an audio requirement means the
local tracks must first be verified. For series, every existing episode must
have the required language. Compare with [Family](local-library.md#family), which
only uses your library and needs no API key.

## Award Winners

Choose **Oscars**, **BAFTA**, **Golden Globes**, **Emmys**, **Cannes**, **Césars**,
**Berlinale** or **Venice**, then the latest available edition, one year or all
years. The source covers selected principal winning movie/show categories,
not every category or nominee. “Latest” means the latest edition with available
winners, not a future ceremony.

Movie awards need movie libraries; Emmys need series; Golden Globes can cover
both. Configure the shared TMDb key to resolve winner identifiers. Set the title
limit, order and optional acquisition. An unavailable or malformed source keeps
the published collection rather than replacing it with an empty result.

## Hidden gems

Discover highly rated but currently less popular movies and series using TMDb.
Defaults are a rating of at least **7.5/10**, at least **200 votes**, popularity
of at most **10**, and **30 titles**. All three source criteria must be met and
can be adjusted. TMDb popularity is an evolving index, not a percentage or an
IMDb score.

Adult, unreleased and incomplete entries are excluded. The bounded source pool
contains up to 250 eligible candidates per media type. A zero title limit uses
that pool. TMDb is required and acquisition is optional. Partial or unavailable
discovery preserves the existing publication.

## Lists rather than automatic discovery

Use [Media list or Franchise](lists.md) when you want to choose the exact source
list and maintain its entries or story order yourself. These models are distinct
from a seasonal theme, a ranking or a rotating editorial selection.
