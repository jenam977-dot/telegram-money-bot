# Manas Link AI — Telegram link saver, reminders & AI chat

A free Telegram bot that saves your links, reminds you later, and answers
questions with AI — all inside Telegram, no extra app.

**Try the live bot: [@manas_link_ai_bot](https://t.me/manas_link_ai_bot)**

Built with Python **standard library only** (no pip installs) and SQLite.
Long polling, so it runs anywhere — a small VPS is plenty. No domain,
no open ports, no webhook needed.

## Features

| Command | What it does |
|---|---|
| `/start` `/help` | Welcome / command list |
| `/save <url> [title]` | Save a link (sending a bare URL also works) |
| `/links` | List your saved links |
| `/delete_link <id>` | Remove a saved link |
| `/remind <minutes> <text>` | Set a reminder |
| `/resurface <link_id> <minutes>` (alias `/bringback`) | Bring a saved link back later — the reminder contains its title + URL |
| `/search <word>` / `/today` / `/export` | Search links / today's links+reminders / export links as text |
| Inline menu | `/start` buttons (Save, My links, Reminders, AI, Today, Premium); reminder Snooze 10m/1h buttons |
| `/reminders` | List pending reminders |
| `/ai <question>` | Ask AI (optional gateway, see below) |
| `/status` | Your plan and usage vs free limits |
| `/pricing` `/premium` | Free vs premium / buy Premium with Telegram Stars |
| `/paysupport <reason>` | Payment support / refund request |
| `/feedback <text>` | Send feedback to the maker |
| `/stats` | Bot stats (admin only) |
| `/terms` `/privacy` | Terms of use / privacy note |

## Free limits

- 20 saved links
- 5 pending reminders
- 5 AI questions per day

Premium is **live**: **100 Telegram Stars / 30 days**, one-time payment,
**no auto-renew** (paying again extends +30 days). `/premium` sends a real
Stars invoice (`currency: XTR`, empty `provider_token`); Premium is granted
only on `successful_payment`, idempotent by charge id, with pre-checkout
payload/amount/currency validation. `/paysupport` + `/terms` cover
support/refunds. Self-hosters control it with `ENABLE_STARS_INVOICE`
(`1` = real invoices, `0` = no invoice sent). See
[PAYMENTS.md](PAYMENTS.md) for how Stars earnings, balance and
Fragment/TON withdrawal work.

## Self-host your own

### 1. Create your bot with BotFather

1. In Telegram, open **@BotFather** → `/newbot` → pick a name and a
   username ending in `bot`.
2. BotFather gives you a token. **Never paste it in chat, commit it to
   git, or share it.** It goes only in your server's `.env` file.
3. Optional: use `/setcommands` in BotFather to register the commands
   from the table above.

### 2. Configure

```bash
git clone https://github.com/jenam977-dot/telegram-money-bot.git
cd telegram-money-bot
cp .env.example .env
nano .env          # set TELEGRAM_BOT_TOKEN to your BotFather token
chmod 600 .env
```

Your numeric Telegram ID (for the admin-only `/grant` command) can be
found by messaging @userinfobot; put it in `BOT_ADMIN_IDS`.

### 3. Run

```bash
python3 -m unittest discover -s tests -v   # 18 tests, no token needed
python3 -m telegram_money_bot
```

For a server, a systemd unit is included in
`deploy/telegram-money-bot.service` — adjust the paths, copy it to
`/etc/systemd/system/`, then `systemctl enable --now telegram-money-bot`.

### 4. Optional AI gateway

`/ai` talks to any OpenAI-compatible endpoint. Set in `.env`:

```
AI_GATEWAY_URL=https://your-gateway.example/v1
AI_GATEWAY_KEY=<your gateway key>
AI_MODEL=auto
```

Leave `AI_GATEWAY_URL` empty and `/ai` simply replies that AI is not
enabled — link saving and reminders work without it.

## Layout

```
telegram_money_bot/
  bot.py          command logic (pure, testable)
  db.py           SQLite: users, links, reminders, AI usage
  config.py       env config (token only from env)
  ai_gateway.py   optional OpenAI-compatible client
  telegram_api.py minimal Bot API client
  __main__.py     long-polling runner + reminder delivery
tests/test_bot.py mock tests (no token needed)
deploy/           systemd unit
```

Back up `bot.db` regularly — it holds users, links and reminders.
Never commit `.env` or `bot.db` (both are in `.gitignore`).

## License

MIT
