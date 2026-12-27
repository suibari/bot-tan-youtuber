"""夜の動画の候補から重い打ち明けを外す（shorts/care_filter.py と pipeline の取得処理）。

issue #21。候補全体では約6%のつらい話が、動画に選ばれた投稿では約20%を占めていた。
"""

import contextlib
import io
import unittest
from unittest import mock

import care_filter
import pipeline
import prompts

HEAVY = "入院中の祖母を看取りました"


class SeriousCareTest(unittest.TestCase):
    def test_heavy_disclosures_are_excluded(self):
        for text in ("持病の手術が決まった", "母の介護で眠れない", "祖父が亡くなった", "もう消えたい",
                     "死にたいって思ってしまう", "うつ病で休んでいる", "けがをして歩けない",
                     "I was diagnosed with cancer", "My dad passed away", "I want to disappear",
                     "闘病記の漫画を読んで泣いた"):
            with self.subTest(text):
                self.assertTrue(care_filter.is_serious_care(text))

    def test_words_added_to_the_original(self):
        for text in ("友だちを亡くした", "うちの子が虹の橋を渡った", "恩師が急逝した", "先生が逝去された",
                     "叔父が他界した", "喪中なので静かに過ごす", "今日は四十九日", "白血病と言われた",
                     "父が認知症になった", "脳梗塞で倒れた", "心筋梗塞だった", "自殺を考えた",
                     "希死念慮がある", "いなくなりたい", "生きたくない", "生きていたくない",
                     "I thought about killing myself"):
            with self.subTest(text):
                self.assertTrue(care_filter.is_serious_care(text))

    def test_everyday_words_are_kept(self):
        for text in ("仕事が山積み", "痛バを作った", "通信障害で困った", "ガチャで爆死した", "痛い出費だ",
                     "月曜は憂鬱", "死にゲーをクリアした", "他界隈の人と話した", "デスクリスカット",
                     "I'm sick of Mondays", "I died laughing", "", None):
            with self.subTest(text):
                self.assertFalse(care_filter.is_serious_care(text))

    def test_light_troubles_are_kept(self):
        # 狭めに外すのがオーナー決定。軽い不調や落ち込みは紹介してよい
        for text in ("頭痛がするけど散歩した", "今日はしんどい", "熱が出たので寝る", "発熱した", "体調不良で早退",
                     "落ち込んだけどごはんがおいしい", "腰が痛い", "限界まで働いた", "My back hurts"):
            with self.subTest(text):
                self.assertFalse(care_filter.is_serious_care(text))

    def test_english_next_to_japanese_is_found(self):
        # Python の \b は既定だと日本語も単語の文字とみなし、隣り合う英単語を見落とす
        self.assertTrue(care_filter.is_serious_care("昨日surgeryを受けた"))

    def test_full_width_and_curly_quotes_are_normalized(self):
        self.assertTrue(care_filter.is_serious_care("ＣＡＮＣＥＲと言われた"))


class MoodTest(unittest.TestCase):
    def test_only_minus_three_or_lower_is_excluded(self):
        for mood, excluded in ((-5, True), (-3, True), (-2, False), (0, False), (None, False)):
            with self.subTest(mood):
                self.assertEqual(care_filter.should_exclude({"post_text": "散歩した", "mood": mood}), excluded)

    def test_a_good_or_missing_mood_does_not_rescue_a_heavy_text(self):
        for row in ({"mood": 5}, {"mood": None}, {}):
            self.assertTrue(care_filter.should_exclude({"post_text": HEAVY, **row}))


def post(network, n, text="散歩した", score=88, mood=None):
    row = {"network": network, "uri": f"at://did:plc:secret{n}/x/{n}", "did": f"did:plc:secret{n}",
           "post_text": f"{text}{n}" if text.strip() else text, "score": score}
    if network == "nagi":
        row.update(mood=mood, display_name=f"なまえ{n}")
    return row


