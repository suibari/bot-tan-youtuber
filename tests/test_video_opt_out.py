"""夜の動画の候補から「動画に選ばれる」を OFF にした人を外す（shorts/video_opt_out.py）。"""

import unittest

import video_opt_out as vo


class FakeCursor:
    """execute された SQL と引数を記録し、用意した結果を順に返す。"""

    def __init__(self, present=True, dids=()):
        self.present = present
        self.dids = list(dids)
        self.executed = []
        self._next = None

    def execute(self, query, params=None):
        self.executed.append((query, params))
        if "to_regclass" in query:
            self._next = [{"present": self.present}]
        else:
            self._next = [{"did": d} for d in self.dids]

    def fetchone(self):
        return self._next[0]

    def fetchall(self):
        return self._next


class FetchOptedOutTest(unittest.TestCase):
    def test_reads_only_the_video_switch(self):
        cur = FakeCursor(dids=["did:plc:alice"])
        self.assertEqual(vo.fetch_opted_out_dids(cur), {"did:plc:alice"})
        query, params = cur.executed[-1]
        self.assertIn("affirmative_bot.feature_opt_outs", query)
        self.assertEqual(params, ("videoSelection",))

    def test_no_table_means_nobody_opted_out(self):
        cur = FakeCursor(present=False, dids=["did:plc:alice"])
        self.assertEqual(vo.fetch_opted_out_dids(cur), set())
        self.assertEqual(len(cur.executed), 1)


class ExcludeTest(unittest.TestCase):
    def test_removes_both_networks_by_did(self):
        rows = [
            {"network": "nagi", "did": "did:plc:alice", "uri": "at://a/nagi"},
            {"network": "bsky", "did": "did:plc:alice", "uri": "at://a/bsky"},
            {"network": "bsky", "did": "did:plc:bob", "uri": "at://b/bsky"},
        ]
        kept = vo.exclude_opted_out(rows, {"did:plc:alice"})
        self.assertEqual([r["uri"] for r in kept], ["at://b/bsky"])

    def test_keeps_everything_when_nobody_opted_out(self):
        rows = [{"network": "nagi", "did": "did:plc:alice"}]
        self.assertIs(vo.exclude_opted_out(rows, set()), rows)


if __name__ == "__main__":
    unittest.main()
