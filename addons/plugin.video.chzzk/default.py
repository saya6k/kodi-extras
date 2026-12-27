"""The plugin's folders and playback. Kodi calls it with the plugin URL
(plugin://plugin.video.chzzk/<route>?<query>), the folder handle and the query."""

import json
import sys
import urllib.parse

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

import chzzk
import hls
import tv

ADDON = xbmcaddon.Addon()
ROOT = f"plugin://{ADDON.getAddonInfo('id')}/"
HANDLE = int(sys.argv[1])
PROFILE = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
CHAT_PROPERTY = "plugin.video.chzzk.chat"
HLS_PROPERTY = "plugin.video.chzzk.hls"
WATCHED_COLOR = "FF00FFA3"  # CHZZK's green


def text(string_id):
    return ADDON.getLocalizedString(string_id)


def client():
    return chzzk.Chzzk(ADDON.getSetting("nid_aut"), ADDON.getSetting("nid_ses"))


def url(route, **query):
    return f"{ROOT}{route}" + (f"?{urllib.parse.urlencode(query)}" if query else "")


def folder(label, route, art=None, **query):
    item = xbmcgui.ListItem(label)
    if art:
        item.setArt(art)
    xbmcplugin.addDirectoryItem(HANDLE, url(route, **query), item, isFolder=True)


PICKED_IDS = None
FOLLOWED_IDS = None


def tv_menu(channel):
    """The menu entry that puts the channel in Live TV, or takes it out: with
    the cookies by following it on CHZZK, without by picking it here."""
    global PICKED_IDS, FOLLOWED_IDS
    api = client()
    if api.logged_in and FOLLOWED_IDS is None:
        try:
            FOLLOWED_IDS = {c["channel_id"] for c in api.followings()}
        except chzzk.ChzzkError:
            # Expired cookies: Live TV shows the picked channels, so pick.
            FOLLOWED_IDS = False
    if api.logged_in and FOLLOWED_IDS is not False:
        if channel["channel_id"] in FOLLOWED_IDS:
            return text(32056), f"RunPlugin({url('unfollow', id=channel['channel_id'])})"
        return text(32055), f"RunPlugin({url('follow', id=channel['channel_id'])})"
    if PICKED_IDS is None:
        PICKED_IDS = {c["channel_id"] for c in tv.load_picked(PROFILE)}
    if channel["channel_id"] in PICKED_IDS:
        return text(32051), f"RunPlugin({url('tv_remove', id=channel['channel_id'])})"
    return text(32050), f"RunPlugin({url('tv_add', id=channel['channel_id'], name=channel['channel_name'], image=channel['channel_image'])})"


def short_count(count):
    """A count as the web client shows a category's viewers: 2449 is 2.4K."""
    return f"{count / 1000:.1f}K" if count >= 1000 else str(count)


def adult_mark(item):
    return f"[19] {item}" if item else item


def add_live(live):
    label = live["channel_name"]
    if live["adult"]:
        label = adult_mark(label)
    item = xbmcgui.ListItem(f"{label} - {live['title']}")
    item.setArt({"thumb": live["thumbnail"] or live["channel_image"], "icon": live["channel_image"],
                 "fanart": live["thumbnail"]})
    tag = item.getVideoInfoTag()
    tag.setTitle(live["title"])
    tag.setPlot(f"{live['channel_name']}\n{live['category']}\n{text(32030) % live['viewers']}")
    tag.setGenres([live["category"]] if live["category"] else [])
    item.setProperty("IsPlayable", "true")
    item.addContextMenuItems([(text(32031), f"Container.Update({url('channel', id=live['channel_id'])})"),
                              tv_menu(live)])
    xbmcplugin.addDirectoryItem(HANDLE, url("play_live", id=live["channel_id"]), item, isFolder=False)


def add_channel(channel):
    label = channel["channel_name"]
    if channel.get("live"):
        label = f"[LIVE] {label}"
        if channel.get("title"):
            label = f"{label} - {channel['title']}"
        if channel.get("viewers"):
            label = f"{label} · {text(32030) % channel['viewers']}"
    item = xbmcgui.ListItem(label)
    item.setArt({"thumb": channel["channel_image"], "icon": channel["channel_image"]})
    plot = channel.get("title") or channel.get("description") or ""
    item.getVideoInfoTag().setPlot(plot)
    item.addContextMenuItems([tv_menu(channel)])
    xbmcplugin.addDirectoryItem(HANDLE, url("channel", id=channel["channel_id"]), item, isFolder=True)


