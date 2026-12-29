from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from .config import Config
from .db import DB

URL_RE = re.compile(r"^https?://[^\s]+$", re.I)
TAG_RE = re.compile(r"#([A-Za-z0-9_][A-Za-z0-9_-]{0,29})")
IST = timezone(timedelta(hours=5, minutes=30))

HELP = """Not another chatbot. ChatGPT answers and forgets; Manas Link AI
remembers YOUR saved links inside Telegram, brings them back at the
right time, and acts — reminders, plans, answers from your own library.

Commands:
 /start - welcome
 /ask <question> - answer from YOUR saved links (cites link ids)
 /plan <goal> - reminder plan built from your saved links
 /help - this list
 /status - your plan and usage
 /pricing - free vs premium
 /premium - upgrade (Telegram Stars)
 /save <url> [title] [#tag] - save a link with tags
 /links - list saved links
 /tag <name> - links with a tag; /tags - all your tags
 /summarize <link_id> - AI summary of a saved link
 /random - resurface a random saved link
 /digest - your week in links/reminders/AI
 /search <word> - search saved links
 /today - today's links + reminders
 /export - export all links as text
 /delete_link <id> - remove a saved link
 /remind <minutes> <text> - reminder (also: /remind tomorrow 9am <text>, /remind in 2h <text>)
 /resurface <link_id> <minutes> - bring a saved link back later (alias /bringback)
 /reminders - pending reminders
 /ai <question> - ask AI
 /feedback <text> - send feedback to the maker
 /paysupport <text> - payment help / refund request
 /terms - terms of use
 /privacy - privacy note"""


def terms_text(stars: int, days: int, live: bool) -> str:
    price = (f"Premium is LIVE: {stars} Telegram Stars for {days} days "
             "(one-time payment, NO auto-renew). Paying again extends "
             "your Premium by another "
             f"{days} days." if live else
             "Premium is not charging yet. No payment is taken today.")
    return f"""Terms (short, honest):
- Free plan: save links, set reminders, /ask from your library and ask AI within free limits.
- {price}
- Premium = unlimited links/reminders and higher AI use for the paid period.
- By paying you confirm you have read and agree to these terms (/terms).
- Refunds: message /paysupport <reason> within 7 days of payment if
  Premium did not activate or the bot was unusable; approved refunds are
  returned in Telegram Stars and Premium is removed. Telegram support
  cannot help with purchases in this bot - use /paysupport here.
- Use the bot for your own links/reminders. Do not spam or abuse it.
- The bot is provided as-is by an independent maker; it may change or stop.
- Questions or problems: /feedback <text> or /paysupport <text>"""


PRIVACY = """Privacy (short, honest):
- Stored on the maker's own server (Oracle VM): your Telegram user
  id/username, saved links, reminders, AI usage count, feedback you send,
  and payment records (Telegram charge id, Stars amount, Premium expiry)
  needed to activate Premium and process refunds. No card details ever
  reach this bot - payment is inside Telegram (Telegram Stars).
- AI questions are sent to the maker's AI gateway to get an answer.
  /ask and /plan also send your saved link titles/URLs/tags as context.
  /summarize fetches the saved page's public text and sends it to the
  same gateway for a summary.
- Nothing is sold. No ads tracking in this bot.
- Delete saved links anytime: /delete_link <id> (see /links).
- For anything else, contact the maker: /feedback <text>"""


MENU_BUTTONS = [
    [{"text": "🔗 Save link", "callback_data": "menu:save"},
     {"text": "📚 My links", "callback_data": "menu:links"}],
    [{"text": "⏰ Reminders", "callback_data": "menu:reminders"},
     {"text": "🧠 Ask my links", "callback_data": "menu:ask"}],
    [{"text": "🎯 Make a plan", "callback_data": "menu:plan"},
     {"text": "🤖 Ask AI", "callback_data": "menu:ai"}],
    [{"text": "📅 Today", "callback_data": "menu:today"},
     {"text": "⭐ Premium", "callback_data": "menu:premium"}],
    [{"text": "🎲 Random link", "callback_data": "menu:random"},
     {"text": "🗞 Digest", "callback_data": "menu:digest"}],
]

ONBOARD_BUTTONS = [
    [{"text": "1️⃣ Save a link", "callback_data": "onboard:1"}],
    [{"text": "2️⃣ Bring it back later", "callback_data": "onboard:2"}],
    [{"text": "3️⃣ Ask AI / Premium", "callback_data": "onboard:3"}],
    [{"text": "✅ Done, show menu", "callback_data": "onboard:done"}],
]


