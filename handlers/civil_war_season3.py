import datetime
import logging
import os
import random
from dataclasses import dataclass
from pathlib import Path

from telegram import Update
from telegram.ext import ContextTypes

from db.database import get_command_last_used_at, has_verified_private_chat, upsert_command_last_used_at
from db.season3 import get_leaderboard, get_next_pending, get_player, is_active, perform_dig, resolve_minion, \
    resolve_rat_wager, resolve_vendor, set_active, set_rat_choice
from handlers.admin_checker import is_admin
from handlers.assets import resolve_asset_path, send_asset


DEFAULT_ASSETS_DIR = Path("/data/assets")
STATS_CHAT_IDS_KEY = "stats_chat_ids"
STATS_COMMAND = "stats"
STATS_COOLDOWN_HOURS = 3

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DigConfig:
    key: str
    label: str
    base_depth_mm: int
    strength_bonus_mm: int
    cooldown_seconds: int
    cooldown_reduction_seconds: int
    roll_count: int
    chance_scale: float
    asset_name: str


DIG_CONFIGS = {
    "small": DigConfig("small", "малую", 250, 80, 15 * 60, 150, 1, 0.25, "s3_dig_small"),
    "medium": DigConfig("medium", "среднюю", 1000, 330, 60 * 60, 600, 1, 1.0, "s3_dig_medium"),
    "large": DigConfig("large", "крупную", 6000, 2000, 6 * 60 * 60, 3600, 6, 1.0, "s3_dig_large"),
}

ARTIFACT_LABELS = {
    "small": "малый артефакт",
    "medium": "средний артефакт",
    "large": "большой артефакт",
}
BUFF_LABELS = {
    "luck": "удача",
    "strength": "сила копания",
    "cooldown": "откат копания",
    "artifact": "поиск артефактов",
}
OPPRESSION_RESULTS = (
    ("В срундуке насрано. Игровые показатели не изменились.", "s3_oppression_chest"),
    ("За спиной стоит миньон. Игровые показатели не изменились.", "s3_oppression_minion"),
    ("-1 к Психике. Психики в игре нет, поэтому игровые показатели не изменились.", "s3_oppression_psyche"),
    ("-1 к Крутости. Крутости в игре нет, поэтому игровые показатели не изменились.", "s3_oppression_coolness"),
)
DEFAULT_EVENT_CHANCES = {
    "artifact_chance": 0.05,
    "vendor_chance": 0.02,
    "minion_chance": 0.04,
    "rat_race_chance": 0.01,
    "oppression_chance": 0.10,
}
EVENT_CHANCE_ENV = {
    "artifact_chance": "CIVIL_WAR_S3_ARTIFACT_CHANCE",
    "vendor_chance": "CIVIL_WAR_S3_VENDOR_CHANCE",
    "minion_chance": "CIVIL_WAR_S3_MINION_CHANCE",
    "rat_race_chance": "CIVIL_WAR_S3_RAT_RACE_CHANCE",
    "oppression_chance": "CIVIL_WAR_S3_OPPRESSION_CHANCE",
}


def get_assets_dir() -> Path:
    return Path(os.getenv("ASSETS_DIR", str(DEFAULT_ASSETS_DIR)))


def get_event_chances() -> dict[str, float]:
    chances = {}
    for key, default in DEFAULT_EVENT_CHANCES.items():
        raw = os.getenv(EVENT_CHANCE_ENV[key])
        try:
            chance = default if raw is None else float(raw)
        except ValueError:
            logger.warning("Invalid %s=%r, using %s", EVENT_CHANCE_ENV[key], raw, default)
            chance = default
        chances[key] = min(max(chance, 0), 1)
    max_main_total = (
        2 * chances["artifact_chance"]
        + chances["vendor_chance"]
        + 2 * chances["minion_chance"]
        + chances["rat_race_chance"]
    )
    if max_main_total > 1:
        logger.warning("Season 3 buffed event chances total %.4f; using defaults", max_main_total)
        return DEFAULT_EVENT_CHANCES.copy()
    return chances


