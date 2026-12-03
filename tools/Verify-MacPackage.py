# Modified by Methrew on 2026-11-15 for the Taiwan Traditional Chinese edition of Bai-Cute/big-blue-fish-desktop-pet 1.1.3, which also takes in acer1204's taiwan-edition fork (Apache-2.0).
"""Validate the bundled Apple Silicon application on a macOS build host."""
import argparse
import hashlib
import json
import os
import pathlib
import plistlib
import socket
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

parser = argparse.ArgumentParser()
parser.add_argument("app", type=pathlib.Path)
parser.add_argument("--edition", choices=["Standard", "Safe"], required=True)
parser.add_argument("--output", type=pathlib.Path, required=True)
args = parser.parse_args()
app = args.app.resolve()
payload = app / "Contents/MacOS"
args.output.mkdir(parents=True, exist_ok=True)
checks = []


def check(condition, label):
    if not condition:
        raise RuntimeError(label)
    checks.append(label)
    print("PASS", label, flush=True)


def run(*command, **kwargs):
    return subprocess.check_output(command, stderr=subprocess.STDOUT, **kwargs)


# The runs check the drawing the app picks from its preferences (Program.RenderingModes: OpenGL, then Metal, by default):
# BIGBLUEFISH_RENDERING, which would force one, is removed from every launch, and the Metal run asks for Metal through
# preferences.json, as the setting saves it.
host_env = {k: v for k, v in os.environ.items() if k != "BIGBLUEFISH_RENDERING"}


info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
expected_version = ET.parse(pathlib.Path(__file__).resolve().parents[1] / "Version.props").findtext(".//Version")
check(info["CFBundleShortVersionString"] == expected_version.split("-")[0], "bundle product version")
check(info["CFBundleVersion"] == expected_version, "bundle build version keeps the Taiwan revision")
identity = json.loads(subprocess.check_output([sys.executable, str(pathlib.Path(__file__).resolve().parent / "Get-EditionIdentity.py"), "--json"]))
safe = args.edition == "Safe"
check(info["CFBundleIdentifier"] == identity["MacSafeBundleId" if safe else "MacBundleId"], "edition bundle identifier")
check(info["CFBundleName"] == identity["SafeDisplayName" if safe else "DisplayName"] and app.name == info["CFBundleName"] + ".app", "edition application name")
check(info.get("CFBundleDevelopmentRegion") == "zh_TW", "Taiwan development region")
check(identity["Credits"] in info.get("NSHumanReadableCopyright", ""), "credits to the original author and the Taiwan edition")
for name in ["BigBlueFish.Mac", "libcoreclr.dylib", "libhostfxr.dylib",
             "runtime/llama-server", "runtime/BigBlueFish.RunnerGuard",
             "runtime/BigBlueFish.MacOcr", "runtime/BigBlueFish.MacScreen", "media/gstreamer/lib/libgstreamer-1.0.0.dylib"]:
    check((payload / name).is_file(), "bundled dependency: " + name)
for name in ["BigBlueFish.Mcp", "BigBlueFish.HermesBridge", "BigBlueFish.Control.dll", "BigBlueFish.Agent.dll"]:
    check((payload / name).is_file() == (args.edition == "Standard"), "edition isolation: " + name)
# The 1280x720, 60 fps clips play through VideoToolbox (the applemedia plugin and the libraries it loads); the 640x360
# compatibility clips are the fallback and the preloaded openings.
check(len(list((payload / "assets/fish").glob("*.webm"))) == 106, "106 enhanced clips")
check(len(list((payload / "assets/fish/compat").glob("*.webm"))) == 106, "106 compatibility clips")
for name in ["plugins/libgstapplemedia.dylib", "lib/libgstgl-1.0.0.dylib", "lib/libgstvulkan-1.0.0.dylib", "lib/libgstiosurface-1.0.0.dylib", "lib/libMoltenVK.dylib"]:
    check((payload / "media/gstreamer" / name).is_file(), "hardware video decoding: " + name)
for name in ["MoltenVK-LICENSE.txt", "glslang-LICENSE.txt", "cereal-LICENSE.txt"]:
    check((payload / "licenses/gstreamer" / name).is_file(), "license of MoltenVK and what it contains: " + name)


