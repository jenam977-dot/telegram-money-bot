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

    def send_message(self, chat_id: int, text: str,
                     buttons: list | None = None) -> dict:
        payload = {"chat_id": chat_id, "text": text[:4000]}
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": buttons}
        return self.call("sendMessage", payload)

    def answer_callback_query(self, query_id: str, text: str = "") -> dict:
        return self.call("answerCallbackQuery",
                         {"callback_query_id": query_id, "text": text[:200]})

    def send_invoice(self, chat_id: int, invoice: dict) -> dict:
        """Telegram Stars invoice. Only called when ENABLE_STARS_INVOICE=1."""
        return self.call("sendInvoice", {"chat_id": chat_id, **invoice})

    def answer_pre_checkout(self, query_id: str, ok: bool = True,
                            error_message: str = "") -> dict:
        payload = {"pre_checkout_query_id": query_id, "ok": ok}
        if not ok:
            payload["error_message"] = error_message or "Order cannot be completed."
        return self.call("answerPreCheckoutQuery", payload)

    def create_invoice_link(self, invoice: dict) -> dict:
        """createInvoiceLink: same Stars fields, no chat_id/start_parameter."""
        fields = {k: invoice[k] for k in
                  ("title", "description", "payload", "provider_token",
                   "currency", "prices") if k in invoice}
        return self.call("createInvoiceLink", fields)

    def get_my_star_balance(self) -> dict:
        return self.call("getMyStarBalance", {})

    def set_my_commands(self, commands: list[dict]) -> dict:
        return self.call("setMyCommands", {"commands": commands})

    def set_my_description(self, description: str) -> dict:
        return self.call("setMyDescription", {"description": description})

    def set_my_short_description(self, description: str) -> dict:
        return self.call("setMyShortDescription",
                         {"short_description": description})

    def refund_star_payment(self, user_id: int, charge_id: str) -> dict:
        """Refund a Telegram Stars payment (admin /refund path only)."""
        return self.call("refundStarPayment", {
            "user_id": user_id,
            "telegram_payment_charge_id": charge_id})