def format_depth(depth_mm: int) -> str:
    meters = depth_mm / 1000
    return f"{meters:.3f}".rstrip("0").rstrip(".")


def format_duration(seconds: int) -> str:
    seconds = max(int(seconds), 0)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def get_display_name(user) -> str:
    username = getattr(user, "username", None)
    if username:
        return f"@{username}"
    return getattr(user, "full_name", None) or getattr(user, "name", None) or str(user.id)


def _is_admin(user_id: int | None) -> bool:
    if user_id is None:
        return False
    try:
        return is_admin(user_id)
    except (AttributeError, TypeError, ValueError):
        return False


def _source_kwargs(update: Update) -> tuple[int | None, int | None]:
    chat = update.effective_chat
    message = update.effective_message
    if chat is None:
        return None, None
    return chat.id, getattr(message, "message_thread_id", None)


async def _send_asset_or_text(
    bot,
    *,
    chat_id: int,
    text: str,
    asset_name: str,
    message_thread_id: int | None = None,
) -> None:
    kwargs = {"chat_id": chat_id}
    if message_thread_id is not None:
        kwargs["message_thread_id"] = message_thread_id
    asset_path = resolve_asset_path(get_assets_dir(), asset_name)
    if asset_path.exists():
        await send_asset(bot, asset_path, caption=text, **kwargs)
    else:
        await bot.send_message(text=text, **kwargs)


def _remaining_seconds(next_dig_at: datetime.datetime, now: datetime.datetime | None = None) -> int:
    current = now or datetime.datetime.now()
    return max(int((next_dig_at - current).total_seconds()), 0)


async def dig(update: Update, context: ContextTypes.DEFAULT_TYPE, dig_type: str) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    db_path = os.getenv("DB_PATH")
    if not has_verified_private_chat(db_path, user.id):
        await message.reply_text("Сначала заполни профиль и напиши /start боту в личку.")
        return

    config = DIG_CONFIGS[dig_type]
    source_chat_id, source_thread_id = _source_kwargs(update)
    chat = update.effective_chat
    if chat is not None and getattr(chat, "type", None) != "private":
        context.bot_data.setdefault(STATS_CHAT_IDS_KEY, set()).add(chat.id)
    result = perform_dig(
        db_path,
        user_id=user.id,
        display_name=get_display_name(user),
        dig_type=config.key,
        base_depth_mm=config.base_depth_mm,
        strength_bonus_mm=config.strength_bonus_mm,
        base_cooldown_seconds=config.cooldown_seconds,
        cooldown_reduction_seconds=config.cooldown_reduction_seconds,
        roll_count=config.roll_count,
        chance_scale=config.chance_scale,
        source_chat_id=source_chat_id,
        source_message_thread_id=source_thread_id,
        update_id=getattr(update, "update_id", None),
        **get_event_chances(),
    )
    if result["status"] == "inactive":
        await message.reply_text("Сезон Миньонов завершен.")
        return
    if result["status"] == "duplicate":
        return
    if result["status"] == "cooldown":
        remaining = _remaining_seconds(result["next_dig_at"])
        await message.reply_text(f"Следующая копка доступна через {format_duration(remaining)}.")
        return

    bonus_text = ""
    if result["bonus_depth_mm"]:
        bonus_text = f" Бафф силы добавил {format_depth(result['bonus_depth_mm'])} м."
    text = (
        f"{get_display_name(user)} выполнил {config.label} копку: "
        f"+{format_depth(result['base_depth_mm'] + result['bonus_depth_mm'])} м.{bonus_text} "
        f"Глубина: {format_depth(result['depth_mm'])} м. "
        f"Следующая копка через {format_duration(result['cooldown_seconds'])}."
    )
    if source_chat_id is not None:
        await _send_asset_or_text(
            context.bot,
            chat_id=source_chat_id,
            message_thread_id=source_thread_id,
            text=text,
            asset_name=config.asset_name,
        )

    for event in result["events"]:
        if event["type"] == "artifact" and source_chat_id is not None:
            artifact_text = (
                f"{get_display_name(user)} раскопал {ARTIFACT_LABELS[event['rarity']]} "
                f"и автоматически продал его за {event['coins']} монет."
            )
            await _send_asset_or_text(
                context.bot,
                chat_id=source_chat_id,
                message_thread_id=source_thread_id,
                text=artifact_text,
                asset_name=f"s3_artifact_{event['rarity']}",
            )
        elif event["type"] == "oppression" and source_chat_id is not None:
            oppression_text, oppression_asset = random.choice(OPPRESSION_RESULTS)
            await _send_asset_or_text(
                context.bot,
                chat_id=source_chat_id,
                message_thread_id=source_thread_id,
                text=f"{get_display_name(user)}: {oppression_text}",
                asset_name=oppression_asset,
            )

    if any(event["type"] in {"vendor", "minion", "rat_race"} for event in result["events"]):
        await _send_pending_prompt(context.bot, db_path, user.id)


