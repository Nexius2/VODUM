# FAQ

## General

**Does VODUM replace Plex or Jellyfin?**
No. VODUM manages users, subscriptions and access on top of your existing servers.

**Can I use Plex and Jellyfin together?**
Yes. VODUM manages several Plex and Jellyfin servers at once, and one person can
have accounts on several of them.

**Does Jellyfin have every Plex feature?**
Most features work on both. Some depend on what the server allows: for example,
Jellyfin cannot sort a collection in a custom order. Test a workflow on a few
users before using it widely.

## Collections and curation

**Which collection models need no source API key?**
By genre, By decade, By quality, Recently added and Family. Seasonal also offers
a library-only mode. Other models can use TMDb even when they only publish local
titles. See the [complete model comparison](collection-sources.md).

**Are “More ways to discover” models available?**
Yes. Those models are configurable from the Catalog, including Media list,
Hidden gems, genres, decades and quality. See [Collections](collections/index.md).

**Why does a collection not include a title I have?**
Check the inventory, library type, identifiers and model filters. “Country” can
mean streaming availability, origin or original language depending on the model.
Preview and History explain the result. See [configuration and runs](collections/configuration.md).

**Where is Curation, and does it delete duplicates automatically?**
Open **Media → Curation**. It finds metadata issues and duplicates. Automatic
fixes are opt-in and never delete duplicates. **Delete the media** is a separate,
confirmed action that deletes the media files. See [Curation](curation.md).

**Why is a Director's Cut listed as a duplicate?**
Plex named editions are distinguished and hidden until **Show versions** is on.
Jellyfin does not expose equivalent edition labels, so editions in separate
folders can still be reported as duplicates. Review before deleting anything.

## Users and subscriptions

**Are users deleted when their subscription expires?**
It depends on the expiration mode of the plan: VODUM can just track the status,
warn the user, or remove their access. See [Subscriptions](subscriptions.md#start-and-expiration).

**I changed access but nothing happened on the server.**
Changes are sent by a background task. Check [Tasks](tasks.md) and see
[Troubleshooting](troubleshooting.md#common-problems).

**Why did a button only "queue" the work?**
Actions that change Plex, Jellyfin or Sonarr/Radarr run in the background, so the
page does not freeze and the work can be retried if a server is busy. Follow
them in [Tasks](tasks.md).

## Administration

**I forgot my administrator password.**
See [Locked out of administration](troubleshooting.md#locked-out-of-administration).

**Which backup should I keep?**
The full ZIP: it contains everything needed to restore. A database-only backup
also needs the encryption key file. See [Backup & import](backup.md).

**Can I open VODUM to the internet?**
Only behind an HTTPS reverse proxy, after following the [Security](security.md)
checklist. The user portal can be public while administration stays private.

**Where can I get help?**
On the [Discord community](https://discord.gg/5PU7TnegZt) or on
[GitHub](https://github.com/Nexius2/VODUM). Include the version shown in **About**
and the anonymized logs.
