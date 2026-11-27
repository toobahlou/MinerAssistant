"""Light-theme door: draw the card on a WHITE page and assert it paints its own opaque dark surface.
    python -I tests/avalon-card/light_theme_door.py [fixture ...]     exit 0 = every assert holds
Asserts numbers (alpha, luminance, geometry, contrast ratio), never serialised keywords (Chrome 158 rule).
"""
import html, json, os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CH = os.environ.get("CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
MIN_RATIO = 4.5


def measure(fx, profile):
    url = "file:///" + os.path.join(HERE, "harness_light.html").replace("\\", "/") + "?f=" + fx
    r = subprocess.run([CH, "--headless=new", "--disable-gpu", "--virtual-time-budget=3000", "--user-data-dir=" + profile,
                        "--window-size=700,900", "--dump-dom", url], check=True, capture_output=True, text=True)
    return json.loads(html.unescape(re.search(r'<pre id="out">(.*?)</pre>', r.stdout, re.S).group(1)))


def main(names):
    bad = 0
    profile = tempfile.mkdtemp(prefix="chr_avalon_light_")
    for fx in names:
        m = measure(fx, profile)
        checks = [("opaque (alpha == 1)", m["bg"]["a"] == 1), ("dark (luminance < 0.05)", m["bgLum"] < 0.05),
                  ("card is 600px wide", abs(m["card"]["w"] - 600) < 1), ("has text rows to check", len(m["contrast"]) >= 3)]
        checks += [("contrast %s %r = %s" % (c["sel"], c["text"], c["ratio"]), c["ratio"] >= MIN_RATIO) for c in m["contrast"]]
        for label, ok in checks:
            print(("ok   " if ok else "FAIL ") + fx + ": " + label)
            bad += 0 if ok else 1
    print("%d failed" % bad)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["not_measured", "winter"]))