async def average_dig(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await dig(update, context, "small")


async def mid_dig(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await dig(update, context, "medium")


async def big_dig(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await dig(update, context, "large")


async def civil_war(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await mid_dig(update, context)


def is_civil_war_trigger(text: str | None) -> bool:
    if text is None:
        return False
    normalized = " ".join(text.strip().lower().split())
    return normalized == "гражданская война"


async def _send_pending_prompt(bot, db_path: str, user_id: int) -> None:
    pending = get_next_pending(db_path, user_id)
    if pending is None:
        return
    event_type = pending["event_type"]
    if event_type == "vendor":
        text = (
            "Ты откопал торговый автомат. Выбери покупку за 10 монет:\n"
            "1. Удача\n2. Сила копания\n3. Откат копания\n"
            "4. Поиск артефактов\n0. Ничего не покупать"
        )
        asset_name = "s3_vendor"
    elif event_type == "minion":
        text = (
            "Ты встретил миньона. Ответь цифрой:\n"
            "1. Мгновенная малая копка без событий и баффов\n"
            "2. Миньон трясет попой: шанс артефакта 25%\n"
            "3. Повтор обычной копки; шанс отката на 2 м - 20%"
        )
        asset_name = "s3_minion"
    elif pending["state"] == "wager":
        text = "Введи ставку от 1 до 10 монет."
        asset_name = "s3_rat_race"
    else:
        text = "Крысиные бега. Выбери крысу номером от 1 до 6."
        asset_name = "s3_rat_race"
    await _send_asset_or_text(bot, chat_id=user_id, text=text, asset_name=asset_name)


async def process_private_response(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    chat = update.effective_chat
    message = update.effective_message
    user = update.effective_user
    if chat is None or message is None or user is None or getattr(chat, "type", None) != "private":
        return False
    db_path = os.getenv("DB_PATH")
    pending = get_next_pending(db_path, user.id)
    if pending is None:
        return False
    text = (message.text or "").strip()
    if pending["event_type"] == "vendor":
        result = resolve_vendor(db_path, user.id, pending["pending_id"], text)
        if result["status"] == "invalid":
            await message.reply_text("Ответь цифрой от 0 до 4.")
            return True
        if result["status"] == "insufficient":
            await message.reply_text(f"Не хватает монет. Баланс: {result['coins']}.")
            return True
        if result["status"] == "bought":
            await _send_asset_or_text(
                context.bot,
                chat_id=user.id,
                text=f"Куплен бафф «{BUFF_LABELS[result['buff_type']]}». Осталось {result['coins']} монет.",
                asset_name=f"s3_vendor_{result['buff_type']}",
            )
        elif result["status"] == "skipped":
            await _send_asset_or_text(
                context.bot,
                chat_id=user.id,
                text="Покупка пропущена.",
                asset_name="s3_vendor_skip",
            )
        else:
            await message.reply_text("Это предложение уже обработано.")
            return True
    elif pending["event_type"] == "minion":
        result = resolve_minion(db_path, user.id, pending["pending_id"], text)
        if result["status"] == "invalid":
            await message.reply_text("Ответь 1, 2 или 3.")
            return True
        if result["status"] == "stale":
            await message.reply_text("Это предложение уже обработано.")
            return True
        if "artifact" in result:
            artifact = result["artifact"]
            await _send_asset_or_text(
                context.bot,
                chat_id=user.id,
                text=f"Миньон вытряс {ARTIFACT_LABELS[artifact['rarity']]}. Продано за {artifact['coins']} монет.",
                asset_name=f"s3_artifact_{artifact['rarity']}",
            )
        elif text == "2":
            await _send_asset_or_text(
                context.bot,
                chat_id=user.id,
                text="Миньон старался, но артефакт не выпал.",
                asset_name="s3_minion_no_artifact",
            )
        elif result.get("rolled_back"):
            await _send_asset_or_text(
                context.bot,
                chat_id=user.id,
                text=f"Миньон отбросил тебя назад на {format_depth(-result['depth_delta_mm'])} м.",
                asset_name="s3_minion_rollback",
            )
        else:
            asset_name = "s3_minion_instant" if text == "1" else "s3_minion_dig"
            await _send_asset_or_text(
                context.bot,
                chat_id=user.id,
                text=f"Миньон докопал еще {format_depth(result.get('depth_delta_mm', 0))} м.",
                asset_name=asset_name,
            )
    elif pending["state"] == "choice":
        if not text.isdigit():
            await message.reply_text("Выбери крысу номером от 1 до 6.")
            return True
        result = set_rat_choice(db_path, user.id, pending["pending_id"], int(text))
        if result["status"] == "invalid":
            await message.reply_text("Выбери крысу номером от 1 до 6.")
            return True
        if result["status"] == "stale":
            await message.reply_text("Это предложение уже обработано.")
            return True
        await message.reply_text(f"Крыса {result['rat_number']} выбрана. Введи ставку от 1 до 10 монет.")
        return True
    else:
        if not text.isdigit():
            await message.reply_text("Введи ставку целым числом от 1 до 10.")
            return True
        result = resolve_rat_wager(db_path, user.id, pending["pending_id"], int(text))
        if result["status"] == "invalid":
            await message.reply_text("Ставка должна быть от 1 до 10 монет.")
            return True
        if result["status"] == "insufficient":
            await message.reply_text(f"Не хватает монет. Баланс: {result['coins']}.")
            return True
        if result["status"] == "stale":
            await message.reply_text("Это предложение уже обработано.")
            return True
        if result["won"]:
            await _send_asset_or_text(
                context.bot,
                chat_id=user.id,
                text=(
                    f"Победила крыса {result['winner']}. Выплата: {result['wager'] * 6} монет, "
                    f"чистая прибыль: {result['coins_delta']}."
                ),
                asset_name="s3_rat_race_win",
            )
        else:
            await _send_asset_or_text(
                context.bot,
                chat_id=user.id,
                text=f"Победила крыса {result['winner']}. Ставка {result['wager']} монет проиграна.",
                asset_name="s3_rat_race_loss",
            )
    await _send_pending_prompt(context.bot, db_path, user.id)
    return True


def format_personal_stats(player: dict | None, now: datetime.datetime | None = None) -> str:
    if player is None:
        return "Ты еще не копал в Сезоне Миньонов."
    current = now or datetime.datetime.now()
    remaining = 0
    if player["next_dig_at"] and player["next_dig_at"] > current:
        remaining = int((player["next_dig_at"] - current).total_seconds())
    buffs = []
    for buff_type, data in player["buffs"].items():
        if data["charges"]:
            buffs.append(f"{BUFF_LABELS.get(buff_type, buff_type)}: {data['charges']} зарядов")
        elif data["remaining_units"]:
            if buff_type == "strength":
                value = f"{format_depth(data['remaining_units'])} м прочности"
            elif buff_type == "cooldown":
                value = f"{format_duration(data['remaining_units'])} сокращения"
            else:
                value = f"{data['remaining_units']} ресурса"
            buffs.append(f"{BUFF_LABELS.get(buff_type, buff_type)}: {value}")
    buffs_text = ", ".join(buffs) if buffs else "нет"
    return (
        "Сезон Миньонов\n"
        f"Глубина: {format_depth(player['depth_mm'])} м\n"
        f"Монеты: {player['coins']}\n"
        f"Копки: малые {player['small_digs']}, средние {player['medium_digs']}, крупные {player['large_digs']}\n"
        f"Артефакты: малые {player['artifacts_small']}, средние {player['artifacts_medium']}, "
        f"крупные {player['artifacts_large']}\n"
        f"Cooldown: {format_duration(remaining)}\n"
        f"Баффы: {buffs_text}"
    )


async def personal_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    db_path = os.getenv("DB_PATH")
    await message.reply_text(format_personal_stats(get_player(db_path, user.id)))
    await _send_pending_prompt(context.bot, db_path, user.id)


def format_global_stats(db_path: str) -> str:
    leaderboard = get_leaderboard(db_path)
    if not leaderboard:
        return "Статистики Сезона Миньонов пока нет."
    lines = ["Рейтинг Сезона Миньонов"]
    for place, (_, display_name, depth_mm, coins) in enumerate(leaderboard, start=1):
        lines.append(f"{place}. {display_name}: {format_depth(depth_mm)} м | {coins} монет")
    return "\n".join(lines)


async def global_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None:
        return
    db_path = os.getenv("DB_PATH")
    now = datetime.datetime.now()
    admin = _is_admin(getattr(user, "id", None))
    last_used = get_command_last_used_at(db_path, STATS_COMMAND)
    cooldown = datetime.timedelta(hours=STATS_COOLDOWN_HOURS)
    if not admin and last_used is not None and now - last_used < cooldown:
        await message.reply_text(
            f"/stats можно запускать не чаще раза в {STATS_COOLDOWN_HOURS} часа. "
            f"Осталось: {format_duration(int((cooldown - (now - last_used)).total_seconds()))}"
        )
        return
    if not admin:
        upsert_command_last_used_at(db_path, STATS_COMMAND, now)
    await message.reply_text(format_global_stats(db_path))


async def send_daily_stats(context: ContextTypes.DEFAULT_TYPE) -> None:
    db_path = os.getenv("DB_PATH")
    if not is_active(db_path):
        return
    text = format_global_stats(db_path)
    chat_ids = {chat_id for chat_id in context.bot_data.get(STATS_CHAT_IDS_KEY, set()) if chat_id < 0}
    context.bot_data[STATS_CHAT_IDS_KEY] = chat_ids
    for chat_id in chat_ids:
        try:
            await context.bot.send_message(chat_id=chat_id, text=text)
        except Exception as exc:
            logger.warning("Failed to send season 3 stats to chat_id=%s: %s", chat_id, exc)


async def end_season(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None or not _is_admin(user.id):
        if message is not None:
            await message.reply_text("Команда доступна только админу.")
        return
    set_active(os.getenv("DB_PATH"), False)
    await message.reply_text("Сезон Миньонов завершен. Cooldown и pending-события отключены.")


async def resume_season(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None or not _is_admin(user.id):
        if message is not None:
            await message.reply_text("Команда доступна только админу.")
        return
    set_active(os.getenv("DB_PATH"), True)
    await message.reply_text("Сезон Миньонов включен. Существующий прогресс сохранен.")
