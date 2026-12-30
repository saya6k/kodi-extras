"""Grey channel pictures for the Live TV channels off air, without Kodi.

A Live TV channel has only its logo to tell this by, both in Kodi and in what
shows Kodi's channel list, such as Home Assistant."""

import hashlib
import http.client
import io
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request

try:
    from PIL import Image
except ImportError:  # Not every Kodi has it; the pictures then keep their colours.
    Image = None

FOLDER = "off_air"
# As IPTV Simple finds the folder: it takes a logo only as a URL.
URL = "special://profile/addon_data/plugin.video.chzzk/" + FOLDER + "/"
SIZE = "f240_240_na"
MAX_SIZE = 4 << 20
TIMEOUT = 5
# Many pictures have no colours to lose, so they get darker too.
BRIGHTNESS = 0.45


def grey(data):
    """The picture as a dark grey PNG, as transparent as it was."""
    with Image.open(io.BytesIO(data)) as source:
        picture = source.convert("RGBA")
    dark = picture.convert("L").point(lambda level: int(level * BRIGHTNESS))
    out = io.BytesIO()
    Image.merge("LA", (dark, picture.getchannel("A"))).save(out, "PNG")
    return out.getvalue()


def make(folder, url):
    """The name of the grey picture's file, made the first time."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not (parts.hostname or "").endswith(".pstatic.net"):
        raise ValueError(url)
    # Named after the picture: Kodi keeps showing its cached copy of a name.
    name = hashlib.sha256(url.encode()).hexdigest()[:32] + ".png"
    path = os.path.join(folder, FOLDER, name)
    if os.path.exists(path):
        return name
    with urllib.request.urlopen(parts._replace(query="type=" + SIZE).geturl(), timeout=TIMEOUT) as response:
        data = response.read(MAX_SIZE + 1)
    if len(data) > MAX_SIZE:
        raise ValueError(url)
    data = grey(data)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # The service and the plugin may make the same one at once.
    fd, part = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(part, 0o644)
        os.replace(part, path)
    except BaseException:
        os.unlink(part)
        raise
    return name


def off_air(folder, urls):
    """{url: the grey picture's URL for Kodi} of those that have one."""
    found = {}
    for url in urls if Image else ():
        try:
            found[url] = URL + make(folder, url)
        except urllib.error.HTTPError:
            continue
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException):
            # The rest would likely wait for nothing too; the next refresh tries again.
            break
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return found
