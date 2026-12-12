# au-conf-bot

On `feature/disable-civil-war`, the civil war game is temporarily disabled. `/civil_war` replies `отвалилась пиписька`; other game commands, text triggers and daily stats are disabled. Game code and data are retained for future re-enabling.

Environment variables (from .env file)
```bash
TELEGRAM_BOT_TOKEN=<YOUR TOKEN>
ADMINS_IDS=<ADMIN1_TG_ID>,<ADMIN2_TG_ID>
DB_PATH=users.sqlite
ASSETS_DIR=/data/assets
CIVIL_WAR_COOLDOWN_HOURS=1
STATS_COOLDOWN_HOURS=3
CIVIL_WAR_SUCCESS_CHANCE=0.0666
CIVIL_WAR_RARE_SUCCESS_CHANCE=0.00666
CIVIL_WAR_RARE_LOSS_CHANCE=0.0133
CIVIL_WAR_MAFIA_EVENT_CHANCE=0.0888
CIVIL_WAR_RAT_EVENT_CHANCE=0.015
RARE_CIVIL_WAR_CAPTION_TEMPLATE=съел сладкий пирог, +10 винов
RARE_FAIL_CIVIL_WAR_CAPTION_TEMPLATE=словил редкое поражение: -1 вин
RAT_CIVIL_WAR_CAPTION_TEMPLATE=забрал крысиный банк: +{points} винов
RAT_BANK_PASS_INCREMENT=2
RAT_INVESTOR_DIVIDEND_RATE=0.25
RAT_INVESTOR_DIVIDEND_MIN=1
RAT_INVESTOR_DIVIDEND_MAX=3
RAT_INVESTOR_CAPTION_TEMPLATE={username} инвестировал в крысиный банк. Деньги должны работать, аутяги должны инвестировать. Банк: +{points} винов
RAT_DIVIDEND_CAPTION_TEMPLATE=Деньги должны работать, аутяги должны получать дивиденды: {investors} получили по +{dividend} винов
RAT_STEAL_STATS_CAPTION_TEMPLATE={taker} скрысил банк на +{points} винов. Аутяги нахастлили {hustled}, но крыса все испортила
```

Assets in ASSETS_DIR:
```bash
civilwar.jpg
fail.jpg
rare.jpg
rare_fail.jpg
rat.jpg
rat_investor.jpg
mafia.jpg
rat_choice.jpg
```

Asset formats:
```bash
.jpg
.jpeg
.png
.webp
.gif
```

The bot resolves assets by basename. For example, `rare.gif` can be used instead of `rare.jpg`.

Daily stats schedule:
```bash
06:00 UTC
11:00 Asia/Yekaterinburg
```

How to run:
```bash
python3 -m pip install -r requirements.txt
python3 main.py
```

Available commands:
```
/start - start bot
/info - show your profile
/edit_info - edit your profile
/civil_war - temporarily disabled game stub
/new_database - create new database (if you are admin)
/add_user - add user (admin only)
/get_users - list users (admin only)
/remove_user - remove user (admin only)
```
