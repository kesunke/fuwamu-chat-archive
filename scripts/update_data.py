"""Incremental update: find archives not yet processed, download their live chat
replay, and fold new "first ever comment per user" records into data/aggregate.json.

Only touches videos that are not already in data/known_videos.json (and retries any
video previously parked in data/pending_member.json because member-only auth failed).
Never re-scans the whole channel history.
"""
import json
import locale
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import log, load_json, save_json, extract_messages, build_parts, SHORTCODE_RE, KIND_LABEL

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
VIDEOS_PATH = os.path.join(DATA, "videos.json")
KNOWN_PATH = os.path.join(DATA, "known_videos.json")
PENDING_PATH = os.path.join(DATA, "pending_member.json")
MEMBER_PATH = os.path.join(DATA, "member_videos.json")
AGG_PATH = os.path.join(DATA, "aggregate.json")
AUTHOR_NAMES_PATH = os.path.join(DATA, "author_names.json")
PARTS_PATH = os.path.join(DATA, "emoji_parts.json")
LOG_PATH = os.path.join(DATA, "update_log.txt")
LOG_MAX_LINES = 500
CHAT_TMP_DIR = os.path.join(BASE, "t")
COMMENTS_DIR = os.path.join(DATA, "comments")
COOKIES_SECRET = os.path.join(BASE, "cookies_secret.txt")
COOKIES_WORKING = os.path.join(BASE, "cookies_working.txt")
CHANNEL_URL = "https://www.youtube.com/@yoiyume_fuwamu/streams"
MAX_NEW_PER_RUN = 15  # safety cap so a single run can't balloon

os.makedirs(CHAT_TMP_DIR, exist_ok=True)


def fetch_channel_videos():
    cmd = [sys.executable, "-m", "yt_dlp", "--flat-playlist", "--dump-single-json", CHANNEL_URL]
    result = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300
    )
    data = json.loads(result.stdout)
    out = []
    for e in data.get("entries") or []:
        if e.get("live_status") == "was_live":
            out.append({"id": e["id"], "title": e.get("title") or "", "duration": e.get("duration")})
    return out


def try_download(vid, use_cookies):
    out_template = os.path.join(CHAT_TMP_DIR, vid)
    chat_file = out_template + ".live_chat.json"
    url = f"https://www.youtube.com/watch?v={vid}"
    if use_cookies:
        cmd = [
            sys.executable, "-m", "yt_dlp",
            "--remote-components", "ejs:github", "--js-runtimes", "node",
            "--cookies", COOKIES_WORKING,
            "--skip-download", "--write-subs", "--sub-langs", "live_chat",
            "--no-warnings", "--retries", "3", "--fragment-retries", "5",
            "-o", out_template, url,
        ]
    else:
        cmd = [
            sys.executable, "-m", "yt_dlp",
            "--skip-download", "--write-subs", "--sub-langs", "live_chat",
            "--no-warnings", "--retries", "2",
            "-o", out_template, url,
        ]
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True,
            encoding=locale.getpreferredencoding(False), errors="replace", timeout=900
        )
    except subprocess.TimeoutExpired:
        return None, "timeout after 900s"
    if os.path.exists(chat_file):
        return chat_file, None
    reason = ((result.stderr or "") + (result.stdout or "")).strip()
    return None, reason[-500:] if reason else "no chat file produced (no error output)"


