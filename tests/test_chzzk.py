"""Tests of plugin.video.chzzk against a fake CHZZK API shaped like the real
one (checked 2026-11-25). Run: python3 -m unittest discover -s tests"""

import base64
import collections
import hashlib
import importlib.util
import io
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import types
import unittest
import unittest.mock
import urllib.error
import urllib.parse
import urllib.request
import xml.dom.minidom
from http.server import BaseHTTPRequestHandler, HTTPServer

PLUGIN = os.path.join(os.path.dirname(__file__), "..", "addons", "plugin.video.chzzk")
sys.path.insert(0, PLUGIN)

import bubbles  # noqa: E402
import chat  # noqa: E402
import chzzk  # noqa: E402
import emotes  # noqa: E402
import hls  # noqa: E402
import tv  # noqa: E402

CHANNEL = {"channelId": "c1", "channelName": "Streamer", "channelImageUrl": "https://img/c1.png",
           "verifiedMark": True}
LIVE = {"liveId": 7, "liveTitle": "Playing", "concurrentUserCount": 1234, "adult": False,
        "liveImageUrl": "https://thumb/image_{type}.jpg", "defaultThumbnailImageUrl": None,
        "liveCategoryValue": "Game", "channel": CHANNEL}
PLAYBACK = json.dumps({"media": [
    {"mediaId": "HLS", "protocol": "HLS", "path": "https://live/hls.m3u8"},
    {"mediaId": "LLHLS", "protocol": "HLS", "path": "https://live/llhls.m3u8"},
]})


def ok(content):
    return 200, {"code": 200, "message": None, "content": content}


# As the real MPD: plain MP4s first, then the HLS with its signed query.
MPD = """<?xml version="1.0" encoding="UTF-8"?>
<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" xmlns:nvod="urn:naver:vod:2020"><Period>
<AdaptationSet mimeType="video/mp4"><Representation id="a"><BaseURL>https://vod/a.mp4</BaseURL></Representation></AdaptationSet>
%s</Period></MPD>"""
MPD_HLS = """<AdaptationSet mimeType="video/mp2t" nvod:m3u="https://vod/hls/master.m3u8?_lsu_sa_=T0&amp;b=1">
<Representation id="b" nvod:m3u="https://vod/hls/b.m3u8?_lsu_sa_=T0"/></AdaptationSet>"""

ANSWERS = {
    "/playback/ABC": lambda q: (200, MPD % MPD_HLS),
    "/playback/NOHLS": lambda q: (200, MPD % ""),
    "/service/v1/lives": lambda q: ok({"size": 20, "page": {"next": {"concurrentUserCount": 100, "liveId": 8}},
                                       "data": [LIVE]}),
    "/service/v1/search/lives": lambda q: ok({"page": {"next": {"offset": 20}},
                                              "data": [{"live": dict(LIVE, channelId="c1"), "channel": CHANNEL}]}),
    "/service/v1/search/channels": lambda q: ok({"page": {"next": None},
                                                 "data": [{"channel": dict(CHANNEL, openLive=True, followerCount=5)}]}),
    "/service/v1/channels/c1": lambda q: ok(dict(CHANNEL, openLive=True, channelDescription="hi")),
    "/service/v1/channels/c1/videos": lambda q: ok({"page": int(q["page"]), "totalPages": 2, "data": [
        {"videoNo": 99, "videoTitle": "Replay", "thumbnailImageUrl": "https://img/v.jpg", "duration": 3600,
         "publishDate": "2026-11-25 01:59:28", "videoCategoryValue": "Game", "adult": False, "watchTimeline": None},
        {"videoNo": 98, "videoTitle": "0123456789", "duration": 3600, "watchTimeline": 1500},
        {"videoNo": 97, "videoTitle": "Seen", "duration": 3600, "watchTimeline": 3595}]}),
    "/service/v3/channels/c1/live-detail": lambda q: ok(dict(LIVE, status="OPEN", livePlaybackJson=PLAYBACK)),
    "/service/v3/channels/off/live-detail": lambda q: ok(dict(LIVE, status="CLOSE", livePlaybackJson=None)),
    "/service/v3/channels/adult/live-detail": lambda q: ok(dict(LIVE, status="OPEN", adult=True,
                                                                livePlaybackJson=None)),
    "/service/v3/videos/99": lambda q: ok({"videoNo": 99, "videoId": "ABC", "inKey": "K/1", "vodStatus": "ABR_HLS",
                                           "liveRewindPlaybackJson": None, "adult": False, "videoTitle": "Replay",
                                           "thumbnailImageUrl": "https://img/v.jpg", "channel": CHANNEL}),
    "/service/v3/videos/100": lambda q: ok({"videoNo": 100, "videoId": "DEF", "inKey": "K2",
                                            "liveRewindPlaybackJson": PLAYBACK}),
    "/service/v3/videos/102": lambda q: ok({"videoNo": 102, "videoId": "NOHLS", "inKey": "K3"}),
    "/service/v3/videos/103": lambda q: ok({"videoNo": 103, "videoId": "GONE", "inKey": "K4"}),
    "/service/v3/videos/101": lambda q: ok({"videoNo": 101, "videoId": None, "inKey": None, "adult": True}),
    "/polling/v2/channels/c1/live-status": lambda q: ok({"status": "OPEN", "liveTitle": "Playing",
                                                         "liveCategoryValue": "Game", "chatChannelId": "N1abcd",
                                                         "concurrentUserCount": 77,
                                                         "openDate": "2026-12-11 11:54:23"}),
    "/nng_main/v1/chats/access-token": lambda q: ok({"accessToken": f"token-{q['channelId']}-{q['chatType']}",
                                                     "extraToken": "x"}),
    "/polling/v2/channels/off/live-status": lambda q: ok({"status": "CLOSE", "liveTitle": "Earlier",
                                                          "openDate": "2026-12-10 20:00:00"}),
    "/service/v1/channels/following-lives": lambda q: ok({"totalCount": 1, "followingList": [
        {"channelId": "c1", "channel": CHANNEL, "liveInfo": LIVE}]}),
    "/service/v1/categories/live": lambda q: ok({
        "size": 20, "page": {"next": {"concurrentUserCount": 1014, "openLiveCount": 52, "categoryId": "Maple"}, "prev": None},
        "data": [{"categoryType": "GAME", "categoryId": "League_of_Legends", "categoryValue": "리그 오브 레전드",
                  "posterImageUrl": "https://img/lol.jpg", "openLiveCount": 206, "concurrentUserCount": 120388}]
        * (1 if "categoryId" in q else 20)}),
    "/service/v1/categories/following": lambda q: (
        ok({"followingList": [
            {"categoryType": "GAME", "categoryId": "League_of_Legends", "categoryValue": "리그 오브 레전드",
             "posterImageUrl": "https://img/lol.jpg", "openLiveCount": 187, "concurrentUserCount": 2449,
             "followerCount": 45594, "newCategory": False, "dropsCampaignNos": []},
            {"categoryType": "ETC", "categoryId": "talk", "categoryValue": "talk", "posterImageUrl": "",
             "openLiveCount": 900, "concurrentUserCount": 30000},
        ]}) if FakeApi.cookie else (401, {"code": 401, "message": "권한이 없습니다.", "content": None})),
    "/service/v2/categories/GAME/League_of_Legends/lives": lambda q: ok({
        "size": 20, "page": {"next": {"concurrentUserCount": 146, "liveId": 9}, "prev": None},
        "data": [dict(LIVE, categoryType="GAME", liveCategory="League_of_Legends")] * (1 if "liveId" in q else 20)}),
    "POST /service/v1/channels/c1/follow": lambda q: ok(None),
    "DELETE /service/v1/channels/c1/follow": lambda q: ok(None),
    "/service/v1/channels/followings": lambda q: (
        ok({"totalCount": 2, "followingList": [
            {"channelId": "c2", "channel": {"channelName": "Off", "channelImageUrl": ""},
             "streamer": {"openLive": False}, "liveInfo": {}},
            {"channelId": "c1", "channel": {"channelName": "Streamer", "channelImageUrl": ""},
             "streamer": {"openLive": True}, "liveInfo": {"liveTitle": "Playing", "concurrentUserCount": 9}},
            {"channelId": "c3", "channel": {"channelName": "Popular", "channelImageUrl": ""},
             "streamer": {"openLive": True}, "liveInfo": {"liveTitle": "Busy", "concurrentUserCount": 1200}},
        ]}) if FakeApi.cookie else (401, {"code": 401, "message": "권한이 없습니다.", "content": None})),
}


