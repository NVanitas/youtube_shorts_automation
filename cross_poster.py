"""Cross-posts every published Short as a Facebook Page Reel and an Instagram Reel (Meta Graph API).

Setup (step by step, in Portuguese): META_SETUP.md. Secrets:
    META_PAGE_ID     Facebook Page id                       -> Facebook Reels
    META_PAGE_TOKEN  non-expiring Page access token          -> both
    IG_USER_ID       Instagram professional account id      -> Instagram Reels
Optional: META_GRAPH_VERSION (default below), META_AI_LABEL=0 to drop the "AI info" disclosure.

post_everywhere() never raises: a missing secret or an API error is printed and the YouTube
pipeline carries on. Tokens travel only in headers, never in URLs, and are never printed.

    python cross_poster.py --check              # validates the secrets, posts nothing
    python cross_poster.py --post video.mp4 "caption"
"""
import os
import sys
import time

import requests

GRAPH_VERSION = os.getenv("META_GRAPH_VERSION", "v27.0")
GRAPH = "https://graph.facebook.com"
RUPLOAD = "https://rupload.facebook.com"
TIMEOUT = 60
UPLOAD_TIMEOUT = 600
UPLOAD_ATTEMPTS = 2
POLL_SECONDS = 15
IG_POLL_LIMIT = 6 * 60   # Meta: "query a container's status ... for no more than 5 minutes" (+ margin)
FB_POLL_LIMIT = 3 * 60
IG_CAPTION_MAX = 2200
IG_MAX_HASHTAGS = 30
COVER_MS = 1500          # Instagram grid cover: a frame where the hook card is on screen
TOKEN_ERROR_CODES = {190, 102, 463, 467}


class MetaError(Exception):
    pass


def _config():
    return {
        "page_id": os.getenv("META_PAGE_ID", "").strip(),
        "token": os.getenv("META_PAGE_TOKEN", "").strip(),
        "ig_id": os.getenv("IG_USER_ID", "").strip(),
        "ai_label": os.getenv("META_AI_LABEL", "1").strip().lower() not in ("0", "false", "no", ""),
    }


def _graph_url(path):
    return f"{GRAPH}/{GRAPH_VERSION}/{path.lstrip('/')}"


def _error_text(resp):
    try:
        body = resp.json()
    except ValueError:
        return f"HTTP {resp.status_code}: {resp.text[:200]}"
    err = (body.get("error") or body.get("debug_info") or {}) if isinstance(body, dict) else {}
    if not isinstance(err, dict):
        err = {"message": str(err)[:200]}
    code = err.get("code")
    msg = err.get("error_user_msg") or err.get("message") or str(err)[:200]
    hint = ""
    if code in TOKEN_ERROR_CODES:
        hint = " -> the Page token is invalid or expired: redo step 5 of META_SETUP.md"
    elif code in (10, 200) or (isinstance(code, int) and 200 <= code < 300):
        hint = " -> missing permission: check step 4 of META_SETUP.md"
    return f"HTTP {resp.status_code} (code {code}): {msg}{hint}"


def _request(method, url, token, scheme="Bearer", timeout=TIMEOUT, **kwargs):
    headers = dict(kwargs.pop("headers", {}) or {})
    headers["Authorization"] = f"{scheme} {token}"
    resp = requests.request(method, url, headers=headers, timeout=timeout, **kwargs)
    if resp.status_code >= 400:
        raise MetaError(_error_text(resp))
    try:
        data = resp.json()
    except ValueError:
        raise MetaError(f"HTTP {resp.status_code}: not JSON: {resp.text[:200]}")
    if isinstance(data, dict) and data.get("error"):
        raise MetaError(_error_text(resp))
    return data


def _upload_binary(upload_url, video_path, token):
    """rupload.facebook.com upload of a local file (same protocol for Facebook and Instagram)."""
    size = os.path.getsize(video_path)
    with open(video_path, "rb") as f:
        payload = f.read()
    last = None
    for attempt in range(1, UPLOAD_ATTEMPTS + 1):
        try:
            data = _request("POST", upload_url, token, scheme="OAuth", timeout=UPLOAD_TIMEOUT,
                            headers={"offset": "0", "file_size": str(size),
                                     "Content-Type": "application/octet-stream"},
                            data=payload)
            if data.get("success") is False:
                raise MetaError(f"upload refused: {data}")
            return
        except (MetaError, requests.RequestException) as e:
            last = e
            if attempt < UPLOAD_ATTEMPTS:
                time.sleep(5)
    raise MetaError(f"upload failed: {last}")


def post_facebook_reel(video_path, caption, page_id, token, ai_label=True):
    """Start -> upload -> finish(PUBLISHED). Returns the reel's video id."""
    start = _request("POST", _graph_url(f"{page_id}/video_reels"), token, json={"upload_phase": "start"})
    video_id = start.get("video_id")
    if not video_id:
        raise MetaError(f"no video_id in start response: {start}")
    upload_url = start.get("upload_url") or f"{RUPLOAD}/video-upload/{GRAPH_VERSION}/{video_id}"
    _upload_binary(upload_url, video_path, token)
    finish = _request("POST", _graph_url(f"{page_id}/video_reels"), token, data={
        "video_id": video_id, "upload_phase": "finish", "video_state": "PUBLISHED",
        "description": caption, "is_ai_generated": "true" if ai_label else "false"})
    if not finish.get("success", True):
        raise MetaError(f"finish refused: {finish}")
    _wait_facebook(video_id, token)
    return video_id


