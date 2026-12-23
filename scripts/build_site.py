"""Rebuild docs/index.html from the Turso DB's "first comment per author" data.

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
import db

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE_PATH = os.path.join(BASE, "template.html")
OUT_PATH = os.path.join(BASE, "docs", "index.html")
JST = datetime.timezone(datetime.timedelta(hours=9))

FIRST_MESSAGE_QUERY = """
SELECT m.author_id, m.author_name, m.ts, m.offset_sec, m.kind, m.text, m.parts_json,
       a.current_name, a.current_photo,
       v.video_id, v.title AS video_title, v.is_member
FROM messages m
JOIN (
  SELECT author_id, MIN(id) AS first_id
  FROM messages
  WHERE author_id IS NOT NULL
  GROUP BY author_id
) f ON m.id = f.first_id
JOIN authors a ON a.author_id = m.author_id
JOIN videos v ON v.video_id = m.video_id
ORDER BY m.ts, m.id
"""


def resolve_url(url):
    return url if url.startswith("http") else "https:" + url


def main():
    rows = db.execute(FIRST_MESSAGE_QUERY)

    users = []
    for i, r in enumerate(rows, 1):
        offset = r.get("offset_sec")
        link = f"https://youtu.be/{r['video_id']}?t={offset if offset else 0}s"
        dt = datetime.datetime.fromtimestamp(int(r["ts"]), tz=JST)
        entry = {
            "r": i,
            "n": r.get("current_name") or r.get("author_name") or "(不明)",
            "d": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "m": r.get("text") or "",
            "t": r.get("video_title") or "",
            "l": link,
            "k": r.get("kind") or "チャット",
        }
        if r.get("current_photo"):
            entry["ic"] = resolve_url(r["current_photo"])
        if r.get("is_member"):
            entry["mem"] = True
        if r.get("parts_json"):
            parts = []
            for p in json.loads(r["parts_json"]):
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

    analyzed = db.execute("SELECT COUNT(*) AS c FROM videos WHERE status='known'")[0]["c"]
    total = db.execute("SELECT COUNT(*) AS c FROM videos")[0]["c"]
    meta = {"analyzed": analyzed, "total": total}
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
