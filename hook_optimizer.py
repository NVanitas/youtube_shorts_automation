"""
Hook Optimizer - an agent dedicated to the first 2 seconds of each Short.

On this channel almost every Short stalls at YouTube's first test audience (~1,000 views), which
means too many viewers swipe away at the start. This agent:
  1. writes 4 alternative opening sentences (+ on-screen hook text) for an approved draft,
  2. has a second, independent model call act as a panel of scrolling viewers and score every
     candidate, the current one included, for stop-power and factual support,
  3. swaps the opening only when a candidate clearly beats the current one and is accurate.

The script review that follows (ai_reviewer.review_script) still fact-checks the final script.
Every failure returns the draft unchanged.
"""
import json
import random
import re

# A candidate must beat the current opening by this many points (0-10 scale) to replace it
MIN_GAIN = 1.0
MAX_OPENING_WORDS = 18


def _json(text, list_key):
    """Parses a model's JSON answer; a bare top-level list is accepted as {list_key: list}."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").split("\n", 1)[-1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        starts = [i for i in (text.find("{"), text.find("[")) if i != -1]
        start = min(starts)
        end = text.rfind("}" if text[start] == "{" else "]")
        data = json.loads(text[start:end + 1])
    return {list_key: data} if isinstance(data, list) else data


def _split_opening(script):
    parts = re.split(r"(?<=[.!?])\s+", script.strip(), maxsplit=1)
    return parts[0], (parts[1] if len(parts) > 1 else "")


def _candidates(title, opening, rest, hook_text, reference):
    from script_generator import _call_gemini
    prompt = f"""You write the opening line of English YouTube Shorts about deep sea creatures and prehistoric oceans.
Viewers decide in under 2 seconds whether to keep watching; most of this channel's Shorts lose them right there.

TITLE: {title}
CURRENT OPENING SENTENCE: {opening}
CURRENT ON-SCREEN HOOK TEXT: {hook_text}
REST OF THE SCRIPT (unchanged, your opening must flow straight into it): {rest}
REFERENCE FACTS: {reference[:3000] if reference else "(none - only use claims already made in the script)"}

Write 4 alternative opening sentences that would make MORE scrolling viewers stop. Rules:
- Max {MAX_OPENING_WORDS} words. Name the creature (or thing) within the first 5 words.
- One concrete, vivid, verifiable claim, supported by the reference facts or the script. No invented numbers.
- Not a question. Never start with "Did you know", "Imagine", "Meet", "Get ready", "This is".
- Vary the angle: a shocking number, a body-horror detail, a comparison to something familiar, a "you" consequence.
- For each, a 3-6 word ALL CAPS on-screen hook text that adds to the sentence instead of repeating it.

Respond with JSON only: {{"candidates": [{{"opening": "...", "hook_text": "..."}}]}}"""
    data = _json(_call_gemini(prompt, temperature=0.95, json_mode=True), "candidates")
    out = []
    for c in data.get("candidates", [])[:4]:
        op = re.sub(r"\s+", " ", str(c.get("opening", ""))).strip()
        ht = str(c.get("hook_text", "")).strip()
        # Drop generation glitches: doubled words ("glowing glowing"), questions, overlong lines
        doubled = re.search(r"\b(\w+)\s+\1\b", op, re.IGNORECASE)
        if op and not doubled and len(op.split()) <= MAX_OPENING_WORDS + 2 and "?" not in op:
            if op[-1] not in ".!":
                op += "."
            out.append({"opening": op, "hook_text": ht})
    return out


def _judge(candidates, rest, reference):
    from script_generator import _call_gemini
    listing = "\n".join(f'{i}: "{c["opening"]}" [on-screen: {c["hook_text"]}]' for i, c in enumerate(candidates))
    prompt = f"""You are a panel of 100 people scrolling the YouTube Shorts feed, sound often off.
Each option below is the first sentence of a Short (shown as subtitles while it is spoken) plus the caption on screen.
The rest of the video continues with: {rest[:400]}

{listing}

For each option give:
- "stop": 0-10, how many of you (in tens) would stop scrolling and keep watching because of it,
- "accurate": true only if the claim is supported by these reference facts (or is a direct restatement of the rest of the script): {reference[:2500] if reference else "(no reference: judge plausibility strictly)"}

Respond with JSON only: {{"scores": [{{"index": 0, "stop": 0, "accurate": true}}]}}"""
    data = _json(_call_gemini(prompt, temperature=0.1, json_mode=True,
                              models=["gemini-2.5-flash-lite", "gemini-flash-lite-latest", "gemini-2.5-flash"]), "scores")
    scores = {}
    for s in data.get("scores", []):
        try:
            scores[int(s["index"])] = (float(s.get("stop", 0)), bool(s.get("accurate", False)))
        except (KeyError, TypeError, ValueError):
            continue
    return scores


def optimize(title, script, hook_text, reference=""):
    """Returns (script, hook_text, report). The opening is replaced only by a clearly better, accurate one."""
    opening, rest = _split_opening(script)
    if not rest:
        return script, hook_text, "skipped (single-sentence script)"
    try:
        alternatives = _candidates(title, opening, rest, hook_text, reference)
        if not alternatives:
            return script, hook_text, "no usable alternatives"
        candidates = [{"opening": opening, "hook_text": hook_text, "current": True}] + alternatives
        random.shuffle(candidates)  # avoid position bias in the judge
        scores = _judge(candidates, rest, reference)
    except Exception as e:
        print(f"[HOOK OPTIMIZER] Skipped: {e}")
        return script, hook_text, f"skipped ({e.__class__.__name__})"

    current_idx = next(i for i, c in enumerate(candidates) if c.get("current"))
    current_score = scores.get(current_idx, (0.0, True))[0]
    best_idx, best_score = current_idx, current_score
    for i, (stop, accurate) in scores.items():
        if 0 <= i < len(candidates) and accurate and stop > best_score:
            best_idx, best_score = i, stop
    for i, c in enumerate(candidates):
        s = scores.get(i)
        mark = "*" if c.get("current") else " "
        print(f"[HOOK OPTIMIZER] {mark} {s[0] if s else '?'}/10 {'ok ' if s and s[1] else 'BAD'} | {c['opening']}")

    if best_idx == current_idx or best_score - current_score < MIN_GAIN:
        return script, hook_text, f"kept current opening ({current_score}/10)"
    best = candidates[best_idx]
    from hook_overlay import clean_hook_text
    new_hook = clean_hook_text(best["hook_text"]) or hook_text
    print(f"[HOOK OPTIMIZER] New opening ({current_score} -> {best_score}/10): {best['opening']}")
    return f"{best['opening']} {rest}", new_hook, f"replaced opening ({current_score} -> {best_score}/10)"
