from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlparse

from .config import Config
from .db import DB

URL_RE = re.compile(r"^https?://[^\s]+$", re.I)

HELP = """Commands:
 /start - welcome
 /help - this list
 /status - your plan and usage
 /pricing - free vs premium
 /premium - upgrade (Telegram Stars)
 /save <url> [title] - save a link
 /links - list saved links
 /delete_link <id> - remove a saved link
 /remind <minutes> <text> - set a reminder
 /reminders - pending reminders
 /ai <question> - ask AI
 /feedback <text> - send feedback to the maker
 /terms - terms of use
 /privacy - privacy note"""


TERMS = """Terms (short, honest):
- Free plan: save links, set reminders, ask AI within free limits.
- Premium is planned, not charging yet. No payment is taken today.
- Use the bot for your own links/reminders. Do not spam or abuse it.
- The bot is provided as-is by an independent maker; it may change or stop.
- Questions or problems: /feedback <text>"""

PRIVACY = """Privacy (short, honest):
- Stored on the maker's own Oracle VM: your Telegram user id/username,
  saved links, reminders, AI usage count and feedback you send.
- AI questions are sent to the maker's AI gateway to get an answer.
- Nothing is sold. No ads tracking in this bot.
- Delete saved links anytime: /delete_link <id> (see /links).
- For anything else, contact the maker: /feedback <text>"""


@dataclass
class Reply:
    text: str
    invoice: dict | None = None  # Telegram Stars invoice payload (stub by default)
    forwards: list = field(default_factory=list)  # [(chat_id, text)] e.g. feedback to admin
    refund: dict | None = None  # {user_id, charge_id} admin Stars refund to execute


