"""The live chat over the video, as KakaoTalk-like bubbles on one side of
the screen.

The controls go onto Kodi's full-screen video window itself rather than into
a dialog of their own: a dialog would take the remote's keys from the player.
"""

import collections
import os
import threading

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

import bubbles
import chat
import chzzk

FULLSCREEN_VIDEO = 12005
# Of the window's width and height (the skin's coordinates).
WIDTH = 0.27
MARGIN = 0.03
# Skin fonts and their sizes in the Arial set (needed for Korean), which uses
# Kodi's own arial.ttf: the bubbles are measured with that file.
FONT, FONT_SIZE = "font13", 26
NICK_FONT, NICK_SIZE = "font12", 23
FONT_FILE = "special://xbmc/media/Fonts/arial.ttf"
RADIUS = 14
TAIL_OUT, TAIL_HEIGHT = 8, 16
# Kodi draws Hangul this far below the middle of its line (measured on the Vero V).
TEXT_RAISE = 4
BUBBLE = "FFFFFFFF"
DONATION = "FFFEE500"
TEXT = "FF191919"
NICK = "FFFFFFFF"
SHADOW = "C0000000"
# Bubbles kept: more than fit on the screen.
SLOTS = 20
RETRY = 10



class Slot:
    """The controls of one bubble: a rounded rectangle (two rectangles and
    four circles, as Python's images cannot keep their corners unstretched),
    the tail, the text, and the nickname over a shadow."""

    def __init__(self, media):
        def image(name):
            return xbmcgui.ControlImage(0, 0, 1, 1, os.path.join(media, name), colorDiffuse=BUBBLE)
        self.circles = [image("circle.png") for _ in range(4)]
        self.rects = [image("white.png") for _ in range(2)]
        self.tail = image("tail.png")
        self.text = xbmcgui.ControlTextBox(0, 0, 1, 1, font=FONT, textColor=TEXT)
        self.shadow = xbmcgui.ControlLabel(0, 0, 1, 1, "", font=NICK_FONT, textColor=SHADOW)
        self.nick = xbmcgui.ControlLabel(0, 0, 1, 1, "", font=NICK_FONT, textColor=NICK)

    def controls(self):
        return self.circles + self.rects + [self.tail, self.text, self.shadow, self.nick]

    def hide(self):
        for control in self.controls():
            control.setVisible(False)

    def show(self, x, placed, width):
        message, lines, y, w, h, nick_y = placed
        color = DONATION if message["donation"] else BUBBLE
        d = 2 * RADIUS
        boxes = [(x, y, d, d), (x + w - d, y, d, d), (x, y + h - d, d, d), (x + w - d, y + h - d, d, d),
                 (x + RADIUS, y, w - d, h), (x, y + RADIUS, w, h - d)]
        for control, (bx, by, bw, bh) in zip(self.circles + self.rects, boxes):
            place(control, bx, by, bw, bh)
            control.setColorDiffuse(color)
        place(self.tail, x - TAIL_OUT, y, TAIL_OUT + RADIUS, TAIL_HEIGHT)
        self.tail.setColorDiffuse(color)
        place(self.text, x + bubbles.PADDING_X, y + bubbles.padding_y(message) - TEXT_RAISE, w - 2 * bubbles.PADDING_X, h)
        text = "[CR]".join(lines)
        self.text.setText(f"[B]{text}[/B]" if message["donation"] else text)
        for control in self.circles + self.rects + [self.tail, self.text]:
            control.setVisible(True)
        named = nick_y is not None
        if named:
            nick = message["nick"] + (" ♥" if message["donation"] else "")
            for control, dx in ((self.shadow, 2), (self.nick, 0)):
                place(control, x + 4 + dx, nick_y - TEXT_RAISE + dx, width, NICK_SIZE + 8)
                control.setLabel(nick)
        self.shadow.setVisible(named)
        self.nick.setVisible(named)


def place(control, x, y, w, h):
    control.setPosition(int(x), int(y))
    control.setWidth(int(w))
    control.setHeight(int(h))


