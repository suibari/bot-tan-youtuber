#!/usr/bin/env python3
"""夜の動画を Bluesky に投稿する。

夜版は YouTube をやめて Bluesky に出す（YouTube AI に「いろいろ投稿しすぎ」と
言われ、YouTube は朝のクイズだけに絞った）。18:00 にこのモジュールが動画ポストを出し、
その夜のおやすみポスト（bsky-affirmative-bot）が RP とコメントで紹介する。
両者は DB の affirmative_bot.night_videos でつながる（night_videos.py）。

投稿は「投稿用 JSON」（pipeline.py が mp4 の隣に書く）だけを見て行う。
収録と投稿を分けておけば、SKIP_BLUESKY=true で撮って中身を確かめてから、

    ./venv/bin/python shorts/bluesky.py --from /tmp/bottan_XXXX_bluesky.json

で同じものを投稿できる。

動画は bot の PDS へ com.atproto.repo.uploadBlob で直接上げる。動画の正本は PDS の blob で、
Bluesky は投稿を拾ってから自分で変換する（投稿直後は少しのあいだ再生できないことがある）。
以前は Bluesky の動画サービスを通していたが、アカウントがテイクダウンされると
アップロードごと拒否される（2026-12-27）。PDS へ直接なら Bluesky 側の状態に左右されない。

--upload-only を付けると、blob を上げて投稿予定のレコードを表示するところで止まる。

認証は bot のアカウント（BSKY_DID か BLUESKY_HANDLE と、BSKY_APP_PASSWORD か
BLUESKY_PASSWORD）。DID を優先するのは bsky-affirmative-bot と同じ理由で、
ハンドルは変わりうるから。
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common.env import env_flag  # noqa: E402  (.env もここで読まれる)

# PDS を DID ドキュメントから引けなかったときのログイン先。BOT_PDS_URL で上書きできる
# （bsky-affirmative-bot と同じ変数名）
ENTRYWAY = "https://bsky.social"
PLC_DIRECTORY = "https://plc.directory"
PUBLIC_API = "https://public.api.bsky.app"

POST_MAX_GRAPHEMES = 300
HASHTAGS = "#全肯定botたん #Bottan"
HTTP_TIMEOUT = 30
UPLOAD_TIMEOUT = 300
FASTSTART_TIMEOUT = 60

_URL_RE = re.compile(r"https?://\S+")


# ──────────────────────────────────────────────
# 文面
# ──────────────────────────────────────────────

def strip_links(text: str) -> str:
    """LLM の文から URL と @ を取り除く。

    添え文に載せてよい URL はシステムが付ける紹介元のリンクだけ（bsky-affirmative-bot の
    assertSourcedUrls と同じ考え方。モデルは「ありそうな」URL を作る）。
    @ はメンションとして通知が飛ぶ形を残さないため（sanitizeBotPostFacets と同じ方針）。
    """
    text = _URL_RE.sub("", text or "")
    text = text.replace("@", "").replace("＠", "")
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def public_post_url(uri: str) -> str | None:
    """at:// URI を、ブラウザで開ける公開 URL にする（bsky 側 scheduledPostContent.ts と同じ規則）。"""
    m = re.match(r"^at://(did:(?:plc|web):[^/]+)/([^/]+)/([^/]+)$", uri or "")
    if not m:
        return None
    did, collection, rkey = m.groups()
    if collection == "app.bsky.feed.post":
        return f"https://bsky.app/profile/{did}/post/{quote(rkey, safe='')}"
    if collection == "com.suibari.nagi.post":
        return f"https://nagi.suibari.com/thread/{quote(did, safe='')}/{quote(rkey, safe='')}"
    if collection == "site.standard.document":
        return f"https://nagi.suibari.com/blog/{quote(did, safe='')}/{quote(rkey, safe='')}"
    return None


def grapheme_len(text: str) -> int:
    """書記素の数の近似。結合文字・異体字セレクタ・ZWJ の続きを前の文字に含める。

    Bluesky の 300 制限は書記素で数える。len() だと絵文字の結合で多めに数えるだけなので
    安全側に倒れるが、こちらのほうが無駄に英訳をリプライへ追い出さない。
    """
    n, joined = 0, False
    for ch in text:
        if joined:
            joined = False
            continue
        if ch == "‍":
            joined = True
            continue
        if unicodedata.combining(ch) or 0xFE00 <= ord(ch) <= 0xFE0F or 0x1F3FB <= ord(ch) <= 0x1F3FF:
            continue
        n += 1
    return n


