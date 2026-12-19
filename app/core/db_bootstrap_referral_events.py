from __future__ import annotations


REFERRAL_EVENT_TYPES = (
    "created",
    "referrer_changed",
    "qualified",
    "reward_granted",
    "notification_queued",
    "notification_sent",
    "cancelled",
)


def _event_table_sql(table_name: str) -> str:
    allowed = ",\n                    ".join(f"'{value}'" for value in REFERRAL_EVENT_TYPES)
    return f"""
        CREATE TABLE IF NOT EXISTS {table_name} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,

            referral_id INTEGER NOT NULL,
            event_type TEXT NOT NULL
                CHECK(event_type IN (
                    {allowed}
                )),

            actor TEXT DEFAULT 'system',
            old_referrer_user_id INTEGER DEFAULT NULL,
            new_referrer_user_id INTEGER DEFAULT NULL,
            details_json TEXT DEFAULT NULL,

            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

            FOREIGN KEY(referral_id) REFERENCES user_referrals(id) ON DELETE CASCADE,
            FOREIGN KEY(old_referrer_user_id) REFERENCES vodum_users(id) ON DELETE SET NULL,
            FOREIGN KEY(new_referrer_user_id) REFERENCES vodum_users(id) ON DELETE SET NULL
        );
        """


def _needs_check_migration(cursor) -> bool:
    cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='user_referral_events'"
    )
    row = cursor.fetchone()
    table_sql = (row[0] or "") if row else ""
    if any(f"'{value}'" not in table_sql for value in REFERRAL_EVENT_TYPES):
        return True
    # An older user_referrals rebuild could leave this foreign key pointing
    # at the dropped user_referrals_old table.
    return "user_referrals_old" in table_sql


def _migrate_event_check(conn, cursor) -> None:
    print("🛠 Migrating user_referral_events CHECK constraint...")
    columns = (
        "id, referral_id, event_type, actor, old_referrer_user_id, "
        "new_referrer_user_id, details_json, created_at"
    )
    conn.commit()
    cursor.execute("BEGIN")
    cursor.execute("DROP TABLE IF EXISTS user_referral_events_new")
    cursor.execute(_event_table_sql("user_referral_events_new"))
    cursor.execute(
        f"INSERT INTO user_referral_events_new ({columns}) "
        f"SELECT {columns} FROM user_referral_events"
    )
    cursor.execute("DROP TABLE user_referral_events")
    cursor.execute("ALTER TABLE user_referral_events_new RENAME TO user_referral_events")
    conn.commit()


def ensure_referral_event_schema(conn, cursor, *, table_exists):
    # -------------------------------------------------
    # USER REFERRAL EVENTS
    # -------------------------------------------------
    if not table_exists(cursor, "user_referral_events"):
        print("🛠 Creating table: user_referral_events")
        cursor.execute(_event_table_sql("user_referral_events"))
        conn.commit()
    elif _needs_check_migration(cursor):
        # SQLite cannot ALTER a CHECK constraint: rebuild the table and keep rows.
        try:
            _migrate_event_check(conn, cursor)
        except Exception as exc:
            conn.rollback()
            print(f"⚠ user_referral_events migration failed: {exc}")

    cursor.execute("CREATE INDEX IF NOT EXISTS idx_user_referral_events_referral_id ON user_referral_events(referral_id);")
    conn.commit()
