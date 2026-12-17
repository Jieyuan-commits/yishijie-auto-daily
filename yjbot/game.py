"""High-level workflows for 异世界勇者 on a 1080x1920 MuMu instance."""
from __future__ import annotations

import json
import logging
import math
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from . import vision as V
from .adb import AdbClient


class BotError(RuntimeError):
    pass


# Input coordinates are native pixels for the current 1080x1920 MuMu window.
MAP_BUTTON = (680, 70)
GEAR_BUTTON = (1007, 173)
SETTINGS_OUTSIDE = (1050, 650)
AUTO_RECYCLE_BUTTON = (540, 925)
RECYCLE_CONFIRM = (540, 1100)
RECYCLE_ROW_Y = {"普通": 692, "精良": 778, "史诗": 866, "传说": 955}
RETURN_ROLE_BUTTON = (540, 1470)
ENTER_GAME_BUTTON = (540, 866)
EQUIP_TAB = (290, 1810)
BATTLE_TAB = (540, 1820)
EQUIP_SELL_BUTTON = (660, 1650)
AUTO_SELECT_BUTTON = (390, 1460)
SELL_BUTTON = (690, 1455)
SELL_FILTER_CONFIRM = (400, 1320)
SELL_RARITY_X = 313
REWARD_CONFIRM_BUTTON = (540, 1135)
DUNGEON_FREE_BUTTON = (440, 1380)
DUNGEON_VISIT_BUTTON = (625, 1380)
TASK_FIRST_CARD = (540, 560)
TASK_ACTION_BUTTON = (540, 1310)
OUTSIDE_MODAL = (1045, 1510)
AUTO_SKILL_TOGGLE = (540, 660)

# Character-select icons, read from the 12-role grid of this account.
CHARACTERS: dict[str, tuple[int, int]] = {
    "战士": (150, 1097),
    "法师": (345, 1097),
    "盗贼": (540, 1097),
    "猎人": (732, 1097),
    "圣骑士": (920, 1097),
    "术士": (150, 1336),
    "德鲁伊": (345, 1336),
    "萨满祭司": (540, 1336),
    "牧师": (732, 1336),
    "死亡骑士": (920, 1336),
    "武僧": (150, 1555),
    "魔猎手": (345, 1555),
}


@dataclass(frozen=True)
class Dungeon:
    name: str
    level: int
    badge_ref: tuple[int, int]
    click: tuple[int, int]


# The seven cream-coloured story-route bubbles are intentionally excluded:
# they have no daily free-attempt badge. These thirteen are the actual daily
# dungeons in 亡灵之地. Order: low difficulty first, which is friendlier to alts.
DUNGEONS: list[Dungeon] = [
    Dungeon("战争剧院", 400, (479, 1351), (417, 1390)),
    Dungeon("凋零废墟", 405, (677, 1330), (602, 1384)),
    Dungeon("迷雾林地", 410, (338, 1188), (265, 1240)),
    Dungeon("亡灵异界", 415, (736, 1167), (654, 1216)),
    Dungeon("权力高塔", 420, (274, 1020), (204, 1072)),
    Dungeon("堕落教堂", 425, (632, 970), (560, 1024)),
    Dungeon("深渊囚牢", 430, (979, 1101), (915, 1150)),
    Dungeon("猩红古堡", 435, (991, 879), (914, 944)),
    Dungeon("聚魂之地", 440, (658, 634), (582, 690)),
    Dungeon("永恒王座", 440, (854, 735), (760, 792)),
    Dungeon("起源之地", 445, (238, 669), (163, 724)),
    Dungeon("深渊圣所", 445, (488, 762), (421, 818)),
    Dungeon("暗影核心", 450, (563, 460), (474, 521)),
]
DUNGEON_BY_NAME = {d.name: d for d in DUNGEONS}

# Selectable dungeon scopes shown by the launcher menu.
DUNGEON_PRESETS: dict[str, tuple[str, ...]] = {
    "all": tuple(d.name for d in DUNGEONS),
    "last4": ("聚魂之地", "深渊圣所", "起源之地", "暗影核心"),
}
DUNGEON_PRESET_TITLES: dict[str, str] = {
    "all": "全部副本",
    "last4": "后4图副本",
}


def normalize_dungeon_preset(value: Any) -> str:
    """Normalize the all/last4 menu value or one of its Chinese aliases."""
    if value is None or not str(value).strip():
        return "all"
    key = str(value).strip().lower().replace(" ", "")
    aliases = {
        "all": "all",
        "全部": "all",
        "全部副本": "all",
        "所有": "all",
        "所有副本": "all",
        "全图": "all",
        "last4": "last4",
        "back4": "last4",
        "后4": "last4",
        "后4图": "last4",
        "后4图副本": "last4",
        "后四": "last4",
        "后四图": "last4",
        "后四图副本": "last4",
        "最后4图": "last4",
        "最后四图": "last4",
    }
    if key not in aliases:
        raise ValueError(
            f"未知副本范围 {value!r}，可选：all（全部副本）或 last4（后4图副本）"
        )
    return aliases[key]


