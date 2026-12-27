"""夜の動画ポストの本文・アップロード・投稿（shorts/bluesky.py）と、英語字幕の焼き込み（core）。"""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "shorts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import bluesky  # noqa: E402
import core  # noqa: E402

NAGI_URI = "at://did:plc:abc/com.suibari.nagi.post/3mx"
BSKY_URI = "at://did:plc:abc/app.bsky.feed.post/3my"


class LinksTest(unittest.TestCase):
    def test_strip_links_removes_urls_and_mentions(self):
        self.assertEqual(bluesky.strip_links("見てね https://x.com/foo @someone.bsky.social さん"),
                         "見てね someone.bsky.social さん")

    def test_public_post_url(self):
        self.assertEqual(bluesky.public_post_url(BSKY_URI), "https://bsky.app/profile/did:plc:abc/post/3my")
        self.assertEqual(bluesky.public_post_url(NAGI_URI),
                         "https://nagi.suibari.com/thread/did%3Aplc%3Aabc/3mx")
        self.assertIsNone(bluesky.public_post_url("https://example.com"))


class PostTextTest(unittest.TestCase):
    def job(self, ja="すいばりさんの投稿を紹介したよ", en="I shared a post by Suibari"):
        return {"caption_ja": ja, "caption_en": en,
                "source": {"url": bluesky.public_post_url(NAGI_URI)}}

    def test_link_facet_points_at_url_bytes(self):
        [(text, facets)] = bluesky.build_post_texts(self.job())
        url = bluesky.public_post_url(NAGI_URI)
        self.assertTrue(text.endswith(url))
        raw = text.encode("utf-8")
        idx = facets[0]["index"]
        self.assertEqual(raw[idx["byteStart"]:idx["byteEnd"]].decode(), url)
        self.assertIn("I shared a post", text)

    def test_long_caption_moves_english_to_reply(self):
        texts = bluesky.build_post_texts(self.job(ja="あ" * 150, en="word " * 40))
        self.assertEqual(len(texts), 2)
        self.assertLessEqual(bluesky.grapheme_len(texts[0][0]), bluesky.POST_MAX_GRAPHEMES)
        self.assertNotIn("word", texts[0][0])
        self.assertTrue(texts[0][0].endswith(bluesky.public_post_url(NAGI_URI)))

    def test_llm_urls_never_reach_the_post(self):
        [(text, facets)] = bluesky.build_post_texts(self.job(ja="見てね https://x.com/fake"))
        self.assertNotIn("x.com", text)
        self.assertEqual(len(facets), 1)

    def test_no_source_means_no_link(self):
        [(text, facets)] = bluesky.build_post_texts({"caption_ja": "こんばんは", "source": None})
        self.assertEqual(facets, [])

    def test_grapheme_len_counts_joined_emoji_once(self):
        self.assertEqual(bluesky.grapheme_len("👩‍👩‍👧"), 1)
        self.assertEqual(bluesky.grapheme_len("あいう"), 3)


class EnglishSubtitleTest(unittest.TestCase):
    def test_long_english_is_paged_not_cut(self):
        text = " ".join(f"word{i}" for i in range(60))
        pages = core.paginate_english_cues([{"start": 1.0, "end": 9.0, "text": text}])
        self.assertGreater(len(pages), 1)
        self.assertTrue(all(len(lines) <= core.EN_SUB_MAX_LINES for _, lines in pages))
        self.assertEqual(" ".join(" ".join(lines) for _, lines in pages), text)
        self.assertEqual(pages[0][0]["start"], 1.0)
        self.assertEqual(pages[-1][0]["end"], 9.0)
        for (a, _), (b, _) in zip(pages, pages[1:]):
            self.assertEqual(a["end"], b["start"])

    def test_wrap_english_limits_lines(self):
        lines = core.wrap_english_lines("word " * 80)
        self.assertEqual(len(lines), core.EN_SUB_MAX_LINES)
        self.assertTrue(lines[-1].endswith("…"))

    def test_english_overlays_stay_below_face_and_inside_video(self):
        import tempfile
        import rich_text
        with tempfile.TemporaryDirectory() as d:
            ovs = rich_text.english_overlays(
                [{"start": 0.0, "end": 4.0, "text": "Give yourself a big hug " * 4},
                 {"start": 4.0, "end": 9.0, "text": "Late page"}], d, end=5.0)
            for ov in ovs:
                self.assertGreater(int(ov["y"]), 1400)   # 顔（y≒1000）より下
                self.assertLessEqual(ov["end"], 5.0)


class _Resp:
    def __init__(self, data, ok=True):
        self._data, self.ok = data, ok

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError("HTTP error")

    def json(self):
        return self._data


def _doc(pds):
    return {"service": [{"id": "#atproto_pds", "type": "AtprotoPersonalDataServer",
                         "serviceEndpoint": pds}]}


