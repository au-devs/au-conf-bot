# AGENTS.md

Instructions for AI coding agents working in this repository.
Read this file fully before editing code.

## 1. Project summary

- Telegram bot for a private group chat ("au-conf").
- Language: Python 3.12. Framework: `python-telegram-bot[job-queue]==20.7` (async).
- Storage: one SQLite file. Path comes from env `DB_PATH`.
- No ORM. All SQL is raw `sqlite3` in `db/`.
- All user-facing bot texts are in Russian. Code, identifiers, logs are in English.
- Entry point: `main.py`.

Features:

- User profile quiz (`/start` in private chat), `/info`, `/edit_info`.
- Admin user management: `/new_database`, `/add_user`, `/get_users`, `/remove_user`.
- Birthday reminders in group chats.
- Mini-game "civil war". It has seasons. Season 3 ("Minion Season", digging) code is retained, but the game is temporarily disabled on `feature/disable-civil-war`.
- `/civil_war` is registered as a stub and replies `отвалилась пиписька`. Other game commands, text triggers and daily stats are not registered.

## 2. Repository map

```text
main.py                          App setup and handler registration (game and daily job disabled)
db/
  create_db.sql                  Full schema for a NEW database (all seasons)
  database.py                    Core DB functions + ensure_* compat migrations (seasons 1-2)
  season3.py                     Season 3 DB layer: ensure_schema() + all game logic in transactions
handlers/
  message_handler.py             Router for all non-command messages (order matters)
  civil_war_season3.py           Dormant game handlers: digs, private choices, stats, season on/off
  civil_war.py                   Season 1-2 roll logic (legacy, still imported for helpers)
  civil_war_season2.py           Season 2 mafia/rat private events (legacy)
  global_stats.py                Season 2 stats and daily effects (legacy)
  civil_war_seasons.py           Save/list season snapshots (season 1-2 tables)
  civil_war_chances.py           Season 1-2 chance getters (env + DB overrides)
  civil_war_admin_config.py      /help_admin, /civil_war_config (private admin menu)
  civil_war_admin_events.py      /test_civil_war_* asset test commands
  assets.py                      resolve_asset_path(), send_asset()
  admin_checker.py               is_admin() from env ADMINS_IDS
  quiz.py, start_handler.py, user_info.py, edit_user_info.py   Profile quiz
  add_user.py, get_users.py, remove_user.py, new_database.py   Admin user commands
  birthday_reminders.py          Birthday reminder logic
models/                          User class and helpers
util/util.py                     Markdown escaping, user list formatting
tests/                           unittest test suite
seasons/season-1.md, season-2.md Game rules (Russian) for past seasons
SEASON3_DRAFT.md                 Season 3 design + fixed decisions (Russian). Source of truth for rules.
SEASON3_ASSETS.md                Season 3 asset basenames
CODEX_CONTEXT.md                 Older project notes (Russian). Mostly about season 2.
```

## 3. Commands

Run all commands from the repository root.

Setup:

```bash
python3 -m pip install -r requirements.txt
```

Run the bot (needs a real token in `.env`):

```bash
python3 main.py
```

Required checks after every change:

```bash
python3 -m py_compile main.py db/*.py handlers/*.py models/*.py util/*.py tests/*.py
python3 -m unittest discover -s tests -p 'test_*.py'
```

Run one test module:

```bash
python3 -m unittest tests.test_civil_war_season3
```

Notes about tests:

- Tests do NOT need `python-telegram-bot` installed. They stub `telegram` and `telegram.ext` via `sys.modules`.
- Tests do NOT need network or a bot token.
- `tests/test_database.py` writes `users_test.sqlite` in the repo root. This file is ignored by git. Do not commit `*.sqlite`.
- `tests/user_manager_tests.py` does not match the `test_*.py` pattern. Run it explicitly if you touch `models/`:
  `python3 -m unittest tests.user_manager_tests`
- Current baseline: all tests pass. Keep it that way.

## 4. Configuration

