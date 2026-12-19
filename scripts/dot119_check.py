#!/usr/bin/env python3
"""Dot candidate119 (arm64-only QA) acceptance walk on CI emulator.

Evidence-first: install result, ABI/translation state, segmented
720p screenrecord, screenshot + uiautomator dump + visible-text list
at every stop, logcat tail. Taps go through semantics bounds first,
measured-fraction fallbacks second, and every tap is logged.
No hard fail on UI misses: this run's job is evidence for human
judgement; only missing install/video artifacts are failures.
"""
import hashlib, os, re, subprocess, sys, time

PKG = "com.yulan.sonder.qa.candidate119"
OUT = sys.argv[1] if len(sys.argv) > 1 else "evidence"
APK = sys.argv[2] if len(sys.argv) > 2 else "/tmp/app.apk"
os.makedirs(OUT, exist_ok=True)
LOG = []
W = H = 0

def log(msg):
    print(msg, flush=True); LOG.append(msg)

def adb(*args, timeout=120):
    r = subprocess.run(["adb"] + list(args), capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")

def sh(cmd, timeout=60):
    return adb("shell", cmd, timeout=timeout)

def md5(p):
    return hashlib.md5(open(p, "rb").read()).hexdigest() if os.path.isfile(p) else ""

def shot(name):
    p = os.path.join(OUT, name + ".png")
    r = subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True)
    if r.stdout.startswith(b"\x89PNG"):
        open(p, "wb").write(r.stdout)
    log(f"shot {name}: {os.path.getsize(p) if os.path.isfile(p) else 0}B md5={md5(p)[:12]}")
    dump(name)
    return p

def dump(name):
    sh("uiautomator dump /sdcard/ui.xml", timeout=60)
    _, xml = adb("shell", "cat", "/sdcard/ui.xml")
    open(os.path.join(OUT, name + ".xml"), "w").write(xml)
    texts = []
    for t in re.findall(r'(?:text|content-desc)="([^"]+)"', xml):
        t = t.strip()
        if t and t not in texts:
            texts.append(t)
    open(os.path.join(OUT, name + ".texts.txt"), "w").write("\n".join(texts))
    log(f"texts {name}: {' | '.join(texts[:40])}")
    return xml, texts

