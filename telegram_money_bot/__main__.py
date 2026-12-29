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
    offset: int | None = None
    while True:
        try:
            for update in api.get_updates(offset):
                offset = update["update_id"] + 1
                # Stars checkout: approve, then grant on successful_payment.
                if "pre_checkout_query" in update:
                    api.answer_pre_checkout(update["pre_checkout_query"]["id"], ok=True)
                    continue
                msg = update.get("message") or {}
                if "successful_payment" in msg:
                    pay = msg["successful_payment"]
                    reply = bot.on_successful_payment(
                        msg["from"]["id"],
                        charge_id=pay.get("telegram_payment_charge_id", ""),
                        stars=pay.get("total_amount", 0))
                    api.send_message(msg["chat"]["id"], reply.text)
                    continue
                if "text" not in msg:
                    continue
                reply = bot.handle(
                    user_id=msg["from"]["id"],
                    chat_id=msg["chat"]["id"],
                    text=msg["text"],
                    username=msg["from"].get("username", ""),
                )
                api.send_message(msg["chat"]["id"], reply.text)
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
                    api.send_invoice(msg["chat"]["id"], reply.invoice)
            for due in bot.due_reminders():
                api.send_message(due["chat_id"], due["text"])
        except KeyboardInterrupt:
            log.info("Stopped.")
            return
        except Exception as exc:  # keep polling; never print the token
            log.warning("Poll error: %s", type(exc).__name__)
            time.sleep(5)


if __name__ == "__main__":
    main()
