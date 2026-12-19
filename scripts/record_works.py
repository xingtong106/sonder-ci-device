#!/usr/bin/env python3
"""Record each of the 12 ui-replicate works on an emulator via adb.
Low-res screenrecord (540 wide) + screenshot per work, into evidence/.
Navigation: uiautomator dump -> find exact title text -> tap its centre;
scroll the list when a title is not yet visible. Back key returns to list.
"""
import os, re, subprocess, sys, time, xml.etree.ElementTree as ET

PKG = "com.yulan.uireplicate"
OUT = sys.argv[1] if len(sys.argv) > 1 else "evidence"
WORKS = [
    ("axia-01-ai-input", "01 AI 输入框图标形变"),
    ("axia-02-recap", "02 Recap 弧形时间线"),
    ("axia-03-status-menu", "03 状态菜单 + 底栏"),
    ("axia-04-wabi", "04 Wabi 液态玻璃球 onboarding"),
    ("axia-05-select-pill", "05 Select 胶囊 gooey 分裂"),
    ("axia-06-liquid-ring", "06 液态环快充锁屏"),
    ("axia-delete-toolbar", "07 胶囊工具栏红色删除"),
    ("guanmo-aurora-player", "极光玻璃音乐播放器 Atmosphere/Forest"),
    ("guanmo-ferrofluid-switch", "暗模式磁流体开关"),
    ("guanmo-flux", "Flux 液态玻璃四控件"),
    ("guanmo-black-coal", "黑煤球 UI"),
    ("guanmo-ui-moments", "UI Moments 代表件"),
]

def adb(*a, timeout=60):
    return subprocess.run(["adb", *a], capture_output=True, text=True, timeout=timeout)

def sh(cmd, timeout=60):
    return adb("shell", cmd, timeout=timeout)

def dump():
    sh("uiautomator dump /sdcard/ui.xml")
    r = adb("exec-out", "cat", "/sdcard/ui.xml")
    return r.stdout or ""

def find_title(xml, title):
    try:
        root = ET.fromstring(xml)
    except Exception:
        return None
    for node in root.iter("node"):
        if node.get("text") == title:
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
            if m:
                x1, y1, x2, y2 = map(int, m.groups())
                return ((x1 + x2) // 2, (y1 + y2) // 2)
    return None

def screen_size():
    r = sh("wm size")
    m = re.search(r"(\d+)x(\d+)", r.stdout or "")
    return (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)

def main():
    os.makedirs(OUT, exist_ok=True)
    w, h = screen_size()
    print(f"device screen {w}x{h}", flush=True)
    print(sh("getprop ro.product.model").stdout.strip(),
          sh("getprop ro.build.version.sdk").stdout.strip(), flush=True)
    sh(f"monkey -p {PKG} -c android.intent.category.LAUNCHER 1")
    time.sleep(4)
    rec_w = 540
    rec_h = int(h * rec_w / w) // 2 * 2
    report = []
    for wid, title in WORKS:
        pos = None
        for attempt in range(8):
            pos = find_title(dump(), title)
            if pos:
                break
            sh(f"input swipe {w//2} {int(h*0.8)} {w//2} {int(h*0.35)} 400")
            time.sleep(1.2)
        if not pos:
            print(f"MISS {wid} title not found", flush=True)
            report.append(f"{wid} MISS")
            continue
        sh(f"input tap {pos[0]} {pos[1]}")
        time.sleep(2.5)
        # record 10s low-res while poking: centre tap + two swipes
        rec = subprocess.Popen(
            ["adb", "shell", "screenrecord", "--size", f"{rec_w}x{rec_h}",
             "--bit-rate", "1500000", "--time-limit", "10", f"/sdcard/{wid}.mp4"])
        time.sleep(2)
        sh(f"input tap {w//2} {h//2}")
        time.sleep(2)
        sh(f"input swipe {int(w*0.7)} {h//2} {int(w*0.3)} {h//2} 500")
        time.sleep(2)
        sh(f"input swipe {w//2} {int(h*0.65)} {w//2} {int(h*0.4)} 500")
        rec.wait(timeout=30)
        time.sleep(1)
        adb("pull", f"/sdcard/{wid}.mp4", os.path.join(OUT, f"{wid}.mp4"))
        with open(os.path.join(OUT, f"{wid}.png"), "wb") as f:
            f.write(subprocess.run(["adb", "exec-out", "screencap", "-p"],
                                   capture_output=True).stdout)
        size = os.path.getsize(os.path.join(OUT, f"{wid}.mp4")) \
            if os.path.exists(os.path.join(OUT, f"{wid}.mp4")) else 0
        print(f"OK {wid} mp4={size}B", flush=True)
        report.append(f"{wid} OK mp4={size}B")
        sh("input keyevent 4")  # back to list
        time.sleep(1.5)
        # scroll back to top for deterministic next search
        for _ in range(4):
            sh(f"input swipe {w//2} {int(h*0.3)} {w//2} {int(h*0.85)} 300")
        time.sleep(1)
    with open(os.path.join(OUT, "report.txt"), "w") as f:
        f.write("\n".join(report) + "\n")
    ok = sum(1 for r in report if " OK " in r)
    print(f"recorded {ok}/{len(WORKS)}", flush=True)
    return 0 if ok == len(WORKS) else 1

if __name__ == "__main__":
    sys.exit(main())
