"""Shows the chat over a playing live (overlay.py)."""

import xbmc
import xbmcaddon
import xbmcgui

import overlay
import soop

# Set by the plugin's play to the streamer it is about to play.
CHAT_PROPERTY = "plugin.video.soop.chat"


class Player(xbmc.Player):
    def __init__(self):
        super().__init__()
        self.starting = None
        self.user_id = None
        self.overlay = None

    def onPlayBackStarted(self):
        # Taken at every start, not once the video shows: Kodi tells of a live
        # that fails to open only as a stop, and its streamer would wait here for
        # the next video.
        home = xbmcgui.Window(10000)
        self.starting = home.getProperty(CHAT_PROPERTY) or None
        home.clearProperty(CHAT_PROPERTY)

    def onAVStarted(self):
        self.user_id = self.starting
        self.show()

    def onPlayBackStopped(self):
        self.end()

    def onPlayBackEnded(self):
        self.end()

    def end(self):
        # The property stays: play may have just set it for the next live, whose
        # start can come after this stop.
        self.user_id = None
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
        wanted = self.user_id if addon.getSettingBool("chat_overlay") else None
        options = (addon.getSettingInt("chat_side") == 1, addon.getSettingBool("chat_nicknames"))
        if self.overlay and (self.overlay.user_id, self.overlay.options) == (wanted, options):
            return
        self.hide()
        if wanted:
            self.overlay = overlay.Overlay(soop.Soop(addon.getSetting("auth_ticket")), wanted, *options)
            self.overlay.start()


class Monitor(xbmc.Monitor):
    def __init__(self, player):
        super().__init__()
        self.player = player

    def onSettingsChanged(self):
        self.player.show()


def main():
    player = Player()
    monitor = Monitor(player)
    monitor.waitForAbort()
    player.end()


if __name__ == "__main__":
    main()
