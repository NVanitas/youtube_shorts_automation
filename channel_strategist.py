"""
Channel Strategist - a weekly analyst agent.

1. Reads every upload's real numbers (YouTube Data API; retention and subscribers gained too when the
   token has the yt-analytics.readonly scope).
2. Joins them with the scripts that produced them (used_scripts_history.json).
3. Has Gemini compare the best and the worst Shorts and write concrete rules
   -> history["strategy"]["rules"], injected into every new script prompt by script_generator.py.
4. Scores the A/B experiments (experiments.py) -> history["experiment_results"].
5. Checks channel health problems a bot can't fix (e.g. YouTube turned comments off).
6. Writes reports/channel_report.md (in Portuguese) for the channel owner.

Run by main.py once a week; `python channel_strategist.py` forces a run and prints the report.
"""
import json
import re
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

from config import BASE_DIR

REFRESH_DAYS = 7
# Shorts younger than this are still collecting views
SETTLE_DAYS = 3
LOOKBACK_VIDEOS = 80
REPORT_PATH = BASE_DIR / "reports" / "channel_report.md"
# YouTube Partner Program thresholds (Shorts path, rolling 90 days)
YPP_SUBS, YPP_SHORTS_VIEWS_90D = 1000, 10_000_000
YPP_LOW_SUBS, YPP_LOW_SHORTS_VIEWS_90D = 500, 3_000_000

ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"


def _seconds(iso_duration):
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso_duration or "")
    if not m:
        return 0
    h, mi, s = (int(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + s


def fetch_videos(youtube, max_videos=300):
    """All uploads with views, likes, comments, duration and publish date."""
    channel = youtube.channels().list(part="contentDetails,statistics", mine=True).execute()["items"][0]
    uploads = channel["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, token = [], None
    while len(ids) < max_videos:
        page = youtube.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50,
                                            pageToken=token).execute()
        ids += [i["contentDetails"]["videoId"] for i in page.get("items", [])]
        token = page.get("nextPageToken")
        if not token:
            break
    videos = []
    for i in range(0, len(ids), 50):
        resp = youtube.videos().list(part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50])).execute()
        for v in resp.get("items", []):
            s = v["statistics"]
            videos.append({
                "id": v["id"],
                "title": v["snippet"]["title"],
                "published": datetime.fromisoformat(v["snippet"]["publishedAt"].replace("Z", "+00:00")),
                "seconds": _seconds(v["contentDetails"].get("duration")),
                "views": int(s.get("viewCount", 0)),
                "likes": int(s.get("likeCount", 0)),
                "comments": int(s.get("commentCount", 0)),
            })
    return videos, channel.get("statistics", {})


def fetch_analytics(credentials, video_ids):
    """Per-video retention and subscribers gained (YouTube Analytics API). {} without the scope."""
    scopes = set(getattr(credentials, "scopes", None) or [])
    if ANALYTICS_SCOPE not in scopes:
        return {}
    try:
        from googleapiclient.discovery import build
        yta = build("youtubeAnalytics", "v2", credentials=credentials, cache_discovery=False)
        end = datetime.now(timezone.utc).date()
        resp = yta.reports().query(
            ids="channel==MINE", startDate=str(end - timedelta(days=365)), endDate=str(end),
            metrics="views,averageViewPercentage,averageViewDuration,subscribersGained,shares",
            dimensions="video", sort="-views", maxResults=200,
        ).execute()
        cols = [c["name"] for c in resp.get("columnHeaders", [])]
        rows = {r[0]: dict(zip(cols, r)) for r in resp.get("rows", [])}
        return {vid: {"avg_view_pct": round(float(r["averageViewPercentage"]), 1),
                      "subs_gained": int(r["subscribersGained"]), "shares": int(r["shares"])}
                for vid, r in rows.items() if vid in video_ids}
    except Exception as e:
        print(f"[STRATEGIST] Analytics API unavailable: {e}")
        return {}


def comments_disabled_ratio(youtube, video_ids):
    """Share of the given videos whose comments are turned off (Data API answers 403 commentsDisabled)."""
    disabled = checked = 0
    for vid in video_ids:
        try:
            youtube.commentThreads().list(part="id", videoId=vid, maxResults=1).execute()
            checked += 1
        except Exception as e:
            if "disabled comments" in str(e):
                disabled += 1
                checked += 1
    return (disabled / checked) if checked else 0.0


def _first_sentence(script):
    return re.split(r"(?<=[.!?])\s+", script.strip())[0] if script else ""


def _score(v):
    """Ranking signal: views, nudged by engagement and retention when available."""
    like_rate = v["likes"] / v["views"] if v["views"] else 0
    retention = v.get("avg_view_pct", 0) / 100
    return v["views"] * (1 + 4 * like_rate) * (1 + retention)


