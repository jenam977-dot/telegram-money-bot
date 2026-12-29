# Manas Link AI — Payments (Telegram Stars) — how money reaches you

Bot: @manas_link_ai_bot · Premium: **100 Telegram Stars / 30 days**,
one-time payment, **no auto-renew** (paying again extends +30 days).
Live since 29 Dec 2026 (`ENABLE_STARS_INVOICE=1` on the VM).

## How a payment flows (official Telegram rules)
1. User sends `/premium` → bot sends a Stars invoice
   (`sendInvoice`, currency `XTR`, empty `provider_token`, exactly one
   price item of 100 Stars). Digital goods in bots must be sold in
   Telegram Stars only.
2. User taps Pay → Telegram sends `pre_checkout_query` → bot validates
   payload (bound to that user + plan + price), currency and amount, and
   answers within 10 seconds (official deadline; late = cancelled).
3. Payment succeeds → Telegram sends `successful_payment` → only then
   Premium is granted (+30 days, stacking on renewal). The
   `telegram_payment_charge_id` is stored; duplicate updates with the
   same charge id never extend twice (idempotent).
4. Admin gets a Telegram notification of each new payment (Stars amount,
   username, expiry — no card/personal data; none ever reaches the bot).
   `/stats` (admin) shows payment count + total Stars received.
5. Support/refunds: users use `/paysupport <reason>` (officially required
   command; Telegram support cannot help with bot purchases). Terms in
   `/terms`: refund request within 7 days if Premium did not activate or
   the bot was unusable. Admin refunds with `/refund <user_id>` which
   calls `refundStarPayment` and removes Premium.

Official sources:
- https://core.telegram.org/bots/payments-stars (XTR, empty provider_token,
  10-second pre-checkout, grant on successful_payment, /terms + /paysupport
  live checklist, 2-step verification recommended)
- https://core.telegram.org/bots/api (sendInvoice / createInvoiceLink /
  answerPreCheckoutQuery / refundStarPayment / getMyStarBalance;
  subscription_period exists for recurring — deliberately NOT used here,
  so there is no auto-renew to cancel)
- https://core.telegram.org/api/stars (bot Stars balance, revenue stats,
  withdrawal: bot owner only, 2FA password, Fragment URL for TON wallet)

## Where the money sits and how you withdraw it
- Earned Stars accumulate in the **bot's Stars balance** (not your
  personal Stars balance; Stars you buy yourself cannot be withdrawn).
- Check balance: in Telegram open the bot profile → Edit/Balance or
  Monetization (exact labels vary by app version), or via BotFather.
  Programmatically: Bot API `getMyStarBalance`.
- Withdrawal (official API docs): only the bot owner, balance must be at
  least Telegram's configured minimum (`stars_revenue_withdrawal_min`;
  commonly reported default **1,000 Stars** — confirm the figure shown in
  your app, it is Telegram-configured, not guaranteed here), withdrawal
  must be enabled for the bot, and you confirm with your Telegram
  **2-step verification password**. Telegram then gives a unique
  **Fragment** page where you enter your **TON wallet** address; the
  reward arrives as Gram/TON, not rupees or bank transfer.
- Holding period: creator terms commonly require **21 days** after each
  Star is earned before it becomes withdrawable, and the commonly cited
  reward value is **$0.013 per Star** (1,000 Stars ≈ $13) — both are
  Telegram-set and can change; treat the balance screen in your app as
  truth. Fees: Telegram says it takes practically no commission on Stars
  beyond taxes/payment-system fees; Fragment/network fees and TON price
  movement apply at withdrawal/conversion — verify on the Fragment page
  before confirming. KYC: Fragment/TON on-ramp or exchange conversion to
  INR will follow that service's KYC rules (your own step, never share
  documents/keys in chat).
- Keep 2-step verification ON for the Telegram account that owns the bot
  (official live checklist). Never share the bot token.

## Pricing maths (example, at the commonly cited $0.013/Star)
- 1 Premium sale: 100 Stars ≈ $1.30 reward value (before any fees/tax).
- Withdrawal minimum 1,000 Stars ≈ 10 Premium sales ≈ $13.
- 100 Premium users/month: 10,000 Stars ≈ $130/month reward value.
- What users pay to buy Stars varies by platform/country/VAT; the
  reward value above is what matters for your earnings. INR value
  depends on TON price and conversion route at withdrawal time.

## Tax note (India)
Stars/TON rewards are income. Keep records (bot `/stats`, payment rows in
bot.db, Fragment/TON transaction history, conversion receipts) and
declare as applicable in your ITR; crypto (VDA) tax rules may apply on
transfer/conversion. This is not tax advice — confirm with a CA once
amounts are material.

## Your remaining steps (only you can do these)
1. **Test pay yourself:** open @manas_link_ai_bot → `/premium` → Pay
   100 Stars. Premium should activate instantly; check `/status`.
   (Nobody else can or should spend your Stars.)
2. Turn on Telegram **2-step verification** if not already on.
3. When balance ≥ minimum and Stars are past the holding period:
   bot Balance/Monetization → Withdraw → 2FA password → Fragment →
   your TON wallet. Double-check the wallet address; withdrawals are
   not reversible.
4. Refund a user when needed: `/refund <user_id>` in the bot (admin).
