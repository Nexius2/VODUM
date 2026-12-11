# User portal settings

<p class="vodum-location">Users → User portal</p>

This is the **administrator configuration** guide. If you are a member looking
for help with your profile, requests or subscription, open the separate
[User portal guide](portal/index.md).

The administration workspace has **Settings**, **Help and support** (when
enabled) and **Banners** (once the portal is enabled). Request-engine settings
are part of the Settings screen; see [Media request configuration](media-requests.md).


The user portal is an optional space at `/portal` where each of your users can
see their own account: subscription, media access, requests, server status and
support. It never gives access to VODUM administration.

![The My profile page of the portal (personal details blurred)](screenshots/portal-profile.png)

## Quick start

1. Open **User portal** in administration and enable the portal. A local test
   mode lets you try it before opening it to everyone.
2. Enter the final public address (`https://…`) and choose the sign-in methods.
3. Configure email sending, needed for account activation and password recovery.
4. Choose the visible sections, the support contact and the renewal information.
5. Run the readiness checks, then test with a real user account.

The readiness checks look at VODUM's settings only; they do not set up your
domain, certificate or reverse proxy. Read [Security](security.md#public-user-portal-checklist)
before opening the portal to the internet.

A section you disable disappears from the portal menu and its pages are blocked.

## Sign-in methods

Local (email and password), Plex and Jellyfin sign-in can each be turned on or
off. Local users activate the account they were invited to and can reset their
password. A Jellyfin sign-in is tied to its server. A user can link several
sign-in methods to the same account; linking may ask them to sign in again.

A user cannot sign in when their method is disabled, their account is inactive
or suspended, or their session has expired.

## What users see

| Page | Content |
| --- | --- |
| Profile | Their details; they can change the fields you allow and their password |
| Subscription | Plan, dates, limits and renewal information; [invite a friend](referrals.md) when enabled |
| Requests | Search and request movies and series ([Media requests](media-requests.md)) |
| System status | Their media accounts, libraries, and the status of their servers and request services |
| Monitoring | Their own playback, recent media and devices (IP addresses masked) |
| Support | Your contact details and, when enabled, a conversation with you |

The subscription status, library access and administrator roles stay under your
control. Payment links do not confirm a payment or renew anything automatically.

![The Personal monitoring page of the portal](screenshots/portal-monitoring.png)

## System status

This page shows the user their linked media accounts, their libraries and the
status of their servers. Request services only appear when they are routed to
the user's libraries. Offline services are listed first, with **Offline since**
when the start of the outage is known. **Refresh** reloads the last saved status;
it does not test the servers again. Server addresses and other users' access are
never shown.

## Support

In the **Help and support** tab of the **User portal** page (shown when the
section is ticked), set the help text, whether the support email is visible and
whether users can send quick messages. Their messages arrive in **Communications → Inbox**.

## Banners

The **Banners** tab of the **User portal** page, shown once the portal is
enabled, shows a message at the top of every portal page. For each banner, choose:

- the message, in plain text (line breaks are kept, it is not translated);
- the level: **Info**, **Warning** or **Important** (Important banners come first);
- who sees it: all users, or only users with an account on the selected servers;
- the start date and time and, optionally, the end (VODUM timezone);
- whether it is enabled and whether users can close it.

A closed banner stays hidden in that user's browser until you edit it. Use
**Preview a user portal** to see the banners a given user receives.

## Branding and phones

The portal uses your application name and logo. On phones it has quick links to
requests, subscription and profile, and a menu for the other pages; tables become
cards and renewal information opens in a panel.

See also [Portal permissions](user-portal-permissions.md) and the
[Portal API](portal-api.md).
