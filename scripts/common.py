import json
import os
import re
import time

SHORTCODE_RE = re.compile(r':[^\s:]+:')


def log(msg, log_path=None):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        print(line.encode("ascii", "replace").decode("ascii"), flush=True)
    if log_path:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def extract_messages(item):
    """Yield (author_id, author_name, ts_usec, text, kind, renderer) for each message-like
    renderer found in a replay chat item's `item` dict."""
    for key, renderer in item.items():
        if not isinstance(renderer, dict):
            continue
        if "authorExternalChannelId" not in renderer:
            continue
        if "timestampUsec" not in renderer:
            continue
        author_id = renderer.get("authorExternalChannelId")
        author_name = None
        an = renderer.get("authorName")
        if isinstance(an, dict):
            author_name = an.get("simpleText")
        ts_usec = renderer.get("timestampUsec")
        text = ""
        msg = renderer.get("message")
        if isinstance(msg, dict):
            runs = msg.get("runs") or []
            parts = []
            for r in runs:
                if isinstance(r, dict) and "text" in r:
                    parts.append(r["text"])
                elif isinstance(r, dict) and "emoji" in r:
                    emo = r["emoji"]
                    shortcuts = emo.get("shortcuts") or emo.get("searchTerms") or []
                    if shortcuts:
                        parts.append(shortcuts[0])
            text = "".join(parts)
        yield author_id, author_name, ts_usec, text, key, renderer


def build_parts(renderer):
    """Extract rich message parts (text/emoji/sticker) with original (non-cached) URLs."""
    parts = []
    msg = renderer.get("message")
    if isinstance(msg, dict):
        for r in msg.get("runs") or []:
            if not isinstance(r, dict):
                continue
            if "text" in r:
                parts.append({"type": "text", "text": r["text"]})
            elif "emoji" in r:
                emo = r["emoji"]
                image = emo.get("image") or {}
                thumbs = image.get("thumbnails") or []
                url = thumbs[-1]["url"] if thumbs else None
                alt = (emo.get("shortcuts") or emo.get("searchTerms") or [""])[0]
                if url:
                    parts.append({"type": "emoji", "url": url, "alt": alt})
                elif alt:
                    parts.append({"type": "text", "text": alt})
    sticker = renderer.get("sticker")
    if isinstance(sticker, dict):
        thumbs = sticker.get("thumbnails") or []
        url = thumbs[-1]["url"] if thumbs else None
        alt = ""
        acc = sticker.get("accessibility")
        if isinstance(acc, dict):
            alt = (acc.get("accessibilityData") or {}).get("label", "")
        if url:
            parts.append({"type": "sticker", "url": url, "alt": alt})
    return parts


KIND_LABEL = {
    "liveChatTextMessageRenderer": "チャット",
    "liveChatPaidMessageRenderer": "スパチャ",
    "liveChatPaidStickerRenderer": "スパチャ(スタンプ)",
    "liveChatMembershipItemRenderer": "新規メンバー",
    "liveChatSponsorshipsGiftPurchaseAnnouncementRenderer": "ギフト購入",
    "liveChatSponsorshipsGiftRedemptionAnnouncementRenderer": "ギフト受領",
}
