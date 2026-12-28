"""Tests of plugin.video.soop against a fake SOOP shaped like the real one
(checked 2026-12-28). Run: python3 -m unittest discover -s tests"""

import importlib.util
import json
import os
import socket
import sys
import threading
import time
import types
import unittest
import unittest.mock
import urllib.parse
import xml.dom.minidom
from http.server import BaseHTTPRequestHandler, HTTPServer

ADDONS = os.path.join(os.path.dirname(__file__), "..", "addons")
PLUGIN = os.path.join(ADDONS, "plugin.video.soop")


def load(name, **modules):
    """A module of the plugin by its path: the CHZZK add-on, whose tests run in
    the same process, has modules of the same names."""
    spec = importlib.util.spec_from_file_location("soop_" + name, os.path.join(PLUGIN, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    with unittest.mock.patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


soop = load("soop")
chat = load("chat")

LIVE = {"user_id": "bj1", "user_nick": "Streamer", "broad_title": "Playing", "broad_no": "7", "is_password": "N",
        "broad_thumb": "//img/7", "broad_grade": "0", "total_view_cnt": "1234", "category_name": "Game"}
# The same live as a category, the search and the favorites name it.
CATEGORY_LIVE = {"user_id": "bj1", "user_nick": "Streamer", "broad_title": "Playing", "is_password": 1,
                 "thumbnail": "https://img/7", "grade": 19, "view_cnt": 31}
SEARCH_LIVE = {"user_id": "bj1", "user_nick": "Streamer", "broad_title": "Playing", "is_password": "N",
               "broad_img": "https://img/7", "broad_grade": "19", "total_view_cnt": "9", "broad_cate_name": "Game"}
FAVORITES = {"data": [
    {"user_id": "off", "user_nick": "Off", "is_live": False, "broad_info": []},
    {"user_id": "bj1", "user_nick": "Streamer", "is_live": True, "broad_info": [
        {"broad_title": "Playing", "broad_img": "//img/7", "total_view_cnt": "5", "is_adult": False, "is_password": False}]},
    {"user_id": "bj2", "user_nick": "Popular", "is_live": True, "broad_info": [
        {"broad_title": "Busy", "broad_img": "//img/8", "total_view_cnt": "900", "is_adult": True, "is_password": False}]}]}


class FakeSoop(BaseHTTPRequestHandler):
    requests = []

    def answer(self, path, query, form):
        if path == "/api/main_broad_list_api.php":
            return {"total_cnt": "61", "broad": [LIVE] * (60 if query["pageNo"] == "1" else 1)}
        if path == "/moved/api/favorite":
            return 302
        if path == "/api.php":
            return {"categoryList": {"data": {"is_more": True, "list": [
                        {"category_no": "00040019", "category_name": "LoL", "view_cnt": 14675, "cate_img": "https://img/c"}]}},
                    "categoryContentsList": {"data": {"is_more": False, "list": [CATEGORY_LIVE]}},
                    "liveSearch": {"HAS_MORE_LIST": True, "REAL_BROAD": [SEARCH_LIVE]}}[query["m"]]
        if path == "/api/favorite":
            return FAVORITES if self.headers.get("Cookie") == "AuthTicket=good" else 515
        if path == "/afreeca/player_live_api.php":
            if form["type"] == "aid" and form["bid"] == "nokey":
                return {"CHANNEL": {"RESULT": -6}}
            if form["type"] == "aid":
                return {"CHANNEL": {"RESULT": 1, "AID": "key="}}
            channel = {"RESULT": 1, "BNO": "7", "BJID": form["bid"], "BJNICK": "Streamer", "TITLE": "Playing",
                       "CDN": "lg_cdn", "BPWD": "Y" if form["bid"] == "locked" else "N",
                       "RMD": "http://" + self.headers["Host"], "CHDOMAIN": "chat.example", "CHPT": "8000", "CHATNO": "42"}
            return {"CHANNEL": {"off": {"RESULT": 0}, "adult": {"RESULT": -6}, "odd": {"RESULT": -3}}.get(form["bid"], channel)}
        if path == "/broad_stream_assign.html":
            return {"result": "1", "view_url": "https://cdn/auth_playlist.m3u8"}
        return 404

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()))
        FakeSoop.requests.append((parsed.path, query, form, self.headers.get("Cookie")))
        answer = self.answer(parsed.path, query, form)
        status, body = (answer, {}) if isinstance(answer, int) else (200, answer)
        data = json.dumps(body).encode()
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "/elsewhere")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_GET

    def log_message(self, *args):
        pass


