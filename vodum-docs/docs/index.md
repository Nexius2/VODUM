---
title: What is VODUM?
hide:
  - toc
---

<div class="vodum-hero" markdown>

<span class="vodum-eyebrow">PLEX · JELLYFIN · SELF-HOSTED</span>

# Your media servers. One place to manage them.

VODUM is a self-hosted management platform for Plex and Jellyfin administrators.
It brings people, subscriptions, library access, playback monitoring and media
organization together, and gives members their own optional user portal.

<div class="vodum-actions" markdown>

[Install VODUM](getting-started.md){ .vodum-button .vodum-button--primary }
[Explore administration](navigation.md){ .vodum-button }
[Use the member portal](portal/index.md){ .vodum-button }

</div>
</div>

## What is VODUM?

VODUM connects to your existing media servers and keeps their administration in
one place. You can manage several Plex and Jellyfin servers together, while a
single person can hold media accounts on more than one server. Playback remains
in your Plex/Jellyfin apps; VODUM handles the management and visibility around it.

It runs on your own infrastructure with persistent storage for its configuration,
database and secrets. Install the Docker container through Unraid Community
Applications or Docker Compose, then connect the services you use.

## Manage people and their access

Keep user details, linked media accounts, subscriptions and library access
connected. Create and follow invitations, review pending access changes, merge
duplicate people when appropriate and manage each account's provider-specific
options. Protected owner/administrator accounts have restricted actions.

Subscription plans define durations, stream defaults and expiration behavior.
You can assign plans, grant extra days, manage referral rewards and decide
whether expiration only changes status, warns a user or removes access.

Email and Discord communications bring automatic notifications, reusable
templates, targeted campaigns and delivery history together. When enabled,
portal members can also write to you through a private support conversation.

## Monitor playback and your servers

The dashboard summarizes users, servers, collections and recent activity.
Monitoring provides current streams, playback quality and transcoding details,
session history, activity trends, locations, user/server reports and library
growth. Historical reports are prepared by background tasks.

Stream policies apply supported playback rules, with a history of enforcement.
Usage-risk reports help review repeated device or network patterns in context.
Compliance compares Plex/Jellyfin settings against reference profiles and can
apply explicitly reviewed changes in manual remediation mode.

## Organize and maintain your media

Collections create and maintain curated groups on selected libraries. Choose
from 24 models: lists and franchises, ratings and anime charts, streaming
platforms and countries, themes, tributes, hidden gems, recent titles, genres,
decades and video quality. Preview the result, choose publication options and
schedule future runs. Compatible models can optionally request missing titles
through Sonarr/Radarr routes.

Curation helps maintain the metadata behind those libraries: find missing or
unsuitable posters, missing content ratings, unmatched titles and duplicates.
Review editions and versions, choose matches and artwork, edit metadata or run
background corrections on a selection. Scheduled automatic fixes are opt-in.

## Give members their own portal

The optional portal lets members sign in and review their own profile, media
access, server status, subscription and personal playback. Where enabled, they
can request movies/shows, follow request results, read renewal instructions,
invite a friend or contact support.

You choose the available sections, sign-in methods, request services and limits.
The portal uses your application name and logo. Members see their own account;
the administration workspace remains separate.

## Run VODUM on your terms

Background tasks handle synchronization, access updates, collections, curation,
monitoring, notifications and backups. Schedules, run results and logs help
follow work that takes time. Full backups support recovery; read-only API tokens
can feed external dashboards such as Homepage or Grafana.

Features depend on the connected services and their capabilities. For example,
Plex and Jellyfin expose different collection sorting/promotion options.
Optional request services, SMTP and Discord need their own configuration.
Use trusted networking or a correctly configured HTTPS reverse proxy, and keep
the data volume and encryption key backed up.

## Choose your documentation

<div class="vodum-cards">
<a class="vodum-card" href="getting-started/"><span class="vodum-card-kicker">Installation</span><strong>Install, configure and upgrade</strong><span>Unraid, Docker Compose, first-run setup, persistent storage, security and troubleshooting.</span></a>
<a class="vodum-card" href="navigation/"><span class="vodum-card-kicker">Administration</span><strong>Find the same menu as in VODUM</strong><span>Dashboard, Monitoring, Users, Servers, Media and VODUM, with the tabs of each workspace.</span></a>
<a class="vodum-card" href="portal/"><span class="vodum-card-kicker">User portal</span><strong>Help for members</strong><span>Sign in, edit your profile, check your access, request media and read your subscription or playback history.</span></a>
<a class="vodum-card" href="whats-new/"><span class="vodum-card-kicker">Current development</span><strong>Read what's new</strong><span>Discover recent changes and the guides that explain how to use them.</span></a>
</div>

!!! info "Documentation and installed versions"
    These guides follow the current development of VODUM. A feature may require
    updating your installation. VODUM is beta software; create a full backup
    before each upgrade and check the relevant provider limits.