@dataclass
class Reply:
    text: str
    buttons: list | None = None  # inline keyboard rows
    invoice: dict | None = None  # Telegram Stars invoice payload (stub by default)
    forwards: list = field(default_factory=list)  # [(chat_id, text)] e.g. feedback to admin
    refund: dict | None = None  # {user_id, charge_id} admin Stars refund to execute


@dataclass
class Bot:
    db: DB
    config: Config = field(default_factory=Config)
    ai: object | None = None  # object with .enabled and .ask(prompt)
    fetcher: object | None = None  # callable url -> (title, text); default safe fetch

    # ------------------------------------------------------------------
    def _day(self, now: int) -> str:
        return datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%d")

    def handle(self, user_id: int, chat_id: int, text: str,
               username: str = "", now: int | None = None) -> Reply:
        now = int(time.time()) if now is None else now
        existing = self.db.get_user(user_id)
        is_new = existing is None or not existing["interactions"]
        self.db.upsert_user(user_id, username, touch=True, now=now)
        text = (text or "").strip()
        if not text:
            return Reply(HELP)
        # Bare URL (optionally with #tags / title) = quick-save.
        if URL_RE.match(text.split(maxsplit=1)[0]):
            return self._save(user_id, f"/save {text}", now)
        parts = text.split(maxsplit=1)
        cmd = parts[0].lower().split("@")[0]
        arg = parts[1].strip() if len(parts) > 1 else ""

        handlers = {
            "/start": lambda: self._start(user_id, is_new),
            "/help": lambda: Reply(HELP, buttons=MENU_BUTTONS),
            "/search": lambda: self._search(user_id, arg),
            "/tag": lambda: self._tag(user_id, arg),
            "/tags": lambda: self._tags(user_id),
            "/summarize": lambda: self._summarize(user_id, arg, now),
            "/summary": lambda: self._summarize(user_id, arg, now),
            "/random": lambda: self._random(user_id),
            "/digest": lambda: self._digest(user_id, now),
            "/today": lambda: self._today(user_id, now),
            "/export": lambda: self._export(user_id),
            "/status": lambda: self._status(user_id, now),
            "/pricing": lambda: self._pricing(),
            "/premium": lambda: self._premium(user_id, now),
            "/buy": lambda: self._premium(user_id, now),
            "/save": lambda: self._save(user_id, text, now),
            "/links": lambda: self._links(user_id),
            "/delete_link": lambda: self._delete_link(user_id, arg),
            "/remind": lambda: self._remind(user_id, chat_id, arg, now),
            "/resurface": lambda: self._resurface(user_id, chat_id, arg, now),
            "/bringback": lambda: self._resurface(user_id, chat_id, arg, now),
            "/reminders": lambda: self._reminders(user_id, now),
            "/ai": lambda: self._ai(user_id, arg, now),
            "/ask": lambda: self._ask(user_id, arg, now),
            "/plan": lambda: self._plan(user_id, chat_id, arg, now),
            "/grant": lambda: self._grant(user_id, arg),
            "/feedback": lambda: self._feedback(user_id, username, arg, now),
            "/stats": lambda: self._stats(user_id),
            "/terms": lambda: Reply(terms_text(
                self.config.premium_stars, self.config.premium_days,
                self.config.enable_stars_invoice)),
            "/paysupport": lambda: self._paysupport(user_id, username, arg, now),
            "/support": lambda: self._paysupport(user_id, username, arg, now),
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
            "Not another chatbot: this remembers your links and acts on "
            "them — /ask answers from your library, /plan turns a goal "
            "into timed reminders.\n"
            "Free: "
            f"{c.free_link_limit} links, {c.free_reminder_limit} reminders, "
            f"{c.free_ai_per_day} AI questions/day.\n"
            f"Premium: unlimited links/reminders + higher AI, "
            f"{c.premium_stars} Telegram Stars / {c.premium_days} days "
            "(one-time, no auto-renew).\n"
            + ("Tap /premium to pay with Telegram Stars. /terms before paying."
               if c.enable_stars_invoice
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

    def premium_payload(self, user_id: int) -> str:
        c = self.config
        return f"premium{c.premium_days}:v1:{user_id}:{c.premium_stars}"

    def _premium(self, user_id: int, now: int | None = None) -> Reply:
        c = self.config
        already = self.db.is_premium(user_id, now)
        # Telegram Stars invoice (digital goods): currency XTR, empty
        # provider_token, exactly one LabeledPrice. Sending is gated in
        # __main__ by ENABLE_STARS_INVOICE=1.
        invoice = {
            "title": c.premium_label,
            "description": (f"Unlimited links, reminders and higher AI for "
                            f"{c.premium_days} days. One-time, no auto-renew. "
                            "Terms: /terms  Payment help: /paysupport"),
            "payload": self.premium_payload(user_id),
            "provider_token": "",  # empty for Telegram Stars (official API)
            "currency": "XTR",  # Telegram Stars
            "prices": [{"label": c.premium_label, "amount": c.premium_stars}],
            "start_parameter": "premium30",
        }
        if not c.enable_stars_invoice:
            prefix = "You already have Premium. " if already else ""
            return Reply(f"{prefix}Premium: {c.premium_stars} Stars / {c.premium_days} days. "
                         "Premium is not charging yet - no charge made.",
                         invoice=invoice)
        note = ("You already have Premium - paying again extends it by "
                f"{c.premium_days} days." if already else
                "Tap Pay on the invoice below to pay with Telegram Stars.")
        return Reply(f"Premium: {c.premium_stars} Telegram Stars / "
                     f"{c.premium_days} days (one-time, no auto-renew). {note}",
                     invoice=invoice)

    def validate_pre_checkout(self, user_id: int, payload: str,
                              currency: str, total_amount: int) -> tuple[bool, str]:
        """Fast local validation only (must answer within 10 seconds)."""
        c = self.config
        if not c.enable_stars_invoice:
            return False, "Premium payments are not open yet. No charge made."
        if currency != "XTR":
            return False, "This invoice must be paid in Telegram Stars (XTR)."
        if total_amount != c.premium_stars:
            return False, "Invoice amount does not match the Premium price. Send /premium for a fresh invoice."
        if payload != self.premium_payload(user_id):
            return False, "This invoice is not valid for your account. Send /premium in this bot for your own invoice."
        return True, ""

    def _paysupport(self, user_id: int, username: str, arg: str, now: int) -> Reply:
        if not arg:
            return Reply("Payment help: /paysupport <what happened>. "
                         "For a refund request include the date and Stars amount. "
                         "Telegram support cannot help with purchases in this bot.")
        fid = self.db.add_feedback(user_id, username, f"[paysupport] {arg[:1900]}", now=now)
        who = f"@{username}" if username else f"user {user_id}"
        forwards = [(admin, f"Payment support #{fid} from {who}:\n{arg[:1900]}")
                    for admin in sorted(self.config.admin_ids) if admin != user_id]
        return Reply("Thanks! Payment support request saved" +
                     (" and sent to the maker." if forwards else "."),
                     forwards=forwards)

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
            f"Payments: {st['payments']} ({st['stars_total']} Stars received, "
            f"{st['payments_refunded']} refunded)")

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
            return Reply("No recorded Stars charge for that user - nothing to refund.")
        return Reply(f"Refunding Stars charge for user {target}...",
                     refund={"user_id": target, "charge_id": charge_id})

    def on_successful_payment(self, user_id: int, charge_id: str = "",
                              stars: int = 0, now: int | None = None,
                              currency: str = "XTR", payload: str = "",
                              username: str = "") -> Reply:
        # Grant ONLY on successful_payment, after validating it matches
        # our invoice. Duplicate charge ids never extend twice.
        ok, err = self.validate_pre_checkout(user_id, payload, currency, stars) \
            if payload else (currency == "XTR" and stars == self.config.premium_stars,
                             "Payment did not match the Premium invoice.")
        if not ok:
            return Reply(f"Payment received but not matched: {err} "
                         "Send /paysupport with the date/amount and the maker will fix or refund it.")
        until, created = self.db.record_payment(
            user_id, charge_id, stars, days=self.config.premium_days, now=now)
        date = datetime.fromtimestamp(until, tz=timezone.utc).strftime("%Y-%m-%d")
        if not created:
            return Reply(f"Payment already recorded. Premium until {date} UTC.")
        who = f"@{username}" if username else f"user {user_id}"
        forwards = [(admin, f"New Premium payment: {stars} Stars from {who}. "
                            f"Premium until {date} UTC.")
                    for admin in sorted(self.config.admin_ids) if admin != user_id]
        return Reply(f"Premium activated until {date} UTC. Thank you!",
                     forwards=forwards)

    # --- callbacks / new features ---------------------------------------
    def handle_callback(self, user_id: int, chat_id: int, data: str,
                        username: str = "", now: int | None = None) -> Reply:
        now = int(time.time()) if now is None else now
        self.db.upsert_user(user_id, username, touch=True, now=now)
        if data.startswith("snooze:"):
            return self._snooze(user_id, chat_id, data, now)
        if data.startswith("onboard:"):
            return self._onboard(user_id, data)
        actions = {
            "menu:save": lambda: Reply(
                "Send me a link (just paste the URL) or:\n"
                "/save https://example.com [title]\n"
                "Then /resurface <id> 1440 brings it back tomorrow.",
                buttons=MENU_BUTTONS),
            "menu:links": lambda: self._links(user_id),
            "menu:reminders": lambda: self._reminders(user_id, now),
            "menu:ai": lambda: Reply("Ask me anything:\n/ai <your question>",
                                     buttons=MENU_BUTTONS),
            "menu:ask": lambda: Reply(
                "🧠 Ask YOUR saved links (not the open internet):\n"
                "/ask what did I save about pricing?\n"
                "I answer from your library and cite link ids like [#3].",
                buttons=MENU_BUTTONS),
            "menu:plan": lambda: Reply(
                "🎯 Turn a goal into action:\n"
                "/plan learn Python in 7 days\n"
                "I build timed reminders from your saved links.",
                buttons=MENU_BUTTONS),
            "menu:today": lambda: self._today(user_id, now),
            "menu:premium": lambda: self._premium(user_id, now),
            "menu:random": lambda: self._random(user_id),
            "menu:digest": lambda: self._digest(user_id, now),
        }
        fn = actions.get(data)
        return fn() if fn else Reply("Unknown button. /help", buttons=MENU_BUTTONS)

    def _snooze(self, user_id: int, chat_id: int, data: str, now: int) -> Reply:
        try:
            _, rid_s, mins_s = data.split(":")
            rid, minutes = int(rid_s), int(mins_s)
        except ValueError:
            return Reply("Snooze failed. /reminders")
        if minutes not in (10, 60):
            return Reply("Snooze failed. /reminders")
        row = self.db.get_reminder(user_id, rid)
        if row is None:
            return Reply("That reminder is gone. /reminders")
        if (not self.db.is_premium(user_id, now)
                and self.db.count_pending_reminders(user_id)
                >= self.config.free_reminder_limit):
            return Reply("Free reminder limit reached. /premium for unlimited.")
        new_id = self.db.add_reminder(user_id, chat_id, row["text"],
                                      now + minutes * 60, now=now)
        return Reply(f"Snoozed ⏰ Reminder #{new_id} in {minutes} min: {row['text']}")

    def _search(self, user_id: int, arg: str) -> Reply:
        if not arg:
            return Reply("Usage: /search <word>  (searches titles + URLs)")
        rows = self.db.search_links(user_id, arg)
        if not rows:
            return Reply(f"No saved links match '{arg}'. /links")
        return Reply("\n".join(self._fmt_link(r) for r in rows))

    def _today(self, user_id: int, now: int) -> Reply:
        day_start = now - (now % 86400)  # UTC day
        links = [r for r in self.db.list_links(user_id, limit=500)
                 if r["created_at"] >= day_start]
        rems = [r for r in self.db.list_reminders(user_id)
                if r["due_at"] < day_start + 86400]
        lines = [f"📅 Today (UTC): {len(links)} link(s) saved, "
                 f"{len(rems)} reminder(s) due."]
        lines += [f"🔗 #{r['id']} {r['title'] + ' - ' if r['title'] else ''}{r['url']}"
                  for r in links[:10]]
        lines += [f"⏰ in {max(0, (r['due_at'] - now) // 60)} min: {r['text']}"
                  for r in rems[:10]]
        if not links and not rems:
            lines.append("Nothing yet. Send a link to save it, or /remind 30 <text>.")
        return Reply("\n".join(lines), buttons=MENU_BUTTONS)

    def _export(self, user_id: int) -> Reply:
        rows = list(reversed(self.db.list_links(user_id, limit=500)))
        if not rows:
            return Reply("No saved links to export. /save <url>")
        lines = [f"My saved links ({len(rows)}):"]
        lines += [f"{r['title'] + ' - ' if r['title'] else ''}{r['url']}"
                  for r in rows]
        return Reply("\n".join(lines))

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
        tags = []
        for t in TAG_RE.findall(title):
            t = t.lower()
            if t not in tags:
                tags.append(t)
        title = TAG_RE.sub("", title).strip()
        title = re.sub(r"\s+", " ", title)
        link_id = self.db.add_link(user_id, url, title, now=now,
                                   tags=",".join(tags))
        tag_note = (" Tags: " + " ".join("#" + t for t in tags)) if tags else ""
        return Reply(
            f"Saved #{link_id}: {url}{tag_note}\n"
            f"Tip: /resurface {link_id} 1440 brings it back in a day, "
            f"/summarize {link_id} for an AI summary.")

    @staticmethod
    def _fmt_link(r) -> str:
        tags = ""
        try:
            if r["tags"]:
                tags = " " + " ".join("#" + t for t in r["tags"].split(",") if t)
        except (KeyError, IndexError):
            pass
        return (f"#{r['id']} {r['title'] + ' - ' if r['title'] else ''}"
                f"{r['url']}{tags}")

    def _links(self, user_id: int) -> Reply:
        rows = self.db.list_links(user_id)
        if not rows:
            return Reply("No saved links. /save <url>")
        return Reply("\n".join(self._fmt_link(r) for r in rows))

    def _delete_link(self, user_id: int, arg: str) -> Reply:
        try:
            link_id = int(arg.split()[0])
        except (ValueError, IndexError):
            return Reply("Usage: /delete_link <id>")
        return Reply("Deleted." if self.db.delete_link(user_id, link_id)
                     else "Not found.")

    # --- reminders -------------------------------------------------------
    @staticmethod
    def parse_when(arg: str, now: int) -> tuple[int, str] | None:
        """Parse natural reminder time -> (due_epoch, text) or None.

        Forms: "<minutes> <text>", "in 2h/30m/1d/2 hours <text>",
        "tomorrow 9am <text>", "today 6:30pm <text>",
        "monday 9am <text>" (next such weekday). Clock times are IST."""
        arg = arg.strip()
        m = re.match(r"^(\d+)\s+(.+)$", arg, re.S)
        if m:  # legacy minutes form
            minutes = int(m.group(1))
            if 1 <= minutes <= 10080:
                return now + minutes * 60, m.group(2).strip()
            return None
        m = re.match(r"^in\s+(\d+)\s*(m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)\s+(.+)$",
                     arg, re.I | re.S)
        if m:
            n, unit = int(m.group(1)), m.group(2).lower()
            mult = 60 if unit.startswith("m") else 3600 if unit.startswith("h") else 86400
            delta = n * mult
            if 60 <= delta <= 10080 * 60:
                return now + delta, m.group(3).strip()
            return None
        m = re.match(
            r"^(today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
            r"\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s+(.+)$", arg, re.I | re.S)
        if m:
            day_word = m.group(1).lower()
            hour = int(m.group(2)); minute = int(m.group(3) or 0)
            ampm = (m.group(4) or "").lower()
            if ampm == "pm" and hour < 12:
                hour += 12
            elif ampm == "am" and hour == 12:
                hour = 0
            if hour > 23 or minute > 59:
                return None
            local = datetime.fromtimestamp(now, tz=IST)
            target = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if day_word == "tomorrow":
                target += timedelta(days=1)
            elif day_word != "today":
                weekdays = ["monday", "tuesday", "wednesday", "thursday",
                            "friday", "saturday", "sunday"]
                ahead = (weekdays.index(day_word) - local.weekday()) % 7
                if ahead == 0:
                    ahead = 7
                target += timedelta(days=ahead)
            due = int(target.timestamp())
            if due <= now or due - now > 10080 * 60:
                return None
            return due, m.group(5).strip()
        return None

    def _remind(self, user_id: int, chat_id: int, arg: str, now: int) -> Reply:
        parsed = self.parse_when(arg, now)
        if parsed is None:
            return Reply(
                "Usage: /remind <minutes> <text>\n"
                "or /remind in 2h <text>\n"
                "or /remind tomorrow 9am <text>  (IST)")
        due, text = parsed
        if (not self.db.is_premium(user_id, now)
                and self.db.count_pending_reminders(user_id)
                >= self.config.free_reminder_limit):
            return Reply("Free reminder limit reached. /premium for unlimited.")
        rid = self.db.add_reminder(user_id, chat_id, text, due, now=now)
        when_ist = datetime.fromtimestamp(due, tz=IST).strftime("%d %b %I:%M %p IST")
        mins = max(1, (due - now) // 60)
        return Reply(f"Reminder #{rid} in {mins} min ({when_ist}): {text}")

    def _resurface(self, user_id: int, chat_id: int, arg: str, now: int) -> Reply:
        """Schedule a reminder that brings a saved link back (title + URL)."""
        bits = arg.split()
        if len(bits) < 2:
            return Reply("Usage: /resurface <link_id> <minutes> "
                         "(see /links for ids; e.g. /resurface 3 1440)")
        try:
            link_id, minutes = int(bits[0]), int(bits[1])
        except ValueError:
            return Reply("Link id and minutes must be numbers. /resurface 3 1440")
        if not 1 <= minutes <= 10080:
            return Reply("Minutes must be 1-10080 (7 days).")
        link = self.db.get_link(user_id, link_id)
        if link is None:
            return Reply(f"Link #{link_id} not found. See /links.")
        if (not self.db.is_premium(user_id, now)
                and self.db.count_pending_reminders(user_id)
                >= self.config.free_reminder_limit):
            return Reply("Free reminder limit reached. /premium for unlimited.")
        label = f"{link['title']} - " if link["title"] else ""
        text = f"Resurfacing link #{link_id}: {label}{link['url']}"
        rid = self.db.add_reminder(user_id, chat_id, text, now + minutes * 60, now=now)
        return Reply(f"Reminder #{rid} in {minutes} min will bring back "
                     f"link #{link_id}: {label}{link['url']}")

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
            out.append({"chat_id": r["chat_id"], "id": r["id"],
                        "text": f"Reminder: {r['text']}",
                        "buttons": [[
                            {"text": "⏰ Snooze 10m",
                             "callback_data": f"snooze:{r['id']}:10"},
                            {"text": "⏰ Snooze 1h",
                             "callback_data": f"snooze:{r['id']}:60"}]]})
        return out


    # --- big-improvement features ---------------------------------------
    def _start(self, user_id: int, is_new: bool) -> Reply:
        if is_new:
            return Reply(
                "Welcome to Manas Link AI! 👋\n"
                "Not another chatbot. ChatGPT answers and forgets; I "
                "remember YOUR links, bring them back at the right time, "
                "and act — /ask answers from your library, /plan turns a "
                "goal into reminders.\nQuick start — tap each step:",
                buttons=ONBOARD_BUTTONS)
        return Reply(
            "Welcome back! I remember your links and act on them: "
            "/ask <question> answers from your library, /plan <goal> "
            "creates timed reminders.\n"
            "Free plan included. Tap a button or just send a link to save it.",
            buttons=MENU_BUTTONS)

    def _onboard(self, user_id: int, data: str) -> Reply:
        step = data.split(":", 1)[1] if ":" in data else ""
        texts = {
            "1": ("1️⃣ Save a link: just paste any URL here, or\n"
                  "/save https://example.com My title #work\n"
                  "Tags (#work) help you find it later with /tag work."),
            "2": ("2️⃣ Bring it back: /resurface <id> 1440 returns a saved "
                  "link tomorrow. Reminders speak human too:\n"
                  "/remind tomorrow 9am Call home\n/remind in 2h Drink water"),
            "3": ("3️⃣ Solve, don't just chat: /ask <question> answers from "
                  "YOUR saved links with citations, /plan <goal> creates "
                  "timed reminders, /summarize <id> summarises a link. "
                  "Free plan included; Premium (100 Stars/30 days) "
                  "removes limits: /premium"),
        }
        if step == "done":
            self.db.set_onboarded(user_id)
            return Reply("You're set! 🎉 Send a link to save your first one.",
                         buttons=MENU_BUTTONS)
        if step in texts:
            return Reply(texts[step], buttons=ONBOARD_BUTTONS)
        return Reply("Tap a step:", buttons=ONBOARD_BUTTONS)

    def _tag(self, user_id: int, arg: str) -> Reply:
        name = arg.strip().lstrip("#").lower()
        if not name:
            return Reply("Usage: /tag <name>  (see /tags)")
        rows = self.db.links_by_tag(user_id, name)
        if not rows:
            return Reply(f"No links tagged #{name}. Save one: "
                         f"/save <url> Title #{name}")
        return Reply(f"#{name} ({len(rows)}):\n" +
                     "\n".join(self._fmt_link(r) for r in rows))

    def _tags(self, user_id: int) -> Reply:
        counts = self.db.tag_counts(user_id)
        if not counts:
            return Reply("No tags yet. Add one when saving: "
                         "/save <url> Title #work")
        return Reply("Your tags:\n" + "\n".join(
            f"#{t} — {c} link(s)" for t, c in counts))

    def _random(self, user_id: int) -> Reply:
        row = self.db.random_link(user_id)
        if row is None:
            return Reply("No saved links yet. Send a link to save it.")
        return Reply(f"🎲 From your saved links:\n{self._fmt_link(row)}\n"
                     f"/summarize {row['id']} for an AI summary, "
                     f"/resurface {row['id']} 1440 to bring it back tomorrow.",
                     buttons=MENU_BUTTONS)

    def _digest(self, user_id: int, now: int) -> Reply:
        since = now - 7 * 86400
        day = datetime.fromtimestamp(since, tz=timezone.utc).strftime("%Y-%m-%d")
        tags = self.db.tag_counts(user_id)[:3]
        lines = [
            "🗞 Your week:",
            f"🔗 Links: {self.db.links_since(user_id, since)} saved this week "
            f"({self.db.count_links(user_id)} total)",
            f"⏰ Reminders: {self.db.reminders_created_since(user_id, since)} set, "
            f"{self.db.count_pending_reminders(user_id)} pending, "
            f"{self.db.reminders_due_between(user_id, now, now + 7 * 86400)} due next 7 days",
            f"🤖 AI: {self.db.ai_count_since(user_id, day)} use(s) this week",
        ]
        if tags:
            lines.append("🏷 Top tags: " + ", ".join(f"#{t} ({c})" for t, c in tags))
        recent = [r for r in self.db.list_links(user_id, limit=20)
                  if r["created_at"] >= since][:5]
        if recent:
            lines.append("Recent:")
            lines += [self._fmt_link(r) for r in recent]
        else:
            lines.append("Nothing saved this week. Send a link to start.")
        return Reply("\n".join(lines), buttons=MENU_BUTTONS)

    def _summarize(self, user_id: int, arg: str, now: int) -> Reply:
        try:
            link_id = int(arg.split()[0])
        except (ValueError, IndexError):
            return Reply("Usage: /summarize <link_id>  (see /links)")
        link = self.db.get_link(user_id, link_id)
        if link is None:
            return Reply(f"Link #{link_id} not found. See /links.")
        if self.ai is None or not getattr(self.ai, "enabled", False):
            return Reply("AI is not enabled on this bot yet.")
        day = self._day(now)
        if (not self.db.is_premium(user_id, now)
                and self.db.ai_count_today(user_id, day)
                >= self.config.free_ai_per_day):
            return Reply("Free AI limit reached for today. /premium for unlimited.")
        fetch = self.fetcher
        if fetch is None:
            from .fetch import fetch_page_text
            fetch = fetch_page_text
        try:
            title, text = fetch(link["url"])
        except Exception:
            return Reply("Could not read that page (blocked, not text, or "
                         "unreachable). The link is still saved: " + link["url"])
        if not text:
            return Reply("That page had no readable text to summarize.")
        prompt = ("Summarize this web page in 5 short bullet points, plain "
                  f"language. Title: {title or link['title'] or link['url']}\n\n"
                  + text[:6000])
        try:
            answer = self.ai.ask(prompt)
        except Exception as exc:
            return Reply(f"AI unavailable right now ({type(exc).__name__}). Try later.")
        self.db.bump_ai(user_id, day)  # counts as one AI use
        head = title or link["title"] or link["url"]
        return Reply(f"📝 Summary of #{link_id} {head}\n{link['url']}\n\n"
                     + answer[:3500])


    # --- differentiator: memory + action (not normal AI chat) ----------
    _STOP = {"what", "did", "does", "the", "and", "for", "with", "about",
             "that", "this", "from", "have", "saved", "save", "link",
             "links", "how", "can", "you", "your", "mine", "into", "learn"}

    def _relevant_links(self, user_id: int, text: str, limit: int = 8):
        """Rank the user's OWN links by overlap with text (title/url/tags)."""
        rows = self.db.list_links(user_id, limit=200)
        words = [w for w in re.findall(r"[a-z0-9]+", text.lower())
                 if len(w) > 2 and w not in self._STOP]
        scored = []
        for r in rows:
            hay = f"{r['title']} {r['url']} {r['tags'] or ''}".lower()
            score = sum(3 if w in (r["tags"] or "") else 2 if w in r["title"].lower()
                        else 1 for w in words if w in hay)
            scored.append((score, r))
        scored.sort(key=lambda x: (-x[0], -x[1]["id"]))
        hits = [r for sc, r in scored if sc > 0][:limit]
        return hits or [r for _, r in scored[:limit]]

    def _ai_gate(self, user_id: int, now: int) -> str | None:
        if self.ai is None or not getattr(self.ai, "enabled", False):
            return "AI is not enabled on this bot yet."
        if (not self.db.is_premium(user_id, now)
                and self.db.ai_count_today(user_id, self._day(now))
                >= self.config.free_ai_per_day):
            return "Free AI limit reached for today. /premium for unlimited."
        return None

    def _ask(self, user_id: int, arg: str, now: int) -> Reply:
        """Answer from the user's saved library, citing link ids."""
        if not arg:
            return Reply("Usage: /ask <question> — I answer from YOUR saved "
                         "links and cite them, e.g. /ask what did I save "
                         "about pricing?")
        if self.db.count_links(user_id) == 0:
            return Reply("Your library is empty, so there is nothing to ask "
                         "yet. Send me a link to save it first — then /ask "
                         "answers from your own saved links, not generic chat.")
        gate = self._ai_gate(user_id, now)
        if gate:
            return Reply(gate)
        rows = self._relevant_links(user_id, arg)
        context = "\n".join(
            f"[#{r['id']}] {r['title'] or '(no title)'} — {r['url']}"
            + (f" tags: {r['tags']}" if r["tags"] else "") for r in rows)
        prompt = (
            "You are Manas Link AI, a problem-solver with memory. Answer the "
            "user's question USING ONLY their saved links listed below. Cite "
            "every claim with its link id like [#3]. If the saved links do "
            "not contain the answer, say so plainly and suggest what to save "
            "next. Be concrete and action-oriented.\n\n"
            f"Saved links:\n{context}\n\nQuestion: {arg}")
        try:
            answer = self.ai.ask(prompt)
        except Exception as exc:
            return Reply(f"AI unavailable right now ({type(exc).__name__}). Try later.")
        self.db.bump_ai(user_id, self._day(now))
        sources = "\n".join(self._fmt_link(r) for r in rows)
        return Reply(f"🧠 From your saved links:\n{answer[:3000]}\n\n"
                     f"Sources:\n{sources}")

    def _plan(self, user_id: int, chat_id: int, arg: str, now: int) -> Reply:
        """Turn a goal into timed reminders built from saved links."""
        if not arg:
            return Reply("Usage: /plan <goal>  e.g. /plan learn Python in 7 days\n"
                         "I create timed reminders from your saved links.")
        if self.db.count_links(user_id) == 0:
            return Reply("Save a few links for this goal first (paste a URL, "
                         "add #tags), then /plan builds your reminder plan "
                         "from them.")
        days = 7
        m = re.search(r"\bin\s+(\d{1,2})\s*days?\b", arg, re.I)
        if m:
            days = max(1, min(30, int(m.group(1))))
        goal = re.sub(r"\bin\s+\d{1,2}\s*days?\b", "", arg, flags=re.I).strip()
        offsets = sorted({1, max(1, days // 2), days})  # start / middle / finish
        pending = self.db.count_pending_reminders(user_id)
        if (not self.db.is_premium(user_id, now)
                and pending + len(offsets) > self.config.free_reminder_limit):
            return Reply(
                f"This plan needs {len(offsets)} reminder slots; free plan "
                f"allows {self.config.free_reminder_limit} pending "
                f"(you have {pending}). Finish some (/reminders) or "
                "/premium for unlimited.")
        rows = self._relevant_links(user_id, goal, limit=len(offsets))
        steps = None
        if not self._ai_gate(user_id, now):
            context = "\n".join(f"[#{r['id']}] {r['title'] or r['url']}"
                                 for r in rows)
            try:
                raw = self.ai.ask(
                    "Give exactly 3 short action steps (one per line, no "
                    f"numbering) to achieve this goal: {goal}\n"
                    f"Use these saved links where relevant:\n{context}")
                lines = [re.sub(r"^[-*\d.)\s]+", "", ln).strip()
                         for ln in raw.splitlines() if ln.strip()]
                if len(lines) >= len(offsets):
                    steps = lines[:len(offsets)]
                    self.db.bump_ai(user_id, self._day(now))
            except Exception:
                steps = None
        if not steps:
            steps = [f"Start: open your saved material and take the first step on: {goal}",
                     f"Continue: review progress and go deeper on: {goal}",
                     f"Finish: complete and review what you achieved on: {goal}"][:len(offsets)]
        # 9am IST on each offset day
        local = datetime.fromtimestamp(now, tz=IST)
        created = []
        for i, (off, step) in enumerate(zip(offsets, steps)):
            due_dt = (local + timedelta(days=off)).replace(
                hour=9, minute=0, second=0, microsecond=0)
            due = int(due_dt.timestamp())
            link = rows[i % len(rows)] if rows else None
            link_note = (f" Use link #{link['id']}: "
                         f"{link['title'] + ' - ' if link['title'] else ''}{link['url']}"
                         if link else "")
            text = f"🎯 Plan '{goal}' step {i+1}/{len(offsets)}: {step}{link_note}"
            rid = self.db.add_reminder(user_id, chat_id, text, due, now=now)
            created.append(f"⏰ Day {off} ({due_dt.strftime('%d %b %I:%M %p IST')}) "
                           f"reminder #{rid}: {step}"
                           + (f" [#{link['id']}]" if link else ""))
        return Reply(f"🎯 Plan created for: {goal} ({days} days)\n"
                     + "\n".join(created)
                     + "\nI will remind you here — action, not just chat. /reminders")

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