class SoopCase(unittest.TestCase):
    def setUp(self):
        FakeSoop.requests = []
        self.server = HTTPServer(("127.0.0.1", 0), FakeSoop)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def client(self, ticket=""):
        return soop.Soop(ticket, live=self.base, search=self.base + "/api.php", my=self.base, timeout=5)


class ClientTest(SoopCase):
    def test_every_list_gives_the_same_live(self):
        client = self.client()
        (popular, *_), more = client.popular_lives()
        self.assertEqual(popular, {
            "user_id": "bj1", "nick": "Streamer", "title": "Playing", "thumbnail": "https://img/7",
            "image": "https://profile.img.sooplive.com/LOGO/bj/bj1/bj1.jpg", "viewers": 1234, "category": "Game",
            "adult": False, "locked": False, "live": True})
        self.assertTrue(more)
        self.assertFalse(client.popular_lives(2)[1])
        (live,), more = client.category_lives("00040019")
        self.assertEqual(live, dict(popular, viewers=31, category="", adult=True, locked=True))
        self.assertFalse(more)
        (live,), more = client.search_lives("롤")
        self.assertEqual(live, dict(popular, viewers=9, adult=True))
        self.assertTrue(more)

    def test_categories_by_page(self):
        found, more = self.client().popular_categories(2)
        self.assertEqual(found, [{"id": "00040019", "name": "LoL", "image": "https://img/c", "viewers": 14675}])
        self.assertTrue(more)
        query = FakeSoop.requests[-1][1]
        self.assertEqual((query["nPageNo"], query["nOffset"]), ("2", "20"))

    def test_favorites_need_a_good_cookie(self):
        self.assertEqual([(f["user_id"], f["live"], f["viewers"], f["adult"]) for f in self.client(" good\n").favorites()],
                         [("off", False, 0, False), ("bj1", True, 5, False), ("bj2", True, 900, True)])
        for ticket in ("", "old"):
            with self.assertRaises(soop.BadCookie):
                self.client(ticket).favorites()

    def test_a_redirect_does_not_take_the_cookie_along(self):
        with self.assertRaises(soop.SoopError) as caught:
            soop.Soop("good", my=self.base + "/moved").favorites()
        self.assertEqual(caught.exception.status, 302)
        self.assertEqual([path for path, *_ in FakeSoop.requests], ["/moved/api/favorite"])

    def test_stream_with_its_key(self):
        url, info = self.client("good").live_stream("bj1")
        self.assertEqual(url, "https://cdn/auth_playlist.m3u8?aid=key%3D")
        self.assertEqual((info["nick"], info["title"], info["thumbnail"]),
                         ("Streamer", "Playing", "https://liveimg.sooplive.com/m/7"))
        # The cookie goes with what depends on the account, and nowhere else.
        self.assertEqual([(path, cookie) for path, _, _, cookie in FakeSoop.requests],
                         [("/afreeca/player_live_api.php", "AuthTicket=good")] * 2 + [("/broad_stream_assign.html", None)])
        self.assertEqual(FakeSoop.requests[-1][1],
                         {"return_type": "lg_cdn_pc_web", "broad_key": "7-common-original-hls"})

    def test_why_a_live_does_not_play(self):
        for user_id, error in {"off": soop.NotLive, "adult": soop.LoginNeeded, "nokey": soop.LoginNeeded, "locked": soop.PasswordNeeded,
                               "odd": soop.SoopError}.items():
            with self.subTest(user_id), self.assertRaises(error):
                self.client().live_stream(user_id)

    def test_no_answer(self):
        with self.assertRaises(soop.SoopError) as caught:
            soop.Soop(live="http://127.0.0.1:1").popular_lives()
        self.assertIsNone(caught.exception.status)


