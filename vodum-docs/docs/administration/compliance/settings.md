# Settings

<p class="vodum-location">Administration → Servers → Compliance → Settings</p>

The **Settings** tab shows each setting once, with the values of all the
servers shown.

### Choose the servers

- **Platform**: Plex or Jellyfin, with the number of servers of each. Only the
  platforms that have at least one server are offered, and the choice is
  hidden when you only use one. Settings are only compared within one
  platform.
- **Servers shown**: all servers of the platform, one group, or **Choose
  servers…** to tick servers in a list with a search field, then **Show these
  servers**.

### Where the values come from

The page works from the last read of each server kept in VODUM, so it opens
quickly even with many servers. The date of the oldest read is shown at the top
right; **Read again** reads the servers shown again, a few at a time, with a
progress counter. A server never read is read on its own when the page opens.
A server that cannot be read is listed above the settings with the reason and
left out of the counts.

Compliance checks and deployments also update the values they read.

### Read a line

The list has four columns:

| Column | What it shows |
|---|---|
| Setting | The name of the setting and its category. For a library setting, the library name comes first, for example *Films · Allow red band trailers*. |
| Values on the servers | How the servers are spread over the values, for example *Automatic ×15 servers · Prefer higher speed encoding ×3 servers*. A value found on one server only has no count. Up to three values are shown; the others are counted as "+N other values". |
| Recommended / expected | The recommended value (or the platform default), and the value expected by the profile when there is one. |
| Differences | How many servers differ from their profile, and how many are not as recommended. |

Values are highlighted when they differ between servers. Lines shown in a
neutral style are not counted as differences:

- *specific to each server*: settings expected to differ, such as the server
  name, ports or paths.
- *same setting under a different name on each server*: a setting that Plex
  names differently on each server, such as the GPU transcode limit, shown on
  one line.
- *library not on every server*: see [Libraries](../../server-configuration.md#libraries).

A dashed **Not present** value means the server did not return the setting.
Hover it, or open the side panel, for the reason.

Masked values (secrets, identifiers) are never stored, compared or shown.

### Filters

Search and **Category** narrow the list in every case. The other filters depend
on the number of servers shown.

**With several servers**, **Show** picks one view at a time. Picking a view
always replaces the previous one, and each view shows how many settings it
holds.

| View | Settings listed |
|---|---|
| All | Every setting. |
| Different values (default) | Settings that do not have the same value everywhere. Settings of a library missing on some servers are not counted as differences. |
| Different from profile | Settings where at least one server differs from its own reference profile, without counting local exceptions. Only offered when a server shown has a profile. |
| Not as recommended | Settings where at least one server differs from the value advised by Plex or Jellyfin. |
| With a recommendation | Settings for which Plex or Jellyfin advise a value. |

**With a single server**, there is no **Show** choice: its whole configuration
is listed. Settings that differ from its profile or from the recommendation are
still flagged in the **Differences** column.

In both cases, two boxes only add or remove settings, whatever the view, and
the counts follow them:

- **Include libraries** (ticked by default): the settings of each library.
- **Include advanced settings**: the settings Plex or Jellyfin mark as advanced.
  A search finds them even when the box is not ticked.

### Recommended values

For the settings where the official Plex or Jellyfin documentation advises a
value, such as the transcoder quality, hardware acceleration, HDR tone
mapping, secure connections, Relay or the database maintenance tasks, VODUM
shows it with the reason and a link to the source page. Recommendations are
only shown: VODUM never applies them on its own. Other settings show the
platform default.

### Side panel of a setting

Click a line to open its panel. It shows the recommended and expected values,
then the servers grouped by value, values with servers that differ from their
profile first. Long groups show their first 12 servers; **Show all** opens the
rest. Each server that differs from its profile shows the expected value and
**Keep as exception**. Press Escape or click outside to close the panel.

In **Manual remediation** mode, the panel can change the setting:

1. Tick the servers to change: one by one, or **Select all** next to a value
   shared by several servers. Above the value field, **Select off profile**,
   **Select not as recommended**, **Select all** and **Select none** work on
   every value at once. With one server, it is already ticked.
2. Choose the **New value**: a list for settings with choices, Yes/No, or a
   field. **Use the recommended value** fills it in.
3. **Apply…** opens the usual preview, which shows every change with
   its current value. Nothing is written before you confirm it there. Each
   server is then changed and read again to check the new value.

If the selected servers already have the chosen value, the panel says so and
**Apply…** stays off. One preview covers up to 50 servers; the panel
says when the selection is larger. A server's own name, ports or paths can be
changed this way, on that server only. Secrets and scheduled tasks cannot be
changed. In **Monitoring only** mode the panel is read-only.

#### Servers marked Not present

A server marked **Not present** did not return the setting at its last read.
Plex and Jellyfin list some settings only depending on other settings, the
hardware they detect or their version. For a library setting, the library does
not exist on that server. Such a server cannot be ticked; once it offers the
setting, click **Read again** and it can be changed.

#### Settings hidden by another setting

Plex hides some settings while another setting turns them off. For example
**Enable HEVC Optimization** is not returned while **Enable HEVC video
Encoding** is set to **Never**. The panel says so on the servers concerned,
and they can still be ticked:

- the preview also sets the other setting to its default value (here
  **HEVC/AV1 Sources Only**), and shows both changes;
- VODUM writes that setting first, then the hidden one;
- if the first change fails, the hidden setting is not written.

### Local exceptions

**Keep as exception** tells VODUM that one server keeps its own value for a
setting, for example a heavier transcoding setting on a more powerful machine.
The setting is no longer counted as a deviation for that server and is never
deployed to it.

A server kept as an exception shows **Local exception** in the panel, and the
line of the setting shows how many exceptions it has in the **Differences**
column. **Remove the exception** next to the server makes it follow its
profile again: a different value counts as a deviation again and can be
deployed. Adding or removing an exception never writes to the server and works
in both operating modes. The Overview shows how many exceptions a server has.

See the [complete guide](../../server-configuration.md) for related settings and limits.