class Overlay(threading.Thread):
    """Shows the chat of the channel's live until stop(), on the left or
    right, with the nicknames or without."""

    def __init__(self, client, channel_id, left=False, nicknames=True):
        super().__init__(daemon=True)
        self.client = client
        self.channel_id = channel_id
        self.options = (left, nicknames)
        self.stopped = threading.Event()
        self.chat = None
        self.messages = collections.deque(maxlen=SLOTS)

    def run(self):
        left, nicknames = self.options
        window = xbmcgui.Window(FULLSCREEN_VIDEO)
        screen_w, screen_h = window.getWidth(), window.getHeight()
        self.width = int(screen_w * WIDTH)
        margin_x, margin_y = int(screen_w * MARGIN), int(screen_h * MARGIN)
        self.x = margin_x + TAIL_OUT if left else screen_w - margin_x - self.width
        self.top, self.bottom = margin_y, screen_h - margin_y
        font = xbmcvfs.File(FONT_FILE)
        data = bytes(font.readBytes())
        font.close()
        self.font = bubbles.Font(data, FONT_SIZE)
        self.bold_font = bubbles.Font(data, FONT_SIZE, bold=True)
        self.nick_font = bubbles.Font(data, NICK_SIZE) if nicknames else None
        # Kodi reads an updated add-on's new strings only when it starts again.
        addon = xbmcaddon.Addon()
        self.amount_text = addon.getLocalizedString(32059) or "%s"
        self.gift_text = addon.getLocalizedString(32060) or "%s x %s"
        self.gift_to_text = addon.getLocalizedString(32061) or "%s > %s"
        media = os.path.join(xbmcaddon.Addon().getAddonInfo("path"), "resources", "media")
        self.slots = [Slot(media) for _ in range(SLOTS)]
        controls = [control for slot in self.slots for control in slot.controls()]
        window.addControls(controls)
        try:
            for slot in self.slots:
                slot.hide()
            while not self.stopped.is_set():
                self.follow()
                self.stopped.wait(RETRY)
        finally:
            window.removeControls(controls)

    def follow(self):
        """Shows the chat until it ends or stop()."""
        try:
            status = self.client.live_status(self.channel_id)
            if not status["live"] or not status["chat_channel_id"]:
                return
            token = self.client.chat_token(status["chat_channel_id"])
            self.chat = chat.Chat(status["chat_channel_id"], token)
        except (chzzk.ChzzkError, OSError, EOFError) as error:
            xbmc.log(f"plugin.video.chzzk: chat: {error!r}", xbmc.LOGWARNING)
            return
        if self.stopped.is_set():
            # stop() came while joining, before there was a chat to close.
            self.chat.close()
            return
        try:
            for message in self.chat:
                if self.stopped.is_set():
                    break
                self.messages.append(dict(message, nick=bubbles.plain(message["nick"]),
                                          text=bubbles.plain(message["text"]),
                                          head=bubbles.plain(self.head(message))))
                self.draw()
        except Exception as error:
            # Kodi or the chat failed: try again after the wait, not never.
            xbmc.log(f"plugin.video.chzzk: chat: {error!r}", xbmc.LOGERROR)
        finally:
            self.chat.close()

    def head(self, message):
        """The first line of a donation: what was given."""
        gift = message["gift"]
        if gift and gift["receiver"]:
            return self.gift_to_text % (gift["tier"], gift["receiver"])
        if gift:
            return self.gift_text % (gift["tier"], gift["quantity"])
        return self.amount_text % f"{message['amount']:,}" if message["amount"] else ""

    def draw(self):
        placed = bubbles.stack(list(self.messages), self.font, self.bold_font, self.nick_font, self.width,
                               self.top, self.bottom)
        for slot, bubble in zip(self.slots, placed):
            slot.show(self.x, bubble, self.width)
        for slot in self.slots[len(placed):]:
            slot.hide()

    def stop(self):
        self.stopped.set()
        if self.chat:
            self.chat.close()