def chat_fields(text, nick):
    return "\f".join(["", text, "user", "0", "0", "3", nick, "65536|0"])


class FakeSocket:
    """A chat.WebSocket that gives out messages, then stays silent."""

    def __init__(self, messages, clock=None):
        self.messages, self.sent, self.clock = list(messages), [], clock

    def __call__(self, host, path, port):
        self.at = (host, path, port)
        return self

    def send(self, data):
        self.sent.append(data)

    def recv(self):
        if self.messages:
            return self.messages.pop(0)
        if self.clock is None:
            raise EOFError("closed")
        self.clock[0] += 30
        raise socket.timeout()

    def close(self):
        pass


class ChatTest(unittest.TestCase):
    CHANNEL = {"CHDOMAIN": "chat.example", "CHPT": "8000", "CHATNO": "42", "BJID": "bj1"}

    def test_logs_in_joins_and_reads_the_chats(self):
        ws = FakeSocket([chat.packet(1, "\f"),
                         # Two packets in one message, one of another type.
                         chat.packet(4, "\fsomeone") + chat.packet(5, chat_fields("안녕  하세요", "닉")),
                         b"junk", b"\x1b\t0005-0001400", chat.packet(5, "\fshort"), chat.packet(5, chat_fields(" ", "빈"))])
        self.assertEqual(list(chat.Chat(self.CHANNEL, ws)), [{"nick": "닉", "text": "안녕 하세요", "donation": False}])
        self.assertEqual(ws.at, ("chat.example", "/Websocket/bj1", 8001))
        self.assertEqual(ws.sent, [b"\x1b\t000100000600\f\f\f16\f", b"\x1b\t000200000800\f42\f\f\f\f\f"])

    def test_pings_and_gives_up_on_a_silent_server(self):
        clock = [0]
        ws = FakeSocket([], clock)
        self.assertEqual(list(chat.Chat(self.CHANNEL, ws, lambda: clock[0])), [])
        self.assertEqual(ws.sent[1:], [b"\x1b\t000000000100\f"] * 2)

    def test_stop_ends_the_wait(self):
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        accepted = []

        def serve():
            conn, _ = listener.accept()
            accepted.append(conn)
            conn.recv(4096)
            # A frame split between packets, and binary as SOOP's.
            data = chat.packet(5, chat_fields("hi", "nick"))
            conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\n\r\n\x82")
            time.sleep(0.05)
            conn.sendall(bytes([len(data)]) + data)
        threading.Thread(target=serve, daemon=True).start()
        reader = chat.Chat(self.CHANNEL, lambda host, path, port: chat.WebSocket(
            "127.0.0.1", path, listener.getsockname()[1], secure=False))
        messages = iter(reader)
        self.assertEqual(next(messages)["text"], "hi")
        threading.Timer(0.1, reader.stop).start()
        started = time.monotonic()
        self.assertEqual(list(messages), [])
        self.assertLess(time.monotonic() - started, 3)
        reader.close()
        accepted[0].close()


