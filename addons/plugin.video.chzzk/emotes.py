"""The pictures of the chat's emoticons, without Kodi.

They are downloaded here rather than given to Kodi as links: it loads a GIF on
the thread that draws the screen."""

import hashlib
import http.client
import os
import urllib.parse
import urllib.request

import bubbles

TYPES = (".png", ".gif", ".jpg", ".jpeg", ".webp")
MAX_SIZE = 1 << 20
TIMEOUT = 5


class Emotes:
    """The pictures, kept in folder."""

    def __init__(self, folder):
        self.folder = folder
        self.failed = set()

    def path(self, url):
        """The picture's file, downloaded the first time; None without one."""
        if url in self.failed:
            return None
        try:
            return self.fetch(url)
        except (OSError, ValueError, http.client.HTTPException):
            self.failed.add(url)
            return None

    def fetch(self, url):
        parts = urllib.parse.urlsplit(url)
        kind = os.path.splitext(parts.path)[1].lower()
        # The link comes with the chat, from whoever wrote it.
        if parts.scheme != "https" or not (parts.hostname or "").endswith(".pstatic.net") or kind not in TYPES:
            raise ValueError(url)
        path = os.path.join(self.folder, hashlib.sha256(url.encode()).hexdigest()[:32] + kind)
        if os.path.exists(path):
            return path
        with urllib.request.urlopen(url, timeout=TIMEOUT) as response:
            data = response.read(MAX_SIZE + 1)
        if len(data) > MAX_SIZE:
            raise ValueError(url)
        os.makedirs(self.folder, exist_ok=True)
        with open(path + ".part", "wb") as f:
            f.write(data)
        os.replace(path + ".part", path)
        return path

    def resolve(self, message):
        """The chat.message_item with files for its emoticons' links, without
        the ones that have none; None when that leaves nothing to show."""
        paths = [self.path(url) for url in message["emotes"]]
        each = iter(paths)
        text = "".join(c for c in message["text"] if c != bubbles.EMOTE or next(each))
        text = " ".join(text.split())
        if not text and not message["donation"]:
            return None
        return dict(message, text=text, emotes=[path for path in paths if path])
