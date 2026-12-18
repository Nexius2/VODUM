# Media requests

<p class="vodum-location">User portal → Media requests</p>

Search for a movie or series you would like to watch, request it where allowed
and follow the result on this page. Your administrator chooses the request
service, destination libraries and any request quota. You do not need their API
keys or server addresses.

![The member media-request screen](../screenshots/portal-requests.png)

Search results appear directly below the search form. Recent requests remain
below the suggestions so you can choose a result before reviewing past requests.

## Request a title

1. Choose the offered movie/series search and enter a title.
2. Check the result's name, year and media type. For series, confirm the exact
   match if you are asked to choose between several shows.
3. Review any availability or already-requested information.
4. Submit once, then follow the recent-request entry.

Your portal can use VODUM's Sonarr/Radarr routes or a Seerr service. The
administrator has already selected the engine; you do not have to configure it.

## Understand the result

| Result or stage | What it means for you |
| --- | --- |
| Queued/waiting | The request was accepted for background processing |
| Verification | VODUM is checking availability, existing requests or a previous uncertain answer |
| Already present/requested | Another addition is not needed |
| Added/accepted by the service | The service accepted the request; download and library import may still be pending |
| Uncertain | The service may have accepted it, but VODUM could not confirm the response yet |
| Failed/refused | Read the reason and contact your administrator if needed |

The wording varies with the request engine. Reloading the page does not lose a
queued request. Check recent requests before submitting again, especially after
an uncertain answer. An accepted request is not a promise of immediate playback.

## Quotas and unavailable actions

If the portal says you reached a limit, wait for the displayed period or contact
your administrator. Pending work can count toward the limit. The interface may
also ask you to wait while too many requests are active.

If the page is absent, the request feature may be disabled. If no eligible
destination is available, your access or the request service may need attention.
Use [System status](system-status.md) and [Help and support](support.md).