@dataclass
class CharacterReport:
    character: str
    started: str
    dungeon_preset: str = "all"
    finished: str = ""
    bag_before: int | None = None
    bag_after: int | None = None
    bounty_accepted: bool = False
    bounty_claimed: bool = False
    bounty_incomplete: bool = False
    free_at_start: list[str] = field(default_factory=list)
    attempted: list[dict[str, Any]] = field(default_factory=list)
    remaining_badges: list[str] = field(default_factory=list)
    bag_sales: list[dict[str, Any]] = field(default_factory=list)
    bag_checks: list[dict[str, Any]] = field(default_factory=list)
    error: str = ""

    def finish(self) -> None:
        self.finished = datetime.now().isoformat(timespec="seconds")

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class GameController:
    def __init__(
        self,
        adb: AdbClient,
        vision: V.Vision,
        config: dict[str, Any],
        logger: logging.Logger,
        report_dir: str | Path,
    ) -> None:
        self.adb = adb
        self.vision = vision
        self.config = config
        self.log = logger
        self.report_dir = Path(report_dir)
        self.report_dir.mkdir(parents=True, exist_ok=True)
        self.auto_recycle_verified = False
        self._last_saved_state: str | None = None

    # ------------------------------------------------------------------ sensing
    def shot(self) -> V.Screen:
        return V.Screen(self.adb.screenshot())

    def classify(self, screen: V.Screen) -> str:
        return self.vision.classify(screen)

    def snapshot(self) -> tuple[str, V.Screen]:
        screen = self.shot()
        return self.classify(screen), screen

    def save_screen(self, screen: V.Screen, filename: str) -> Path:
        path = self.report_dir / filename
        screen.save(path)
        return path

    def _say_state(self, state: str, previous: str | None) -> None:
        if state != previous:
            self.log.info("界面：%s", state)

    def wait_for(
        self,
        targets: Iterable[str],
        timeout: float,
        description: str,
        interval: float = 0.55,
    ) -> tuple[str, V.Screen]:
        wanted = set(targets)
        deadline = time.monotonic() + timeout
        last = ""
        screen: V.Screen | None = None
        next_log = 0.0
        while time.monotonic() < deadline:
            state, screen = self.snapshot()
            if state in wanted:
                # Wait out the short cross-fade so pixel detectors read the
                # final brightness/colour of the new panel, not a dim frame.
                time.sleep(0.32)
                settled_state, settled_screen = self.snapshot()
                if settled_state in wanted:
                    return settled_state, settled_screen
                state, screen = settled_state, settled_screen
            if state != last:
                last = state
                if time.monotonic() >= next_log:
                    self.log.debug("等待%s，当前=%s", description, state)
                    next_log = time.monotonic() + 3.0
            time.sleep(min(interval, max(0.0, deadline - time.monotonic())))
        if screen is not None:
            self.save_screen(screen, "timeout-last-screen.png")
        raise BotError(f"等待{description}超时（{timeout:g} 秒），最后界面：{last or '无截图'}")

    # --------------------------------------------------------------- navigation
    def ensure_overworld(self, attempts: int = 28) -> V.Screen:
        """Close ordinary overlays to return to the overworld skill screen."""
        last_state = ""
        for _ in range(attempts):
            state, screen = self.snapshot()
            self._say_state(state, last_state)
            last_state = state
            if state == V.OVERWORLD:
                return screen
            if state == V.MAP:
                self.adb.tap(*MAP_BUTTON)
            elif state in (V.BAG_SELL, V.BAG_AUTOSEL):
                # The active equipment tab closes the batch-sale view.
                self.adb.tap(*EQUIP_TAB)
            elif state == V.EQUIP_MAIN:
                self.adb.tap(*BATTLE_TAB)
            elif state in (V.TASK_LIST, V.BOUNTY_ACCEPT, V.BOUNTY_DONE, V.DUNGEON_POPUP):
                self.adb.tap(*OUTSIDE_MODAL)
            elif state == V.REWARD_POPUP:
                self.adb.tap(*REWARD_CONFIRM_BUTTON)
            elif state in (V.LOADING, V.UNKNOWN, V.DUNGEON_BATTLE):
                # DUNGEON_BATTLE here is usually a brief fade/effect frame just
                # after a completed dungeon. Never abort on one frame and never
                # send blind taps; wait for the UI to settle.
                time.sleep(0.6)
                continue
            else:
                break
            time.sleep(0.55)
        raise BotError(f"无法回到游戏主界面，当前拦截界面：{last_state or '未知'}")

    def open_map(self) -> V.Screen:
        self.ensure_overworld()
        for _ in range(3):
            self.adb.tap(*MAP_BUTTON)
            state, screen = self.wait_for(
                {V.MAP, V.OVERWORLD}, 2.5, "打开亡灵之地地图"
            )
            if state == V.MAP:
                return screen
            time.sleep(0.35)
        raise BotError("点击地图按钮后没有打开亡灵之地地图")

    def close_map(self) -> V.Screen:
        state, _ = self.snapshot()
        if state == V.MAP:
            self.adb.tap(*MAP_BUTTON)
            state, screen = self.wait_for({V.OVERWORLD, V.MAP}, 3.0, "关闭地图")
            if state == V.OVERWORLD:
                return screen
        return self.ensure_overworld()

    def return_to_character_select(self) -> V.Screen:
        state, screen = self.snapshot()
        if state == V.CHAR_SELECT:
            return screen
        if state != V.SETTINGS:
            self.ensure_overworld()
            self.adb.tap(*GEAR_BUTTON)
            state, screen = self.wait_for({V.SETTINGS}, 3.0, "打开设置")
        self.adb.tap(*RETURN_ROLE_BUTTON)
        _, screen = self.wait_for({V.CHAR_SELECT}, 10.0, "返回角色选择界面")
        return screen

    def select_character(self, name: str) -> None:
        if name not in CHARACTERS:
            raise BotError(f"未知角色 {name!r}，可选：{', '.join(CHARACTERS)}")
        state, _ = self.snapshot()
        if state != V.CHAR_SELECT:
            self.return_to_character_select()
        x, y = CHARACTERS[name]
        self.adb.tap(x, y)
        time.sleep(0.55)
        self.adb.tap(*ENTER_GAME_BUTTON)
        # Loading can take several seconds. The game may resume in the overworld
        # or in an already-running dungeon, so accept either playable UI.
        deadline = time.monotonic() + 28.0
        last = ""
        while time.monotonic() < deadline:
            state, screen = self.snapshot()
            if state != last:
                self.log.debug("进入角色 %s：%s", name, state)
                last = state
            if state == V.OVERWORLD:
                self.log.info("已进入角色：%s", name)
                return
            if state == V.DUNGEON_BATTLE:
                self.log.info("%s 进入游戏时正在副本战斗中，先等待其结束", name)
                self._wait_existing_battle(timeout=150.0)
                self.log.info("已进入角色：%s", name)
                return
            time.sleep(0.65)
        self.save_screen(screen, f"enter-failed-{name}.png")
        raise BotError(f"选择 {name} 后 28 秒内未进入游戏，最后界面：{last}")

    # --------------------------------------------------- game-owned auto recycle
    def ensure_auto_recycle(self) -> None:
        if self.auto_recycle_verified:
            return
        tiers = list(
            self.config.get("auto_recycle_tiers", ["普通", "精良", "史诗", "传说"])
        )
        invalid = [x for x in tiers if x not in RECYCLE_ROW_Y]
        if not tiers or invalid:
            raise BotError(f"auto_recycle_tiers 配置无效：{tiers!r}")
        self.ensure_overworld()
        self.adb.tap(*GEAR_BUTTON)
        self.wait_for({V.SETTINGS}, 3.0, "打开设置")
        state, screen = self.snapshot()
        was_enabled = self.vision.auto_recycle_enabled(screen)
        # Always inspect the rarity rows: merely being enabled is not enough;
        # the selected tiers must also match config (game excludes jewelry from
        # its own auto-recycle, so enabling 传说 will not destroy 传说戒指项链).
        self.adb.tap(*AUTO_RECYCLE_BUTTON)
        self.wait_for({V.AUTO_RECYCLE_DIALOG}, 3.0, "打开自动回收设置")
        for _ in range(2):
            _, screen = self.snapshot()
            current = self.vision.auto_recycle_rows(screen)
            desired = {label: label in tiers for label in RECYCLE_ROW_Y}
            if current == desired:
                break
            for label in RECYCLE_ROW_Y:
                if current[label] != desired[label]:
                    self.adb.tap(540, RECYCLE_ROW_Y[label])
                    time.sleep(0.28)
            time.sleep(0.3)
        _, screen = self.snapshot()
        current = self.vision.auto_recycle_rows(screen)
        if current != {label: label in tiers for label in RECYCLE_ROW_Y}:
            self.save_screen(screen, "auto-recycle-selection-mismatch.png")
            raise BotError(f"自动回收选项未能设为 {tiers}，当前 {current}，未确认")
        self.adb.tap(*RECYCLE_CONFIRM)
        self.wait_for({V.SETTINGS}, 3.0, "保存自动回收设置")
        _, screen = self.snapshot()
        if not self.vision.auto_recycle_enabled(screen):
            self.save_screen(screen, "auto-recycle-not-enabled.png")
            raise BotError("自动回收设置未显示为已启用，已停止")
        self.log.info(
            "%s游戏内置自动回收，稀有度：%s",
            "已核验" if was_enabled else "已启用",
            "、".join(tiers),
        )
        self.adb.tap(*SETTINGS_OUTSIDE)
        self.wait_for({V.OVERWORLD}, 3.0, "关闭设置")
        self.auto_recycle_verified = True

    # ------------------------------------------- bag monitoring / auto selling
    def _open_bag(self) -> tuple[int, V.Screen]:
        self.ensure_overworld()
        for _ in range(2):
            self.adb.tap(*EQUIP_TAB)
            state, screen = self.wait_for(
                {V.EQUIP_MAIN, V.BAG_SELL}, 3.2, "打开装备"
            )
            if state == V.EQUIP_MAIN:
                self.adb.tap(*EQUIP_SELL_BUTTON)
                state, screen = self.wait_for({V.BAG_SELL}, 3.2, "打开整理售卖")
            if state == V.BAG_SELL:
                occupied = sum(
                    1 for c in self.vision.bag_cell_stats(screen) if c["occupied"]
                )
                return occupied, screen
            time.sleep(0.4)
        raise BotError("未能打开装备背包")

    def _desired_autosell_filters(self) -> list[bool]:
        """Translate auto_sell_tiers into ticks of the game's filter dropdown."""
        # Policy requested by the user: when selling, keep ONLY 远古传说
        # (all slots) and 传说戒指项链. Everything else is sellable.
        keep = list(
            self.config.get("auto_sell_keep", ["远古传说", "传说戒指项链"])
        )
        valid_keep = {"远古传说", "传说戒指项链"}
        bad = [t for t in keep if t not in valid_keep]
        if bad:
            raise BotError(f"auto_sell_keep 含未知保留项：{bad}")
        general_tiers = ["普通", "稀有", "史诗", "传说", "神话"]
        jewelry_tiers = ["普通", "稀有", "史诗", "传说"]
        wanted: list[bool] = []
        for label in V.AUTOSELL_LABELS:
            if label.startswith("项链戒指-"):
                tier = label.split("-", 1)[1]
                keep_this = tier in keep or f"{tier}戒指项链" in keep
                wanted.append(tier in jewelry_tiers and not keep_this)
            elif label == "不可用":
                # Not a rarity. Rarity filters above already include unusable
                # items; leaving this unchecked also protects unusable 远古传说.
                wanted.append(False)
            else:
                wanted.append(label in general_tiers and label not in keep)
        return wanted

    def _wait_autosell_dialog(self, timeout: float = 4.0) -> V.Screen:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(0.25)
            state, screen = self.snapshot()
            if state == V.BAG_AUTOSEL:
                return screen
        raise BotError("点击“自动选中”后未出现稀有度筛选菜单")

    def _configure_autosell_and_preview(self) -> tuple[V.Screen, list[bool], int]:
        """Open the rarity dropdown, set ticks to config, and preview selection.

        Merely saving the dropdown recomputes which bag cells get green ticks.
        Nothing is sold until the separately verified 出售 tap.
        """
        desired = self._desired_autosell_filters()
        self.adb.tap(*AUTO_SELECT_BUTTON)
        screen = self._wait_autosell_dialog()
        for attempt in range(2):
            current = self.vision.autosell_checked_rows(screen)
            if current == desired:
                break
            for idx, (have, want) in enumerate(zip(current, desired)):
                if have != want:
                    self.adb.tap(SELL_RARITY_X, V.AUTOSELL_ROW_Y[idx])
                    time.sleep(0.32)
            time.sleep(0.3)
            screen = self.shot()
        current = self.vision.autosell_checked_rows(screen)
        if current != desired:
            self.save_screen(screen, "autosell-filter-mismatch.png")
            raise BotError(
                "自动选中的稀有度勾选状态与配置不一致，未点击出售。"
                f"当前={current}，期望={desired}"
            )
        self.adb.tap(*SELL_FILTER_CONFIRM)
        deadline = time.monotonic() + 4.0
        final: V.Screen | None = None
        while time.monotonic() < deadline:
            time.sleep(0.3)
            state, frame = self.snapshot()
            if state == V.BAG_SELL:
                final = frame
                break
        if final is None:
            raise BotError("保存稀有度筛选后没有返回装备背包")
        time.sleep(0.25)
        final = self.shot()
        selected = self.vision.bag_selected_mask(final)
        occupied = sum(1 for c in self.vision.bag_cell_stats(final) if c["occupied"])
        return final, selected, occupied

    def _confirm_sale_reward(self) -> V.Screen:
        """After a sale the game shows a 恭喜获得 popup with one 确定 button."""
        for _ in range(4):
            state, screen = self.snapshot()
            if state == V.REWARD_POPUP:
                path = self.save_screen(screen, f"sale-reward-{int(time.time())}.png")
                self.log.info("出售成功，奖励结算弹窗已保存：%s", path.name)
                self.adb.tap(*REWARD_CONFIRM_BUTTON)
                time.sleep(0.65)
                continue
            if state == V.BAG_SELL:
                return screen
            time.sleep(0.45)
        raise BotError("出售后未能确认奖励弹窗并回到装备背包")

    def _auto_sell_eligible_tiers(
        self, screen: V.Screen, occupied: int
    ) -> dict[str, Any] | None:
        """Sell every non-protected item currently in the bag.

        Called on scheduled bag checks regardless of occupancy. Returns None
        when there is nothing eligible to sell (for example an empty bag or
        only protected 远古传说 / 传说戒指项链 items).
        """
        keep = list(self.config.get("auto_sell_keep", ["远古传说", "传说戒指项链"]))
        self.log.info(
            "触发背包检查（占用 %d/30），按规则出售装备；仅保留：%s",
            occupied,
            "、".join(keep),
        )
        screen, selected, occupied_now = self._configure_autosell_and_preview()
        selected_count = sum(selected)
        self.log.info("游戏按筛选自动选中 %d/%d 件装备", selected_count, occupied_now)
        if selected_count == 0:
            self.log.info(
                "当前没有符合出售规则的装备（空包或全是保留项），本次不出售，继续运行"
            )
            return None
        # Extra guard before the only destructive tap: never let a ticked slot
        # carry the bright cyan border of a protected 远古传说 item.
        if "远古传说" in keep:
            protected_ancient = []
            for idx, is_selected in enumerate(selected):
                if is_selected:
                    row, col = divmod(idx, 6)
                    if self.vision.bag_slot_has_cyan_border(
                        screen, V.BAG_XS[col], V.BAG_YS[row]
                    ):
                        protected_ancient.append(idx)
            if protected_ancient:
                self.save_screen(screen, "autosell-guard-ancient-selected.png")
                raise BotError(
                    "安全校验失败：配置要保留远古传说，但筛选仍选中了疑似青色边框槽位 "
                    f"{protected_ancient}；未出售"
                )
        before = occupied_now
        self.adb.tap(*SELL_BUTTON)
        time.sleep(0.9)
        screen = self._confirm_sale_reward()
        after = sum(1 for c in self.vision.bag_cell_stats(screen) if c["occupied"])
        if after >= before:
            self.save_screen(screen, "autosell-no-space-freed.png")
            raise BotError(f"已点击出售但背包占用没有下降：{before}→{after}")
        sale = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "before": before,
            "after": after,
            "sold": before - after,
            "kept": keep,
        }
        self.log.info(
            "自动出售完成：售出 %d 件，背包 %d→%d", before - after, before, after
        )
        return sale

    def inspect_bag(self, allow_sell: bool = True) -> dict[str, Any]:
        """Read bag occupancy; on a bag check, always sell all eligible items.

        Whether the bag is full is irrelevant. `allow_sell=False` is reserved
        for read-only diagnostics (preflight).
        """
        occupied, screen = self._open_bag()
        self.log.info("装备背包占用：%d/30", occupied)
        sale: dict[str, Any] | None = None
        if allow_sell:
            if occupied > 0:
                sale = self._auto_sell_eligible_tiers(screen, occupied)
                if sale is not None:
                    occupied = int(sale["after"])
            else:
                self.log.info("背包为空，没有可出售装备，继续运行")
        self._leave_bag()
        return {"count": occupied, "sale": sale}

    def read_bag_count(self) -> int:
        """Backward-compatible alias used by preflight/reporting."""
        return int(self.inspect_bag(allow_sell=False)["count"])

    def _leave_bag(self) -> None:
        for _ in range(3):
            state, _ = self.snapshot()
            if state == V.OVERWORLD:
                return
            if state in (V.BAG_SELL, V.BAG_AUTOSEL):
                self.adb.tap(*EQUIP_TAB)
                time.sleep(0.55)
            elif state == V.EQUIP_MAIN:
                self.adb.tap(*BATTLE_TAB)
                time.sleep(0.55)
            else:
                break
        self.ensure_overworld()

    # ------------------------------------------------------------- bounty flows
    def maybe_claim_bounty(self) -> bool:
        frame = self.ensure_overworld()
        if not self.vision.completed_bounty_likely(frame):
            return False
        self.log.info("检测到已完成的悬赏（金色任务条），打开领取奖励")
        self.adb.tap(110, 170)
        state, screen = self.wait_for(
            {V.BOUNTY_DONE, V.BOUNTY_ACCEPT}, 3.5, "打开已完成的悬赏详情"
        )
        if state != V.BOUNTY_DONE:
            self.save_screen(screen, "bounty-claim-not-done.png")
            self.adb.tap(*OUTSIDE_MODAL)
            self.ensure_overworld()
            raise BotError("任务栏显示金色，但打开后不是可完成的悬赏，未领取")
        self.adb.tap(*TASK_ACTION_BUTTON)
        time.sleep(1.0)
        frame = self.ensure_overworld()
        if self.vision.completed_bounty_likely(frame):
            self.save_screen(frame, "bounty-claim-still-gold.png")
            raise BotError("点击完成悬赏后任务条仍为金色，请检查游戏")
        self.log.info("悬赏奖励已领取")
        return True

    def accept_available_bounty(self) -> bool:
        frame = self.ensure_overworld()
        if self.vision.completed_bounty_likely(frame):
            self.maybe_claim_bounty()
            frame = self.ensure_overworld()
        link = self.vision.find_green_link(frame)
        if link is None:
            self.log.info("任务追踪栏没有出现绿色“领取任务>>”，跳过接取")
            return False
        self.adb.tap(*link)
        state, screen = self.wait_for({V.TASK_LIST}, 3.5, "打开任务清单(亡灵之地)")
        accepted = False
        for _ in range(3):
            # Let the card slide-in finish before deciding the list is empty.
            card_deadline = time.monotonic() + 1.6
            while time.monotonic() < card_deadline and not self.vision.task_list_has_card(screen):
                time.sleep(0.25)
                screen = self.shot()
            if not self.vision.task_list_has_card(screen):
                break
            self.adb.tap(*TASK_FIRST_CARD)
            state, screen = self.wait_for(
                {V.BOUNTY_ACCEPT, V.BOUNTY_DONE, V.TASK_LIST}, 3.5, "打开悬赏详情"
            )
            if state == V.BOUNTY_ACCEPT:
                self.adb.tap(*TASK_ACTION_BUTTON)
                time.sleep(0.9)
                accepted = True
                self.log.info("已接取悬赏任务，回执后继续核对任务列表")
                screen = self.shot()
                state = self.classify(screen)
                if state != V.TASK_LIST:
                    _, screen = self.wait_for({V.TASK_LIST}, 3.0, "返回任务清单")
            elif state == V.BOUNTY_DONE:
                self.log.info("发现可立即完成的悬赏，领取奖励")
                self.adb.tap(*TASK_ACTION_BUTTON)
                time.sleep(0.9)
                accepted = True
                break
            else:
                break
        self.adb.tap(*OUTSIDE_MODAL)
        time.sleep(0.5)
        self.ensure_overworld()
        if accepted:
            self.maybe_claim_bounty()
        return accepted

    # ----------------------------------------------------------- dungeon clearing
    def free_dungeons_on_map(self, screen: V.Screen) -> list[Dungeon]:
        badges = self.vision.free_badge_centres(screen)
        names: set[str] = set()
        for area, bx, by in badges:
            nearest = min(
                DUNGEONS,
                key=lambda d: math.dist((bx, by), d.badge_ref),
            )
            if math.dist((bx, by), nearest.badge_ref) > 45:
                self.log.warning("地图发现未登记的绿色角标：(%d,%d)，忽略", bx, by)
                continue
            if nearest.name not in names:
                names.add(nearest.name)
                self.log.info("免费次数角标：%s（%d）", nearest.name, area)
        return [d for d in DUNGEONS if d.name in names]

    def _wait_existing_battle(self, timeout: float = 150.0) -> V.Screen:
        deadline = time.monotonic() + timeout
        last = ""
        overworld_streak = 0
        while time.monotonic() < deadline:
            state, screen = self.snapshot()
            if state != last:
                self.log.debug("等待已有副本结束：%s", state)
                last = state
            if state == V.DUNGEON_BATTLE:
                self._check_auto_skill(screen)
            if state == V.OVERWORLD:
                overworld_streak += 1
                if overworld_streak >= 2:
                    return screen
            else:
                overworld_streak = 0
            time.sleep(0.8)
        raise BotError("已有副本战斗长时间未结束，停止以免干扰")

    def _check_auto_skill(self, screen: V.Screen) -> None:
        frac = self.vision.auto_skill_bright_fraction(screen)
        if frac >= 0.09:
            return
        self.log.info("副本自动施法圆钮为关闭状态，点击开启")
        self.adb.tap(*AUTO_SKILL_TOGGLE)
        time.sleep(0.5)
        _, screen2 = self.snapshot()
        frac2 = self.vision.auto_skill_bright_fraction(screen2)
        if frac2 < 0.09:
            self.save_screen(screen2, f"auto-skill-check-{int(time.time())}.png")
            raise BotError("点击后未能确认副本自动施法已开启")
        self.log.info("副本自动施法已开启")

    def _run_one_dungeon(self, dungeon: Dungeon) -> dict[str, Any]:
        started = time.monotonic()
        _, frame = self.snapshot()
        if self.classify(frame) != V.MAP:
            frame = self.open_map()
        self.log.info("选择副本：%s Lv.%d", dungeon.name, dungeon.level)
        self.adb.tap(*dungeon.click)
        popup_state, popup_screen = self.wait_for(
            {V.DUNGEON_POPUP, V.MAP, V.OVERWORLD, V.UNKNOWN},
            3.5,
            f"{dungeon.name} 难度/免费次数确认框",
        )
        if popup_state != V.DUNGEON_POPUP:
            self.save_screen(popup_screen, f"popup-missing-{dungeon.name}.png")
            return {
                "dungeon": dungeon.name,
                "entered": False,
                "returned": False,
                "badge_cleared": False,
                "error": f"未出现确认框（{popup_state}）",
            }
        # Hard safety gate: only the left button "免费(1/1)" is ever pressed.
        # Coordinates for the right "前往" button are defined only for clarity
        # and are deliberately never used.
        self.adb.tap(*DUNGEON_FREE_BUTTON)
        clicked_at = time.monotonic()
        entered = False
        auto_checked = False
        retried_free = False
        overworld_streak = 0
        last_state = ""
        timeout = float(self.config.get("dungeon_timeout_sec", 120))
        while time.monotonic() - clicked_at < timeout:
            state, screen = self.snapshot()
            if state != last_state:
                self.log.info("  %s：%s", dungeon.name, state)
                last_state = state
            elapsed = time.monotonic() - clicked_at
            if state == V.DUNGEON_POPUP and not entered and elapsed > 1.2 and not retried_free:
                # A tap on a fading modal can be dropped. Retry the SAME free
                # button once; never touch the paid button.
                self.log.info("  免费按钮似乎未响应，重试一次免费按钮")
                self.adb.tap(*DUNGEON_FREE_BUTTON)
                retried_free = True
                clicked_at = time.monotonic()
                continue
            if state == V.DUNGEON_BATTLE:
                overworld_streak = 0
                if not entered:
                    entered = True
                    self.log.info("  已进入副本战斗，等待自动通关")
                if not auto_checked:
                    self._check_auto_skill(screen)
                    auto_checked = True
            elif state == V.OVERWORLD and elapsed > 1.0:
                # A purple spell flash can briefly look like the overworld bar.
                # Only accept a *stable* overworld reading: three consecutive
                # frames after we really detected dungeon combat.
                if entered:
                    overworld_streak += 1
                    self.log.debug(
                        "  %s：主界面稳定确认 %d/3", dungeon.name, overworld_streak
                    )
                    if overworld_streak >= 3:
                        self.log.info("  副本流程结束并返回主界面（%.1f 秒）", elapsed)
                        return {
                            "dungeon": dungeon.name,
                            "entered": True,
                            "returned": True,
                            "duration_sec": round(time.monotonic() - started, 1),
                            "error": "",
                        }
                else:
                    overworld_streak = 0
            elif state in (V.LOADING, V.UNKNOWN, V.DUNGEON_POPUP, V.MAP):
                overworld_streak = 0
            elif state == V.REWARD_POPUP:
                overworld_streak = 0
                self.log.info("  发现奖励结算弹窗，点击确定后继续观察")
                self.adb.tap(*REWARD_CONFIRM_BUTTON)
                time.sleep(0.45)
            else:
                self.log.warning("  战斗中检测到其他界面：%s（继续观察）", state)
            time.sleep(0.62)
        state, screen = self.snapshot()
        self.save_screen(screen, f"dungeon-timeout-{dungeon.name}.png")
        raise BotError(
            f"{dungeon.name} 在 {timeout:g} 秒内未返回主界面（当前 {state}），"
            "为避免重复消耗已中止"
        )

    # ---------------------------------------------------------------- per role
    def _bag_checkpoint(self, report: CharacterReport, completed_total: int) -> dict[str, Any]:
        """Inspect the bag (and sell if full) at a scheduled checkpoint only."""
        bag = self.inspect_bag(allow_sell=True)
        count = int(bag["count"])
        sale = bag.get("sale")
        occupied_before = int(sale["before"]) if sale else count
        if report.bag_before is None:
            report.bag_before = occupied_before
        report.bag_after = count
        if sale:
            report.bag_sales.append(sale)
        report.bag_checks.append(
            {
                "after_dungeons": completed_total,
                "checked_at": datetime.now().isoformat(timespec="seconds"),
                "occupied_before": occupied_before,
                "occupied_after": count,
                "sold": int(sale["sold"]) if sale else 0,
            }
        )
        self.log.info(
            "背包检查点：已打完 %d 个副本 → 占用 %d/30%s",
            completed_total,
            count,
            f"，自动出售 {sale['sold']} 件"
            if sale
            else ("，背包为空，无可卖装备" if count == 0 else "，全是保留项或无可用装备，未出售"),
        )
        return bag

    def process_character(self, name: str) -> CharacterReport:
        report = CharacterReport(
            character=name, started=datetime.now().isoformat(timespec="seconds")
        )
        self.log.info("========== 开始处理角色：%s ==========", name)
        preset = normalize_dungeon_preset(self.config.get("dungeon_preset", "all"))
        allowed_dungeon_names = DUNGEON_PRESETS[preset]
        report.dungeon_preset = preset
        self.log.info(
            "副本范围：%s（%s）",
            DUNGEON_PRESET_TITLES[preset],
            "、".join(allowed_dungeon_names),
        )
        self.ensure_overworld()
        self.ensure_auto_recycle()
        manage_bag = bool(self.config.get("manage_bag", True))
        bag_check_every = int(self.config.get("bag_check_every_n_dungeons", 5) or 5)
        if bag_check_every < 1:
            raise BotError("bag_check_every_n_dungeons 必须 >= 1")
        self.log.info(
            "背包策略：每打完 %d 个副本检查一次；该角色全部副本结束后再检查一次",
            bag_check_every,
        )
        if self.config.get("claim_bounties", True):
            try:
                self.maybe_claim_bounty()
                report.bounty_accepted = self.accept_available_bounty()
                if report.bounty_accepted:
                    self.log.info("悬赏任务已接取；先检查是否已经满足提交条件")
                    report.bounty_claimed = self.maybe_claim_bounty()
            except BotError as exc:
                self.log.warning("悬赏接取阶段异常：%s", exc)
                report.error = f"bounty_accept: {exc}"
                self.ensure_overworld()
        frame = self.open_map()
        all_free = self.free_dungeons_on_map(frame)
        all_free_by_name = {d.name: d for d in all_free}
        free = [all_free_by_name[n] for n in allowed_dungeon_names if n in all_free_by_name]
        report.free_at_start = [d.name for d in free]
        self.log.info(
            "%s 在「%s」范围内当前有 %d 个带免费角标的副本：%s",
            name,
            DUNGEON_PRESET_TITLES[preset],
            len(free),
            "、".join(d.name for d in free) or "无",
        )
        max_runs = int(self.config.get("max_runs_per_character", 0) or 0)
        attempted_names: set[str] = set()
        completed_total = 0
        since_bag_check = 0
        for dungeon in free:
            if max_runs and len(report.attempted) >= max_runs:
                self.log.info("达到本次每角色最大副本次数 %d，停止该角色", max_runs)
                break
            if dungeon.name in attempted_names:
                continue
            tried = {
                "dungeon": dungeon.name,
                "entered": False,
                "returned": False,
                "badge_cleared": False,
                "error": "",
            }
            try:
                tried.update(self._run_one_dungeon(dungeon))
                time.sleep(0.55)
                if self.config.get("claim_bounties", True):
                    if self.maybe_claim_bounty():
                        report.bounty_claimed = True
                frame = self.open_map()
                remaining_all = {d.name for d in self.free_dungeons_on_map(frame)}
                remaining_scoped = sorted(
                    n for n in allowed_dungeon_names if n in remaining_all
                )
                tried["badge_cleared"] = dungeon.name not in remaining_all
                tried["remaining_badges"] = remaining_scoped
                report.remaining_badges = remaining_scoped
                if tried["entered"] and not tried["badge_cleared"]:
                    self.log.warning(
                        "%s 已返回主界面但免费角标仍在；本次不会重复进入", dungeon.name
                    )
                elif tried["badge_cleared"]:
                    self.log.info("%s 免费角标已消失，确认本次免费次数已消耗", dungeon.name)
            except BotError as exc:
                self.log.error("处理 %s 失败：%s", dungeon.name, exc)
                tried["error"] = str(exc)
                report.attempted.append(tried)
                report.error = f"{dungeon.name}: {exc}"
                # Do not continue blindly while an unknown dialog may be open.
                break
            report.attempted.append(tried)
            attempted_names.add(dungeon.name)
            if tried.get("entered") and tried.get("returned"):
                completed_total += 1
                since_bag_check += 1
            # Scheduled checkpoint: only after each N completed dungeons.
            if manage_bag and since_bag_check >= bag_check_every:
                since_bag_check = 0
                try:
                    self._bag_checkpoint(report, completed_total)
                except BotError as exc:
                    self.log.error(
                        "第 %d 个副本后的背包检查/自动出售失败：%s", completed_total, exc
                    )
                    report.error = (
                        (report.error + " | " if report.error else "")
                        + f"bag after {completed_total} dungeons: {exc}"
                    )
                    try:
                        self.ensure_overworld()
                    except Exception:
                        pass
                    break
        # Draw the final task state and try one last claim.
        try:
            self.close_map()
            if self.config.get("claim_bounties", True):
                if self.maybe_claim_bounty():
                    report.bounty_claimed = True
                _state, frame = self.snapshot()
                # When a bounty is still in progress the tracker is not gold.
                report.bounty_incomplete = bool(
                    report.bounty_accepted
                    and not report.bounty_claimed
                    and not self.vision.completed_bounty_likely(frame)
                )
            # Final checkpoint after ALL dungeons for this character. If the
            # count is a multiple of N it was already checked above; do not
            # open the bag twice at the end.
            if manage_bag and since_bag_check > 0:
                since_bag_check = 0
                try:
                    self._bag_checkpoint(report, completed_total)
                except BotError as exc:
                    self.log.warning("全部副本结束后的背包处理失败：%s", exc)
                    report.error = (report.error + " | " if report.error else "") + f"bag: {exc}"
                    try:
                        self.ensure_overworld()
                    except Exception:
                        pass
        except BotError as exc:
            self.log.error("角色收尾阶段异常：%s", exc)
            report.error = (report.error + " | " if report.error else "") + str(exc)
        report.finish()
        return report

    # ------------------------------------------------------------- full session
    def run(self, characters: list[str]) -> list[CharacterReport]:
        reports: list[CharacterReport] = []
        state, _ = self.snapshot()
        self.log.info("运行开始，初始界面：%s", state)
        try:
            self.return_to_character_select()
            for name in characters:
                self.return_to_character_select()
                self.select_character(name)
                report = self.process_character(name)
                reports.append(report)
                bag_summary = (
                    f"{report.bag_before}→{report.bag_after}"
                    if report.bag_checks
                    else "未检查"
                )
                self.log.info(
                    "角色 %s 完成：进入副本%d，角标消失%d，悬赏接取=%s，领取=%s，背包%s，检查%d次",
                    name,
                    sum(1 for x in report.attempted if x.get("entered")),
                    sum(1 for x in report.attempted if x.get("badge_cleared")),
                    report.bounty_accepted,
                    report.bounty_claimed,
                    bag_summary,
                    len(report.bag_checks),
                )
                self._write_report(reports, "in-progress")
                if report.error and self.config.get("stop_on_error", True):
                    self.log.error("角色 %s 有错误，按 stop_on_error 配置停止：%s", name, report.error)
                    break
        finally:
            self._write_report(reports, "final")
            try:
                self.return_to_character_select()
            except Exception as exc:
                self.log.warning("收尾时未能回到角色选择界面：%s", exc)
        return reports

    def _write_report(self, reports: list[CharacterReport], suffix: str) -> None:
        path = self.report_dir / f"report-{suffix}.json"
        payload = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "characters": [r.as_dict() for r in reports],
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
