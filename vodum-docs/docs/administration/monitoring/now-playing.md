# Now Playing

<p class="vodum-location">Administration → Monitoring → Now Playing</p>

Follow streams currently playing on your Plex and Jellyfin servers. Read the
user, server, media, player, progress and playback method before taking action.

The quality line shows the source resolution, codec and HDR information. When
transcoding, it also shows the quality delivered to the player, for example
`4K HEVC HDR → 1080p H.264`. A playback can change while the page refreshes.

If the list looks old, check the session collection task and server reachability.
A failed poll can leave the previous snapshot visible briefly; it is not proof
that every stream stopped. Stream rules are configured in **Policies**.

See the [complete guide](../../monitoring.md) for related settings and limits.
