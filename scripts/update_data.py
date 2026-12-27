"""Incremental update: find archives not yet processed, download their live chat
replay, and insert new messages (and new/renamed authors) into the Turso DB.

Only touches videos whose DB status is not already 'known' (and retries any
video parked as 'pending' because member-only auth failed).
Never re-scans the whole channel history.
"""
import hashlib
import json
import locale
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import log, extract_messages, build_parts, SHORTCODE_RE, KIND_LABEL
import db

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
LOG_PATH = os.path.join(DATA, "update_log.txt")
LOG_MAX_LINES = 500
CHAT_TMP_DIR = os.path.join(BASE, "t")
COOKIES_SECRET = os.path.join(BASE, "cookies_secret.txt")
COOKIES_WORKING = os.path.join(BASE, "cookies_working.txt")
CHANNEL_URL = "https://www.youtube.com/@yoiyume_fuwamu/streams"
MAX_NEW_PER_RUN = 15  # safety cap so a single run can't balloon

os.makedirs(CHAT_TMP_DIR, exist_ok=True)
os.makedirs(DATA, exist_ok=True)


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


def process_video(chat_file, author_names, touched_authors):
    """Parse one archive's live chat replay. Mutates `author_names` (dict keyed
    by author_id -> {"n","ts","h","p"}) in place and records every author_id
    touched into `touched_authors`. Returns (msg_count, new_authors, messages)."""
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

                    has_rich = SHORTCODE_RE.search(text) or kind == "liveChatPaidStickerRenderer"
                    parts = build_parts(renderer) if has_rich else None
                    all_messages.append({
                        "author_id": author_id,
                        "a": author_name or "(不明)",
                        "t": ts_int // 1_000_000,
                        "m": text,
                        "k": KIND_LABEL.get(kind, "チャット"),
                        "o": offset_sec,
                        "p": parts,
                    })

                    photo = None
                    ap = renderer.get("authorPhoto")
                    if isinstance(ap, dict):
                        thumbs = ap.get("thumbnails") or []
                        if thumbs:
                            photo = thumbs[-1].get("url")

                    touched_authors.add(author_id)
                    name_entry = author_names.get(author_id)
                    if name_entry is None:
                        author_names[author_id] = {"n": author_name, "ts": ts_int, "h": [], "p": photo}
                        new_authors += 1
                    elif ts_int >= name_entry["ts"]:
                        if author_name != name_entry["n"]:
                            old_name = name_entry["n"]
                            if old_name and old_name not in name_entry["h"]:
                                name_entry["h"].append(old_name)
                            name_entry["n"] = author_name
                        if photo:
                            name_entry["p"] = photo
                        name_entry["ts"] = ts_int
                    elif author_name != name_entry["n"] and author_name not in name_entry["h"]:
                        name_entry["h"].append(author_name)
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
    log("=== checking channel for new archives ===", LOG_PATH)
    try:
        current = fetch_channel_videos()
    except Exception as e:
        log(f"FAILED to list channel videos: {e!r}", LOG_PATH)
        trim_log()
        return

    existing_videos = {
        r["video_id"]: r
        for r in db.execute("SELECT video_id, title, duration, status, attempts FROM videos")
    }
    title_by_id = {v["id"]: v["title"] for v in current}

    video_upserts = []
    new_ids = []
    for v in current:
        vid = v["id"]
        existing = existing_videos.get(vid)
        if existing is None:
            video_upserts.append((
                "INSERT INTO videos(video_id,title,duration,status) VALUES (?,?,?,'pending')",
                (vid, v["title"], v.get("duration")),
            ))
            new_ids.append(vid)
        elif existing["title"] != v["title"] or existing["duration"] != v.get("duration"):
            # title/duration can change after a video is already known (e.g. the
            # streamer renames it later) - keep resyncing them on every run.
            video_upserts.append((
                "UPDATE videos SET title=?, duration=? WHERE video_id=?",
                (v["title"], v.get("duration"), vid),
            ))
    if video_upserts:
        db.batch(video_upserts)

    pending_ids = [vid for vid, r in existing_videos.items() if r["status"] == "pending"]
    to_process = (new_ids + pending_ids)[:MAX_NEW_PER_RUN]

    if not to_process:
        log("no new or pending videos", LOG_PATH)
        trim_log()
        return

    # Cookies are kept fresh in the DB (`settings.yt_cookies`) instead of being
    # re-supplied by hand every time they go stale: yt-dlp rewrites the cookie
    # jar in place as YouTube rotates session cookies, and we persist that back
    # to the DB after each run so a session keeps renewing itself as long as it's
    # used regularly. The YT_COOKIES repo secret (-> cookies_secret.txt) still
    # exists as the initial seed and as a manual recovery path if the DB-held
    # session ever gets fully invalidated (sign-out, password change, etc.): we
    # detect "the user just updated the secret" by hashing it, so a fresh secret
    # always overrides a stale DB-held cookie, but an unchanged secret doesn't
    # keep clobbering rotation progress that's moved on since it was seeded.
    db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    settings = {
        r["key"]: r["value"]
        for r in db.execute(
            "SELECT key, value FROM settings WHERE key IN ('yt_cookies', 'yt_cookies_seed_hash')"
        )
    }
    db_cookies = settings.get("yt_cookies")
    seed_hash = settings.get("yt_cookies_seed_hash")

    secret_cookies = None
    if os.path.exists(COOKIES_SECRET):
        with open(COOKIES_SECRET, encoding="utf-8") as f:
            secret_cookies = f.read()
    secret_hash = hashlib.sha256(secret_cookies.encode("utf-8")).hexdigest() if secret_cookies else None
    reseeded = secret_cookies is not None and secret_hash != seed_hash

    cookies_text = secret_cookies if reseeded else (db_cookies or secret_cookies)
    have_cookies = cookies_text is not None
    if have_cookies:
        with open(COOKIES_WORKING, "w", encoding="utf-8") as f:
            f.write(cookies_text)
        if reseeded:
            log("yt_cookies: new YT_COOKIES secret detected, using it", LOG_PATH)

    author_rows = db.execute("SELECT author_id, current_name, current_photo, updated_ts FROM authors")
    author_names = {
        r["author_id"]: {"n": r["current_name"], "ts": r["updated_ts"], "p": r["current_photo"], "h": []}
        for r in author_rows
    }
    for r in db.execute("SELECT author_id, old_name FROM author_name_history"):
        entry = author_names.setdefault(r["author_id"], {"n": None, "ts": 0, "p": None, "h": []})
        entry["h"].append(r["old_name"])

    for vid in to_process:
        title = title_by_id.get(vid) or (existing_videos.get(vid) or {}).get("title") or ""
        attempts_before = (existing_videos.get(vid) or {}).get("attempts") or 0

        chat_file, reason = try_download(vid, use_cookies=False)
        used_cookies = False
        # Whether cookies were *needed* to get past YouTube's bot-check isn't
        # the same as the video actually being members-only: YouTube has
        # started demanding cookies for ordinary public videos too. The
        # reliable signal is the specific "members-only" error the no-cookies
        # attempt gets back for a genuinely gated video.
        is_member_video = reason is not None and (
            "members-only" in reason or "channel's members" in reason
        )
        if chat_file is None and have_cookies:
            chat_file, reason = try_download(vid, use_cookies=True)
            used_cookies = True

        if chat_file is None:
            log(f"{vid} FAILED (cookies_tried={used_cookies}) -> pending: {reason}", LOG_PATH)
            db.execute(
                "UPDATE videos SET status='pending', attempts=?, last_error=? WHERE video_id=?",
                (attempts_before + 1, reason, vid),
            )
            continue

        touched_authors = set()
        msg_count, new_authors, all_messages = process_video(chat_file, author_names, touched_authors)
        try:
            os.remove(chat_file)
        except OSError:
            pass

        # Authors must be upserted before any message referencing them: stmts
        # are flushed to the DB in chunks of 500 (each its own transaction),
        # and messages.author_id has an immediately-enforced FK against
        # authors.author_id, so a first-time commenter's message landing in
        # an earlier chunk than their own author row would violate it.
        stmts = []
        for author_id in touched_authors:
            info = author_names[author_id]
            # current_name is kept as-is (can be None): the site's display-name
            # fallback (current name -> name on the first message -> "(不明)")
            # only works if an unknown current name stays NULL, not "(不明)"
            # (a truthy string would short-circuit that fallback chain).
            stmts.append((
                "INSERT OR REPLACE INTO authors(author_id,current_name,current_photo,updated_ts)"
                " VALUES (?,?,?,?)",
                (author_id, info["n"], info["p"], info["ts"]),
            ))
            for old_name in info["h"]:
                stmts.append((
                    "INSERT OR REPLACE INTO author_name_history(author_id,old_name) VALUES (?,?)",
                    (author_id, old_name),
                ))
        for m in all_messages:
            parts_json = json.dumps(m["p"], ensure_ascii=False) if m.get("p") else None
            stmts.append((
                "INSERT INTO messages"
                "(video_id,author_id,author_name,ts,offset_sec,kind,text,parts_json)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (vid, m["author_id"], m["a"], m["t"], m["o"], m["k"], m["m"], parts_json),
            ))
        video_set_clause = "status='known', attempts=0, last_error=NULL"
        if is_member_video:
            video_set_clause += ", is_member=1"
        stmts.append((f"UPDATE videos SET {video_set_clause} WHERE video_id=?", (vid,)))

        for i in range(0, len(stmts), 500):
            db.batch(stmts[i:i + 500])

        log(f"{vid} ok msgs={msg_count} new_authors={new_authors} title={title[:40]}", LOG_PATH)

    if have_cookies and os.path.exists(COOKIES_WORKING):
        with open(COOKIES_WORKING, encoding="utf-8") as f:
            updated_cookies = f.read()
        setting_updates = []
        if updated_cookies != cookies_text:
            setting_updates.append(("yt_cookies", updated_cookies))
        if reseeded:
            setting_updates.append(("yt_cookies_seed_hash", secret_hash))
        for key, value in setting_updates:
            db.execute(
                "INSERT INTO settings(key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
        if any(key == "yt_cookies" for key, _ in setting_updates):
            log("yt_cookies: rotated cookie saved to DB", LOG_PATH)

    log(f"=== done: {len(to_process)} candidates ===", LOG_PATH)
    trim_log()


if __name__ == "__main__":
    main()
