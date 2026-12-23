"""Build docs/search/index.html + docs/search/data.json: a full-comment search page,
separate from the first-comment ledger (docs/index.html).

data/comments/<video_id>.json holds every message of that archive (written by
update_data.py as new archives are found, and backfilled once for existing ones by
backfill_comments.py). This script just concatenates all of them into one compact
JSON file that the search page's JS loads client-side.
"""
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load_json

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
COMMENTS_DIR = os.path.join(DATA, "comments")
VIDEOS_PATH = os.path.join(DATA, "videos.json")
MEMBER_PATH = os.path.join(DATA, "member_videos.json")
TEMPLATE_PATH = os.path.join(BASE, "search_template.html")
OUT_DIR = os.path.join(BASE, "docs", "search")
OUT_HTML = os.path.join(OUT_DIR, "index.html")
OUT_DATA = os.path.join(OUT_DIR, "data.json")


def main():
    videos_meta = load_json(VIDEOS_PATH, [])
    title_by_id = {v["id"]: v.get("title", "") for v in videos_meta}
    member_videos = set(load_json(MEMBER_PATH, []))

    video_list = []
    video_index = {}
    messages = []

    comment_files = sorted(glob.glob(os.path.join(COMMENTS_DIR, "*.json")))
    for path in comment_files:
        vid = os.path.splitext(os.path.basename(path))[0]
        msgs = load_json(path, [])
        if not msgs:
            continue
        idx = len(video_list)
        video_index[vid] = idx
        entry = {"id": vid, "t": title_by_id.get(vid, vid)}
        if vid in member_videos:
            entry["mem"] = True
        video_list.append(entry)
        for m in msgs:
            rec = {"v": idx, "a": m["a"], "d": m["t"], "m": m["m"], "o": m["o"]}
            if m.get("k") and m["k"] != "チャット":
                rec["k"] = m["k"]
            if m.get("p"):
                rec["p"] = m["p"]
            messages.append(rec)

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
