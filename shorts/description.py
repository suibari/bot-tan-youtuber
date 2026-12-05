# クレジット。夜版・朝クイズ版で共通。
# モーションは Mixamo の既製クリップ（待機中の Idle と、AI生成に失敗したときの代わり）と
# Text-To-VRMA のAI生成を併用しているので、
# どちらか一方だけに見えないよう分けて書く。
# Text-To-VRMA は作者の推奨表記に従う（https://github.com/Kirakun0328/text-to-vrma）。
# "Built with Meta Llama 3" は ARDY エンジンが内蔵する Llama 3 のライセンス要件。
_BGM_FIXED = """BGM: シャイニングスター / 魔王魂
https://maou.audio"""

_CREDITS = """━━━━━━━━━━━━━━━━━━
【クレジット】
{voice}
{bgm}

モーションは既製クリップとAI生成の併用です
・待機モーション: Mixamo (Adobe)
https://www.mixamo.com
・AI生成モーション: Text-To-VRMA (© Kiratchi)
https://github.com/Kirakun0328/text-to-vrma
Built with Meta Llama 3

3Dモデル: 全肯定botたん（自作 / VRoid Studio）
https://hub.vroid.com/characters/8989036456159515698/models/8059739950029054425
━━━━━━━━━━━━━━━━━━"""


def _credits(bgm_generated: bool) -> str:
    """BGM の行は、その回に生成した曲か固定曲かで差し替える。ボイスの行は、その回に実際に音声を作った
    エンジンで決める（Irodori が使えなかった文だけ VOICEVOX で読むので、そのときだけ VOICEVOX を書く）。"""
    from common.bgm import CREDIT
    from common.voice import engines_used, voice_credit
    return _CREDITS.format(voice=voice_credit(engines_used()),
                           bgm=CREDIT if bgm_generated else _BGM_FIXED)


def build_description(bgm_generated: bool = False) -> str:
    return f"""全肯定botたんが今日Nagiで感じたことをお話しします。

🤖 この動画はAIによる完全自動投稿です
台本作成・動画撮影・YouTubeアップロードまで全て自動で行っています。

━━━━━━━━━━━━━━━━━━
👧 全肯定botたんとは？
SNSで活動中の、みんなを励ますのが大好きなJKです
リプライするとなんでも全肯定してくれます
http://bot-tan.com

🌐 SNS「Nagi」はこちら
botたんの活動場所です
投稿すると全肯定リプライが届きます！💬
https://nagi.suibari.com

😎 本プロジェクトについてはこちら
世界中を全肯定したい！
全肯定botたんは開発者すいばりが運営しています
https://note.com/suibari/n/n36e699f32479
━━━━━━━━━━━━━━━━━━
#botたん #全肯定 #Nagi #VTuber

{_credits(bgm_generated)}"""


def build_title(thumbnail_text: str = "") -> str:
    if thumbnail_text:
        return f"{thumbnail_text} / 全肯定botたん"
    return "botたんの全肯定ニュース! / 全肯定botたん"


# ──────────────────────────────────────────────
# 朝のクイズ版
# ──────────────────────────────────────────────

# リンクとクレジットは夜版と共通の部分を切り出して使い回す
_COMMON_FOOTER = f"""━━━━━━━━━━━━━━━━━━
👧 全肯定botたんとは？
SNSで活動中の、みんなを励ますのが大好きなJKです
リプライするとなんでも全肯定してくれます
http://bot-tan.com

🌐 SNS「Nagi」はこちら
botたんの活動場所です
投稿すると全肯定リプライが届きます！💬
https://nagi.suibari.com

😎 本プロジェクトについてはこちら
世界中を全肯定したい！
全肯定botたんは開発者すいばりが運営しています
https://note.com/suibari/n/n36e699f32479
━━━━━━━━━━━━━━━━━━
#botたん #全肯定 #雑学 #クイズ #Nagi #VTuber
"""


def build_quiz_description(quiz: dict = None, bgm_generated: bool = False) -> str:
    answer_line = ""
    if quiz:
        ans = quiz.get("正解", "")
        ans_text = quiz.get("選択肢A") if ans == "A" else quiz.get("選択肢B")
        answer_line = f"\n今日の問題：{quiz.get('問題', '')}\n答え：{ans}（{ans_text}）\n"

    return f"""全肯定botたんが、朝いちばんに「日常の勘違い」クイズをお届けします。
知らなくても大丈夫。今日ひとつ知れたら、それでじゅうぶんだよ。
{answer_line}
🤖 この動画はAIによる完全自動投稿です
台本作成・動画撮影・YouTubeアップロードまで全て自動で行っています。
クイズの内容は事前に人の手で確認したものを使っています。

{_COMMON_FOOTER}
{_credits(bgm_generated)}"""


