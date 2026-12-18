# Administration

This section follows the **administration UI**, with the same menu groups and
workspace tabs. Open the menu on the left, then choose the tab you are using
in VODUM. Guide names use the English interface; translated installations keep
the same grouping.

The documentation has four top-level tabs:
[Home](index.md) presents VODUM, [Installation](getting-started.md) covers setup
and upgrades, **Administration** explains management screens, and
[User portal](portal/index.md) helps members use their own interface.

## Administration menu

| In VODUM | What you can do | Guide |
| --- | --- | --- |
| **Dashboard** | Check users, servers, collections, playback and recent activity | [Dashboard](dashboard.md) |
| **Monitoring** | Follow live streams, history, locations, library growth and stream rules | [Monitoring](monitoring.md) |
| **Users → Users** | Manage people, linked media accounts, access and invitations | [Users](users.md) |
| **Users → Subscriptions** | Set plans, expiration rules and gifts | [Subscriptions](subscriptions.md) |
| **Users → Communications** | Inbox, campaigns, templates, delivery history and channel settings | [Communications](communications.md) |
| **Users → User portal** | Enable the portal, choose sign-in methods, permissions and requests | [Portal settings](user-portal.md) |
| **Servers → Servers & libraries** | Connect Plex/Jellyfin and request services; configure libraries and routes | [Servers & libraries](servers-libraries.md) |
| **Servers → Compliance** | Compare server settings with reference profiles and review changes | [Compliance](server-configuration.md) |
| **Servers → Migrations** | Move supported users and access between servers | [Migrations](migrations.md) |
| **Media → Collections** | Create collections, manage lists, preview and schedule publication | [Collections](collections/index.md) |
| **Media → Curation** | Find and fix posters, ratings, matches and duplicates | [Curation](curation.md) |
| **VODUM → Settings** | General, security, system and API options | [Settings](settings.md) |
| **VODUM → Backup & Import** | Back up, restore and import Tautulli history | [Backup & import](backup.md) |
| **VODUM → Tasks** | Run background work and review schedules and results | [Tasks](tasks.md) |
| **VODUM → Logs** | Diagnose failures and download anonymized logs | [Logs](logs.md) |
| **VODUM → Documentation / About** | Open these guides or check the installed version | [About](about.md) |

**Referrals** is inside the Users workspace, not a separate sidebar item.
**Libraries** is a tab of Servers & libraries. Collections has its own tabs for
**Catalog**, **My collections**, **Lists**, **History** and **Configuration**.
Some options only appear when their service is enabled, such as the
Communications inbox and the Monitoring tab for portal usage.

## Which settings page?

| You want to change… | Open… |
| --- | --- |
| Application language, time zone, administrator sign-in or scheduler | **VODUM → Settings** |
| Expiration behavior or subscription defaults | **Users → Subscriptions → Settings** |
| SMTP, Discord or notification timing | **Users → Communications → Settings** |
| Portal address, sign-in, visible sections or request limits | **Users → User portal** |
| TMDb/MyAnimeList keys or collection inventory | **Media → Collections → Configuration** |
| Library display language or Sonarr/Radarr route | **Servers → Servers & libraries → Libraries** |
| Server reference settings | **Servers → Compliance** |

## Start with a task

- **Install or update:** [Unraid and Docker Compose](getting-started.md).
- **Share a library:** [connect the server](servers-libraries.md), then [manage user access](users.md).
- **Organize movies and shows:** [choose a collection model](collection-sources.md).
- **Repair metadata:** [analyze and curate your media](curation.md).
- **Let members request titles:** [configure portal requests](media-requests.md).
- **Understand something waiting:** [background tasks](tasks.md) and [troubleshooting](troubleshooting.md).

On a phone, use the bottom navigation and its full menu. Within a workspace,
tabs may scroll horizontally; an action can open a full-screen side panel.

## Administration settings or member portal?

Members open `/portal` and see only the sections you enable: their profile,
subscription, requests, system status, personal monitoring and support.
Configure these from **Users → User portal** in administration. See
[the member guide](portal/index.md) and
[portal permissions](user-portal-permissions.md).

## Workspace tabs

The navigation under each menu mirrors the application's tabs:

| Workspace | Tabs |
| --- | --- |
| Monitoring | Overview, Now Playing, Location, Policies, Usage risk, Activity, History, Libraries, Users, Servers, User portal |
| Users | Users, Referrals, Referral settings; an opened user has General, Monitoring, Access, Notification history and Media information |
| Subscriptions | Plans, Assignments, Policies, Gifts, Settings |
| Communications | Inbox (when enabled), Campaigns, Templates, History, Settings |
| User portal (administration) | Settings, Help and support (when enabled), Banners (when enabled) |
| Servers & libraries | Servers, Libraries |
| Compliance | Overview, Settings, Profiles, Groups, History |
| Collections | Catalog, My collections, Lists, History, Configuration |

Settings, Curation and other single-page screens are listed directly. Additional
model guides sit under the Collections catalog. Technical references and
troubleshooting are linked from [Documentation](administration/documentation.md)
and the relevant screen; they are not extra top-level tabs.