class FakeApi(BaseHTTPRequestHandler):
    requests = []
    cookie = None

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        FakeApi.requests.append((parsed.path, query, dict(self.headers), self.command))
        FakeApi.cookie = self.headers.get("Cookie")
        key = parsed.path if self.command == "GET" else f"{self.command} {parsed.path}"
        status, body = ANSWERS.get(key, lambda q: (404, {"code": 404, "message": "없음"}))(query)
        data = (body if isinstance(body, str) else json.dumps(body)).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_DELETE = do_GET

    def log_message(self, *args):
        pass


class ApiCase(unittest.TestCase):
    def setUp(self):
        FakeApi.requests = []
        self.server = HTTPServer(("127.0.0.1", 0), FakeApi)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.api_url = f"http://127.0.0.1:{self.server.server_address[1]}/service"
        self.polling_url = f"http://127.0.0.1:{self.server.server_address[1]}/polling"
        self.vod_url = f"http://127.0.0.1:{self.server.server_address[1]}/playback"
        self.chat_url = f"http://127.0.0.1:{self.server.server_address[1]}/nng_main"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def client(self, nid_aut="", nid_ses=""):
        return chzzk.Chzzk(nid_aut, nid_ses, api=self.api_url, vod_playback=self.vod_url,
                           polling=self.polling_url, chat_api=self.chat_url, timeout=5)


class ClientTest(ApiCase):
    def test_popular_lives_and_their_cursor(self):
        lives, cursor = self.client().popular_lives()
        self.assertEqual(cursor, {"concurrentUserCount": 100, "liveId": 8})
        self.assertEqual(lives[0]["thumbnail"], "https://thumb/image_720.jpg")
        self.assertEqual(lives[0]["channel_id"], "c1")
        self.client().popular_lives(cursor)
        self.assertEqual(FakeApi.requests[-1][1]["liveId"], "8")
        self.assertNotIn("liveId", FakeApi.requests[0][1])

    def test_searches(self):
        lives, offset = self.client().search_lives("롤")
        self.assertEqual((lives[0]["channel_name"], offset), ("Streamer", 20))
        self.assertEqual(FakeApi.requests[-1][1]["keyword"], "롤")
        channels, offset = self.client().search_channels("x", 20)
        self.assertEqual((channels[0]["live"], channels[0]["followers"], offset), (True, 5, None))

    def test_videos_and_pages(self):
        videos, more = self.client().channel_videos("c1", 0)
        self.assertTrue(more)
        self.assertEqual(videos[0]["date"], "2026-11-25")
        _, more = self.client().channel_videos("c1", 1)
        self.assertFalse(more)

    def test_live_stream_prefers_plain_hls(self):
        stream = self.client().live_stream("c1")
        self.assertEqual((stream.url, stream.token), ("https://live/hls.m3u8", ""))

    def test_streams_say_what_plays(self):
        live = self.client().live_stream("c1").info
        self.assertEqual((live["title"], live["channel_name"], live["thumbnail"], live["category"]),
                         ("Playing", "Streamer", "https://thumb/image_720.jpg", "Game"))
        video = self.client().video_stream(99).info
        self.assertEqual((video["title"], video["channel_name"], video["channel_image"], video["thumbnail"]),
                         ("Replay", "Streamer", "https://img/c1.png", "https://img/v.jpg"))

    def test_chat_channel_and_token(self):
        api = self.client()
        self.assertEqual(api.live_status("c1")["chat_channel_id"], "N1abcd")
        self.assertEqual(api.chat_token("N1abcd"), "token-N1abcd-STREAMING")
        # A guest, even with the cookies: expired ones would fail the chat.
        self.client("a", "b").chat_token("N1abcd")
        self.assertNotIn("Cookie", FakeApi.requests[-1][2])

    def test_live_status(self):
        self.assertEqual(self.client().live_status("c1"), {"live": True, "title": "Playing", "category": "Game",
                                                           "viewers": 77,
                                                           "open_date": "2026-12-11 11:54:23",
                                                           "chat_channel_id": "N1abcd"})
        self.assertFalse(self.client().live_status("off")["live"])
        self.assertEqual(FakeApi.requests[-1][0], "/polling/v2/channels/off/live-status")

    def test_not_live_and_adult(self):
        with self.assertRaises(chzzk.NotLive):
            self.client().live_stream("off")
        with self.assertRaises(chzzk.AdultOnly):
            self.client().live_stream("adult")
        with self.assertRaises(chzzk.AdultOnly):
            self.client().video_stream(101)

    def test_video_plays_the_hls_of_its_mpd(self):
        stream = self.client("a", "b").video_stream(99)
        self.assertEqual((stream.url, stream.token),
                         ("https://vod/hls/master.m3u8?_lsu_sa_=T0&b=1", "_lsu_sa_=T0&b=1"))
        path, query, headers, _ = FakeApi.requests[-1]
        self.assertEqual((path, query, headers["Accept"]), ("/playback/ABC", {"key": "K/1"}, "application/dash+xml"))
        # The cookies go only to the CHZZK API.
        self.assertNotIn("Cookie", headers)

    def test_video_without_hls_or_playback(self):
        with self.assertRaisesRegex(chzzk.ChzzkError, "no stream"):
            self.client().video_stream(102)
        with self.assertRaises(chzzk.ChzzkError) as caught:
            self.client().video_stream(103)
        self.assertEqual(caught.exception.status, 404)

    def test_watched_percent_as_the_web_client(self):
        for watched, duration, percent in ((None, 3600, 0), (0, 3600, 0), (5, 0, 0), (2, 44027, 0), (1500, 3600, 42),
                                           (3589, 3600, 100), (3590, 3600, 100), (3400, 3600, 94), (4000, 3600, 100),
                                           (89, 99, 90), (90, 99, 100)):
            self.assertEqual(chzzk.watched_percent(watched, duration), percent, (watched, duration))

    def test_replay_plays_the_live_recording(self):
        stream = self.client().video_stream(100)
        self.assertEqual((stream.url, stream.token), ("https://live/hls.m3u8", ""))

    def test_no_cookie_without_both(self):
        self.assertFalse(self.client("a", "").logged_in)
        self.client("a", "").popular_lives()
        self.assertNotIn("Cookie", FakeApi.requests[-1][2])

    def test_following_lives_by_channel(self):
        lives = self.client("a", "b").following_lives()
        self.assertEqual(list(lives), ["c1"])
        self.assertEqual((lives["c1"]["thumbnail"], lives["c1"]["viewers"]), ("https://thumb/image_720.jpg", 1234))

    def test_follow_and_unfollow_as_the_account(self):
        api = self.client("a", "b")
        api.follow("c1")
        self.assertEqual((FakeApi.requests[-1][0], FakeApi.requests[-1][3]), ("/service/v1/channels/c1/follow", "POST"))
        self.assertIn("NID_AUT=a", FakeApi.requests[-1][2]["Cookie"])
        api.unfollow("c1")
        self.assertEqual(FakeApi.requests[-1][3], "DELETE")
        with self.assertRaises(chzzk.ChzzkError):
            api.follow("other")

    def test_followings_need_the_cookies(self):
        with self.assertRaises(chzzk.ChzzkError) as raised:
            self.client().followings()
        self.assertEqual(raised.exception.status, 401)
        self.assertEqual(str(raised.exception), "권한이 없습니다.")
        channels = self.client(" aut ", "ses").followings()
        self.assertEqual(FakeApi.requests[-1][2]["Cookie"], "NID_AUT=aut; NID_SES=ses")
        self.assertEqual([(c["channel_id"], c["live"]) for c in channels], [("c2", False), ("c1", True), ("c3", True)])
        self.assertEqual(channels[1]["title"], "Playing")

    def test_followed_categories_and_their_lives(self):
        with self.assertRaises(chzzk.ChzzkError):
            self.client().following_categories()
        categories = self.client("a", "b").following_categories()
        self.assertEqual(categories, [{"type": "GAME", "id": "League_of_Legends", "name": "리그 오브 레전드",
                                       "poster": "https://img/lol.jpg", "lives": 187, "viewers": 2449},
                                      {"type": "ETC", "id": "talk", "name": "talk", "poster": "", "lives": 900,
                                       "viewers": 30000}])
        lives, cursor = self.client().category_lives("GAME", "League_of_Legends")
        self.assertEqual((lives[0]["channel_id"], cursor), ("c1", {"concurrentUserCount": 146, "liveId": 9}))
        # A short page is the last, whatever cursor comes with it.
        lives, cursor = self.client().category_lives("GAME", "League_of_Legends", cursor)
        self.assertEqual(FakeApi.requests[-1][1]["liveId"], "9")
        self.assertEqual((len(lives), cursor), (1, None))

    def test_api_error_code(self):
        with self.assertRaises(chzzk.ChzzkError) as raised:
            self.client().channel("missing")
        self.assertEqual(raised.exception.status, 404)

    def test_channel_ids_are_quoted(self):
        with self.assertRaises(chzzk.ChzzkError):
            self.client().channel("../lives")
        self.assertEqual(FakeApi.requests[-1][0], "/service/v1/channels/..%2Flives")