def _wait_facebook(video_id, token):
    """Facebook publishes once processing ends; reports a processing error instead of a silent loss."""
    waited = 0
    while waited <= FB_POLL_LIMIT:
        status = _request("GET", _graph_url(video_id), token, params={"fields": "status"}).get("status", {})
        for phase in ("uploading_phase", "processing_phase", "publishing_phase"):
            info = status.get(phase) or {}
            if info.get("status") == "error" or info.get("error"):
                raise MetaError(f"{phase}: {(info.get('error') or {}).get('message', info)}")
        if status.get("video_status") in ("error", "expired", "upload_failed"):
            raise MetaError(f"video_status={status.get('video_status')}")
        publishing = status.get("publishing_phase") or {}
        if publishing.get("status") in ("complete", "completed") or publishing.get("publish_status") == "published":
            return
        time.sleep(POLL_SECONDS)
        waited += POLL_SECONDS
    print(f"[CROSSPOST] Facebook still processing reel {video_id}; it publishes by itself when done.")


def instagram_caption(caption):
    """Instagram caps captions at 2200 characters and 30 hashtags."""
    words, tags = [], 0
    for word in caption.split(" "):
        if word.startswith("#"):
            tags += 1
            if tags > IG_MAX_HASHTAGS:
                continue
        words.append(word)
    return " ".join(words)[:IG_CAPTION_MAX]


def post_instagram_reel(video_path, caption, ig_id, token, ai_label=True):
    """Resumable container -> upload -> wait FINISHED -> media_publish. Returns the media id."""
    data = {"media_type": "REELS", "upload_type": "resumable", "caption": instagram_caption(caption),
            "thumb_offset": str(COVER_MS)}
    if ai_label:
        data["is_ai_generated"] = "true"
    container = _request("POST", _graph_url(f"{ig_id}/media"), token, data=data)
    container_id = container.get("id")
    if not container_id:
        raise MetaError(f"no container id: {container}")
    upload_url = container.get("uri") or f"{RUPLOAD}/ig-api-upload/{GRAPH_VERSION}/{container_id}"
    _upload_binary(upload_url, video_path, token)

    waited, status = 0, None
    while waited <= IG_POLL_LIMIT:
        info = _request("GET", _graph_url(container_id), token, params={"fields": "status_code,status"})
        status = info.get("status_code")
        if status == "FINISHED":
            break
        if status in ("ERROR", "EXPIRED"):
            raise MetaError(f"container {status}: {info.get('status', '')}")
        time.sleep(POLL_SECONDS)
        waited += POLL_SECONDS
    if status != "FINISHED":
        raise MetaError(f"container not ready after {IG_POLL_LIMIT}s (last status {status})")
    published = _request("POST", _graph_url(f"{ig_id}/media_publish"), token,
                         data={"creation_id": container_id})
    media_id = published.get("id")
    if not media_id:
        raise MetaError(f"no media id: {published}")
    return media_id


def post_everywhere(video_path, caption):
    """Posts the video on every configured platform. Never raises.

    Returns {"facebook": id|None, "instagram": id|None} with only the configured platforms."""
    cfg = _config()
    results = {}
    if not cfg["token"] or not (cfg["page_id"] or cfg["ig_id"]):
        print("[CROSSPOST] Meta secrets not set (META_SETUP.md): skipping Facebook/Instagram.")
        return results
    if not os.path.exists(video_path):
        print(f"[CROSSPOST] Video not found: {video_path}")
        return results
    jobs = []
    if cfg["page_id"]:
        jobs.append(("facebook", post_facebook_reel, cfg["page_id"]))
    if cfg["ig_id"]:
        jobs.append(("instagram", post_instagram_reel, cfg["ig_id"]))
    for name, poster, target in jobs:
        try:
            print(f"[CROSSPOST] Posting Reel to {name}...")
            results[name] = poster(str(video_path), caption, target, cfg["token"], cfg["ai_label"])
            print(f"[CROSSPOST] {name}: published (id {results[name]}).")
        except Exception as e:  # never block the YouTube pipeline
            results[name] = None
            print(f"[CROSSPOST] {name} failed: {e}")
    return results


def check_setup():
    """Validates the secrets without posting anything. Returns True when every configured platform works."""
    cfg = _config()
    if not cfg["token"]:
        print("META_PAGE_TOKEN is not set.")
        return False
    ok = True
    if cfg["page_id"]:
        try:
            page = _request("GET", _graph_url(cfg["page_id"]), cfg["token"], params={"fields": "name"})
            print(f"Facebook Page OK: {page.get('name')}")
        except Exception as e:
            ok = False
            print(f"Facebook Page FAILED: {e}")
    else:
        print("META_PAGE_ID not set: Facebook Reels disabled.")
    if cfg["ig_id"]:
        try:
            ig = _request("GET", _graph_url(cfg["ig_id"]), cfg["token"], params={"fields": "username"})
            limit = _request("GET", _graph_url(f"{cfg['ig_id']}/content_publishing_limit"), cfg["token"],
                             params={"fields": "quota_usage,config"})
            usage = (limit.get("data") or [{}])[0]
            print(f"Instagram OK: @{ig.get('username')} "
                  f"(posts in the last 24h: {usage.get('quota_usage', '?')}/"
                  f"{(usage.get('config') or {}).get('quota_total', '?')})")
        except Exception as e:
            ok = False
            print(f"Instagram FAILED: {e}")
    else:
        print("IG_USER_ID not set: Instagram Reels disabled.")
    return ok


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) >= 2 and sys.argv[1] == "--check":
        sys.exit(0 if check_setup() else 1)
    if len(sys.argv) >= 3 and sys.argv[1] == "--post":
        result = post_everywhere(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
        sys.exit(0 if result and all(result.values()) else 1)
    print(__doc__)
