# Profiles

<p class="vodum-location">Administration → Servers → Compliance → Profiles</p>

A profile is a set of expected values for one platform. Create one in
**Profiles** > **New profile**:

- **Current settings of a server** copies the settings that can be changed,
  without secrets or values that belong to one machine (server name, paths,
  ports, addresses, hardware devices, identifiers) or scheduled tasks. The
  message after creation tells you how many settings were left out.
- **Leave out library settings**, when creating or importing from a server,
  keeps only the server settings.
- **Empty profile** starts with no settings; use **Import from a server** on
  the profile page to add some.

On the profile page you can rename the profile, edit or remove its values,
import the settings of another server of the same platform (only new settings
are added unless you tick **Also replace the values already in the profile**),
duplicate it, delete it and **Compare servers**, which opens the **Settings**
tab on its servers, on the **Different from profile** view.

**Applies to** lists the servers and groups the profile is meant for. A
profile only applies to servers of its own platform, even inside a mixed group.
Assigning a profile writes nothing to the servers.

### When profiles disagree

A server can get several profiles, directly and through its groups. If they
expect the same values, they are merged. If they expect different values for
a setting, **Reference per server** on the Profiles tab shows the number of
conflicting settings and asks you to choose the reference profile for that
server. You can change this choice at any time. A server without a profile is
shown as **No profile**.

See the [complete guide](../../server-configuration.md) for related settings and limits.