def hardware_vp9():
    """Whether this Mac decodes VP9 on its media engine, as CompanionMedia asks VideoToolbox."""
    import ctypes
    toolbox = ctypes.CDLL("/System/Library/Frameworks/VideoToolbox.framework/VideoToolbox")
    toolbox.VTRegisterSupplementalVideoDecoderIfAvailable(ctypes.c_uint32(0x76703039))
    toolbox.VTIsHardwareDecodeSupported.restype = ctypes.c_bool
    return bool(toolbox.VTIsHardwareDecodeSupported(ctypes.c_uint32(0x76703039)))
# Taiwan edition bubble: jf open huninn and the OpenCC dictionaries are embedded and ship with their licenses
# (Kosugi Maru, the source of jf's Hanzi, under Apache-2.0); the Simplified-only Lemi font is gone.
program = (payload / "BigBlueFish.Mac.dll").read_bytes()
check(b"Assets/jf-openhuninn-2.1.ttf" in program and b"BigBlueFish.Windows.assets.opencc.STPhrases.txt" in program,
      "bubble font and OpenCC dictionaries embedded")
for name in ["licenses/jf-open-huninn-OFL.txt", "licenses/OpenCC-Apache-2.0.txt", "licenses/Apache-2.0.txt"]:
    check((payload / name).is_file(), "bundled license: " + name)
check(b"LemiXiaoNaiPaoTi" not in program and not any(p.name.lower().replace("-", "").startswith("lemixiao") for p in payload.rglob("*")),
      "no Lemi font or license in the bundle")
native = list(payload.rglob("*.dylib")) + [payload / n for n in [
    "BigBlueFish.Mac", "runtime/llama-server", "runtime/BigBlueFish.RunnerGuard", "runtime/BigBlueFish.MacOcr", "runtime/BigBlueFish.MacScreen"]]
if args.edition == "Standard":
    native += [payload / "BigBlueFish.Mcp", payload / "BigBlueFish.HermesBridge"]
names = {p.name for p in payload.rglob("*") if p.is_file()}
dependency_errors = []
for file in native:
    arch = run("lipo", "-archs", str(file), text=True).strip()
    check("arm64" in arch.split(), "arm64: " + str(file.relative_to(payload)))
    own_ids = set(run("otool", "-arch", "arm64", "-D", str(file), text=True).splitlines()[1:]) if file.suffix == ".dylib" else set()
    for line in run("otool", "-arch", "arm64", "-L", str(file), text=True).splitlines()[1:]:
        dependency = line.strip().split(" (", 1)[0]
        if dependency in own_ids or dependency.startswith(("/System/Library/", "/usr/lib/")):
            continue
        if dependency.startswith("@") and pathlib.Path(dependency).name in names:
            check(True, "self-contained native dependency: " + dependency)
        else:
            dependency_errors.append({"file": str(file.relative_to(payload)), "dependency": dependency})
