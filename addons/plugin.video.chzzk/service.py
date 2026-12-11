"""Keeps the Live TV playlist and guide (tv.py) current while Kodi runs."""

import xbmc
import xbmcaddon
import xbmcvfs

import chzzk
import tv

# IPTV Simple rereads the files every 5 minutes (as set up in docs/chzzk.md).
INTERVAL = 300


class Monitor(xbmc.Monitor):
    def onSettingsChanged(self):
        # New cookies change the followed channels.
        update()


def update():
    addon = xbmcaddon.Addon()
    client = chzzk.Chzzk(addon.getSetting("nid_aut"), addon.getSetting("nid_ses"))
    try:
        tv.refresh(client, xbmcvfs.translatePath(addon.getAddonInfo("profile")), addon.getLocalizedString(32052))
    except chzzk.ChzzkError as error:
        # The files keep the last good list until the next try.
        xbmc.log(f"plugin.video.chzzk: Live TV: {error.status} {error}", xbmc.LOGWARNING)
    except Exception as error:
        # One bad refresh must not end the service.
        xbmc.log(f"plugin.video.chzzk: Live TV: {error!r}", xbmc.LOGERROR)


def main():
    monitor = Monitor()
    while True:
        update()
        if monitor.waitForAbort(INTERVAL):
            break


if __name__ == "__main__":
    main()
