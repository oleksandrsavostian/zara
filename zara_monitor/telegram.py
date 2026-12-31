import requests


# Buttons under the message field. Their texts are understood by commands.py
KEYBOARD = {
    "keyboard": [["📋 Список", "❓ Допомога"], ["🗑️ Очистити список"]],
    "resize_keyboard": True,
    "is_persistent": True,
}


SIZE_KEYBOARD = {
    "keyboard": [["XS", "S", "M"], ["L", "XL", "XXL"], ["any", "❓ Допомога"]],
    "resize_keyboard": True,
}


def keyboard_for(text):
    return SIZE_KEYBOARD if text.startswith("Який розмір?") else KEYBOARD


class ReceiveFailed(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status


class Telegram:
    def __init__(self, token, chat_id):
        self._api = f"https://api.telegram.org/bot{token}"
        self._chat_id = chat_id
        self.failed = False
        self.delivered = False

    def send(self, text, photo="", keyboard=None):
        """Return whether Telegram accepted the message."""
        # A caption is limited to 1024 characters. A failed photo must not lose the alert.
        delivered = bool(photo) and len(text) <= 1024 and self._post_photo(text, photo, keyboard)
        delivered = delivered or self._post(text, keyboard)
        self.failed = self.failed or not delivered
        self.delivered = self.delivered or delivered
        return delivered

    def _post_photo(self, text, photo, keyboard=None):
        try:
            response = requests.post(
                f"{self._api}/sendPhoto",
                json={"chat_id": self._chat_id, "photo": photo, "caption": text, "reply_markup": keyboard or KEYBOARD},
                timeout=30,
            )
        except requests.RequestException as error:
            print(f"Telegram photo failed: {type(error).__name__}", flush=True)
            return False
        if not response.ok:
            print(f"Telegram rejected the photo: HTTP {response.status_code} {_description(response)}", flush=True)
        return response.ok

    def _post(self, text, keyboard=None):
        try:
            response = requests.post(
                f"{self._api}/sendMessage", json={"chat_id": self._chat_id, "text": text[:4000], "reply_markup": keyboard or keyboard_for(text)}, timeout=20
            )
        except requests.RequestException as error:
            # The exception text includes the URL, and so the token
            print(f"Telegram request failed: {type(error).__name__}", flush=True)
            return False
        if not response.ok:
            reason = _description(response)
            print(f"Telegram rejected the message: HTTP {response.status_code} {reason}", flush=True)
        return response.ok

    def receive(self, offset=0):
        """Return the waiting updates. Passing an offset discards those before it."""
        query = {"offset": offset, "allowed_updates": ["message"]}
        try:
            response = requests.post(f"{self._api}/getUpdates", json=query, timeout=20)
            if not response.ok:
                raise ReceiveFailed(response.status_code, _description(response))
            return response.json()["result"]
        except (requests.RequestException, ValueError, KeyError) as error:
            # Not the exception's text, which includes the token
            raise ReceiveFailed(0, type(error).__name__) from None


def _description(response):
    try:
        # Only the description: the logs are public and the rest can contain a chat ID
        return response.json()["description"]
    except (ValueError, KeyError):
        return "no description"


class Console:
    """Used by --dry-run."""

    failed = delivered = False

    def send(self, text, photo="", keyboard=None):
        if keyboard:
            print(f"[buttons] {keyboard['keyboard']}")
        print(f"[would send]{' with photo ' + photo if photo else ''}\n{text}\n", flush=True)
        return True
