"""夜の動画の候補から、重い打ち明け話（病気・死別・希死念慮など）を外す判定。

動画は表示名とリンクつきで投稿を紹介するので、重い打ち明けを取り上げると本人の話が
大きく広まってしまう。頭痛や「しんどい」のような軽い話は外さない。つらい中でも前を
向いている投稿は、見た人の励みになることがあるため（issue #21 のオーナー決定）。

語句の判定は bot-tan-core の isSeriousCare の移植:
  packages/bot_brain/src/ai/careGuard.ts（NOT_CARE_CONTEXT / SERIOUS_CONTEXT / matchesContext）
  commit 600b796fb8731438bd4592aa665cae6b6c235878
  （draft PR suibari/bot-tan-core#373、branch suibari/feat-care-tier2-366。移植時点で main に無い）
移植元が変わったら _SERIOUS_CONTEXT を合わせ直す。こちらで足した語は _EXTRA_CONTEXT に分けてある。
"""

import re
import unicodedata

# 気分の採点（nagi.post_moods、-5〜+5）がこの値以下の投稿は外す
MOOD_EXCLUDE_MAX = -3

# JS の \b・\w は ASCII だけを単語の文字とみなす。Python の既定は日本語も単語の文字なので、
# そのままだと「昨日surgeryを受けた」のように日本語に隣り合う英単語を見落とす
_JA = re.ASCII
_EN = re.ASCII | re.IGNORECASE

# つらい文脈の語に見えるが、そうではないもの。判定の前に取り除く
_NOT_CARE_CONTEXT = [
    re.compile(r"痛い(?:出費|ところ|目)|痛(?:バ|車|ネイル|快)", _JA),
    re.compile(r"(?:システム|通信|サーバー?|ネットワーク|回線|電波|接続|ネット)障害|障害(?:対応|物|報告|情報)", _JA),
    re.compile(r"限界(?:オタク|化|突破)|憂鬱|死にゲー", _JA),
    re.compile(r"\bsick of\b|\bdied laughing\b|\bpain in the (?:neck|butt|ass)\b", _EN),
]

# 病気・障害・介護・死別・失職・深い落ち込み
_SERIOUS_CONTEXT = [
    re.compile(r"病気|持病|難病|闘病|看病|急病|怪我|ケガ|(?:^|[をのはで\s、。])けが(?:を|し|が|で|の)|骨折|捻挫|治ら|治療|通院|入院|手術|後遺症|障害|障がい|退院|点滴|副作用|休職|失職|解雇|癌|抗がん|がん(?:検診|治療|が見つ|と診断)", _JA),
    re.compile(r"介護|看取|余命|亡くな|死別|訃報|葬儀|葬式|お葬|お通夜|命日", _JA),
    re.compile(r"鬱|うつ(?:病|っぽ|状態|が(?:ひど|つら|辛|悪)|で(?:休|動け|寝込|通))|消えたい|消えてしまいたい|死にた|自傷|リストカット|(?<![ァ-ヶー])リスカ", _JA),
    re.compile(r"\b(?:illness|sickness|disease|chronic|surgery|hospital\w*|treatment|disab\w+|caregiv\w+|cancer)\b", _EN),
    re.compile(r"\b(?:passed away|died|funeral|grie(?:f|ving)|depress\w+|suicid\w+|self-harm|want to (?:die|disappear))\b", _EN),
]

# 移植元に無く、こちらで足した語。移植元と同じ「重い病気・死別・希死念慮」の範囲の漏れだけを補う。
# 発熱のような軽い体調不良や、いじめ・虐待のような別の種類の話へは広げない
_EXTRA_CONTEXT = [
    re.compile(r"白血病|認知症|脳梗塞|心筋梗塞", _JA),
    # 「他界隈」（ほかの界隈）は別の語
    re.compile(r"亡くし|虹の橋|急逝|逝去|他界(?!隈)|喪中|四十九日", _JA),
    re.compile(r"自殺|希死念慮|いなくなりたい|生き(?:てい|て)?たくない", _JA),
    re.compile(r"\bkill(?:ing)? myself\b", _EN),
]


def is_serious_care(text: str | None) -> bool:
    """重い打ち明け（またはそれを題材にした作品の話）が書かれているか。全文を渡すこと。"""
    if not text:
        return False
    body = unicodedata.normalize("NFKC", text).replace("’", "'")
    for pattern in _NOT_CARE_CONTEXT:
        body = pattern.sub(" ", body)
    return any(p.search(body) for p in _SERIOUS_CONTEXT + _EXTRA_CONTEXT)


def should_exclude(row: dict) -> bool:
    """候補の1行を外すか。mood は Nagi の行だけが持つ（未採点なら None で、語句だけで判定する）。"""
    mood = row.get("mood")
    if mood is not None and mood <= MOOD_EXCLUDE_MAX:
        return True
    return is_serious_care(row.get("post_text"))
