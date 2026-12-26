"""夜の動画ポストの本文（shorts/bluesky.py）と、英語字幕の焼き込み（core）。"""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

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
    def __init__(self, data, status_code=200):
        self._data = data
        self.status_code = status_code

    def json(self):
        return self._data


DID = "did:plc:abc"
PDS = "https://pds.example"
HANDLE = "bot.example"


def _doc(pds=PDS, did=DID):
    return {"id": did, "alsoKnownAs": [f"at://{HANDLE}"],
            "service": [{"id": "#atproto_pds", "type": "AtprotoPersonalDataServer",
                         "serviceEndpoint": pds}]}


class ResolvePdsTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def _stub(self, routes):
        def get(url, *, allow_redirects, **kwargs):
            self.assertFalse(allow_redirects)
            return routes[url]
        request = patch.object(bluesky.requests, "get", side_effect=get)
        request.start()
        self.addCleanup(request.stop)

    def test_did_plc_uses_did_document(self):
        self._stub({f"{bluesky.PLC_DIRECTORY}/{DID}": _Resp(_doc(PDS + "/"))})
        self.assertEqual(bluesky.resolve_pds(DID), (DID, PDS))

    def test_handle_is_resolved_to_did_first(self):
        self._stub({
            f"{bluesky.PUBLIC_API}/xrpc/com.atproto.identity.resolveHandle": _Resp({"did": DID}),
            f"{bluesky.PLC_DIRECTORY}/{DID}": _Resp(_doc()),
        })
        self.assertEqual(bluesky.resolve_pds(HANDLE), (DID, PDS))

    def test_did_web(self):
        did = "did:web:web.example"
        self._stub({"https://web.example/.well-known/did.json": _Resp(_doc(did=did))})
        self.assertEqual(bluesky.resolve_pds(did), (did, PDS))

    def test_falls_back_to_env_then_entryway(self):
        self._stub({f"{bluesky.PLC_DIRECTORY}/{DID}": _Resp({}, 503)})
        self.assertEqual(bluesky.resolve_pds(DID), (DID, bluesky.ENTRYWAY))
        os.environ["BOT_PDS_URL"] = "https://fallback.example/"
        self.assertEqual(bluesky.resolve_pds(DID), (DID, "https://fallback.example"))

    def test_non_https_pds_is_not_selected(self):
        self._stub({f"{bluesky.PLC_DIRECTORY}/{DID}": _Resp(_doc("http://pds.example"))})
        self.assertEqual(bluesky.resolve_pds(DID), (DID, bluesky.ENTRYWAY))
        os.environ["BOT_PDS_URL"] = "http://fallback.example"
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            bluesky.resolve_pds(DID)

    def test_document_for_different_did_is_rejected(self):
        self._stub({f"{bluesky.PLC_DIRECTORY}/{DID}": _Resp(_doc(did="did:plc:other"))})
        with self.assertRaisesRegex(RuntimeError, "主体"):
            bluesky.resolve_pds(DID)

    def test_handle_missing_from_document_is_rejected(self):
        doc = _doc()
        doc["alsoKnownAs"] = []
        self._stub({
            f"{bluesky.PUBLIC_API}/xrpc/com.atproto.identity.resolveHandle": _Resp({"did": DID}),
            f"{bluesky.PLC_DIRECTORY}/{DID}": _Resp(doc),
        })
        with self.assertRaisesRegex(RuntimeError, "ハンドル"):
            bluesky.resolve_pds(HANDLE)


