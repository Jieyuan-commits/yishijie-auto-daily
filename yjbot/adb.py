"""ADB connection and screen capture helpers for the MuMu emulator."""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Iterable

from PIL import Image


PACKAGE = "com.ms.ysjyzr"
ACTIVITY = "org.cocos2dx.javascript.AppActivity"


def _windows_hidden() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def discover_adb(configured: str = "") -> str:
    """Find MuMu's bundled adb, an environment override, or adb on PATH."""
    if configured and Path(configured).expanduser().is_file():
        return str(Path(configured).expanduser())
    env = os.environ.get("YISHIJIE_ADB") or os.environ.get("MUMU_ADB")
    if env and Path(env).is_file():
        return env
    on_path = shutil.which("adb")
    if on_path:
        return on_path
    roots = [
        Path(r"E:\Program Files\Netease\MuMu"),
        Path(r"C:\Program Files\Netease\MuMu"),
        Path(r"D:\Program Files\Netease\MuMu"),
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Netease" / "MuMu",
    ]
    seen: set[str] = set()
    candidates: list[Path] = []
    for root in roots:
        if str(root).lower() in seen or not root.exists():
            continue
        seen.add(str(root).lower())
        candidates.extend(root.glob("nx_device/*/shell/adb.exe"))
        candidates.extend(root.glob("nx_main/adb.exe"))
    for path in candidates:
        if path.is_file():
            return str(path)
    raise RuntimeError(
        "找不到 adb.exe。请在 config.json 的 adb_path 中填写 MuMu 的 adb 完整路径。"
    )


class AdbError(RuntimeError):
    pass


class AdbClient:
    def __init__(self, adb_path: str = "", serial: str = "127.0.0.1:16384") -> None:
        self.adb_path = discover_adb(adb_path)
        self.serial = serial.strip()
        self._last_tap = 0.0

    def _run(self, args: Iterable[str], timeout: float = 20) -> bytes:
        cmd = [self.adb_path, "-s", self.serial, *[str(x) for x in args]]
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            creationflags=_windows_hidden(),
        )
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise AdbError(f"adb 返回错误（{proc.returncode}）：{err or '无错误文本'}")
        return proc.stdout

    def shell(self, command: str, timeout: float = 20) -> str:
        return self._run(["shell", command], timeout=timeout).decode(
            "utf-8", errors="replace"
        )

    def devices(self) -> list[str]:
        proc = subprocess.run(
            [self.adb_path, "devices"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
            creationflags=_windows_hidden(),
        )
        text = proc.stdout.decode("utf-8", errors="replace")
        found: list[str] = []
        for line in text.splitlines():
            parts = line.replace("\t", " ").split()
            if len(parts) >= 2 and parts[1] == "device":
                found.append(parts[0])
        return found

    def connect(self) -> None:
        """Start adb, connect MuMu's usual port, and validate the serial."""
        if not self.serial:
            found = self.devices()
            if not found:
                raise AdbError("ADB 未发现设备。请先启动 MuMu 和游戏。")
            self.serial = next((x for x in found if x.startswith("127.0.0.1:")), found[0])
        if self.serial not in self.devices():
            if self.serial.startswith("127.0.0.1:"):
                subprocess.run(
                    [self.adb_path, "connect", self.serial],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=10,
                    creationflags=_windows_hidden(),
                )
        if self.serial not in self.devices():
            raise AdbError(
                f"ADB 设备 {self.serial!r} 不在线。请启动 MuMu，并确认 config.json 的 serial 是模拟器的 ADB 端口。"
            )

    def launch_game(self) -> None:
        self.shell(f"am start -n {PACKAGE}/{ACTIVITY}")

    def current_package(self) -> str:
        """Return the resumed package/activity from Android's activity dump."""
        try:
            text = self.shell("dumpsys activity activities | grep -E 'mResumedActivity|topResumedActivity'")
        except Exception:
            return ""
        lines = [x.strip() for x in text.splitlines() if x.strip()]
        return lines[-1] if lines else ""

    def resolution(self) -> tuple[int, int]:
        text = self.shell("wm size")
        # Prefer the override size when present, otherwise the physical size.
        vals = []
        for line in text.splitlines():
            if ":" in line:
                size = line.rsplit(":", 1)[1].strip()
                if "x" in size:
                    try:
                        w, h = size.lower().split("x")
                        vals.append((int(w), int(h)))
                    except ValueError:
                        pass
        return vals[-1] if vals else (0, 0)

    def screenshot(self) -> Image.Image:
        last_error = None
        for _ in range(3):
            try:
                raw = self._run(["exec-out", "screencap", "-p"], timeout=20)
                if raw.startswith(b"\x89PNG"):
                    return Image.open(io.BytesIO(raw)).convert("RGB")
                last_error = "截图数据不是 PNG（可能画面正在切换）"
            except Exception as exc:  # adb can briefly fail while the game rotates screens
                last_error = exc
            time.sleep(0.35)
        raise AdbError(f"截图失败：{last_error}")

    def tap(self, x: int, y: int) -> None:
        # A small spacing between gestures is deliberate: Cocos ignores touches
        # that arrive while the previous panel is still animating.
        now = time.monotonic()
        if now - self._last_tap < 0.22:
            time.sleep(0.22 - (now - self._last_tap))
        self._run(["shell", "input", "tap", str(int(x)), str(int(y))])
        self._last_tap = time.monotonic()

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 350) -> None:
        self._run(
            [
                "shell", "input", "swipe",
                str(int(x1)), str(int(y1)), str(int(x2)), str(int(y2)), str(int(duration_ms)),
            ]
        )

