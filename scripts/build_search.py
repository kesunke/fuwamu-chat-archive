"""Build docs/search/index.html + docs/search/data.json: a full-comment search page,
separate from the first-comment ledger (docs/index.html).

Reads every message from the Turso DB's `messages` table (paginated by id, since
there are 300k+ rows) and concatenates them into one compact JSON file that the
search page's JS loads client-side.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE_PATH = os.path.join(BASE, "search_template.html")
OUT_DIR = os.path.join(BASE, "docs", "search")
OUT_HTML = os.path.join(OUT_DIR, "index.html")
OUT_DATA = os.path.join(OUT_DIR, "data.json")
PAGE_SIZE = 5000


def main():
    video_rows = db.execute(
        "SELECT video_id, title, is_member FROM videos"
        " WHERE status='known' AND EXISTS (SELECT 1 FROM messages m WHERE m.video_id = videos.video_id)"
        " ORDER BY video_id"
    )

    video_list = []
    video_index = {}
    for r in video_rows:
        vid = r["video_id"]
        idx = len(video_list)
        video_index[vid] = idx
        entry = {"id": vid, "t": r.get("title") or vid}
        if r.get("is_member"):
            entry["mem"] = True
        video_list.append(entry)

    messages = []
    last_id = 0
    while True:
        rows = db.execute(
            "SELECT id, video_id, author_name, ts, offset_sec, kind, text, parts_json"
            " FROM messages WHERE id > ? ORDER BY id LIMIT ?",
            (last_id, PAGE_SIZE),
        )
        if not rows:
            break
        for m in rows:
            idx = video_index.get(m["video_id"])
            if idx is None:
                continue
            rec = {"v": idx, "a": m["author_name"], "d": m["ts"], "m": m["text"], "o": m["offset_sec"]}
            if m.get("kind") and m["kind"] != "チャット":
                rec["k"] = m["kind"]
            if m.get("parts_json"):
                rec["p"] = json.loads(m["parts_json"])
            messages.append(rec)
        last_id = rows[-1]["id"]
        print(f"  fetched {len(messages)} messages so far...", flush=True)

    messages.sort(key=lambda r: r["d"])
    search_data = {"videos": video_list, "messages": messages}

    os.makedirs(OUT_DIR, exist_ok=True)
    with open(OUT_DATA, "w", encoding="utf-8") as f:
        json.dump(search_data, f, ensure_ascii=False, separators=(",", ":"))

    with open(TEMPLATE_PATH, encoding="utf-8") as f:
        html = f.read()
    with open(OUT_HTML, "w", encoding="utf-8") as f:
        f.write(html)

    size_mb = os.path.getsize(OUT_DATA) / 1_000_000
    print(f"built {OUT_DATA}: {len(video_list)} videos, {len(messages)} messages, {size_mb:.2f} MB")
    print(f"built {OUT_HTML}")


if __name__ == "__main__":
    main()
