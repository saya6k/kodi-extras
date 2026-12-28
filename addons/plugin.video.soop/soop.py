"""The SOOP (숲, formerly AfreecaTV) web API, without Kodi: lives, categories,
favorites, and the stream to play for a live. The API has no public
documentation; this follows what sooplive.com itself requests.

Without a cookie every public live plays. AuthTicket, the cookie of a logged-in
sooplive.com session, adds the account's favorite streamers and what the
account may watch.
"""

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request

LIVE = "https://live.sooplive.com"
SEARCH = "https://sch.sooplive.com/api.php"
MY = "https://myapi.sooplive.com"
# The stream servers refuse playlists and segments without it.
REFERER = "https://play.sooplive.com/"
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/130.0 Safari/537.36")
PAGE_SIZE = 20
HLS = "application/vnd.apple.mpegurl"
# player_live_api.php's RESULT.
OK, OFFLINE, LOGIN_NEEDED = 1, 0, -6


class SoopError(Exception):
    """SOOP refused, or did not answer (status None)."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class NotLive(SoopError):
    def __init__(self):
        super().__init__(None, "not live")


class LoginNeeded(SoopError):
    """Age-restricted: needs the cookie of an adult-verified account."""

    def __init__(self):
        super().__init__(None, "login needed")


class PasswordNeeded(SoopError):
    def __init__(self):
        super().__init__(None, "password needed")


class BadCookie(SoopError):
    def __init__(self):
        super().__init__(None, "no login")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would send the cookie along to wherever an answer points."""

    def redirect_request(self, *args):
        return None


def number(value):
    try:
        return int(value or 0)
    except ValueError:
        return 0


def link(url):
    """Some links come without their scheme."""
    return f"https:{url}" if (url or "").startswith("//") else url or ""


def profile_image(user_id):
    return f"https://profile.img.sooplive.com/LOGO/{user_id[:2]}/{user_id}/{user_id}.jpg" if user_id else ""


def live_item(live):
    """A live as the plugin shows it. The lists, the search, a category and the
    favorites each name some of its fields their own way."""
    user_id = live.get("user_id") or ""
    return {
        "user_id": user_id,
        "nick": live.get("user_nick") or "",
        "title": live.get("broad_title") or "",
        "thumbnail": link(live.get("broad_thumb") or live.get("thumbnail") or live.get("broad_img")),
        "image": profile_image(user_id),
        "viewers": number(live.get("total_view_cnt") or live.get("view_cnt")),
        "category": live.get("category_name") or live.get("broad_cate_name") or "",
        "adult": str(live.get("broad_grade") or live.get("grade")) == "19" or live.get("is_adult") is True,
        "locked": live.get("is_password") in ("Y", 1, "1", True),
        "live": True,
    }


def favorite_item(entry):
    """A favorite streamer, live or not."""
    lives = entry.get("broad_info") or []
    if entry.get("is_live") and lives:
        # One streamer can have several lives; the page opens the first.
        return live_item(dict(lives[0], user_id=entry.get("user_id"), user_nick=entry.get("user_nick")))
    return dict(live_item({"user_id": entry.get("user_id"), "user_nick": entry.get("user_nick")}), live=False)


def category_item(category):
    return {
        "id": str(category.get("category_no") or ""),
        "name": category.get("category_name") or "",
        "image": link(category.get("cate_img")),
        "viewers": number(category.get("view_cnt")),
    }


