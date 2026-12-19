#!/usr/bin/env python3
"""Record each of the 12 ui-replicate works on an emulator via adb.
Low-res screenrecord (540 wide) + screenshot per work, into evidence/.
Navigation: uiautomator dump -> find exact title text -> tap its centre;
scroll the list when a title is not yet visible. Back key returns to list.
Gestures are per-work real taps/drags/long-presses on each control
(fractions of screen w/h), so interaction motion is actually evidenced;
works with an in-page auto-demo also play it during the recording.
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

# Per-work gesture scripts: (kind, x1, y1, x2, y2, ms, wait_after_s)
# kind: tap / drag (swipe) / hold (same-point swipe = long press).
# Coordinates are fractions of screen width/height (Nexus 6 profile).
GESTURES = {
    "guanmo-ferrofluid-switch": [
        ("tap", 0.50, 0.42, None, None, 0, 2.2),   # dark -> light
        ("tap", 0.50, 0.42, None, None, 0, 2.2),   # light -> dark
    ],
    "guanmo-flux": [
        ("tap", 0.25, 0.36, None, None, 0, 1.6),   # 01 Liquid Switch
        ("tap", 0.25, 0.36, None, None, 0, 1.4),
        ("tap", 0.62, 0.36, None, None, 0, 1.4),   # 02 Lens Tabs -> home
        ("tap", 0.88, 0.36, None, None, 0, 1.4),   # 02 Lens Tabs -> heart
        ("drag", 0.36, 0.68, 0.16, 0.70, 700, 1.2),  # 03 Elastic Slider drag left
        ("drag", 0.16, 0.70, 0.40, 0.66, 700, 1.6),  # 03 drag right + release bounce
        ("hold", 0.75, 0.68, None, None, 1900, 1.6),  # 04 Hold to Unlock long press
        ("tap", 0.75, 0.68, None, None, 0, 1.2),   # reset unlock
    ],
    "guanmo-black-coal": [
        ("tap", 0.56, 0.44, None, None, 0, 1.8),   # poke coal -> jump + hearts
        ("tap", 0.20, 0.83, None, None, 0, 2.4),   # 喂它吃星星
        ("tap", 0.50, 0.83, None, None, 0, 1.8),   # 陪它玩
        ("tap", 0.80, 0.83, None, None, 0, 2.0),   # 哄它睡
        ("tap", 0.80, 0.83, None, None, 0, 1.2),   # 叫醒它
    ],
    "guanmo-ui-moments": [
        ("tap", 0.27, 0.24, None, None, 0, 1.3),   # Ink Switch
        ("tap", 0.73, 0.24, None, None, 0, 1.3),   # Breath Orb pause
        ("tap", 0.73, 0.24, None, None, 0, 1.0),   # Breath Orb resume
        ("drag", 0.27, 0.44, 0.27, 0.52, 600, 1.4),  # Elastic String pull + release
        ("tap", 0.73, 0.44, None, None, 0, 1.3),   # Jelly Cube
        ("tap", 0.27, 0.64, None, None, 0, 1.4),   # Paper Plane send
        ("tap", 0.73, 0.64, None, None, 0, 2.0),   # Download Ring
        ("drag", 0.50, 0.78, 0.50, 0.30, 500, 1.2),  # scroll to last row
        ("tap", 0.24, 0.78, None, None, 0, 1.4),   # Like Burst
        ("drag", 0.60, 0.78, 0.90, 0.78, 800, 1.4),  # Scrub Wave drag
    ],
}
# Recording length per work (s): gesture scripts + auto-demo need room.
DURATIONS = {
    "guanmo-ferrofluid-switch": 12,
    "guanmo-flux": 20,
    "guanmo-black-coal": 16,
    "guanmo-ui-moments": 22,
}

def run_gestures(wid, w, h):
    script = GESTURES.get(wid)
    if not script:
        # Generic fallback: NO swipes. r2 root cause: generic swipe-up
        # triggered immersive "Viewing full screen / Got it" overlay,
        # which then blocked uiautomator title search for works 2-12.
        # Auto-demo plays by itself; one centre tap only.
        time.sleep(3)
        sh(f"input tap {w//2} {h//2}")
        time.sleep(4)
        return
    for kind, x1, y1, x2, y2, ms, wait in script:
        px, py = int(w * x1), int(h * y1)
        if kind == "tap":
            sh(f"input tap {px} {py}")
        elif kind == "hold":
            sh(f"input swipe {px} {py} {px} {py} {ms}")
        else:  # drag
            sh(f"input swipe {px} {py} {int(w * x2)} {int(h * y2)} {ms}")
        print(f"  gesture {wid} {kind} ({x1},{y1})", flush=True)
        time.sleep(wait)

def screen_size():
    r = sh("wm size")
    m = re.search(r"(\d+)x(\d+)", r.stdout or "")
    return (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)

def dismiss_overlay():
    """Tap 'Got it' on immersive fullscreen hint if present."""
    for _ in range(3):
        xml = dump()
        pos = find_title(xml, "Got it")
        if not pos:
            return
        print("dismiss fullscreen overlay", flush=True)
        sh(f"input tap {pos[0]} {pos[1]}")
        time.sleep(1.5)

def relaunch():
    sh(f"am force-stop {PKG}")
    time.sleep(1)
    sh(f"am start -n {PKG}/.MainActivity")
    time.sleep(3)
    dismiss_overlay()

def main():
    os.makedirs(OUT, exist_ok=True)
    w, h = screen_size()
    print(f"device screen {w}x{h}", flush=True)
    print(sh("getprop ro.product.model").stdout.strip(),
          sh("getprop ro.build.version.sdk").stdout.strip(), flush=True)
    relaunch()
    rec_w = 540
    rec_h = int(h * rec_w / w) // 2 * 2
    report = []
    for wid, title in WORKS:
        relaunch()  # deterministic list state per work, no back/scroll drift
        pos = None
        for attempt in range(8):
            pos = find_title(dump(), title)
            if pos:
                break
            sh(f"input swipe {w//2} {int(h*0.8)} {w//2} {int(h*0.35)} 400")
            time.sleep(1.2)
        if not pos:
            print(f"MISS {wid} title not found", flush=True)
            with open(os.path.join(OUT, f"{wid}-miss.xml"), "w") as f:
                f.write(dump())
            with open(os.path.join(OUT, f"{wid}-miss.png"), "wb") as f:
                f.write(subprocess.run(["adb", "exec-out", "screencap", "-p"],
                                       capture_output=True).stdout)
            report.append(f"{wid} MISS")
            continue
        sh(f"input tap {pos[0]} {pos[1]}")
        time.sleep(2.5)
        # Record low-res while running the per-work gesture script
        # (real taps/drags/long-presses per control) + in-page auto-demo.
        dur = DURATIONS.get(wid, 10)
        rec = subprocess.Popen(
            ["adb", "shell", "screenrecord", "--size", f"{rec_w}x{rec_h}",
             "--bit-rate", "1500000", "--time-limit", str(dur), f"/sdcard/{wid}.mp4"])
        time.sleep(1.5)
        run_gestures(wid, w, h)
        rec.wait(timeout=dur + 30)
        time.sleep(1)
        adb("pull", f"/sdcard/{wid}.mp4", os.path.join(OUT, f"{wid}.mp4"))
        with open(os.path.join(OUT, f"{wid}.png"), "wb") as f:
            f.write(subprocess.run(["adb", "exec-out", "screencap", "-p"],
                                   capture_output=True).stdout)
        size = os.path.getsize(os.path.join(OUT, f"{wid}.mp4")) \
            if os.path.exists(os.path.join(OUT, f"{wid}.mp4")) else 0
        print(f"OK {wid} mp4={size}B", flush=True)
        report.append(f"{wid} OK mp4={size}B")
        dismiss_overlay()  # next iteration relaunches anyway
    with open(os.path.join(OUT, "report.txt"), "w") as f:
        f.write("\n".join(report) + "\n")
    ok = sum(1 for r in report if " OK " in r)
    print(f"recorded {ok}/{len(WORKS)}", flush=True)
    return 0 if ok == len(WORKS) else 1

if __name__ == "__main__":
    sys.exit(main())