def ask_gemini_for_rules(top, bottom):
    """Gemini compares the best and worst Shorts and returns concrete rules. None if unavailable."""
    from script_generator import _call_gemini

    def block(items):
        lines = []
        for v in items:
            extra = f", retention {v['avg_view_pct']}%" if "avg_view_pct" in v else ""
            lines.append(f"- {v['views']} views, {v['likes']} likes{extra}, {v['seconds']}s | TITLE: {v['title']} "
                         f"| HOOK TEXT: {v.get('hook_text') or '-'} | FIRST SENTENCE: {v.get('hook') or '-'}")
        return "\n".join(lines)

    prompt = f"""You are the growth strategist of an English YouTube Shorts channel about deep sea creatures and prehistoric oceans (faceless, AI voiceover, stock/Wikimedia footage, a cartoon mascot).
YouTube shows every Short to a small test audience (~1,000 views) and only pushes it further if viewers don't swipe away and watch to the end. Most of this channel's Shorts stall at that first stage.

BEST performing Shorts:
{block(top)}

WORST performing Shorts:
{block(bottom)}

Compare them. What do the best ones do in the title, the first sentence (hook), topic choice, and format that the worst ones don't?
Write 5-8 short, concrete, actionable rules for the scriptwriter (imperative, max 25 words each, specific enough to follow; no generic advice like "be engaging").
Also write a 3-5 sentence summary IN BRAZILIAN PORTUGUESE for the channel owner explaining the pattern you found.

Respond with JSON only:
{{"rules": ["..."], "summary_pt": "..."}}"""
    try:
        raw = _call_gemini(prompt, temperature=0.3, json_mode=True,
                           models=["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-flash-latest"])
        start, end = raw.find("{"), raw.rfind("}")
        data = json.loads(raw[start:end + 1])
        rules = [str(r).strip() for r in data.get("rules", []) if str(r).strip()][:8]
        return {"rules": rules, "summary_pt": str(data.get("summary_pt", "")).strip()} if rules else None
    except Exception as e:
        print(f"[STRATEGIST] Gemini analysis unavailable: {e}")
        return None


def _n(x):
    """1234567 -> '1.234.567' (Brazilian number format)."""
    return f"{int(x):,}".replace(",", ".")


def write_report(shorts, settled, channel_stats, strategy, experiment_results, comments_off, has_analytics):
    now = datetime.now(timezone.utc)
    recent_90 = [v for v in shorts if v["published"] >= now - timedelta(days=90)]
    views_90 = sum(v["views"] for v in recent_90)
    subs = int(channel_stats.get("subscriberCount", 0))
    hits = sum(1 for v in settled if v["views"] >= 1000)
    stalled = sum(1 for v in settled if v["views"] < 100)
    total_likes = sum(v["likes"] for v in settled)
    total_views = sum(v["views"] for v in settled) or 1

    lines = [
        f"# Relatório do canal - {now:%d/%m/%Y}",
        "",
        "## Números",
        f"- Inscritos: **{_n(subs)}** | Views totais: **{_n(channel_stats.get('viewCount', 0))}** | Vídeos: {channel_stats.get('videoCount', '?')}",
        f"- Últimos {len(settled)} Shorts (com 3+ dias): média **{_n(total_views / max(1, len(settled)))}** views, "
        f"{hits} passaram de 1.000, {stalled} travaram abaixo de 100",
        f"- Taxa de likes: **{total_likes / total_views:.2%}** (Shorts que viralizam costumam ter 3-5%+)".replace(".", ",", 1),
        "",
        "## Monetização (YouTube Partner Program, caminho Shorts)",
        f"- Views de Shorts publicados nos últimos 90 dias (aprox.): **{_n(views_90)}**",
        f"- Nível completo (anúncios): {_n(subs)}/{_n(YPP_SUBS)} inscritos e {_n(views_90)}/{_n(YPP_SHORTS_VIEWS_90D)} views em 90 dias",
        f"- Nível inicial (Super Thanks, membros, Shopping): {_n(subs)}/{_n(YPP_LOW_SUBS)} inscritos e "
        f"{_n(views_90)}/{_n(YPP_LOW_SHORTS_VIEWS_90D)} views em 90 dias",
        "",
    ]
    if comments_off >= 0.5:
        lines += [
            "## ⚠️ ALERTA: comentários desativados",
            f"- {comments_off:.0%} dos vídeos recentes estão com comentários DESATIVADOS. Os roteiros pedem "
            "\"comente abaixo\" e o YouTube usa comentários como sinal de engajamento.",
            "- Verifique no YouTube Studio > Conteúdo > (vídeo) > Detalhes > Comentários, e em "
            "Configurações > Comunidade > Padrões. Se o YouTube desativou por \"proteção de menores\", "
            "a voz infantil + mascote criança podem ser a causa (o teste A/B de voz ajuda a confirmar).",
            "",
        ]
    if strategy:
        lines += ["## O que o estrategista aprendeu", "", strategy.get("summary_pt", ""), "",
                  "Regras aplicadas automaticamente aos próximos roteiros:"]
        lines += [f"{i}. {r}" for i, r in enumerate(strategy.get("rules", []), 1)]
        lines.append("")
    if experiment_results:
        lines.append("## Testes A/B")
        for name, per_variant in experiment_results.items():
            for variant, s in per_variant.items():
                lines.append(f"- {name} = **{variant}**: {s['videos']} vídeos, média {s['mean_views']} views, "
                             f"mediana {s['median_views']}")
        lines.append("")
    top = sorted(settled, key=_score, reverse=True)[:5]
    lines.append("## Top 5 recentes")
    for v in top:
        ret = f", retenção {v['avg_view_pct']}%" if "avg_view_pct" in v else ""
        lines.append(f"- {v['views']} views, {v['likes']} likes{ret} - {v['title']}")
    if not has_analytics:
        lines += ["", "_Retenção e inscritos por vídeo indisponíveis: rode `python auth_helper.py` e atualize o "
                      "secret YOUTUBE_TOKEN_BASE64 para liberar a YouTube Analytics API._"]
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[STRATEGIST] Report written to {REPORT_PATH.relative_to(BASE_DIR)}")