- Env is loaded with `python-dotenv` from `.env` in the working directory. Template: `.env.example`.
- Main variables: `TELEGRAM_BOT_TOKEN`, `ADMINS_IDS` (comma-separated ints), `DB_PATH`, `ASSETS_DIR` (default `/data/assets`).
- Season 3 chance overrides: `CIVIL_WAR_S3_ARTIFACT_CHANCE`, `CIVIL_WAR_S3_VENDOR_CHANCE`, `CIVIL_WAR_S3_MINION_CHANCE`, `CIVIL_WAR_S3_RAT_RACE_CHANCE`, `CIVIL_WAR_S3_OPPRESSION_CHANCE`.
- Season 1-2 variables (`CIVIL_WAR_*_CHANCE`, `RAT_*`, caption templates) are listed in `README.md`.
- Read env values at call time with `os.getenv(...)`, not at import time. Tests patch env per test.
- Never hardcode tokens or admin IDs. Never commit `.env`.
- Bot persistence file: `$ASSETS_DIR/bot_persistence.pkl` (PicklePersistence). It stores `bot_data`, `chat_data`, `user_data`.

## 5. Architecture rules

Handler layer (`handlers/`):

- Handlers are `async def name(update, context) -> None`.
- Handlers parse input, call DB functions, send messages. Keep game math out of handlers.
- Always guard: `if message is None or user is None: return`.
- Get DB path with `os.getenv("DB_PATH")` inside the handler.
- New command: write the handler, then register it in `main.py` with `CommandHandler`. Add it to `post_init` command list only if it is public.
- Admin-only commands must check `is_admin(user.id)`. Some admin commands also require a private chat (see `_is_private_admin` in `civil_war_admin_config.py`).

Message routing (`handlers/message_handler.py`):

- Commands never reach `message_handler` (filter `~filters.COMMAND`).
- On the disabled-game branch, the generic handler only runs the quiz/profile edit state machine and then birthday reminders.
- `/civil_war` is registered directly in `main.py` using `disabled_civil_war`; the old game routes remain in their modules but are not connected.
- Restore the previous routes only together with their command registrations and tests.

DB layer (`db/`):

- One function = one connection: `with sqlite3.connect(db_path) as conn:`.
- Use parameterized queries (`?`). Never format user input into SQL.
  f-strings are allowed only for fixed column names chosen from a whitelist in code.
- Multi-step state changes must be atomic: `conn.execute("BEGIN IMMEDIATE")`, do all reads and writes, then `conn.commit()`.
  See `perform_dig`, `resolve_vendor`, `resolve_minion`, `resolve_rat_wager` in `db/season3.py`.
- Timestamps are stored as ISO strings (`datetime.isoformat()`), naive local time.
- Season 3 functions return plain dicts with a `"status"` key (`"ok"`, `"cooldown"`, `"duplicate"`, `"inactive"`, `"invalid"`, `"stale"`, `"insufficient"`, `"bought"`, `"skipped"`). Handlers branch on `status`. Keep this contract.
- Season 3 money and depth changes must also write a row to `civil_war_s3_ledger`.

Schema changes:

- A new table or column must be added in TWO places:
  1. `db/create_db.sql` (used only when the DB file does not exist yet).
  2. The matching `ensure_*` function: `db/season3.py::ensure_schema` for season 3, `db/database.py::ensure_*` for older tables. This migrates existing production databases.
- Use `CREATE TABLE IF NOT EXISTS`. For new columns on old tables, check `PRAGMA table_info` then `ALTER TABLE ADD COLUMN` (see `ensure_civil_war_stats_table`).
- Never drop or rename existing tables or columns. Production data lives in them.

Assets:

- Send media only through `handlers/assets.py` (`resolve_asset_path` + `send_asset`) or `_send_asset_or_text` in season 3.
- Assets are resolved by basename. Extensions: `.jpg .jpeg .png .webp .gif`. GIF is sent as animation.
- Season 3 must fall back to plain text when an asset file is missing.
- New season 3 asset name -> add it to `SEASON3_ASSETS.md`.

## 6. Season 3 rules (retained, currently disabled)

Full rules: `SEASON3_DRAFT.md`, section "Зафиксированные решения". Short version:

- Commands: `/average_dig` (small), `/mid_dig` (medium), `/big_dig` (large).
  `/civil_war` and text "гражданская война" = `/mid_dig`.
- Dig configs are in `DIG_CONFIGS` in `handlers/civil_war_season3.py`.

| Dig    | Depth  | Cooldown | Rolls | Chance scale |
|--------|--------|----------|-------|--------------|
| small  | 0.25 m | 15 min   | 1     | 0.25         |
| medium | 1 m    | 1 h      | 1     | 1.0          |
| large  | 6 m    | 6 h      | 6     | 1.0          |