def _with_link(body: str, url: str | None) -> tuple[str, list[dict]]:
    """本文の末尾に URL を置き、その範囲に link facet を付ける（バイトオフセット）。"""
    if not url:
        return body, []
    text = f"{body}\n{url}" if body else url
    start = len(text.encode("utf-8")) - len(url.encode("utf-8"))
    facet = {
        "index": {"byteStart": start, "byteEnd": start + len(url.encode("utf-8"))},
        "features": [{"$type": "app.bsky.richtext.facet#link", "uri": url}],
    }
    return text, [facet]


def build_post_texts(job: dict) -> list[tuple[str, list[dict]]]:
    """動画ポスト（と、収まらなければ英語のリプライ）の本文と facet。

    1本目: 日本語の添え文 + 英語の添え文 + ハッシュタグ + 紹介元のリンク。
    300 を超えるときは英語を2本目（リプライ）へ回す。
    """
    ja = strip_links(job.get("caption_ja") or job.get("hook_ja") or "")
    en = strip_links(job.get("caption_en") or "")
    url = (job.get("source") or {}).get("url")

    parts = [p for p in (ja, en, HASHTAGS) if p]
    first, facets = _with_link("\n\n".join(parts), url)
    if grapheme_len(first) <= POST_MAX_GRAPHEMES:
        return [(first, facets)]

    first, facets = _with_link("\n\n".join(p for p in (ja, HASHTAGS) if p), url)
    if grapheme_len(first) > POST_MAX_GRAPHEMES:
        # 日本語だけでも溢れるのは添え文が長すぎるとき。リンクを残して文を切る
        room = POST_MAX_GRAPHEMES - grapheme_len(f"\n\n{HASHTAGS}\n{url or ''}") - 1
        first, facets = _with_link("\n\n".join([ja[:room] + "…", HASHTAGS]), url)
    out = [(first, facets)]
    if en:
        out.append((en[:POST_MAX_GRAPHEMES], []))
    return out


# ──────────────────────────────────────────────
# XRPC
# ──────────────────────────────────────────────

def fetch_display_names(dids: list[str]) -> dict[str, str]:
    """Bluesky の DID → 表示名（無ければハンドル）。失敗したら空で返す（DID のまま使われる）。"""
    names: dict[str, str] = {}
    dids = list(dict.fromkeys(d for d in dids if d))
    for i in range(0, len(dids), 25):
        try:
            r = requests.get(f"{PUBLIC_API}/xrpc/app.bsky.actor.getProfiles",
                             params=[("actors", d) for d in dids[i:i + 25]], timeout=HTTP_TIMEOUT)
            r.raise_for_status()
            for p in r.json().get("profiles", []):
                names[p["did"]] = (p.get("displayName") or "").strip() or p.get("handle") or p["did"]
        except Exception as e:
            print(f"[Bluesky] 表示名の取得に失敗しました（DID のまま続行）: {e}")
    return names


def _service_pds(did_doc: dict) -> str | None:
    for svc in (did_doc or {}).get("service", []):
        if svc.get("id", "").endswith("#atproto_pds") and svc.get("serviceEndpoint"):
            return svc["serviceEndpoint"].rstrip("/")
    return None


def resolve_pds(identifier: str) -> str:
    """アカウントがある PDS を返す。createSession はここへ送る。

    2026-12-04、botたんを pds.nagi.nexus へ移した直後に bsky.social 固定のまま
    ログインして 401 になり、夜の動画が出なかった。PDS は DID ドキュメントから引く。
    引けなければ BOT_PDS_URL、それも無ければ bsky.social。
    """
    fallback = (os.getenv("BOT_PDS_URL") or "").strip().rstrip("/") or ENTRYWAY
    try:
        did = identifier
        if not did.startswith("did:"):
            r = requests.get(f"{PUBLIC_API}/xrpc/com.atproto.identity.resolveHandle",
                             params={"handle": identifier}, timeout=HTTP_TIMEOUT)
            r.raise_for_status()
            did = r.json()["did"]
        if did.startswith("did:plc:"):
            url = f"{PLC_DIRECTORY}/{did}"
        elif did.startswith("did:web:"):
            url = f"https://{did[len('did:web:'):]}/.well-known/did.json"
        else:
            raise ValueError(f"未対応の DID: {did}")
        r = requests.get(url, timeout=HTTP_TIMEOUT)
        r.raise_for_status()
        pds = _service_pds(r.json())
        if pds:
            return pds
        raise ValueError("DID ドキュメントに #atproto_pds がありません")
    except Exception as e:
        print(f"[Bluesky] PDS の解決に失敗しました（{fallback} を使います）: {e}")
        return fallback


