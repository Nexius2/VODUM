"""Two slots for the general task lane, with heavy/light/exclusive classes.

The main slot runs any task, the light slot only light tasks. Two heavy tasks
therefore never overlap, an exclusive task always runs alone, and tasks of
the same conflict group never run together. A task that is not classified
is heavy: it keeps the former one-task-at-a-time behaviour.
"""

import threading

MAIN_SLOT = "general"
LIGHT_SLOT = "general_light"
SLOTS = (MAIN_SLOT, LIGHT_SLOT)

EXCLUSIVE = "exclusive"
HEAVY = "heavy"
LIGHT = "light"

# Tasks that must run alone in the general lane (backup, restore, bulk repair).
EXCLUSIVE_TASKS = frozenset({
    "restore_backup",
    "auto_backup",
    "db_integrity_check",
    "import_tautulli",
    "migration_worker",
    "cleanup_data_consistency",
})

# Short tasks, mostly reads or small writes, allowed beside a heavy task.
LIGHT_TASKS = frozenset({
    "check_servers",
    "check_update",
    "update_user_status",
    "disable_expired_users",
    "delete_expired_users",
    "expired_subscription_manager",
    "cleanup_backups",
    "cleanup_unfriended",
    "cleanup_tautulli_imports",
    "referral_cleanup",
    "process_referral_rewards",
    "refresh_dashboard_quote_cache",
    "refresh_monitoring_statistics",
    "refresh_usage_risk_recommendations",
    "usage_risk_notifications",
    "send_comm_campaigns",
    "send_pending_invite_reminders",
    "check_mailing_status",
    "send_telemetry",
})

# Tasks that change the same users, accesses or subscriptions never overlap.
CONFLICT_GROUPS = (
    frozenset({
        "sync_plex",
        "sync_jellyfin",
        "apply_plex_access_updates",
        "apply_jellyfin_access_updates",
        "cleanup_unfriended",
        "disable_expired_users",
        "delete_expired_users",
        "expired_subscription_manager",
        "update_user_status",
        "process_referral_rewards",
        "referral_cleanup",
    }),
)


def task_class(task_name):
    if task_name in EXCLUSIVE_TASKS:
        return EXCLUSIVE
    if task_name in LIGHT_TASKS:
        return LIGHT
    return HEAVY


def can_run_together(task_name, running_name):
    """Whether task_name may start while running_name occupies the other slot."""
    if running_name is None:
        return True
    if task_name == running_name:
        return False
    classes = (task_class(task_name), task_class(running_name))
    if EXCLUSIVE in classes or classes == (HEAVY, HEAVY):
        return False
    return not any(task_name in group and running_name in group for group in CONFLICT_GROUPS)


def choose(slot, candidates, running_name):
    """Return the first (id, name) the slot may start, in queue order, or None.

    A waiting exclusive task keeps its place: nothing queued after it starts.
    """
    for task_id, task_name in candidates:
        cls = task_class(task_name)
        if slot == LIGHT_SLOT and cls != LIGHT:
            if cls == EXCLUSIVE:
                return None
            continue
        if can_run_together(task_name, running_name):
            return task_id, task_name
        if cls == EXCLUSIVE:
            return None
    return None


class GeneralSlots:
    """Thread-safe registry of the task running in each general slot."""

    def __init__(self):
        self._lock = threading.Lock()
        self._running = {}

    def _other(self, slot):
        return next((name for owner, name in self._running.items() if owner != slot), None)

    def claim(self, slot, load_candidates):
        """Pick and register the next task for the slot; load_candidates runs under the lock."""
        with self._lock:
            choice = choose(slot, load_candidates(), self._other(slot))
            if choice is not None:
                self._running[slot] = choice[1]
            return choice

    def peek(self, slot, load_candidates):
        with self._lock:
            if slot in self._running:
                return None
            return choose(slot, load_candidates(), self._other(slot))

    def release(self, slot):
        with self._lock:
            self._running.pop(slot, None)

    def running(self):
        with self._lock:
            return dict(self._running)
