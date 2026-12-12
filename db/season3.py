import datetime
import json
import random
import sqlite3
from typing import Any


ARTIFACT_CHANCE = 0.05
VENDOR_CHANCE = 0.02
MINION_CHANCE = 0.04
RAT_RACE_CHANCE = 0.01
OPPRESSION_CHANCE = 0.10
BUFF_PRICE = 10

ARTIFACTS = (
    (0.80, "small", 5),
    (0.95, "medium", 35),
    (1.00, "large", 100),
)

BUFF_LUCK = "luck"
BUFF_STRENGTH = "strength"
BUFF_COOLDOWN = "cooldown"
BUFF_ARTIFACT = "artifact"
BUFF_TYPES = {BUFF_LUCK, BUFF_STRENGTH, BUFF_COOLDOWN, BUFF_ARTIFACT}


def ensure_schema(conn: sqlite3.Connection) -> None:
    cursor = conn.cursor()
    cursor.executescript(
        """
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
        """
    )
    now = datetime.datetime.now().isoformat()
    cursor.execute(
        "INSERT OR IGNORE INTO civil_war_s3_state (id, active, updated_at) VALUES (1, 1, ?)",
        (now,),
    )
    conn.commit()


def is_active(db_path: str) -> bool:
    with sqlite3.connect(db_path) as conn:
        ensure_schema(conn)
        row = conn.execute("SELECT active FROM civil_war_s3_state WHERE id = 1").fetchone()
        return bool(row[0])


def set_active(db_path: str, active: bool, now: datetime.datetime | None = None) -> None:
    current = now or datetime.datetime.now()
    with sqlite3.connect(db_path) as conn:
        ensure_schema(conn)
        conn.execute(
            "UPDATE civil_war_s3_state SET active = ?, updated_at = ? WHERE id = 1",
            (int(active), current.isoformat()),
        )
        if not active:
            conn.execute(
                "UPDATE civil_war_s3_pending SET processed_at = ? WHERE processed_at IS NULL",
                (current.isoformat(),),
            )
        conn.commit()


def _get_buff(cursor: sqlite3.Cursor, user_id: int, buff_type: str) -> tuple[int, int]:
    row = cursor.execute(
        "SELECT charges, remaining_units FROM civil_war_s3_buffs WHERE user_id = ? AND buff_type = ?",
        (user_id, buff_type),
    ).fetchone()
    return (0, 0) if row is None else (int(row[0]), int(row[1]))


def _set_buff(
    cursor: sqlite3.Cursor,
    user_id: int,
    buff_type: str,
    charges: int,
    remaining_units: int,
    now: datetime.datetime,
) -> None:
    cursor.execute(
        """
        INSERT INTO civil_war_s3_buffs (user_id, buff_type, charges, remaining_units, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id, buff_type) DO UPDATE SET
            charges = excluded.charges,
            remaining_units = excluded.remaining_units,
            updated_at = excluded.updated_at
        """,
        (user_id, buff_type, max(charges, 0), max(remaining_units, 0), now.isoformat()),
    )