class SessionTest(unittest.TestCase):
    def setUp(self):
        for ctx in (
            patch.dict(os.environ, {"BSKY_DID": DID, "BLUESKY_HANDLE": HANDLE,
                                    "BSKY_APP_PASSWORD": "dummy-password"}, clear=True),
            patch("builtins.print"),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_uses_resolved_pds_for_password_and_verified_session(self):
        login = _Resp({"did": DID, "accessJwt": "dummy-token", "didDoc": _doc("https://other.example")})
        with patch.object(bluesky.requests, "post", return_value=login) as post, \
                patch.object(bluesky.requests, "get", side_effect=[
                    _Resp(_doc()), _Resp({"did": DID}), _Resp({"token": "dummy-service-token"}),
                ]) as get:
            session = bluesky.Session()
            self.assertEqual(session.service_token("did:web:video.example", "app.bsky.video.getUploadLimits"),
                             "dummy-service-token")
        self.assertEqual(post.call_args.args[0], PDS + "/xrpc/com.atproto.server.createSession")
        self.assertEqual(post.call_args.kwargs["json"]["identifier"], DID)
        self.assertFalse(post.call_args.kwargs["allow_redirects"])
        self.assertEqual([call.args[0] for call in get.call_args_list[1:]], [
            PDS + "/xrpc/com.atproto.server.getSession",
            PDS + "/xrpc/com.atproto.server.getServiceAuth",
        ])
        for call in get.call_args_list[1:]:
            self.assertEqual(call.kwargs["headers"], {"Authorization": "Bearer dummy-token"})
            self.assertFalse(call.kwargs["allow_redirects"])

    def test_entryway_hands_off_to_hosted_pds(self):
        login = _Resp({"did": DID, "accessJwt": "dummy-token", "didDoc": _doc()})
        with patch.object(bluesky.requests, "post", return_value=login) as post, \
                patch.object(bluesky.requests, "get", side_effect=[_Resp({}, 503), _Resp({"did": DID})]) as get:
            self.assertEqual(bluesky.Session().pds, PDS)
        self.assertEqual(post.call_args.args[0], bluesky.ENTRYWAY + "/xrpc/com.atproto.server.createSession")
        self.assertEqual(get.call_args.args[0], PDS + "/xrpc/com.atproto.server.getSession")

    def test_different_create_session_did_is_rejected_before_token_is_used(self):
        login = _Resp({"did": "did:plc:other", "accessJwt": "dummy-token"})
        with patch.object(bluesky.requests, "post", return_value=login), \
                patch.object(bluesky.requests, "get", return_value=_Resp(_doc())) as get:
            with self.assertRaisesRegex(RuntimeError, "セッションの DID"):
                bluesky.Session()
        self.assertEqual(get.call_count, 1)

    def test_different_verified_access_token_subject_is_rejected(self):
        login = _Resp({"did": DID, "accessJwt": "dummy-token"})
        with patch.object(bluesky.requests, "post", return_value=login), \
                patch.object(bluesky.requests, "get", side_effect=[
                    _Resp(_doc()), _Resp({"did": "did:plc:other"}),
                ]):
            with self.assertRaisesRegex(RuntimeError, "アクセストークンの主体"):
                bluesky.Session()

    def test_redirect_is_refused_before_consuming_login_response(self):
        with patch.object(bluesky.requests, "post", return_value=_Resp(None, 307)) as post, \
                patch.object(bluesky.requests, "get", return_value=_Resp(_doc())) as get:
            with self.assertRaisesRegex(RuntimeError, "HTTP 307"):
                bluesky.Session()
        self.assertEqual(post.call_count, 1)
        self.assertFalse(post.call_args.kwargs["allow_redirects"])
        self.assertEqual(get.call_count, 1)

    def test_unresolved_handle_does_not_send_password(self):
        del os.environ["BSKY_DID"]
        with patch.object(bluesky.requests, "post") as post, \
                patch.object(bluesky.requests, "get", return_value=_Resp({}, 503)):
            with self.assertRaisesRegex(RuntimeError, "ハンドルから DID"):
                bluesky.Session()
        post.assert_not_called()

    def test_handle_session_verifies_subject_on_configured_fallback(self):
        del os.environ["BSKY_DID"]
        os.environ["BOT_PDS_URL"] = PDS
        login = _Resp({"did": DID, "accessJwt": "dummy-token"})
        with patch.object(bluesky.requests, "post", return_value=login) as post, \
                patch.object(bluesky.requests, "get", side_effect=[
                    _Resp({"did": DID}), _Resp({}, 503), _Resp({"did": DID, "handle": HANDLE}),
                ]):
            self.assertEqual(bluesky.Session().did, DID)
        self.assertEqual(post.call_args.args[0], PDS + "/xrpc/com.atproto.server.createSession")
        self.assertEqual(post.call_args.kwargs["json"]["identifier"], HANDLE)


if __name__ == "__main__":
    unittest.main()