class FakeKodi:
    """Just enough of Kodi's modules for default.py and service.py."""

    def __init__(self, settings=None):
        settings = settings or {}
        self.items, self.notifications, self.home = [], [], {}
        self.resolved = self.ended = None
        kodi = self

        class Window:
            def __init__(self, window_id):
                assert window_id == 10000

            def setProperty(self, key, value):
                kodi.home[key] = value

            def getProperty(self, key):
                return kodi.home.get(key, "")

            def clearProperty(self, key):
                kodi.home.pop(key, None)

        class ListItem:
            def __init__(self, label="", path=""):
                self.label, self.path, self.props = label, path, {}

            def setProperty(self, key, value):
                self.props[key] = value

            def getVideoInfoTag(self):
                return unittest.mock.MagicMock()

            def setArt(self, art):
                self.art = art

            def setMimeType(self, mime):
                pass
            setContentLookup = setMimeType

        class Dialog:
            def notification(self, heading, message, icon=None):
                kodi.notifications.append(message)

            def input(self, heading):
                return "검색어"

        class Addon:
            def getSetting(self, key):
                return settings.get(key, "")

            def getSettingBool(self, key):
                return settings.get(key, True)

            def getSettingInt(self, key):
                return settings.get(key, 0)

            def getLocalizedString(self, string_id):
                return f"#{string_id} %s" if string_id in (32030, 32043, 32044) else f"#{string_id}"

            def getAddonInfo(self, key):
                return {"id": "plugin.video.soop", "name": "SOOP"}[key]

        self.modules = {
            "xbmc": types.SimpleNamespace(log=lambda *a: None, LOGWARNING=2, Player=object, Monitor=object),
            "xbmcaddon": types.SimpleNamespace(Addon=Addon),
            "xbmcgui": types.SimpleNamespace(ListItem=ListItem, Dialog=Dialog, Window=Window, NOTIFICATION_ERROR=""),
            "xbmcplugin": types.SimpleNamespace(
                addDirectoryItem=lambda handle, url, item, isFolder: kodi.items.append((url, item, isFolder)),
                setResolvedUrl=lambda handle, succeeded, item: setattr(kodi, "resolved", (succeeded, item)),
                endOfDirectory=lambda handle, succeeded=True: setattr(kodi, "ended", succeeded),
                setContent=lambda *a: None),
        }


