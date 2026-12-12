-- Script for create empty users database
-- Integer: user_id
-- String: Name
-- String: tg_username
-- Date: birthday
-- String: wishlist url
-- Boolean: moneyGifts
-- Boolean: funnyGifts

CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER NOT NULL PRIMARY KEY,
    name VARCHAR(255) NULL,
    tg_username VARCHAR(255) NULL,
    birthday DATE NULL,
    wishlist_url VARCHAR(255) NULL,
    money_gifts BOOLEAN NULL,
    funny_gifts BOOLEAN NULL
);

CREATE TABLE IF NOT EXISTS reminders (
    user_id INTEGER NOT NULL PRIMARY KEY,
    reminder_14_days BOOLEAN NOT NULL DEFAULT 0,
    reminder_7_days BOOLEAN NOT NULL DEFAULT 0,
    reminder_1_days BOOLEAN NOT NULL DEFAULT 0,
    birthday_today BOOLEAN NOT NULL DEFAULT 0,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON UPDATE CASCADE
);

CREATE TABLE IF NOT EXISTS civil_war_cooldowns (
    user_id INTEGER NOT NULL PRIMARY KEY,
    last_used_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS civil_war_stats (
    user_id INTEGER NOT NULL PRIMARY KEY,
    display_name VARCHAR(255) NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    successes INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS command_cooldowns (
    command_name VARCHAR(255) NOT NULL PRIMARY KEY,
    last_used_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS civil_war_chance_overrides (
    config_key VARCHAR(255) NOT NULL PRIMARY KEY,
    chance REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS bot_private_chats (
    user_id INTEGER NOT NULL PRIMARY KEY,
    started_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS civil_war_mafia_pending (
    user_id INTEGER NOT NULL PRIMARY KEY,
    created_at TEXT NOT NULL,
    state VARCHAR(255) NOT NULL DEFAULT 'choice',
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS civil_war_mafia_daily (
    event_id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    actor_user_id INTEGER NOT NULL,
    target_user_id INTEGER NULL,
    action VARCHAR(255) NOT NULL,
    created_at TEXT NOT NULL,
    processed_at TEXT NULL,
    FOREIGN KEY (actor_user_id) REFERENCES users (user_id) ON DELETE CASCADE,
    FOREIGN KEY (target_user_id) REFERENCES users (user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS civil_war_mafia_protection_balance (
    user_id INTEGER NOT NULL PRIMARY KEY,
    protections INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS civil_war_rat_state (
    id INTEGER NOT NULL PRIMARY KEY CHECK (id = 1),
    points INTEGER NOT NULL DEFAULT 1,
    hustled_points INTEGER NOT NULL DEFAULT 0,
    generation INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS civil_war_rat_pending (
    user_id INTEGER NOT NULL PRIMARY KEY,
    points INTEGER NOT NULL,
    bank_generation INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    source_chat_id INTEGER NULL,
    source_message_thread_id INTEGER NULL,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS civil_war_rat_investors (
    user_id INTEGER NOT NULL PRIMARY KEY,
    display_name VARCHAR(255) NOT NULL,
    invested_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS civil_war_rat_steal_reports (
    event_id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    taker_user_id INTEGER NOT NULL,
    taker_display_name VARCHAR(255) NOT NULL,
    bank_points INTEGER NOT NULL,
    hustled_points INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    reported_at TEXT NULL,
    FOREIGN KEY (taker_user_id) REFERENCES users (user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS civil_war_seasons (
    season_id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(255) NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS civil_war_season_entries (
    season_id INTEGER NOT NULL,
    place INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    display_name VARCHAR(255) NOT NULL,
    attempts INTEGER NOT NULL,
    successes INTEGER NOT NULL,
    winrate REAL NOT NULL,
    adjusted_winrate REAL NOT NULL,
    PRIMARY KEY (season_id, place),
    FOREIGN KEY (season_id) REFERENCES civil_war_seasons (season_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS civil_war_s3_state (
    id INTEGER NOT NULL PRIMARY KEY CHECK (id = 1),
    active BOOLEAN NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS civil_war_s3_players (
    user_id INTEGER NOT NULL PRIMARY KEY,
    display_name VARCHAR(255) NOT NULL,
    depth_mm INTEGER NOT NULL DEFAULT 0,
    coins INTEGER NOT NULL DEFAULT 0,
    small_digs INTEGER NOT NULL DEFAULT 0,
    medium_digs INTEGER NOT NULL DEFAULT 0,
    large_digs INTEGER NOT NULL DEFAULT 0,
    artifacts_small INTEGER NOT NULL DEFAULT 0,
    artifacts_medium INTEGER NOT NULL DEFAULT 0,
    artifacts_large INTEGER NOT NULL DEFAULT 0,
    next_dig_at TEXT NULL,
    last_dig_type VARCHAR(32) NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS civil_war_s3_digs (
    dig_id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    update_id INTEGER NULL UNIQUE,
    user_id INTEGER NOT NULL,
    dig_type VARCHAR(32) NOT NULL,
    base_depth_mm INTEGER NOT NULL,
    bonus_depth_mm INTEGER NOT NULL DEFAULT 0,
    cooldown_seconds INTEGER NOT NULL,
    event_count INTEGER NOT NULL DEFAULT 0,
    source_chat_id INTEGER NULL,
    source_message_thread_id INTEGER NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES civil_war_s3_players (user_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_civil_war_s3_digs_user_created
    ON civil_war_s3_digs (user_id, created_at);

CREATE TABLE IF NOT EXISTS civil_war_s3_buffs (
    user_id INTEGER NOT NULL,
    buff_type VARCHAR(32) NOT NULL,
    charges INTEGER NOT NULL DEFAULT 0,
    remaining_units INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, buff_type),
    FOREIGN KEY (user_id) REFERENCES civil_war_s3_players (user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS civil_war_s3_pending (
    pending_id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    dig_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    sequence_no INTEGER NOT NULL,
    event_type VARCHAR(32) NOT NULL,
    state VARCHAR(32) NOT NULL DEFAULT 'choice',
    payload TEXT NOT NULL DEFAULT '{}',
    generation INTEGER NOT NULL DEFAULT 0,
    source_chat_id INTEGER NULL,
    source_message_thread_id INTEGER NULL,
    created_at TEXT NOT NULL,
    processed_at TEXT NULL,
    UNIQUE (dig_id, sequence_no),
    FOREIGN KEY (dig_id) REFERENCES civil_war_s3_digs (dig_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES civil_war_s3_players (user_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_civil_war_s3_pending_user
    ON civil_war_s3_pending (user_id, processed_at, pending_id);

CREATE TABLE IF NOT EXISTS civil_war_s3_ledger (
    ledger_id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    dig_id INTEGER NULL,
    pending_id INTEGER NULL,
    depth_delta_mm INTEGER NOT NULL DEFAULT 0,
    coins_delta INTEGER NOT NULL DEFAULT 0,
    reason VARCHAR(64) NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES civil_war_s3_players (user_id) ON DELETE CASCADE,
    FOREIGN KEY (dig_id) REFERENCES civil_war_s3_digs (dig_id) ON DELETE SET NULL,
    FOREIGN KEY (pending_id) REFERENCES civil_war_s3_pending (pending_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_civil_war_s3_ledger_user_created
    ON civil_war_s3_ledger (user_id, created_at);