class StubClient:
    """The client calls tv.py makes, without HTTP."""

    def __init__(self, followings=None, error=None, lives=None):
        self.logged_in = followings is not None or error is not None
        self.follows, self.error, self.asked, self.lives = followings or [], error, [], lives or {}

    def following_lives(self):
        return self.lives

    def followings(self):
        if self.error:
            raise self.error
        return self.follows

    def live_status(self, channel_id):
        self.asked.append(channel_id)
        if channel_id == "gone":
            raise chzzk.ChzzkError(404, "없음")
        if channel_id == "down":
            raise chzzk.ChzzkError(None, "timeout")
        live = channel_id != "off"
        return {"live": live, "title": f"{channel_id} title" if live else "Earlier", "category": "Game",
                "viewers": {"c2": 500}.get(channel_id, 10),
                "open_date": "2026-12-11 11:54:23"}


def picked(channel_id, name="Name"):
    return {"channel_id": channel_id, "channel_name": name, "channel_image": f"https://img/{channel_id}.png"}


def followed(channel_id, live):
    return dict(picked(channel_id, "Followed"), live=live, title="", viewers=0, category="", description="",
                followers=0)


class TvTest(unittest.TestCase):
    NOW = tv.datetime.datetime(2026, 12, 11, 4, 0, tzinfo=tv.datetime.timezone.utc)

    def setUp(self):
        self.folder = tempfile.mkdtemp()

    def read(self, name):
        with open(os.path.join(self.folder, name), encoding="utf-8") as f:
            return f.read()

    def test_picks_are_kept_once_in_order(self):
        tv.pick(self.folder, picked("a"))
        tv.pick(self.folder, picked("b"))
        tv.pick(self.folder, picked("a", "Renamed"))
        self.assertEqual([(c["channel_id"], c["channel_name"]) for c in tv.load_picked(self.folder)],
                         [("b", "Name"), ("a", "Renamed")])
        tv.unpick(self.folder, "b")
        self.assertEqual([c["channel_id"] for c in tv.load_picked(self.folder)], ["a"])

    def test_playlist_plays_each_channel_through_the_plugin(self):
        tv.pick(self.folder, dict(picked("c1", 'Quote " & Co\nNext'), channel_image='https://img/c1.png?a=1&b="2"'))
        tv.refresh(StubClient(), self.folder, "Off air", self.NOW)
        self.assertEqual(self.read("channels.m3u"), "#EXTM3U\n"
                         '#EXTINF:-1 tvg-id="c1" tvg-logo="https://img/c1.png?a=1&b=\'2\'",Quote " & Co Next\n'
                         "plugin://plugin.video.chzzk/play_live?id=c1\n")
        self.assertEqual(sorted(os.listdir(self.folder)), ["channels.m3u", "guide.xml", "tv_channels.json"])

    def test_guide_shows_the_live_from_its_start_and_off_air_otherwise(self):
        tv.pick(self.folder, picked("c1"))
        tv.pick(self.folder, picked("off"))
        tv.refresh(StubClient(), self.folder, "Off air", self.NOW)
        guide = xml.dom.minidom.parseString(self.read("guide.xml").encode("utf-8"))
        programmes = [(p.getAttribute("channel"), p.getAttribute("start"), p.getAttribute("stop"),
                       p.getElementsByTagName("title")[0].firstChild.data)
                      for p in guide.getElementsByTagName("programme")]
        self.assertEqual(programmes, [
            ("c1", "20261211115423 +0900", "20261211050000 +0000", "c1 title"),
            ("off", "20261211040000 +0000", "20261211050000 +0000", "Off air"),
        ])
        self.assertEqual([c.getAttribute("id") for c in guide.getElementsByTagName("channel")], ["c1", "off"])

    def test_refused_channel_shows_off_air_and_no_answer_keeps_the_files(self):
        tv.pick(self.folder, picked("gone"))
        tv.pick(self.folder, dict(picked("c1"), channel_name="Bad\x01name"))
        tv.refresh(StubClient(), self.folder, "Off air", self.NOW)
        guide = xml.dom.minidom.parseString(self.read("guide.xml").encode("utf-8"))
        # The live first.
        self.assertEqual([t.firstChild.data for t in guide.getElementsByTagName("title")], ["c1 title", "Off air"])
        self.assertEqual(guide.getElementsByTagName("display-name")[0].firstChild.data, "Badname")
        tv.pick(self.folder, picked("down"))
        with self.assertRaises(chzzk.ChzzkError):
            tv.refresh(StubClient(), self.folder, "Off air", self.NOW)
        self.assertNotIn("down", self.read("channels.m3u"))
        self.assertEqual(sorted(os.listdir(self.folder)), ["channels.m3u", "guide.xml", "tv_channels.json"])

    def test_start_is_never_after_now(self):
        tv.pick(self.folder, picked("c1"))
        early = tv.datetime.datetime(2026, 12, 11, 2, 0, tzinfo=tv.datetime.timezone.utc)
        tv.refresh(StubClient(), self.folder, "Off air", early)
        self.assertIn('start="20261211020000 +0000"', self.read("guide.xml"))

    def test_unknown_start_is_now(self):
        self.assertEqual(tv.opened("", self.NOW), self.NOW)
        self.assertEqual(tv.opened("2026-13-40 00:00:00", self.NOW), self.NOW)

    def test_lives_first_with_their_thumbnails_as_logos(self):
        client = StubClient([followed("f1", False), followed("c1", True), followed("f2", False), followed("c2", True)],
                            lives={"c1": {"thumbnail": "https://thumb/c1.jpg"}})
        tv.refresh(client, self.folder, "Off air", self.NOW)
        entries = [line for line in self.read("channels.m3u").splitlines() if line.startswith("#EXTINF")]
        # The lives by viewers (c2 500, c1 10), then the rest in their order.
        self.assertEqual([e.split('"')[1] for e in entries], ["c2", "c1", "f1", "f2"])
        # A live without a thumbnail, and the channels off air, keep the channel's image.
        self.assertEqual([e.split('tvg-logo="')[1].split('"')[0] for e in entries],
                         ["https://img/c2.png", "https://thumb/c1.jpg", "https://img/f1.png", "https://img/f2.png"])

    def test_channels_off_air_have_grey_logos(self):
        client = StubClient([followed("f1", False), followed("f2", False), followed("c1", True)])
        with unittest.mock.patch.object(tv.logos, "off_air", return_value={"https://img/f1.png": "special://grey.png"}) as off_air:
            tv.refresh(client, self.folder, "Off air", self.NOW)
        off_air.assert_called_once_with(self.folder, ["https://img/f1.png", "https://img/f2.png"])
        self.assertEqual([line.split('tvg-logo="')[1].split('"')[0] for line in self.read("channels.m3u").splitlines()
                          if line.startswith("#EXTINF")],
                         ["https://img/c1.png", "special://grey.png", "https://img/f2.png"])

    def test_logged_in_shows_the_followed_channels_only_and_asks_the_live_ones(self):
        tv.pick(self.folder, picked("p"))
        client = StubClient([followed("f1", False), followed("c1", True)])
        tv.refresh(client, self.folder, "Off air", self.NOW)
        self.assertEqual([line.rsplit("=", 1)[1] for line in self.read("channels.m3u").splitlines()
                          if line.startswith("plugin://")], ["c1", "f1"])
        self.assertEqual(client.asked, ["c1"])

    def test_expired_cookies_keep_the_picked_channels(self):
        tv.pick(self.folder, picked("p"))
        tv.refresh(StubClient(error=chzzk.ChzzkError(401, "권한이 없습니다.")), self.folder, "Off air", self.NOW)
        self.assertIn("id=p", self.read("channels.m3u"))
        with self.assertRaises(chzzk.ChzzkError):
            tv.refresh(StubClient(error=chzzk.ChzzkError(None, "timeout")), self.folder, "Off air", self.NOW)