(args.output / "native-dependency-errors.json").write_text(json.dumps(dependency_errors, indent=2))
check(not dependency_errors, "native dependency closure: " + json.dumps(dependency_errors))
run("codesign", "--verify", "--deep", "--strict", str(app))
check(True, "application bundle signature verifies")
with (args.output / "llama-version.log").open("w") as log:
    version_process = subprocess.Popen([str(payload / "runtime/llama-server"), "--version"],
        stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    try:
        version_process.wait(timeout=90)
    except subprocess.TimeoutExpired:
        subprocess.run(["sample", str(version_process.pid), "3", "-file", str(args.output / "llama-stack.txt")], timeout=20)
        version_process.kill()
        version_process.wait()
        raise
    check(version_process.returncode == 0, "llama-server version query exits successfully")
check(True, "bundled llama-server starts")
run(str(payload / "runtime/BigBlueFish.RunnerGuard"), "/usr/bin/true", timeout=10)
check(True, "native runner guard executes a child")

with tempfile.TemporaryDirectory(prefix="bbf-macos-verify-") as temporary:
    data = pathlib.Path(temporary)
    # The Safe edition shares the data folder with the Standard edition: it must leave the Standard Agent switches alone.
    standard_agent = {"AgentEnabled": True, "PuppetMode": True, "AgentDailySpeech": True, "McpEnabled": True, "McpChatEnabled": True} if args.edition == "Safe" else {}
    (data / "preferences.json").write_text(json.dumps({"ModelEnabled": False, "PublicInfo": False,
        "CheckUpdatesOnStartup": False, "HideOnFullscreen": False, "Left": 300, "Top": 250, **standard_agent}))
    (data / "model-selection.json").write_text('{"Source":"none"}')
    env = {**host_env, "BIGBLUEFISH_DATA": str(data), "DOTNET_ROOT": "/nonexistent",
           "DOTNET_MULTILEVEL_LOOKUP": "0", "DYLD_LIBRARY_PATH": "", "DYLD_FALLBACK_LIBRARY_PATH": ""}
    with (args.output / "app.log").open("w") as log:
        process = subprocess.Popen([str(payload / "BigBlueFish.Mac"), "--test-mode"], env=env,
                                   stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 60
            status = None
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError("application exited: " + (args.output / "app.log").read_text())
                try:
                    status = json.loads((data / "test-status.json").read_text())
                except (FileNotFoundError, json.JSONDecodeError):
                    time.sleep(.25)
                    continue
                if status["phase"] != "Startup" and status["frames"] > 3:
                    break
                time.sleep(.25)
            (args.output / "status.json").write_text(json.dumps(status, indent=2))
            check(status is not None and status["phase"] != "Startup" and status["frames"] > 3,
                  "real application completes startup clip and presents subsequent decoded frames")
            check(status["McpAvailable"] == (args.edition == "Standard"), "running edition matches package")
            expected = "GPU VP9 + alpha" if hardware_vp9() else "CPU VP9 + alpha (24 fps)"
            check(status.get("animationBackend") == expected, "animation plays " + expected + " (VideoToolbox VP9: " + str(hardware_vp9()) + ")")
            # "<asked>/<got>|<layer classes>": the window reports its drawing once it has its layer (MacPetWindow.cs).
            deadline = time.monotonic() + 10
            while "/" not in status.get("rendering", "") and time.monotonic() < deadline:
                time.sleep(.25)
                try:
                    status = json.loads((data / "test-status.json").read_text(encoding="utf-8"))
                except (FileNotFoundError, json.JSONDecodeError):
                    pass
            # Required, not skipped: OpenGL starts on the Apple Silicon Macs this has run on (M4 on macOS 27, M3 Max on
            # macOS 15), and a package whose windows fall back to Metal is not the one users are meant to get.
            check(status.get("rendering", "").split("|")[0] == "default/opengl", "the windows draw through OpenGL by default: " + status.get("rendering", ""))
            (data / "test-command.txt").write_text("render")
            deadline = time.monotonic() + 10
            while not (data / "pet.png").exists() and time.monotonic() < deadline:
                time.sleep(.25)
            check((data / "pet.png").stat().st_size > 1000, "real pet window renders")
            (args.output / "pet.png").write_bytes((data / "pet.png").read_bytes())
            ocr = subprocess.run([str(payload / "runtime/BigBlueFish.MacOcr")], input=(data / "pet.png").read_bytes(),
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=30)
            check(ocr.stdout.startswith(b"level\tpage_num\t"), "bundled Apple Vision OCR processes a real PNG")
            (data / "test-command.txt").write_text("bubble 主人，我们一起干杯吧！", encoding="utf-8")
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                try:
                    status = json.loads((data / "test-status.json").read_text(encoding="utf-8"))
                    if status["text"] == "主人，我們一起乾杯吧！":
                        break
                except (FileNotFoundError, json.JSONDecodeError):
                    pass
                time.sleep(.25)
            check(status["text"] == "主人，我們一起乾杯吧！" and status["bubbleVisible"], "bubble shows Simplified text in Taiwan Traditional")

            def command(text, timeout=10):
                for name in ("test-done.txt", "test-error.txt"):
                    (data / name).unlink(missing_ok=True)
                (data / "test-command.txt").write_text(text, encoding="utf-8")
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    try:
                        if (data / "test-done.txt").read_text(encoding="utf-8") == text:
                            return not (data / "test-error.txt").exists()
                    except FileNotFoundError:
                        pass
                    time.sleep(.1)
                return False

            def surface(name):
                ok = command("surface " + name)
                return json.loads((data / name).read_text(encoding="utf-8")) if ok else {}

            # With OpenGL, the default, Avalonia sizes each frame's surface from the window at once: the bubble's layer shows
            # an IOSurface of its window's size, also once the bubble has grown (the Metal repair is checked in its own run).
            time.sleep(.5)
            shown = surface("surface-opengl.json")
            check(shown.get("kind") == "iosurface" and shown["drawableWidth"] == shown["width"] and shown["drawableHeight"] == shown["height"],
                  "the bubble's OpenGL surface matches its window")
            longer = "主人，這段比較長的話會讓氣泡一行一行長高，" * 4
            (data / "test-command.txt").write_text("bubble " + longer, encoding="utf-8")
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                try:
                    if json.loads((data / "test-status.json").read_text(encoding="utf-8"))["text"] == longer:
                        break
                except (FileNotFoundError, json.JSONDecodeError):
                    pass
                time.sleep(.25)
            time.sleep(1)
            grown = surface("surface-opengl-grown.json")
            check(grown.get("kind") == "iosurface" and grown["height"] > shown["height"]
                  and grown["drawableWidth"] == grown["width"] and grown["drawableHeight"] == grown["height"],
                  "the grown bubble's OpenGL surface matches its window")
            # 設定 › 桌寵與顯示 names the drawing in use under 繪圖方式.
            command("settings-page 桌寵與顯示", 15)
            time.sleep(.5)
            shown_texts = json.loads((data / "settings-display.json").read_text(encoding="utf-8")) if command("texts · 設定 settings-display.json") else []
            texts = [item.get("text") or "" for item in shown_texts]
            check("繪圖方式" in texts and "OpenGL（預設）" in texts and any("目前實際使用：OpenGL。" in t for t in texts),
                  "the settings offer 繪圖方式 with OpenGL as the default, and say OpenGL is in use")
            command("close-settings")
            # The screen reader answers in JSON, Accessibility granted or not, and never prompts without --prompt.
            screen = json.loads(subprocess.run([str(payload / "runtime/BigBlueFish.MacScreen"), "find", "windows"], stdout=subprocess.PIPE, check=True, timeout=30).stdout)
            check(isinstance(screen.get("trusted"), bool) and len(screen.get("displays", [])) > 0 and isinstance(screen.get("windows"), list),
                  "bundled screen reader lists the displays and windows")

            # Files dragged from Finder and dropped on the fish: the app's window gets the calls AppKit makes (native-drop,
            # MacTestDrag.cs). With the Agent off the Standard fish takes them and says where to switch it on; the Safe fish has
            # no input box and takes none; dragged text is turned away.
            def native_drop(*items):
                ok = command("native-drop pet " + "|".join(items))
                return json.loads((data / "native-drop.json").read_text(encoding="utf-8")) if ok else {}
            dropped_file = data / "拖放 測試.txt"
            dropped_file.write_text("drop", encoding="utf-8")
            dropped = native_drop(str(dropped_file))
            if args.edition == "Standard":
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    try:
                        status = json.loads((data / "test-status.json").read_text(encoding="utf-8"))
                        if "連線 Agent" in status["text"]:
                            break
                    except (FileNotFoundError, json.JSONDecodeError):
                        pass
                    time.sleep(.25)
                check(dropped.get("updated") == 1 and dropped.get("performed") is True, "the fish takes files dropped on her")
                check(status["bubbleVisible"] and "連線 Agent" in status["text"], "a drop without the Agent says where to switch it on")
            else:
                check(dropped.get("updated") == 0 and dropped.get("performed") is False, "the Safe edition's fish takes no dropped files")
            text_drop = native_drop("text:網頁上的文字")
            check(text_drop.get("updated") == 0 and text_drop.get("performed") is False, "the fish turns away dragged text")
            (data / "test-command.txt").write_text("exit")
            process.wait(timeout=15)
            check(process.returncode == 0, "application exits normally")
            if standard_agent:
                saved = json.loads((data / "preferences.json").read_text(encoding="utf-8-sig"))
                check(all(saved.get(name) is True for name in standard_agent), "Safe edition keeps the Standard edition's Agent switches")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
# 繪圖方式 Metal (or a Mac where OpenGL cannot start): Avalonia.Native 12.1.4 sizes a CAMetalLayer's drawable only when a
# frame is drawn on the main thread, so a bubble whose frames the render thread drew after a resize kept an earlier size,
# its text stretched with the last lines cut off, and Avalonia leaves it so while the bubble does not change; the app finds
# it once the bubble's size has held and has it drawn again (KeepSurfacePlatform in MacPetWindow.cs). Metal is asked for as
# the setting saves it (Program.StoredRendering); every Apple Silicon Mac has Metal, so a run that ends up elsewhere fails.
with tempfile.TemporaryDirectory(prefix="bbf-macos-metal-") as temporary:
    data = pathlib.Path(temporary)  # command() and surface() above read the data folder of this run
    (data / "preferences.json").write_text(json.dumps({"ModelEnabled": False, "PublicInfo": False,
        "CheckUpdatesOnStartup": False, "HideOnFullscreen": False, "Left": 300, "Top": 250, "MacRendering": "metal"}))
    (data / "model-selection.json").write_text('{"Source":"none"}')
    env = {**host_env, "BIGBLUEFISH_DATA": str(data), "DOTNET_ROOT": "/nonexistent",
           "DOTNET_MULTILEVEL_LOOKUP": "0", "DYLD_LIBRARY_PATH": "", "DYLD_FALLBACK_LIBRARY_PATH": ""}

    def metal_status(condition, timeout):
        deadline = time.monotonic() + timeout
        current = {}
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("application exited: " + (args.output / "metal.log").read_text())
            try:
                current = json.loads((data / "test-status.json").read_text(encoding="utf-8"))
                if condition(current):
                    break
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            time.sleep(.25)
        return current

    with (args.output / "metal.log").open("w") as log:
        process = subprocess.Popen([str(payload / "BigBlueFish.Mac"), "--test-mode"], env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            status = metal_status(lambda s: s["phase"] != "Startup" and s["frames"] > 3 and "/" in s.get("rendering", ""), 60)
            (args.output / "metal-status.json").write_text(json.dumps(status, indent=2, ensure_ascii=False), encoding="utf-8")
            drawing = status.get("rendering", "").split("|")[0]
            check(drawing == "metal/metal", "繪圖方式 Metal saved in the preferences draws through Metal: " + drawing)
            (data / "test-command.txt").write_text("bubble 主人，我们一起干杯吧！", encoding="utf-8")
            status = metal_status(lambda s: s["text"] == "主人，我們一起乾杯吧！" and s["bubbleVisible"], 10)
            check(status.get("bubbleVisible"), "a bubble shows under Metal")
            time.sleep(.5)
            settled = surface("surface-settled.json")
            command("surface-check off")
            command("surface-shrink")
            shrunk = surface("surface-shrunk.json")
            time.sleep(1)
            left = surface("surface-left.json")
            command("surface-check on")
            time.sleep(.5)
            repaired = surface("surface-repaired.json")
            stale = lambda s: s.get("found") and s["drawableHeight"] < s["height"] - 1
            check(settled.get("found") and settled["drawableWidth"] == settled["width"] and settled["drawableHeight"] == settled["height"],
                  "the bubble's Metal surface matches its window")
            check(stale(shrunk) and stale(left), "a stale bubble surface stays stale without the repair (the failure it guards against)")
            check(repaired.get("found") and repaired["drawableHeight"] == repaired["height"] and repaired["drawableWidth"] == repaired["width"],
                  "the app draws a stale bubble surface again at the window's size")
            command("settings-page 桌寵與顯示", 15)
            time.sleep(.5)
            shown_texts = json.loads((data / "settings-metal.json").read_text(encoding="utf-8")) if command("texts · 設定 settings-metal.json") else []
            texts = [item.get("text") or "" for item in shown_texts]
            check("Metal" in texts and any("目前實際使用：Metal。" in t for t in texts), "the settings show Metal chosen and in use")
            command("close-settings")
            (data / "test-command.txt").write_text("exit")
            process.wait(timeout=15)
            check(process.returncode == 0, "application drawing through Metal exits normally")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
# The menu's speech test with a remote model whose server refuses the connection: the fish says why nothing came, as the
# weather does; Windows 11 and macOS left her silent (2026-11-22). Nothing listens on the port, so nothing is sent, and the
# foreground is not read; the proxy variables are left out, so the request cannot go to a proxy instead.
with tempfile.TemporaryDirectory(prefix="bbf-macos-remote-") as temporary:
    data = pathlib.Path(temporary)  # command() above reads the data folder of this run
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        unused = probe.getsockname()[1]
    (data / "preferences.json").write_text(json.dumps({"ModelEnabled": True, "PublicInfo": False, "ForegroundEnabled": False,
        "CheckUpdatesOnStartup": False, "HideOnFullscreen": False, "Left": 300, "Top": 250,
        "ModelSource": "Remote", "RemoteUrl": f"http://127.0.0.1:{unused}"}))
    (data / "model-selection.json").write_text('{"Source":"none"}')
    env = {**{k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy") and k != "BIGBLUEFISH_RENDERING"}, "BIGBLUEFISH_DATA": str(data), "DOTNET_ROOT": "/nonexistent",
           "DOTNET_MULTILEVEL_LOOKUP": "0", "DYLD_LIBRARY_PATH": "", "DYLD_FALLBACK_LIBRARY_PATH": ""}
    refused = f"主人，無法連線遠端模型：伺服器拒絕連線（127.0.0.1:{unused}），請確認伺服器正在執行，並檢查網址和連接埠。"

    def remote_status(condition, timeout):
        deadline = time.monotonic() + timeout
        current = {}
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("application exited: " + (args.output / "remote.log").read_text())
            try:
                current = json.loads((data / "test-status.json").read_text(encoding="utf-8"))
                if condition(current):
                    break
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            time.sleep(.25)
        return current

    with (args.output / "remote.log").open("w") as log:
        process = subprocess.Popen([str(payload / "BigBlueFish.Mac"), "--test-mode"], env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            remote_status(lambda s: s["phase"] != "Startup", 60)
            check(command("menu-speech-test", 30), "the menu's speech test runs with an unreachable remote model")
            status = remote_status(lambda s: s["text"] == refused, 10)
            (args.output / "remote-status.json").write_text(json.dumps(status, indent=2, ensure_ascii=False), encoding="utf-8")
            check(status.get("bubbleVisible") and status.get("text") == refused and status.get("modelPid") is None,
                  "the speech test says why nothing came: " + str(status.get("text")))
            # The log console names the model that answered the request; it read kind=local before (2026-11-22).
            command("settings-page 記錄主控台", 15)
            time.sleep(1.5)  # the console refreshes itself
            shown = json.loads((data / "remote-log.json").read_text(encoding="utf-8")) if command("texts · 設定 remote-log.json") else []
            check(any("[SpeechRequested] 收到說話要求 | kind=remote; state=manual" in (item.get("text") or "") for item in shown),
                  "the log names the remote model for the speech test's request")
            (data / "test-command.txt").write_text("exit")
            process.wait(timeout=15)
            check(process.returncode == 0, "application with a remote model exits normally")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
# The battery pause (1.1.4) of the Standard edition, without unplugging: --test-battery makes the app see battery power from
# the start, so the Agent the fish would start is paused before it is ever launched and no CLI on this Mac runs. Only the
# Agent side pauses (CompanionPreferences.AiPausedOnBattery); a drop on the fish still opens the input box, which keeps the
# files for later, and the fish says why. The Safe edition has no Agent; its battery switch pauses only the local model.
if args.edition == "Standard":
    with tempfile.TemporaryDirectory(prefix="bbf-macos-battery-") as temporary:
        data = pathlib.Path(temporary)  # command() and native_drop() above read the data folder of this run
        (data / "preferences.json").write_text(json.dumps({"ModelEnabled": False, "PublicInfo": False, "CheckUpdatesOnStartup": False,
            "HideOnFullscreen": False, "Left": 300, "Top": 250, "StopModelOnBattery": True, "AgentEnabled": True, "AgentDailySpeech": True}))
        (data / "model-selection.json").write_text('{"Source":"none"}')
        env = {**host_env, "BIGBLUEFISH_DATA": str(data), "DOTNET_ROOT": "/nonexistent",
               "DOTNET_MULTILEVEL_LOOKUP": "0", "DYLD_LIBRARY_PATH": "", "DYLD_FALLBACK_LIBRARY_PATH": ""}
        paused_status = "使用電池 · Agent 已暫停"
        paused_notice = "Agent 已依供電設定暫停，接上電源後再交給 Agent"

        def battery_status(condition, timeout):
            deadline = time.monotonic() + timeout
            current = {}
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError("application exited: " + (args.output / "battery.log").read_text())
                try:
                    current = json.loads((data / "test-status.json").read_text(encoding="utf-8"))
                    if condition(current):
                        break
                except (FileNotFoundError, json.JSONDecodeError):
                    pass
                time.sleep(.25)
            return current

        with (args.output / "battery.log").open("w") as log:
            process = subprocess.Popen([str(payload / "BigBlueFish.Mac"), "--test-mode", "--test-battery"], env=env,
                                       stdout=log, stderr=subprocess.STDOUT)
            try:
                status = battery_status(lambda s: s["phase"] != "Startup" and s.get("agentStatus") == paused_status, 60)
                (args.output / "battery-status.json").write_text(json.dumps(status, indent=2, ensure_ascii=False), encoding="utf-8")
                check(status.get("agentStatus") == paused_status, "on battery the Agent the fish would start stays paused and is never launched")
                dropped_file = data / "電池 測試.txt"
                dropped_file.write_text("battery", encoding="utf-8")
                dropped = native_drop(str(dropped_file))
                status = battery_status(lambda s: paused_notice in s["text"], 10)
                check(dropped.get("performed") is True and status["bubbleVisible"] and paused_notice in status["text"],
                      "a drop on battery is taken and the fish says the Agent is paused")
                time.sleep(.5)  # the input box's clock writes the Agent's state to its status line every 250 ms
                shown = json.loads((data / "battery-input.json").read_text(encoding="utf-8")) if command("texts · 輸入 battery-input.json") else []
                check(any(paused_status in (item.get("text") or "") for item in shown), "the input box's status line says the Agent is paused")
                # The tile in the attachment row: its label (McpAttachmentTray.TileName) keeps the start of the name and its
                # extension, here 電….txt. The status line cannot show the file: on battery the clock above overwrites the
                # tray's 已附加 notice. The tile is added in the same UI-thread call that shows the paused notice waited for.
                check(any((item.get("text") or "").startswith(dropped_file.name[0]) and (item.get("text") or "").endswith(dropped_file.suffix)
                          for item in shown), "the file dropped on battery is attached in the input box")
                (data / "test-command.txt").write_text("exit")
                process.wait(timeout=15)
                check(process.returncode == 0, "application on battery exits normally")
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
# Taiwan edition: no string a bundled assembly carries may contain a Simplified-only character (animation ids and the
# allowlisted markers aside); Mainland wording is reported in traditional-strings.json but does not fail the package.
assemblies = sorted(str(p) for p in payload.glob("BigBlueFish.*.dll"))
traditional = subprocess.run([sys.executable, str(pathlib.Path(__file__).resolve().parent / "Check-Traditional.py"), "--errors-only",
                              "--json", str(args.output / "traditional-strings.json"), "--assembly", *assemblies],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
print(traditional.stdout, end="", flush=True)
check(str(payload / "BigBlueFish.Mac.dll") in assemblies and traditional.returncode == 0,
      "assembly strings are Taiwan Traditional Chinese: " + ", ".join(pathlib.Path(a).name for a in assemblies))
(args.output / "checks.json").write_text(json.dumps(checks, indent=2))