class FakeCursor:
    """score の下限と LIMIT だけを本物と同じに効かせる。"""

    def __init__(self, nagi, bsky, opted_out=()):
        self.rows, self.queries = {"nagi": nagi, "bsky": bsky}, []
        self.opted_out = opted_out

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, params=None):
        if "feature_opt_outs" in sql:           # 「動画に選ばれる」を OFF にした人（video_opt_out）
            self.result = ([{"present": True}] if "to_regclass" in sql
                           else [{"did": did} for did in self.opted_out])
            return
        network = "nagi" if "nagi.posts" in sql else "bsky"
        min_score, limit = params
        self.queries.append((network, min_score, sql))
        self.result = [r for r in self.rows[network] if r["score"] >= min_score][:limit]

    def fetchone(self):
        return self.result[0]

    def fetchall(self):
        return self.result

    def scores(self):
        return [score for network, score, _ in self.queries if network == "nagi"]


@contextlib.contextmanager
def fake_db(nagi=(), bsky=(), opted_out=()):
    cur, conn = FakeCursor(list(nagi), list(bsky), opted_out), mock.Mock()
    conn.cursor.return_value = cur
    with mock.patch.object(pipeline, "connect_raw", return_value=conn), \
         mock.patch.object(pipeline.bluesky, "fetch_display_names", return_value={}):
        yield cur


def fetch(nagi=(), bsky=(), opted_out=()):
    out = io.StringIO()
    with fake_db(nagi, bsky, opted_out) as cur, contextlib.redirect_stdout(out):
        data = pipeline.fetch_from_bot_db()
    return data["interactions"], out.getvalue(), cur


class FetchTest(unittest.TestCase):
    def test_excluded_posts_are_replaced_by_the_next_ones(self):
        nagi = ([post("nagi", i, HEAVY) for i in range(3)] + [post("nagi", 3, mood=-3)]
                + [post("nagi", i) for i in range(4, 30)])
        bsky = [post("bsky", 100, HEAVY)] + [post("bsky", i) for i in range(101, 130)]
        rows, log, cur = fetch(nagi, bsky)
        by = {n: [r["post_text"] for r in rows if r["network"] == n] for n in ("nagi", "bsky")}
        self.assertEqual(by["nagi"], [f"散歩した{i}" for i in range(4, 19)])
        self.assertEqual(by["bsky"], [f"散歩した{i}" for i in range(101, 116)])
        self.assertIn("[除外] つらい話: Bluesky 1件, Nagi 4件", log)
        self.assertEqual(cur.scores(), [88])

    def test_the_log_has_neither_text_nor_did(self):
        _, log, _ = fetch([post("nagi", 1, HEAVY), post("nagi", 2)], [post("bsky", 3)])
        for secret in (HEAVY, "散歩", "did:", "at://", "なまえ"):
            self.assertNotIn(secret, log)

    def test_the_whole_text_is_checked(self):
        # LLM に渡るのは先頭150字だが、判定は全文で行う
        rows, _, _ = fetch([post("nagi", 1, "あ" * 200 + HEAVY), post("nagi", 2)])
        self.assertEqual([r["post_text"] for r in rows], ["散歩した2"])

    def test_the_mood_corrected_by_the_author_wins(self):
        _, _, cur = fetch([post("nagi", 1)])
        sql = {network: sql for network, _, sql in cur.queries}
        self.assertIn("COALESCE(m.user_valence, m.valence) AS mood", sql["nagi"])
        self.assertIn("LEFT JOIN nagi.post_moods", sql["nagi"])
        self.assertNotIn("post_moods", sql["bsky"])


