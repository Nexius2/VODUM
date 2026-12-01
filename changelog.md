Changelog
Unreleased

These changes are currently listed as unreleased. Production deployment and validation are not implied.

### New
- **Curation** page (Media menu): find and fix movies and shows with no poster, no content rating, no match or duplicates, on Plex and Jellyfin, one by one or in bulk (background task **Apply curation corrections**). Includes an ignore list, a media editor, media deletion, optional automatic corrections after each analysis, and every fix is logged with the `[curation]` tag.
- New daily task **Analyze media quality** (runs once right after the upgrade).
- Libraries: new **display language** setting (Servers & libraries > Libraries), applied to the server library and used by default for new collections and Curation searches.
- Portal banners: new **Banners** tab on the User portal page to show a message to all users or to users of selected servers, with dates, level and optional close button. Portal page settings are now split into tabs.
- Dashboard: the **Tasks** card is replaced by a **Monitoring** card for the current month (plays, movies and series watched, hours, active viewers, top titles).
- Monitoring > Now playing: new **⋮** menu on each playback (history, media details, refresh, analyze on Plex, stop playback with an optional message).
- Servers: servers are grouped by type with a **Connections overview**; server details show users as a compact grid.

### Security
- **Settings > Security**: new optional **Reverse proxy addresses** and **Admin public URL** fields (`VODUM_TRUSTED_PROXY_NETS` and `VODUM_ADMIN_PUBLIC_URL` still take priority). Declaring your proxy does not block internet visitors.
- Proxy settings changes must be confirmed within 20 seconds through your public URL, otherwise the previous settings come back (also after a restart).
- Access refused (403) now shows a VODUM page explaining why and how to get back in.
- A brand-new install opened from the internet asks for a setup code printed in the container logs. Nothing changes on your local network.
- Failed sign-ins on an e-mail now lock only the address they came from, so nobody can lock you out of your account.
- Hardening: large request bodies refused on login and portal pages, portal sign-in no longer reveals whether an account exists, forged `X-Forwarded-Host` blocked, `Server-Timing` sent to admins only, redirects with a backslash refused.

### Changes and fixes
- Tasks: a short task no longer waits behind a long one.
- Faster Curation and Collections pages: posters come from VODUM's image cache, missing ones are downloaded in the background.
- Portal friend invitations: invited friends get a readable username from their e-mail and the default plan and duration instead of the sponsor's subscription. Existing users are unchanged.
- New users: with **Default subscription duration** at 0, users created by the admin or invited from the portal get no expiration date (instead of 90 days).
- Portal > Media requests: clearer help text for **Limit requests per user**, which applies with VODUM (Sonarr / Radarr) and Seerr.
- Collections: Plex "busy" errors (502, 503, 504) are retried, then the collection is postponed 10 minutes instead of failing.
- Streaming collections: a TMDb ID that no longer exists is skipped with a warning instead of an error.
- Jellyfin: movie and show libraries now count only movies and series, like Plex (lower **Items** figures after the next sync).
- Monitoring > Locations: much faster on large histories, fixes the `sql_budget_exceeded` failure.
- Mobile menu: tapping a group only expands it; the menu stays open until you pick a page.

