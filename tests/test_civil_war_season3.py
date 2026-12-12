import datetime
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock
from unittest.mock import patch

import db.database as database
import db.season3 as season3
from models.user_manager import create_user

telegram_module = types.ModuleType("telegram")
telegram_ext_module = types.ModuleType("telegram.ext")
telegram_module.Update = type("DummyUpdate", (), {})
telegram_ext_module.ContextTypes = type("DummyContextTypes", (), {"DEFAULT_TYPE": object})
sys.modules.setdefault("telegram", telegram_module)
sys.modules.setdefault("telegram.ext", telegram_ext_module)

from handlers.civil_war_season3 import average_dig, civil_war, format_global_stats, get_event_chances, \
    process_private_response


class TestCivilWarSeason3(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        handle.close()
        os.unlink(handle.name)
        self.db_path = handle.name
        database.create_database(self.db_path)
        user = create_user({
            "user_id": 1,
            "name": "Miner",
            "tg_username": "@miner",
            "birthday": "01.01.2000",
            "wishlist_url": "https://example.com",
            "money_gifts": True,
            "funny_gifts": True,
        })
        database.add_user(self.db_path, user)
        database.mark_bot_private_chat_started(self.db_path, 1)
        self.now = datetime.datetime(2026, 7, 10, 12, 0, 0)

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def perform(self, dig_type="medium", update_id=1, now=None):
        configs = {
            "small": (250, 80, 900, 150, 1, 0.25),
            "medium": (1000, 330, 3600, 600, 1, 1.0),
            "large": (6000, 2000, 21600, 3600, 6, 1.0),
        }
        base, bonus, cooldown, reduction, rolls, scale = configs[dig_type]
        return season3.perform_dig(
            self.db_path,
            user_id=1,
            display_name="@miner",
            dig_type=dig_type,
            base_depth_mm=base,
            strength_bonus_mm=bonus,
            base_cooldown_seconds=cooldown,
            cooldown_reduction_seconds=reduction,
            roll_count=rolls,
            chance_scale=scale,
            source_chat_id=-100,
            source_message_thread_id=42,
            update_id=update_id,
            now=now or self.now,
        )

    def update_player(self, sql, params=()):
        with sqlite3.connect(self.db_path) as conn:
            season3.ensure_schema(conn)
            conn.execute(sql, params)
            conn.commit()

    def test_compatibility_schema_is_created_for_existing_database(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        handle.close()
        try:
            with sqlite3.connect(handle.name) as conn:
                conn.execute("CREATE TABLE users (user_id INTEGER PRIMARY KEY)")
                conn.commit()

            self.assertTrue(season3.is_active(handle.name))

            with sqlite3.connect(handle.name) as conn:
                tables = {
                    row[0]
                    for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
                }
            self.assertIn("civil_war_s3_players", tables)
            self.assertIn("civil_war_s3_pending", tables)
            self.assertIn("civil_war_s3_ledger", tables)
        finally:
            os.unlink(handle.name)

    def test_small_dig_applies_depth_and_fifteen_minute_cooldown(self):
        with patch("db.season3.random.random", return_value=0.99):
            result = self.perform("small")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["depth_mm"], 250)
        self.assertEqual(result["cooldown_seconds"], 900)
        self.assertEqual(result["next_dig_at"], self.now + datetime.timedelta(minutes=15))

        with patch("db.season3.random.random", return_value=0.99):
            blocked = self.perform("large", update_id=2, now=self.now + datetime.timedelta(minutes=14))
        self.assertEqual(blocked["status"], "cooldown")

        with patch("db.season3.random.random", return_value=0.99):
            allowed = self.perform("large", update_id=3, now=self.now + datetime.timedelta(minutes=15))
        self.assertEqual(allowed["status"], "ok")

    def test_duplicate_update_does_not_award_depth_twice(self):
        with patch("db.season3.random.random", return_value=0.99):
            first = self.perform(update_id=777)
            duplicate = self.perform(update_id=777)

        self.assertEqual(first["status"], "ok")
        self.assertEqual(duplicate["status"], "duplicate")
        self.assertEqual(season3.get_player(self.db_path, 1)["depth_mm"], 1000)

    def test_simultaneous_digs_only_award_once(self):
        with patch("db.season3.random.random", return_value=0.99):
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(lambda update_id: self.perform(update_id=update_id), (10, 11)))

        self.assertEqual(sorted(result["status"] for result in results), ["cooldown", "ok"])
        self.assertEqual(season3.get_player(self.db_path, 1)["depth_mm"], 1000)

    def test_large_dig_can_queue_six_events(self):
        with patch("db.season3.random.random", side_effect=[0.06] * 6):
            result = self.perform("large")

        self.assertEqual([event["type"] for event in result["events"]], ["vendor"] * 6)
        with sqlite3.connect(self.db_path) as conn:
            pending_count = conn.execute(
                "SELECT COUNT(*) FROM civil_war_s3_pending WHERE user_id = 1 AND processed_at IS NULL"
            ).fetchone()[0]
        self.assertEqual(pending_count, 6)
        self.assertEqual(season3.get_next_pending(self.db_path, 1)["event_type"], "vendor")

    def test_artifact_is_sold_automatically(self):
        with patch("db.season3.random.random", side_effect=[0.01, 0.90]):
            result = self.perform()

        self.assertEqual(result["events"], [{"type": "artifact", "rarity": "medium", "coins": 35}])
        player = season3.get_player(self.db_path, 1)
        self.assertEqual(player["coins"], 35)
        self.assertEqual(player["artifacts_medium"], 1)

    def test_strength_buff_is_partially_consumed_by_large_dig(self):
        with patch("db.season3.random.random", return_value=0.99):
            self.perform("small")
        self.update_player("UPDATE civil_war_s3_players SET next_dig_at = NULL WHERE user_id = 1")
        self.update_player(
            "INSERT INTO civil_war_s3_buffs (user_id, buff_type, remaining_units, updated_at) VALUES (1, 'strength', 3000, ?)",
            (self.now.isoformat(),),
        )

        with patch("db.season3.random.random", side_effect=[0.99] * 6):
            result = self.perform("large", update_id=2)

        self.assertEqual(result["bonus_depth_mm"], 1000)
        self.assertEqual(result["depth_mm"], 7250)
        self.assertEqual(season3.get_player(self.db_path, 1)["buffs"]["strength"]["remaining_units"], 0)

    def test_cooldown_buff_reduces_large_dig_by_one_hour(self):
        with patch("db.season3.random.random", return_value=0.99):
            self.perform("small")
        self.update_player("UPDATE civil_war_s3_players SET next_dig_at = NULL WHERE user_id = 1")
        self.update_player(
            "INSERT INTO civil_war_s3_buffs (user_id, buff_type, remaining_units, updated_at) VALUES (1, 'cooldown', 3600, ?)",
            (self.now.isoformat(),),
        )

        with patch("db.season3.random.random", side_effect=[0.99] * 6):
            result = self.perform("large", update_id=2)

        self.assertEqual(result["cooldown_seconds"], 5 * 3600)
        self.assertEqual(season3.get_player(self.db_path, 1)["buffs"]["cooldown"]["remaining_units"], 0)

    def test_probability_buff_uses_one_charge_only_on_success(self):
        with patch("db.season3.random.random", return_value=0.99):
            self.perform("small")
        self.update_player("UPDATE civil_war_s3_players SET next_dig_at = NULL WHERE user_id = 1")
        self.update_player(
            "INSERT INTO civil_war_s3_buffs (user_id, buff_type, charges, updated_at) VALUES (1, 'artifact', 2, ?)",
            (self.now.isoformat(),),
        )

        with patch("db.season3.random.random", side_effect=[0.09, 0.10]):
            result = self.perform(update_id=2)

        self.assertEqual(result["events"][0]["type"], "artifact")
        self.assertEqual(season3.get_player(self.db_path, 1)["buffs"]["artifact"]["charges"], 1)

    def test_vendor_purchase_adds_charge_and_spends_ten_coins(self):
        with patch("db.season3.random.random", return_value=0.06):
            result = self.perform()
        pending_id = result["events"][0]["pending_id"]
        self.update_player("UPDATE civil_war_s3_players SET coins = 20 WHERE user_id = 1")

        purchase = season3.resolve_vendor(self.db_path, 1, pending_id, "1")

        self.assertEqual(purchase["status"], "bought")
        player = season3.get_player(self.db_path, 1)
        self.assertEqual(player["coins"], 10)
        self.assertEqual(player["buffs"]["luck"]["charges"], 1)

    def test_minion_instant_small_dig_has_no_extra_cooldown(self):
        with patch("db.season3.random.random", return_value=0.08):
            result = self.perform()
        pending_id = result["events"][0]["pending_id"]
        next_dig_at = season3.get_player(self.db_path, 1)["next_dig_at"]

        minion = season3.resolve_minion(self.db_path, 1, pending_id, "1")

        self.assertEqual(minion["depth_delta_mm"], 250)
        player = season3.get_player(self.db_path, 1)
        self.assertEqual(player["depth_mm"], 1250)
        self.assertEqual(player["next_dig_at"], next_dig_at)

    def test_minion_rollback_subtracts_two_standard_digs(self):
        with patch("db.season3.random.random", return_value=0.08):
            result = self.perform()
        pending_id = result["events"][0]["pending_id"]
        self.update_player("UPDATE civil_war_s3_players SET depth_mm = 5000 WHERE user_id = 1")

        with patch("db.season3.random.random", return_value=0.19):
            minion = season3.resolve_minion(self.db_path, 1, pending_id, "3")

        self.assertEqual(minion["depth_delta_mm"], -2000)
        self.assertEqual(season3.get_player(self.db_path, 1)["depth_mm"], 3000)

    def test_rat_race_win_returns_stake_and_five_times_profit(self):
        with patch("db.season3.random.random", return_value=0.115):
            result = self.perform()
        pending_id = result["events"][0]["pending_id"]
        self.update_player("UPDATE civil_war_s3_players SET coins = 10 WHERE user_id = 1")
        season3.set_rat_choice(self.db_path, 1, pending_id, 4)

        with patch("db.season3.random.randint", return_value=4):
            race = season3.resolve_rat_wager(self.db_path, 1, pending_id, 5)

        self.assertTrue(race["won"])
        self.assertEqual(race["coins_delta"], 25)
        self.assertEqual(race["coins"], 35)

    def test_rat_choice_cannot_be_changed_after_it_is_locked(self):
        with patch("db.season3.random.random", return_value=0.115):
            result = self.perform()
        pending_id = result["events"][0]["pending_id"]

        first = season3.set_rat_choice(self.db_path, 1, pending_id, 4)
        repeated = season3.set_rat_choice(self.db_path, 1, pending_id, 2)

        self.assertEqual(first["status"], "ok")
        self.assertEqual(repeated["status"], "stale")
        self.update_player("UPDATE civil_war_s3_players SET coins = 10 WHERE user_id = 1")
        with patch("db.season3.random.randint", return_value=4):
            race = season3.resolve_rat_wager(self.db_path, 1, pending_id, 1)
        self.assertTrue(race["won"])

    def test_ending_season_disables_digs_and_pending(self):
        with patch("db.season3.random.random", return_value=0.06):
            result = self.perform()
        self.assertIsNotNone(season3.get_next_pending(self.db_path, 1))

        season3.set_active(self.db_path, False, self.now)

        self.assertFalse(season3.is_active(self.db_path))
        self.assertIsNone(season3.get_next_pending(self.db_path, 1))
        blocked = self.perform(update_id=2, now=self.now + datetime.timedelta(hours=2))
        self.assertEqual(blocked["status"], "inactive")


