"""Telegram: progress notes and the finished videos."""
import time

import requests


class Telegram:
    def __init__(self, token: str, chat):
        self.api = f"https://api.telegram.org/bot{token}"
        self.chat = chat

    def _post(self, method: str, timeout: int, upload=None, **kw) -> dict:
        last = None
        for attempt in range(4):
            try:
                if upload is None:
                    reply = requests.post(f"{self.api}/{method}", timeout=timeout, **kw).json()
                else:                       # reopen the file on every try, or a retry would send nothing
                    with open(upload, "rb") as handle:
                        reply = requests.post(f"{self.api}/{method}", timeout=timeout,
                                              files={"video": (upload.name, handle, "video/mp4")}, **kw).json()
                if reply.get("ok"):
                    return reply
                last = reply.get("description", "refused")
                wait = reply.get("parameters", {}).get("retry_after", 5 * (attempt + 1))
            except requests.RequestException as error:
                last, wait = type(error).__name__, 10 * (attempt + 1)
            time.sleep(min(wait, 60))
        raise RuntimeError(f"Telegram {method} failed: {last}")

    def say(self, text: str) -> None:
        print("[telegram] message")     # never the words, nor how many: job logs may be public, and a length tells how much was shot
        for start in range(0, len(text), 4000):
            self._post("sendMessage", 60, json={"chat_id": self.chat, "text": text[start:start + 4000],
                                                "disable_web_page_preview": True})

    def video(self, path, caption: str, width: int, height: int, seconds: float) -> None:
        self._post("sendVideo", 900, upload=path, data={
            "chat_id": self.chat, "caption": caption[:1024], "width": width, "height": height,
            "duration": int(seconds), "supports_streaming": "true"})