class ResolvePdsTest(unittest.TestCase):
    def setUp(self):
        self._get = bluesky.requests.get
        self.urls = []

    def tearDown(self):
        bluesky.requests.get = self._get

    def _stub(self, routes):
        def get(url, params=None, timeout=None):
            self.urls.append(url)
            for prefix, resp in routes.items():
                if url.startswith(prefix):
                    return resp
            raise AssertionError(url)
        bluesky.requests.get = get

    def test_did_plc_uses_did_document(self):
        self._stub({"https://plc.directory/did:plc:abc": _Resp(_doc("https://pds.example/"))})
        self.assertEqual(bluesky.resolve_pds("did:plc:abc"), "https://pds.example")

    def test_handle_is_resolved_to_did_first(self):
        self._stub({
            f"{bluesky.PUBLIC_API}/xrpc/com.atproto.identity.resolveHandle": _Resp({"did": "did:plc:abc"}),
            "https://plc.directory/did:plc:abc": _Resp(_doc("https://pds.example")),
        })
        self.assertEqual(bluesky.resolve_pds("bot.example"), "https://pds.example")

    def test_did_web(self):
        self._stub({"https://web.example/.well-known/did.json": _Resp(_doc("https://pds.example"))})
        self.assertEqual(bluesky.resolve_pds("did:web:web.example"), "https://pds.example")

    def test_falls_back_to_env_then_entryway(self):
        self._stub({"https://plc.directory/": _Resp({}, ok=False)})
        import os
        old = os.environ.pop("BOT_PDS_URL", None)
        try:
            self.assertEqual(bluesky.resolve_pds("did:plc:abc"), bluesky.ENTRYWAY)
            os.environ["BOT_PDS_URL"] = "https://fallback.example/"
            self.assertEqual(bluesky.resolve_pds("did:plc:abc"), "https://fallback.example")
        finally:
            os.environ.pop("BOT_PDS_URL", None)
            if old is not None:
                os.environ["BOT_PDS_URL"] = old


PDS = "https://pds.example"
DID = "did:plc:bot"
CID = "bafkreivideo"
ORIGINAL = b"original-mp4"
FASTSTART = b"faststart-mp4-longer"


class _HttpResp:
    def __init__(self, status, data):
        self.status_code, self.ok = status, status < 400
        self._data, self.text = data, json.dumps(data)

    def json(self):
        return self._data


