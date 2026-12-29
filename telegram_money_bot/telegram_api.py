from __future__ import annotations

import json
import urllib.request


class TelegramAPI:
    """Minimal Bot API client (stdlib). Token from env, never logged."""

    def __init__(self, token: str, timeout: int = 35):
        if not token:
            raise ValueError("TELEGRAM_BOT_TOKEN is not set")
        self._base = f"https://api.telegram.org/bot{token}"
        self.timeout = timeout

    def call(self, method: str, payload: dict | None = None) -> dict:
        req = urllib.request.Request(
            f"{self._base}/{method}",
            data=json.dumps(payload or {}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode())

    def get_updates(self, offset: int | None = None, timeout: int = 25) -> list[dict]:
        payload: dict = {"timeout": timeout}
        if offset is not None:
            payload["offset"] = offset
        result = self.call("getUpdates", payload)
        return result.get("result", []) if result.get("ok") else []

    def send_message(self, chat_id: int, text: str) -> dict:
        return self.call("sendMessage", {"chat_id": chat_id, "text": text[:4000]})

    def send_invoice(self, chat_id: int, invoice: dict) -> dict:
        """Telegram Stars invoice. Only called when ENABLE_STARS_INVOICE=1."""
        return self.call("sendInvoice", {"chat_id": chat_id, **invoice})

    def answer_pre_checkout(self, query_id: str, ok: bool = True) -> dict:
        return self.call("answerPreCheckoutQuery",
                         {"pre_checkout_query_id": query_id, "ok": ok})

    def refund_star_payment(self, user_id: int, charge_id: str) -> dict:
        """Refund a Telegram Stars payment (admin /refund path only)."""
        return self.call("refundStarPayment", {
            "user_id": user_id,
            "telegram_payment_charge_id": charge_id})