class LowerTheBarTest(unittest.TestCase):
    def test_the_bar_goes_down_until_something_is_found(self):
        rows, log, cur = fetch([post("nagi", 1, HEAVY), post("nagi", 2, score=82), post("nagi", 3, score=75)])
        self.assertEqual(cur.scores(), [88, 84, 80])
        self.assertEqual([r["post_text"] for r in rows], ["散歩した2"])     # 外した投稿は戻さない
        self.assertIn("基準を84点以上に下げて", log)
        self.assertIn("基準を80点以上に下げて", log)

    def test_one_network_is_enough_to_stay_at_the_top(self):
        rows, _, cur = fetch([post("nagi", 1, score=82)], [post("bsky", 2)])
        self.assertEqual((cur.scores(), len(rows)), ([88], 1))

    def test_posts_without_text_do_not_count(self):
        rows, _, cur = fetch([post("nagi", 1, "  "), post("nagi", 2, score=82)])
        self.assertEqual(cur.scores(), [88, 84, 80])
        self.assertEqual([r["post_text"] for r in rows], ["散歩した2"])

    def test_it_stops_at_the_floor(self):
        rows, _, cur = fetch([post("nagi", 1, HEAVY), post("nagi", 2, score=71)])
        self.assertEqual(rows, [])
        self.assertEqual(cur.scores(), [88, 84, 80, 76, 72])


class OptOutTest(unittest.TestCase):
    """「動画に選ばれる」を OFF にした人（bot-tan-core #405）の除外との組み合わせ。"""

    def test_opted_out_posts_are_replaced_by_the_next_ones(self):
        nagi, bsky = [post("nagi", i) for i in range(20)], [post("bsky", i) for i in range(20)]
        rows, _, _ = fetch(nagi, bsky, opted_out=["did:plc:secret0"])
        for network in ("nagi", "bsky"):
            self.assertEqual([r["post_text"] for r in rows if r["network"] == network],
                             [f"散歩した{i}" for i in range(1, 16)])

    def test_the_bar_goes_down_when_only_opted_out_or_heavy_posts_are_left(self):
        rows, _, cur = fetch([post("nagi", 1), post("nagi", 2, HEAVY), post("nagi", 3, score=82)],
                             [post("bsky", 1)], opted_out=["did:plc:secret1"])
        self.assertEqual(cur.scores(), [88, 84, 80])
        self.assertEqual([r["post_text"] for r in rows], ["散歩した3"])


class MainWithoutCandidatesTest(unittest.TestCase):
    def test_no_llm_no_unity_and_one_notice(self):
        with fake_db([post("nagi", 1, HEAVY), post("nagi", 2, " ")]), \
             contextlib.redirect_stdout(io.StringIO()), \
             mock.patch("common.notify.warn") as warn, \
             mock.patch("common.unity_license.ensure") as ensure, \
             mock.patch.object(pipeline, "llm_json") as plan, \
             mock.patch.object(pipeline, "_llm_create") as script, \
             mock.patch.object(pipeline, "record_with_unity") as unity:
            pipeline.main()                       # 例外を出さずに終わる
        warn.assert_called_once()
        self.assertNotIn("did:", warn.call_args.args[0])
        for called in (ensure, plan, script, unity):
            called.assert_not_called()


class FailedPlanTest(unittest.TestCase):
    def test_excluded_posts_never_reach_the_script_prompt(self):
        data = {"interactions": fetch([post("nagi", 1, HEAVY), post("nagi", 2)], [post("bsky", 3)])[0]}
        reply = mock.MagicMock()
        reply.choices[0].message.content = "{}"
        with mock.patch.object(pipeline, "llm_json", side_effect=RuntimeError("down")) as plan_llm, \
             mock.patch.object(pipeline, "_llm_create", return_value=reply) as script_llm, \
             contextlib.redirect_stdout(io.StringIO()):
            plan = pipeline.plan_corner(data, history=[])
            pipeline.generate_script(data, plan=plan)
        script_prompt = script_llm.call_args.kwargs["messages"][1]["content"]
        for prompt in (plan_llm.call_args.args[1], script_prompt):
            self.assertNotIn(HEAVY, prompt)
            self.assertIn("1. [Bluesky]", prompt)
            self.assertIn("散歩した2", prompt)
        # 台本の LLM が一覧から選んだ番号で、同じ投稿を引ける
        self.assertEqual(pipeline.pick_source_post(data, 2)["uri"], post("nagi", 2)["uri"])
        self.assertIn(prompts.POST_SELECTION_RULES, script_prompt)


if __name__ == "__main__":
    unittest.main()