class Session:
    def __init__(self):
        identifier = os.getenv("BSKY_DID") or os.getenv("BLUESKY_HANDLE")
        password = os.getenv("BSKY_APP_PASSWORD") or os.getenv("BLUESKY_PASSWORD")
        if not identifier or not password:
            raise RuntimeError("Bluesky の認証情報がありません（BSKY_DID/BLUESKY_HANDLE と "
                               "BSKY_APP_PASSWORD/BLUESKY_PASSWORD）")
        login_pds = resolve_pds(identifier)
        r = requests.post(f"{login_pds}/xrpc/com.atproto.server.createSession",
                          json={"identifier": identifier, "password": password},
                          timeout=HTTP_TIMEOUT)
        r.raise_for_status()
        data = r.json()
        self.did = data["did"]
        self.jwt = data["accessJwt"]
        self.pds = _service_pds(data.get("didDoc")) or login_pds
        print(f"[Bluesky] ログイン: {self.did} (PDS {self.pds})")

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.jwt}"}

    def get(self, nsid: str, **params) -> dict:
        r = requests.get(f"{self.pds}/xrpc/{nsid}", params=params, headers=self._headers(),
                         timeout=HTTP_TIMEOUT)
        r.raise_for_status()
        return r.json()

    def post(self, nsid: str, body: dict) -> dict:
        r = requests.post(f"{self.pds}/xrpc/{nsid}", json=body, headers=self._headers(),
                          timeout=HTTP_TIMEOUT)
        if not r.ok:
            raise RuntimeError(f"{nsid} が失敗しました: HTTP {r.status_code} {r.text[:300]}")
        return r.json()


def _faststart(mp4_path: str, out_path: str) -> str:
    """moov を先頭に移した複製を作り、アップロードするファイルのパスを返す。

    blob をそのまま配信したとき、全部読み終わる前に再生を始められるようにするため。
    再エンコードはしない。失敗しても動画自体は使えるので、元のファイルで続ける。
    """
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", mp4_path,
                        "-c", "copy", "-movflags", "+faststart", out_path],
                       check=True, capture_output=True, text=True, timeout=FASTSTART_TIMEOUT)
        if Path(out_path).stat().st_size > 0:
            return out_path
        reason = "出力が空です"
    except (OSError, subprocess.SubprocessError) as e:
        reason = (getattr(e, "stderr", None) or str(e))[:300]
    print(f"[Bluesky] faststart に失敗しました（元のファイルを上げます）: {reason}")
    return mp4_path


def _check_blob(blob: dict | None, size: int) -> dict:
    """PDS が返した blob が、上げた動画そのものを指しているか確かめる。"""
    blob = blob if isinstance(blob, dict) else {}
    ref = blob.get("ref")
    if not (isinstance(ref, dict) and ref.get("$link")):
        raise RuntimeError(f"uploadBlob の応答に CID がありません: {blob}")
    if blob.get("mimeType") != "video/mp4":
        raise RuntimeError(f"uploadBlob の mimeType が video/mp4 ではありません: {blob}")
    if blob.get("size") != size:
        raise RuntimeError(f"uploadBlob のサイズが一致しません（送信 {size} バイト）: {blob}")
    return blob


def upload_video(sess: Session, mp4_path: str) -> dict:
    """動画を PDS へ上げ、投稿に埋め込む blob を返す。"""
    with tempfile.TemporaryDirectory(prefix="bottan_upload_") as tmp:
        path = _faststart(mp4_path, str(Path(tmp) / "video.mp4"))
        size = Path(path).stat().st_size
        print(f"[Bluesky] 動画を PDS へアップロード中（{size / 1e6:.1f}MB）...")
        with open(path, "rb") as f:
            r = requests.post(f"{sess.pds}/xrpc/com.atproto.repo.uploadBlob",
                              headers={**sess._headers(), "Content-Type": "video/mp4"},
                              data=f, timeout=UPLOAD_TIMEOUT)
    if not r.ok:
        raise RuntimeError(f"uploadBlob が失敗しました: HTTP {r.status_code} {r.text[:300]}")
    blob = _check_blob(r.json().get("blob"), size)
    print(f"[Bluesky] アップロード完了: {blob['ref']['$link']}（{size} バイト）")
    return blob


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def build_video_record(job: dict, blob: dict) -> dict:
    """1本目（動画ポスト）のレコード。"""
    alt = (job.get("hook_ja") or "").strip()
    if job.get("hook_en"):
        alt = f"{alt} / {job['hook_en']}".strip(" /")
    langs = ["ja", "en"] if job.get("caption_en") else ["ja"]

    first_text, first_facets = build_post_texts(job)[0]
    record = {
        "$type": "app.bsky.feed.post",
        "text": first_text,
        "createdAt": _now_iso(),
        "langs": langs,
        "embed": {
            "$type": "app.bsky.embed.video",
            "video": blob,
            "alt": f"全肯定botたんの動画。{alt}"[:1000],
            "aspectRatio": {"width": int(job.get("width") or 1080),
                            "height": int(job.get("height") or 1920)},
        },
    }
    if first_facets:
        record["facets"] = first_facets
    return record