def fill(label, percent):
    """Fills the label with colour up to the watched part, like a progress bar: a
    plugin cannot draw on the row itself, whose background is the skin's."""
    # At least a letter, and all of it only when watched to the end.
    cut = len(label) if percent == 100 else min(max(1, round(len(label) * percent / 100)), len(label) - 1)
    # The percentage first: skins cut a long label at its end.
    return f"[{percent}%] [COLOR {WATCHED_COLOR}]{label[:cut]}[/COLOR]{label[cut:]}"


def add_video(video):
    label = adult_mark(video["title"]) if video["adult"] else video["title"]
    if video["percent"]:
        label = fill(label, video["percent"])
    item = xbmcgui.ListItem(label)
    item.setArt({"thumb": video["thumbnail"], "fanart": video["thumbnail"]})
    tag = item.getVideoInfoTag()
    tag.setTitle(video["title"])
    tag.setDuration(int(video["duration"]))
    tag.setPremiered(video["date"])
    if video["percent"] == 100:
        tag.setPlaycount(1)
    elif video["percent"]:
        # Kodi offers to resume there, and the skin marks the video as started.
        tag.setResumePoint(video["watched"], video["duration"])
    tag.setGenres([video["category"]] if video["category"] else [])
    item.setProperty("IsPlayable", "true")
    xbmcplugin.addDirectoryItem(HANDLE, url("play_video", no=video["video_no"]), item, isFolder=False)


def next_page(route, **query):
    folder(f"[{text(32032)}]", route, **query)


def end(content="videos"):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE)


def root(_query):
    folder(text(32010), "popular")
    # Kodi reads an updated add-on's new strings only when it starts again.
    folder(text(32015) or "Popular categories", "popular_categories")
    folder(text(32011), "search_lives")
    folder(text(32012), "search_channels")
    if client().logged_in:
        folder(text(32013), "followings")
        folder(text(32014), "categories")
    end("files")


def popular(query):
    cursor = json.loads(query["cursor"]) if "cursor" in query else None
    lives, next_cursor = client().popular_lives(cursor)
    for live in lives:
        add_live(live)
    if next_cursor:
        next_page("popular", cursor=json.dumps(next_cursor))
    end()


def ask_keyword(query):
    if query.get("keyword"):
        return query["keyword"]
    return xbmcgui.Dialog().input(text(32033))


def search_lives(query):
    keyword = ask_keyword(query)
    if not keyword:
        return end()
    lives, offset = client().search_lives(keyword, int(query.get("offset", 0)))
    for live in lives:
        add_live(live)
    if offset:
        next_page("search_lives", keyword=keyword, offset=offset)
    end()


def search_channels(query):
    keyword = ask_keyword(query)
    if not keyword:
        return end()
    channels, offset = client().search_channels(keyword, int(query.get("offset", 0)))
    for channel in channels:
        add_channel(channel)
    if offset:
        next_page("search_channels", keyword=keyword, offset=offset)
    end("files")


def followings(_query):
    channels = client().followings()
    # The web client's default: the lives by viewers, then the rest in follow order.
    for channel in sorted(channels, key=lambda c: (not c["live"], -c["viewers"] if c["live"] else 0)):
        add_channel(channel)
    end("files")


def add_category(category):
    item = xbmcgui.ListItem(f"{category['name']} ({category['lives']}) · {text(32030) % short_count(category['viewers'])}")
    item.setArt({"thumb": category["poster"], "poster": category["poster"]})
    xbmcplugin.addDirectoryItem(HANDLE, url("category", type=category["type"], id=category["id"]), item, isFolder=True)


def popular_categories(query):
    cursor = json.loads(query["cursor"]) if "cursor" in query else None
    found, next_cursor = client().popular_categories(cursor)
    for category in found:
        add_category(category)
    if next_cursor:
        next_page("popular_categories", cursor=json.dumps(next_cursor))
    end("files")


def categories(_query):
    for category in sorted(client().following_categories(), key=lambda c: -c["viewers"]):
        add_category(category)
    end("files")


def category(query):
    cursor = json.loads(query["cursor"]) if "cursor" in query else None
    lives, next_cursor = client().category_lives(query["type"], query["id"], cursor)
    for live in lives:
        add_live(live)
    if next_cursor:
        next_page("category", type=query["type"], id=query["id"], cursor=json.dumps(next_cursor))
    end()