- Depth is stored in millimeters (`depth_mm`, int). Never use floats for depth or coins in the DB.
- Only verified users can dig: row in `users` AND row in `bot_private_chats` (`has_verified_private_chat`).
- Events per roll (mutually exclusive): artifact, vendor, minion, rat race. Oppression is a separate, cosmetic roll for top-3 players at depth >= 50 m.
- Vendor, minion, rat race create rows in `civil_war_s3_pending`. They are answered in private chat, one at a time, in order. No TTL.
- `/end_minion_season` sets inactive and closes all pending rows. `/resume_minion_season` re-enables without reset.

## 7. Invariants (do not break)

- Digs are idempotent per Telegram `update_id` (`civil_war_s3_digs.update_id UNIQUE`). A repeated update must return `"duplicate"` and send nothing.
- Cooldown check and dig write happen in the same `BEGIN IMMEDIATE` transaction. Do not split them.
- A pending choice is resolved at most once. Already processed or wrong pending -> `"stale"`.
- Inactive season: no digs, no pending processing.
- Daily stats go only to group chats (`chat_id < 0`). Never send them to private chats.
- Luck / artifact buffs: multiplier is max 2x; one charge is spent only when the event actually happens.
- Rat race win pays `wager * 6` (wager returned + 5x profit). Wager is taken when accepted.
- Season 2 (legacy) invariants are in `CODEX_CONTEXT.md` section "Хрупкие инварианты". Keep them if you touch season 2 code.
- Do not change existing Russian user-facing texts unless the task asks for it. Many tests assert exact strings.

## 8. Testing rules

- Every behavior change needs a test in `tests/`. Use `unittest` only (no pytest-specific features).
- Async handlers: use `unittest.IsolatedAsyncioTestCase` and `AsyncMock` for `context.bot` methods.
- Fake Telegram objects with `types.SimpleNamespace` (see `tests/test_civil_war_season3.py`).
- Each test uses its own temporary SQLite file (`tempfile`) and deletes it in `tearDown`.
- Control randomness by patching the module where it is used, e.g. `patch("db.season3.random.random", return_value=0.99)` or `side_effect=[...]` for several rolls.
- Pass `now=` explicitly to DB functions instead of relying on the real clock.
- Concurrency tests exist (`tests/test_civil_war_threading.py`, `ThreadPoolExecutor` in season 3 tests). Keep them passing.

## 9. Code style

- Follow existing style: 4 spaces, type hints, `str | None` syntax, line length ~120.
- Module logger: `logger = logging.getLogger(__name__)`. Do not use `print`.
- Use `%s` formatting or f-strings in logs, as nearby code does.
- No new dependencies unless the task requires it. If added, pin the version in `requirements.txt`.
- No emojis in code.
- Keep changes minimal and local. Do not refactor unrelated code.
- Do not write new documentation files unless asked. Update existing docs (`README.md`, `SEASON3_DRAFT.md`, `SEASON3_ASSETS.md`) when behavior they describe changes.

## 10. Do not

- Do not commit, push, or rewrite git history unless the user asks.
- Do not commit `.env`, `*.sqlite`, `bot_persistence.pkl`, `__pycache__/`.
- Do not run `python3 main.py` against a production token or production DB.
- Do not delete or reset data in `civil_war_s3_*`, `civil_war_stats`, `users` tables in code paths that are not explicit admin commands.
- Do not remove legacy season 1-2 code. Snapshots and admin tools still use it.

## 11. Known quirks

- `Dockerfile` uses exec-form `ENTRYPOINT` with `"$ENV_FILE"`; the variable is not expanded and `main.py` ignores `--env-file`. `.env` is read from the working directory `/app`.
- `.env.example` has `DB_BACKUP_PATH` and `MIGRATION`; no code reads them.
- `get_assets_dir()` is duplicated in `handlers/civil_war.py` and `handlers/civil_war_season3.py`.
- `README.md` command list is from season 2 and does not list season 3 commands.

## 12. Definition of done

1. Code change is minimal and matches the task.
2. `py_compile` passes for all touched files.
3. Full test suite passes.
4. New behavior is covered by tests.
5. Schema changes exist in both `create_db.sql` and the `ensure_*` function.
6. Related docs updated if behavior described there changed.
7. Final answer lists changed files and test results.
