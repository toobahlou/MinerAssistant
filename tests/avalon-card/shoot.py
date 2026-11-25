"""Screenshot harness states with headless Chrome (the route menu14.py uses). Run from anywhere:
    python -I tests/avalon-card/shoot.py [out_dir] [fixture ...]
Writes one PNG per fixture plus sheet_menu14.png (winter, cloudy, sunny). Fetches nothing: the page loads only local files.
"""
import os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
CH = os.environ.get("CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
FIXTURES = ["winter", "cloudy", "sunny", "not_measured", "off_day", "price_missing",
            "renewables_missing", "negative_price", "mixed_at_limit", "mixed_over_limit", "week_all_to_come", "week_complete"]


def shot(names, out_png, width, height, profile):
    url = "file:///" + os.path.join(HERE, "harness.html").replace("\\", "/") + "?f=" + ",".join(names)
    subprocess.run([CH, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                    "--virtual-time-budget=3000", "--user-data-dir=" + profile,
                    "--window-size=%d,%d" % (width, height), "--screenshot=" + out_png, url],
                   check=True, capture_output=True)


if __name__ == "__main__":
    out = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(HERE, "shots")
    names = sys.argv[2:] or FIXTURES
    os.makedirs(out, exist_ok=True)
    profile = os.path.join(os.environ.get("TEMP", out), "chr_avalon_card_harness")
    for n in names:
        shot([n], os.path.join(out, n + ".png"), 660, 880, profile)
        print("shot", n)
    if not sys.argv[2:]:
        shot(["winter", "cloudy", "sunny"], os.path.join(out, "sheet_menu14.png"), 1920, 880, profile)
        print("shot sheet_menu14")