def _award_artifact(
    cursor: sqlite3.Cursor,
    user_id: int,
    now: datetime.datetime,
    dig_id: int | None = None,
    pending_id: int | None = None,
) -> dict[str, Any]:
    roll = random.random()
    rarity = "large"
    coins = 100
    for threshold, candidate_rarity, candidate_coins in ARTIFACTS:
        if roll < threshold:
            rarity = candidate_rarity
            coins = candidate_coins
            break
    column = f"artifacts_{rarity}"
    cursor.execute(
        f"UPDATE civil_war_s3_players SET coins = coins + ?, {column} = {column} + 1, updated_at = ? WHERE user_id = ?",
        (coins, now.isoformat(), user_id),
    )
    cursor.execute(
        """
        INSERT INTO civil_war_s3_ledger
            (user_id, dig_id, pending_id, coins_delta, reason, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, dig_id, pending_id, coins, f"artifact_{rarity}", now.isoformat()),
    )
    return {"type": "artifact", "rarity": rarity, "coins": coins}


def _is_top_three(cursor: sqlite3.Cursor, user_id: int) -> bool:
    rows = cursor.execute(
        "SELECT user_id FROM civil_war_s3_players ORDER BY depth_mm DESC, updated_at ASC, user_id ASC LIMIT 3"
    ).fetchall()
    return user_id in {int(row[0]) for row in rows}


def perform_dig(
    db_path: str,
    *,
    user_id: int,
    display_name: str,
    dig_type: str,
    base_depth_mm: int,
    strength_bonus_mm: int,
    base_cooldown_seconds: int,
    cooldown_reduction_seconds: int,
    roll_count: int,
    chance_scale: float,
    source_chat_id: int | None,
    source_message_thread_id: int | None,
    update_id: int | None,
    now: datetime.datetime | None = None,
    artifact_chance: float = ARTIFACT_CHANCE,
    vendor_chance: float = VENDOR_CHANCE,
    minion_chance: float = MINION_CHANCE,
    rat_race_chance: float = RAT_RACE_CHANCE,
    oppression_chance: float = OPPRESSION_CHANCE,
) -> dict[str, Any]:
    current = now or datetime.datetime.now()
    with sqlite3.connect(db_path, timeout=30) as conn:
        ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        if not bool(cursor.execute("SELECT active FROM civil_war_s3_state WHERE id = 1").fetchone()[0]):
            return {"status": "inactive"}

        if update_id is not None:
            duplicate = cursor.execute(
                "SELECT dig_id FROM civil_war_s3_digs WHERE update_id = ?", (update_id,)
            ).fetchone()
            if duplicate is not None:
                return {"status": "duplicate", "dig_id": int(duplicate[0])}

        cursor.execute(
            """
            INSERT INTO civil_war_s3_players (user_id, display_name, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET display_name = excluded.display_name
            """,
            (user_id, display_name, current.isoformat(), current.isoformat()),
        )
        player = cursor.execute(
            "SELECT next_dig_at FROM civil_war_s3_players WHERE user_id = ?", (user_id,)
        ).fetchone()
        next_dig_at = datetime.datetime.fromisoformat(player[0]) if player and player[0] else None
        if next_dig_at is not None and current < next_dig_at:
            return {"status": "cooldown", "next_dig_at": next_dig_at}

        _, strength_remaining = _get_buff(cursor, user_id, BUFF_STRENGTH)
        strength_used = min(strength_remaining, base_depth_mm)
        bonus_depth_mm = 0
        if strength_used > 0:
            bonus_depth_mm = round(strength_bonus_mm * strength_used / base_depth_mm)
            _set_buff(cursor, user_id, BUFF_STRENGTH, 0, strength_remaining - strength_used, current)

        _, cooldown_remaining = _get_buff(cursor, user_id, BUFF_COOLDOWN)
        reduction = min(cooldown_remaining, cooldown_reduction_seconds)
        if reduction > 0:
            _set_buff(cursor, user_id, BUFF_COOLDOWN, 0, cooldown_remaining - reduction, current)
        actual_cooldown = max(base_cooldown_seconds - reduction, 0)
        next_dig_at = current + datetime.timedelta(seconds=actual_cooldown)
        counter_column = {"small": "small_digs", "medium": "medium_digs", "large": "large_digs"}[dig_type]
        depth_delta = base_depth_mm + bonus_depth_mm
        cursor.execute(
            f"""
            UPDATE civil_war_s3_players SET
                depth_mm = depth_mm + ?,
                {counter_column} = {counter_column} + 1,
                next_dig_at = ?,
                last_dig_type = ?,
                updated_at = ?
            WHERE user_id = ?
            """,
            (depth_delta, next_dig_at.isoformat(), dig_type, current.isoformat(), user_id),
        )
        cursor.execute(
            """
            INSERT INTO civil_war_s3_digs
                (update_id, user_id, dig_type, base_depth_mm, bonus_depth_mm, cooldown_seconds,
                 source_chat_id, source_message_thread_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                update_id,
                user_id,
                dig_type,
                base_depth_mm,
                bonus_depth_mm,
                actual_cooldown,
                source_chat_id,
                source_message_thread_id,
                current.isoformat(),
            ),
        )
        dig_id = int(cursor.lastrowid)
        cursor.execute(
            """
            INSERT INTO civil_war_s3_ledger (user_id, dig_id, depth_delta_mm, reason, created_at)
            VALUES (?, ?, ?, 'dig', ?)
            """,
            (user_id, dig_id, depth_delta, current.isoformat()),
        )

        luck_charges, _ = _get_buff(cursor, user_id, BUFF_LUCK)
        artifact_charges, _ = _get_buff(cursor, user_id, BUFF_ARTIFACT)
        events: list[dict[str, Any]] = []
        pending_sequence = 0
        for _ in range(roll_count):
            roll = random.random()
            effective_artifact_chance = artifact_chance * chance_scale * (2 if artifact_charges > 0 else 1)
            effective_minion_chance = minion_chance * chance_scale * (2 if luck_charges > 0 else 1)
            threshold = effective_artifact_chance
            event_type = None
            if roll < threshold:
                event_type = "artifact"
                if artifact_charges > 0:
                    artifact_charges -= 1
            else:
                threshold += vendor_chance * chance_scale
                if roll < threshold:
                    event_type = "vendor"
                else:
                    threshold += effective_minion_chance
                    if roll < threshold:
                        event_type = "minion"
                        if luck_charges > 0:
                            luck_charges -= 1
                    else:
                        threshold += rat_race_chance * chance_scale
                        if roll < threshold:
                            event_type = "rat_race"

            if event_type == "artifact":
                events.append(_award_artifact(cursor, user_id, current, dig_id=dig_id))
            elif event_type is not None:
                pending_sequence += 1
                payload = {"dig_type": dig_type, "base_depth_mm": base_depth_mm}
                cursor.execute(
                    """
                    INSERT INTO civil_war_s3_pending
                        (dig_id, user_id, sequence_no, event_type, payload, source_chat_id,
                         source_message_thread_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        dig_id,
                        user_id,
                        pending_sequence,
                        event_type,
                        json.dumps(payload),
                        source_chat_id,
                        source_message_thread_id,
                        current.isoformat(),
                    ),
                )
                events.append({"type": event_type, "pending_id": int(cursor.lastrowid)})

            depth_row = cursor.execute(
                "SELECT depth_mm FROM civil_war_s3_players WHERE user_id = ?", (user_id,)
            ).fetchone()
            if int(depth_row[0]) >= 50000 and _is_top_three(cursor, user_id):
                if random.random() < oppression_chance * chance_scale:
                    events.append({"type": "oppression"})

        if luck_charges != _get_buff(cursor, user_id, BUFF_LUCK)[0]:
            _set_buff(cursor, user_id, BUFF_LUCK, luck_charges, 0, current)
        if artifact_charges != _get_buff(cursor, user_id, BUFF_ARTIFACT)[0]:
            _set_buff(cursor, user_id, BUFF_ARTIFACT, artifact_charges, 0, current)
        cursor.execute(
            "UPDATE civil_war_s3_digs SET event_count = ? WHERE dig_id = ?",
            (len(events), dig_id),
        )
        conn.commit()
        player = cursor.execute(
            "SELECT depth_mm, coins FROM civil_war_s3_players WHERE user_id = ?", (user_id,)
        ).fetchone()
        return {
            "status": "ok",
            "dig_id": dig_id,
            "base_depth_mm": base_depth_mm,
            "bonus_depth_mm": bonus_depth_mm,
            "depth_mm": int(player[0]),
            "coins": int(player[1]),
            "cooldown_seconds": actual_cooldown,
            "next_dig_at": next_dig_at,
            "events": events,
        }


def get_player(db_path: str, user_id: int) -> dict[str, Any] | None:
    with sqlite3.connect(db_path) as conn:
        ensure_schema(conn)
        row = conn.execute(
            """
            SELECT display_name, depth_mm, coins, small_digs, medium_digs, large_digs,
                   artifacts_small, artifacts_medium, artifacts_large, next_dig_at, last_dig_type
            FROM civil_war_s3_players WHERE user_id = ?
            """,
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        buffs = {
            buff_type: {"charges": int(charges), "remaining_units": int(units)}
            for buff_type, charges, units in conn.execute(
                "SELECT buff_type, charges, remaining_units FROM civil_war_s3_buffs WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        }
        return {
            "display_name": row[0],
            "depth_mm": int(row[1]),
            "coins": int(row[2]),
            "small_digs": int(row[3]),
            "medium_digs": int(row[4]),
            "large_digs": int(row[5]),
            "artifacts_small": int(row[6]),
            "artifacts_medium": int(row[7]),
            "artifacts_large": int(row[8]),
            "next_dig_at": datetime.datetime.fromisoformat(row[9]) if row[9] else None,
            "last_dig_type": row[10],
            "buffs": buffs,
        }


def get_leaderboard(db_path: str) -> list[tuple[int, str, int, int]]:
    with sqlite3.connect(db_path) as conn:
        ensure_schema(conn)
        rows = conn.execute(
            """
            SELECT user_id, display_name, depth_mm, coins
            FROM civil_war_s3_players
            ORDER BY depth_mm DESC, coins DESC, updated_at ASC, user_id ASC
            """
        ).fetchall()
        return [(int(row[0]), str(row[1]), int(row[2]), int(row[3])) for row in rows]


def get_next_pending(db_path: str, user_id: int) -> dict[str, Any] | None:
    with sqlite3.connect(db_path) as conn:
        ensure_schema(conn)
        if not bool(conn.execute("SELECT active FROM civil_war_s3_state WHERE id = 1").fetchone()[0]):
            return None
        row = conn.execute(
            """
            SELECT pending_id, dig_id, event_type, state, payload, generation,
                   source_chat_id, source_message_thread_id
            FROM civil_war_s3_pending
            WHERE user_id = ? AND processed_at IS NULL
            ORDER BY pending_id ASC LIMIT 1
            """,
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "pending_id": int(row[0]),
            "dig_id": int(row[1]),
            "event_type": row[2],
            "state": row[3],
            "payload": json.loads(row[4]),
            "generation": int(row[5]),
            "source_chat_id": row[6],
            "source_message_thread_id": row[7],
        }


def resolve_vendor(db_path: str, user_id: int, pending_id: int, choice: str) -> dict[str, Any]:
    buff_map = {"1": BUFF_LUCK, "2": BUFF_STRENGTH, "3": BUFF_COOLDOWN, "4": BUFF_ARTIFACT}
    if choice not in {*buff_map, "0"}:
        return {"status": "invalid"}
    now = datetime.datetime.now()
    with sqlite3.connect(db_path, timeout=30) as conn:
        ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT event_type FROM civil_war_s3_pending WHERE pending_id = ? AND user_id = ? AND processed_at IS NULL",
            (pending_id, user_id),
        ).fetchone()
        if row is None or row[0] != "vendor":
            return {"status": "stale"}
        if choice == "0":
            cursor.execute("UPDATE civil_war_s3_pending SET processed_at = ? WHERE pending_id = ?", (now.isoformat(), pending_id))
            conn.commit()
            return {"status": "skipped"}
        coins = int(cursor.execute("SELECT coins FROM civil_war_s3_players WHERE user_id = ?", (user_id,)).fetchone()[0])
        if coins < BUFF_PRICE:
            return {"status": "insufficient", "coins": coins}
        buff_type = buff_map[choice]
        charges, units = _get_buff(cursor, user_id, buff_type)
        if buff_type in {BUFF_LUCK, BUFF_ARTIFACT}:
            charges += 1
        elif buff_type == BUFF_STRENGTH:
            units += 6000
        else:
            units += 3600
        _set_buff(cursor, user_id, buff_type, charges, units, now)
        cursor.execute("UPDATE civil_war_s3_players SET coins = coins - ?, updated_at = ? WHERE user_id = ?", (BUFF_PRICE, now.isoformat(), user_id))
        cursor.execute("UPDATE civil_war_s3_pending SET processed_at = ? WHERE pending_id = ?", (now.isoformat(), pending_id))
        cursor.execute(
            "INSERT INTO civil_war_s3_ledger (user_id, pending_id, coins_delta, reason, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, pending_id, -BUFF_PRICE, f"buy_{buff_type}", now.isoformat()),
        )
        conn.commit()
        return {"status": "bought", "buff_type": buff_type, "coins": coins - BUFF_PRICE}


def resolve_minion(db_path: str, user_id: int, pending_id: int, choice: str) -> dict[str, Any]:
    if choice not in {"1", "2", "3"}:
        return {"status": "invalid"}
    now = datetime.datetime.now()
    with sqlite3.connect(db_path, timeout=30) as conn:
        ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT event_type, payload FROM civil_war_s3_pending WHERE pending_id = ? AND user_id = ? AND processed_at IS NULL",
            (pending_id, user_id),
        ).fetchone()
        if row is None or row[0] != "minion":
            return {"status": "stale"}
        payload = json.loads(row[1])
        result: dict[str, Any] = {"status": "ok", "choice": choice}
        if choice == "1":
            delta = 250
            result["depth_delta_mm"] = delta
        elif choice == "2":
            delta = 0
            if random.random() < 0.25:
                result["artifact"] = _award_artifact(cursor, user_id, now, pending_id=pending_id)
        elif random.random() < 0.20:
            current_depth = int(cursor.execute("SELECT depth_mm FROM civil_war_s3_players WHERE user_id = ?", (user_id,)).fetchone()[0])
            delta = -min(current_depth, 2000)
            result["rolled_back"] = True
            result["depth_delta_mm"] = delta
        else:
            delta = int(payload.get("base_depth_mm", 1000))
            result["rolled_back"] = False
            result["depth_delta_mm"] = delta
        if delta:
            cursor.execute(
                "UPDATE civil_war_s3_players SET depth_mm = MAX(depth_mm + ?, 0), updated_at = ? WHERE user_id = ?",
                (delta, now.isoformat(), user_id),
            )
            cursor.execute(
                "INSERT INTO civil_war_s3_ledger (user_id, pending_id, depth_delta_mm, reason, created_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, pending_id, delta, f"minion_{choice}", now.isoformat()),
            )
        cursor.execute("UPDATE civil_war_s3_pending SET processed_at = ? WHERE pending_id = ?", (now.isoformat(), pending_id))
        conn.commit()
        return result


def set_rat_choice(db_path: str, user_id: int, pending_id: int, rat_number: int) -> dict[str, Any]:
    if rat_number < 1 or rat_number > 6:
        return {"status": "invalid"}
    with sqlite3.connect(db_path, timeout=30) as conn:
        ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT event_type, state, payload FROM civil_war_s3_pending WHERE pending_id = ? AND user_id = ? AND processed_at IS NULL",
            (pending_id, user_id),
        ).fetchone()
        if row is None or row[0] != "rat_race" or row[1] != "choice":
            return {"status": "stale"}
        payload = json.loads(row[2])
        payload["rat_number"] = rat_number
        conn.execute(
            "UPDATE civil_war_s3_pending SET state = 'wager', payload = ?, generation = generation + 1 WHERE pending_id = ?",
            (json.dumps(payload), pending_id),
        )
        conn.commit()
        return {"status": "ok", "rat_number": rat_number}


def resolve_rat_wager(db_path: str, user_id: int, pending_id: int, wager: int) -> dict[str, Any]:
    if wager < 1 or wager > 10:
        return {"status": "invalid"}
    now = datetime.datetime.now()
    with sqlite3.connect(db_path, timeout=30) as conn:
        ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT event_type, state, payload FROM civil_war_s3_pending WHERE pending_id = ? AND user_id = ? AND processed_at IS NULL",
            (pending_id, user_id),
        ).fetchone()
        if row is None or row[0] != "rat_race" or row[1] != "wager":
            return {"status": "stale"}
        coins = int(cursor.execute("SELECT coins FROM civil_war_s3_players WHERE user_id = ?", (user_id,)).fetchone()[0])
        if coins < wager:
            return {"status": "insufficient", "coins": coins}
        rat_number = int(json.loads(row[2])["rat_number"])
        winner = random.randint(1, 6)
        won = winner == rat_number
        coins_delta = wager * 5 if won else -wager
        cursor.execute(
            "UPDATE civil_war_s3_players SET coins = coins + ?, updated_at = ? WHERE user_id = ?",
            (coins_delta, now.isoformat(), user_id),
        )
        cursor.execute("UPDATE civil_war_s3_pending SET processed_at = ? WHERE pending_id = ?", (now.isoformat(), pending_id))
        cursor.execute(
            "INSERT INTO civil_war_s3_ledger (user_id, pending_id, coins_delta, reason, created_at) VALUES (?, ?, ?, 'rat_race', ?)",
            (user_id, pending_id, coins_delta, now.isoformat()),
        )
        conn.commit()
        return {
            "status": "ok",
            "won": won,
            "winner": winner,
            "rat_number": rat_number,
            "wager": wager,
            "coins_delta": coins_delta,
            "coins": coins + coins_delta,
        }
