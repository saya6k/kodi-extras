"""SOOP live chat, without Kodi: reads a live's chat as a guest.

A live's chat is a WebSocket session on the server that the live's channel
names (soop.Soop.channel). Like the API, it has no public documentation; this
follows what play.sooplive.com does: log in as a guest, join the live's chat
room, and take the chat packets.

A packet is ESC, TAB, a 4-digit type, the 6-digit size of its body, "00" and
the body, whose fields each follow a form feed.
"""

import base64
import os
import socket
import ssl
import struct
import time

PING, LOGIN, JOIN, CHAT = 0, 1, 2, 5
START, FIELD = b"\x1b\t", "\f"
HEADER = 14
# A guest's login: no ticket, and the flag the web client sends.
GUEST = FIELD * 3 + "16" + FIELD
# The fields of a chat packet.
TEXT, NICK = 1, 6
CONNECT_TIMEOUT = 10
# How long a recv waits before looking whether stop() came.
WAIT = 1
# The server drops a session that says nothing, however much it sends itself.
PING_EVERY = 60
SILENCE = 150


def packet(kind, body):
    data = body.encode()
    return START + f"{kind:04d}{len(data):06d}00".encode() + data


def packets(data):
    """The (type, fields) of each packet in a message."""
    while data.startswith(START) and len(data) >= HEADER:
        # Not int alone, which takes a sign: a negative size would never end.
        if not data[2:12].isdigit():
            return
        kind, size = int(data[2:6]), int(data[6:12])
        yield kind, data[HEADER:HEADER + size].decode("utf-8", "replace").split(FIELD)
        data = data[HEADER + size:]


def message_item(fields):
    """A chat as the overlay shows it, or None for one with nothing to show."""
    if len(fields) <= NICK:
        return None
    text = " ".join(fields[TEXT].split())
    # The donation key: bubbles.py is the CHZZK add-on's.
    return {"nick": fields[NICK], "text": text, "donation": False} if text else None


class WebSocket:
    """Just enough of a WebSocket client (RFC 6455) for the chat: over TLS,
    no extensions."""

    def __init__(self, host, path, port, secure=True):
        self.sock = socket.create_connection((host, port), timeout=CONNECT_TIMEOUT)
        self.buffer = b""
        # A message in fragments, kept across a timeout between them.
        self.message = b""
        try:
            if secure:
                self.sock = ssl.create_default_context().wrap_socket(self.sock, server_hostname=host)
            key = base64.b64encode(os.urandom(16)).decode()
            self.sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\n"
                               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                               "Sec-WebSocket-Protocol: chat\r\nOrigin: https://play.sooplive.com\r\n\r\n")
                              .encode())
            head = self.read_until(b"\r\n\r\n")
            if not head.startswith((b"HTTP/1.1 101", b"HTTP/1.0 101")):
                raise OSError("no WebSocket upgrade: " + head.split(b"\r\n", 1)[0].decode("latin-1"))
            self.sock.settimeout(WAIT)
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

    def send(self, data, opcode=2):
        """A client frame must be masked."""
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
        """The next message; EOFError once closed. socket.timeout when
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
                    return message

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
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


class Chat:
    """One live's chat. Iterate for its messages (message_item); stop() from
    another thread ends the iteration."""

    def __init__(self, channel, connect=WebSocket, clock=time.monotonic):
        self.room = channel["CHATNO"]
        self.clock = clock
        # The port named is the plain one; TLS is on the next.
        self.ws = connect(channel["CHDOMAIN"], f"/Websocket/{channel['BJID']}", int(channel["CHPT"]) + 1)
        self.stopped = False
        self.pinged = clock()
        try:
            self.ws.send(packet(LOGIN, GUEST))
        except BaseException:
            self.ws.close()
            raise

    def __iter__(self):
        """Ends when the server closes, the connection drops, or stop()."""
        heard = self.clock()
        while not self.stopped:
            try:
                if self.clock() - self.pinged >= PING_EVERY:
                    self.pinged = self.clock()
                    self.ws.send(packet(PING, FIELD))
                data = self.ws.recv()
                heard = self.clock()
            except socket.timeout:
                # Not even an answer to a ping.
                if self.clock() - heard > SILENCE:
                    return
                continue
            except (EOFError, OSError):
                return
            for kind, fields in packets(data):
                if kind == LOGIN:
                    try:
                        self.ws.send(packet(JOIN, FIELD + self.room + FIELD * 5))
                    except OSError:
                        return
                elif kind == CHAT:
                    item = message_item(fields)
                    if item:
                        yield item

    def stop(self):
        """Only a flag: the socket is not to be closed under another thread's recv."""
        self.stopped = True

    def close(self):
        self.ws.close()
