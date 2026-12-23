"""One-time migration: load every existing data/*.json file into Turso.

Run once, after TURSO_DATABASE_URL / TURSO_AUTH_TOKEN are set in the environment.
Safe to re-run for videos/authors (uses INSERT OR REPLACE), but aborts before
touching `messages` if that table is already non-empty, since messages have no
natural unique key to replace on - re-running would duplicate every row.

data/comments/<video_id>.json never stored author_id (only the display name
captured at post time), so author_id can only be recovered for each author's
very first message, by matching it back to its data/aggregate.json record
(which does have author_id). All other historical messages get author_id=NULL;
this is a real gap in the pre-migration data, not something this script can fix.
Every message written by the *new* update_data.py going forward will carry a
proper author_id from the moment it's captured.
"""
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load_json, KIND_LABEL
import db

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
VIDEOS_PATH = os.path.join(DATA, "videos.json")
KNOWN_PATH = os.path.join(DATA, "known_videos.json")
PENDING_PATH = os.path.join(DATA, "pending_member.json")
MEMBER_PATH = os.path.join(DATA, "member_videos.json")
AGG_PATH = os.path.join(DATA, "aggregate.json")
AUTHOR_NAMES_PATH = os.path.join(DATA, "author_names.json")
PARTS_PATH = os.path.join(DATA, "emoji_parts.json")
COMMENTS_DIR = os.path.join(DATA, "comments")

