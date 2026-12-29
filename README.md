# Manas Link AI — not another chatbot

ChatGPT answers and forgets. Manas Link AI **remembers your saved links inside Telegram, brings them back at the right time, and acts**: `/ask` answers from your own library with citations, `/plan` turns a goal into timed reminders built from your links.

Free + premium Telegram bot, Python **standard library only** (no pip installs).
SQLite users/links/reminders, free limits, Telegram Stars premium (100 Stars/30 days, one-time, no auto-renew), optional AI gateway.

## Commands

| Command | What |
|---|---|
| `/start` `/help` | Welcome / command list |
| `/status` | Plan + usage vs free limits |
| `/pricing` | Free vs premium |
| `/premium` | Upgrade — real Telegram Stars invoice (100 Stars/30 days) |
| `/paysupport <text>` | Payment help / refund request |
| `/save <url> [title] [#tag]` | Save a link with tags (bare URL + #tag also works) |
| `/tag <name>`, `/tags` | Links by tag / all your tags with counts |
| `/summarize <link_id>` | AI summary of a saved link (safe fetch: SSRF guard, timeout, size cap; counts as one AI use) |
| `/random` | Resurface a random saved link |
| `/digest` | Weekly summary: links, reminders, AI use, top tags |
| Onboarding | New users get 3-step button quick-start on `/start` |
| `/links`, `/delete_link <id>` | List / remove saved links |
| `/search <word>` | Search saved links (title + URL) |
| `/today` | Today's saved links + reminders due |
| `/export` | Export all saved links as text |
| Inline menu | `/start` buttons: Save / My links / Reminders / AI / Today / Premium; delivered reminders have Snooze 10m / 1h buttons |
| `/remind <minutes> <text>`, `/reminders` | Reminders; natural forms too: `/remind in 2h <text>`, `/remind tomorrow 9am <text>`, `/remind monday 9am <text>` (IST) |
| `/resurface <link_id> <minutes>` (alias `/bringback`) | Bring a saved link back later — reminder contains its title + URL; saving a link shows the tip, `/links` shows ids |
| `/ask <question>` | **Answer from YOUR saved links** (ranked by title/URL/tags), cites link ids `[#3]`; counts as one AI use |
| `/plan <goal> [in N days]` | **Reminder plan from your saved links** — 3 timed steps (9am IST) with link references |
| `/ai <question>` | AI via optional gateway |
| `/feedback <text>` | Send feedback to the maker (stored + forwarded to admin) |
| `/terms` / `/privacy` | Short honest terms / privacy note |
| `/grant <user_id> [days]` | Admin only: manual premium (testing/support) |
| `/stats` | Admin only: users, links, reminders, AI calls, repeat users |
| `/refund <user_id> [charge_id]` | Admin only: refund a recorded Stars charge |

Free limits (config): 20 links, 5 pending reminders, 5 AI/day.
Premium: unlimited. Placeholder price: **100 Telegram Stars/month**.

## 1. Create the bot (BotFather)

1. In Telegram, open **@BotFather** → `/newbot` → name + username ending in `bot`.
2. BotFather gives a token. **Never paste it in chat or commit it.**
   Put it only in the server `.env` (below), `chmod 600`.
3. Optional: `/setcommands` in BotFather with the table above.

## 2. Run locally (test)

```bash
cd telegram-money-bot
python3 -m unittest discover -s tests -v     # mock tests, no token needed
TELEGRAM_BOT_TOKEN=<from BotFather> BOT_ADMIN_IDS=<your telegram id> \
  python3 -m telegram_money_bot
```

Your numeric Telegram ID: message @userinfobot. Admin ID enables `/grant`.

## 3. Deploy on a small VM

Stdlib-only + SQLite, so it fits easily (tens of MB RAM). Long polling —
no domain, no open ports, no webhook needed.

```bash
# copy code (from your machine)
scp -r telegram-money-bot ubuntu@<vm2-ip>:/tmp/
ssh ubuntu@<vm2-ip>
sudo mkdir -p /opt/telegram-money-bot
sudo cp -r /tmp/telegram-money-bot/* /opt/telegram-money-bot/
sudo cp /opt/telegram-money-bot/.env.example /opt/telegram-money-bot/.env
sudo nano /opt/telegram-money-bot/.env     # set TELEGRAM_BOT_TOKEN, BOT_ADMIN_IDS
sudo chmod 600 /opt/telegram-money-bot/.env
sudo cp /opt/telegram-money-bot/deploy/telegram-money-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now telegram-money-bot
sudo systemctl status telegram-money-bot
journalctl -u telegram-money-bot -f        # logs (token is never logged)
```

Adjust the SSH user/IP to your VM.
it holds users, links and premium flags.

## 4. Optional AI gateway

Set in `.env` (OpenAI-compatible endpoint, e.g. your FreeLLMAPI gateway):

```
AI_GATEWAY_URL=https://llm.example.com/v1
AI_GATEWAY_KEY=<gateway key>
AI_MODEL=auto
```

Leave `AI_GATEWAY_URL` empty and `/ai` replies "not enabled".

## 5. Turning on real premium (Telegram Stars)

Live with `ENABLE_STARS_INVOICE=1`: `/premium` sends a real Stars invoice (`currency: XTR`, empty `provider_token`, one price item). Pre-checkout payload/amount/currency are validated (10s deadline); Premium is granted only on `successful_payment`, idempotent by charge id, +30 days stacking. No auto-renew (no `subscription_period`). `/paysupport` + `/terms` cover support/refunds; admin `/refund <user_id>` calls `refundStarPayment`. See PAYMENTS.md for balance/withdrawal (Fragment/TON) and maths.

## Money path (honest)

Bot alone earns nothing. Sequence: one useful free feature → share where
users already are → first 100 users → premium for the limit people hit.
No spam, no fake users, no bought engagement — Telegram bans bots for that.

## Layout

```
telegram_money_bot/
  bot.py          command logic (pure, testable)
  db.py           SQLite: users, links, reminders, AI usage
  config.py       env config (token only from env)
  ai_gateway.py   optional OpenAI-compatible client
  telegram_api.py minimal Bot API client
  __main__.py     long-polling runner + reminder delivery
tests/test_bot.py mock tests (FakeAI, in-memory DB)
deploy/           systemd unit
```
