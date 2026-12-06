# History

<p class="vodum-location">Administration → Servers → Compliance → History</p>

The **History** tab sets the operating mode, starts deployments and lists the
previous ones.

### Deploy settings

1. In **History** > **New deployment**, choose what to apply: a profile, or the
   current settings of a server (secrets and server-specific values are left
   out, as when creating a profile).
2. Choose the targets: servers one by one, groups, or **All compatible
   servers**. Only servers of the same platform are used, up to 50, and never
   the source server itself.
3. Click **Preview changes**. VODUM reads the targets (nothing is written) and
   shows, per server, each setting that would change with its current and
   expected values. Settings that already have the expected value are not
   listed.
4. Untick the changes you do not want, then **Apply the changes** and confirm.
   This button only appears in manual remediation mode. **Discard** drops the
   preview.

Settings left out are shown with the reason:

| Reason | Meaning |
|---|---|
| Local exception of this server | The server keeps its own value (see [Local exceptions](../../server-configuration.md#local-exceptions)). |
| Not available on this server | The server, or its library of that name, does not have this setting. |
| Specific to this server or read-only | Secrets, identifiers, paths, ports, addresses, hardware devices, or values the server does not let VODUM change. Never deployed. |
| Network or remote access: left out by default | Tick **Include network and remote access settings** to deploy them. A wrong value can make a server unreachable. |

### What happens when you confirm

- Servers are changed one at a time, while the page shows the progress. A
  server is never changed by two deployments at the same time.
- After writing, VODUM reads each setting back from the server. A setting is
  **verified** only if the server returns the new value; otherwise it is
  **failed** with the reason (refused, not kept by the server, unreachable…).
- A failure on one server does not undo the others. **Retry failures** (per
  server) or **Retry all failures** applies only what failed.
- The compliance of a changed server is updated from the same read when the
  read covers its whole profile; otherwise at the next check.

How settings are written: Plex server settings and library options are sent
with the Plex API (`/:/prefs` and `/library/sections/{id}/prefs`). For
Jellyfin, VODUM reads the configuration section, changes only the chosen
settings and sends the section back (`/System/Configuration`, its named
sections and `/Library/VirtualFolders/LibraryOptions`, where library folders
are sent back unchanged).

**Previous deployments and fixes** lists the last 20 runs with their result.
Each run keeps the previous value of every changed setting, so you can see
what was changed; VODUM does not undo a deployment automatically.

See the [complete guide](../../server-configuration.md) for related settings and limits.