def run(history, force=False):
    """Refreshes history["strategy"] and history["experiment_results"] (weekly). Never raises."""
    today = datetime.now(timezone.utc)
    last = history.get("strategy", {}).get("date")
    if not force and last and today - datetime.fromisoformat(last).replace(tzinfo=timezone.utc) < timedelta(days=REFRESH_DAYS):
        return history
    try:
        import performance_tracker
        import experiments
        youtube = performance_tracker._load_youtube_client()
        if not youtube:
            print("[STRATEGIST] No valid YouTube token; skipping.")
            return history
        videos, channel_stats = fetch_videos(youtube)
        shorts = [v for v in videos if 0 < v["seconds"] <= 180]
        cutoff = today - timedelta(days=SETTLE_DAYS)
        settled = sorted([v for v in shorts if v["published"] < cutoff],
                         key=lambda v: v["published"])[-LOOKBACK_VIDEOS:]

        analytics = fetch_analytics(youtube._http.credentials, {v["id"] for v in settled})
        scripts = dict(zip(history.get("used_titles", []), history.get("used_scripts", [])))
        hooks = {u.get("video_id"): u.get("hook_text") for u in history.get("uploads", [])}
        for v in settled:
            v.update(analytics.get(v["id"], {}))
            v["hook"] = _first_sentence(scripts.get(v["title"], ""))
            v["hook_text"] = hooks.get(v["id"])

        experiment_results = experiments.compute_results(settled, history.get("video_meta", {}))
        if experiment_results:
            history["experiment_results"] = experiment_results
            print(f"[STRATEGIST] A/B results: {experiment_results}")

        latest = [v["id"] for v in sorted(shorts, key=lambda v: v["published"])[-6:]]
        comments_off = comments_disabled_ratio(youtube, latest)
        if comments_off >= 0.5:
            print(f"[STRATEGIST] WARNING: comments are disabled on {comments_off:.0%} of the latest Shorts.")

        strategy = None
        if len(settled) >= 16:
            ranked = sorted(settled, key=_score, reverse=True)
            strategy = ask_gemini_for_rules(ranked[:8], ranked[-8:])
        if strategy:
            strategy["date"] = today.strftime("%Y-%m-%d")
            history["strategy"] = strategy
            print("[STRATEGIST] New rules for the scriptwriter:")
            for r in strategy["rules"]:
                print(f"     - {r}")
        write_report(shorts, settled, channel_stats, strategy or history.get("strategy"),
                     experiment_results, comments_off, bool(analytics))
    except Exception as e:
        print(f"[STRATEGIST] Analysis skipped: {e}")
    return history


if __name__ == "__main__":
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except AttributeError:
            pass
    from dotenv import load_dotenv
    load_dotenv()
    from script_generator import load_history, save_history
    h = load_history()
    run(h, force=True)
    save_history(h)
    if REPORT_PATH.exists():
        print("\n" + REPORT_PATH.read_text(encoding="utf-8"))
