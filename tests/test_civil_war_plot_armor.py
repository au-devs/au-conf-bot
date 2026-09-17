import datetime
import unittest
from unittest.mock import patch

import db.database as db
from models.user_manager import create_user

from handlers.civil_war_plot_armor import apply_plot_armor, get_plot_armor_multiplier


def add_user(db_path, user_id, tg_username, birthday='01.01.2000'):
    user = create_user({
        'user_id': user_id, 'name': 'Test', 'tg_username': tg_username,
        'birthday': birthday, 'wishlist_url': 'https://example.com',
        'money_gifts': True, 'funny_gifts': True,
    })
    db.add_user(db_path, user)


def patch_today(fake_today: datetime.date):
    class FakeDate(datetime.date):
        @classmethod
        def today(cls):
            return fake_today
    return patch('handlers.civil_war_plot_armor.datetime.date', FakeDate)


class TestPlotArmor(unittest.TestCase):
    def setUp(self):
        self.db_path = 'users_test.sqlite'
        db.create_database(self.db_path)

    def tearDown(self):
        db.clear_database(self.db_path)

    # -- no scenario matches -> neutral --------------------------------

    def test_uninvolved_user_gets_no_modifier(self):
        add_user(self.db_path, 1, '@randomguy')
        # 3 calls to clear the newbie_mercy window (attempts_below=3); no season -> no season_window either
        db.update_civil_war_stats(self.db_path, 1, 1, '@randomguy')
        db.update_civil_war_stats(self.db_path, 1, 1, '@randomguy')
        db.update_civil_war_stats(self.db_path, 1, 1, '@randomguy')
        self.assertEqual(get_plot_armor_multiplier(self.db_path, 1, '@randomguy'), 1.0)

    # -- scenario 1: newbie mercy ---------------------------------------

    def test_scenario1_newbie_mercy_applies_before_third_attempt(self):
        add_user(self.db_path, 1, '@newbie')
        # attempts == 0 in civil_war_stats initially (row not created yet)
        self.assertEqual(get_plot_armor_multiplier(self.db_path, 1, '@newbie'), 1.5)

    def test_scenario1_newbie_mercy_stops_after_threshold(self):
        add_user(self.db_path, 1, '@veteran')
        db.update_civil_war_stats(self.db_path, 1, 1, '@veteran')
        db.update_civil_war_stats(self.db_path, 1, 1, '@veteran')
        db.update_civil_war_stats(self.db_path, 1, 1, '@veteran')  # attempts == 3, not < 3
        self.assertEqual(get_plot_armor_multiplier(self.db_path, 1, '@veteran'), 1.0)

    # -- scenario 2: birthday week ---------------------------------------

    def test_scenario2_birthday_week_applies_near_birthday(self):
        soon = datetime.date.today() + datetime.timedelta(days=5)
        add_user(self.db_path, 1, '@birthdayboy', birthday=soon.strftime('%d.%m.%Y'))
        db.update_civil_war_stats(self.db_path, 1, 1, '@birthdayboy')
        db.update_civil_war_stats(self.db_path, 1, 1, '@birthdayboy')
        db.update_civil_war_stats(self.db_path, 1, 1, '@birthdayboy')  # attempts=3, kills scenario 1
        self.assertEqual(get_plot_armor_multiplier(self.db_path, 1, '@birthdayboy'), 2.0)

    def test_scenario2_birthday_week_inactive_far_from_birthday(self):
        far = datetime.date.today() + datetime.timedelta(days=200)
        add_user(self.db_path, 1, '@notyet', birthday=far.strftime('%d.%m.%Y'))
        db.update_civil_war_stats(self.db_path, 1, 1, '@notyet')
        db.update_civil_war_stats(self.db_path, 1, 1, '@notyet')
        db.update_civil_war_stats(self.db_path, 1, 1, '@notyet')
        self.assertEqual(get_plot_armor_multiplier(self.db_path, 1, '@notyet'), 1.0)

    # -- scenario priority: earlier id wins when multiple match ----------

    def test_first_matching_scenario_wins_not_stacked(self):
        soon = datetime.date.today() + datetime.timedelta(days=5)
        add_user(self.db_path, 1, '@luckyboth', birthday=soon.strftime('%d.%m.%Y'))
        # attempts == 0 -> scenario 1 (newbie) AND scenario 2 (birthday) both match;
        # scenario 1 is earlier in SCENARIOS, so it must win (1.5, not 2.0)
        self.assertEqual(get_plot_armor_multiplier(self.db_path, 1, '@luckyboth'), 1.5)

    # -- scenarios 4/6/7: season-window, specific usernames ---------------

    def test_scenario4_glebbse_boosted_during_first_month(self):
        add_user(self.db_path, 1, '@Glebbse')
        db.update_civil_war_stats(self.db_path, 1, 1, '@Glebbse')
        db.update_civil_war_stats(self.db_path, 1, 1, '@Glebbse')
        db.update_civil_war_stats(self.db_path, 1, 1, '@Glebbse')  # kill scenario 1
        season_start = datetime.datetime(2026, 1, 1)
        db.create_civil_war_season(self.db_path, 'season 1', [], created_at=season_start)

        with patch_today(datetime.date(2026, 1, 15)):  # day 14, inside [0, 30)
            self.assertEqual(get_plot_armor_multiplier(self.db_path, 1, '@Glebbse'), 1.75)

    def test_scenario4_glebbse_expires_after_first_month(self):
        add_user(self.db_path, 1, '@Glebbse')
        db.update_civil_war_stats(self.db_path, 1, 1, '@Glebbse')
        db.update_civil_war_stats(self.db_path, 1, 1, '@Glebbse')
        db.update_civil_war_stats(self.db_path, 1, 1, '@Glebbse')
        season_start = datetime.datetime(2026, 1, 1)
        db.create_civil_war_season(self.db_path, 'season 1', [], created_at=season_start)

        with patch_today(datetime.date(2026, 2, 5)):  # day 35, outside [0, 30)
            self.assertEqual(get_plot_armor_multiplier(self.db_path, 1, '@Glebbse'), 1.0)

    def test_scenario4_does_not_apply_to_other_usernames(self):
        add_user(self.db_path, 2, '@SomeoneElse')
        db.update_civil_war_stats(self.db_path, 2, 1, '@SomeoneElse')
        db.update_civil_war_stats(self.db_path, 2, 1, '@SomeoneElse')
        db.update_civil_war_stats(self.db_path, 2, 1, '@SomeoneElse')
        season_start = datetime.datetime(2026, 1, 1)
        db.create_civil_war_season(self.db_path, 'season 1', [], created_at=season_start)

        with patch_today(datetime.date(2026, 1, 15)):
            self.assertEqual(get_plot_armor_multiplier(self.db_path, 2, '@SomeoneElse'), 1.0)

    def test_scenario6_lisoliz_peak_luck_two_months_in(self):
        add_user(self.db_path, 3, '@Lisoliz')
        db.update_civil_war_stats(self.db_path, 3, 1, '@Lisoliz')
        db.update_civil_war_stats(self.db_path, 3, 1, '@Lisoliz')
        db.update_civil_war_stats(self.db_path, 3, 1, '@Lisoliz')
        season_start = datetime.datetime(2026, 1, 1)
        db.create_civil_war_season(self.db_path, 'season 1', [], created_at=season_start)

        with patch_today(datetime.date(2026, 3, 5)):  # day 63, inside [60, 67)
            self.assertEqual(get_plot_armor_multiplier(self.db_path, 3, '@Lisoliz'), 3.0)

    def test_scenario7_lisoliz_payback_week_right_after(self):
        add_user(self.db_path, 3, '@Lisoliz')
        db.update_civil_war_stats(self.db_path, 3, 1, '@Lisoliz')
        db.update_civil_war_stats(self.db_path, 3, 1, '@Lisoliz')
        db.update_civil_war_stats(self.db_path, 3, 1, '@Lisoliz')
        season_start = datetime.datetime(2026, 1, 1)
        db.create_civil_war_season(self.db_path, 'season 1', [], created_at=season_start)

        with patch_today(datetime.date(2026, 3, 10)):  # day 68, inside [67, 74)
            self.assertEqual(get_plot_armor_multiplier(self.db_path, 3, '@Lisoliz'), 0.05)

    def test_scenario6_and_7_do_not_overlap(self):
        add_user(self.db_path, 3, '@Lisoliz')
        db.update_civil_war_stats(self.db_path, 3, 1, '@Lisoliz')
        db.update_civil_war_stats(self.db_path, 3, 1, '@Lisoliz')
        db.update_civil_war_stats(self.db_path, 3, 1, '@Lisoliz')
        season_start = datetime.datetime(2026, 1, 1)
        db.create_civil_war_season(self.db_path, 'season 1', [], created_at=season_start)

        with patch_today(datetime.date(2026, 4, 1)):  # day 90, well outside both windows
            self.assertEqual(get_plot_armor_multiplier(self.db_path, 3, '@Lisoliz'), 1.0)

    # -- apply_plot_armor: only success/rare_success are touched ----------

    def test_apply_plot_armor_scales_only_success_and_rare(self):
        add_user(self.db_path, 3, '@Lisoliz')
        db.update_civil_war_stats(self.db_path, 3, 1, '@Lisoliz')
        db.update_civil_war_stats(self.db_path, 3, 1, '@Lisoliz')
        db.update_civil_war_stats(self.db_path, 3, 1, '@Lisoliz')
        season_start = datetime.datetime(2026, 1, 1)
        db.create_civil_war_season(self.db_path, 'season 1', [], created_at=season_start)

        with patch_today(datetime.date(2026, 3, 5)):  # scenario 6 window, x3.0
            success, rare = apply_plot_armor(self.db_path, 3, '@Lisoliz', 0.0666, 0.00666)

        self.assertAlmostEqual(success, 0.1998)
        self.assertAlmostEqual(rare, 0.01998)

    def test_apply_plot_armor_is_noop_when_no_scenario_matches(self):
        add_user(self.db_path, 1, '@randomguy')
        db.update_civil_war_stats(self.db_path, 1, 1, '@randomguy')
        db.update_civil_war_stats(self.db_path, 1, 1, '@randomguy')
        db.update_civil_war_stats(self.db_path, 1, 1, '@randomguy')
        success, rare = apply_plot_armor(self.db_path, 1, '@randomguy', 0.0666, 0.00666)
        self.assertEqual((success, rare), (0.0666, 0.00666))


if __name__ == '__main__':
    unittest.main()
