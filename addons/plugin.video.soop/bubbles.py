"""Where the chat bubbles go, without Kodi.

Kodi's Python cannot measure text, so a bubble's size comes from the font
file itself: the advance widths (hmtx) of the characters (cmap), the way
Kodi's FreeType lays them out at the font's size.
"""

import bisect
import math
import re
import struct

# Kodi's label formatting; a chatter's would break the lines or the colours.
KODI_TAG = re.compile(r"\[(?=/?(?:B|I|LIGHT|UPPERCASE|LOWERCASE|CAPITALIZE|COLOR|TABS|CR)\b)", re.IGNORECASE)

# Stands for an emoticon in a text: a private-use character, as wide as its
# picture, which goes over no-break spaces.
EMOTE = "\ue000"
BLANK = "\u00a0"


def plain(text):
    """The text with Kodi's tags shown as typed (behind a full-width bracket)."""
    return KODI_TAG.sub("\uff3b", text)


class Font:
    """A TrueType font's horizontal metrics, in pixels at a size."""

    def __init__(self, data, size, bold=False):
        tables = {}
        for i in range(struct.unpack(">H", data[4:6])[0]):
            entry = data[12 + 16 * i:28 + 16 * i]
            tables[entry[:4].decode("latin-1")] = struct.unpack(">I", entry[8:12])[0]
        head, hhea, hmtx = tables["head"], tables["hhea"], tables["hmtx"]
        units = struct.unpack(">H", data[head + 18:head + 20])[0]
        ascender, descender = struct.unpack(">hh", data[hhea + 4:hhea + 8])
        metrics = struct.unpack(">H", data[hhea + 34:hhea + 36])[0]
        self.scale = size / units
        # Kodi makes [B] by widening every glyph by a 24th of the size.
        self.extra = size / 24 if bold else 0
        # As Kodi spaces the lines of a text box (30 px for Arial at 26, measured).
        self.line_height = int((ascender - descender) * self.scale)
        self.advances = struct.unpack(f">{metrics * 2}H", data[hmtx:hmtx + metrics * 4])[::2]
        self.glyphs = cmap(data, tables["cmap"])
        self.cache = {}
        self.gap = BLANK * math.ceil(self.line_height / self.width(BLANK))
        self.cache[EMOTE] = self.width(self.gap)

    def width(self, text):
        total = 0
        for char in text:
            if char not in self.cache:
                glyph = self.glyphs.get(ord(char), 0)
                self.cache[char] = self.advances[min(glyph, len(self.advances) - 1)] * self.scale + self.extra
            total += self.cache[char]
        return total


def cmap(data, offset):
    """Code point → glyph, from the Unicode BMP table (format 4)."""
    for i in range(struct.unpack(">H", data[offset + 2:offset + 4])[0]):
        platform, encoding, start = struct.unpack(">HHI", data[offset + 4 + 8 * i:offset + 12 + 8 * i])
        table = offset + start
        if (platform, encoding) in ((3, 1), (0, 3)) and struct.unpack(">H", data[table:table + 2])[0] == 4:
            return Format4(data, table)
    return {}


class Format4:
    """Looked up a character at a time: the whole table is tens of thousands."""

    def __init__(self, data, table):
        segments = struct.unpack(">H", data[table + 6:table + 8])[0] // 2

        def array(start):
            return struct.unpack(f">{segments}H", data[start:start + segments * 2])
        self.data = data
        self.ends = array(table + 14)
        self.starts = array(table + 16 + segments * 2)
        self.deltas = array(table + 16 + segments * 4)
        self.range_at = table + 16 + segments * 6
        self.ranges = array(self.range_at)

    def get(self, code, default=0):
        i = bisect.bisect_left(self.ends, code)
        if i == len(self.ends) or code < self.starts[i]:
            return default
        if not self.ranges[i]:
            return (code + self.deltas[i]) & 0xFFFF
        at = self.range_at + 2 * i + self.ranges[i] + 2 * (code - self.starts[i])
        glyph = struct.unpack(">H", self.data[at:at + 2])[0]
        return (glyph + self.deltas[i]) & 0xFFFF if glyph else default


def wrap(text, font, width):
    """The text in lines no wider than width: broken at spaces, or inside a
    word longer than a line."""
    lines = []
    line = ""
    for word in text.split(" "):
        candidate = f"{line} {word}" if line else word
        if font.width(candidate) <= width:
            line = candidate
            continue
        if font.width(word) <= width:
            if line:
                lines.append(line)
            line = word
            continue
        # Longer than a line: it starts where the line is.
        line = f"{line} " if line else ""
        for char in word:
            if line.strip() and font.width(line + char) > width:
                lines.append(line.rstrip())
                line = ""
            line += char
    lines.append(line)
    return lines


def emote_places(lines, font):
    """The lines with room for the emoticons, and where each one's square of a
    line's height goes: [(x, y)] from the text's corner."""
    places = []
    for i, line in enumerate(lines):
        for at, char in enumerate(line):
            if char == EMOTE:
                x = font.width(line[:at]) + (font.width(EMOTE) - font.line_height) / 2
                places.append((x, i * font.line_height))
    return [line.replace(EMOTE, font.gap) for line in lines], places


# Pixels, in the skin's coordinates.
PADDING_X, PADDING_Y = 14, 8
DONATION_PADDING_Y = 14
GAP = 10
NICK_GAP = 2
# Over the measured width: Kodi places glyphs on whole pixels.
SLACK = 6


def padding_y(message):
    return DONATION_PADDING_Y if message["donation"] else PADDING_Y


def stack(messages, font, bold_font, nick_font, width, top, bottom):
    """Where the latest messages go, newest at the bottom, as many as fit
    between top and bottom: [(message, lines, bubble y, w, h, nick y or None)],
    newest first. A donation is in bold_font, under its "head" line if it has
    one. nick_font None leaves out the nicknames."""
    placed = []
    y = bottom
    for message in reversed(messages):
        text_font = bold_font if message["donation"] else font
        lines = []
        for part in filter(None, (message.get("head"), message["text"])):
            lines += wrap(part, text_font, width - 2 * PADDING_X - SLACK)
        lines = lines or [""]
        w = int(max(text_font.width(line) for line in lines)) + SLACK + 2 * PADDING_X
        h = len(lines) * font.line_height + 2 * padding_y(message)
        bubble_y = y - h
        nick_y = bubble_y - NICK_GAP - nick_font.line_height if nick_font and message["nick"] else None
        y = bubble_y if nick_y is None else nick_y
        if y < top:
            break
        placed.append((message, lines, bubble_y, w, h, nick_y))
        y -= GAP
    return placed
