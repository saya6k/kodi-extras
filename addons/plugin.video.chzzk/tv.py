"""CHZZK channels for Kodi's Live TV, without Kodi: an M3U playlist and an
XMLTV guide that the IPTV Simple PVR client (pvr.iptvsimple) reads.

The channels are the followed ones with the NID cookies, and without them
(or once they expire) the ones picked in the plugin. A channel plays through the plugin's play_live, so a channel
that is not live stays listed and shows as off air in the guide.
"""

import datetime
import json
import os
import re
import tempfile
from xml.sax import saxutils

import chzzk
import logos

PICKED = "tv_channels.json"
PLAYLIST = "channels.m3u"
GUIDE = "guide.xml"
PLAY_LIVE = "plugin://plugin.video.chzzk/play_live?id="
PLAY_VIDEO = "plugin://plugin.video.chzzk/play_video?no="
WEB_LINK = re.compile(r"https?://(?:www\.|m\.)?chzzk\.naver\.com/(?:live/([0-9a-f]{32})|video/([0-9]+))/?(?:[?#].*)?", re.I)
# A live has no announced end: its programme runs this far past each refresh.
AHEAD = datetime.timedelta(hours=1)
KST = datetime.timezone(datetime.timedelta(hours=9))
# Characters XML 1.0 does not allow, which a live title could still carry.
NOT_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def plugin_url(link):
    """The plugin's URL for a live's or a video's chzzk.naver.com link, or None."""
    match = WEB_LINK.fullmatch(link)
    if not match:
        return None
    channel_id, video_no = match.groups()
    return PLAY_LIVE + channel_id.lower() if channel_id else PLAY_VIDEO + video_no


def load_picked(folder):
    """The channels picked for Live TV: [{channel_id, channel_name, channel_image}]."""
    try:
        with open(os.path.join(folder, PICKED), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def save_picked(folder, channels):
    write(folder, PICKED, json.dumps(channels, ensure_ascii=False, indent=1))


def pick(folder, channel):
    channels = [c for c in load_picked(folder) if c["channel_id"] != channel["channel_id"]]
    save_picked(folder, channels + [channel])


def unpick(folder, channel_id):
    save_picked(folder, [c for c in load_picked(folder) if c["channel_id"] != channel_id])


def write(folder, name, text):
    """Whole or not at all: IPTV Simple may read while this writes, and the
    service and the plugin may write at once (each through its own temp file)."""
    os.makedirs(folder, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=folder, prefix=name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(temp, 0o644)
        os.replace(temp, os.path.join(folder, name))
    except BaseException:
        os.unlink(temp)
        raise


def channels(client, picked):
    """The followed channels (logged in) or else the picked ones, each with
    its live: {channel_id, channel_name, channel_image, live, title, category, open_date}.

    The followed list says which are live; picked ones are asked one by one."""
    found = None
    if client.logged_in:
        try:
            found = [dict(c, open_date="", thumbnail="") for c in client.followings()]
        except chzzk.ChzzkError as error:
            # Expired cookies fall back to the picked channels.
            if error.status != 401:
                raise
        if found:
            lives = client.following_lives()
            for channel in found:
                channel["thumbnail"] = lives.get(channel["channel_id"], {}).get("thumbnail", "")
    if found is None:
        found = [dict(c, live=True, thumbnail="") for c in picked]
    for channel in found:
        if channel["live"]:
            try:
                channel.update(client.live_status(channel["channel_id"]))
            except chzzk.ChzzkError as error:
                # A channel CHZZK refuses (deleted, say) shows off air; no answer
                # at all keeps the last files.
                if error.status is None:
                    raise
                channel.update(live=False)
    # The lives first, most watched first, then the rest in their own order:
    # Kodi (and Home Assistant's channel list, which follows it) keeps the
    # playlist's order.
    return sorted(found, key=lambda c: (not c["live"], -c.get("viewers", 0) if c["live"] else 0))


def one_line(text):
    return " ".join(text.splitlines())


def m3u_attribute(text):
    """IPTV Simple takes attribute values up to the next double quote, unescaped."""
    return '"' + one_line(text).replace('"', "'") + '"'


def playlist(channels, off_air_logos):
    """A live's logo is its thumbnail and one off air has a grey picture, to
    tell them apart."""
    lines = ["#EXTM3U"]
    for c in channels:
        if c["live"]:
            logo = c.get("thumbnail") or c["channel_image"]
        else:
            logo = off_air_logos.get(c["channel_image"], c["channel_image"])
        lines.append(f'#EXTINF:-1 tvg-id={m3u_attribute(c["channel_id"])} '
                     f'tvg-logo={m3u_attribute(logo)},{one_line(c["channel_name"])}')
        lines.append(PLAY_LIVE + chzzk.quote(c["channel_id"]))
    return "\n".join(lines) + "\n"


def xmltv_time(moment):
    return moment.strftime("%Y%m%d%H%M%S %z")


def opened(open_date, now):
    """When the live started, from CHZZK's KST time; now if unknown.

    Not strptime: in Kodi's embedded Python it fails after the first use in a
    long-running service."""
    match = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)", open_date)
    if not match:
        return now
    try:
        return datetime.datetime(*map(int, match.groups()), tzinfo=KST)
    except ValueError:
        return now


def escape(text):
    return saxutils.escape(NOT_XML.sub("", text))


def quoteattr(text):
    return saxutils.quoteattr(NOT_XML.sub("", text))


def guide(channels, off_air, now):
    """The XMLTV guide: each live as a programme from its start to an hour past
    now, and an off-air programme for the hour from now otherwise."""
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<tv>"]
    for c in channels:
        lines.append(f'  <channel id={quoteattr(c["channel_id"])}>'
                     f'<display-name>{escape(c["channel_name"])}</display-name></channel>')
    for c in channels:
        # min: a clock behind CHZZK's must not put the start after the stop.
        start = min(opened(c["open_date"], now), now) if c["live"] else now
        lines.append(f'  <programme start="{xmltv_time(start)}" stop="{xmltv_time(now + AHEAD)}" '
                     f'channel={quoteattr(c["channel_id"])}>')
        lines.append(f'    <title>{escape(c["title"] if c["live"] else off_air)}</title>')
        if c["live"] and c["category"]:
            lines.append(f'    <category>{escape(c["category"])}</category>')
        lines.append("  </programme>")
    lines.append("</tv>")
    return "\n".join(lines) + "\n"


def refresh(client, folder, off_air, now=None):
    """Writes the playlist and the guide into folder."""
    now = now or datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    found = channels(client, load_picked(folder))
    off_air_logos = logos.off_air(folder, [c["channel_image"] for c in found if not c["live"]])
    write(folder, PLAYLIST, playlist(found, off_air_logos))
    write(folder, GUIDE, guide(found, off_air, now))
