"""Screen-state recognition for the fixed 1080x1920 MuMu game window."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image


# Game screens.
CHAR_SELECT = "CHAR_SELECT"
SETTINGS = "SETTINGS"
AUTO_RECYCLE_DIALOG = "AUTO_RECYCLE_DIALOG"
MAP = "MAP"
TASK_LIST = "TASK_LIST"
BOUNTY_ACCEPT = "BOUNTY_DETAIL_ACCEPT"
BOUNTY_DONE = "BOUNTY_DETAIL_DONE"
DUNGEON_POPUP = "DUNGEON_POPUP"
DUNGEON_BATTLE = "DUNGEON_BATTLE"
OVERWORLD = "OVERWORLD"
EQUIP_MAIN = "EQUIP_MAIN"
BAG_SELL = "BAG_SELL"
BAG_AUTOSEL = "BAG_AUTOSELECT_MENU"
REWARD_POPUP = "REWARD_POPUP"
LOADING = "LOADING"
UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Box:
    x0: int
    y0: int
    x1: int
    y1: int

    def crop(self, arr: np.ndarray) -> np.ndarray:
        return arr[self.y0:self.y1, self.x0:self.x1]


# The static anchors are native-pixel crops from the 1080x1920 MuMu window.
# Dynamic values (damage, currency, names) are deliberately outside these ROIs.
ANCHOR_BOXES: dict[str, Box] = {
    "char_select": Box(400, 190, 680, 300),
    "settings": Box(300, 50, 760, 160),
    "auto_recycle": Box(400, 550, 680, 640),
    "map": Box(420, 270, 640, 345),
    "task_list": Box(350, 365, 750, 465),
    "bounty_done": Box(400, 1240, 680, 1390),
    "bounty_accept": Box(400, 1240, 680, 1390),
    "dungeon_popup": Box(320, 1310, 760, 1450),
    "equip_main": Box(60, 1590, 1020, 1700),
    "bag_sell": Box(300, 395, 760, 490),
    "bag_autosel": Box(260, 600, 520, 800),
    "reward_popup": Box(260, 680, 820, 820),
}

ANCHOR_STATES: dict[str, str] = {
    "char_select": CHAR_SELECT,
    "settings": SETTINGS,
    "auto_recycle": AUTO_RECYCLE_DIALOG,
    "map": MAP,
    "task_list": TASK_LIST,
    "bounty_done": BOUNTY_DONE,
    "bounty_accept": BOUNTY_ACCEPT,
    "dungeon_popup": DUNGEON_POPUP,
    "equip_main": EQUIP_MAIN,
    "bag_sell": BAG_SELL,
    "bag_autosel": BAG_AUTOSEL,
    "reward_popup": REWARD_POPUP,
}

# Tighter popup layers must be tested before broader panels behind them.
ANCHOR_ORDER = [
    "char_select",
    "auto_recycle",
    "settings",
    "bag_autosel",
    "reward_popup",
    "bounty_done",
    "bounty_accept",
    "dungeon_popup",
    "task_list",
    "equip_main",
    "bag_sell",
    "map",
]

if getattr(sys, "frozen", False):
    ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)).resolve()
else:
    ROOT = Path(__file__).resolve().parent.parent
ANCHOR_FILE = ROOT / "anchors.npz"

BAG_XS = [126, 291, 456, 620, 786, 950]
BAG_YS = [560, 733, 905, 1078, 1245]

# Native y positions of the check marks in 自动选中's rarity dropdown.
AUTOSELL_LABELS = [
    "普通", "稀有", "史诗", "传说", "神话", "远古传说", "不可用",
    "项链戒指-普通", "项链戒指-稀有", "项链戒指-史诗", "项链戒指-传说",
]
AUTOSELL_ROW_Y = [645, 699, 753, 807, 861, 915, 969, 1084, 1138, 1192, 1246]

# Interior x-ranges of the eight purple energy-bar segments visible only on
# the overworld combat screen. Requiring several independent segments avoids
# mistaking a purple dungeon spell effect for the overworld bar.
OVERWORLD_BAR_SEGMENTS = [
    (100, 190), (215, 302), (328, 418), (444, 528),
    (552, 644), (668, 760), (784, 876), (900, 980),
]


@dataclass
class Screen:
    image: Image.Image

    def __post_init__(self) -> None:
        self.arr = np.asarray(self.image, dtype=np.int16)
        if self.arr.shape != (1920, 1080, 3):
            raise ValueError(
                f"当前截图尺寸为 {self.arr.shape[1]}x{self.arr.shape[0]}，"
                "脚本只支持 MuMu 的 1080x1920 竖屏。"
            )

    def save(self, path: str | Path) -> None:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        self.image.save(out)


class Vision:
    def __init__(self, anchor_file: str | Path = ANCHOR_FILE) -> None:
        data = np.load(anchor_file)
        self.anchors: dict[str, np.ndarray] = {}
        for name, box in ANCHOR_BOXES.items():
            arr = np.asarray(data[name], dtype=np.int16)
            expected = (box.y1 - box.y0, box.x1 - box.x0, 3)
            if arr.shape != expected:
                raise RuntimeError(f"锚点 {name} 损坏：{arr.shape} != {expected}")
            self.anchors[name] = arr

    def anchor_score(self, screen: Screen, name: str) -> float:
        box = ANCHOR_BOXES[name]
        patch = box.crop(screen.arr)
        return float(np.abs(patch - self.anchors[name]).mean())

    def classify(self, screen: Screen) -> str:
        # Exact anchor matches are extremely stable on the fixed game layout.
        for name in ANCHOR_ORDER:
            # Translucent panels let a little animated background through, so
            # allow a small margin above the exact-match score.
            threshold = 14.0
            if self.anchor_score(screen, name) <= threshold:
                return ANCHOR_STATES[name]

        arr = screen.arr
        # Overworld: the wide purple energy bar must be visible across several
        # independent fixed segments. A dungeon damage/spell flash can put
        # purple pixels in this band, but it does not paint 5+ whole segments.
        purple_fraction = self.purple_fraction(screen)
        bar_segments = self.overworld_bar_good_segments(screen)
        if bar_segments >= 5:
            return OVERWORLD

        # Real dungeon combat: coloured HP/status strips at top-left and a much
        # narrower bar than the overworld's purple strip. If only part of the
        # overworld bar is visible during an animation, deliberately report
        # UNKNOWN instead of mislabelling it as dungeon combat.
        r, g, b = arr[100:380, 15:280, 0], arr[100:380, 15:280, 1], arr[100:380, 15:280, 2]
        cyan = (g > 150) & (b > 130) & (r < 150) & (g - r > 40)
        if int(cyan.sum()) > 1800 and bar_segments == 0 and purple_fraction < 0.04:
            return DUNGEON_BATTLE

        if float(arr.mean()) < 7.0:
            return LOADING
        return UNKNOWN

    # -------- feature detectors used by the workflow --------

    def purple_fraction(self, screen: Screen) -> float:
        arr = screen.arr
        r, g, b = arr[560:720, 80:1000, 0], arr[560:720, 80:1000, 1], arr[560:720, 80:1000, 2]
        purple = (r > 75) & (b > 90) & (b > g * 1.35) & (r > g * 1.25) & (b > r * 0.9)
        return float(purple.mean())

    def overworld_bar_good_segments(self, screen: Screen) -> int:
        """Count energy-bar segments with clear, contiguous purple fill."""
        arr = screen.arr
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        purple = (r > 75) & (b > 90) & (b > g * 1.35) & (r > g * 1.25) & (b > r * 0.9)
        good = 0
        for x0, x1 in OVERWORLD_BAR_SEGMENTS:
            cell = purple[612:660, x0:x1]
            # A normal overworld frame has ~2765-3220 purple pixels per cell
            # (69-73% coverage). 1000 is still far above spell-flash spill.
            if int(cell.sum()) >= 1000:
                good += 1
        return good

    def auto_skill_bright_fraction(self, screen: Screen) -> float:
        """Gold/white pixels in the round auto-skill toggle inside a dungeon."""
        arr = screen.arr
        y0, y1, x0, x1 = 635, 686, 515, 566
        patch = arr[y0:y1, x0:x1]
        yy, xx = np.ogrid[: y1 - y0, : x1 - x0]
        mask = (xx - 25) ** 2 + (yy - 25) ** 2 <= 25**2
        lum = patch.mean(axis=2)
        return float((lum[mask] > 140).mean())

    def auto_recycle_enabled(self, screen: Screen) -> bool:
        patch = screen.arr[900:960, 445:505]
        r, g, b = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
        green = (g > 130) & (g > r * 1.6) & (g > b * 1.5)
        return int(green.sum()) > 60

    @staticmethod
    def _recycle_row_roi(label: str) -> tuple[int, int, int, int]:
        return {
            "普通": (440, 670, 510, 716),
            "精良": (440, 754, 510, 810),
            "史诗": (440, 838, 510, 902),
            "传说": (440, 922, 510, 986),
        }[label]

    def auto_recycle_rows(self, screen: Screen) -> dict[str, bool]:
        out: dict[str, bool] = {}
        for label in ("普通", "精良", "史诗", "传说"):
            x0, y0, x1, y1 = self._recycle_row_roi(label)
            patch = screen.arr[y0:y1, x0:x1]
            r, g, b = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
            green = (g > 130) & (g > r * 1.6) & (g > b * 1.5)
            out[label] = int(green.sum()) > 45
        return out

    def free_badge_centres(self, screen: Screen) -> list[tuple[int, int, int]]:
        """Find bright-green circular numeric badges (the daily free count)."""
        arr = screen.arr
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        mask = (g > 150) & (g > r * 1.6) & (g > b * 1.4) & (r < 140)
        ys, xs = np.nonzero(mask)
        remaining = set(zip(xs.tolist(), ys.tolist()))
        components: list[tuple[int, int, int]] = []
        while remaining:
            p = remaining.pop()
            stack = [p]
            pts = [p]
            while stack:
                x, y = stack.pop()
                for q in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if q in remaining:
                        remaining.remove(q)
                        stack.append(q)
                        pts.append(q)
            if len(pts) >= 150:
                sx = sum(p[0] for p in pts)
                sy = sum(p[1] for p in pts)
                components.append((len(pts), round(sx / len(pts)), round(sy / len(pts))))
        return sorted(components, key=lambda t: t[2])

    def task_list_has_card(self, screen: Screen) -> bool:
        patch = screen.arr[460:720, 70:1010]
        bright = patch.mean(axis=2) > 150
        return float(bright.mean()) > 0.20

    def find_green_link(self, screen: Screen) -> tuple[int, int] | None:
        """Locate the green 领取任务>> link in its no-active-bounty position.

        The link sits at y=269..292 below the permanent tracker row when this
        character has no accepted bounty. If a bounty is already active the
        link moves lower; in that case the character cannot accept another one
        in this region anyway, so returning None is exactly what we want.
        Restricting the ROI also rejects transient green combat numbers and
        other players' chat text that can overlap the tracker during battle.
        """
        top = 245
        roi = screen.arr[top:320, 0:190]
        r, g, b = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
        m = (g > 120) & (g > r * 1.5) & (g > b * 1.25)
        if int(m.sum()) < 500:
            return None
        ys, xs = np.nonzero(m)
        if len(xs) == 0:
            return None
        return (int(xs.mean()), int((ys.mean() + top)))

    def completed_bounty_likely(self, screen: Screen) -> bool:
        roi = screen.arr[90:260, 0:270]
        r, g, b = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
        gold = (r > 160) & (g > 120) & (b < 110) & (r > g * 1.1) & (g > b * 1.5)
        return int(gold.sum()) > 1200

    def bag_cell_stats(self, screen: Screen) -> list[dict[str, float | bool]]:
        cells: list[dict[str, float | bool]] = []
        for y in BAG_YS:
            for x in BAG_XS:
                roi = screen.arr[y - 35:y + 35, x - 35:x + 35]
                lum = roi.mean(axis=2)
                occupied = float(lum.std()) > 8.0 or float((lum > 100).mean()) > 0.015
                cells.append({"x": x, "y": y, "occupied": occupied, "std": float(lum.std())})
        return cells

    def bag_selected_mask(self, screen: Screen) -> list[bool]:
        """Whether each of the 30 slots has the pale-green sale tick overlay."""
        out: list[bool] = []
        for yc in BAG_YS:
            for xc in BAG_XS:
                p = screen.arr[yc - 55:yc + 50, xc - 50:xc + 50]
                r, g, b = p[:, :, 0], p[:, :, 1], p[:, :, 2]
                tick = (g > 165) & (g > r * 1.15) & (g > b * 1.3)
                out.append(int(tick.sum()) > 300)
        return out

    def bag_slot_has_orange_border(self, screen: Screen, xc: int, yc: int) -> bool:
        """Heuristic guard for orange-bordered 神话 items (observed 27/27)."""
        p = screen.arr[yc - 68:yc + 68, xc - 65:xc + 65]
        r, g, b = p[:, :, 0], p[:, :, 1], p[:, :, 2]
        orange = (r > 160) & (r > g * 1.55) & (g < 140) & (g > b * 1.8) & (b < 80)
        return int(orange.sum()) > 300

    def bag_slot_has_cyan_border(self, screen: Screen, xc: int, yc: int) -> bool:
        """Guard against accidentally ticking a cyan 远古传说 item for sale."""
        p = screen.arr[yc - 70:yc + 70, xc - 66:xc + 66]
        r, g, b = p[:, :, 0], p[:, :, 1], p[:, :, 2]
        cyan = (g > 180) & (b > 180) & (r < 130) & (g - r > 50) & (b - r > 50)
        return int(cyan.sum()) > 300

    def autosell_checked_rows(self, screen: Screen) -> list[bool]:
        out: list[bool] = []
        for y in AUTOSELL_ROW_Y:
            p = screen.arr[y - 18:y + 18, 295:332]
            r, g, b = p[:, :, 0], p[:, :, 1], p[:, :, 2]
            green = (g > 150) & (g > r * 1.8) & (g > b * 1.8)
            out.append(int(green.sum()) > 80)
        return out


def build_anchors(reference_dir: str | Path, output: str | Path = ANCHOR_FILE) -> None:
    """Rebuild anchors.npz from labelled reference screenshots (developer tool)."""
    refs = {
        "char_select": "35-character-mage-selected.png",
        "settings": "29-settings.png",
        "auto_recycle": "15-recycle-normal-toggled.png",
        "map": "64-map-again.png",
        "task_list": "53-task-list-refreshed.png",
        "bounty_done": "50-bounty-complete-ui.png",
        "bounty_accept": "41-bounty-detail.png",
        "dungeon_popup": "44-war-theater-selected.png",
        "equip_main": "63-equipment-toggle.png",
        "bag_sell": "61-after-dropdown-confirm-viewonly.png",
        "bag_autosel": "60-after-close-dropdown.png",
        "reward_popup": "81-after-sell-tap.png",
    }
    arrays: dict[str, np.ndarray] = {}
    source = Path(reference_dir)
    for name, filename in refs.items():
        box = ANCHOR_BOXES[name]
        with Image.open(source / filename) as im:
            arrays[name] = np.asarray(
                im.convert("RGB").crop((box.x0, box.y0, box.x1, box.y1)), dtype=np.uint8
            )
    np.savez_compressed(output, **arrays)