class LogosTest(unittest.TestCase):
    URL = "https://nng-phinf.pstatic.net/a.png"

    def setUp(self):
        self.folder = tempfile.mkdtemp()

    @unittest.skipUnless(tv.logos.Image, "needs Pillow")
    def test_grey_picture_is_dark_colourless_and_as_transparent(self):
        source = tv.logos.Image.new("RGBA", (2, 1), (255, 0, 0, 255))
        source.putpixel((1, 0), (255, 255, 255, 0))
        data = io.BytesIO()
        source.save(data, "PNG")
        with tv.logos.Image.open(io.BytesIO(tv.logos.grey(data.getvalue()))) as made:
            self.assertEqual(made.mode, "LA")
            self.assertEqual([made.getpixel((x, 0))[1] for x in (0, 1)], [255, 0])
            self.assertLess(made.getpixel((1, 0))[0], 128)

    def test_made_once_and_only_from_the_picture_server(self):
        with unittest.mock.patch.object(tv.logos, "Image", unittest.mock.Mock(DecompressionBombError=ValueError)), \
                unittest.mock.patch.object(tv.logos, "grey", return_value=b"png"), \
                unittest.mock.patch.object(tv.logos.urllib.request, "urlopen", side_effect=lambda *a, **k: io.BytesIO(b"x")) as get:
            for _ in range(2):
                found = tv.logos.off_air(self.folder, [self.URL, "https://example.org/a.png", ""])
        self.assertEqual(list(found), [self.URL])
        self.assertEqual(get.call_count, 1)
        self.assertEqual(os.listdir(os.path.join(self.folder, tv.logos.FOLDER)), [found[self.URL].rsplit("/", 1)[1]])

    def test_no_network_or_no_pillow_keeps_the_pictures(self):
        with unittest.mock.patch.object(tv.logos, "Image", unittest.mock.Mock(DecompressionBombError=ValueError)), \
                unittest.mock.patch.object(tv.logos.urllib.request, "urlopen", side_effect=tv.logos.urllib.error.URLError("down")) as get:
            self.assertEqual(tv.logos.off_air(self.folder, [self.URL, self.URL + "2"]), {})
        self.assertEqual(get.call_count, 1)
        with unittest.mock.patch.object(tv.logos, "Image", None):
            self.assertEqual(tv.logos.off_air(self.folder, [self.URL]), {})


class FakeChatServer:
    """One WebSocket client at a time, speaking as kr-ss<N>.chat.naver.com
    did (checked 2026-12-11). It answers the join, then runs `script`: frames
    to send, or None to wait for the client's next message."""

    def __init__(self, script):
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.received = []
        self.script = script
        threading.Thread(target=self.serve, daemon=True).start()

    def connect(self, host):
        self.host = host
        return chat.WebSocket("127.0.0.1", port=self.listener.getsockname()[1], timeout=0.5, secure=False)

    def serve(self):
        conn, _ = self.listener.accept()
        self.conn = conn
        request = b""
        while b"\r\n\r\n" not in request:
            chunk = conn.recv(4096)
            if not chunk:
                return
            request += chunk
        key = request.split(b"Sec-WebSocket-Key: ")[1].split(b"\r\n")[0]
        accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        self.buffer = b""
        try:
            self.converse()
        except (EOFError, OSError):
            pass  # The client closed.
        finally:
            conn.close()
            self.listener.close()

    def converse(self):
        conn = self.conn
        self.receive()
        self.send({"cmd": chat.CONNECTED, "retCode": 0, "bdy": {"sid": "s1"}})
        for step in self.script:
            if step is None:
                self.receive()
            else:
                conn.sendall(step if isinstance(step, bytes) else frame(json.dumps(step).encode()))

    def send(self, command):
        self.conn.sendall(frame(json.dumps(command).encode()))

    def receive(self):
        """A client frame, unmasked: JSON text, or (opcode, payload) otherwise."""
        def read(size):
            while len(self.buffer) < size:
                chunk = self.conn.recv(4096)
                if not chunk:
                    raise EOFError("closed")
                self.buffer += chunk
            data, self.buffer = self.buffer[:size], self.buffer[size:]
            return data
        first, second = read(2)
        assert second & 0x80, "client frames are masked"
        size = second & 0x7F
        if size == 126:
            size = struct.unpack("!H", read(2))[0]
        mask = read(4)
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(read(size)))
        self.received.append(json.loads(data) if first & 0x0F == 1 else (first & 0x0F, data))


def frame(data, opcode=1, final=True):
    size = len(data)
    head = struct.pack("!BB", (0x80 if final else 0) | opcode, size) if size < 126 else \
        struct.pack("!BBH", (0x80 if final else 0) | opcode, 126, size)
    return head + data


def chat_entry(nick, msg):
    return {"uid": "u", "msg": msg, "msgTypeCode": 1, "profile": json.dumps({"nickname": nick}),
            "extras": "{}"}


class ChatTest(unittest.TestCase):
    def test_server_follows_the_web_client(self):
        self.assertEqual(chat.server("N2v6De"), "kr-ss2.chat.naver.com")

    def test_message_without_emoticons_and_empty_ones_dropped(self):
        self.assertEqual(chat.message_item(chat_entry("닉", "안녕 {:d_47:} 하세요\n")),
                         {"nick": "닉", "text": "안녕 하세요", "emotes": [], "donation": False, "amount": 0, "gift": None})
        self.assertIsNone(chat.message_item(chat_entry("닉", "{:d_47:}")))
        self.assertEqual(chat.message_item({"msg": "", "profile": "null"}, donation=True),
                         {"nick": "", "text": "", "emotes": [], "donation": True, "amount": 0, "gift": None})
        # As a donation came on 2026-12-26: anonymous, 1,000 cheese.
        entry = {"msg": "hi", "profile": None, "extras": json.dumps({"payAmount": 1000, "isAnonymous": True})}
        self.assertEqual(chat.message_item(entry, donation=True)["amount"], 1000)
        self.assertEqual(chat.message_item(dict(entry, extras='{"payAmount": 0}'), donation=True)["amount"], 0)
        self.assertEqual(chat.message_item(dict(entry, extras="broken"), donation=True)["amount"], 0)

    def test_emoticons_with_their_pictures(self):
        def item(msg, emojis):
            return chat.message_item({"msg": msg, "profile": None, "extras": json.dumps({"emojis": emojis})})
        got = item("{:a:}{:b:} hi \ue000{:none:} {:a:}", {"a": "https://x/a.png", "b": "https://x/b.gif"})
        self.assertEqual((got["text"], got["emotes"]),
                         ("\ue000\ue000 hi \ue000", ["https://x/a.png", "https://x/b.gif", "https://x/a.png"]))
        for emojis in (None, [], "a", {"a": 1}, {"a": None}):
            with self.subTest(emojis):
                self.assertIsNone(item("{:a:}", emojis))

    def test_gifted_subscriptions(self):
        """As the web client reads them (msgTypeCode 12)."""
        def gift(**extras):
            item = chat.message_item({"msg": "", "profile": None, "extras": json.dumps(extras)}, donation=True)
            return item["donation"], item["gift"]
        self.assertEqual(gift(giftType="SUBSCRIPTION_GIFT", giftTierName="T1", quantity=10),
                         (True, {"tier": "T1", "quantity": 10, "receiver": ""}))
        self.assertEqual(gift(giftType="SUBSCRIPTION_GIFT_RECEIVER", giftTierName="T1", receiverNickname="닉"),
                         (True, {"tier": "T1", "quantity": 1, "receiver": "닉"}))
        self.assertEqual(chat.message_item({"msg": "hi", "profile": "not json"})["nick"], "")

    def test_joins_answers_pings_and_reads_chats_until_closed(self):
        big = "가" * 100  # Past 125 bytes: the 16-bit length.
        long_chat = json.dumps({"cmd": chat.CHAT, "bdy": [chat_entry("c", big)]}).encode()
        server = FakeChatServer([
            {"cmd": chat.PING},
            None,
            frame(b"", opcode=9),
            None,
            {"cmd": chat.CHAT, "bdy": [chat_entry("a", "first"), chat_entry("b", "second")]},
            {"cmd": 94008, "bdy": {}},
            {"cmd": chat.DONATION, "bdy": [chat_entry("d", "thanks")]},
            frame(long_chat[:50], final=False) + frame(long_chat[50:], opcode=0),
            None,  # Silent past the timeout: the client pings.
        ])
        room = chat.Chat("N2v6De", "tok", connect=server.connect)
        got = []
        reader = threading.Thread(target=lambda: got.extend(room))
        reader.start()
        for _ in range(100):
            if len(server.received) == 4:
                break
            threading.Event().wait(0.05)
        room.close()
        reader.join(5)
        self.assertFalse(reader.is_alive())
        self.assertEqual(server.host, "kr-ss2.chat.naver.com")
        join = server.received[0]
        self.assertEqual((join["cmd"], join["cid"], join["bdy"]["accTkn"], join["bdy"]["auth"]),
                         (chat.CONNECT, "N2v6De", "tok", "READ"))
        self.assertEqual(server.received[1]["cmd"], chat.PONG)
        self.assertEqual(server.received[2], (10, b""))
        self.assertEqual(server.received[3]["cmd"], chat.PING)
        self.assertEqual([(m["nick"], m["text"], m["donation"]) for m in got],
                         [("a", "first", False), ("b", "second", False), ("d", "thanks", True), ("c", big, False)])

    def test_silent_connection_ends_after_an_unanswered_ping(self):
        server = FakeChatServer([None, None])
        room = chat.Chat("N2v6De", "tok", connect=server.connect)
        self.assertEqual(list(room), [])
        self.assertEqual(server.received[1]["cmd"], chat.PING)
        room.close()

    def test_close_from_another_thread_ends_the_wait(self):
        server = FakeChatServer([None])
        room = chat.Chat("N2v6De", "tok", connect=server.connect)
        room.ws.sock.settimeout(None)
        threading.Timer(0.2, room.close).start()
        self.assertEqual(list(room), [])


