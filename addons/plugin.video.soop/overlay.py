"""The live chat over the video, as KakaoTalk-like bubbles on one side of
the screen.

The controls go onto Kodi's full-screen video window itself rather than into
a dialog of their own: a dialog would take the remote's keys from the player.
"""

import collections
import os
import threading
import time

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

import bubbles
import chat
import soop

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
    the tail, the text, and the nickname over a shadow."""

    def __init__(self, media):
        def image(name):
            return xbmcgui.ControlImage(-1, -1, 1, 1, os.path.join(media, name), colorDiffuse=BUBBLE)
        self.circles = [image("circle.png") for _ in range(4)]
        self.rects = [image("white.png") for _ in range(2)]
        self.tail = image("tail.png")
        self.text = xbmcgui.ControlTextBox(0, 0, 1, 1, font=FONT, textColor=TEXT)
        self.shadow = xbmcgui.ControlLabel(0, 0, 1, 1, "", font=NICK_FONT, textColor=SHADOW)
        self.nick = xbmcgui.ControlLabel(0, 0, 1, 1, "", font=NICK_FONT, textColor=NICK)
        self.message = None
        self.shown = False

    def controls(self):
        return self.circles + self.rects + [self.tail, self.text, self.shadow, self.nick]

    def hide(self):
        self.message = None
        self.shown = False
        for control in self.controls():
            control.setVisible(False)

    def show(self, x, placed):
        """Puts the bubble, filled with its message, in its place."""
        _, _, y, w, h, nick_y = placed
        d = 2 * RADIUS
        corners = [(x, y), (x + w - d, y), (x, y + h - d), (x + w - d, y + h - d), (x + RADIUS, y), (x, y + RADIUS)]
        for control, (cx, cy) in zip(self.circles + self.rects, corners):
            move(control, cx, cy)
        move(self.tail, x - TAIL_OUT, y)
        move(self.text, x + bubbles.PADDING_X, y + bubbles.PADDING_Y - TEXT_RAISE)
        if nick_y is not None:
            for control, dx in ((self.shadow, 2), (self.nick, 0)):
                move(control, x + 4 + dx, nick_y - TEXT_RAISE + dx)
        if not self.shown:
            self.shown = True
            named = [self.shadow, self.nick] if nick_y is not None else []
            for control in self.circles + self.rects + [self.tail, self.text] + named:
                control.setVisible(True)

    def fill(self, placed, width):
        """Gives the hidden bubble its message. Kodi takes a new text later than
        a new size or place, so a bubble keeps its message and then only moves."""
        message, lines, _, w, h, nick_y = placed
        self.message = message
        d = 2 * RADIUS
        for control in self.circles:
            resize(control, d, d)
        resize(self.rects[0], w - d, h)
        resize(self.rects[1], w, h - d)
        resize(self.tail, TAIL_OUT + RADIUS, TAIL_HEIGHT)
        # Into the padding on the right: Kodi would break again a line that comes
        # out wider than measured.
        resize(self.text, w - bubbles.PADDING_X, h)
        self.text.setText("[CR]".join(lines))
        if nick_y is not None:
            for control in (self.shadow, self.nick):
                resize(control, width, NICK_SIZE + 8)
                control.setLabel(message["nick"])


def move(control, x, y):
    control.setPosition(int(x), int(y))


def resize(control, w, h):
    control.setWidth(int(w))
    control.setHeight(int(h))


class Overlay(threading.Thread):
    """Shows the chat of the streamer's live until stop(), on the left or
    right, with the nicknames or without."""

    def __init__(self, client, user_id, left=False, nicknames=True):
        super().__init__(daemon=True)
        self.client = client
        self.user_id = user_id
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
        self.nick_font = bubbles.Font(data, NICK_SIZE) if nicknames else None
        media = os.path.join(xbmcaddon.Addon().getAddonInfo("path"), "resources", "media")
        # In the order of the messages, newest first.
        self.slots = collections.deque(Slot(media) for _ in range(SLOTS))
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
            # Not xbmc.sleep, which would run the service's callbacks on this thread.
            time.sleep(FRAMES)
            window.removeControls([control for slot in self.slots for control in slot.controls()])

    def follow(self):
        """Shows the chat until it ends or stop()."""
        try:
            self.chat = chat.Chat(self.client.channel(self.user_id))
        except (soop.SoopError, OSError, EOFError, KeyError, TypeError, ValueError) as error:
            xbmc.log(f"plugin.video.soop: chat: {error!r}", xbmc.LOGWARNING)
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
                                          text=bubbles.plain(message["text"])))
                # The oldest one's bubble becomes the new one's.
                self.slots.rotate(1)
                self.draw()
        except Exception as error:
            # Kodi or the chat failed: try again after the wait, not never.
            xbmc.log(f"plugin.video.soop: chat: {error!r}", xbmc.LOGERROR)
        finally:
            self.chat.close()

    def draw(self):
        placed = bubbles.stack(list(self.messages), self.font, self.font, self.nick_font, self.width,
                               self.top, self.bottom)
        new = [(slot, bubble) for slot, bubble in zip(self.slots, placed) if slot.message is not bubble[0]]
        for slot, bubble in new:
            slot.hide()
            slot.fill(bubble, self.width)
        # The wait is for the text to be there when the bubble shows.
        if new and self.stopped.wait(FRAMES):
            return
        for slot, bubble in zip(self.slots, placed):
            slot.show(self.x, bubble)
        for slot in list(self.slots)[len(placed):]:
            if slot.message:
                slot.hide()

    def stop(self):
        self.stopped.set()
        if self.chat:
            self.chat.stop()
