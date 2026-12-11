"""Shots of the share view (SHARE-1 S9) for the look-check against SHARE-DRAFT-1. Local files only.
    python -I tests/avalon-card/share_shots.py [out_dir]
"""
import os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CH = os.environ.get("CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
SHOTS = [("card", "cloudy", "card", 640, 880), ("share_today", "cloudy", "today", 640, 760), ("share_week", "cloudy", "week", 640, 760),
         ("share_not_measured", "not_measured", "today", 640, 760), ("share_off", "off_day", "today", 640, 760),
         ("pic_today", "cloudy", "pic", 1200, 675), ("pic_week", "cloudy", "picweek", 1200, 675), ("pic_heat", "winter", "pic", 1200, 675),
         ("pic_not_measured", "not_measured", "pic", 1200, 675), ("pic_off", "off_day", "pic", 1200, 675)]

if __name__ == "__main__":
    out = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(HERE, "shots")
    os.makedirs(out, exist_ok=True)
    for name, fx, view, w, h in SHOTS:
        url = "file:///" + os.path.join(HERE, "harness_share.html").replace("\\", "/") + "?m=shot&f=%s&v=%s" % (fx, view)
        profile = tempfile.mkdtemp(prefix="chr_avalon_shot_")
        subprocess.run([CH, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
                        "--virtual-time-budget=8000", "--user-data-dir=" + profile, "--window-size=%d,%d" % (w, h),
                        "--screenshot=" + os.path.join(out, name + ".png"), url], check=True, capture_output=True, timeout=120)
        print("shot", name)
