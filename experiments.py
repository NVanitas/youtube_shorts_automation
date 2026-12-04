"""
Experiments - A/B tests run on real uploads so the channel learns from data instead of guesses.

Each new Short gets one variant per experiment. Variants are assigned in turns (balanced) until each
one has MIN_VIDEOS_PER_VARIANT settled videos; from then on the winner is used, with some exploration.
The variants a Short used are recorded in history["video_meta"][video_id] at upload time, and
channel_strategist.py turns their real view counts into history["experiment_results"].
"""
import random

MIN_VIDEOS_PER_VARIANT = 8
# Share of uploads that still try a non-winning variant after a winner is found
EXPLORE_RATE = 0.15
# A variant must average this many times the views of the others to be declared the winner
WIN_MARGIN = 1.2

EXPERIMENTS = {
    # The cute kid voice vs a deep documentary narrator for dark deep-sea content
    "voice": {
        "kid": {"voice": "en-US-AnaNeural", "rate": "+8%", "pitch": "+0Hz"},
        "narrator": {"voice": "en-US-ChristopherNeural", "rate": "+6%", "pitch": "+0Hz"},
    },
}


def winner(name, history):
    """The winning variant of an experiment, or None while it is still running/undecided."""
    stats = history.get("experiment_results", {}).get(name, {})
    variants = EXPERIMENTS.get(name, {})
    if not variants or any(stats.get(v, {}).get("videos", 0) < MIN_VIDEOS_PER_VARIANT for v in variants):
        return None
    ranked = sorted(variants, key=lambda v: stats[v]["mean_views"], reverse=True)
    best, runner_up = ranked[0], ranked[1]
    if stats[best]["mean_views"] >= WIN_MARGIN * max(1, stats[runner_up]["mean_views"]):
        return best
    return None


def pick_variants(history, niche_key):
    """Returns {experiment_name: variant_name} for the next Short."""
    if niche_key != "facts":
        return {}
    chosen = {}
    published = list(history.get("video_meta", {}).values())
    for name, variants in EXPERIMENTS.items():
        win = winner(name, history)
        if win and random.random() > EXPLORE_RATE:
            chosen[name] = win
            continue
        # Balanced assignment: the variant with the fewest published Shorts goes next
        counts = {v: sum(1 for m in published if m.get("variants", {}).get(name) == v) for v in variants}
        fewest = min(counts.values())
        chosen[name] = random.choice([v for v, c in counts.items() if c == fewest])
    return chosen


def settings(name, variant):
    """The configuration of a variant (e.g. voice settings), or None."""
    return EXPERIMENTS.get(name, {}).get(variant)


def compute_results(videos, video_meta):
    """Aggregates real views per experiment variant.

    videos: [{"id", "views", ...}] of settled Shorts. Returns {experiment: {variant: {"videos", "mean_views", "median_views"}}}.
    """
    views_by = {}
    by_id = {v["id"]: v for v in videos}
    for vid, meta in video_meta.items():
        if vid not in by_id:
            continue
        for name, variant in meta.get("variants", {}).items():
            views_by.setdefault(name, {}).setdefault(variant, []).append(by_id[vid]["views"])
    results = {}
    for name, per_variant in views_by.items():
        for variant, views in per_variant.items():
            views = sorted(views)
            results.setdefault(name, {})[variant] = {
                "videos": len(views),
                "mean_views": round(sum(views) / len(views)),
                "median_views": views[len(views) // 2],
            }
    return results
