"""Browser doors for the share view (SHARE-1 S7, S8, S10, S11), headless Chrome on local files only.
    python -I tests/avalon-card/share_door.py     exit 0 = every assert holds
Run it alone on the box. It uses its own fresh profile and closes only the Chrome it started.
"""
import html, json, os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CH = os.environ.get("CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")


def main():
    url = "file:///" + os.path.join(HERE, "harness_share.html").replace("\\", "/") + "?m=door"
    profile = tempfile.mkdtemp(prefix="chr_avalon_share_")
    r = subprocess.run([CH, "--headless=new", "--disable-gpu", "--virtual-time-budget=20000", "--user-data-dir=" + profile,
                        "--window-size=700,1000", "--dump-dom", url], check=True, capture_output=True, text=True,
                       encoding="utf-8", timeout=180)
    m = json.loads(html.unescape(re.search(r'<pre id="out">(.*?)</pre>', r.stdout, re.S).group(1)))
    f, png, font, frozen = m["face"], m["png"], m["font"], m["frozen"]
    a, b, btn = f["withBtn"], f["without"], f["withBtn"]["btn"]
    checks = [
        ("S11 header height unchanged by the button", abs(a["hd"]["h"] - b["hd"]["h"]) < 0.5),
        ("S11 nothing below moves", abs(a["top"]["y"] - b["top"]["y"]) < 0.5 and abs(a["card"]["h"] - b["card"]["h"]) < 0.5),
        ("S11 button sits at the right end of the header, inside the card",
         abs((btn["x"] + btn["w"]) - (a["hd"]["x"] + a["hd"]["w"])) < 1 and btn["y"] >= a["card"]["y"] and btn["y"] + btn["h"] <= a["top"]["y"]),
        ("S8 the picture is a PNG (toDataURL did not throw)", png["isPng"]),
        ("S8 the PNG is 1200 x 675", png["size"] == {"w": 1200, "h": 675}),
        ("S8 shown at 558 x 314 (plus border)", abs(png["shown"]["w"] - 558) < 1 and abs(png["shown"]["h"] - 314) < 1),
        ("S10 'avg c/kWh' in the picture is not serif", abs(font["picture"] - font["serif"]) > 10),
        ("S10 it is the card's mono stack", abs(font["picture"] - font["mono"]) <= 1),
        ("S7 a refresh while open changes nothing", frozen["same"]),
        ("S7 week and today keep the figures the view opened with", "20.3 hours on 9.3 kWh" in frozen["weekText"]
         and frozen["todayText"] == m["view"]["text"] and "7.3 hours on 3.1 kWh" in frozen["todayText"]),
        ("S7 the week picture is a PNG too", frozen["weekPng"] == {"isPng": True, "size": {"w": 1200, "h": 675}}),
        ("S7 Back draws the new figures", "over 6 hours" in frozen["afterBack"]),
        ("copy on plain http: the whole text is selected, the button says Copied, the box is read-only again",
         m["copy"]["selected"] == m["view"]["text"] and m["copy"]["button"] == "Copied" and m["copy"]["readonly"]),
        ("copy refused: the view says how to copy by hand", m["copy"]["msg"] == "Press and hold the text to copy it."),
        ("Post to X carries the text", m["view"]["href"].startswith("https://x.com/intent/post?text=Today%20my")),
    ]
    for label, ok in checks:
        print(("ok   " if ok else "FAIL ") + label)
    bad = sum(1 for _, ok in checks if not ok)
    print("%d/%d PASS" % (len(checks) - bad, len(checks)))
    print("measured: header %s/%s px, font widths %s, copy %s" % (a["hd"]["h"], b["hd"]["h"], font, m["copy"]))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
