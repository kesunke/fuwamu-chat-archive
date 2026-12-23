"""One-time backfill: re-download every known archive's live chat replay again to add
rich "p" (emoji/sticker image parts) data to the existing data/comments/<id>.json
records, so the full-comment search page can render them like the main ledger does.

data/comments/<id>.json was built by extract_messages(), which only keeps a plain-text
shortcode fallback (no image URLs) in "m". This re-processes each archive with
build_parts() to recover emoji/sticker image URLs, then merges a "p" field onto the
matching existing message record by (author name, timestamp, text). It never replaces
or drops an existing record: a re-fetched replay can come back missing a message whose
author account was deleted/suspended since the original capture (see backfill_avatars.py
for the same issue), so only adding a field onto records that are already there is safe.

Resumable: tracks done video ids in data/backfill_parts_done.json and skips them on
re-run. update_data.py now attaches "p" itself for newly-discovered archives, so this
script only needs to run once for the backlog that predates that change.
"""
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import log, load_json, save_json, extract_messages, build_parts, SHORTCODE_RE, KIND_LABEL
from update_data import DATA, KNOWN_PATH, COOKIES_WORKING, try_download

LOG_PATH = os.path.join(DATA, "backfill_parts_log.txt")
DONE_PATH = os.path.join(DATA, "backfill_parts_done.json")
COMMENTS_DIR = os.path.join(DATA, "comments")
MASTER_COOKIES = sys.argv[1] if len(sys.argv) > 1 else r"C:\fuwamu\cookies.txt"


def extract_fresh_messages(chat_file):
    """Re-extract messages with rich parts attached (mirrors update_data.process_video's
    shaping, but keeps the renderer-derived parts instead of discarding them)."""
    out = []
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
                    try:
                        ts_int = int(ts_usec)
                    except (TypeError, ValueError):
                        continue
                    rec = {
                        "a": author_name or "(不明)",
                        "t": ts_int // 1_000_000,
                        "m": text,
                        "k": KIND_LABEL.get(kind, "チャット"),
                        "o": offset_sec,
                    }
                    if SHORTCODE_RE.search(text) or kind == "liveChatPaidStickerRenderer":
                        parts = build_parts(renderer)
                        if parts:
                            rec["p"] = parts
                    out.append(rec)
    return out


def merge_parts(existing, fresh):
    """Attach "p" from fresh messages onto matching existing records, keyed by
    (author, timestamp, text). Never removes or reorders anything in existing."""
    index = {}
    for i, m in enumerate(existing):
        if m.get("p"):
            continue
        key = (m["a"], m["t"], m["m"])
        index.setdefault(key, []).append(i)

    added = 0
    for m in fresh:
        if not m.get("p"):
            continue
        key = (m["a"], m["t"], m["m"])
        bucket = index.get(key)
        if not bucket:
            continue
        i = bucket.pop(0)
        existing[i]["p"] = m["p"]
        added += 1
    return added


def main():
    known = sorted(set(load_json(KNOWN_PATH, [])))
    done_ids = set(load_json(DONE_PATH, []))
    todo = [vid for vid in known if vid not in done_ids]

    have_cookies = os.path.exists(MASTER_COOKIES)
    log(f"=== parts backfill start: {len(todo)} videos to do (of {len(known)} known), cookies={have_cookies} ===", LOG_PATH)

    done = 0
    total_added = 0
    failed = []
    for vid in todo:
        comments_path = os.path.join(COMMENTS_DIR, f"{vid}.json")
        existing = load_json(comments_path, None)
        if existing is None:
            done_ids.add(vid)
            continue

        chat_file, reason = try_download(vid, use_cookies=False)
        used_cookies = False
        if chat_file is None and have_cookies:
            shutil.copyfile(MASTER_COOKIES, COOKIES_WORKING)
            chat_file, reason = try_download(vid, use_cookies=True)
            used_cookies = True

        if chat_file is None:
            failed.append({"video_id": vid, "cookies_tried": used_cookies, "reason": reason})
            log(f"{vid} FAILED (cookies_tried={used_cookies}): {reason[:200] if reason else ''}", LOG_PATH)
            continue

        fresh = extract_fresh_messages(chat_file)
        try:
            os.remove(chat_file)
        except OSError:
            pass

        added = merge_parts(existing, fresh)
        if added:
            save_json(comments_path, existing)
        total_added += added
        done_ids.add(vid)
        done += 1
        save_json(DONE_PATH, sorted(done_ids))
        log(f"{vid} ok added={added} ({done}/{len(todo)})", LOG_PATH)

    save_json(os.path.join(DATA, "backfill_parts_failed.json"), failed)
    log(f"=== parts backfill done: {done}/{len(todo)} succeeded, {total_added} parts added, {len(failed)} failed ===", LOG_PATH)


if __name__ == "__main__":
    main()
