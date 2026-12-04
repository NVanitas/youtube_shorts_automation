"""
Hook Overlay - renders the on-screen hook text shown over the first seconds of a Short.

Viewers decide to keep watching or swipe in about 1 second, usually with the sound off, so the
first frame needs a short, bold claim they can read instantly (white box, black text: the
native Shorts/TikTok caption style). The card sits in the upper safe zone, above the subtitles.
"""
import re
from pathlib import Path

from PIL import Image, ImageDraw

from thumbnail_generator import load_font

CARD_WIDTH = 1080
MAX_TEXT_WIDTH = 900
# Seconds the hook card stays on screen
HOOK_SECONDS = 3.0
# Vertical position of the card's top edge in the 1080x1920 frame (below the Shorts top bar,
# above the subtitles that sit around y=560-700)
HOOK_TOP_Y = 235

_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")


_DANGLING = {"a", "an", "the", "to", "of", "in", "on", "at", "by", "for", "with", "and", "or", "but", "is",
             "are", "its", "it's", "your", "that", "than", "from", "into", "this", "these"}


def clean_hook_text(text, max_words=8):
    """Strips emojis/hashtags, uppercases and caps the length of the hook text (never ending mid-phrase
    on words like "to"/"of"/"the")."""
    text = _EMOJI.sub("", str(text or ""))
    text = re.sub(r"#\w+", "", text)
    text = re.sub(r"\s+", " ", text).strip(" -:|")
    words = text.split()
    if len(words) > max_words:
        words = words[:max_words]
        while len(words) > 2 and words[-1].lower().strip(",.:;!?") in _DANGLING:
            words.pop()
        words[-1] = words[-1].rstrip(",:;")
    return " ".join(words).upper()


def hook_from_title(title):
    """Fallback hook when the script has none: the punchiest clause of the title."""
    text = _EMOJI.sub("", str(title or "")).strip()
    # "The Goblin Shark: Its Mouth DETACHES To Eat!" -> "Its Mouth DETACHES To Eat!"
    parts = [p.strip() for p in re.split(r":|\s-\s", text) if p.strip()]
    if len(parts) > 1 and len(parts[-1].split()) >= 3:
        text = parts[-1]
    return clean_hook_text(text, max_words=8).rstrip("?!. ")


def _wrap(draw, text, font, max_width):
    lines = []
    for word in text.split():
        if lines and draw.textlength(f"{lines[-1]} {word}", font=font) <= max_width:
            lines[-1] = f"{lines[-1]} {word}"
        else:
            lines.append(word)
    return lines


def render_hook_card(text, out_path):
    """Renders the hook text as a transparent 1080-wide PNG card. Returns the path, or None if empty."""
    text = clean_hook_text(text)
    if not text:
        return None
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))

    # Largest font that fits in 2 lines (keeps the card clear of the subtitles); 3 lines only as a last resort
    fits = lambda ls, f: all(probe.textlength(l, font=f) <= MAX_TEXT_WIDTH for l in ls)
    for max_lines in (2, 3):
        for size in (92, 84, 76, 68, 60, 54):
            font = load_font(size, bold_sans=True)
            lines = _wrap(probe, text, font, MAX_TEXT_WIDTH)
            if len(lines) <= max_lines and fits(lines, font):
                break
        else:
            continue
        break

    line_h = int(size * 1.18)
    pad_x, pad_y = 34, 22
    widths = [probe.textlength(l, font=font) for l in lines]
    box_w = int(max(widths)) + 2 * pad_x
    box_h = line_h * len(lines) + 2 * pad_y

    card = Image.new("RGBA", (CARD_WIDTH, box_h + 16), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)
    left = (CARD_WIDTH - box_w) // 2
    # Soft drop shadow, then the white box
    draw.rounded_rectangle([left + 6, 10, left + box_w + 6, box_h + 10], radius=26, fill=(0, 0, 0, 110))
    draw.rounded_rectangle([left, 0, left + box_w, box_h], radius=26, fill=(255, 255, 255, 255))
    for i, line in enumerate(lines):
        x = (CARD_WIDTH - widths[i]) / 2
        y = pad_y + i * line_h + (line_h - size) / 2 - size * 0.08
        draw.text((x, y), line, font=font, fill=(0, 0, 0, 255))

    out_path = Path(out_path)
    card.save(out_path, "PNG")
    return out_path