def process_video(vid, title, chat_file, aggregate, parts_result, author_names):
    msg_count = 0
    new_authors = 0
    all_messages = []
    with open(chat_file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            rca = obj.get("replayChatItemAction")
            if not rca:
                continue
            offset_msec = rca.get("videoOffsetTimeMsec")
            try:
                offset_sec = int(offset_msec) // 1000 if offset_msec is not None else None
            except (TypeError, ValueError):
                offset_sec = None
            for act in (rca.get("actions") or []):
                add = act.get("addChatItemAction")
                if not add:
                    continue
                item = add.get("item")
                if not item:
                    continue
                for author_id, author_name, ts_usec, text, kind, renderer in extract_messages(item):
                    if author_id is None or ts_usec is None:
                        continue
                    msg_count += 1
                    try:
                        ts_int = int(ts_usec)
                    except (TypeError, ValueError):
                        continue
                    msg_rec = {
                        "a": author_name or "(不明)",
                        "t": ts_int // 1_000_000,
                        "m": text,
                        "k": KIND_LABEL.get(kind, "チャット"),
                        "o": offset_sec,
                    }
                    has_rich = SHORTCODE_RE.search(text) or kind == "liveChatPaidStickerRenderer"
                    parts = build_parts(renderer) if has_rich else None
                    if parts:
                        msg_rec["p"] = parts
                    all_messages.append(msg_rec)
                    photo = None
                    ap = renderer.get("authorPhoto")
                    if isinstance(ap, dict):
                        thumbs = ap.get("thumbnails") or []
                        if thumbs:
                            photo = thumbs[-1].get("url")

                    name_entry = author_names.get(author_id)
                    if name_entry is None:
                        author_names[author_id] = {"n": author_name, "ts": ts_int, "h": [], "p": photo}
                    elif ts_int >= name_entry["ts"]:
                        if author_name != name_entry["n"]:
                            old_name = name_entry["n"]
                            if old_name not in name_entry["h"]:
                                name_entry["h"].append(old_name)
                            name_entry["n"] = author_name
                        if photo:
                            name_entry["p"] = photo
                        name_entry["ts"] = ts_int
                    elif author_name != name_entry["n"] and author_name not in name_entry["h"]:
                        name_entry["h"].append(author_name)

                    existing = aggregate.get(author_id)
                    if existing is None or ts_int < existing["ts_usec"]:
                        if existing is None:
                            new_authors += 1
                        aggregate[author_id] = {
                            "author_id": author_id,
                            "author_name": author_name,
                            "ts_usec": ts_int,
                            "text": text,
                            "kind": kind,
                            "video_id": vid,
                            "video_title": title,
                            "offset_sec": offset_sec,
                        }
                        if parts:
                            parts_result[f"{author_id}|{ts_int}"] = parts
    return msg_count, new_authors, all_messages


def trim_log():
    if not os.path.exists(LOG_PATH):
        return
    with open(LOG_PATH, encoding="utf-8") as f:
        lines = f.readlines()
    if len(lines) > LOG_MAX_LINES:
        with open(LOG_PATH, "w", encoding="utf-8") as f:
            f.writelines(lines[-LOG_MAX_LINES:])


def main():
    videos_meta = load_json(VIDEOS_PATH, [])
    known = set(load_json(KNOWN_PATH, []))
    pending = load_json(PENDING_PATH, {})
    member_videos = set(load_json(MEMBER_PATH, []))
    aggregate = load_json(AGG_PATH, {})
    parts_result = load_json(PARTS_PATH, {})
    author_names = load_json(AUTHOR_NAMES_PATH, {})

    log("=== checking channel for new archives ===", LOG_PATH)
    try:
        current = fetch_channel_videos()
    except Exception as e:
        log(f"FAILED to list channel videos: {e!r}", LOG_PATH)
        trim_log()
        return

    title_by_id = {v["id"]: v["title"] for v in current}
    meta_by_id = {v["id"]: v for v in videos_meta}
    for v in current:
        existing_meta = meta_by_id.get(v["id"])
        if existing_meta is None:
            videos_meta.append(v)
            meta_by_id[v["id"]] = v
        else:
            # title/duration can change after a video is already known (e.g. the
            # streamer renames it later) - keep resyncing them on every run.
            existing_meta["title"] = v["title"]
            existing_meta["duration"] = v.get("duration")
    save_json(VIDEOS_PATH, videos_meta)

    for author_id, rec in aggregate.items():
        new_title = title_by_id.get(rec.get("video_id"))
        if new_title and rec.get("video_title") != new_title:
            rec["video_title"] = new_title

    new_ids = [v["id"] for v in current if v["id"] not in known and v["id"] not in pending]
    retry_ids = list(pending.keys())
    to_process = (new_ids + retry_ids)[:MAX_NEW_PER_RUN]

    if not to_process:
        save_json(AGG_PATH, aggregate)
        log("no new or pending videos", LOG_PATH)
        trim_log()
        return

    have_cookies = os.path.exists(COOKIES_SECRET)

    for vid in to_process:
        title = title_by_id.get(vid) or pending.get(vid, {}).get("title", "")
        chat_file, reason = try_download(vid, use_cookies=False)
        used_cookies = False
        if chat_file is None and have_cookies:
            shutil.copyfile(COOKIES_SECRET, COOKIES_WORKING)
            chat_file, reason = try_download(vid, use_cookies=True)
            used_cookies = True

        if chat_file is None:
            log(f"{vid} FAILED (cookies_tried={used_cookies}) -> pending: {reason}", LOG_PATH)
            prev = pending.get(vid, {})
            pending[vid] = {
                "title": title,
                "attempts": prev.get("attempts", 0) + 1,
                "cookies_tried": used_cookies,
                "last_error": reason,
            }
            save_json(PENDING_PATH, pending)
            continue

        msg_count, new_authors, all_messages = process_video(
            vid, title, chat_file, aggregate, parts_result, author_names
        )
        try:
            os.remove(chat_file)
        except OSError:
            pass

        os.makedirs(COMMENTS_DIR, exist_ok=True)
        save_json(os.path.join(COMMENTS_DIR, f"{vid}.json"), all_messages)

        known.add(vid)
        pending.pop(vid, None)
        if used_cookies:
            member_videos.add(vid)
            save_json(MEMBER_PATH, sorted(member_videos))
        save_json(KNOWN_PATH, sorted(known))
        save_json(PENDING_PATH, pending)
        save_json(AGG_PATH, aggregate)
        save_json(PARTS_PATH, parts_result)
        save_json(AUTHOR_NAMES_PATH, author_names)
        log(f"{vid} ok msgs={msg_count} new_authors={new_authors} total_users={len(aggregate)} title={title[:40]}", LOG_PATH)

    log(f"=== done: {len(to_process)} candidates, {len(known)} known, {len(pending)} pending ===", LOG_PATH)
    trim_log()


if __name__ == "__main__":
    main()
