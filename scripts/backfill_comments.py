"""One-time backfill: download every known archive's live chat replay again and save
every message (not just each author's first) into data/comments/<video_id>.json.

Resumable: skips any video that already has a data/comments/<id>.json file, so it's
safe to re-run after an interruption. Does not touch data/aggregate.json or
data/emoji_parts.json - those are already up to date from the normal update pipeline.
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import log, load_json, save_json
from update_data import (
    BASE, DATA, VIDEOS_PATH, KNOWN_PATH, COMMENTS_DIR,
    COOKIES_WORKING, try_download, process_video,
)

LOG_PATH = os.path.join(DATA, "backfill_log.txt")
MASTER_COOKIES = sys.argv[1] if len(sys.argv) > 1 else r"C:\fuwamu\cookies.txt"


def main():
    videos = load_json(VIDEOS_PATH, [])
    known = set(load_json(KNOWN_PATH, []))
    title_by_id = {v["id"]: v.get("title", "") for v in videos}
    todo = [vid for vid in sorted(known) if not os.path.exists(os.path.join(COMMENTS_DIR, f"{vid}.json"))]

    os.makedirs(COMMENTS_DIR, exist_ok=True)
    have_cookies = os.path.exists(MASTER_COOKIES)
    log(f"=== backfill start: {len(todo)} videos to do (of {len(known)} known), cookies={have_cookies} ===", LOG_PATH)

    done = 0
    failed = []
    for vid in todo:
        title = title_by_id.get(vid, "")
        chat_file, reason = try_download(vid, use_cookies=False)
        used_cookies = False
        if chat_file is None and have_cookies:
            shutil.copyfile(MASTER_COOKIES, COOKIES_WORKING)
            chat_file, reason = try_download(vid, use_cookies=True)
            used_cookies = True

        if chat_file is None:
            failed.append({"video_id": vid, "title": title, "cookies_tried": used_cookies, "reason": reason})
            log(f"{vid} FAILED (cookies_tried={used_cookies}): {reason[:200] if reason else ''}", LOG_PATH)
            continue

        _, _, all_messages = process_video(vid, title, chat_file, {}, {}, {})
        try:
            os.remove(chat_file)
        except OSError:
            pass
        save_json(os.path.join(COMMENTS_DIR, f"{vid}.json"), all_messages)
        done += 1
        log(f"{vid} ok msgs={len(all_messages)} ({done}/{len(todo)}) title={title[:40]}", LOG_PATH)

    save_json(os.path.join(DATA, "backfill_failed.json"), failed)
    log(f"=== backfill done: {done}/{len(todo)} succeeded, {len(failed)} failed ===", LOG_PATH)


if __name__ == "__main__":
    main()
