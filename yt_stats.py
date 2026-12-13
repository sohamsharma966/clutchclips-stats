#!/usr/bin/env python3
"""ClutchClips YouTube stats collector (runs in GitHub Actions, key from secret YT_KEY).
Writes data/latest.json (all public videos + stats + latest comments) and appends data/history.csv."""
import json, os, csv, urllib.request, urllib.parse, datetime

KEY = os.environ["YT_KEY"]
CHANNEL = "UCcCIrfBpyuVhD2VyxrGwwXg"
UPLOADS = "UU" + CHANNEL[2:]
API = "https://www.googleapis.com/youtube/v3/"


def get(endpoint, **params):
    params["key"] = KEY
    url = API + endpoint + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
ch = get("channels", part="statistics", id=CHANNEL)["items"][0]["statistics"]

ids, token = [], None
while True:
    p = dict(part="contentDetails", playlistId=UPLOADS, maxResults=50)
    if token:
        p["pageToken"] = token
    d = get("playlistItems", **p)
    ids += [i["contentDetails"]["videoId"] for i in d["items"]]
    token = d.get("nextPageToken")
    if not token or len(ids) >= 200:
        break

videos = []
for k in range(0, len(ids), 50):
    d = get("videos", part="snippet,statistics,contentDetails", id=",".join(ids[k:k + 50]))
    for v in d["items"]:
        s = v.get("statistics", {})
        videos.append({
            "id": v["id"], "title": v["snippet"]["title"],
            "published": v["snippet"]["publishedAt"],
            "duration": v["contentDetails"]["duration"],
            "views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
            "comments": int(s.get("commentCount", 0)),
        })
videos.sort(key=lambda x: x["published"], reverse=True)

# latest comments on the 10 newest videos (1 unit each)
for v in videos[:10]:
    if v["comments"] == 0:
        v["latest_comments"] = []
        continue
    try:
        d = get("commentThreads", part="snippet", videoId=v["id"], maxResults=20, order="time")
        v["latest_comments"] = [{
            "author": c["snippet"]["topLevelComment"]["snippet"]["authorDisplayName"],
            "text": c["snippet"]["topLevelComment"]["snippet"]["textOriginal"][:300],
            "at": c["snippet"]["topLevelComment"]["snippet"]["publishedAt"],
            "replies": c["snippet"]["totalReplyCount"],
        } for c in d.get("items", [])]
    except Exception as e:  # comments disabled etc.
        v["latest_comments"] = [{"error": str(e)[:120]}]

os.makedirs("data", exist_ok=True)
json.dump({"fetched_at": now, "channel": ch, "videos": videos},
          open("data/latest.json", "w"), ensure_ascii=False, indent=1)

new = not os.path.exists("data/history.csv")
with open("data/history.csv", "a", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    if new:
        w.writerow(["fetched_at", "video_id", "views", "likes", "comments", "subs_total"])
    for v in videos:
        w.writerow([now, v["id"], v["views"], v["likes"], v["comments"], ch.get("subscriberCount")])
print("ok", now, len(videos), "videos, subs", ch.get("subscriberCount"))
