"""Rebuild data/site_data.json (flat per-user + per-stream grouping) and docs/index.html
from data/aggregate.json + data/emoji_parts.json.

Unlike the Claude-artifact build, GitHub Pages has no CSP restriction on image sources,
so emoji/sticker images are linked directly to their original YouTube CDN URL instead of
being inlined as base64 data URIs -- that one change removes the vast majority of the
file's weight (the same handful of emoji images were being duplicated, fully base64-encoded,
into every single occurrence)."""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load_json, KIND_LABEL

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
AGG_PATH = os.path.join(DATA, "aggregate.json")
PARTS_PATH = os.path.join(DATA, "emoji_parts.json")
KNOWN_PATH = os.path.join(DATA, "known_videos.json")
VIDEOS_PATH = os.path.join(DATA, "videos.json")
MEMBER_PATH = os.path.join(DATA, "member_videos.json")
AUTHOR_NAMES_PATH = os.path.join(DATA, "author_names.json")
TEMPLATE_PATH = os.path.join(BASE, "template.html")
OUT_PATH = os.path.join(BASE, "docs", "index.html")
JST = datetime.timezone(datetime.timedelta(hours=9))


def resolve_url(url):
    return url if url.startswith("http") else "https:" + url


def main():
    aggregate = load_json(AGG_PATH, {})
    parts_result = load_json(PARTS_PATH, {})
    known = load_json(KNOWN_PATH, [])
    videos_meta = load_json(VIDEOS_PATH, [])
    member_videos = set(load_json(MEMBER_PATH, []))
    author_names = load_json(AUTHOR_NAMES_PATH, {})

    rows = sorted(aggregate.values(), key=lambda r: r["ts_usec"])
    users = []
    for i, r in enumerate(rows, 1):
        offset = r.get("offset_sec")
        link = f"https://youtu.be/{r['video_id']}?t={offset if offset else 0}s"
        dt = datetime.datetime.fromtimestamp(int(r["ts_usec"]) / 1_000_000, tz=JST)
        name_info = author_names.get(r["author_id"], {})
        entry = {
            "r": i,
            "n": name_info.get("n") or r.get("author_name") or "(不明)",
            "d": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "m": r.get("text") or "",
            "t": r.get("video_title") or "",
            "l": link,
            "k": KIND_LABEL.get(r.get("kind"), "チャット"),
        }
        if name_info.get("p"):
            entry["ic"] = resolve_url(name_info["p"])
        if r["video_id"] in member_videos:
            entry["mem"] = True
        key = f"{r['author_id']}|{r['ts_usec']}"
        if key in parts_result:
            parts = []
            for p in parts_result[key]:
                if p["type"] == "text":
                    parts.append(p)
                else:
                    parts.append({"type": p["type"], "url": resolve_url(p["url"]), "alt": p.get("alt", "")})
            entry["p"] = parts
        users.append(entry)

    streams_map = {}
    for u in users:
        vid = u["l"].split("youtu.be/", 1)[1].split("?", 1)[0]
        s = streams_map.setdefault(vid, {"vid": vid, "t": u["t"], "d": u["d"], "idx": []})
        if u["d"] < s["d"]:
            s["d"] = u["d"]
        s["idx"].append(u["r"])

    streams = sorted(streams_map.values(), key=lambda s: s["d"])
    for s in streams:
        s["idx"].sort(key=lambda r: users[r - 1]["d"])
        s["n"] = len(s["idx"])

    meta = {"analyzed": len(known), "total": len(videos_meta)}
    site_data = {"users": users, "streams": streams, "meta": meta}

    with open(TEMPLATE_PATH, encoding="utf-8") as f:
        html = f.read()
    data_json = json.dumps(site_data, ensure_ascii=False)
    data_safe = data_json.replace("</script", "<\\/script")
    inject = '<script type="application/json" id="siteData">' + data_safe + "</script>\n"
    marker = "<script>\n(function(){"
    assert marker in html, "marker not found in template.html"
    html2 = html.replace(marker, inject + marker, 1)

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        f.write(html2)
    print(f"built {OUT_PATH}: {len(users)} users, {len(streams)} streams")


if __name__ == "__main__":
    main()
