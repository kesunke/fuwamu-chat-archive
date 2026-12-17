"""One-time backfill: download every known archive's live chat replay again, this time
just to populate data/author_names.json with each commenter's current avatar photo (and
catch any name history the comments-only backfill couldn't see, since author id wasn't
stored per message back then).

Unlike backfill_comments.py, this does not skip videos that already have a
data/comments/<id>.json file - every known video needs to be re-scanned so every author_id
gets a photo. It discards the re-derived message list rather than overwriting
data/comments/<id>.json: a re-fetched replay can come back missing a message whose author
account was deleted/suspended since the original backfill (YouTube drops the author binding
for such messages), so re-saving would silently lose data that was already captured
correctly. Does not touch data/aggregate.json or data/emoji_parts.json either.

Resumable: tracks done video ids in data/avatar_backfill_done.json and skips them on re-run.
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import log, load_json, save_json
from update_data import (
    BASE, DATA, VIDEOS_PATH, KNOWN_PATH, AUTHOR_NAMES_PATH,
    COOKIES_WORKING, try_download, process_video,
)

LOG_PATH = os.path.join(DATA, "avatar_backfill_log.txt")
DONE_PATH = os.path.join(DATA, "avatar_backfill_done.json")
MASTER_COOKIES = sys.argv[1] if len(sys.argv) > 1 else r"C:\fuwamu\cookies.txt"


def main():
    videos = load_json(VIDEOS_PATH, [])
    known = sorted(set(load_json(KNOWN_PATH, [])))
    title_by_id = {v["id"]: v.get("title", "") for v in videos}
    done_ids = set(load_json(DONE_PATH, []))
    author_names = load_json(AUTHOR_NAMES_PATH, {})
    todo = [vid for vid in known if vid not in done_ids]

    have_cookies = os.path.exists(MASTER_COOKIES)
    log(f"=== avatar backfill start: {len(todo)} videos to do (of {len(known)} known), cookies={have_cookies} ===", LOG_PATH)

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

        _, _, all_messages = process_video(vid, title, chat_file, {}, {}, author_names)
        try:
            os.remove(chat_file)
        except OSError:
            pass
        done_ids.add(vid)
        done += 1
        save_json(AUTHOR_NAMES_PATH, author_names)
        save_json(DONE_PATH, sorted(done_ids))
        log(f"{vid} ok msgs={len(all_messages)} ({done}/{len(todo)}) title={title[:40]}", LOG_PATH)

    save_json(os.path.join(DATA, "avatar_backfill_failed.json"), failed)
    log(f"=== avatar backfill done: {done}/{len(todo)} succeeded, {len(failed)} failed ===", LOG_PATH)


if __name__ == "__main__":
    main()
