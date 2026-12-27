"""CHZZK live chat, without Kodi: reads a live's chat as a guest.

A live's chat is a WebSocket session on kr-ss<N>.chat.naver.com. Like the
API, it has no public documentation; this follows what chzzk.naver.com does:
join with the access token (chzzk.Chzzk.chat_token), answer the server's
pings, and take the CHAT and DONATION commands.
"""

import base64
import json
import os
import re
import socket
import ssl
import struct

import bubbles

CONNECT, CONNECTED, PING, PONG, CHAT, DONATION = 100, 10100, 0, 10000, 93101, 93102
# The server drops a session that says nothing for about a minute.
IDLE = 20
# Emoticons: `{:name:}`, with the links to their pictures in the extras.
EMOTICON = re.compile(r"\{:([^{}:\s]+):\}")


def server(chat_channel_id):
    """The chat server the web client picks for the chat channel."""
    return f"kr-ss{sum(map(ord, chat_channel_id)) % 9 + 1}.chat.naver.com"


def parsed(text):
    """The object in a JSON string of a message; empty without one."""
    try:
        return json.loads(text or "null") or {}
    except ValueError:
        return {}


def message_item(entry, donation=False):
    """A chat or donation, as the overlay shows it: {nick, text, emotes, donation,
    amount, gift}, or None for one with nothing to show. Each bubbles.EMOTE in
    the text is an emoticon, its picture's link in emotes. The amount is in cheese:
    0 when the donor hides it, and for a subscription. A gift of subscriptions
    is {tier, quantity, receiver}: to the channel's viewers, or to the receiver."""
    profile, extras = parsed(entry.get("profile")), parsed(entry.get("extras"))
    emojis = extras.get("emojis")
    emotes = []

    def emote(match):
        url = emojis.get(match.group(1)) if isinstance(emojis, dict) else None
        if not isinstance(url, str):
            return ""
        emotes.append(url)
        return bubbles.EMOTE
    text = " ".join(EMOTICON.sub(emote, (entry.get("msg") or "").replace(bubbles.EMOTE, "")).split())
    gift = None
    if extras.get("giftType"):
        donation = True
        gift = {"tier": extras.get("giftTierName") or "", "quantity": extras.get("quantity") or 1,
                "receiver": extras.get("receiverNickname") or ""}
    if not text and not donation:
        return None
    return {"nick": profile.get("nickname") or "", "text": text, "emotes": emotes, "donation": donation,
            "amount": extras.get("payAmount") or 0 if donation else 0, "gift": gift}


class WebSocket:
    """Just enough of a WebSocket client (RFC 6455) for the chat: text frames
    over TLS, no extensions."""

    def __init__(self, host, path="/chat", port=443, timeout=IDLE, secure=True):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.buffer = b""
        # A text message in fragments, kept across a timeout between them.
        self.message = b""
        try:
            if secure:
                self.sock = ssl.create_default_context().wrap_socket(self.sock, server_hostname=host)
            key = base64.b64encode(os.urandom(16)).decode()
            self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\n"
                               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
                              .encode())
            head = self.read_until(b"\r\n\r\n")
            if not head.startswith((b"HTTP/1.1 101", b"HTTP/1.0 101")):
                raise OSError("no WebSocket upgrade: " + head.split(b"\r\n", 1)[0].decode("latin-1"))
        except BaseException:
            self.sock.close()
            raise

    def read_until(self, end):
        while end not in self.buffer:
            self.fill()
        head, self.buffer = self.buffer.split(end, 1)
        return head

    def fill(self):
        chunk = self.sock.recv(65536)
        if not chunk:
            raise EOFError("closed")
        self.buffer += chunk

    def read(self, size):
        while len(self.buffer) < size:
            self.fill()
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        self.taken += data
        return data

    def send(self, text, opcode=1):
        """A client frame must be masked."""
        data = text.encode() if isinstance(text, str) else text
        size = len(data)
        if size < 126:
            head = struct.pack("!BB", 0x80 | opcode, 0x80 | size)
        elif size < 65536:
            head = struct.pack("!BBH", 0x80 | opcode, 0x80 | 126, size)
        else:
            head = struct.pack("!BBQ", 0x80 | opcode, 0x80 | 127, size)
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        """The next text message; EOFError once closed. socket.timeout when
        the server says nothing for the timeout."""
        while True:
            self.taken = b""
            try:
                first, second, data = self.frame()
            except socket.timeout:
                # Keep a frame cut short for the next recv.
                self.buffer = self.taken + self.buffer
                raise
            opcode = first & 0x0F
            if opcode == 8:
                raise EOFError("closed")
            if opcode == 9:
                self.send(data, opcode=10)
                continue
            if opcode in (0, 1, 2):
                self.message += data
                if first & 0x80:
                    message, self.message = self.message, b""
                    return message.decode("utf-8", "replace")

    def frame(self):
        """One frame: its first two bytes and its unmasked payload."""
        first, second = self.read(2)
        size = second & 0x7F
        if size == 126:
            size = struct.unpack("!H", self.read(2))[0]
        elif size == 127:
            size = struct.unpack("!Q", self.read(8))[0]
        mask = self.read(4) if second & 0x80 else None
        data = self.read(size)
        if mask:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        return first, second, data

    def close(self):
        """Also wakes a recv waiting in another thread."""
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


class Chat:
    """One live's chat. Iterate for its messages (message_item); close() from
    another thread ends the iteration."""

    def __init__(self, chat_channel_id, token, connect=None):
        self.cid = chat_channel_id
        self.ws = (connect or WebSocket)(server(chat_channel_id))
        try:
            self.send({"cmd": CONNECT, "tid": 1,
                       "bdy": {"uid": None, "devType": 2001, "accTkn": token, "auth": "READ"}})
        except BaseException:
            self.ws.close()
            raise

    def send(self, command):
        self.ws.send(json.dumps(dict({"ver": "2", "svcid": "game", "cid": self.cid}, **command)))

    def __iter__(self):
        """Ends when the server closes, the connection drops (no answer to a
        ping within IDLE, too), or close()."""
        pinged = False
        while True:
            try:
                raw = self.ws.recv()
                pinged = False
            except socket.timeout:
                if pinged:
                    return
                pinged = self.reply({"cmd": PING})
                if not pinged:
                    return
                continue
            # ValueError: an SSL socket closed by close() meanwhile.
            except (EOFError, OSError, ValueError):
                return
            try:
                command = json.loads(raw)
            except ValueError:
                continue
            cmd = command.get("cmd")
            if cmd == PING:
                if not self.reply({"cmd": PONG}):
                    return
            elif cmd in (CHAT, DONATION):
                for entry in command.get("bdy") or []:
                    item = message_item(entry, cmd == DONATION)
                    if item:
                        yield item

    def reply(self, command):
        """Whether it went out."""
        try:
            self.send(command)
            return True
        except (OSError, ValueError):
            return False

    def close(self):
        self.ws.close()
