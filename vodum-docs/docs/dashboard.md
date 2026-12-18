# Dashboard

<p class="vodum-location">Dashboard</p>

The dashboard is the home page of administration. It summarizes your users by
status, your servers, collections, subscriptions, current playback, a short
monitoring summary and the latest logs. Each card opens the matching section.

![The administration dashboard](screenshots/dashboard.png)

## Collections card

This card appears once you have at least one collection. Each collection is
counted once, whatever the number of libraries:

- **Successful**: the last run succeeded on every selected library.
- **To review**: at least one library has a warning, a failure or no result yet.

A successful collection can still have titles missing from your libraries or
waiting to be downloaded by Sonarr/Radarr. Open [Collections](collections/index.md)
for the details per library.

## Monitoring card

This card sums up the last 30 days: plays (with today's plays below),
movies watched and series watched, next to the number of movies and series in
your libraries. Below, a chart shows the plays of each of the 30 days, with the hours
watched, the active viewers and the most watched movie and series (ranked by
number of viewers). Days follow the time zone set in VODUM. Plays are
counted like in Monitoring, a title watched on several servers counts once, and
the figures are updated about every 5 minutes. Library totals count movies and
series (not episodes) and add up the libraries of every server, so a title
present on two servers is counted twice.

## Loading

Some cards (usage history, subscriptions, server peaks, monitoring) appear a moment
after the page. A card that is still loading does not mean zero.

## On a phone

The bottom bar gives quick access to Dashboard, Users, Monitoring and Servers,
with a full menu for the other sections. Lists and tables become cards that are
easier to read and tap. Large tables keep a horizontal scroll.