class PluginTest(SoopCase):
    def run_plugin(self, path, query="", **settings):
        kodi = FakeKodi(settings)
        fake = types.SimpleNamespace(**dict(vars(soop), Soop=self.client))
        with unittest.mock.patch.object(sys, "argv", [f"plugin://plugin.video.soop/{path}", "1", query]):
            load("default", soop=fake, **kodi.modules).main()
        return kodi

    def urls(self, kodi):
        return [url.replace("plugin://plugin.video.soop/", "") for url, _, _ in kodi.items]

    def test_root_shows_favorites_only_with_the_cookie(self):
        self.assertEqual(self.urls(self.run_plugin("")), ["popular", "categories", "search"])
        self.assertEqual(self.urls(self.run_plugin("", auth_ticket="good"))[-1], "favorites")

    def test_lists_and_their_next_pages(self):
        for path, query, first, last in (
                ("popular", "", "play?id=bj1", "popular?page=2"),
                ("categories", "?page=2", "category?id=00040019", "categories?page=3"),
                ("category", "?id=00040019", "play?id=bj1", "play?id=bj1"),
                ("search", "", "play?id=bj1", "search?page=2&keyword=" + urllib.parse.quote("검색어"))):
            with self.subTest(path):
                urls = self.urls(self.run_plugin(path, query))
                self.assertEqual((urls[0], urls[-1]), (first, last))

    def test_marks_and_order(self):
        kodi = self.run_plugin("category", "?id=1")
        self.assertEqual(kodi.items[0][1].label, "[19] [#32034] Streamer - Playing")
        kodi = self.run_plugin("favorites", auth_ticket="good")
        self.assertEqual([item.label for _, item, _ in kodi.items],
                         ["[19] Popular - Busy", "Streamer - Playing", "Off (#32040)"])

    def test_play_sends_the_headers_and_names_the_chat(self):
        kodi = self.run_plugin("play", "?id=bj1")
        succeeded, item = kodi.resolved
        self.assertTrue(succeeded)
        url, headers = item.path.split("|")
        self.assertEqual(url, "https://cdn/auth_playlist.m3u8?aid=key%3D")
        self.assertEqual(dict(urllib.parse.parse_qsl(headers)),
                         {"Referer": "https://play.sooplive.com/", "User-Agent": soop.USER_AGENT})
        self.assertEqual(item.label, "Streamer - Playing")
        self.assertEqual(item.props, {"inputstream": "inputstream.ffmpegdirect",
                                      "inputstream.ffmpegdirect.manifest_type": "hls",
                                      "inputstream.ffmpegdirect.is_realtime_stream": "true"})
        self.assertEqual(kodi.home, {"plugin.video.soop.chat": "bj1"})

    def test_failures_tell_kodi_and_the_user(self):
        for user_id, notice in {"off": "#32040", "adult": "#32041", "locked": "#32045", "odd": "#32044 result -3"}.items():
            with self.subTest(user_id):
                kodi = self.run_plugin("play", "?id=" + user_id)
                self.assertEqual((kodi.resolved[0], kodi.home, kodi.notifications), (False, {}, [notice]))
        kodi = self.run_plugin("favorites", auth_ticket="old")
        self.assertEqual((kodi.ended, kodi.notifications), (False, ["#32042"]))


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.shown = []
        shown = self.shown

        class Overlay:
            def __init__(self, client, user_id, *options):
                self.user_id, self.options = user_id, options

            def start(self):
                shown.append(self.user_id)

            def stop(self):
                shown.append(None)

            def join(self, timeout):
                pass
        kodi = FakeKodi()
        self.home = kodi.home
        module = load("service", soop=soop, overlay=types.SimpleNamespace(Overlay=Overlay), **kodi.modules)
        self.key = module.CHAT_PROPERTY
        # show() reads the add-on's settings through the module's own xbmcaddon.
        self.player = module.Player()

    def test_shows_the_chat_of_the_live_that_started(self):
        self.home[self.key] = "a"
        self.player.onPlayBackStarted()
        self.player.onAVStarted()
        # play sets the next live before the playing one stops.
        self.home[self.key] = "b"
        self.player.onPlayBackStopped()
        self.player.onPlayBackStarted()
        self.player.onAVStarted()
        self.assertEqual(self.shown, ["a", None, "b"])

    def test_a_failed_live_leaves_nothing_for_the_next_video(self):
        self.home[self.key] = "a"
        self.player.onPlayBackStarted()
        self.player.onPlayBackStopped()
        self.player.onPlayBackStarted()
        self.player.onAVStarted()
        self.assertEqual(self.shown, [])


class FilesTest(unittest.TestCase):
    def test_bubbles_are_the_chzzk_addons(self):
        """Kodi add-ons cannot share a file: a fix to one copy goes to both."""
        copies = []
        for addon in ("plugin.video.chzzk", "plugin.video.soop"):
            with open(os.path.join(ADDONS, addon, "bubbles.py"), encoding="utf-8") as file:
                copies.append(file.read())
        self.assertEqual(*copies)

    def test_every_string_is_translated_and_defined(self):
        ids = []
        for language in ("en_gb", "ko_kr"):
            path = os.path.join(PLUGIN, "resources", "language", f"resource.language.{language}", "strings.po")
            with open(path, encoding="utf-8") as file:
                ids.append([line for line in file if line.startswith("msgctxt")])
        self.assertEqual(*ids)
        settings = xml.dom.minidom.parse(os.path.join(PLUGIN, "resources", "settings.xml"))
        used = {node.getAttribute(name) for node in settings.getElementsByTagName("*") for name in ("label", "help")} - {""}
        self.assertLessEqual(used, {line.split("#")[1].strip().strip('"') for line in ids[0]})


if __name__ == "__main__":
    unittest.main()
