"""Keeps the Live TV playlist and guide (tv.py) current while Kodi runs, and
shows the chat over a playing live (overlay.py) and serves the live playlists
to the player (hls.py)."""

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

import chzzk
import hls
import overlay
import tv

# IPTV Simple rereads the files every 5 minutes (as set up in docs/chzzk.md).
INTERVAL = 300


# Set by the plugin's play_live to the channel it is about to play.
CHAT_PROPERTY = "plugin.video.chzzk.chat"
# Where the plugin finds the playlist server: what to put before a quoted URL.
HLS_PROPERTY = "plugin.video.chzzk.hls"


def client():
    addon = xbmcaddon.Addon()
    return chzzk.Chzzk(addon.getSetting("nid_aut"), addon.getSetting("nid_ses"))


class Player(xbmc.Player):
    """Shows the chat while a live of the plugin plays, and plays through
    the plugin what another program gave Kodi as a chzzk.naver.com link or as a
    live's own playlist."""

    def __init__(self, proxied):
        super().__init__()
        self.proxied = proxied
        self.starting = None
        self.channel_id = None
        self.overlay = None

    def onPlayBackStarted(self):
        # Taken at every start, not once the video shows: Kodi tells of a live
        # that fails to open only as a stop, and its channel would wait here for
        # the next video.
        home = xbmcgui.Window(10000)
        self.starting = home.getProperty(CHAT_PROPERTY) or None
        home.clearProperty(CHAT_PROPERTY)
        # Kodi calls this before it opens the link, which its own demuxer cannot.
        try:
            url = self.getPlayingFile()
        except RuntimeError:  # Already over.
            return
        route = tv.plugin_url(url)
        if not route and not hls.is_live_url(url):
            return
        # Without the stop, Kodi queues the new item on the player that is about
        # to fail: it is lost, and the error dialog shows.
        self.stop()
        if route:
            self.play(route)
            return
        item = xbmcgui.ListItem(xbmcaddon.Addon().getAddonInfo("name"))
        hls.set_player(item, live=True)
        self.play(self.proxied(url), item)

    def onAVStarted(self):
        self.channel_id = self.starting
        self.show()

    def onPlayBackStopped(self):
        self.end()

    def onPlayBackEnded(self):
        self.end()

    def end(self):
        # The property stays: play_live may have just set it for the next live,
        # whose start can come after this stop.
        self.channel_id = None
        # Not through show(): a disabled add-on can no longer read its settings.
        self.hide()

    def hide(self):
        if self.overlay:
            self.overlay.stop()
            # Its controls off the screen before another's, or before Kodi exits.
            self.overlay.join(2)
            self.overlay = None

    def show(self):
        """Starts or stops the chat to match the playing live and the setting."""
        addon = xbmcaddon.Addon()
        wanted = self.channel_id if addon.getSettingBool("chat_overlay") else None
        options = (addon.getSettingInt("chat_side") == 1, addon.getSettingBool("chat_nicknames"))
        if self.overlay and (self.overlay.channel_id, self.overlay.options) == (wanted, options):
            return
        self.hide()
        if wanted:
            self.overlay = overlay.Overlay(client(), wanted, *options)
            self.overlay.start()


class Monitor(xbmc.Monitor):
    def __init__(self, player):
        super().__init__()
        self.player = player

    def onSettingsChanged(self):
        self.player.show()
        # New cookies change the followed channels.
        update()


def update():
    addon = xbmcaddon.Addon()
    try:
        tv.refresh(client(), xbmcvfs.translatePath(addon.getAddonInfo("profile")), addon.getLocalizedString(32052))
    except chzzk.ChzzkError as error:
        # The files keep the last good list until the next try.
        xbmc.log(f"plugin.video.chzzk: Live TV: {error.status} {error}", xbmc.LOGWARNING)
    except Exception as error:
        # One bad refresh must not end the service.
        xbmc.log(f"plugin.video.chzzk: Live TV: {error!r}", xbmc.LOGERROR)


def main():
    server = hls.Server()
    server.start()
    xbmcgui.Window(10000).setProperty(HLS_PROPERTY, server.prefix)
    player = Player(server.proxied)
    monitor = Monitor(player)
    while True:
        update()
        if monitor.waitForAbort(INTERVAL):
            break
    player.end()
    xbmcgui.Window(10000).clearProperty(HLS_PROPERTY)
    server.stop()


if __name__ == "__main__":
    main()
