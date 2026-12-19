#!/usr/bin/env python3
"""Sonder 星瞳版 universal (arm64+x86_64) acceptance walk on CI emulator.

Evidence-first, but NOT evidence-only: run 50461164355 proved the old
script could report success while every tap landed on the launcher
(monkey launch was never verified, label misses fell back to blind
coordinates, and the exit code was always 0).

Hard rules now:
- After launch, poll dumpsys focus/resumed-activity + pidof until the
  foreground package is PKG; if it never is, FAIL and abort before
  any tap. Same foreground check before/after every tap, swipe,
  back and text input, and logged at every screenshot.
- Taps go through semantics bounds only. There are no coordinate
  fallbacks: a required label that is not found is recorded as FAIL
  (state-dependent steps are explicitly optional) and the final
  exit code is non-zero if any FAIL was recorded.
- Full logcat is captured from before launch (cleared first) to the
  end/abort, not just a tail; logcat-tail.txt is derived from it.
- System ANR/crash dialogs are dismissed before every step (run
  50489145552: "Pixel Launcher isn't responding" covered the invite
  page for the whole walk; foreground checks still passed because
  Sonder stayed resumed underneath, and all 26 FAILs were the
  dialog, not the app). Detection is by dialog title text in a UI
  dump; first tap Wait and let it recover, if the same dialog is
  back (or Wait is absent) tap Close app. A dialog naming Sonder
  itself is a real app ANR/crash and is recorded as FAIL.
"""
import hashlib, os, re, subprocess, sys, time, traceback

PKG = "com.yulan.sonder.xingtong"
OUT = sys.argv[1] if len(sys.argv) > 1 else "evidence"
APK = sys.argv[2] if len(sys.argv) > 2 else "/tmp/app.apk"
os.makedirs(OUT, exist_ok=True)
LOG = []
FAILURES = []
W = H = 0
EXPECT_APP = False          # True once launch has been attempted
CURRENT_REC = None
LOGCAT_PROC = None
LOGCAT_FILE = None
FINALIZED = False
LAST_DIALOG_CHECK = 0.0     # monotonic ts of last clean dialog check
LAST_ANR_TITLE = ""         # dialog we last tapped Wait on
LAST_ANR_WAIT_TS = 0.0
OURS_ANR_REPORTED = False


class WalkAbort(Exception):
    """App is not in the foreground; continuing would tap other apps."""


def log(msg):
    print(msg, flush=True)
    LOG.append(msg)


def fail(msg):
    log("FAIL: " + msg)
    FAILURES.append(msg)