def truetype(widths, units=1000, ascender=800, descender=-200):
    """A font with just the tables bubbles.Font reads: widths maps characters
    to advances, glyph 0 (missing) advances 500."""
    chars = sorted(widths, key=ord)
    advances = [500] + [widths[c] for c in chars]
    head = bytes(18) + struct.pack(">H", units) + bytes(34)
    hhea = bytes(4) + struct.pack(">hh", ascender, descender) + bytes(26) + struct.pack(">H", len(advances))
    hmtx = b"".join(struct.pack(">Hh", a, 0) for a in advances)
    # Format 4, one segment per character (delta maps it to its glyph), then the end.
    codes = [ord(c) for c in chars] + [0xFFFF]
    deltas = [(i + 1 - code) & 0xFFFF for i, code in enumerate(codes[:-1])] + [1]
    n = len(codes)
    sub = struct.pack(">HHHHHHH", 4, 16 + 8 * n, 0, 2 * n, 0, 0, 0)
    sub += struct.pack(f">{n}H", *codes) + b"\0\0" + struct.pack(f">{n}H", *codes)
    sub += struct.pack(f">{n}H", *deltas) + bytes(2 * n)
    cmap = struct.pack(">HHHHI", 0, 1, 3, 1, 12) + sub
    tables = [(b"cmap", cmap), (b"head", head), (b"hhea", hhea), (b"hmtx", hmtx)]
    offset = 12 + 16 * len(tables)
    directory, body = b"", b""
    for tag, data in tables:
        directory += tag + struct.pack(">III", 0, offset + len(body), len(data))
        body += data
    return struct.pack(">IHHHH", 0x10000, len(tables), 0, 0, 0) + directory + body


# At size 10 for 1000 units: "가" 10 px, "a" 5 px, " " 2.5 px, a line 10 px.
FONT = truetype({"가": 1000, "a": 500, " ": 250, "b": 500})


class BubblesTest(unittest.TestCase):
    def setUp(self):
        self.font = bubbles.Font(FONT, 10)

    def test_kodi_tags_in_chat_show_as_typed(self):
        self.assertEqual(bubbles.plain("a[CR]b [color red]x[/COLOR] [B]"), "a［CR]b ［color red]x［/COLOR] ［B]")
        self.assertEqual(bubbles.plain("[Bob] [CRAZY] [1]"), "[Bob] [CRAZY] [1]")

    def test_widths_from_the_font(self):
        self.assertEqual(self.font.line_height, 10)
        self.assertEqual(self.font.width("가a a"), 22.5)
        self.assertEqual(self.font.width("?"), 5)  # Not in the font: the missing glyph.

    def test_wrap_at_spaces_and_inside_long_words(self):
        self.assertEqual(bubbles.wrap("aa aa aa", self.font, 30), ["aa aa", "aa"])
        self.assertEqual(bubbles.wrap("a 가가가가가", self.font, 30), ["a 가가", "가가가"])
        self.assertEqual(bubbles.wrap("aaaaaa", self.font, 30), ["aaaaaa"])
        self.assertEqual(bubbles.wrap("", self.font, 30), [""])

    def test_stack_newest_at_the_bottom_with_nicknames_over(self):
        messages = [{"nick": "x", "text": "aa", "donation": False},
                    {"nick": "", "text": "가 가", "donation": True},
                    {"nick": "y", "text": "가가가가가가가가가가가가", "donation": False}]
        line = self.font.line_height
        pad_x, pad_y, slack = bubbles.PADDING_X, bubbles.PADDING_Y, bubbles.SLACK
        width = 2 * pad_x + slack + 100  # Ten "가" a line.
        placed = bubbles.stack(messages, self.font, self.font, self.font, width, 0, 1000)
        newest, middle, oldest = placed
        self.assertEqual(newest[1], ["가가가가가가가가가가", "가가"])
        self.assertEqual(newest[2:], (1000 - 2 * line - 2 * pad_y, 100 + slack + 2 * pad_x, 2 * line + 2 * pad_y,
                                      1000 - 2 * line - 2 * pad_y - bubbles.NICK_GAP - line))
        # No nickname to show: nothing over the bubble.
        self.assertEqual(middle[5], None)
        self.assertEqual(middle[2] + middle[4], newest[5] - bubbles.GAP)
        self.assertEqual(oldest[0]["nick"], "x")
        # Without nicknames, and only what fits.
        self.assertEqual([p[5] for p in bubbles.stack(messages, self.font, self.font, None, width, 0, 1000)], [None] * 3)
        self.assertEqual(len(bubbles.stack(messages, self.font, self.font, None, width, 1000 - 50, 1000)), 1)

    def test_a_long_head_wraps(self):
        message = {"nick": "", "text": "a", "head": "aa aa aa", "donation": True}
        width = 2 * bubbles.PADDING_X + bubbles.SLACK + 30
        self.assertEqual(bubbles.stack([message], self.font, self.font, None, width, 0, 1000)[0][1],
                         ["aa aa", "aa", "a"])

    def test_donation_is_bold_with_its_amount_first(self):
        bold = bubbles.Font(FONT, 10, bold=True)
        self.assertAlmostEqual(bold.width("aa"), self.font.width("aa") + 2 * 10 / 24)

        def lines(text, head):
            message = {"nick": "", "text": text, "head": head, "donation": True}
            (_, got, _, _, height, _), = bubbles.stack([message], self.font, bold, None, 300, 0, 1000)
            self.assertEqual(height, len(got) * 10 + 2 * bubbles.DONATION_PADDING_Y)
            return got
        self.assertEqual(lines("가 가", "1,000"), ["1,000", "가 가"])
        self.assertEqual(lines("", "1,000"), ["1,000"])
        self.assertEqual(lines("", ""), [""])


class EmotesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = os.path.join(folder.name, "new")
        self.asked = []
        self.emotes = emotes.Emotes(self.folder)
        patch = unittest.mock.patch("urllib.request.urlopen", self.open)
        patch.start()
        self.addCleanup(patch.stop)

    def open(self, url, timeout):
        self.asked.append(url)
        if "bad" in url:
            raise OSError("no")
        return io.BytesIO(b"x" * (emotes.MAX_SIZE + 1) if "big" in url else b"picture")

    def test_downloads_each_picture_once(self):
        url = "https://ssl.pstatic.net/icon/b_15.GIF?type=f60_60"
        path = self.emotes.path(url)
        self.assertTrue(path.startswith(self.folder) and path.endswith(".gif"))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"picture")
        self.assertEqual(self.emotes.path(url), path)
        self.assertEqual(emotes.Emotes(self.folder).path(url), path)
        self.assertEqual(self.asked, [url])

    def test_a_failed_one_is_not_asked_for_again(self):
        for url in ("https://a.pstatic.net/bad.png", "https://a.pstatic.net/big.png"):
            self.assertIsNone(self.emotes.path(url))
            self.assertIsNone(self.emotes.path(url))
        self.assertEqual(len(self.asked), 2)

    def test_only_pictures_of_naver(self):
        for url in ("http://a.pstatic.net/a.png", "https://evil.com/a.png", "https://evilpstatic.net/a.png",
                    "https://a.pstatic.net@evil.com/a.png", "https://a.pstatic.net/a.py", "https://[/a.png",
                    "file:///etc/a.png", ""):
            with self.subTest(url):
                self.assertIsNone(self.emotes.path(url))
        self.assertEqual(self.asked, [])

    def test_leaves_out_what_has_no_picture(self):
        good, bad = "https://a.pstatic.net/a.png", "https://a.pstatic.net/bad.png"

        def resolve(text, urls, donation=False):
            return self.emotes.resolve({"text": text, "emotes": urls, "donation": donation})
        e = bubbles.EMOTE
        self.assertEqual(resolve(f"{e}{e} hi {e}", [bad, good, bad]),
                         {"text": f"{e} hi", "emotes": [self.emotes.path(good)], "donation": False})
        self.assertIsNone(resolve(e, [bad]))
        self.assertEqual(resolve(e, [bad], True)["text"], "")