def build_reply_record(text: str, facets: list[dict], root: dict, parent: dict) -> dict:
    """2本目以降（1本目に収まらなかった英語）のレコード。"""
    reply = {"$type": "app.bsky.feed.post", "text": text, "createdAt": _now_iso(),
             "langs": ["en"], "reply": {"root": root, "parent": parent}}
    if facets:
        reply["facets"] = facets
    return reply


def create_video_post(sess: Session, job: dict, blob: dict) -> dict:
    """動画ポストを作る。返り値は1本目の {uri, cid}（おやすみポストが RP するのはこれ）。"""
    record = build_video_record(job, blob)
    root = sess.post("com.atproto.repo.createRecord",
                     {"repo": sess.did, "collection": "app.bsky.feed.post", "record": record})
    root = {"uri": root["uri"], "cid": root["cid"]}

    parent = root
    for text, facets in build_post_texts(job)[1:]:
        reply = build_reply_record(text, facets, root, parent)
        res = sess.post("com.atproto.repo.createRecord",
                        {"repo": sess.did, "collection": "app.bsky.feed.post", "record": reply})
        parent = {"uri": res["uri"], "cid": res["cid"]}
    return root


def upload_only(job_path: str) -> dict:
    """blob を PDS へ上げ、投稿予定のレコードを表示する。投稿・DB・通知・JSON には触れない。

    どのレコードからも参照されない blob は、PDS がしばらくして片付ける。
    """
    job = json.loads(Path(job_path).read_text())
    blob = upload_video(Session(), job["mp4"])
    pending = {"uri": "（1本目の投稿後に決まる）", "cid": "（同左）"}
    records = [build_video_record(job, blob)]
    records += [build_reply_record(text, facets, pending, pending)
                for text, facets in build_post_texts(job)[1:]]
    for i, record in enumerate(records, 1):
        print(f"--- {i}本目（投稿予定）---\n{json.dumps(record, ensure_ascii=False, indent=2)}")
    return blob


def post_from_job(job_path: str) -> dict:
    """投稿用 JSON の動画を投稿し、DB に記録する。

    同じ JSON を二度投稿しないよう、投稿できたら JSON に posted を書き戻す。
    """
    from common import notify

    job = json.loads(Path(job_path).read_text())
    if job.get("posted"):
        print(f"[Bluesky] 投稿済みです: {job['posted']['uri']}")
        if not job.get("recorded"):
            # 投稿はできたが DB に書けなかった回。もう一度叩けば記録だけやり直せる
            _record(job, job_path)
        return job["posted"]
    if not Path(job["mp4"]).exists():
        raise FileNotFoundError(job["mp4"])

    sess = Session()
    blob = upload_video(sess, job["mp4"])
    root = create_video_post(sess, job, blob)
    url = public_post_url(root["uri"]) or root["uri"]
    print(f"[Bluesky] 投稿しました: {url}")

    job["posted"] = {**root, "url": url, "at": _now_iso()}
    Path(job_path).write_text(json.dumps(job, ensure_ascii=False, indent=2, default=str))

    notify.bluesky_posted(url, job.get("caption_ja") or "")
    _record(job, job_path)
    return job["posted"]


def _record(job: dict, job_path: str) -> None:
    """おやすみポストへ渡す記録（night_videos）。失敗したら投げる（記録が無いと紹介されない）。

    あわせて、話した型・切り口を台帳（night_history）に残す。こちらは失敗しても投げない
    （次の回の型選びが1回ずれるだけ）。
    """
    import night_history
    import night_videos
    night_videos.save(job, job["posted"]["uri"], job["posted"]["cid"])
    try:
        night_history.append(job)
    except Exception as e:
        print(f"[台帳] 書き込み失敗: {e}")
    job["recorded"] = True
    Path(job_path).write_text(json.dumps(job, ensure_ascii=False, indent=2, default=str))


def main() -> int:
    ap = argparse.ArgumentParser(description="夜の動画を Bluesky に投稿する")
    ap.add_argument("--from", dest="job", required=True, help="pipeline.py が書いた投稿用 JSON")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="本文を表示するだけで投稿しない")
    mode.add_argument("--upload-only", action="store_true",
                      help="動画を PDS へ上げ、投稿予定のレコードを表示して終わる（投稿しない）")
    args = ap.parse_args()
    if args.dry_run or env_flag("SKIP_BLUESKY"):
        job = json.loads(Path(args.job).read_text())
        for i, (text, facets) in enumerate(build_post_texts(job), 1):
            print(f"--- {i}本目（{grapheme_len(text)}字）---\n{text}\nfacets={facets}")
        return 0
    if args.upload_only:
        upload_only(args.job)
        return 0
    post_from_job(args.job)
    return 0


if __name__ == "__main__":
    sys.exit(main())
