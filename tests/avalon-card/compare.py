"""Set harness screenshots beside Salty's drawings and report how far apart they are.
    python -I tests/avalon-card/compare.py <shots_dir> <salty_dir> <out_dir>
<salty_dir> holds menu14_card.png, menu14_not_measured.png, menu15_states.png (OUTBOX/mockups_avalon_2511 in the workspace).
Neither card draws a footer line (owner cut it 27/11/2026), so only the top COMPARE_H rows are scored: the Today block sits below them.
Salty's PNGs load IBM Plex from the web; the harness fetches nothing, so text uses the system fallback. Text pixels will differ.
"""
import os, sys
from PIL import Image, ImageChops

COMPARE_H = 640     # card top to the end of the week strip; the Today block is below this
CASES = [  # (fixture, salty file, salty column x of the card's left edge, rough y of the card's top)
    ("winter", "menu14_card.png", 30, 152), ("cloudy", "menu14_card.png", 656, 152), ("sunny", "menu14_card.png", 1282, 152),
    ("not_measured", "menu14_not_measured.png", 30, 152), ("off_day", "menu15_states.png", 30, 152), ("price_missing", "menu15_states.png", 660, 152),
]


def card_box(img):
    """Bounding box of the 600px card in a harness shot: the card sits at (20,20)."""
    return (20, 20, 620, 20 + COMPARE_H)


def score(a, b):
    d = ImageChops.difference(a.convert("RGB"), b.convert("RGB")).convert("L")
    px = list(d.getdata())
    n = len(px)
    return sum(px) / float(n), 100.0 * sum(1 for v in px if v > 40) / n


def best_offset(mine, salty, x0, y0):
    """Slide the top 150 rows of my card over Salty's near (x0,y0); least mean difference wins."""
    probe = mine.crop((0, 0, 600, 150))
    best = None
    for dy in range(-40, 41):
        for dx in range(-3, 4):
            x, y = x0 + dx, y0 + dy
            if x < 0 or y < 0 or x + 600 > salty.width or y + 150 > salty.height:
                continue
            m, _ = score(probe, salty.crop((x, y, x + 600, y + 150)))
            if best is None or m < best[0]:
                best = (m, x, y)
    return best


if __name__ == "__main__":
    shots, salty_dir, out = sys.argv[1:4]
    os.makedirs(out, exist_ok=True)
    print("%-14s %-24s %8s %10s" % ("state", "salty file", "mean|d|", "%px>40"))
    for name, f, x0, y0 in CASES:
        mine = Image.open(os.path.join(shots, name + ".png")).convert("RGB").crop(card_box(None))
        salty = Image.open(os.path.join(salty_dir, f)).convert("RGB")
        _, x, y = best_offset(mine, salty, x0, y0)
        theirs = salty.crop((x, y, x + 600, y + COMPARE_H))
        m, pct = score(mine, theirs)
        print("%-14s %-24s %8.2f %9.2f%%   (salty offset %d,%d)" % (name, f, m, pct, x, y))
        sheet = Image.new("RGB", (1220, COMPARE_H), (10, 18, 36))
        sheet.paste(mine, (0, 0))
        sheet.paste(theirs, (620, 0))
        sheet.save(os.path.join(out, "compare_" + name + ".png"))