def adb(*args, timeout=120):
    r = subprocess.run(["adb"] + list(args), capture_output=True,
                       text=True, timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def sh(cmd, timeout=60):
    return adb("shell", cmd, timeout=timeout)


def md5(p):
    return hashlib.md5(open(p, "rb").read()).hexdigest() if os.path.isfile(p) else ""


# ---------------------------------------------------------------- foreground
def foreground():
    """Return (in_foreground, pid, focus_lines) for PKG."""
    _, win = sh("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'")
    _, act = sh("dumpsys activity activities | "
                "grep -E 'topResumedActivity|mResumedActivity|ResumedActivity:' | head -5")
    _, pid = sh(f"pidof {PKG}")
    lines = [l.strip() for l in (win + "\n" + act).splitlines() if l.strip()]
    # mFocusedApp / topResumedActivity name the resumed app even when a
    # keyboard or permission window holds mCurrentFocus, so PKG on any
    # of these lines means the app is foreground; PKG merely existing
    # in the back stack does not appear on any of them.
    in_fg = any(PKG in l for l in lines)
    return in_fg, pid.strip(), lines


def require_foreground(step, timeout=0):
    """Abort the walk unless PKG is foreground with a live pid.

    A system ANR dialog can cover the app while it stays resumed
    underneath (run 50489145552), so foreground alone is not
    enough: clear any system dialog first, every step.
    """
    dismiss_system_dialogs(step)
    deadline = time.time() + timeout
    while True:
        in_fg, pid, lines = foreground()
        if in_fg and pid:
            log(f"foreground ok [{step}]: {PKG} pid={pid}")
            return pid
        if time.time() >= deadline:
            break
        dismiss_system_dialogs(step + "-retry", force=True)
        time.sleep(2)
    fail(f"[{step}] {PKG} not foreground (pid={pid or 'none'}); "
         f"focus={lines}")
    shot(f"FAIL-not-foreground-{step}", check_fg=False)
    raise WalkAbort(step)


def relaunch(step):
    log(f"relaunching {PKG} after [{step}]")
    rc, out = sh(f"monkey -p {PKG} -c android.intent.category.LAUNCHER 1")
    log(f"monkey relaunch rc={rc}: {out.strip()[-300:]}")
    require_foreground(step + "-relaunch", timeout=30)


# ---------------------------------------------------------------- evidence
def shot(name, check_fg=True):
    if EXPECT_APP and check_fg:
        dismiss_system_dialogs("shot-" + name)
    p = os.path.join(OUT, name + ".png")
    r = subprocess.run(["adb", "exec-out", "screencap", "-p"],
                       capture_output=True)
    if r.stdout.startswith(b"\x89PNG"):
        open(p, "wb").write(r.stdout)
    log(f"shot {name}: {os.path.getsize(p) if os.path.isfile(p) else 0}B "
        f"md5={md5(p)[:12]}")
    if EXPECT_APP and check_fg:
        in_fg, pid, lines = foreground()
        log(f"foreground at {name}: in_fg={in_fg} pid={pid or 'none'}")
        if not (in_fg and pid):
            fail(f"shot {name}: app not foreground (pid={pid or 'none'}); "
                 f"focus={lines}")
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
                label = m.group(1).strip()
                break
        b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', chunk)
        if label and b:
            x1, y1, x2, y2 = map(int, b.groups())
            out.append((label, (x1 + x2) // 2, (y1 + y2) // 2,
                        x2 - x1, y2 - y1))
    return out


# ------------------------------------------------------- system dialogs
ANR_TITLE = re.compile(
    r"isn't responding|is not responding|has stopped|keeps stopping"
    r"|无响应|已停止运行|反复停止", re.I)
WAIT_BUTTONS = ("Wait", "等待")
CLOSE_BUTTONS = ("Close app", "Close", "OK", "关闭应用", "关闭", "确定")


def ui_dump_raw():
    sh("uiautomator dump /sdcard/ui-dialog.xml", timeout=60)
    _, xml = adb("shell", "cat", "/sdcard/ui-dialog.xml")
    return xml


def find_system_dialog(xml):
    """Return (title, candidates) if a system ANR/crash dialog is up."""
    cands = nodes(xml)
    for label, *_ in cands:
        if ANR_TITLE.search(label):
            return label, cands
    return None, cands


def dismiss_system_dialogs(step, max_rounds=4, force=False):
    """Clear Pixel Launcher-style ANR dialogs; True when screen is clean.

    First sighting: tap Wait, give it time to recover. Same dialog
    back within 3 minutes (Wait did not fix it), or no Wait button:
    tap Close app. After a Close that took Sonder down with it,
    relaunch and re-verify foreground. Bounded rounds; a dialog
    that survives all of them is a FAIL, never silently walked past.
    """
    global LAST_DIALOG_CHECK, LAST_ANR_TITLE, LAST_ANR_WAIT_TS
    global OURS_ANR_REPORTED
    if not force and time.monotonic() - LAST_DIALOG_CHECK < 2.5:
        return True
    for rnd in range(max_rounds):
        title, cands = find_system_dialog(ui_dump_raw())
        if title is None:
            LAST_DIALOG_CHECK = time.monotonic()
            if rnd:
                log(f"system dialog cleared [{step}] after {rnd} tap(s)")
                if EXPECT_APP:
                    in_fg, pid, _ = foreground()
                    if not (in_fg and pid):
                        log(f"app not foreground after dialog [{step}] "
                            f"(pid={pid or 'none'}); relaunching")
                        relaunch(step + "-after-dialog")
            return True
        labels = [c[0] for c in cands]
        log(f"system dialog [{step}] round={rnd}: {title!r} "
            f"buttons={[l for l in labels if l in WAIT_BUTTONS + CLOSE_BUTTONS]}")
        if ("Sonder" in title or PKG in title) and not OURS_ANR_REPORTED:
            OURS_ANR_REPORTED = True
            fail(f"[{step}] Sonder itself ANR/crashed: {title!r}")
        wait_btn = next((c for c in cands if c[0] in WAIT_BUTTONS), None)
        close_btn = next((c for c in cands if c[0] in CLOSE_BUTTONS), None)
        waited_recently = (title == LAST_ANR_TITLE
                           and time.monotonic() - LAST_ANR_WAIT_TS < 180)
        if wait_btn and not waited_recently and rnd == 0:
            btn, action = wait_btn, "Wait"
            LAST_ANR_TITLE, LAST_ANR_WAIT_TS = title, time.monotonic()
        elif close_btn:
            btn, action = close_btn, "Close app"
            LAST_ANR_TITLE = ""
        elif wait_btn:
            btn, action = wait_btn, "Wait"
            LAST_ANR_TITLE, LAST_ANR_WAIT_TS = title, time.monotonic()
        else:
            log(f"system dialog [{step}]: no Wait/Close button in "
                f"{labels[:10]}; waiting for it to clear")
            time.sleep(3)
            continue
        log(f"tap {action} for system dialog [{step}] @({btn[1]},{btn[2]})")
        sh(f"input tap {btn[1]} {btn[2]}")
        time.sleep(5 if action == "Wait" else 3)
    title, _ = find_system_dialog(ui_dump_raw())
    if title is None:
        LAST_DIALOG_CHECK = time.monotonic()
        log(f"system dialog cleared [{step}] after {max_rounds} tap(s)")
        return True
    fail(f"[{step}] system dialog persists after {max_rounds} "
         f"dismissals: {title!r}")
    return False


# ---------------------------------------------------------------- actions
def tap_xy(x, y, why):
    require_foreground("tap-" + why)
    log(f"tap {why} @({x},{y})")
    sh(f"input tap {x} {y}")
    time.sleep(1.6)


def tap_label(name, substrings, wait=2.2, required=True, quiet=False):
    """Tap by semantics label only; no coordinate fallback, ever."""
    require_foreground(name + "-before")
    xml, _ = dump("pre-" + name)
    if find_system_dialog(xml)[0] is not None:
        # Dialog landed between the foreground check and this dump:
        # clear it and re-dump instead of failing every label.
        dismiss_system_dialogs(name + "-pre-dump", force=True)
        xml, _ = dump("pre-" + name)
    cands = nodes(xml)
    for s in substrings:
        hits = [c for c in cands if c[0] == s] or \
               [c for c in cands if s in c[0]]
        if hits:
            hits.sort(key=lambda c: c[3] * c[4])
            _, x, y, _, _ = hits[0]
            tap_xy(x, y, f"{name} label~{s}")
            time.sleep(wait)
            require_foreground(name + "-after", timeout=5)
            return True
    msg = f"tap {name}: label {substrings} NOT FOUND (no fallback tap)"
    if required:
        fail(msg)
    elif not quiet:
        log("OPTIONAL " + msg)
    return False


def tap_label_scroll(name, substrings, wait=2.2, required=True, swipes=3):
    """Label tap, scrolling the (verified-foreground) page to find it."""
    for i in range(swipes + 1):
        if tap_label(name, substrings, wait=wait, required=False, quiet=True):
            return True
        if i < swipes:
            swipe(0.5, 0.8, 0.5, 0.4, 900)
            shot(f"{name}-scroll{i}")
    msg = f"tap {name}: label {substrings} NOT FOUND after {swipes} scrolls"
    if required:
        fail(msg)
    else:
        log("OPTIONAL " + msg)
    return False


def swipe(x1, y1, x2, y2, ms=600):
    require_foreground("swipe")
    sh(f"input swipe {int(W*x1)} {int(H*y1)} {int(W*x2)} {int(H*y2)} {ms}")
    time.sleep(1.4)
    require_foreground("swipe-after", timeout=5)


def at_root(step):
    """Root pages show the 4-entry dock; back there exits the app
    (run 50487582876: chat-back/music-back left to launcher)."""
    _, texts = dump("pre-" + step)
    dock = [k for k in ("聊天", "星辰集", "发现", "我的")
            if any(t.strip() == k for t in texts)]
    return len(dock) >= 3


def back(step="back"):
    require_foreground(step + "-before")
    if at_root(step):
        log(f"back [{step}] skipped: already at root (dock visible), "
            f"back would exit the app")
        return True
    sh("input keyevent 4")
    time.sleep(1.6)
    in_fg, pid, lines = foreground()
    if in_fg and pid:
        log(f"foreground ok [{step}-after]: {PKG} pid={pid}")
        return True
    # Backing out to the launcher (or a crash on back) must not turn
    # into blind taps on other apps: record it, relaunch, re-verify.
    fail(f"[{step}] back left the app (pid={pid or 'none'}); focus={lines}")
    relaunch(step)
    return False


def input_text(text, step):
    require_foreground(step + "-before")
    sh(f"input text {text}")
    time.sleep(1.5)
    require_foreground(step + "-after", timeout=5)


class Rec:
    def __init__(self, name):
        global CURRENT_REC
        self.name = name
        self.dev = f"/sdcard/{name}.mp4"
        self.proc = subprocess.Popen(
            ["adb", "shell", "screenrecord", "--size", "720x1280",
             "--bit-rate", "2000000", "--time-limit", "170", self.dev],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        CURRENT_REC = self
        log(f"record start {name}")
        time.sleep(1.0)

    def stop(self):
        global CURRENT_REC
        if CURRENT_REC is self:
            CURRENT_REC = None
        sh("killall -2 screenrecord")
        time.sleep(2.5)
        try:
            self.proc.wait(timeout=15)
        except Exception:
            self.proc.kill()
        p = os.path.join(OUT, self.name + ".mp4")
        adb("pull", self.dev, p)
        size = os.path.getsize(p) if os.path.isfile(p) else 0
        log(f"record stop {self.name}: {size}B md5={md5(p)}")
        if size < 20000:
            fail(f"recording {self.name} too small: {size}B")
        return size


# ---------------------------------------------------------------- logcat
def start_logcat():
    """Clear, then capture the whole run from before launch."""
    global LOGCAT_PROC, LOGCAT_FILE
    sh("logcat -c")
    LOGCAT_FILE = open(os.path.join(OUT, "logcat-full.txt"), "w")
    LOGCAT_PROC = subprocess.Popen(
        ["adb", "logcat", "-v", "threadtime"],
        stdout=LOGCAT_FILE, stderr=subprocess.STDOUT)
    log("logcat full capture started (cleared before launch)")


def stop_logcat():
    global LOGCAT_PROC, LOGCAT_FILE
    if LOGCAT_PROC is not None:
        LOGCAT_PROC.terminate()
        try:
            LOGCAT_PROC.wait(timeout=10)
        except Exception:
            LOGCAT_PROC.kill()
        LOGCAT_PROC = None
    if LOGCAT_FILE is not None:
        LOGCAT_FILE.close()
        LOGCAT_FILE = None
    full = os.path.join(OUT, "logcat-full.txt")
    lines = []
    if os.path.isfile(full):
        lines = open(full, errors="replace").read().splitlines()
    open(os.path.join(OUT, "logcat-tail.txt"), "w").write(
        "\n".join(lines[-3000:]))
    log(f"logcat full: {len(lines)} lines "
        f"({os.path.getsize(full) if os.path.isfile(full) else 0}B)")
    fatals = [l for l in lines
              if re.search(r"FATAL EXCEPTION|ANR in|SIGSEGV|Fatal signal", l)]
    log(f"logcat fatal markers: {len(fatals)}")
    for l in fatals[:10]:
        log("FATAL: " + l[:300])
    ours = [l for l in fatals if PKG in l] + \
           [l for l in lines if f"Process: {PKG}" in l]
    if ours:
        fail(f"logcat shows crash of {PKG}: {ours[0][:300]}")


def finalize(code):
    global FINALIZED
    if FINALIZED:
        return code
    FINALIZED = True
    try:
        if CURRENT_REC is not None:
            CURRENT_REC.stop()
    except Exception:
        log("finalize: stopping recording failed\n" + traceback.format_exc())
    try:
        stop_logcat()
    except Exception:
        log("finalize: stopping logcat failed\n" + traceback.format_exc())
    if code == 0 and FAILURES:
        code = 1
    result = "PASS" if code == 0 and not FAILURES else "FAIL"
    log(f"RESULT: {result} exit={code} failures={len(FAILURES)}")
    open(os.path.join(OUT, "FAILURES.txt"), "w").write(
        "\n".join(FAILURES) + ("\n" if FAILURES else ""))
    open(os.path.join(OUT, "RESULT.txt"), "w").write(
        f"{result}\nexit={code}\nfailures={len(FAILURES)}\n")
    open(os.path.join(OUT, "walk-log.txt"), "w").write("\n".join(LOG))
    return code


# ---------------------------------------------------------------- walk
def walk():
    global W, H, EXPECT_APP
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
    if rc != 0 or PKG not in path:
        fail(f"install failed rc={rc}")
        open(os.path.join(OUT, "INSTALL-FAILED.txt"), "w").write(out)
        shot("00-install-failed-home", check_fg=False)
        return 2
    _, dump_pkg = sh(f"dumpsys package {PKG} | grep -E 'primaryCpuAbi|versionName|versionCode' | head -5")
    log(f"package: {dump_pkg.strip()}")

    # Recording self-test before the long walk (validate-then-record).
    r = Rec("seg0-record-selftest")
    time.sleep(4)
    r.stop()  # stop() records FAIL if the clip is implausibly small

    start_logcat()
    rec = Rec("seg1-launch-invite-lock")
    EXPECT_APP = True
    t0 = time.time()
    rc, out = sh(f"monkey -p {PKG} -c android.intent.category.LAUNCHER 1")
    log(f"monkey launch rc={rc}: {out.strip()[-500:]}")
    if rc != 0:
        fail(f"monkey launch rc={rc}")
    # The 50461164355 lesson: never tap anything until the app is
    # verifiably foreground with a live pid.
    require_foreground("launch", timeout=30)
    log(f"launch verified t+{time.time()-t0:.1f}s")
    shot("01-first-screen")
    if tap_label("empty-bind", ["绑定"], required=False):
        _, texts = dump("02-empty-bind-result")
        joined = " ".join(texts)
        if not any(k in joined for k in ("先填", "邀请码", "不能为空", "请输入")):
            fail(f"empty invite code gave no explicit feedback; texts={texts[:20]}")
    shot("02-empty-bind-result")
    tap_label("skip-invite", ["先跳过", "跳过"], required=False)
    shot("03-after-skip")
    for i in range(4):
        require_foreground(f"onboard-step{i}")
        _, texts = dump(f"03b-step{i}")
        joined = " ".join(texts)
        # 0.5.28 chat list is a true empty state (seed sessions gone):
        # "还没有人走进来 / 查看演示会话 / 问 AI", no 星瞳 session.
        if any(k in joined for k in ("聊天", "conversations")) and \
                any(k in joined for k in ("还没有人走进来", "查看演示会话",
                                          "星辰集", "星瞳")):
            break
        if any(k in joined for k in ("应用锁", "输入密码", "解锁", "PIN")):
            fail("new install shows app-lock/PIN screen; lock must default OFF with no default PIN")
            shot("04-lock")
            for d in "123456":
                if not tap_label(f"pin-{d}", [d], wait=0.5):
                    raise WalkAbort(f"pin-{d} label not found; cannot unlock")
            time.sleep(2)
            require_foreground("after-pin", timeout=10)
            shot("05-after-pin")
            continue
        if not tap_label(f"onboard-{i}",
                         ["开始使用", "开始", "下一步", "跳过", "知道了", "进入"],
                         required=False):
            break
        shot(f"03c-onboard-{i}")
    require_foreground("main-entry", timeout=10)
    shot("06-main-entry")
    _, texts = dump("06-main-entry")
    dock = [k for k in ("聊天", "星辰集", "发现", "我的")
            if any(k in t for t in texts)]
    if len(dock) < 2 and not ("聊天" in " ".join(texts)
                              and any(k in " ".join(texts) for k in
                                      ("还没有人走进来", "查看演示会话",
                                       "星瞳"))):
        fail(f"main entry not reached; dock labels found={dock}, "
             f"texts={texts[:20]}")
    rec.stop()

    rec = Rec("seg2-chat-list-send")
    tap_label("dock-chat", ["聊天"])
    shot("07-chat-list")
    swipe(0.5, 0.75, 0.5, 0.35, 900)
    shot("08-chat-list-scrolled")
    swipe(0.5, 0.35, 0.5, 0.75, 900)
    # Empty state: enter via 查看演示会话 (0.5.28 expectation); fall
    # back to a real 星瞳 session if one exists. Demo entry may land
    # on a demo list first, so tap 星瞳 once more if no input yet.
    if not tap_label("open-demo", ["查看演示会话"], required=False):
        tap_label_scroll("open-xingtong", ["星瞳"])
    shot("09-chat-page")
    _, texts = dump("09-chat-page")
    if not any(k in " ".join(texts) for k in ("输入", "说点什么", "发送")):
        tap_label_scroll("open-demo-xingtong", ["星瞳"], required=False)
        shot("09b-chat-page")
    if tap_label("chat-input", ["输入", "说点什么", "消息"]):
        input_text("hi", "chat-input-text")
    shot("10-chat-keyboard-typed")
    tap_label("send", ["发送"], wait=4)
    shot("11-after-send")
    _, texts = dump("11-after-send")
    joined = " ".join(texts)
    if not any(k in joined for k in ("hi", "发送中", "失败", "重试", "未配置", "线路")):
        fail(f"send gave no visible feedback; texts={texts[:20]}")
    # Second send tap per checklist; the button may legitimately be
    # gone after a successful send, so absence is noted, not failed.
    tap_label("send-again", ["发送"], wait=3, required=False)
    shot("12-after-send2")
    back("chat-back-1")
    back("chat-back-2")
    shot("13-back-to-list")
    rec.stop()

    rec = Rec("seg3-stars-discover-mine-music")
    tap_label("dock-stars", ["星辰集"])
    shot("14-stars")
    swipe(0.5, 0.75, 0.5, 0.35, 900)
    shot("15-stars-scrolled")
    tap_label("dock-discover", ["发现"])
    shot("16-discover")
    _, texts = dump("16-discover")
    menus = sum(1 for t in texts if t.strip() in ("Menu", "≡", "菜单"))
    if menus > 1:
        fail(f"discover shows {menus} Menu entries, expected single Menu")
    swipe(0.5, 0.75, 0.5, 0.35, 900)
    shot("17-discover-scrolled")
    swipe(0.5, 0.35, 0.5, 0.75, 900)
    tap_label_scroll("discover-unplayed", ["未播放"], wait=3)
    shot("18-discover-unplayed-result")
    tap_label("dock-mine", ["我的"])
    shot("19-mine")
    tap_label_scroll("mine-music", ["音乐"], wait=3)
    shot("20-music-entry-result")
    tap_label_scroll("music-choose-partner", ["星瞳"], wait=3)
    shot("21-music-after-choose")
    back("music-back")
    shot("22-after-music-back")
    rec.stop()

    # 动态/信件/工具三页 (run1 never entered; scroll under recording
    # so frame review can check ghosting/flash/jank).
    rec = Rec("seg3b-dynamic-letters-tools")
    tap_label("dock-discover3", ["发现"])
    tap_label_scroll("open-dynamic", ["动态&#10;", "看动态", "动态"],
                     wait=3)
    shot("22b-dynamic")
    swipe(0.5, 0.75, 0.5, 0.35, 900)
    shot("22c-dynamic-scrolled")
    swipe(0.5, 0.75, 0.5, 0.35, 900)
    shot("22d-dynamic-scrolled2")
    back("dynamic-back")
    tap_label("dock-discover4", ["发现"], required=False)
    tap_label_scroll("open-letters", ["信件"], wait=3)
    shot("22e-letters")
    swipe(0.5, 0.75, 0.5, 0.35, 900)
    shot("22f-letters-scrolled")
    swipe(0.5, 0.75, 0.5, 0.35, 900)
    shot("22g-letters-scrolled2")
    back("letters-back")
    tap_label("dock-mine-tools", ["我的"], required=False)
    tap_label_scroll("open-tools", ["工具"], wait=3)
    shot("22h-tools")
    swipe(0.5, 0.75, 0.5, 0.35, 900)
    shot("22i-tools-scrolled")
    swipe(0.5, 0.75, 0.5, 0.35, 900)
    shot("22j-tools-scrolled2")
    back("tools-back")
    shot("22k-after-tools-back")
    rec.stop()

    rec = Rec("seg4-settings-model-theme-permissions")
    tap_label("dock-mine2", ["我的"])
    tap_label_scroll("open-settings", ["设置"], wait=3)
    shot("23-settings")
    swipe(0.5, 0.8, 0.5, 0.4, 900)
    shot("24-settings-scrolled")
    swipe(0.5, 0.4, 0.5, 0.8, 900)
    tap_label_scroll("model-entry", ["线路与模型", "模型", "Provider", "API"],
                     wait=3)
    shot("25-model-entry")
    swipe(0.5, 0.8, 0.5, 0.4, 900)
    shot("26-model-entry-scrolled")
    back("model-back")
    shot("27-back-settings")
    tap_label_scroll("open-theme", ["主题"], wait=3)
    shot("28-theme")
    swipe(0.5, 0.8, 0.5, 0.4, 900)
    shot("29-theme-scrolled")
    back("theme-back")
    tap_label_scroll("open-permissions", ["权限管理", "权限"], wait=3)
    shot("30-permissions")
    swipe(0.5, 0.8, 0.5, 0.4, 900)
    shot("31-permissions-scrolled")
    back("permissions-back")
    rec.stop()

    rec = Rec("seg5-round2-recheck")
    tap_label("dock-chat2", ["聊天"])
    shot("32-round2-chat-list")
    tap_label("dock-discover2", ["发现"])
    shot("33-round2-discover")
    tap_label("dock-stars2", ["星辰集"])
    shot("34-round2-stars")
    tap_label("dock-mine3", ["我的"])
    tap_label_scroll("open-settings2", ["设置"], wait=3)
    shot("35-round2-settings")
    rec.stop()

    pid = require_foreground("end", timeout=5)
    log(f"pid at end: {pid}")
    return 1 if FAILURES else 0


def main():
    code = 1
    try:
        code = walk()
    except WalkAbort as e:
        log(f"walk aborted: {e}")
        code = 1
    except Exception:
        fail("unexpected exception:\n" + traceback.format_exc())
        code = 1
    return finalize(code)


if __name__ == "__main__":
    sys.exit(main())