class PdsPostTest(unittest.TestCase):
    """PDS への uploadBlob から createRecord まで。HTTP と ffmpeg だけを差し替える。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mp4 = Path(tmp.name) / "v.mp4"
        self.mp4.write_bytes(ORIGINAL)
        self.job_path = Path(tmp.name) / "v_bluesky.json"
        self.job = {"mp4": str(self.mp4), "date": "2026-12-27",
                    "hook_ja": "掴み", "hook_en": "Hook",
                    "caption_ja": "紹介したよ", "caption_en": "I shared a post",
                    "source": {"url": bluesky.public_post_url(NAGI_URI)},
                    "width": 1080, "height": 1920}
        self.sess = object.__new__(bluesky.Session)
        self.sess.did, self.sess.jwt, self.sess.pds = DID, "access-jwt", PDS

        self.calls = []        # (url, headers, 本文)
        self.upload_resp = None  # None なら受け取ったサイズで正しい blob を返す
        self.ffmpeg_out = None

        def ffmpeg(cmd, **kw):
            self.ffmpeg_cmd, self.ffmpeg_out = cmd, Path(cmd[-1])
            self.ffmpeg_out.write_bytes(FASTSTART)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        self.record = mock.Mock()
        self.notify = mock.Mock()
        for target, name, new in (
                (bluesky.requests, "post", self._post),
                (bluesky.requests, "get", mock.Mock(side_effect=AssertionError("GET は呼ばない"))),
                (bluesky.subprocess, "run", ffmpeg),
                (bluesky, "Session", lambda: self.sess),
                (bluesky, "_record", self.record)):
            p = mock.patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch("common.notify.bluesky_posted", self.notify)
        p.start()
        self.addCleanup(p.stop)

    def _post(self, url, headers=None, data=None, json=None, timeout=None, **kw):
        body = data.read() if data is not None else json
        self.calls.append((url, headers, body))
        if url.endswith("uploadBlob"):
            return self.upload_resp or _HttpResp(200, {"blob": self.blob(len(body))})
        n = len(self.created())
        return _HttpResp(200, {"uri": f"at://{DID}/app.bsky.feed.post/{n}", "cid": f"cid{n}"})

    @staticmethod
    def blob(size, **over):
        return {"$type": "blob", "ref": {"$link": CID}, "mimeType": "video/mp4", "size": size, **over}

    def created(self):
        return [body for url, _, body in self.calls if url.endswith("createRecord")]

    def run_job(self):
        self.job_path.write_text(json.dumps(self.job))
        with contextlib.redirect_stdout(io.StringIO()):
            return bluesky.post_from_job(str(self.job_path))

    def test_uploads_once_to_pds_with_access_token(self):
        self.run_job()
        self.assertEqual([url for url, _, _ in self.calls],
                         [f"{PDS}/xrpc/com.atproto.repo.uploadBlob",
                          f"{PDS}/xrpc/com.atproto.repo.createRecord"])
        self.assertFalse([url for url, _, _ in self.calls if "video.bsky.app" in url])
        _, headers, body = self.calls[0]
        self.assertEqual(headers, {"Authorization": "Bearer access-jwt", "Content-Type": "video/mp4"})
        self.assertEqual(body, FASTSTART)
        self.assertEqual(self.ffmpeg_cmd[self.ffmpeg_cmd.index("-c") + 1], "copy")
        self.assertIn("+faststart", self.ffmpeg_cmd)
        self.assertFalse(self.ffmpeg_out.parent.exists())   # 一時ファイルは残さない
        self.assertEqual(self.mp4.read_bytes(), ORIGINAL)

    def test_record_shape(self):
        root = self.run_job()
        [body] = self.created()
        self.assertEqual((body["repo"], body["collection"]), (DID, "app.bsky.feed.post"))
        record = dict(body["record"])
        self.assertTrue(record.pop("createdAt").endswith("Z"))
        [(text, facets)] = bluesky.build_post_texts(self.job)
        self.assertEqual(record, {
            "$type": "app.bsky.feed.post", "text": text, "facets": facets, "langs": ["ja", "en"],
            "embed": {"$type": "app.bsky.embed.video", "video": self.blob(len(FASTSTART)),
                      "alt": "全肯定botたんの動画。掴み / Hook",
                      "aspectRatio": {"width": 1080, "height": 1920}},
        })
        self.assertEqual(json.loads(self.job_path.read_text())["posted"], root)
        self.record.assert_called_once()
        self.notify.assert_called_once()

    def test_long_english_becomes_reply_to_the_video(self):
        self.job.update(caption_ja="あ" * 150, caption_en="word " * 40)
        posted = self.run_job()
        first, reply = [b["record"] for b in self.created()]
        self.assertIn("embed", first)
        ref = {"uri": posted["uri"], "cid": posted["cid"]}
        reply.pop("createdAt")
        self.assertEqual(reply, {"$type": "app.bsky.feed.post", "text": ("word " * 40).strip(),
                                 "langs": ["en"], "reply": {"root": ref, "parent": ref}})

    def test_posted_job_is_not_posted_again(self):
        self.run_job()
        self.job = json.loads(self.job_path.read_text())
        self.calls.clear()
        self.run_job()
        self.assertEqual(self.calls, [])

    def assert_upload_rejected(self, pattern):
        with self.assertRaisesRegex(RuntimeError, pattern):
            self.run_job()
        self.assertEqual(self.created(), [])
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn("posted", json.loads(self.job_path.read_text()))
        self.record.assert_not_called()
        self.notify.assert_not_called()
        self.assertFalse(self.ffmpeg_out.parent.exists())

    def test_http_error_carries_status_and_body(self):
        self.upload_resp = _HttpResp(413, {"error": "PayloadTooLarge"})
        self.assert_upload_rejected("HTTP 413 .*PayloadTooLarge")

    def test_bad_blob_is_rejected(self):
        size = len(FASTSTART)
        for blob, pattern in ((None, "CID"),
                              (self.blob(size, ref={}), "CID"),
                              (self.blob(size, mimeType="application/octet-stream"), "mimeType"),
                              # 元ファイルのサイズではなく、実際に送ったサイズと比べる
                              (self.blob(len(ORIGINAL)), "サイズ")):
            with self.subTest(blob=blob):
                self.calls.clear()
                self.upload_resp = _HttpResp(200, {"blob": blob})
                self.assert_upload_rejected(pattern)

    def test_faststart_failure_falls_back_to_original(self):
        def empty(cmd, **kw):
            Path(cmd[-1]).touch()

        for effect in (FileNotFoundError("ffmpeg"),
                       subprocess.CalledProcessError(1, "ffmpeg", stderr="broken"),
                       subprocess.TimeoutExpired("ffmpeg", 60), empty):
            with self.subTest(effect=effect), \
                    mock.patch.object(bluesky.subprocess, "run", side_effect=effect):
                self.calls.clear()
                self.run_job()
                self.assertEqual(self.calls[0][2], ORIGINAL)
                self.assertEqual(self.created()[0]["record"]["embed"]["video"]["size"], len(ORIGINAL))

    def run_main(self, *flags):
        self.job_path.write_text(json.dumps(self.job))
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["bluesky.py", "--from", str(self.job_path), *flags]), \
                mock.patch.dict("os.environ", {"SKIP_BLUESKY": ""}), contextlib.redirect_stdout(out):
            self.assertEqual(bluesky.main(), 0)
        return out.getvalue()

    def test_upload_only_stops_before_posting(self):
        self.job.update(caption_ja="あ" * 150, caption_en="word " * 40)
        out = self.run_main("--upload-only")
        self.assertEqual([url for url, _, _ in self.calls], [f"{PDS}/xrpc/com.atproto.repo.uploadBlob"])
        self.assertIn(CID, out)
        self.assertIn("app.bsky.embed.video", out)
        self.assertIn("2本目", out)
        self.assertEqual(json.loads(self.job_path.read_text()), self.job)
        self.record.assert_not_called()
        self.notify.assert_not_called()

    def test_dry_run_sends_nothing(self):
        self.assertIn("紹介したよ", self.run_main("--dry-run"))
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