class TestCivilWarSeason3Handlers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        handle.close()
        os.unlink(handle.name)
        self.db_path = handle.name
        self.assets_dir = tempfile.TemporaryDirectory()
        database.create_database(self.db_path)
        user = create_user({
            "user_id": 1,
            "name": "Miner",
            "tg_username": "@miner",
            "birthday": "01.01.2000",
            "wishlist_url": "https://example.com",
            "money_gifts": True,
            "funny_gifts": True,
        })
        database.add_user(self.db_path, user)
        database.mark_bot_private_chat_started(self.db_path, 1)

    def tearDown(self):
        self.assets_dir.cleanup()
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    def build_update(self, *, update_id=1, chat_type="group", text=""):
        message = SimpleNamespace(text=text, message_thread_id=42, reply_text=AsyncMock())
        chat = SimpleNamespace(id=-100 if chat_type != "private" else 1, type=chat_type)
        user = SimpleNamespace(id=1, username="miner", full_name="Miner", name="Miner")
        return SimpleNamespace(
            update_id=update_id,
            effective_message=message,
            effective_chat=chat,
            effective_user=user,
        )

    def build_context(self):
        return SimpleNamespace(
            bot=SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock(), send_animation=AsyncMock()),
            bot_data={},
        )

    async def test_average_dig_command_uses_small_configuration(self):
        update = self.build_update()
        context = self.build_context()
        env = {"DB_PATH": self.db_path, "ASSETS_DIR": self.assets_dir.name}

        with patch.dict(os.environ, env), patch("db.season3.random.random", return_value=0.99):
            await average_dig(update, context)

        player = season3.get_player(self.db_path, 1)
        self.assertEqual(player["depth_mm"], 250)
        self.assertEqual(player["small_digs"], 1)
        self.assertEqual(context.bot_data["stats_chat_ids"], {-100})
        self.assertIn("малую копку", context.bot.send_message.await_args.kwargs["text"])

    async def test_civil_war_is_medium_dig(self):
        update = self.build_update()
        context = self.build_context()
        env = {"DB_PATH": self.db_path, "ASSETS_DIR": self.assets_dir.name}

        with patch.dict(os.environ, env), patch("db.season3.random.random", return_value=0.99):
            await civil_war(update, context)

        player = season3.get_player(self.db_path, 1)
        self.assertEqual(player["depth_mm"], 1000)
        self.assertEqual(player["medium_digs"], 1)

    async def test_private_vendor_response_buys_buff(self):
        now = datetime.datetime(2026, 7, 10, 12, 0, 0)
        with patch("db.season3.random.random", return_value=0.06):
            season3.perform_dig(
                self.db_path,
                user_id=1,
                display_name="@miner",
                dig_type="medium",
                base_depth_mm=1000,
                strength_bonus_mm=330,
                base_cooldown_seconds=3600,
                cooldown_reduction_seconds=600,
                roll_count=1,
                chance_scale=1,
                source_chat_id=-100,
                source_message_thread_id=42,
                update_id=1,
                now=now,
            )
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE civil_war_s3_players SET coins = 10 WHERE user_id = 1")
            conn.commit()
        update = self.build_update(chat_type="private", text="1")
        context = self.build_context()

        with patch.dict(os.environ, {"DB_PATH": self.db_path, "ASSETS_DIR": self.assets_dir.name}):
            handled = await process_private_response(update, context)

        self.assertTrue(handled)
        self.assertEqual(season3.get_player(self.db_path, 1)["buffs"]["luck"]["charges"], 1)
        self.assertIn("Куплен бафф", context.bot.send_message.await_args.kwargs["text"])

    def test_global_stats_orders_by_depth(self):
        with patch("db.season3.random.random", return_value=0.99):
            season3.perform_dig(
                self.db_path,
                user_id=1,
                display_name="@miner",
                dig_type="medium",
                base_depth_mm=1000,
                strength_bonus_mm=330,
                base_cooldown_seconds=3600,
                cooldown_reduction_seconds=600,
                roll_count=1,
                chance_scale=1,
                source_chat_id=-100,
                source_message_thread_id=None,
                update_id=1,
            )

        text = format_global_stats(self.db_path)

        self.assertIn("Рейтинг Сезона Миньонов", text)
        self.assertIn("@miner: 1 м", text)

    def test_invalid_event_chance_configuration_uses_defaults(self):
        env = {
            "CIVIL_WAR_S3_ARTIFACT_CHANCE": "0.8",
            "CIVIL_WAR_S3_VENDOR_CHANCE": "0.8",
            "CIVIL_WAR_S3_MINION_CHANCE": "0.8",
            "CIVIL_WAR_S3_RAT_RACE_CHANCE": "0.8",
        }

        with patch.dict(os.environ, env):
            chances = get_event_chances()

        self.assertEqual(chances["artifact_chance"], 0.05)
        self.assertEqual(chances["rat_race_chance"], 0.01)


if __name__ == "__main__":
    unittest.main()
