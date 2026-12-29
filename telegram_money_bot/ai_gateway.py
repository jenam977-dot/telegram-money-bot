from __future__ import annotations

import json
import urllib.request


class AIGateway:
    """Optional OpenAI-compatible chat client. Disabled when URL is empty.

    Inject a fake with the same .ask(prompt)->str shape in tests.
    """

    def __init__(self, base_url: str = "", api_key: str = "", model: str = "auto",
                 timeout: int = 60):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(self.base_url)

    def ask(self, prompt: str) -> str:
        if not self.enabled:
            raise RuntimeError("AI gateway not configured")
        payload = json.dumps({
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
        }).encode()
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                **({"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}),
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode())
        return data["choices"][0]["message"]["content"].strip()