class Soop:
    def __init__(self, auth_ticket="", live=LIVE, search=SEARCH, my=MY, timeout=15):
        self.live = live
        self.search = search
        self.my = my
        self.timeout = timeout
        ticket = auth_ticket.strip()
        self.cookie = f"AuthTicket={ticket}" if ticket else None

    @property
    def logged_in(self):
        return self.cookie is not None

    def get(self, url, query=None, form=None, cookie=False):
        """The JSON of an answer. The cookie goes only where it is needed."""
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {"User-Agent": USER_AGENT, "Referer": REFERER}
        if cookie and self.cookie:
            headers["Cookie"] = self.cookie
        data = urllib.parse.urlencode(form).encode() if form else None
        try:
            request = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.build_opener(NoRedirect).open(request, timeout=self.timeout) as response:
                answer = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            raise SoopError(error.code, error.reason or "error")
        except (OSError, http.client.HTTPException) as error:
            raise SoopError(None, str(getattr(error, "reason", error)))
        except ValueError:
            raise SoopError(None, "not JSON")
        if not isinstance(answer, dict):
            raise SoopError(None, "unexpected answer")
        return answer

    def search_api(self, method, page, **query):
        return self.get(self.search, dict({"m": method, "szPlatform": "pc", "nPageNo": page, "nListCnt": PAGE_SIZE},
                                          **query))

    def popular_lives(self, page=1):
        """A page of lives by viewers, and whether more follow."""
        answer = self.get(self.live + "/api/main_broad_list_api.php", {
            "selectType": "action", "selectValue": "all", "orderType": "view_cnt", "pageNo": page, "lang": "ko_KR"})
        lives = [live_item(live) for live in answer.get("broad") or []]
        # The answer has 60 a page and the count of all.
        return lives, bool(lives) and page * 60 < number(answer.get("total_cnt"))

    def popular_categories(self, page=1):
        """A page of the categories by viewers, and whether more follow."""
        data = self.search_api("categoryList", page, szKeyword="", szOrder="view_cnt",
                               nOffset=(page - 1) * PAGE_SIZE).get("data") or {}
        return [category_item(c) for c in data.get("list") or []], bool(data.get("is_more"))

    def category_lives(self, category_id, page=1):
        data = self.search_api("categoryContentsList", page, szType="live", szOrder="view_cnt_desc",
                               szCateNo=category_id).get("data") or {}
        return [live_item(live) for live in data.get("list") or []], bool(data.get("is_more"))

    def search_lives(self, keyword, page=1):
        answer = self.search_api("liveSearch", page, v="1.0", c="UTF-8", szOrder="", szKeyword=keyword)
        return [live_item(live) for live in answer.get("REAL_BROAD") or []], bool(answer.get("HAS_MORE_LIST"))

    def favorites(self):
        try:
            answer = self.get(self.my + "/api/favorite", cookie=True)
        except SoopError as error:
            # Its answer without a valid cookie.
            raise BadCookie() if error.status == 515 else error
        if not isinstance(answer.get("data"), list):
            raise BadCookie()
        return [favorite_item(entry) for entry in answer["data"]]

    def player_api(self, user_id, kind, **form):
        """What the web player asks for a streamer's live; raises why it does not play."""
        answer = self.get(self.live + "/afreeca/player_live_api.php", cookie=True, form=dict({
            "from_api": "0", "mode": "landing", "player_type": "html5", "stream_type": "common", "pwd": "",
            "quality": "original", "type": kind, "bid": user_id}, **form))
        channel = answer.get("CHANNEL") or {}
        result = number(channel.get("RESULT", -1))
        if result == LOGIN_NEEDED:
            raise LoginNeeded()
        if result == OFFLINE:
            raise NotLive()
        if result != OK:
            raise SoopError(result, f"result {result}")
        return channel

    def channel(self, user_id):
        """The streamer's live, with its stream manager and chat server."""
        return self.player_api(user_id, "live")

    def live_stream(self, user_id):
        """The live's playlist and its live_item. SOOP answers with the best
        quality it gives this viewer, not always the original asked for."""
        channel = self.channel(user_id)
        if channel.get("BPWD") == "Y":
            raise PasswordNeeded()
        broad_no = channel.get("BNO") or ""
        key = self.player_api(user_id, "aid", bno=broad_no).get("AID")
        cdn = channel.get("CDN") or ""
        answer = self.get(f"{channel.get('RMD')}/broad_stream_assign.html", {
            "return_type": f"{cdn}_pc_web" if cdn in ("gs_cdn", "lg_cdn") else cdn,
            "broad_key": f"{broad_no}-common-original-hls"})
        if not key or not answer.get("view_url"):
            raise SoopError(None, "no stream")
        info = live_item({"user_id": user_id, "user_nick": channel.get("BJNICK"), "broad_title": channel.get("TITLE"),
                          "broad_thumb": f"https://liveimg.sooplive.com/m/{broad_no}"})
        return f"{answer['view_url']}?{urllib.parse.urlencode({'aid': key})}", info