def channel(query):
    channel_id = query["id"]
    api = client()
    page = int(query.get("page", 0))
    if page == 0:
        info = api.channel(channel_id)
        if info["live"]:
            item = xbmcgui.ListItem(f"[LIVE] {info['channel_name']}")
            item.setArt({"thumb": info["channel_image"], "icon": info["channel_image"]})
            item.setProperty("IsPlayable", "true")
            item.addContextMenuItems([tv_menu(info)])
            xbmcplugin.addDirectoryItem(HANDLE, url("play_live", id=channel_id), item, isFolder=False)
    videos, more = api.channel_videos(channel_id, page)
    for video in videos:
        add_video(video)
    if more:
        next_page("channel", id=channel_id, page=page + 1)
    end()


def play(stream, live=False):
    info = stream.info
    # Remotes such as Home Assistant see only the label and the thumbnail
    # (Player.GetItem leaves out the info tag of a plugin's item): the label
    # names the streamer too, as the lists do. Without it they show "play_live".
    label = f"{info['channel_name']} - {info['title']}" if info["channel_name"] else info["title"]
    path = stream.url
    if not stream.token:
        # Through the service's playlist server (hls.py), when it runs.
        prefix = xbmcgui.Window(10000).getProperty(HLS_PROPERTY)
        path = prefix + urllib.parse.quote(path, safe="") if prefix else path
    item = xbmcgui.ListItem(label, path=path)
    item.setArt({"thumb": info["thumbnail"] or info["channel_image"], "icon": info["channel_image"],
                 "fanart": info["thumbnail"]})
    tag = item.getVideoInfoTag()
    tag.setTitle(info["title"])
    tag.setArtists([info["channel_name"]])
    tag.setGenres([info["category"]] if info["category"] else [])
    tag.setPlot(info["channel_name"])
    if not stream.token:
        hls.set_player(item, live)
    else:
        item.setMimeType(chzzk.HLS)
        item.setContentLookup(False)
        item.setProperty("inputstream", "inputstream.adaptive")
        # Kodi 20 needs the type; inputstream.adaptive 21 and later work it out.
        item.setProperty("inputstream.adaptive.manifest_type", "hls")
        # On the quality playlists and on the segments; ffmpegdirect cannot add it.
        item.setProperty("inputstream.adaptive.manifest_params", stream.token)
        item.setProperty("inputstream.adaptive.stream_params", stream.token)
    xbmcplugin.setResolvedUrl(HANDLE, True, item)


def play_live(query):
    stream = client().live_stream(query["id"])
    # The service shows this channel's chat once the live starts playing.
    xbmcgui.Window(10000).setProperty(CHAT_PROPERTY, query["id"])
    play(stream, live=True)


def play_video(query):
    play(client().video_stream(query["no"]))


def refresh_tv(message_id):
    tv.refresh(client(), PROFILE, text(32052))
    xbmcgui.Dialog().notification(ADDON.getAddonInfo("name"), text(message_id))
    xbmc.executebuiltin("Container.Refresh")


def tv_add(query):
    tv.pick(PROFILE, {"channel_id": query["id"], "channel_name": query.get("name", ""), "channel_image": query.get("image", "")})
    refresh_tv(32053)


def tv_remove(query):
    tv.unpick(PROFILE, query["id"])
    refresh_tv(32054)


def follow(query):
    client().follow(query["id"])
    refresh_tv(32057)


def unfollow(query):
    client().unfollow(query["id"])
    refresh_tv(32058)


ROUTES = {
    "": root, "popular": popular, "popular_categories": popular_categories, "search_lives": search_lives, "search_channels": search_channels,
    "followings": followings, "categories": categories, "category": category, "channel": channel, "play_live": play_live, "play_video": play_video,
    "tv_add": tv_add, "tv_remove": tv_remove, "follow": follow, "unfollow": unfollow,
}
PLAYBACK = {"play_live", "play_video"}


def message(error):
    if isinstance(error, chzzk.NotLive):
        return text(32040)
    if isinstance(error, chzzk.AdultOnly):
        return text(32041)
    if error.status == 401:
        return text(32042)
    if error.status is None:
        return text(32043) % error
    return text(32044) % error


def main():
    route = urllib.parse.urlparse(sys.argv[0]).path.strip("/")
    query = dict(urllib.parse.parse_qsl(sys.argv[2].lstrip("?")))
    try:
        ROUTES[route](query)
    except chzzk.ChzzkError as error:
        xbmc.log(f"plugin.video.chzzk: {route}: {error.status} {error}", xbmc.LOGWARNING)
        xbmcgui.Dialog().notification(ADDON.getAddonInfo("name"), message(error), xbmcgui.NOTIFICATION_ERROR)
        if route in PLAYBACK:
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        else:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)


if __name__ == "__main__":
    main()
