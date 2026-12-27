"""A local server that hands CHZZK's live playlists to FFmpeg with segment links
it accepts. FFmpeg 7.1.1 and later refuse an MP4 segment whose link does not end
in one of the extensions they know, and CHZZK's end in .m4v. Only the playlists
pass through here; the segments still come straight from CHZZK."""

import http.server
import re
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request

import chzzk

URI = re.compile(r'URI="([^"]*)"')


def is_live_url(url):
    """Whether it is a CHZZK live's own playlist, such as Home Assistant's Chzzk
    integration hands to a player, and not already one of this server."""
    parsed = urllib.parse.urlparse(url)
    return ((parsed.hostname or "").endswith("livecloud.pstatic.net")
            and parsed.path.startswith("/chzzk/") and parsed.path.endswith(".m3u8"))


def set_player(item, live):
    """Has Kodi play the ListItem's HLS through inputstream.ffmpegdirect."""
    item.setMimeType(chzzk.HLS)
    item.setContentLookup(False)
    # A live's HLS segments carry video and audio in one fMP4 file: inputstream.adaptive
    # plays them without sound, and Kodi's own demuxer ends a live after one playlist.
    item.setProperty("inputstream", "inputstream.ffmpegdirect")
    item.setProperty("inputstream.ffmpegdirect.manifest_type", "hls")
    if live:
        item.setProperty("inputstream.ffmpegdirect.is_realtime_stream", "true")


def rewrite(playlist, base, proxied):
    """The playlist with absolute links: nested playlists through proxied(url),
    .m4v segments with a query FFmpeg reads as the extension m4s."""

    def link(uri):
        url = urllib.parse.urljoin(base, uri)
        path = urllib.parse.urlparse(url).path
        if path.endswith(".m3u8"):
            return proxied(url)
        if path.endswith(".m4v"):
            return url + ("&" if "?" in url else "?") + "ext=.m4s"
        return url

    lines = []
    for line in playlist.splitlines():
        if line.startswith("#"):
            line = URI.sub(lambda match: f'URI="{link(match.group(1))}"', line)
        elif line.strip():
            line = link(line.strip())
        lines.append(line)
    return "\n".join(lines) + "\n"


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path, _, query = self.path.partition("?")
        url = urllib.parse.parse_qs(query).get("url", [""])[0]
        if path != self.server.path or not url.startswith(("https://", "http://")):
            return self.send_error(404)
        request = urllib.request.Request(url, headers={"User-Agent": chzzk.USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                body = rewrite(response.read().decode(), response.geturl(), self.server.proxied).encode()
        except urllib.error.HTTPError as error:
            return self.send_error(error.code)
        except (OSError, ValueError):
            return self.send_error(502)
        self.send_response(200)
        self.send_header("Content-Type", chzzk.HLS)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        # Keeps other programs on the box from fetching through it.
        self.path = f"/{secrets.token_urlsafe(16)}/live.m3u8"
        self.prefix = f"http://127.0.0.1:{self.server_port}{self.path}?url="

    def proxied(self, url):
        return self.prefix + urllib.parse.quote(url, safe="")

    def start(self):
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def stop(self):
        self.shutdown()
        self.server_close()