class OverlayTest(unittest.TestCase):
    """overlay.py's bubbles, with Kodi's controls recording what they are given."""

    def setUp(self):
        class Control:
            def __init__(self, x, y, w, h, *args, **kwargs):
                self.at, self.size, self.args, self.visible, self.texts = (x, y), (w, h), args, True, []

            def setPosition(self, x, y):
                self.at = (x, y)

            def setWidth(self, w):
                self.size = (w, self.size[1])

            def setHeight(self, h):
                self.size = (self.size[0], h)

            def setVisible(self, visible):
                self.visible = visible

            def setColorDiffuse(self, color):
                pass

            def setText(self, text):
                self.texts.append(text)

            def setImage(self, path, cache):
                self.args = (path,)
            setLabel = setText
        gui = types.ModuleType("xbmcgui")
        gui.ControlImage = gui.ControlTextBox = gui.ControlLabel = Control
        modules = {name: types.ModuleType(name) for name in ("xbmc", "xbmcaddon", "xbmcvfs")}
        spec = importlib.util.spec_from_file_location("chzzk_overlay", os.path.join(PLUGIN, "overlay.py"))
        module = importlib.util.module_from_spec(spec)
        with unittest.mock.patch.dict(sys.modules, dict(modules, xbmcgui=gui)):
            spec.loader.exec_module(module)
        self.added = []
        window = types.SimpleNamespace(addControls=self.added.extend)
        self.module = module
        self.slot = module.Slot(window, "")
        self.font = bubbles.Font(FONT, 10)

    def show(self, message, bottom):
        placed, = bubbles.stack([message], self.font, self.font, None, 300, 0, bottom)
        if self.slot.message is not message:
            self.slot.hide()
            self.slot.fill(placed, 300, self.font)
            self.assertFalse(any(control.visible for control in self.slot.controls()))
        self.slot.show(100, placed)
        return placed

    def message(self, text, *paths):
        return {"nick": "", "text": text, "emotes": list(paths), "donation": False}

    def test_a_bubble_keeps_its_text_and_only_moves(self):
        message = self.message("aa")
        self.show(message, 500)
        size, (x, y) = self.slot.text.size, self.slot.text.at
        self.show(message, 400)
        self.assertEqual((self.slot.text.texts, self.slot.text.size, self.slot.text.at), (["aa"], size, (x, y - 100)))

    def test_each_message_fills_one_bubble(self):
        overlay = self.module.Overlay(None, "a")
        overlay.stopped.set()  # No waiting.
        overlay.font = overlay.bold_font = self.font
        overlay.nick_font, overlay.width, overlay.x, overlay.top, overlay.bottom = None, 300, 0, 0, 70
        overlay.slots = collections.deque(self.module.Slot(None, "") for _ in range(4))
        for text in ("a", "aa", "aaa"):  # Two fit.
            overlay.messages.append(self.message(text))
            overlay.slots.rotate(1)
            overlay.draw()
        self.assertEqual([slot.text.texts for slot in overlay.slots], [["aaa"], ["aa"], ["a"], []])
        self.assertEqual([slot.shown for slot in overlay.slots], [True, True, False, False])

    def test_emoticons_go_over_the_gaps_of_the_text(self):
        self.show(self.message(f"aa {bubbles.EMOTE}{bubbles.EMOTE}", "1.png", "2.gif"), 500)
        x, y = self.slot.text.at
        first, second = self.slot.emotes
        self.assertEqual(self.added, [first, second])
        self.assertEqual((first.args, first.size, second.args), (("1.png",), (10, 10), ("2.gif",)))
        # "aa " is 12.5 px and a gap 10.
        self.assertEqual([first.at[0] - x, second.at[0] - x], [12, 22])
        self.assertEqual(self.slot.text.texts, ["aa " + bubbles.BLANK * 4])
        # The next message takes the same controls over.
        self.show(self.message(bubbles.EMOTE, "3.png"), 500)
        self.assertEqual((self.slot.emotes, first.args, first.visible, second.visible),
                         ([first, second], ("3.png",), True, False))
        self.slot.hide()
        self.assertFalse(first.visible)


class HlsTest(ApiCase):
    def setUp(self):
        super().setUp()
        self.hls = hls.Server()
        self.hls.start()
        self.addCleanup(self.hls.stop)
        self.base = self.api_url.replace("/service", "/hls/")
        answers = {
            "/hls/master.m3u8": "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nsub/chunk.m3u8?t=1\n",
            "/hls/sub/chunk.m3u8": '#EXTM3U\n#EXT-X-MAP:URI="init.m4s"\n#EXTINF:2.0,\na.m4v\n#EXTINF:2.0,\nb.m4v?t=1\n',
        }
        for path, body in answers.items():
            ANSWERS[path] = lambda query, body=body: (200, body)
            self.addCleanup(ANSWERS.pop, path)

    def get(self, url):
        with urllib.request.urlopen(url, timeout=5) as response:
            self.assertEqual(response.headers["Content-Type"], chzzk.HLS)
            return response.read().decode().splitlines()

    def test_playlists_pass_through_and_segments_do_not(self):
        variant = self.get(self.hls.proxied(self.base + "master.m3u8"))[-1]
        self.assertEqual(variant, self.hls.proxied(self.base + "sub/chunk.m3u8?t=1"))
        lines = self.get(variant)
        self.assertEqual(lines[1], f'#EXT-X-MAP:URI="{self.base}sub/init.m4s"')
        # What FFmpeg takes for the extension is after the last dot.
        self.assertEqual([lines[3], lines[5]], [self.base + "sub/a.m4v?ext=.m4s", self.base + "sub/b.m4v?t=1&ext=.m4s"])

    def test_errors_and_foreign_requests(self):
        cases = {self.hls.proxied(self.base + "gone.m3u8"): 404,
                 self.hls.proxied("file:///etc/passwd"): 404,
                 f"http://127.0.0.1:{self.hls.server_port}/live.m3u8?url={self.base}master.m3u8": 404,
                 self.hls.proxied("http://127.0.0.1:1/x.m3u8"): 502}
        for url, status in cases.items():
            with self.subTest(url), self.assertRaises(urllib.error.HTTPError) as caught:
                self.get(url)
            self.assertEqual(caught.exception.code, status)


