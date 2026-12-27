"""夜の動画の候補から、「動画に選ばれる」を OFF にした人の投稿を外す（bot-tan-core #405）。

設定は DID 単位で、切り替えの入口は Nagi の設定画面だけ。止めた人は Nagi・Bluesky の両方の候補から外す。
正本は bot-tan-core の affirmative_bot.feature_opt_outs（行があれば止めている）で、
この動画の設定は feature = 'videoSelection'。表と値を変えるときは bot-tan-core の
packages/database/src/botFeatureSwitches.ts と合わせること。

除外は候補を取った後に Python 側で行う（候補 SQL の条件はそのまま）。表がまだ無い DB
（bot-tan-core のデプロイ前）では誰も止めていないのと同じなので、何も外さない。
"""

OPT_OUT_FEATURE = "videoSelection"


def fetch_opted_out_dids(cur) -> set[str]:
    """「動画に選ばれる」を OFF にしている DID。表が無ければ空。"""
    cur.execute("SELECT to_regclass('affirmative_bot.feature_opt_outs') IS NOT NULL AS present")
    row = cur.fetchone()
    present = row["present"] if isinstance(row, dict) else row[0]
    if not present:
        print("[DB] affirmative_bot.feature_opt_outs が無いので、動画選出の OFF は見ない（全員 ON 扱い）")
        return set()
    cur.execute(
        "SELECT did FROM affirmative_bot.feature_opt_outs WHERE feature = %s",
        (OPT_OUT_FEATURE,),
    )
    return {r["did"] if isinstance(r, dict) else r[0] for r in cur.fetchall()}


def exclude_opted_out(rows: list[dict], opted_out: set[str]) -> list[dict]:
    """OFF の人の行を外す。Nagi・Bluesky のどちらの行も did で判定する。"""
    if not opted_out:
        return rows
    kept = [r for r in rows if r.get("did") not in opted_out]
    if len(kept) != len(rows):
        # 誰を外したかは出さない（件数だけ）
        print(f"[DB] 動画選出を OFF にしている人の投稿を {len(rows) - len(kept)} 件外しました")
    return kept