BATCH_SIZE = 500

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS videos (
        video_id    TEXT PRIMARY KEY,
        title       TEXT NOT NULL,
        duration    INTEGER,
        is_member   INTEGER NOT NULL DEFAULT 0,
        is_listed   INTEGER NOT NULL DEFAULT 1,
        status      TEXT NOT NULL DEFAULT 'pending',
        attempts    INTEGER NOT NULL DEFAULT 0,
        last_error  TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS authors (
        author_id      TEXT PRIMARY KEY,
        current_name   TEXT,
        current_photo  TEXT,
        updated_ts     INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS author_name_history (
        author_id  TEXT NOT NULL REFERENCES authors(author_id),
        old_name   TEXT NOT NULL,
        PRIMARY KEY (author_id, old_name)
    )""",
    """CREATE TABLE IF NOT EXISTS messages (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        video_id    TEXT NOT NULL REFERENCES videos(video_id),
        author_id   TEXT REFERENCES authors(author_id),
        author_name TEXT NOT NULL,
        ts          INTEGER NOT NULL,
        offset_sec  INTEGER,
        kind        TEXT NOT NULL DEFAULT 'チャット',
        text        TEXT NOT NULL DEFAULT '',
        parts_json  TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_messages_author_ts ON messages(author_id, ts)",
    "CREATE INDEX IF NOT EXISTS idx_messages_video ON messages(video_id)",
]


def create_schema():
    for stmt in SCHEMA:
        db.execute(stmt)


def run_batched(stmts, label):
    for i in range(0, len(stmts), BATCH_SIZE):
        db.batch(stmts[i:i + BATCH_SIZE])
        print(f"  {label}: {min(i + BATCH_SIZE, len(stmts))}/{len(stmts)}", flush=True)


def migrate_videos():
    videos_meta = load_json(VIDEOS_PATH, [])
    known = set(load_json(KNOWN_PATH, []))
    pending = load_json(PENDING_PATH, {})
    member_videos = set(load_json(MEMBER_PATH, []))

    stmts = []
    for v in videos_meta:
        vid = v["id"]
        if vid in known:
            status, attempts, last_error = "known", 0, None
        else:
            p = pending.get(vid, {})
            status = "pending"
            attempts = p.get("attempts", 0)
            last_error = p.get("last_error")
        stmts.append((
            "INSERT OR REPLACE INTO videos"
            "(video_id,title,duration,is_member,status,attempts,last_error)"
            " VALUES (?,?,?,?,?,?,?)",
            (vid, v["title"], v.get("duration"), int(vid in member_videos), status, attempts, last_error),
        ))
    run_batched(stmts, "videos")
    return len(stmts)


def migrate_authors():
    author_names = load_json(AUTHOR_NAMES_PATH, {})
    author_stmts = []
    history_stmts = []
    for author_id, info in author_names.items():
        # Keep current_name as-is (can be None): the site's "display name" fallback
        # chain (current name -> name captured on the first message -> "(不明)")
        # only works if a truly-unknown current name stays NULL here, not the
        # literal string "(不明)" (which would short-circuit that chain).
        author_stmts.append((
            "INSERT OR REPLACE INTO authors(author_id,current_name,current_photo,updated_ts)"
            " VALUES (?,?,?,?)",
            (author_id, info.get("n"), info.get("p"), info.get("ts")),
        ))
        for old_name in info.get("h") or []:
            if old_name:
                history_stmts.append((
                    "INSERT OR REPLACE INTO author_name_history(author_id,old_name) VALUES (?,?)",
                    (author_id, old_name),
                ))
    run_batched(author_stmts, "authors")
    run_batched(history_stmts, "author_name_history")
    return len(author_stmts), len(history_stmts)


def migrate_messages():
    existing = db.execute("SELECT COUNT(*) AS c FROM messages")[0]["c"]
    if existing:
        raise SystemExit(
            f"messages table already has {existing} rows - refusing to re-run "
            "(it has no unique key to upsert on, re-running would duplicate every row)."
        )

    aggregate = load_json(AGG_PATH, {})
    parts_result = load_json(PARTS_PATH, {})

    # The only place author_id survives is data/aggregate.json (one record per
    # author: their first-ever message). Build a lookup so that exact message
    # can be matched back up while scanning the per-video comment files below
    # (which never stored author_id), recovering author_id for first messages
    # and avoiding inserting that same message twice.
    first_key_to_author = {}
    for author_id, rec in aggregate.items():
        name = rec.get("author_name") or "(不明)"
        ts_sec = int(rec["ts_usec"]) // 1_000_000
        key = (rec["video_id"], name, ts_sec, rec.get("text") or "", rec.get("offset_sec"))
        first_key_to_author[key] = author_id
    matched_authors = set()

    comment_files = sorted(glob.glob(os.path.join(COMMENTS_DIR, "*.json")))
    total = 0
    for path in comment_files:
        vid = os.path.splitext(os.path.basename(path))[0]
        msgs = load_json(path, [])
        if not msgs:
            continue
        stmts = []
        for m in msgs:
            name = m["a"] or "(不明)"
            key = (vid, name, m["t"], m["m"], m["o"])
            author_id = first_key_to_author.get(key)
            if author_id:
                matched_authors.add(author_id)

            parts = m.get("p")
            if not parts and author_id:
                # Some pre-this-project-era archives never got per-message "p"
                # backfilled (see scripts/backfill_comment_parts.py); the
                # aggregate-level emoji_parts.json still has it for first messages.
                rec = aggregate.get(author_id)
                if rec:
                    parts = parts_result.get(f"{author_id}|{rec['ts_usec']}")
            parts_json = json.dumps(parts, ensure_ascii=False) if parts else None

            stmts.append((
                "INSERT INTO messages"
                "(video_id,author_id,author_name,ts,offset_sec,kind,text,parts_json)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (vid, author_id, name, m["t"], m["o"], m.get("k") or "チャット", m["m"], parts_json),
            ))
        for i in range(0, len(stmts), BATCH_SIZE):
            db.batch(stmts[i:i + BATCH_SIZE])
        total += len(stmts)
        print(f"  {vid}: {len(stmts)} messages ({total} total so far)", flush=True)

    # data/comments/*.json has a known gap: a video can be missing its comments
    # file entirely, or a re-fetched replay can drop/alter a message (e.g. if the
    # other party in a "gift membership" message later changed their display
    # name). data/aggregate.json was built incrementally from each video's very
    # first successful download and never suffers this, so it's the authoritative
    # fallback for any author whose first message didn't turn up above.
    fallback_stmts = []
    for author_id, rec in aggregate.items():
        if author_id in matched_authors:
            continue
        name = rec.get("author_name") or "(不明)"
        ts_sec = int(rec["ts_usec"]) // 1_000_000
        parts = parts_result.get(f"{author_id}|{rec['ts_usec']}")
        parts_json = json.dumps(parts, ensure_ascii=False) if parts else None
        fallback_stmts.append((
            "INSERT INTO messages"
            "(video_id,author_id,author_name,ts,offset_sec,kind,text,parts_json)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (rec["video_id"], author_id, name, ts_sec, rec.get("offset_sec"),
             KIND_LABEL.get(rec.get("kind"), "チャット"), rec.get("text") or "", parts_json),
        ))
    if fallback_stmts:
        print(f"  {len(fallback_stmts)} authors' first message recovered from aggregate.json only "
              "(missing/altered in data/comments/*.json)", flush=True)
        for i in range(0, len(fallback_stmts), BATCH_SIZE):
            db.batch(fallback_stmts[i:i + BATCH_SIZE])
    total += len(fallback_stmts)
    return total


def main():
    print("creating schema...")
    create_schema()

    print("migrating videos...")
    n_videos = migrate_videos()
    print(f"-> {n_videos} videos")

    print("migrating authors...")
    n_authors, n_history = migrate_authors()
    print(f"-> {n_authors} authors, {n_history} name-history rows")

    print("migrating messages (this is the slow part)...")
    n_messages = migrate_messages()
    print(f"-> {n_messages} messages")

    v_count = db.execute("SELECT COUNT(*) AS c FROM videos")[0]["c"]
    a_count = db.execute("SELECT COUNT(*) AS c FROM authors")[0]["c"]
    m_count = db.execute("SELECT COUNT(*) AS c FROM messages")[0]["c"]
    linked = db.execute("SELECT COUNT(*) AS c FROM messages WHERE author_id IS NOT NULL")[0]["c"]
    print(f"DB counts -> videos={v_count} authors={a_count} messages={m_count} (author_id linked: {linked})")


if __name__ == "__main__":
    main()