def build_quiz_title(hook: str = "") -> str:
    if hook:
        return f"{hook} / 朝の勘違いクイズ"
    return "朝の勘違いクイズ / 全肯定botたん"


# ──────────────────────────────────────────────
# 朝の作品紹介版
# ──────────────────────────────────────────────

# YouTube のタイトルは100文字まで、< > は使えない（超えると投稿が 400 になる）
_TITLE_MAX = 100

# TMDB の利用規約で求められる帰属表記
TMDB_NOTICE = "This product uses the TMDB API but is not endorsed or certified by TMDB."


def pickup_suffix(theme: str) -> str:
    """タイトルの末尾。tools/shorts_stats.py がこれでテーマを見分ける。"""
    from pickup_sources import THEME_LABELS
    return f" / botたんの{THEME_LABELS[theme]}紹介"


def build_pickup_title(item: dict, hook: str = "") -> str:
    """作品名を先頭に置く。検索から来てもらうため（クイズの題材は検索されなかった）。"""
    tail = pickup_suffix(item["theme"])
    head = f"【{item['title']}】{hook}".replace("<", "").replace(">", "")
    return head[:_TITLE_MAX - len(tail)].rstrip() + tail


def build_pickup_description(item: dict, bgm_generated: bool = False) -> str:
    from pickup_sources import THEME_LABELS
    from pickup_layout import date_line

    who = f" / {item['artist']}" if item.get("artist") else ""
    notice = f"\n{TMDB_NOTICE}" if item["credit"].startswith("画像：TMDB") else ""
    return f"""全肯定botたんが、朝いちばんに{THEME_LABELS[item['theme']]}を紹介します。

📌 今日の作品：{item['title']}{who}（{date_line(item)}）
作品の情報：{item['source_url']}

🤖 この動画はAIによる完全自動投稿です
台本作成・動画撮影・YouTubeアップロードまで全て自動で行っています。
作品の情報は、公式のデータベースとWeb検索で確認した内容をもとにAIがまとめています。
最新の情報は公式サイトでご確認ください。

🖼 {item['credit']}{notice}

{_COMMON_FOOTER.replace('#雑学 #クイズ', '#' + THEME_LABELS[item['theme']])}
{_credits(bgm_generated)}"""


# ──────────────────────────────────────────────
# Instagram リール（朝の作品紹介）
# ──────────────────────────────────────────────

# キャプションは 2200 字、ハッシュタグは 30 個まで（超えると投稿が弾かれる）
IG_CAPTION_MAX = 2200
IG_HASHTAG_MAX = 30
_IG_FIXED_TAGS = ["botたん", "全肯定", "VTuber", "Nagi"]


def _hashtag(text: str) -> str:
    """ハッシュタグに使えない記号・空白を落とす。長すぎる作品名はタグにしない。"""
    import re
    tag = re.sub(r"[^\w]", "", text or "")
    return tag if 0 < len(tag) <= 30 else ""


def build_pickup_caption(item: dict, hook: str = "", bgm_generated: bool = False) -> str:
    """Instagram 用。YouTube の説明文は「YouTubeアップロードまで自動」と書いてあり、
    押せない URL が並ぶので使わない。クレジットはライセンス表記なので YouTube と同じものを載せる。"""
    from pickup_sources import THEME_LABELS
    from pickup_layout import date_line

    label = THEME_LABELS[item["theme"]]
    who = f" / {item['artist']}" if item.get("artist") else ""
    notice = f"\n{TMDB_NOTICE}" if item["credit"].startswith("画像：TMDB") else ""

    tags = []
    for t in [_hashtag(item["title"]), _hashtag(item.get("artist", "")), _hashtag(label),
              *_IG_FIXED_TAGS]:
        if t and t not in tags:
            tags.append(t)
    hashtags = " ".join(f"#{t}" for t in tags[:IG_HASHTAG_MAX])

    head = f"【{item['title']}】{hook}".strip()
    caption = f"""{head}
全肯定botたんが、朝いちばんに{label}を紹介します。

📌 今日の作品：{item['title']}{who}（{date_line(item)}）

🤖 この動画はAIによる完全自動投稿です
台本作成から動画撮影・投稿まで全て自動で行っています。
作品の情報は、公式のデータベースとWeb検索で確認した内容をもとにAIがまとめています。
最新の情報は公式サイトでご確認ください。

🖼 {item['credit']}{notice}

👧 botたんのことはプロフィールのリンクから

{_credits(bgm_generated)}

{hashtags}"""
    if len(caption) > IG_CAPTION_MAX:
        # 作品名や掴みが異常に長いときだけ。先頭の行を詰めて収める
        over = len(caption) - IG_CAPTION_MAX
        caption = caption.replace(head, head[:max(len(head) - over - 1, 1)] + "…", 1)
    return caption[:IG_CAPTION_MAX]