def nodes(xml):
    out = []
    for chunk in xml.split("<node")[1:]:
        label = ""
        for attr in ("content-desc", "text"):
            m = re.search(attr + r'="([^"]*)"', chunk)
            if m and m.group(1).strip():
                label = m.group(1).strip(); break
        b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', chunk)
        if label and b:
            x1, y1, x2, y2 = map(int, b.groups())
            out.append((label, (x1 + x2) // 2, (y1 + y2) // 2, x2 - x1, y2 - y1))
    return out

def tap_xy(x, y, why):
    log(f"tap {why} @({x},{y})")
    sh(f"input tap {x} {y}"); time.sleep(1.6)

def tap_label(name, substrings, fallback=None, wait=2.2):
    _, xml = adb("shell", "cat", "/sdcard/ui.xml")
    cands = nodes(xml)
    for s in substrings:
        hits = [c for c in cands if s in c[0]]
        if hits:
            hits.sort(key=lambda c: c[3] * c[4])
            _, x, y, _, _ = hits[0]
            tap_xy(x, y, f"{name} label~{s}")
            time.sleep(wait); return True
    if fallback:
        tap_xy(int(W * fallback[0]), int(H * fallback[1]), f"{name} fallback")
        time.sleep(wait); return True
    log(f"tap {name}: label {substrings} NOT FOUND, skipped")
    return False

def swipe(x1, y1, x2, y2, ms=600):
    sh(f"input swipe {int(W*x1)} {int(H*y1)} {int(W*x2)} {int(H*y2)} {ms}")
    time.sleep(1.4)

def back():
    sh("input keyevent 4"); time.sleep(1.6)

class Rec:
    def __init__(self, name):
        self.name = name
        self.dev = f"/sdcard/{name}.mp4"
        self.proc = subprocess.Popen(
            ["adb", "shell", "screenrecord", "--size", "720x1280",
             "--bit-rate", "2000000", "--time-limit", "170", self.dev],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        log(f"record start {name}")
        time.sleep(1.0)
    def stop(self):
        sh("killall -2 screenrecord"); time.sleep(2.5)
        try: self.proc.wait(timeout=15)
        except Exception: self.proc.kill()
        p = os.path.join(OUT, self.name + ".mp4")
        adb("pull", self.dev, p)
        size = os.path.getsize(p) if os.path.isfile(p) else 0
        log(f"record stop {self.name}: {size}B md5={md5(p)}")
        return size

def main():
    global W, H
    _, abi = sh("getprop ro.product.cpu.abilist")
    _, abi64 = sh("getprop ro.product.cpu.abilist64")
    _, rel = sh("getprop ro.build.version.release")
    _, trans = sh("ls /system/lib64/ 2>/dev/null | grep -iE 'ndk_translation|houdini' ; "
                  "getprop ro.dalvik.vm.native.bridge; getprop ro.enable.native.bridge.exec")
    log(f"android={rel.strip()} abilist={abi.strip()} abilist64={abi64.strip()}")
    log(f"translation: {trans.strip()}")
    _, size = sh("wm size")
    m = re.search(r"(\d+)x(\d+)", size)
    W, H = (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)
    log(f"screen {W}x{H}")

    rc, out = adb("install", "-r", APK, timeout=300)
    log(f"install rc={rc}: {out.strip()[-500:]}")
    _, path = sh(f"pm path {PKG}")
    log(f"pm path: {path.strip()}")
    if PKG not in path:
        open(os.path.join(OUT, "INSTALL-FAILED.txt"), "w").write(out)
        shot("00-install-failed-home")
        return 2
    _, dump_pkg = sh(f"dumpsys package {PKG} | grep -E 'primaryCpuAbi|versionName|versionCode' | head -5")
    log(f"package: {dump_pkg.strip()}")

    # Recording self-test before the long walk (validate-then-record).
    r = Rec("seg0-record-selftest"); time.sleep(4)
    if r.stop() < 20000:
        log("RECORD SELFTEST FAILED (<20KB)")

    sh("logcat -c")
    rec = Rec("seg1-launch-invite-lock")
    t0 = time.time()
    sh(f"monkey -p {PKG} -c android.intent.category.LAUNCHER 1")
    time.sleep(6)
    log(f"launch wait done t+{time.time()-t0:.1f}s")
    shot("01-first-screen")
    tap_label("empty-bind", ["绑定"], fallback=(0.72, 0.485))
    shot("02-empty-bind-result")
    tap_label("skip-invite", ["先跳过", "跳过"], fallback=(0.28, 0.485))
    shot("03-after-skip")
    for i in range(4):
        _, texts = dump(f"03b-step{i}")
        joined = " ".join(texts)
        if any(k in joined for k in ("聊天", "conversations")) and "星瞳" in joined:
            break
        if any(k in joined for k in ("应用锁", "输入密码", "解锁", "PIN")):
            shot("04-lock")
            for d in "123456":
                if not tap_label(f"pin-{d}", [d], wait=0.5):
                    sh(f"input text {d}"); time.sleep(0.5)
            time.sleep(2); shot("05-after-pin"); continue
        if not tap_label(f"onboard-{i}", ["开始使用", "开始", "下一步", "跳过", "知道了", "进入"],
                         fallback=(0.5, 0.88)):
            break
        shot(f"03c-onboard-{i}")
    shot("06-main-entry")
    rec.stop()

    rec = Rec("seg2-chat-list-send")
    tap_label("dock-chat", ["聊天"], fallback=(0.30, 0.945))
    shot("07-chat-list")
    swipe(0.5, 0.75, 0.5, 0.35, 900); shot("08-chat-list-scrolled")
    swipe(0.5, 0.35, 0.5, 0.75, 900)
    tap_label("open-xingtong", ["星瞳"], fallback=(0.5, 0.425))
    shot("09-chat-page")
    tap_label("chat-input", ["输入", "说点什么", "消息"], fallback=(0.45, 0.945))
    sh("input text hello119test"); time.sleep(1.5)
    shot("10-chat-keyboard-typed")
    tap_label("send", ["发送"], fallback=(0.925, 0.945), wait=4)
    shot("11-after-send")
    tap_label("send-again", ["发送"], fallback=(0.925, 0.945), wait=3)
    shot("12-after-send2")
    back(); time.sleep(1); back()
    shot("13-back-to-list")
    rec.stop()

    rec = Rec("seg3-stars-discover-mine-music")
    tap_label("dock-stars", ["星辰集"], fallback=(0.50, 0.945))
    shot("14-stars")
    swipe(0.5, 0.75, 0.5, 0.35, 900); shot("15-stars-scrolled")
    tap_label("dock-discover", ["发现"], fallback=(0.68, 0.945))
    shot("16-discover")
    swipe(0.5, 0.75, 0.5, 0.35, 900); shot("17-discover-scrolled")
    swipe(0.5, 0.35, 0.5, 0.75, 900)
    tap_label("discover-unplayed", ["未播放"], wait=3)
    shot("18-discover-unplayed-result")
    tap_label("dock-mine", ["我的"], fallback=(0.86, 0.945))
    shot("19-mine")
    tap_label("mine-music", ["音乐"], fallback=(0.27, 0.44), wait=3)
    shot("20-music-entry-result")
    tap_label("music-choose-partner", ["星瞳"], wait=3)
    shot("21-music-after-choose")
    back(); shot("22-after-music-back")
    rec.stop()

    rec = Rec("seg4-settings-model-theme-permissions")
    tap_label("dock-mine2", ["我的"], fallback=(0.86, 0.945))
    tap_label("open-settings", ["设置"], fallback=(0.5, 0.72), wait=3)
    shot("23-settings")
    swipe(0.5, 0.8, 0.5, 0.4, 900); shot("24-settings-scrolled")
    swipe(0.5, 0.4, 0.5, 0.8, 900)
    tap_label("model-entry", ["线路与模型", "模型", "Provider", "API"], wait=3)
    shot("25-model-entry")
    swipe(0.5, 0.8, 0.5, 0.4, 900); shot("26-model-entry-scrolled")
    back(); shot("27-back-settings")
    back()
    tap_label("open-theme", ["主题"], fallback=(0.5, 0.79), wait=3)
    shot("28-theme")
    swipe(0.5, 0.8, 0.5, 0.4, 900); shot("29-theme-scrolled")
    back()
    tap_label("open-permissions", ["权限管理", "权限"], fallback=(0.5, 0.86), wait=3)
    shot("30-permissions")
    swipe(0.5, 0.8, 0.5, 0.4, 900); shot("31-permissions-scrolled")
    back()
    rec.stop()

    rec = Rec("seg5-round2-recheck")
    tap_label("dock-chat2", ["聊天"], fallback=(0.30, 0.945))
    shot("32-round2-chat-list")
    tap_label("dock-discover2", ["发现"], fallback=(0.68, 0.945))
    shot("33-round2-discover")
    tap_label("dock-stars2", ["星辰集"], fallback=(0.50, 0.945))
    shot("34-round2-stars")
    tap_label("dock-mine3", ["我的"], fallback=(0.86, 0.945))
    tap_label("open-settings2", ["设置"], fallback=(0.5, 0.72), wait=3)
    shot("35-round2-settings")
    rec.stop()

    _, pid = sh(f"pidof {PKG}")
    log(f"pid at end: {pid.strip()}")
    _, lc = sh("logcat -d -t 3000")
    open(os.path.join(OUT, "logcat-tail.txt"), "w").write(lc)
    fatals = [l for l in lc.splitlines()
              if re.search(r"FATAL EXCEPTION|ANR in|SIGSEGV|Fatal signal", l)]
    log(f"logcat fatal markers: {len(fatals)}")
    for l in fatals[:10]:
        log("FATAL: " + l[:300])
    open(os.path.join(OUT, "walk-log.txt"), "w").write("\n".join(LOG))
    return 0

if __name__ == "__main__":
    sys.exit(main())
