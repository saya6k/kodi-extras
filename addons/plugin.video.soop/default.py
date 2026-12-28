"""The plugin's folders and playback. Kodi calls it with the plugin URL
(plugin://plugin.video.soop/<route>?<query>), the folder handle and the query."""

import sys
import urllib.parse

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

import soop

ADDON = xbmcaddon.Addon()
ROOT = f"plugin://{ADDON.getAddonInfo('id')}/"
HANDLE = int(sys.argv[1])
CHAT_PROPERTY = "plugin.video.soop.chat"


def text(string_id):
    return ADDON.getLocalizedString(string_id)


def client():
    return soop.Soop(ADDON.getSetting("auth_ticket"))


def url(route, **query):
    return f"{ROOT}{route}" + (f"?{urllib.parse.urlencode(query)}" if query else "")


def folder(label, route, art=None, **query):
    item = xbmcgui.ListItem(label)
    if art:
        item.setArt(art)
    xbmcplugin.addDirectoryItem(HANDLE, url(route, **query), item, isFolder=True)


def short_count(count):
    return f"{count / 1000:.1f}K" if count >= 1000 else str(count)


def add_live(live):
    marks = ("[19] " if live["adult"] else "") + (f"[{text(32034)}] " if live["locked"] else "")
    label = f"{marks}{live['nick']}" + (f" - {live['title']}" if live["live"] else f" ({text(32040)})")
    item = xbmcgui.ListItem(label)
    item.setArt({"thumb": live["thumbnail"] or live["image"], "icon": live["image"], "fanart": live["thumbnail"]})
    tag = item.getVideoInfoTag()
    tag.setTitle(live["title"] or live["nick"])
    if live["live"]:
        lines = [live["nick"], live["category"], text(32030) % live["viewers"]]
        tag.setPlot("\n".join(line for line in lines if line))
    tag.setGenres([live["category"]] if live["category"] else [])
    item.setProperty("IsPlayable", "true")
    xbmcplugin.addDirectoryItem(HANDLE, url("play", id=live["user_id"]), item, isFolder=False)


def end(content="videos"):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE)


def lives_page(found, route, page, **query):
    """A page of lives, with the folder of the next one."""
    lives, more = found
    for live in lives:
        add_live(live)
    if more:
        folder(f"[{text(32032)}]", route, page=page + 1, **query)
    end()


def root(_query):
    folder(text(32010), "popular")
    folder(text(32011), "categories")
    folder(text(32012), "search")
    if client().logged_in:
        folder(text(32013), "favorites")
    end("files")


def popular(query):
    page = int(query.get("page", 1))
    lives_page(client().popular_lives(page), "popular", page)


def categories(query):
    page = int(query.get("page", 1))
    found, more = client().popular_categories(page)
    for category in found:
        folder(f"{category['name']} · {text(32030) % short_count(category['viewers'])}", "category",
               {"thumb": category["image"], "poster": category["image"]}, id=category["id"])
    if more:
        folder(f"[{text(32032)}]", "categories", page=page + 1)
    end("files")


def category(query):
    page = int(query.get("page", 1))
    lives_page(client().category_lives(query["id"], page), "category", page, id=query["id"])


def search(query):
    keyword = query.get("keyword") or xbmcgui.Dialog().input(text(32033))
    if not keyword:
        return end()
    page = int(query.get("page", 1))
    lives_page(client().search_lives(keyword, page), "search", page, keyword=keyword)


def favorites(_query):
    # The lives by viewers, then the rest in the account's order.
    for live in sorted(client().favorites(), key=lambda f: (not f["live"], -f["viewers"])):
        add_live(live)
    end()


def play(query):
    path, info = client().live_stream(query["id"])
    # The service shows this live's chat once it starts playing.
    xbmcgui.Window(10000).setProperty(CHAT_PROPERTY, query["id"])
    # The headers go to the playlists and the segments.
    item = xbmcgui.ListItem(f"{info['nick']} - {info['title']}", path=path + "|" + urllib.parse.urlencode(
        {"Referer": soop.REFERER, "User-Agent": soop.USER_AGENT}))
    item.setArt({"thumb": info["thumbnail"], "icon": info["image"], "fanart": info["thumbnail"]})
    tag = item.getVideoInfoTag()
    tag.setTitle(info["title"])
    tag.setArtists([info["nick"]])
    tag.setPlot(info["nick"])
    item.setMimeType(soop.HLS)
    item.setContentLookup(False)
    item.setProperty("inputstream", "inputstream.ffmpegdirect")
    item.setProperty("inputstream.ffmpegdirect.manifest_type", "hls")
    item.setProperty("inputstream.ffmpegdirect.is_realtime_stream", "true")
    xbmcplugin.setResolvedUrl(HANDLE, True, item)


ROUTES = {"": root, "popular": popular, "categories": categories, "category": category, "search": search,
          "favorites": favorites, "play": play}
MESSAGES = {soop.NotLive: 32040, soop.LoginNeeded: 32041, soop.PasswordNeeded: 32045, soop.BadCookie: 32042}


def message(error):
    if type(error) in MESSAGES:
        return text(MESSAGES[type(error)])
    return text(32043 if error.status is None else 32044) % error


def main():
    route = urllib.parse.urlparse(sys.argv[0]).path.strip("/")
    query = dict(urllib.parse.parse_qsl(sys.argv[2].lstrip("?")))
    try:
        ROUTES[route](query)
    except soop.SoopError as error:
        xbmc.log(f"plugin.video.soop: {route}: {error.status} {error}", xbmc.LOGWARNING)
        xbmcgui.Dialog().notification(ADDON.getAddonInfo("name"), message(error), xbmcgui.NOTIFICATION_ERROR)
        if route == "play":
            xbmcplugin.setResolvedUrl(HANDLE, False, xbmcgui.ListItem())
        else:
            xbmcplugin.endOfDirectory(HANDLE, succeeded=False)


if __name__ == "__main__":
    main()
