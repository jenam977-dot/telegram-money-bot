"""Long-polling runner. Usage: TELEGRAM_BOT_TOKEN=... python -m telegram_money_bot"""
from __future__ import annotations

import logging
import time

from .ai_gateway import AIGateway
from .bot import Bot
from .config import Config
from .db import DB
from .telegram_api import TelegramAPI

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("telegram-money-bot")


def main() -> None:
    config = Config.from_env()
    if not config.bot_token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in the environment (see README).")
    api = TelegramAPI(config.bot_token)
    bot = Bot(
        db=DB(config.db_path),
        config=config,
        ai=AIGateway(config.ai_gateway_url, config.ai_gateway_key, config.ai_model),
    )
    log.info("Bot started (AI %s, Stars invoice %s)",
             "on" if config.ai_gateway_url else "off",
             "ON" if config.enable_stars_invoice else "stub/off")
    try:
        cmds = [
            ("start", "Welcome"), ("help", "Commands"),
            ("status", "Your plan and usage"),
            ("pricing", "Free vs Premium"),
            ("premium", "Premium: 100 Stars / 30 days"),
            ("save", "Save a link"), ("links", "List saved links"),
            ("delete_link", "Remove a saved link"),
            ("remind", "Set a reminder"),
            ("resurface", "Bring a saved link back later"),
            ("bringback", "Bring a saved link back later"),
            ("reminders", "Pending reminders"),
            ("search", "Search saved links"),
            ("tag", "Links with a tag"), ("tags", "All your tags"),
            ("summarize", "AI summary of a saved link"),
            ("random", "Random saved link"),
            ("digest", "Your week summary"),
            ("today", "Today: links + reminders"),
            ("export", "Export links as text"),
            ("ask", "Answer from YOUR saved links"),
            ("plan", "Reminder plan from your links"),
            ("ai", "Ask AI"), ("feedback", "Send feedback"),
            ("paysupport", "Payment help / refund request"),
            ("terms", "Terms of use"), ("privacy", "Privacy note"),
        ]
        api.set_my_commands([{"command": c, "description": d} for c, d in cmds])
        if config.enable_stars_invoice:
            api.set_my_description(
                "Manas Link AI — not another chatbot. ChatGPT answers and "
                "forgets; this remembers YOUR saved links inside Telegram, "
                "brings them back at the right time, and acts: /ask answers "
                "from your library with citations, /plan turns a goal into "
                "timed reminders, plus tags, AI summaries and search. "
                "Free plan included. Premium: 100 Telegram Stars / 30 days "
                "(one-time, no auto-renew) via /premium. Terms: /terms. "
                "Payment help: /paysupport.")
            api.set_my_short_description(
                "Remembers your links, acts on them. Free; Premium 100 Stars.")
        else:
            api.set_my_description(
                "Manas Link AI — not another chatbot. It remembers YOUR "
                "saved links inside Telegram and acts on them: /ask answers "
                "from your library, /plan creates timed reminders. "
                "Free plan included. Feedback: /feedback.")
            api.set_my_short_description(
                "Remembers your links, acts on them. Free.")
    except Exception as exc:
        log.warning("setMyCommands/description failed: %s", type(exc).__name__)
    offset: int | None = None
    while True:
        try:
            for update in api.get_updates(offset):
                offset = update["update_id"] + 1
                # Stars checkout: validate fast (10s deadline), grant
                # ONLY on successful_payment below.
                if "pre_checkout_query" in update:
                    q = update["pre_checkout_query"]
                    ok, err = bot.validate_pre_checkout(
                        q.get("from", {}).get("id", 0),
                        q.get("invoice_payload", ""),
                        q.get("currency", ""), q.get("total_amount", 0))
                    api.answer_pre_checkout(q["id"], ok=ok, error_message=err)
                    continue
                if "callback_query" in update:
                    cq = update["callback_query"]
                    try:
                        api.answer_callback_query(cq["id"])
                    except Exception:
                        pass
                    reply = bot.handle_callback(
                        user_id=cq["from"]["id"],
                        chat_id=cq["message"]["chat"]["id"],
                        data=cq.get("data", ""),
                        username=cq["from"].get("username", ""))
                    api.send_message(cq["message"]["chat"]["id"], reply.text,
                                     buttons=reply.buttons)
                    if reply.invoice and config.enable_stars_invoice:
                        api.send_invoice(cq["message"]["chat"]["id"], reply.invoice)
                    continue
                msg = update.get("message") or {}
                if "successful_payment" in msg:
                    pay = msg["successful_payment"]
                    reply = bot.on_successful_payment(
                        msg["from"]["id"],
                        charge_id=pay.get("telegram_payment_charge_id", ""),
                        stars=pay.get("total_amount", 0),
                        currency=pay.get("currency", ""),
                        payload=pay.get("invoice_payload", ""),
                        username=msg["from"].get("username", ""))
                    api.send_message(msg["chat"]["id"], reply.text)
                    for fwd_chat, fwd_text in reply.forwards:
                        try:
                            api.send_message(fwd_chat, fwd_text)
                        except Exception as exc:
                            log.warning("Payment notify failed: %s",
                                        type(exc).__name__)
                    continue
                if "text" not in msg:
                    continue
                reply = bot.handle(
                    user_id=msg["from"]["id"],
                    chat_id=msg["chat"]["id"],
                    text=msg["text"],
                    username=msg["from"].get("username", ""),
                )
                # chunk long replies (e.g. /export)
                chunks = [reply.text[i:i+4000]
                          for i in range(0, len(reply.text), 4000)] or [""]
                for i, chunk in enumerate(chunks):
                    api.send_message(msg["chat"]["id"], chunk,
                                     buttons=reply.buttons if i == 0 else None)
                for fwd_chat, fwd_text in reply.forwards:
                    try:
                        api.send_message(fwd_chat, fwd_text)
                    except Exception as exc:
                        log.warning("Feedback forward failed: %s", type(exc).__name__)
                if reply.refund:
                    try:
                        res = api.refund_star_payment(reply.refund["user_id"],
                                                      reply.refund["charge_id"])
                        if res.get("ok"):
                            bot.db.mark_refunded(reply.refund["user_id"],
                                                 reply.refund["charge_id"])
                            api.send_message(msg["chat"]["id"],
                                             "Refund done. Premium removed.")
                        else:
                            api.send_message(msg["chat"]["id"],
                                             "Refund failed at Telegram. Premium unchanged.")
                    except Exception as exc:
                        log.warning("Refund failed: %s", type(exc).__name__)
                        api.send_message(msg["chat"]["id"],
                                         "Refund failed. Premium unchanged.")
                if reply.invoice and config.enable_stars_invoice:
                    res = api.send_invoice(msg["chat"]["id"], reply.invoice)
                    if not res.get("ok"):
                        log.warning("sendInvoice failed: %s",
                                    res.get("description", "unknown"))
                        api.send_message(msg["chat"]["id"],
                                         "Invoice could not be created. "
                                         "Try /premium again or /paysupport.")
            for due in bot.due_reminders():
                api.send_message(due["chat_id"], due["text"],
                                 buttons=due.get("buttons"))
        except KeyboardInterrupt:
            log.info("Stopped.")
            return
        except Exception as exc:  # keep polling; never print the token
            log.warning("Poll error: %s", type(exc).__name__)
            time.sleep(5)


if __name__ == "__main__":
    main()