@dataclass
class Bot:
    db: DB
    config: Config = field(default_factory=Config)
    ai: object | None = None  # object with .enabled and .ask(prompt)

    # ------------------------------------------------------------------
    def _day(self, now: int) -> str:
        return datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%d")

    def handle(self, user_id: int, chat_id: int, text: str,
               username: str = "", now: int | None = None) -> Reply:
        now = int(time.time()) if now is None else now
        self.db.upsert_user(user_id, username, touch=True, now=now)
        text = (text or "").strip()
        if not text:
            return Reply(HELP)
        # Bare URL = quick-save.
        if URL_RE.match(text):
            return self._save(user_id, f"/save {text}", now)
        parts = text.split(maxsplit=1)
        cmd = parts[0].lower().split("@")[0]
        arg = parts[1].strip() if len(parts) > 1 else ""

        handlers = {
            "/start": lambda: Reply(
                "Welcome! Save links, set reminders, ask AI.\n"
                "Free plan included. /help for commands, /pricing for premium."),
            "/help": lambda: Reply(HELP),
            "/status": lambda: self._status(user_id, now),
            "/pricing": lambda: self._pricing(),
            "/premium": lambda: self._premium(user_id, now),
            "/buy": lambda: self._premium(user_id, now),
            "/save": lambda: self._save(user_id, text, now),
            "/links": lambda: self._links(user_id),
            "/delete_link": lambda: self._delete_link(user_id, arg),
            "/remind": lambda: self._remind(user_id, chat_id, arg, now),
            "/reminders": lambda: self._reminders(user_id, now),
            "/ai": lambda: self._ai(user_id, arg, now),
            "/grant": lambda: self._grant(user_id, arg),
            "/feedback": lambda: self._feedback(user_id, username, arg, now),
            "/stats": lambda: self._stats(user_id),
            "/terms": lambda: Reply(TERMS),
            "/privacy": lambda: Reply(PRIVACY),
            "/refund": lambda: self._refund(user_id, arg),
        }
        fn = handlers.get(cmd)
        if fn is None:
            return Reply("Unknown command. /help")
        return fn()

    # ------------------------------------------------------------------
    def _pricing(self) -> Reply:
        c = self.config
        return Reply(
            "Free: "
            f"{c.free_link_limit} links, {c.free_reminder_limit} reminders, "
            f"{c.free_ai_per_day} AI questions/day.\n"
            f"Premium (planned): unlimited, {c.premium_stars} Telegram Stars/month.\n"
            + ("Tap /premium to upgrade." if c.enable_stars_invoice
               else "Premium is not charging yet - everything above is free today."))

    def _status(self, user_id: int, now: int) -> Reply:
        c = self.config
        premium = self.db.is_premium(user_id, now)
        plan = "Premium" if premium else "Free"
        until = self.db.premium_until(user_id) if premium else None
        expiry = ("\nPremium until: " + datetime.fromtimestamp(
            until, tz=timezone.utc).strftime("%Y-%m-%d") + " UTC") if until else ""
        return Reply(
            f"Plan: {plan}{expiry}\n"
            f"Links: {self.db.count_links(user_id)}"
            + ("" if premium else f"/{c.free_link_limit}") + "\n"
            f"Pending reminders: {self.db.count_pending_reminders(user_id)}"
            + ("" if premium else f"/{c.free_reminder_limit}") + "\n"
            f"AI today: {self.db.ai_count_today(user_id, self._day(now))}"
            + ("" if premium else f"/{c.free_ai_per_day}"))

    def _premium(self, user_id: int, now: int | None = None) -> Reply:
        if self.db.is_premium(user_id, now):
            return Reply("You already have Premium. Thank you!")
        c = self.config
        # Telegram Stars invoice payload. Sending is gated in __main__ by
        # ENABLE_STARS_INVOICE=1; by default this is a stub, no real payment.
        invoice = {
            "title": c.premium_label,
            "description": "Unlimited links, reminders and AI for 1 month.",
            "payload": f"premium:{user_id}",
            "currency": "XTR",  # Telegram Stars
            "prices": [{"label": c.premium_label, "amount": c.premium_stars}],
        }
        note = ("Invoice ready." if c.enable_stars_invoice
                else "Premium is planned, not charging yet - no charge made.")
        return Reply(f"Premium: {c.premium_stars} Stars/month. {note}",
                     invoice=invoice)

    def _grant(self, user_id: int, arg: str) -> Reply:
        """Admin-only manual premium grant (testing/support, not payment)."""
        if user_id not in self.config.admin_ids:
            return Reply("Admin only.")
        try:
            target = int(arg.split()[0])
        except (ValueError, IndexError):
            return Reply("Usage: /grant <user_id>")
        bits = arg.split()
        days = None
        if len(bits) > 1:
            try:
                days = int(bits[1])
            except ValueError:
                return Reply("Usage: /grant <user_id> [days]")
        self.db.set_premium(target, True, days=days)
        return Reply(f"Premium granted to {target}" + (f" for {days} days." if days else "."))

    def _feedback(self, user_id: int, username: str, arg: str, now: int) -> Reply:
        if not arg:
            return Reply("Usage: /feedback <your message>")
        fid = self.db.add_feedback(user_id, username, arg[:2000], now=now)
        who = f"@{username}" if username else f"user {user_id}"
        forwards = [(admin, f"Feedback #{fid} from {who}:\n{arg[:2000]}")
                    for admin in sorted(self.config.admin_ids) if admin != user_id]
        return Reply("Thanks! Feedback saved" +
                     (" and sent to the maker." if forwards else "."),
                     forwards=forwards)

    def _stats(self, user_id: int) -> Reply:
        if user_id not in self.config.admin_ids:
            return Reply("Admin only.")
        st = self.db.stats()
        return Reply(
            "Bot stats:\n"
            f"Users: {st['users']} (repeat: {st['repeat_users']}, "
            f"premium: {st['premium_users']})\n"
            f"Links saved: {st['links']}\n"
            f"Reminders: {st['reminders_pending']} pending / {st['reminders_total']} total\n"
            f"AI calls: {st['ai_calls']}\n"
            f"Feedback: {st['feedback']}\n"
            f"Payments: {st['payments']}")

    def _refund(self, user_id: int, arg: str) -> Reply:
        """Admin-only Stars refund path. Executed in __main__ via
        refundStarPayment; only works for a real recorded Stars charge."""
        if user_id not in self.config.admin_ids:
            return Reply("Admin only.")
        bits = arg.split()
        try:
            target = int(bits[0])
        except (ValueError, IndexError):
            return Reply("Usage: /refund <user_id> [telegram_payment_charge_id]")
        charge_id = bits[1] if len(bits) > 1 else self.db.latest_charge_id(target)
        if not charge_id:
            return Reply("No recorded Stars charge for that user - nothing to refund. "
                         "Premium is not charging yet.")
        return Reply(f"Refunding Stars charge for user {target}...",
                     refund={"user_id": target, "charge_id": charge_id})

    def on_successful_payment(self, user_id: int, charge_id: str = "",
                              stars: int = 0, now: int | None = None) -> Reply:
        until = self.db.record_payment(user_id, charge_id, stars, days=30, now=now)
        date = datetime.fromtimestamp(until, tz=timezone.utc).strftime("%Y-%m-%d")
        return Reply(f"Premium activated until {date} UTC. Thank you!")

    # --- links ---------------------------------------------------------
    def _save(self, user_id: int, text: str, now: int | None = None) -> Reply:
        rest = text.split(maxsplit=1)[1] if " " in text else ""
        bits = rest.split(maxsplit=1)
        url = bits[0] if bits else ""
        title = bits[1] if len(bits) > 1 else ""
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return Reply("Usage: /save https://example.com [title]")
        if (not self.db.is_premium(user_id, now)
                and self.db.count_links(user_id) >= self.config.free_link_limit):
            return Reply("Free link limit reached. /premium for unlimited.")
        link_id = self.db.add_link(user_id, url, title)
        return Reply(f"Saved #{link_id}: {url}")

    def _links(self, user_id: int) -> Reply:
        rows = self.db.list_links(user_id)
        if not rows:
            return Reply("No saved links. /save <url>")
        lines = [f"#{r['id']} {r['title'] + ' - ' if r['title'] else ''}{r['url']}"
                 for r in rows]
        return Reply("\n".join(lines))

    def _delete_link(self, user_id: int, arg: str) -> Reply:
        try:
            link_id = int(arg.split()[0])
        except (ValueError, IndexError):
            return Reply("Usage: /delete_link <id>")
        return Reply("Deleted." if self.db.delete_link(user_id, link_id)
                     else "Not found.")

    # --- reminders -------------------------------------------------------
    def _remind(self, user_id: int, chat_id: int, arg: str, now: int) -> Reply:
        bits = arg.split(maxsplit=1)
        if len(bits) < 2:
            return Reply("Usage: /remind <minutes> <text>")
        try:
            minutes = int(bits[0])
        except ValueError:
            return Reply("Minutes must be a number. /remind 30 Call home")
        if not 1 <= minutes <= 10080:
            return Reply("Minutes must be 1-10080 (7 days).")
        if (not self.db.is_premium(user_id, now)
                and self.db.count_pending_reminders(user_id)
                >= self.config.free_reminder_limit):
            return Reply("Free reminder limit reached. /premium for unlimited.")
        rid = self.db.add_reminder(user_id, chat_id, bits[1], now + minutes * 60)
        return Reply(f"Reminder #{rid} in {minutes} min: {bits[1]}")

    def _reminders(self, user_id: int, now: int) -> Reply:
        rows = self.db.list_reminders(user_id)
        if not rows:
            return Reply("No pending reminders.")
        return Reply("\n".join(
            f"#{r['id']} in {max(0, (r['due_at'] - now) // 60)} min: {r['text']}"
            for r in rows))

    def due_reminders(self, now: int | None = None) -> list[dict]:
        """Return due reminders and mark them sent (caller delivers them)."""
        now = int(time.time()) if now is None else now
        out = []
        for r in self.db.due_reminders(now):
            self.db.mark_reminder_sent(r["id"])
            out.append({"chat_id": r["chat_id"], "text": f"Reminder: {r['text']}"})
        return out

    # --- AI --------------------------------------------------------------
    def _ai(self, user_id: int, prompt: str, now: int) -> Reply:
        if not prompt:
            return Reply("Usage: /ai <question>")
        if self.ai is None or not getattr(self.ai, "enabled", False):
            return Reply("AI is not enabled on this bot yet.")
        day = self._day(now)
        if (not self.db.is_premium(user_id, now)
                and self.db.ai_count_today(user_id, day)
                >= self.config.free_ai_per_day):
            return Reply("Free AI limit reached for today. /premium for unlimited.")
        try:
            answer = self.ai.ask(prompt)
        except Exception as exc:  # gateway down etc. - never leak internals
            return Reply(f"AI unavailable right now ({type(exc).__name__}). Try later.")
        self.db.bump_ai(user_id, day)
        return Reply(answer[:4000])
