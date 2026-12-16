"""Rebuild data/site_data.json (flat per-user + per-stream grouping) and docs/index.html
from data/aggregate.json + data/emoji_parts.json, downloading/caching any emoji or sticker
images that are not yet in data/image_cache.json."""
import base64
import datetime
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import load_json, save_json, KIND_LABEL

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
AGG_PATH = os.path.join(DATA, "aggregate.json")
PARTS_PATH = os.path.join(DATA, "emoji_parts.json")
IMAGE_CACHE_PATH = os.path.join(DATA, "image_cache.json")
TEMPLATE_PATH = os.path.join(BASE, "template.html")
OUT_PATH = os.path.join(BASE, "docs", "index.html")
JST = datetime.timezone(datetime.timedelta(hours=9))


def ensure_image_cache(parts_result, image_cache):
    changed = False
    for parts in parts_result.values():
        for p in parts:
            url = p.get("url")
            if not url or url in image_cache:
                continue
            fetch_url = url if url.startswith("http") else "https:" + url
            try:
                with urllib.request.urlopen(fetch_url, timeout=15) as resp:
                    content_type = resp.headers.get("Content-Type", "image/png")
                    body = resp.read()
                b64 = base64.b64encode(body).decode("ascii")
                image_cache[url] = f"data:{content_type};base64,{b64}"
                changed = True
            except Exception as e:
                print(f"image fetch failed: {url} {e!r}")
    if changed:
        save_json(IMAGE_CACHE_PATH, image_cache)
    return image_cache


def main():
    aggregate = load_json(AGG_PATH, {})
    parts_result = load_json(PARTS_PATH, {})
    image_cache = load_json(IMAGE_CACHE_PATH, {})
    image_cache = ensure_image_cache(parts_result, image_cache)

    rows = sorted(aggregate.values(), key=lambda r: r["ts_usec"])
    users = []
    for i, r in enumerate(rows, 1):
        offset = r.get("offset_sec")
        link = f"https://youtu.be/{r['video_id']}?t={offset if offset else 0}s"
        dt = datetime.datetime.fromtimestamp(int(r["ts_usec"]) / 1_000_000, tz=JST)
        entry = {
            "r": i,
            "n": r.get("author_name") or "(不明)",
            "d": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "m": r.get("text") or "",
            "t": r.get("video_title") or "",
            "l": link,
            "k": KIND_LABEL.get(r.get("kind"), "チャット"),
        }
        key = f"{r['author_id']}|{r['ts_usec']}"
        if key in parts_result:
            parts = []
            for p in parts_result[key]:
                if p["type"] == "text":
                    parts.append(p)
                else:
                    data_uri = image_cache.get(p["url"])
                    if data_uri:
                        parts.append({"type": p["type"], "url": data_uri, "alt": p.get("alt", "")})
                    else:
                        parts.append({"type": "text", "text": p.get("alt", "")})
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

    site_data = {"users": users, "streams": streams}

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
