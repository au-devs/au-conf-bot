"""
civil_war_plot_armor.py — 😈 ПАСХАЛКА, А НЕ БАГ 😈

Скрытые персональные модификаторы удачи для избранных счастливчиков (и не очень).
Не светится в /civil_war_config, не документируется в /help_admin — только для своих.

Как это работает
-----------------
SCENARIOS — пронумерованный список сюжетных бафов/дебафов. Каждый сценарий цепляется
на конкретного @username (или на всех сразу) и на условие: временное окно от старта
сезона, "новичковая неудача-скидка" или именинная неделя.

Если сценарий совпал — его multiplier применяется ТОЛЬКО к шансам success и
rare_success (положительные исходы). rare_loss / mafia_event / rat_event не трогаются:
у остальных исходов ширина сегмента в броске не меняется (см. civil_war.py — это
последовательные пороги для одного и того же random.random(), а не независимые броски).

Если совпало несколько сценариев разом — побеждает первый по списку, эффекты
не складываются (иначе можно случайно устроить кому-то шанс успеха 146%).

Слоты 3 и 5 свободны — дозаполняется по вкусу редакции ✍️
"""
import datetime
import logging

from db.database import get_civil_war_seasons, get_civil_war_stats, get_db_users
from models.user_manager import is_near_birthday


logger = logging.getLogger(__name__)

SCENARIOS = [
    {
        "id": 1,
        "label": "🐣 Скидка новичкам",
        "kind": "newbie_mercy",
        "attempts_below": 3,     # действует, пока попыток меньше этого числа
        "multiplier": 1.5,
    },
    {
        "id": 2,
        "label": "🎂 Именинный баф",
        "kind": "birthday_week",
        "multiplier": 2.0,       # окно берётся из is_near_birthday() (до 14 дней ДО ДР)
    },
    # id 3 — TODO: сюда просится что-то про мафию или крысиный банк
    {
        "id": 4,
        "label": "🍀 Глеб на разгоне",
        "kind": "season_window",
        "tg_username": "@Glebbse",
        "multiplier": 1.75,
        "start_day": 0,
        "end_day": 30,            # весь первый месяц сезона
    },
    # id 5 — TODO: дуэль двух конкретных персонажей? взаимоисключающий баф?
    {
        "id": 6,
        "label": "🌟 Лиса на пике формы",
        "kind": "season_window",
        "tg_username": "@Lisoliz",
        "multiplier": 3.0,
        "start_day": 60,
        "end_day": 67,             # неделя ровно на отметке "2 месяца"
    },
    {
        "id": 7,
        "label": "💀 Расплата за везение",
        "kind": "season_window",
        "tg_username": "@Lisoliz",
        "multiplier": 0.05,
        "start_day": 67,
        "end_day": 74,             # неделя сразу после сценария 6 — удача берёт отпуск
    },
]


def _get_season_start(db_path: str) -> datetime.date | None:
    """Дата старта ТЕКУЩЕГО (ещё не сохранённого) сезона = дата сохранения предыдущего."""
    seasons = get_civil_war_seasons(db_path)  # уже отсортированы DESC по season_id
    if not seasons:
        return None
    _, _, created_at = seasons[0]
    return created_at.date()


def _find_user(db_path: str, user_id: int):
    for user in get_db_users(db_path):
        if user.user_id == user_id:
            return user
    return None


def _resolve(scenario: dict, db_path: str, user_id: int, tg_username: str | None, today: datetime.date) -> float | None:
    kind = scenario["kind"]

    if kind == "newbie_mercy":
        attempts, _ = get_civil_war_stats(db_path, user_id)
        if attempts < scenario["attempts_below"]:
            return scenario["multiplier"]
        return None

    if kind == "birthday_week":
        user = _find_user(db_path, user_id)
        if user is not None and user.birthday and is_near_birthday(user):
            return scenario["multiplier"]
        return None

    if kind == "season_window":
        if scenario.get("tg_username") != tg_username:
            return None
        season_start = _get_season_start(db_path)
        if season_start is None:
            return None
        days_since_start = (today - season_start).days
        if scenario["start_day"] <= days_since_start < scenario["end_day"]:
            return scenario["multiplier"]
        return None

    logger.warning(f"Plot armor: неизвестный kind сценария: {kind!r}")
    return None


def get_plot_armor_multiplier(db_path: str, user_id: int, tg_username: str | None) -> float:
    """1.0 = без изменений. Первый совпавший по порядку SCENARIOS сценарий побеждает."""
    today = datetime.date.today()
    for scenario in SCENARIOS:
        multiplier = _resolve(scenario, db_path, user_id, tg_username, today)
        if multiplier is not None:
            logger.info(
                f"Plot armor: сценарий #{scenario['id']} ({scenario['label']}) "
                f"применён к user_id={user_id}, multiplier={multiplier}"
            )
            return multiplier
    return 1.0


def apply_plot_armor(
    db_path: str,
    user_id: int,
    tg_username: str | None,
    success_chance: float,
    rare_success_chance: float,
) -> tuple[float, float]:
    """Домножает success/rare_success на активный сценарий. Остальные исходы не трогает."""
    multiplier = get_plot_armor_multiplier(db_path, user_id, tg_username)
    if multiplier == 1.0:
        return success_chance, rare_success_chance
    return min(success_chance * multiplier, 1.0), min(rare_success_chance * multiplier, 1.0)