def load_service(kodi, player):
    """service.py, with player as Kodi's xbmc.Player."""
    modules = dict(kodi.modules, overlay=types.ModuleType("overlay"))
    modules["xbmc"].Player, modules["xbmc"].Monitor = player, object
    with unittest.mock.patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location("chzzk_service", os.path.join(PLUGIN, "service.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class RawLiveTest(unittest.TestCase):
    """service.py's player, when another program gives Kodi a CHZZK link."""

    def start(self, playing):
        calls = []

        class Player:
            def getPlayingFile(self):
                if playing is None:
                    raise RuntimeError("Kodi is not playing any file")
                return playing

            def stop(self):
                calls.append("stop")

            def play(self, url, item=None):
                calls.append((url, item))

        load_service(FakeKodi({}, ""), Player).Player(lambda url: "proxied:" + url).onPlayBackStarted()
        return calls

    def test_stops_and_plays_it_as_the_plugin_would(self):
        for host in ("livecloud.pstatic.net", "nvelop-livecloud.pstatic.net"):
            url = f"https://{host}/chzzk/lip2_kr/a/b_hls_playlist.m3u8?hdnts=1"
            stop, (played, item) = self.start(url)
            self.assertEqual((stop, played, item.mime), ("stop", "proxied:" + url, chzzk.HLS))
            self.assertEqual(item.props, {"inputstream": "inputstream.ffmpegdirect",
                                          "inputstream.ffmpegdirect.manifest_type": "hls",
                                          "inputstream.ffmpegdirect.is_realtime_stream": "true"})

    def test_plays_a_web_link_through_the_plugin(self):
        channel_id = "a7e175625fdea5a7d98428302b7aa57f"
        live = "plugin://plugin.video.chzzk/play_live?id=" + channel_id
        for url, route in {f"https://chzzk.naver.com/live/{channel_id}": live,
                           f"https://m.chzzk.naver.com/live/{channel_id.upper()}/?a=1#b": live,
                           "https://chzzk.naver.com/video/99": "plugin://plugin.video.chzzk/play_video?no=99"}.items():
            with self.subTest(url):
                self.assertEqual(self.start(url), ["stop", (route, None)])

    def test_leaves_everything_else(self):
        live = "https://livecloud.pstatic.net/chzzk/a.m3u8"
        for url in (None, "", "/video/a.mkv", "pvr://channels/tv/1.pvr", "https://other/chzzk/a.m3u8",
                    "https://chzzk.naver.com/", "https://chzzk.naver.com/live/abc", "https://chzzk.naver.com/lives",
                    "https://other/?u=https://chzzk.naver.com/video/99",
                    "https://livecloud.pstatic.net/other/a.m3u8",
                    # What it plays itself: playing it again would never end.
                    "http://127.0.0.1:1/t/live.m3u8?url=" + urllib.parse.quote(live, safe="")):
            with self.subTest(url):
                self.assertEqual(self.start(url), [])


class ChatChannelTest(unittest.TestCase):
    """Which channel's chat service.py's player shows, as Kodi 21 calls it: a
    live that fails to open gets a start and a stop, and never an error."""

    def setUp(self):
        class Player:
            def getPlayingFile(self):
                raise RuntimeError("Kodi is not playing any file")

        kodi = FakeKodi({}, "")
        module = load_service(kodi, Player)
        self.home, self.key = kodi.home, module.CHAT_PROPERTY
        self.player = module.Player(None)
        self.player.show = lambda: None

    def test_shows_the_live_that_started(self):
        self.home[self.key] = "a"
        self.player.onPlayBackStarted()
        self.player.onAVStarted()
        self.assertEqual(self.player.channel_id, "a")

    def test_a_failed_live_leaves_nothing_for_the_next_video(self):
        self.home[self.key] = "a"
        self.player.onPlayBackStarted()
        self.player.onPlayBackStopped()
        self.player.onPlayBackStarted()
        self.player.onAVStarted()
        self.assertIsNone(self.player.channel_id)

    def test_switching_lives_keeps_the_next_one(self):
        self.home[self.key] = "a"
        self.player.onPlayBackStarted()
        self.player.onAVStarted()
        # play_live sets the next channel before the playing live stops.
        self.home[self.key] = "b"
        self.player.onPlayBackStopped()
        self.player.onPlayBackStarted()
        self.player.onAVStarted()
        self.assertEqual(self.player.channel_id, "b")


class ServiceTest(unittest.TestCase):
    def test_a_slow_refresh_does_not_hold_up_callbacks(self):
        kodi = FakeKodi({}, "")
        module = load_service(kodi, object)
        refreshing, finish = threading.Event(), threading.Event()
        updates, waits = [], []

        def update():
            updates.append(threading.current_thread())
            refreshing.set()
            finish.wait(5)

        class Monitor:
            def __init__(self, player, updater):
                self.updater = updater

            def waitForAbort(self, timeout):
                waits.append(timeout)
                if len(waits) == 1:
                    # Kodi would hand over its callbacks here.
                    self.busy = refreshing.wait(5) and not finish.is_set()
                    self.updater.due.set()
                    refreshing.clear()
                    finish.set()
                    return False
                # The settings change during the first refresh starts another.
                return refreshing.wait(5)

        monitors = []
        module.update = update
        module.Player = lambda proxied: types.SimpleNamespace(end=lambda: None)
        module.Monitor = lambda *args: monitors.append(Monitor(*args)) or monitors[0]
        module.main()
        self.assertTrue(monitors[0].busy)
        self.assertEqual(len(updates), 2)
        self.assertNotIn(threading.current_thread(), updates)
        self.assertLessEqual(max(waits), 0.02)
        self.assertFalse(monitors[0].updater.is_alive())
        self.assertEqual(kodi.home, {})


class FakeKodi:
    """Just enough of xbmc, xbmcaddon, xbmcgui and xbmcplugin for default.py."""

    def __init__(self, settings, profile, home=None):
        self.items = []
        self.builtins = []
        self.resolved = None
        self.ended = None
        self.notifications = []
        self.home = dict(home or {})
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

        class Tag:
            def __init__(self):
                self.info = {}

            def __getattr__(self, name):
                return lambda *args: self.info.__setitem__(name, args[0] if len(args) == 1 else args)

        class ListItem:
            def __init__(self, label="", path=""):
                self.label, self.path, self.props, self.mime = label, path, {}, None

            def setArt(self, art):
                self.art = art

            def getVideoInfoTag(self):
                if not hasattr(self, "tag"):
                    self.tag = Tag()
                return self.tag

            def setProperty(self, key, value):
                self.props[key] = value

            def addContextMenuItems(self, items):
                self.menu = items

            def setMimeType(self, mime):
                self.mime = mime

            def setContentLookup(self, value):
                pass

        class Dialog:
            def notification(self, heading, message, icon=None):
                kodi.notifications.append(message)

            def input(self, heading, *args, **kwargs):
                return "검색어"

        class Addon:
            def getSetting(self, key):
                return settings.get(key, "")

            def getLocalizedString(self, string_id):
                return f"#{string_id} %s" if string_id in (32030, 32043, 32044) else f"#{string_id}"

            def getAddonInfo(self, key):
                return {"id": "plugin.video.chzzk", "name": "CHZZK", "profile": profile}[key]

        def add(handle, url, item, isFolder):
            kodi.items.append((url, item, isFolder))

        def resolve(handle, succeeded, item):
            kodi.resolved = (succeeded, item)

        def end(handle, succeeded=True):
            kodi.ended = succeeded

        self.modules = {
            "xbmc": types.SimpleNamespace(log=lambda *a: None, LOGWARNING=2, executebuiltin=kodi.builtins.append),
            "xbmcaddon": types.SimpleNamespace(Addon=Addon),
            "xbmcgui": types.SimpleNamespace(ListItem=ListItem, Dialog=Dialog, Window=Window,
                                             NOTIFICATION_ERROR="error"),
            "xbmcplugin": types.SimpleNamespace(addDirectoryItem=add, setResolvedUrl=resolve,
                                                endOfDirectory=end, setContent=lambda *a: None),
            "xbmcvfs": types.SimpleNamespace(translatePath=lambda path: path),
        }


class PluginTest(ApiCase):
    def setUp(self):
        super().setUp()
        self.profile = tempfile.mkdtemp()

    def run_plugin(self, path, query="", settings=None, home=None):
        kodi = FakeKodi(settings or {}, self.profile, home)
        saved_modules = {name: sys.modules.get(name) for name in kodi.modules}
        saved_argv = sys.argv
        real_client = chzzk.Chzzk
        sys.modules.update(kodi.modules)
        sys.argv = [f"plugin://plugin.video.chzzk/{path}", "1", query]
        # default.py makes its client from the cookies alone; point it at the fake API.
        chzzk.Chzzk = lambda nid_aut, nid_ses: real_client(nid_aut, nid_ses, api=self.api_url,
                                                           vod_playback=self.vod_url,
                                                           polling=self.polling_url, timeout=5)
        try:
            # By path: other add-ons on sys.path have a default.py too.
            spec = importlib.util.spec_from_file_location("chzzk_default", os.path.join(PLUGIN, "default.py"))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.main()
        finally:
            chzzk.Chzzk = real_client
            sys.argv = saved_argv
            for name, module in saved_modules.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module
        return kodi

    def test_root_shows_followings_only_with_cookies(self):
        routes = [url for url, _, _ in self.run_plugin("").items]
        self.assertEqual(routes, ["plugin://plugin.video.chzzk/popular", "plugin://plugin.video.chzzk/popular_categories",
                                  "plugin://plugin.video.chzzk/search_lives",
                                  "plugin://plugin.video.chzzk/search_channels"])
        routes = [url for url, _, _ in self.run_plugin("", settings={"nid_aut": "a", "nid_ses": "b"}).items]
        self.assertIn("plugin://plugin.video.chzzk/followings", routes)
        self.assertIn("plugin://plugin.video.chzzk/categories", routes)

    def test_popular_categories_by_page(self):
        kodi = self.run_plugin("popular_categories")
        (category_url, item, is_folder) = kodi.items[0]
        self.assertEqual((category_url, item.label, is_folder),
                         ("plugin://plugin.video.chzzk/category?type=GAME&id=League_of_Legends",
                          "리그 오브 레전드 (206) · #32030 120.4K", True))
        page = urllib.parse.urlparse(kodi.items[-1][0])
        self.assertEqual((len(kodi.items), page.path), (21, "/popular_categories"))
        # A short page is the last, whatever cursor comes with it.
        kodi = self.run_plugin("popular_categories", "?" + page.query)
        asked = FakeApi.requests[-1][1]
        self.assertEqual((asked["concurrentUserCount"], asked["openLiveCount"], asked["categoryId"]),
                         ("1014", "52", "Maple"))
        self.assertEqual(len(kodi.items), 1)

    def test_followed_categories_open_their_lives_by_page(self):
        kodi = self.run_plugin("categories", settings={"nid_aut": "a", "nid_ses": "b"})
        # By viewers, as the web client's default.
        self.assertEqual(kodi.items[0][1].label, "talk (900) · #32030 30.0K")
        (category_url, item, is_folder) = kodi.items[1]
        self.assertEqual((category_url, item.label, is_folder),
                         ("plugin://plugin.video.chzzk/category?type=GAME&id=League_of_Legends",
                          "리그 오브 레전드 (187) · #32030 2.4K", True))
        kodi = self.run_plugin("category", "?type=GAME&id=League_of_Legends")
        urls = [url for url, _, _ in kodi.items]
        self.assertEqual(urls[0], "plugin://plugin.video.chzzk/play_live?id=c1")
        page = urllib.parse.urlparse(urls[-1])
        self.assertEqual(page.path, "/category")
        kodi = self.run_plugin("category", "?" + page.query)
        self.assertEqual(FakeApi.requests[-1][1]["liveId"], "9")
        self.assertEqual([url for url, _, _ in kodi.items], ["plugin://plugin.video.chzzk/play_live?id=c1"])

    def test_followed_channels_list_the_lives_by_viewers_with_the_count(self):
        kodi = self.run_plugin("followings", settings={"nid_aut": "a", "nid_ses": "b"})
        self.assertEqual([item.label for _, item, _ in kodi.items],
                         ["[LIVE] Popular - Busy · #32030 1200", "[LIVE] Streamer - Playing · #32030 9", "Off"])

    def test_popular_links_from_a_nested_folder(self):
        kodi = self.run_plugin("popular")
        urls = [url for url, _, _ in kodi.items]
        self.assertEqual(urls[0], "plugin://plugin.video.chzzk/play_live?id=c1")
        page = urllib.parse.urlparse(urls[-1])
        self.assertEqual(page.path, "/popular")
        cursor = json.loads(dict(urllib.parse.parse_qsl(page.query))["cursor"])
        self.assertEqual(cursor, {"concurrentUserCount": 100, "liveId": 8})
        self.run_plugin("popular", "?" + page.query)
        self.assertEqual(FakeApi.requests[-1][1]["liveId"], "8")

    def test_channel_lists_its_live_then_videos(self):
        kodi = self.run_plugin("channel", "?id=c1")
        urls = [url for url, _, _ in kodi.items]
        self.assertEqual(urls[:2], ["plugin://plugin.video.chzzk/play_live?id=c1",
                                    "plugin://plugin.video.chzzk/play_video?no=99"])
        self.assertEqual(urls[-1], "plugin://plugin.video.chzzk/channel?id=c1&page=1")
        self.assertIn("#32050", dict(kodi.items[0][1].menu))

    def test_search_asks_for_the_keyword(self):
        kodi = self.run_plugin("search_lives")
        self.assertEqual(FakeApi.requests[-1][1]["keyword"], "검색어")
        self.assertIn("plugin://plugin.video.chzzk/search_lives?keyword=%EA%B2%80%EC%83%89%EC%96%B4&offset=20",
                      [url for url, _, _ in kodi.items])

    def test_channel_shows_how_much_of_each_video_was_watched(self):
        items = {url.rpartition("=")[2]: item for url, item, _ in self.run_plugin("channel", "?id=c1").items}
        self.assertEqual(items["99"].label, "Replay")
        self.assertNotIn("setResumePoint", items["99"].tag.info)
        self.assertEqual(items["98"].label, "[42%] [COLOR FF00FFA3]0123[/COLOR]456789")
        self.assertEqual(items["98"].tag.info["setResumePoint"], (1500, 3600))
        self.assertEqual(items["97"].label, "[100%] [COLOR FF00FFA3]Seen[/COLOR]")
        self.assertEqual(items["97"].tag.info["setPlaycount"], 1)
        self.assertNotIn("setResumePoint", items["97"].tag.info)

    def test_play_video_through_inputstream_adaptive(self):
        succeeded, item = self.run_plugin("play_video", "?no=99").resolved
        self.assertEqual((succeeded, item.path), (True, "https://vod/hls/master.m3u8?_lsu_sa_=T0&b=1"))
        self.assertEqual(item.mime, chzzk.HLS)
        self.assertEqual(item.props["inputstream"], "inputstream.adaptive")
        self.assertEqual(item.props["inputstream.adaptive.manifest_type"], "hls")
        # The playlists' links leave the signed query out.
        self.assertEqual(item.props["inputstream.adaptive.manifest_params"], "_lsu_sa_=T0&b=1")
        self.assertEqual(item.props["inputstream.adaptive.stream_params"], "_lsu_sa_=T0&b=1")

    def test_play_live_hls_through_ffmpegdirect_in_real_time(self):
        kodi = self.run_plugin("play_live", "?id=c1")
        succeeded, item = kodi.resolved
        self.assertEqual((succeeded, item.path), (True, "https://live/hls.m3u8"))
        # For the service to show the chat.
        self.assertEqual(kodi.home, {"plugin.video.chzzk.chat": "c1"})
        # For Kodi to show, and Home Assistant through Player.GetItem.
        self.assertEqual(item.label, "Streamer - Playing")
        self.assertEqual(item.art["thumb"], "https://thumb/image_720.jpg")
        self.assertEqual((item.tag.info["setTitle"], item.tag.info["setArtists"], item.tag.info["setGenres"]),
                         ("Playing", ["Streamer"], ["Game"]))
        self.assertEqual(item.props, {"inputstream": "inputstream.ffmpegdirect",
                                      "inputstream.ffmpegdirect.manifest_type": "hls",
                                      "inputstream.ffmpegdirect.is_realtime_stream": "true"})

    def test_live_through_the_playlist_server_when_it_runs(self):
        kodi = self.run_plugin("play_live", "?id=c1", home={"plugin.video.chzzk.hls": "http://127.0.0.1:1/t/live.m3u8?url="})
        self.assertEqual(kodi.resolved[1].path, "http://127.0.0.1:1/t/live.m3u8?url=https%3A%2F%2Flive%2Fhls.m3u8")

    def test_failed_playback_tells_kodi_and_the_user(self):
        kodi = self.run_plugin("play_live", "?id=off")
        self.assertFalse(kodi.resolved[0])
        self.assertEqual(kodi.home, {})
        self.assertEqual(kodi.notifications, ["#32040"])
        kodi = self.run_plugin("followings")
        self.assertFalse(kodi.ended)
        self.assertEqual(kodi.notifications, ["#32042"])

    def test_live_tv_menu_adds_and_removes_the_channel(self):
        menu = dict(self.run_plugin("popular").items[0][1].menu)
        self.assertEqual(menu["#32050"], "RunPlugin(plugin://plugin.video.chzzk/tv_add?id=c1&name=Streamer"
                                         "&image=https%3A%2F%2Fimg%2Fc1.png)")
        kodi = self.run_plugin("tv_add", "?" + menu["#32050"].split("?", 1)[1].rstrip(")"))
        self.assertEqual((kodi.notifications, kodi.builtins), (["#32053"], ["Container.Refresh"]))
        with open(os.path.join(self.profile, "channels.m3u"), encoding="utf-8") as f:
            self.assertIn("plugin://plugin.video.chzzk/play_live?id=c1", f.read())
        menu = dict(self.run_plugin("search_channels", "?keyword=x").items[0][1].menu)
        self.assertEqual(menu["#32051"], "RunPlugin(plugin://plugin.video.chzzk/tv_remove?id=c1)")
        self.run_plugin("tv_remove", "?id=c1")
        with open(os.path.join(self.profile, "channels.m3u"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "#EXTM3U\n")


    def test_logged_in_the_menu_follows_and_unfollows(self):
        cookies = {"nid_aut": "a", "nid_ses": "b"}
        # c1 is followed (the fake followings): unfollow it.
        menu = dict(self.run_plugin("popular", settings=cookies).items[0][1].menu)
        self.assertEqual(menu["#32056"], "RunPlugin(plugin://plugin.video.chzzk/unfollow?id=c1)")
        self.assertNotIn("#32050", menu)
        kodi = self.run_plugin("unfollow", "?id=c1", settings=cookies)
        self.assertIn(("/service/v1/channels/c1/follow", "DELETE"), [(r[0], r[3]) for r in FakeApi.requests])
        self.assertEqual((kodi.notifications, kodi.builtins), (["#32058"], ["Container.Refresh"]))
        kodi = self.run_plugin("follow", "?id=c1", settings=cookies)
        self.assertEqual(kodi.notifications, ["#32057"])
        with open(os.path.join(self.profile, "channels.m3u"), encoding="utf-8") as f:
            self.assertEqual(f.read().count("play_live"), 3)  # The fake followings.

if __name__ == "__main__":
    unittest.main()
