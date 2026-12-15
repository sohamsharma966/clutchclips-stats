"""ClutchClips video watcher: Gemini watches YouTube / Instagram videos and writes a breakdown.
Queue: watch/queue.txt (one URL per line). Output: data/watch/<id>.md + data/watch/index.json"""
import os, re, sys, json, time, hashlib, subprocess, urllib.request, urllib.error, pathlib, datetime

KEY = os.environ["GEMINI_KEY"]
API = "https://generativelanguage.googleapis.com"
OUT = pathlib.Path("data/watch"); OUT.mkdir(parents=True, exist_ok=True)
IDX = OUT / "index.json"
index = json.loads(IDX.read_text()) if IDX.exists() else {}

PROMPT = """You are analysing a short-form gaming video (GTA 6 niche) for a small creator channel, ClutchClips.
Watch the WHOLE video with audio. Answer in English, compact markdown:
1. ONE-LINE SUMMARY.
2. LENGTH and FORMAT (vertical / 16:9 in black frame / facecam etc.).
3. SHOT LIST with timestamps (mm:ss): what is on screen, any on-screen text (short), camera/edit move.
4. AUDIO: music (name it if you recognise it), voiceover yes/no and its tone, sound effects, game audio.
5. HOOK: what happens in the first 2 seconds that stops the scroll.
6. PAYOFF: the moment the video builds to, and when it lands.
7. TEXT STYLE: font size/position, how often captions change.
8. WHY IT WORKS (3 bullets) and WEAK POINTS (2 bullets).
9. HOW CLUTCHCLIPS CAN MAKE ITS OWN VERSION without reusing this creator's footage (we only have GTA 6 official trailers + licensed campaign footage, no own gameplay): 3 concrete ideas.
Be specific; never invent details you did not see or hear."""

def http(url, data=None, headers=None, method=None, raw=False):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=600) as r:
        body = r.read()
        return (r, body) if raw else json.loads(body)

def pick_model():
    ms = http(f"{API}/v1beta/models?key={KEY}&pageSize=200").get("models", [])
    ok = [m["name"] for m in ms if "generateContent" in m.get("supportedGenerationMethods", [])
          and "flash" in m["name"] and not re.search(r"tts|image|lite|live|audio|embed|exp|preview", m["name"])]
    def ver(n):
        v = re.findall(r"(\d+(?:\.\d+)?)", n); return float(v[0]) if v else 0
    ok.sort(key=ver, reverse=True)
    if not ok: raise SystemExit("no flash model found: " + ", ".join(m["name"] for m in ms))
    return ok[0]

def generate(model, part):
    body = {"contents": [{"parts": [part, {"text": PROMPT}]}], "generationConfig": {"temperature": 0.3}}
    for attempt in range(3):
        try:
            r = http(f"{API}/v1beta/{model}:generateContent?key={KEY}", json.dumps(body).encode(),
                     {"Content-Type": "application/json"})
            return "".join(p.get("text", "") for p in r["candidates"][0]["content"]["parts"])
        except urllib.error.HTTPError as e:
            err = e.read().decode()[:500]
            if attempt == 2: raise RuntimeError(err)
            time.sleep(20)

def upload(path):
    size = os.path.getsize(path)
    r, _ = http(f"{API}/upload/v1beta/files?key={KEY}", json.dumps({"file": {"display_name": path.name}}).encode(),
                {"X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
                 "X-Goog-Upload-Header-Content-Length": str(size), "X-Goog-Upload-Header-Content-Type": "video/mp4",
                 "Content-Type": "application/json"}, raw=True)
    up = r.headers["X-Goog-Upload-URL"]
    f = http(up, path.read_bytes(), {"X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize",
                                     "Content-Length": str(size)})["file"]
    for _ in range(60):
        if f.get("state") == "ACTIVE": return f["uri"]
        time.sleep(5); f = http(f"{API}/v1beta/{f['name']}?key={KEY}")
    raise RuntimeError("file never became ACTIVE")

def download(url, vid):
    d = pathlib.Path("/tmp/dl"); d.mkdir(exist_ok=True)
    out = d / f"{vid}.mp4"
    cmd = ["yt-dlp", "-q", "--no-warnings", "-f", "b[ext=mp4]/bv*+ba/b", "--merge-output-format", "mp4",
           "--max-filesize", "180M", "-o", str(out), url]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if not out.exists(): raise RuntimeError("download failed: " + (p.stderr or p.stdout)[-400:])
    return out

def vid_id(url):
    m = re.search(r"(?:shorts/|youtu\.be/|v=)([\w-]{11})", url)
    if m: return "yt_" + m.group(1)
    m = re.search(r"instagram\.com/(?:[\w.]+/)?(?:reel|reels|p|tv)/([\w-]+)", url)
    if m: return "ig_" + m.group(1)
    return "x_" + hashlib.md5(url.encode()).hexdigest()[:10]

def main():
    urls = []
    if len(sys.argv) > 1 and sys.argv[1].strip(): urls += sys.argv[1].split()
    q = pathlib.Path("watch/queue.txt")
    if q.exists(): urls += [l.strip() for l in q.read_text().splitlines() if l.strip().startswith("http")]
    todo = [(u, vid_id(u)) for u in dict.fromkeys(urls)]
    todo = [(u, i) for u, i in todo if index.get(i, {}).get("status") != "ok"]
    if not todo: print("nothing new"); return
    model = pick_model(); print("model:", model)
    for url, vid in todo:
        now = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%MZ")
        try:
            if vid.startswith("yt_"):
                try: text = generate(model, {"file_data": {"file_uri": url}})
                except Exception as e:
                    print("direct YouTube failed, trying download:", e)
                    text = generate(model, {"file_data": {"file_uri": upload(download(url, vid)), "mime_type": "video/mp4"}})
            else:
                text = generate(model, {"file_data": {"file_uri": upload(download(url, vid)), "mime_type": "video/mp4"}})
            (OUT / f"{vid}.md").write_text(f"# {vid}\n\nURL: {url}\nWatched: {now} by {model}\n\n{text}\n")
            index[vid] = {"url": url, "status": "ok", "at": now, "file": f"data/watch/{vid}.md"}
            print("OK", vid)
        except Exception as e:
            index[vid] = {"url": url, "status": "error", "at": now, "error": str(e)[:400]}
            print("ERROR", vid, e)
    IDX.write_text(json.dumps(index, indent=1))

main()
