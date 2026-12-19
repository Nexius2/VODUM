"""Read-only portal usage aggregates, independent of media monitoring."""
from datetime import datetime, timedelta, timezone
import json
from db_manager import isolated_read_operation
from core.monitoring.periods import normalize_period

# Days of each shared Monitoring period, counting today.
PERIOD_DAYS = {'7d': 7, '30d': 30, '6m': 182, '12m': 365}
# Former day counts of this tab, still accepted from saved links.
LEGACY_DAYS = {7: '7d', 30: '30d', 90: '6m'}
# Beyond this many days the chart shows one point per week.
DAILY_TIMELINE_MAX_DAYS = 92

REQUEST_PAGE_SIZES = (10, 20, 50, 100)
REQUEST_ROWS_KEPT = 100
# Older invitations carry no invited user: the friend the member created
# within this many seconds before the event is shown instead.
INVITATION_MATCH_SECONDS = 120
# Latest Recent activity rows kept in a prepared view (100 pages of 10).
EVENT_ROWS_KEPT = 1000


def _page_size(value):
    return value if value in REQUEST_PAGE_SIZES else 10


def _slice_page(rows, page, per_page):
    pages = max(1, (len(rows) + per_page - 1) // per_page)
    page = min(max(1, int(page)), pages)
    offset = (page - 1) * per_page
    return rows[offset:offset + per_page], page, pages


def portal_period(value):
    """The shared Monitoring period of a request, former day counts included."""
    if isinstance(value, int) or str(value).isdigit():
        return LEGACY_DAYS.get(int(value), '30d')
    return normalize_period(value)


def _first_portal_day(db, today):
    row = db.query_one("SELECT MIN(day) AS day FROM ("
                       "SELECT MIN(date(created_at)) AS day FROM portal_sessions UNION ALL "
                       "SELECT MIN(date(created_at)) FROM portal_audit_events)") or {}
    try:
        return min(today, datetime.strptime(row['day'], '%Y-%m-%d').date())
    except (TypeError, ValueError):
        return today


def _events_page(db, start, page, per_page):
    count = (db.query_one("SELECT COUNT(*) AS n FROM portal_audit_events WHERE created_at>=?", (start,)) or {})['n']
    pages = max(1, (count + per_page - 1) // per_page)
    page = min(max(1, int(page)), pages)
    events = [dict(row) for row in db.query(
        "SELECT e.created_at,e.event_type,e.outcome,u.username,a.vodum_user_id "
        "FROM portal_audit_events e LEFT JOIN portal_accounts a ON a.id=e.portal_account_id "
        "LEFT JOIN vodum_users u ON u.id=a.vodum_user_id WHERE e.created_at>=? "
        "ORDER BY e.created_at DESC,e.id DESC LIMIT ? OFFSET ?", (start, per_page, (page - 1) * per_page))]
    return count, events, page, pages


def _friend_invitations(db, start):
    """Friend invitations of the period, newest first, with the invited user."""
    counts = {'total': 0, 'sent': 0, 'failed': 0}
    rows = []
    for source in db.query(
        "SELECT e.created_at,e.outcome,e.details_json,u.username,a.vodum_user_id "
        "FROM portal_audit_events e LEFT JOIN portal_accounts a ON a.id=e.portal_account_id "
        "LEFT JOIN vodum_users u ON u.id=a.vodum_user_id "
        "WHERE e.event_type='friend_invitation' AND e.created_at>=? "
        "ORDER BY e.created_at DESC,e.id DESC", (start,)):
        row = dict(source)
        try: details = json.loads(row.pop('details_json') or '{}')
        except (ValueError, TypeError): details = {}
        invited = details.get('invited_user_id') if isinstance(details, dict) else None
        counts['total'] += 1
        counts['sent' if row['outcome'] == 'success' else 'failed'] += 1
        if len(rows) < REQUEST_ROWS_KEPT:
            rows.append({**row, 'invited_user_id': invited if isinstance(invited, int) else None})
    used = {row['invited_user_id'] for row in rows if row['invited_user_id']}
    for row in rows:
        if row['invited_user_id'] or row['outcome'] != 'success' or not row['vodum_user_id']:
            continue
        for match in db.query(
            "SELECT id FROM vodum_users WHERE referrer_user_id=? AND created_at<=? "
            "AND created_at>=datetime(?,?) ORDER BY created_at DESC,id DESC",
            (row['vodum_user_id'], row['created_at'], row['created_at'], f'-{INVITATION_MATCH_SECONDS} seconds')):
            if match['id'] not in used:
                row['invited_user_id'] = match['id']
                used.add(match['id'])
                break
    invited = {}
    ids = sorted(used)
    for offset in range(0, len(ids), 500):
        chunk = ids[offset:offset + 500]
        invited.update({user['id']: dict(user) for user in db.query(
            f"SELECT id,username,email,status FROM vodum_users WHERE id IN ({','.join('?' * len(chunk))})", chunk)})
    for row in rows:
        user = invited.get(row['invited_user_id']) or {}
        if not user:
            row['invited_user_id'] = None
        row.update(invited_username=user.get('username'), invited_email=user.get('email'),
                   invited_status=user.get('status'))
    return rows, counts


def load_portal_usage_view(db, period):
    """Background view of a period: the kept rows of every table, so Next,
    Previous and the page size are served from it at once."""
    usage = load_portal_usage(db, period, 1, include_live=False, request_per_page=max(REQUEST_PAGE_SIZES),
                              users_per_page=max(REQUEST_PAGE_SIZES), invitation_per_page=max(REQUEST_PAGE_SIZES))
    usage['events'] = _read_events_page(db, usage['start'], 1, EVENT_ROWS_KEPT)[1]
    return usage


@isolated_read_operation
def _read_events_page(db, start, page, per_page):
    return _events_page(db, start, page, per_page)


def page_portal_usage(usage, *, page=1, request_page=1, request_per_page=10, events_per_page=10,
                      users_page=1, users_per_page=10, invitation_page=1, invitation_per_page=10):
    """The requested pages of a prepared period view, without any database read."""
    usage = dict(usage)
    usage['request_per_page'] = _page_size(request_per_page)
    usage['users_per_page'] = _page_size(users_per_page)
    usage['events_per_page'] = _page_size(events_per_page)
    usage['media_requests'], usage['request_page'], usage['request_pages'] = _slice_page(
        usage.get('media_requests') or [], request_page, usage['request_per_page'])
    usage['invitation_per_page'] = _page_size(invitation_per_page)
    usage['friend_invitations'], usage['invitation_page'], usage['invitation_pages'] = _slice_page(
        usage.get('friend_invitations') or [], invitation_page, usage['invitation_per_page'])
    usage['users'], usage['users_page'], usage['users_pages'] = _slice_page(
        usage.get('users') or [], users_page, usage['users_per_page'])
    usage['events'], usage['page'], usage['pages'] = _slice_page(
        usage.get('events') or [], page, usage['events_per_page'])
    return usage


@isolated_read_operation
def load_portal_usage(db, days='30d', page=1, *, include_live=True, request_page=1, request_per_page=10,
                      events_per_page=10, users_page=1, users_per_page=10, invitation_page=1,
                      invitation_per_page=10):
    period = portal_period(days)
    page = max(1, int(page))
    request_per_page = _page_size(request_per_page)
    events_per_page = _page_size(events_per_page)
    users_per_page = _page_size(users_per_page)
    invitation_per_page = _page_size(invitation_per_page)
    today = datetime.now(timezone.utc).date()
    first_day = (today - timedelta(days=PERIOD_DAYS[period] - 1) if period in PERIOD_DAYS
                 else _first_portal_day(db, today))
    days = (today - first_day).days + 1
    start = first_day.isoformat()
    sessions = dict(db.query_one(
        "SELECT COUNT(*) AS logins, COUNT(DISTINCT portal_account_id) AS users "
        "FROM portal_sessions WHERE created_at >= ?", (start,)) or {})
    stats = dict(db.query_one(
        "SELECT COUNT(*) AS events, "
        "SUM(event_type='friend_invitation' AND outcome='success') AS invitations, "
        "SUM(event_type IN ('profile_updated','password_changed','media_profile_updated','identity_linked','identity_unlinked') AND outcome='success') AS changes, "
        "SUM(outcome IN ('failure','blocked')) AS failures, "
        "COUNT(DISTINCT CASE WHEN outcome='success' THEN portal_account_id END) AS active_users "
        "FROM portal_audit_events WHERE created_at >= ?", (start,)) or {})
    stats.update(sessions)
    stats['online'] = (db.query_one(
        "SELECT COUNT(DISTINCT portal_account_id) AS n FROM portal_sessions "
        "WHERE revoked_at IS NULL AND expires_at>CURRENT_TIMESTAMP "
        "AND last_seen_at >= datetime('now','-5 minutes')") or {})['n'] if include_live else None
    login_days = {row['day']: row['n'] for row in db.query(
        "SELECT date(created_at) AS day, COUNT(*) AS n FROM portal_sessions "
        "WHERE created_at>=? GROUP BY day", (start,))}
    action_days = {row['day']: dict(row) for row in db.query(
        "SELECT date(created_at) AS day, SUM(event_type='friend_invitation' AND outcome='success') AS invitations, "
        "SUM(event_type IN ('profile_updated','password_changed','media_profile_updated','identity_linked','identity_unlinked') AND outcome='success') AS changes "
        "FROM portal_audit_events WHERE created_at>=? GROUP BY day", (start,))}
    timeline = []
    step = 1 if days <= DAILY_TIMELINE_MAX_DAYS else 7
    for offset in range(0, days, step):
        bucket = [(first_day + timedelta(days=offset + n)).isoformat() for n in range(min(step, days - offset))]
        timeline.append({'day': bucket[0], 'logins': sum(login_days.get(day, 0) for day in bucket),
                         'invitations': sum(action_days.get(day, {}).get('invitations', 0) or 0 for day in bucket),
                         'changes': sum(action_days.get(day, {}).get('changes', 0) or 0 for day in bucket)})
    users = [dict(row) for row in db.query(
        "SELECT a.id, a.vodum_user_id, u.username, a.status, "
        "(SELECT MAX(last_seen_at) FROM portal_sessions s WHERE s.portal_account_id=a.id) AS last_seen, "
        "(SELECT COUNT(*) FROM portal_sessions s WHERE s.portal_account_id=a.id AND s.created_at>=?) AS logins, "
        "(SELECT COUNT(*) FROM portal_audit_events e WHERE e.portal_account_id=a.id AND e.created_at>=? AND e.event_type='friend_invitation' AND e.outcome='success') AS invitations, "
        "(SELECT COUNT(*) FROM portal_audit_events e WHERE e.portal_account_id=a.id AND e.created_at>=? AND e.event_type IN ('profile_updated','password_changed','media_profile_updated','identity_linked','identity_unlinked') AND e.outcome='success') AS changes "
        "FROM portal_accounts a JOIN vodum_users u ON u.id=a.vodum_user_id "
        "ORDER BY logins DESC, last_seen DESC LIMIT 50", (start, start, start))]
    users, users_page, users_pages = _slice_page(users, users_page, users_per_page)
    count, events, page, pages = _events_page(db, start, page, events_per_page)
    media_requests = []
    request_counts = {'total':0, 'added':0, 'present':0, 'pending':0, 'failed':0}
    for source in db.query(
        "SELECT e.created_at,e.outcome,e.details_json,u.username,a.vodum_user_id "
        "FROM portal_audit_events e LEFT JOIN portal_accounts a ON a.id=e.portal_account_id "
        "LEFT JOIN vodum_users u ON u.id=a.vodum_user_id "
        "WHERE e.event_type='media_requested' AND e.created_at>=? "
        "ORDER BY e.created_at DESC,e.id DESC", (start,)):
        row = dict(source)
        try: details = json.loads(row.pop('details_json') or '{}')
        except (ValueError,TypeError): details = {}
        if not isinstance(details,dict): details = {}
        result = details.get('request_result') or ''
        request_counts['total'] += 1
        category = {'portal_requests_added':'added', 'portal_requests_present':'present',
                    'portal_requests_pending':'pending'}.get(result)
        if category: request_counts[category] += 1
        elif row['outcome'] != 'success': request_counts['failed'] += 1
        if len(media_requests) < REQUEST_ROWS_KEPT:
            media_requests.append({**row, 'title':details.get('media_title') or '—',
                                  'kind':details.get('media_kind'), 'result':result})
    media_requests, request_page, request_pages = _slice_page(media_requests, request_page, request_per_page)
    friend_invitations, invitation_counts = _friend_invitations(db, start)
    friend_invitations, invitation_page, invitation_pages = _slice_page(
        friend_invitations, invitation_page, invitation_per_page)
    return {'request_counts':request_counts, 'media_requests':media_requests,
            'invitation_counts': invitation_counts, 'friend_invitations': friend_invitations,
            'invitation_page': invitation_page, 'invitation_pages': invitation_pages,
            'invitation_per_page': invitation_per_page,
            'request_page': request_page, 'request_pages': request_pages, 'request_per_page': request_per_page,
            'events_per_page': events_per_page, 'users_page': users_page, 'users_pages': users_pages,
            'users_per_page': users_per_page,
            'stats': stats, 'timeline': timeline, 'users': users, 'events': events,
            'days': days, 'period': period, 'page': page, 'pages': pages, 'total_events': count,
            'start': start}

