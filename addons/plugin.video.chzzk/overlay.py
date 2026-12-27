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
import emotes

FULLSCREEN_VIDEO = 12005
# Of the window's width and height (the skin's coordinates).
WIDTH = 0.27
MARGIN = 0.03
# Skin fonts and their sizes in the Arial set (needed for Korean), which uses
# Kodi's own arial.ttf: the bubbles are measured with that file.
FONT, FONT_SIZE = "font13", 26
NICK_FONT, NICK_SIZE = "font12", 23
FONT_FILE = "special://xbmc/media/Fonts/arial.ttf"
EMOTES = "special://temp/plugin.video.chzzk/"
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
# Seconds for Kodi to have drawn a few frames.
FRAMES = 0.1



class Slot:
    """The controls of one bubble: a rounded rectangle (two rectangles and
    four circles, as Python's images cannot keep their corners unstretched),
    the tail, the text, the nickname over a shadow, and the emoticons."""

    def __init__(self, window, media):
        def image(name):
            return xbmcgui.ControlImage(-1, -1, 1, 1, os.path.join(media, name), colorDiffuse=BUBBLE)
        self.window = window
        self.circles = [image("circle.png") for _ in range(4)]
        self.rects = [image("white.png") for _ in range(2)]
        self.tail = image("tail.png")
        self.text = xbmcgui.ControlTextBox(0, 0, 1, 1, font=FONT, textColor=TEXT)
        self.shadow = xbmcgui.ControlLabel(0, 0, 1, 1, "", font=NICK_FONT, textColor=SHADOW)
        self.nick = xbmcgui.ControlLabel(0, 0, 1, 1, "", font=NICK_FONT, textColor=NICK)
        # Made as messages need them, and kept for the next ones.
        self.emotes = []
        self.places = []
        self.message = None
        self.shown = False

    def controls(self):
        return self.circles + self.rects + [self.tail, self.text, self.shadow, self.nick] + self.emotes

    def hide(self):
        self.message = None
        self.shown = False
        for control in self.controls():
            control.setVisible(False)

    def show(self, x, placed):
        """Puts the bubble, filled with its message, in its place."""
        message, _, y, w, h, nick_y = placed
        d = 2 * RADIUS
        corners = [(x, y), (x + w - d, y), (x, y + h - d), (x + w - d, y + h - d), (x + RADIUS, y), (x, y + RADIUS)]
        for control, (cx, cy) in zip(self.circles + self.rects, corners):
            move(control, cx, cy)
        move(self.tail, x - TAIL_OUT, y)
        text_x, text_y = x + bubbles.PADDING_X, y + bubbles.padding_y(message)
        move(self.text, text_x, text_y - TEXT_RAISE)
        for control, (ex, ey) in zip(self.emotes, self.places):
            move(control, text_x + ex, text_y + ey)
        if nick_y is not None:
            for control, dx in ((self.shadow, 2), (self.nick, 0)):
                move(control, x + 4 + dx, nick_y - TEXT_RAISE + dx)
        if not self.shown:
            self.shown = True
            named = [self.shadow, self.nick] if nick_y is not None else []
            for control in self.circles + self.rects + [self.tail, self.text] + named + self.emotes[:len(self.places)]:
                control.setVisible(True)

    def fill(self, placed, width, font):
        """Gives the hidden bubble its message. Kodi takes a new text later than
        a new size or place, so a bubble keeps its message and then only moves."""
        message, lines, _, w, h, nick_y = placed
        self.message = message
        color = DONATION if message["donation"] else BUBBLE
        lines, self.places = bubbles.emote_places(lines, font)
        for control in self.rects + self.circles + [self.tail]:
            control.setColorDiffuse(color)
        d = 2 * RADIUS
        for control in self.circles:
            resize(control, d, d)
        resize(self.rects[0], w - d, h)
        resize(self.rects[1], w, h - d)
        resize(self.tail, TAIL_OUT + RADIUS, TAIL_HEIGHT)
        # Into the padding on the right: Kodi would break again a line that comes
        # out wider than measured.
        resize(self.text, w - bubbles.PADDING_X, h)
        text = "[CR]".join(lines)
        self.text.setText(f"[B]{text}[/B]" if message["donation"] else text)
        if nick_y is not None:
            nick = message["nick"] + (" ♥" if message["donation"] else "")
            for control in (self.shadow, self.nick):
                resize(control, width, NICK_SIZE + 8)
                control.setLabel(nick)
        for control, path in zip(self.emotes, message["emotes"]):
            control.setImage(path, False)
        size = font.line_height
        more = [xbmcgui.ControlImage(0, -size, size, size, path) for path in message["emotes"][len(self.emotes):]]
        if more:
            self.window.addControls(more)
            self.emotes += more
            for control in more:
                control.setVisible(False)


def move(control, x, y):
    control.setPosition(int(x), int(y))


def resize(control, w, h):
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
        self.emotes = emotes.Emotes(xbmcvfs.translatePath(EMOTES))
        # In the order of the messages, newest first.
        self.slots = collections.deque(Slot(window, media) for _ in range(SLOTS))
        window.addControls([control for slot in self.slots for control in slot.controls()])
        try:
            for slot in self.slots:
                slot.hide()
            while not self.stopped.is_set():
                self.follow()
                self.stopped.wait(RETRY)
        finally:
            # Kodi redraws where a control was hidden, but not where one was
            # removed: the bubbles would stay on the screen.
            for slot in self.slots:
                slot.hide()
            xbmc.sleep(int(FRAMES * 1000))
            window.removeControls([control for slot in self.slots for control in slot.controls()])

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
                message = self.emotes.resolve(message)
                if not message:
                    continue
                self.messages.append(dict(message, nick=bubbles.plain(message["nick"]),
                                          text=bubbles.plain(message["text"]),
                                          head=bubbles.plain(self.head(message))))
                # The oldest one's bubble becomes the new one's.
                self.slots.rotate(1)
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
        new = [(slot, bubble) for slot, bubble in zip(self.slots, placed) if slot.message is not bubble[0]]
        for slot, bubble in new:
            slot.hide()
            slot.fill(bubble, self.width, self.bold_font if bubble[0]["donation"] else self.font)
        if new:
            # For the text to be there when the bubble shows.
            self.stopped.wait(FRAMES)
        for slot, bubble in zip(self.slots, placed):
            slot.show(self.x, bubble)
        for slot in list(self.slots)[len(placed):]:
            if slot.message:
                slot.hide()

    def stop(self):
        self.stopped.set()
        if self.chat:
            self.chat.close()
