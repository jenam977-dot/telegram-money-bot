import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from telegram_money_bot.bot import Bot
from telegram_money_bot.config import Config
from telegram_money_bot.db import DB

NOW = 1_800_000_000


class FakeAI:
    enabled = True

    def __init__(self):
        self.calls = []

    def ask(self, prompt):
        self.calls.append(prompt)
        return f"answer: {prompt}"


def make_bot(**cfg_kw):
    cfg = Config(free_link_limit=2, free_reminder_limit=1, free_ai_per_day=2,
                 admin_ids={999}, **cfg_kw)
    return Bot(db=DB(":memory:"), config=cfg, ai=FakeAI())


class TestCommands(unittest.TestCase):
    def setUp(self):
        self.bot = make_bot()

    def say(self, text, user=1):
        return self.bot.handle(user, user, text, username="manas", now=NOW)

    def test_start_help_status_pricing(self):
        self.assertIn("Welcome", self.say("/start").text)
        self.assertIn("/save", self.say("/help").text)
        self.assertIn("Plan: Free", self.say("/status").text)
        pricing = self.say("/pricing").text
        self.assertIn("Free:", pricing)
        self.assertIn("Stars", pricing)

    def test_unknown_and_empty(self):
        self.assertIn("Unknown", self.say("/nope").text)
        self.assertIn("/save", self.say("").text)

    def test_link_save_list_delete_and_limit(self):
        self.assertIn("Saved #1", self.say("/save https://example.com Example").text)
        self.assertIn("Saved #2", self.say("https://example.org").text)  # bare URL
        self.assertIn("limit reached", self.say("/save https://example.net").text)
        links = self.say("/links").text
        self.assertIn("example.com", links)
        self.assertEqual(self.say("/delete_link 1").text, "Deleted.")
        self.assertIn("Saved", self.say("/save https://example.net").text)
        self.assertIn("Usage", self.say("/save notaurl").text)
        self.assertIn("Not found", self.say("/delete_link 4242").text)

    def test_reminder_limit_and_due(self):
        self.assertIn("Reminder #1", self.say("/remind 30 Call home").text)
        self.assertIn("limit reached", self.say("/remind 5 Again").text)
        self.assertIn("Call home", self.say("/reminders").text)
        self.assertEqual(self.bot.due_reminders(NOW + 29 * 60), [])
        due = self.bot.due_reminders(NOW + 30 * 60)
        self.assertEqual(due[0]["chat_id"], 1)
        self.assertEqual(due[0]["text"], "Reminder: Call home")
        self.assertEqual(due[0]["buttons"][0][0]["callback_data"], "snooze:1:10")
        self.assertEqual(self.bot.due_reminders(NOW + 31 * 60), [])  # sent once
        self.assertIn("Usage", self.say("/remind 5").text)
        self.assertIn("Usage", self.say("/remind 0 hi", user=2).text)

    def test_ai_limit_and_disabled(self):
        self.assertEqual(self.say("/ai hello").text, "answer: hello")
        self.assertEqual(self.say("/ai again").text, "answer: again")
        self.assertIn("limit reached", self.say("/ai third").text)
        self.assertIn("AI today: 2/2", self.say("/status").text)
        bot = Bot(db=DB(":memory:"), config=Config(), ai=None)
        self.assertIn("not enabled", bot.handle(1, 1, "/ai hi", now=NOW).text)

    def test_premium_invoice_stub_no_payment(self):
        reply = self.say("/premium")
        self.assertIn("no charge made", reply.text)
        self.assertIsNotNone(reply.invoice)
        self.assertEqual(reply.invoice["currency"], "XTR")
        self.assertEqual(reply.invoice["provider_token"], "")
        self.assertEqual(len(reply.invoice["prices"]), 1)
        self.assertEqual(reply.invoice["prices"][0]["amount"], 100)
        self.assertEqual(reply.invoice["payload"], "premium30:v1:1:100")
        self.assertNotIn("subscription_period", reply.invoice)  # no auto-renew
        self.assertFalse(self.bot.db.is_premium(1))  # invoice alone grants nothing

    def test_pre_checkout_validation(self):
        bot = make_bot(enable_stars_invoice=True)
        payload = bot.premium_payload(1)
        self.assertEqual(bot.validate_pre_checkout(1, payload, "XTR", 100), (True, ""))
        self.assertFalse(bot.validate_pre_checkout(2, payload, "XTR", 100)[0])  # other user
        self.assertFalse(bot.validate_pre_checkout(1, payload, "USD", 100)[0])
        self.assertFalse(bot.validate_pre_checkout(1, payload, "XTR", 99)[0])
        self.assertFalse(bot.validate_pre_checkout(1, "premium:1", "XTR", 100)[0])
        off = make_bot()  # payments closed
        self.assertFalse(off.validate_pre_checkout(1, off.premium_payload(1), "XTR", 100)[0])

    def test_payment_idempotent_and_admin_notify(self):
        bot = make_bot(enable_stars_invoice=True)
        payload = bot.premium_payload(1)
        r = bot.on_successful_payment(1, charge_id="chgX", stars=100, now=NOW,
                                      currency="XTR", payload=payload)
        self.assertIn("Premium activated until", r.text)
        self.assertEqual(r.forwards[0][0], 999)  # admin notified
        self.assertIn("100 Stars", r.forwards[0][1])
        until1 = bot.db.premium_until(1)
        r2 = bot.on_successful_payment(1, charge_id="chgX", stars=100, now=NOW,
                                       currency="XTR", payload=payload)
        self.assertIn("already recorded", r2.text)
        self.assertEqual(bot.db.premium_until(1), until1)  # no double-extend
        self.assertEqual(bot.db.stats()["payments"], 1)
        self.assertEqual(bot.db.stats()["stars_total"], 100)
        # mismatched payment grants nothing
        r3 = bot.on_successful_payment(7, charge_id="chgY", stars=5, now=NOW,
                                       currency="XTR", payload=bot.premium_payload(7))
        self.assertIn("not matched", r3.text)
        self.assertFalse(bot.db.is_premium(7, NOW))

    def test_paysupport_and_live_wording(self):
        bot = make_bot(enable_stars_invoice=True)
        r = bot.handle(1, 1, "/paysupport paid but no premium", now=NOW)
        self.assertIn("sent to the maker", r.text)
        self.assertIn("Payment support", r.forwards[0][1])
        self.assertIn("/paysupport", bot.handle(1, 1, "/help", now=NOW).text)
        terms = bot.handle(1, 1, "/terms", now=NOW).text
        self.assertIn("Premium is LIVE: 100 Telegram Stars for 30 days", terms)
        self.assertIn("NO auto-renew", terms)
        pricing = bot.handle(1, 1, "/pricing", now=NOW).text
        self.assertIn("100 Telegram Stars / 30 days", pricing)
        self.assertIn("Tap /premium to pay", pricing)
        prem = bot.handle(1, 1, "/premium", now=NOW)
        self.assertIn("Tap Pay", prem.text)

    def test_admin_grant_bypasses_limits(self):
        self.assertIn("Admin only", self.say("/grant 1").text)
        self.assertIn("granted", self.bot.handle(999, 999, "/grant 1", now=NOW).text)
        self.assertTrue(self.bot.db.is_premium(1))
        for i in range(5):  # over free link limit of 2
            self.assertIn("Saved", self.say(f"/save https://e{i}.example.com").text)
        self.assertIn("already have Premium", self.say("/premium").text)

    def test_feedback_terms_privacy(self):
        self.assertIn("Usage", self.say("/feedback").text)
        r = self.say("/feedback great bot")
        self.assertIn("sent to the maker", r.text)
        self.assertEqual(r.forwards[0][0], 999)
        self.assertIn("great bot", r.forwards[0][1])
        # admin's own feedback is stored, not forwarded to self
        r2 = self.bot.handle(999, 999, "/feedback note", now=NOW)
        self.assertEqual(r2.forwards, [])
        self.assertIn("not charging yet", self.say("/terms").text)
        self.assertIn("/paysupport", self.say("/terms").text)
        self.assertIn("Oracle VM", self.say("/privacy").text)
        self.assertIn("/feedback", self.say("/help").text)

    def test_stats_admin_only(self):
        self.say("/save https://example.com")
        self.say("/ai hello")
        self.assertIn("Admin only", self.say("/stats").text)
        st = self.bot.handle(999, 999, "/stats", now=NOW).text
        self.assertIn("Users:", st)
        self.assertIn("Links saved: 1", st)
        self.assertIn("AI calls: 1", st)
        self.assertIn("repeat:", st)

    def test_premium_expiry_and_payment(self):
        # expired premium falls back to free limits
        self.bot.db.set_premium(1, True, days=1, now=NOW - 2 * 86400)
        self.assertFalse(self.bot.db.is_premium(1, NOW))
        self.assertIn("Plan: Free", self.say("/status").text)
        # successful payment records +30 days expiry
        r = self.bot.on_successful_payment(1, charge_id="chg1", stars=100, now=NOW)
        self.assertIn("Premium activated until", r.text)
        self.assertTrue(self.bot.db.is_premium(1, NOW + 29 * 86400))
        self.assertFalse(self.bot.db.is_premium(1, NOW + 31 * 86400))
        self.assertIn("Premium until:", self.say("/status").text)
        # second payment extends from current expiry
        self.bot.on_successful_payment(1, charge_id="chg2", stars=100, now=NOW)
        self.assertTrue(self.bot.db.is_premium(1, NOW + 59 * 86400))

    def test_refund_path(self):
        self.assertIn("Admin only", self.say("/refund 1").text)
        r = self.bot.handle(999, 999, "/refund 1", now=NOW)
        self.assertIn("nothing to refund", r.text)
        self.assertIsNone(r.refund)
        self.bot.on_successful_payment(1, charge_id="chg9", stars=100, now=NOW)
        r = self.bot.handle(999, 999, "/refund 1", now=NOW)
        self.assertEqual(r.refund, {"user_id": 1, "charge_id": "chg9"})
        self.assertTrue(self.bot.db.mark_refunded(1, "chg9"))
        self.assertFalse(self.bot.db.is_premium(1, NOW))

    def test_grant_with_days(self):
        r = self.bot.handle(999, 999, "/grant 5 7", now=NOW)
        self.assertIn("7 days", r.text)
        self.assertTrue(self.bot.db.is_premium(5))

    def test_resurface_link_reminder(self):
        saved = self.say("/save https://example.com Read Later").text
        self.assertIn("Saved #1", saved)
        self.assertIn("/resurface 1 1440", saved)  # tip on save
        self.assertIn("#1 Read Later - https://example.com",
                      self.say("/links").text)  # ids shown
        self.assertIn("/resurface", self.say("/help").text)
        r = self.say("/resurface 1 60").text
        self.assertIn("bring back link #1", r)
        self.assertIn("Read Later", r)
        self.assertIn("https://example.com", r)
        self.assertIn("Resurfacing link #1", self.say("/reminders").text)
        self.assertEqual(self.bot.due_reminders(NOW + 59 * 60), [])
        due = self.bot.due_reminders(NOW + 60 * 60)
        self.assertEqual(len(due), 1)
        self.assertIn("Read Later", due[0]["text"])  # delivery has title
        self.assertIn("https://example.com", due[0]["text"])  # and URL

    def test_bringback_alias_and_errors(self):
        self.say("/save https://example.org")
        self.assertIn("bring back link #1", self.say("/bringback 1 30").text)
        # free reminder limit (1 in test config) applies to resurface too
        self.assertIn("limit reached", self.say("/resurface 1 30").text)
        self.assertIn("Usage", self.say("/resurface 1", user=2).text)
        self.assertIn("numbers", self.say("/resurface x y", user=2).text)
        self.assertIn("1-10080", self.say("/resurface 1 0", user=2).text)
        self.assertIn("not found", self.say("/resurface 99 30", user=2).text)
        # another user's link cannot be resurfaced
        self.assertIn("not found", self.say("/resurface 1 30", user=2).text)

    def test_menu_search_today_export_snooze(self):
        start = self.say("/start")  # new user -> onboarding buttons
        flat = [b["callback_data"] for row in start.buttons for b in row]
        self.assertIn("onboard:1", flat)
        start2 = self.say("/start")  # returning user -> menu
        flat = [b["callback_data"] for row in start2.buttons for b in row]
        self.assertIn("menu:links", flat); self.assertIn("menu:premium", flat)
        self.say("/save https://example.com/python Python Guide")
        self.say("/save https://example.org Other")
        self.assertIn("Python Guide", self.say("/search python").text)
        self.assertIn("No saved links match", self.say("/search zzz").text)
        self.assertIn("Usage", self.say("/search").text)
        self.assertNotIn("Python", self.say("/search python", user=2).text)
        today = self.say("/today").text
        self.assertIn("2 link(s) saved", today)
        exp = self.say("/export").text
        self.assertIn("My saved links (2)", exp)
        self.assertIn("https://example.org", exp)
        cb = self.bot.handle_callback(1, 1, "menu:links", now=NOW)
        self.assertIn("example.com", cb.text)
        self.assertIn("/ai", self.bot.handle_callback(1, 1, "menu:ai", now=NOW).text)
        prem = self.bot.handle_callback(1, 1, "menu:premium", now=NOW)
        self.assertIsNotNone(prem.invoice)
        # snooze delivered reminder
        self.say("/remind 30 Call home")
        due = self.bot.due_reminders(NOW + 30 * 60)
        self.assertEqual(due[0]["buttons"][0][1]["callback_data"], "snooze:1:60")
        sn = self.bot.handle_callback(1, 1, "snooze:1:10", now=NOW + 30 * 60)
        self.assertIn("Snoozed", sn.text); self.assertIn("Call home", sn.text)
        self.assertIn("gone", self.bot.handle_callback(2, 2, "snooze:1:10", now=NOW).text)
        self.assertIn("/search", self.say("/help").text)

    def test_users_isolated(self):
        self.say("/save https://mine.example.com", user=1)
        self.assertIn("No saved links", self.say("/links", user=2).text)
        self.assertEqual(self.bot.db.user_count(), 2)

    def test_tags_random_digest(self):
        self.bot.config.free_link_limit = 10
        r = self.say("/save https://example.com/python Python Guide #Work #learn")
        self.assertIn("Tags: #work #learn", r.text)
        self.say("/save https://example.org Other #work")
        self.say("https://bare.example.net #learn")  # bare URL with tag
        self.assertIn("#work (2)", self.say("/tag work").text)
        self.assertIn("Python Guide", self.say("/tag #learn").text)
        self.assertIn("No links tagged #nope", self.say("/tag nope").text)
        self.assertIn("Usage", self.say("/tag").text)
        tags = self.say("/tags").text
        self.assertIn("#work — 2", tags); self.assertIn("#learn — 2", tags)
        self.assertIn("No tags yet", self.say("/tags", user=2).text)
        self.assertNotIn("Python", self.say("/tag work", user=2).text)  # isolation
        self.assertIn("#work", self.say("/links").text)
        rnd = self.say("/random").text
        self.assertIn("From your saved links", rnd)
        self.assertIn("No saved links yet", self.say("/random", user=2).text)
        self.say("/ai hello")
        dig = self.say("/digest").text
        self.assertIn("Your week", dig)
        self.assertIn("3 saved this week (3 total)", dig)
        self.assertIn("AI: 1 use(s)", dig)
        self.assertIn("#work (2)", dig)
        for cmd in ("/tag", "/summarize", "/random", "/digest"):
            self.assertIn(cmd, self.say("/help").text)

    def test_natural_reminders_ist(self):
        from datetime import datetime, timedelta, timezone
        ist = timezone(timedelta(hours=5, minutes=30))
        # NOW = 2027-01-15 08:00 UTC = 13:30 IST (Friday)
        self.assertEqual(datetime.fromtimestamp(NOW, tz=ist).strftime("%H:%M"), "13:30")
        bot = make_bot(); bot.config.free_reminder_limit = 10
        say = lambda t: bot.handle(1, 1, t, now=NOW).text
        self.assertIn("in 120 min", say("/remind in 2h Drink water"))
        self.assertIn("in 30 min", say("/remind in 30m Stretch"))
        r = say("/remind tomorrow 9am Call home")
        # tomorrow 09:00 IST is 19.5h after 13:30 IST today
        self.assertIn("in 1170 min", r); self.assertIn("09:00 AM IST", r)
        self.assertIn("Call home", r)
        r = say("/remind today 6:30pm Gym")
        self.assertIn("in 300 min", r)
        self.assertIn("Usage", say("/remind today 9am Past already"))
        self.assertIn("Usage", say("/remind whenever Stuff"))
        self.assertIn("in 45 min", say("/remind 45 Legacy form"))
        rows = bot.db.list_reminders(1)
        self.assertEqual(len(rows), 5)
        due = bot.due_reminders(NOW + 2 * 3600)
        self.assertTrue(any("Drink water" in d["text"] for d in due))

    def test_summarize_with_fake_fetcher_and_ssrf_guard(self):
        bot = make_bot()
        bot.fetcher = lambda url: ("Page Title", "Some readable page text here.")
        say = lambda t, user=1: bot.handle(user, user, t, now=NOW).text
        say("/save https://example.com/article")
        r = say("/summarize 1")
        self.assertIn("Summary of #1 Page Title", r)
        self.assertIn("answer:", r)  # FakeAI echo of prompt
        self.assertIn("AI today: 1/2", say("/status"))  # counts as AI use
        self.assertIn("not found", say("/summarize 1", user=2))  # isolation
        self.assertIn("Usage", say("/summarize"))
        say("/summarize 1")  # 2nd use hits free limit of 2
        self.assertIn("limit reached", say("/summarize 1"))
        # fetch failure is graceful, does not count
        bot2 = make_bot()
        def boom(url):
            raise ValueError("blocked")
        bot2.fetcher = boom
        bot2.handle(1, 1, "/save https://example.com/x", now=NOW)
        self.assertIn("Could not read", bot2.handle(1, 1, "/summarize 1", now=NOW).text)
        self.assertIn("AI today: 0/2", bot2.handle(1, 1, "/status", now=NOW).text)
        # SSRF guard rejects private/loopback literal hosts without network
        from telegram_money_bot.fetch import validate_public_url
        self.assertFalse(validate_public_url("http://127.0.0.1/admin"))
        self.assertFalse(validate_public_url("http://10.0.0.5/"))
        self.assertFalse(validate_public_url("http://192.168.1.1/"))
        self.assertFalse(validate_public_url("http://[::1]/"))
        self.assertFalse(validate_public_url("file:///etc/passwd"))
        self.assertFalse(validate_public_url("http://localhost:8767/"))

    def test_onboarding_new_user(self):
        start = self.say("/start", user=42)
        self.assertIn("Quick start", start.text)
        flat = [b["callback_data"] for row in start.buttons for b in row]
        self.assertEqual(flat, ["onboard:1", "onboard:2", "onboard:3", "onboard:done"])
        s1 = self.bot.handle_callback(42, 42, "onboard:1", now=NOW)
        self.assertIn("Save a link", s1.text)
        s2 = self.bot.handle_callback(42, 42, "onboard:2", now=NOW)
        self.assertIn("tomorrow 9am", s2.text)
        s3 = self.bot.handle_callback(42, 42, "onboard:3", now=NOW)
        self.assertIn("/summarize", s3.text)
        done = self.bot.handle_callback(42, 42, "onboard:done", now=NOW)
        self.assertIn("You're set", done.text)
        flat = [b["callback_data"] for row in done.buttons for b in row]
        self.assertIn("menu:links", flat); self.assertIn("menu:random", flat)
        self.assertEqual(self.bot.db.get_user(42)["onboarded"], 1)
        again = self.say("/start", user=42)  # returning: menu, not onboarding
        self.assertIn("Welcome back", again.text)


if __name__ == "__main__":
    unittest.main()


class PlanAI:
    enabled = True
    def __init__(self): self.calls = []
    def ask(self, prompt):
        self.calls.append(prompt)
        if "action steps" in prompt:
            return "Watch the basics\nBuild a small project\nReview and ship it"
        return "From [#1] pricing starts low."


class TestAskPlan(unittest.TestCase):
    def setUp(self):
        cfg = Config(free_link_limit=20, free_reminder_limit=5,
                     free_ai_per_day=5, admin_ids={999})
        self.bot = Bot(db=DB(":memory:"), config=cfg, ai=PlanAI())

    def say(self, text, user=1):
        return self.bot.handle(user, user, text, username="manas", now=NOW)

    def test_ask_cites_own_links_and_isolation(self):
        self.assertIn("library is empty", self.say("/ask pricing?").text)
        self.say("/save https://example.com/pricing Pricing guide #money")
        self.say("/save https://example.com/cooking Cooking tips #food")
        self.say("/save https://other.example/secret Pricing secret", user=2)
        r = self.say("/ask what did I save about pricing?")
        self.assertIn("[#1]", r.text)
        self.assertIn("Sources:", r.text)
        self.assertNotIn("secret", r.text)
        prompt = self.bot.ai.calls[-1]
        self.assertIn("[#1]", prompt)
        self.assertNotIn("other.example", prompt)
        self.assertIn("Not another chatbot", self.say("/help").text)
        self.assertIn("/ask", self.say("/help").text)
        self.assertIn("not another chatbot", self.say("/pricing").text.lower())

    def test_plan_creates_reminders_from_links(self):
        self.assertIn("Save a few links", self.say("/plan learn Python").text)
        self.say("/save https://example.com/python Python tutorial #python")
        r = self.say("/plan learn Python in 7 days")
        self.assertIn("Plan created", r.text)
        self.assertIn("[#1]", r.text)
        rems = self.bot.db.list_reminders(1)
        self.assertEqual(len(rems), 3)
        self.assertTrue(all("Plan 'learn Python'" in x["text"] for x in rems))
        self.assertTrue(all("example.com/python" in x["text"] for x in rems))
        # due 9am IST day offsets increasing
        dues = [x["due_at"] for x in rems]
        self.assertEqual(dues, sorted(dues))
        # menu callbacks
        self.assertIn("/ask", self.bot.handle_callback(1, 1, "menu:ask", now=NOW).text)
        self.assertIn("/plan", self.bot.handle_callback(1, 1, "menu:plan", now=NOW).text)

    def test_plan_free_reminder_limit(self):
        cfg = Config(free_link_limit=20, free_reminder_limit=2,
                     free_ai_per_day=5, admin_ids={999})
        bot = Bot(db=DB(":memory:"), config=cfg, ai=PlanAI())
        bot.handle(1, 1, "/save https://example.com/x X", now=NOW)
        r = bot.handle(1, 1, "/plan goal in 7 days", now=NOW)
        self.assertIn("reminder slots", r.text)
        self.assertEqual(bot.db.count_pending_reminders(1), 0)
