#!/usr/bin/env python3
"""异世界勇者 · MuMu 自动日常脚本。

用法：
  python bot.py preflight
  python bot.py run                       # 全角色，逐项确认后开始
  python bot.py run --characters 法师 --max-runs 1
"""
from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from yjbot.adb import AdbClient, AdbError, PACKAGE
from yjbot.game import (
    CHARACTERS,
    DUNGEONS,
    DUNGEON_PRESETS,
    DUNGEON_PRESET_TITLES,
    BotError,
    GameController,
    normalize_dungeon_preset,
)
from yjbot.vision import Vision


def _runtime_roots() -> tuple[Path, Path]:
    """Return (writable app directory, bundled resource directory).

    In a normal Python run both are the project directory. In a PyInstaller
    one-file EXE, config/logs live beside the EXE while read-only data is
    extracted to sys._MEIPASS.
    """
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
        bundle_dir = Path(getattr(sys, "_MEIPASS", app_dir)).resolve()
        return app_dir, bundle_dir
    here = Path(__file__).resolve().parent
    return here, here


ROOT, BUNDLE_ROOT = _runtime_roots()
DEFAULT_CONFIG_FILE = ROOT / "config.json"


def ensure_external_config() -> Path:
    """For the standalone EXE, create an editable config beside itself once."""
    if not DEFAULT_CONFIG_FILE.exists():
        bundled = BUNDLE_ROOT / "config.json"
        if bundled.exists() and bundled.resolve() != DEFAULT_CONFIG_FILE.resolve():
            shutil.copyfile(bundled, DEFAULT_CONFIG_FILE)
    return DEFAULT_CONFIG_FILE


def load_config(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    cfg.setdefault("adb_path", "")
    cfg.setdefault("serial", "127.0.0.1:16384")
    cfg.setdefault("characters", list(CHARACTERS))
    cfg.setdefault("start_character", "战士")
    cfg.setdefault("dungeon_preset", "all")
    cfg.setdefault("auto_recycle_tiers", ["普通", "精良", "史诗", "传说"])
    cfg.setdefault("manage_bag", True)
    cfg.setdefault("bag_check_every_n_dungeons", 5)
    cfg.setdefault("auto_sell_keep", ["远古传说", "传说戒指项链"])
    cfg.setdefault("claim_bounties", True)
    cfg.setdefault("max_runs_per_character", 0)
    cfg.setdefault("dungeon_timeout_sec", 120)
    cfg.setdefault("stop_on_error", True)
    cfg["dungeon_preset"] = normalize_dungeon_preset(cfg["dungeon_preset"])
    return cfg


def setup_logging(log_dir: Path, verbose: bool) -> tuple[logging.Logger, Path]:
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    logfile = log_dir / f"{stamp}.log"
    logger = logging.getLogger("yishijie")
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.handlers.clear()
    logger.propagate = False
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S")
    stream = logging.StreamHandler(sys.stdout)
    stream.setLevel(logging.DEBUG if verbose else logging.INFO)
    stream.setFormatter(fmt)
    file_handler = logging.FileHandler(logfile, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(fmt)
    logger.addHandler(stream)
    logger.addHandler(file_handler)
    return logger, logfile


def make_controller(cfg: dict, logger: logging.Logger, run_dir: Path) -> GameController:
    adb = AdbClient(cfg.get("adb_path", ""), cfg.get("serial", ""))
    adb.connect()
    width, height = adb.resolution()
    if (width, height) != (1080, 1920):
        raise BotError(
            f"模拟器当前分辨率为 {width}x{height}，本脚本的坐标固定为竖屏 1080x1920。"
        )
    return GameController(adb, Vision(), cfg, logger, run_dir)


def cmd_preflight(args: argparse.Namespace, cfg: dict) -> int:
    log_dir = ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    logger, _ = setup_logging(log_dir, args.verbose)
    logger.info("ADB/分辨率预检（只读，不会点击游戏）")
    controller = make_controller(cfg, logger, log_dir)
    logger.info("ADB：%s", controller.adb.adb_path)
    logger.info("设备：%s", controller.adb.serial)
    state, screen = controller.snapshot()
    logger.info("当前界面分类：%s", state)
    if state == "MAP":
        free = controller.free_dungeons_on_map(screen)
        logger.info("检测到免费副本次数：%s", "、".join(d.name for d in free) or "无")
    elif state == "BAG_SELL":
        count = sum(1 for c in controller.vision.bag_cell_stats(screen) if c["occupied"])
        logger.info("装备背包：%d/30", count)
    elif state in ("OVERWORLD", "DUNGEON_BATTLE"):
        logger.info("游戏可操作。紫色能量条比例=%.3f", controller.vision.purple_fraction(screen))
    probe = log_dir / "preflight.png"
    screen.save(probe)
    logger.info("当前截图已保存：%s", probe)
    return 0


def describe_plan(cfg: dict, chars: list[str], max_runs: int) -> str:
    preset = normalize_dungeon_preset(cfg.get("dungeon_preset", "all"))
    dungeon_names = DUNGEON_PRESETS[preset]
    lines = [
        "=" * 64,
        "异世界勇者 · MuMu 自动日常",
        f"角色（{len(chars)}）：{'、'.join(chars)}",
        f"副本选择：{DUNGEON_PRESET_TITLES[preset]}",
        f"本次目标副本（{len(dungeon_names)} 个，按顺序）：{'、'.join(dungeon_names)}",
        "区域：亡灵之地；仅进入同时带有每日免费角标的目标副本。",
        "副本策略：只点带绿色免费角标的节点，只按弹出框左侧“免费(1/1)”，"
        "每个副本本次最多一次；绝不点击右侧“前往”。",
        f"实际每角色最多运行：{max_runs if max_runs else '范围内全部带免费角标的副本'}",
        f"悬赏：自动接取可接任务，通关后领取奖励（开关：{cfg.get('claim_bounties')}）。",
        f"自动回收：启用游戏内置设置，回收稀有度 {'/'.join(cfg.get('auto_recycle_tiers', []))}；"
        "获得对应品质时自动出售。",
        f"背包检查出售：每次触发检查时直接按规则出售（不要求背包已满）；"
        f"仅保留 {'、'.join(cfg.get('auto_sell_keep', []))}，其余全部出售。",
        f"背包检查频率：每打完 {cfg.get('bag_check_every_n_dungeons', 5)} 个副本检查并出售一次，"
        "该角色全部副本结束后再检查并出售一次（不会每局都检查）。",
        "不会购买、充值、抽卡或使用付费次数。",
        "=" * 64,
    ]
    return "\n".join(lines)


def resolve_character_base(cfg: dict, requested: str) -> list[str]:
    """Build the selected, de-duplicated role list before applying a start."""
    configured = [str(x).strip() for x in cfg.get("characters", []) if str(x).strip()]
    invalid_configured = [x for x in configured if x not in CHARACTERS]
    if invalid_configured:
        raise BotError(
            f"config.json 的 characters 含未知角色：{invalid_configured}。"
            f"可选：{'、'.join(CHARACTERS)}"
        )
    requested = requested.strip() if requested else "all"
    if requested == "all":
        base = configured
    else:
        base = [x.strip() for x in requested.replace("，", ",").split(",") if x.strip()]
    invalid = [x for x in base if x not in CHARACTERS]
    if invalid or not base:
        raise BotError(
            f"角色名无效：{invalid or requested!r}。可选：{'、'.join(CHARACTERS)}"
        )
    # Preserve order while removing duplicates.
    return list(dict.fromkeys(base))


def rotate_from_character(chars: list[str], start: str | None) -> list[str]:
    """Return a cyclic rotation so `start` is processed first, then its successors."""
    if not start:
        return list(chars)
    if start not in chars:
        raise BotError(
            f"起始角色 {start!r} 不在本次角色列表中：{'、'.join(chars)}"
        )
    index = chars.index(start)
    return chars[index:] + chars[:index]


def prompt_start_character(chars: list[str], default: str) -> str | None:
    """Console picker used by --pick-start (number, exact name, or unique prefix)."""
    print("\n请选择从哪个角色开始刷（从所选角色起按列表顺序循环，每个角色仍只处理一次）：")
    for index, name in enumerate(chars, 1):
        mark = "  ← 默认" if name == default else ""
        print(f"  {index:>2}. {name}{mark}")
    while True:
        try:
            answer = input(f"输入序号或角色名（直接回车 = {default}）：").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n未选择角色，已取消。")
            return None
        if not answer:
            return default
        if answer.isdigit():
            number = int(answer)
            if 1 <= number <= len(chars):
                return chars[number - 1]
        else:
            if answer in chars:
                return answer
            matches = [name for name in chars if name.startswith(answer)]
            if len(matches) == 1:
                return matches[0]
            if len(matches) > 1:
                print(f"“{answer}”匹配多个角色：{'、'.join(matches)}，请输入序号或完整名称。")
                continue
        print(f"输入无效，请输入 1-{len(chars)} 的序号或列表中的角色名。")


def prompt_dungeon_preset(default: str) -> str | None:
    """Console selector for the all/last4 dungeon scope."""
    default = normalize_dungeon_preset(default)
    options = [
        ("all", "全部副本（所有带每日免费角标的日常副本）"),
        (
            "last4",
            "后4图副本（" + "、".join(DUNGEON_PRESETS["last4"]) + "）",
        ),
    ]
    print("\n请选择要刷的副本范围：")
    for index, (key, label) in enumerate(options, 1):
        mark = "  ← 默认" if key == default else ""
        print(f"  {index}. {label}{mark}")
    while True:
        try:
            answer = input(f"输入序号（直接回车 = {DUNGEON_PRESET_TITLES[default]}）：").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n未选择副本范围，已取消。")
            return None
        if not answer:
            return default
        if answer in {"1", "2"}:
            return options[int(answer) - 1][0]
        try:
            return normalize_dungeon_preset(answer)
        except ValueError:
            print("输入无效，请输入 1（全部副本）或 2（后4图副本）。")


def cmd_run(args: argparse.Namespace, cfg: dict) -> int:
    if args.max_runs is not None:
        if args.max_runs < 0:
            raise BotError("--max-runs 不能小于 0（0 表示不限制）")
        cfg["max_runs_per_character"] = args.max_runs
    base = resolve_character_base(cfg, args.characters)
    cli_start = args.start_character.strip() if args.start_character else None
    if cli_start and cli_start not in base:
        raise BotError(
            f"起始角色 {cli_start!r} 不在本次角色列表中：{'、'.join(base)}"
        )
    configured_start = str(cfg.get("start_character") or "").strip()
    default_start = cli_start or (configured_start if configured_start in base else base[0])
    start = cli_start or (configured_start if configured_start in base else None)
    if args.pick_start:
        picked = prompt_start_character(base, default_start)
        if picked is None:
            return 2
        start = picked
    chars = rotate_from_character(base, start)
    if args.dungeon_preset:
        cfg["dungeon_preset"] = normalize_dungeon_preset(args.dungeon_preset)
    if args.pick_dungeons:
        picked_preset = prompt_dungeon_preset(cfg.get("dungeon_preset", "all"))
        if picked_preset is None:
            return 2
        cfg["dungeon_preset"] = picked_preset
    if start and start != (base[0] if base else ""):
        print(f"起始角色：{start}；本次处理顺序：{' → '.join(chars)}")
    elif args.pick_start:
        print(f"起始角色：{chars[0]}；本次处理顺序：{' → '.join(chars)}")
    max_runs = int(cfg.get("max_runs_per_character", 0) or 0)
    print(describe_plan(cfg, chars, max_runs))
    if not args.yes:
        if not sys.stdin.isatty():
            print("非交互环境必须显式加 --yes 才可操作游戏。")
            return 2
        try:
            answer = input("将操作真实游戏并消耗每日免费次数，是否开始？输入 YES 继续：").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n已取消。")
            return 2
        if answer != "YES":
            print("已取消。")
            return 2

    run_dir = ROOT / "logs" / datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    logger, logfile = setup_logging(run_dir, args.verbose)
    (run_dir / "config-used.json").write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    logger.info("本次运行目录：%s", run_dir)
    controller = make_controller(cfg, logger, run_dir)
    controller._write_report([], "in-progress")
    try:
        reports = controller.run(chars)
    except KeyboardInterrupt:
        logger.warning("用户中止。脚本不会补点或重试，正在保存已有记录。")
        return 130
    except (BotError, AdbError) as exc:
        logger.error("运行中止：%s", exc)
        return 1
    finally:
        # Controller writes its final JSON inside run(); also keep the log path visible.
        logger.info("日志：%s", logfile)

    print("\n" + "=" * 64)
    print("运行汇总")
    for report in reports:
        entered = sum(1 for x in report.attempted if x.get("entered"))
        cleared = sum(1 for x in report.attempted if x.get("badge_cleared"))
        bag_text = (
            f"{report.bag_before}→{report.bag_after}"
            if report.bag_checks
            else "未检查（无已完成副本）"
        )
        print(
            f"  {report.character}：免费副本角标消失 {cleared}/{len(report.attempted)}，"
            f"悬赏 接取={report.bounty_accepted} 领取={report.bounty_claimed}"
            f"{' 未完成' if report.bounty_incomplete else ''}，"
            f"背包 {bag_text}（检查 {len(report.bag_checks)} 次）"
            f"，检查时自动出售 {sum(int(x.get('sold', 0)) for x in report.bag_sales)} 件"
            + (f"，错误：{report.error}" if report.error else "")
        )
    print(f"详细报告：{run_dir / 'report-final.json'}")
    print("=" * 64)
    if any(r.error for r in reports) or len(reports) < len(chars):
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="异世界勇者 MuMu 自动日常：免费副本、悬赏、自动回收、角色切换"
    )
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command")

    pre = sub.add_parser("preflight", help="只读检查 ADB、分辨率与当前界面")
    pre.add_argument("--verbose", action="store_true")

    run = sub.add_parser("run", help="执行日常自动化")
    run.add_argument(
        "--characters",
        default="all",
        help="逗号分隔角色名，或 all（使用 config.json 中的角色列表）",
    )
    run.add_argument(
        "--max-runs",
        type=int,
        default=None,
        help="仅本次覆盖：每个角色最多进入几个免费副本（0 表示全部）",
    )
    run.add_argument(
        "--start-character",
        default=None,
        help="指定起始角色（从它开始按配置顺序循环处理全部角色）",
    )
    run.add_argument(
        "--pick-start",
        action="store_true",
        help="启动时显示角色菜单，交互选择从哪个角色开始（桌面快捷方式使用）",
    )
    run.add_argument(
        "--dungeon-preset",
        default=None,
        help="本次副本范围：all（全部副本）或 last4（后4图：聚魂之地、深渊圣所、起源之地、暗影核心）",
    )
    run.add_argument(
        "--pick-dungeons",
        action="store_true",
        help="启动时显示副本范围菜单，交互选择全部副本或后4图副本（桌面快捷方式使用）",
    )
    run.add_argument("--yes", action="store_true", help="跳过交互确认")
    run.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        # Double-click/no arguments: the friendly default is the guarded run.
        args = parser.parse_args(["run", "--verbose"] if args.verbose else ["run"])
    try:
        config_path = args.config.resolve() if args.config else ensure_external_config()
        cfg = load_config(config_path)
        if args.command == "preflight":
            return cmd_preflight(args, cfg)
        if args.command == "run":
            return cmd_run(args, cfg)
        parser.print_help()
        return 2
    except (BotError, AdbError, FileNotFoundError, ValueError, KeyError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    exit_code = main()
    # When double-clicked, keep the console open long enough to read the result.
    if getattr(sys, "frozen", False) and len(sys.argv) == 1:
        try:
            input("按回车键退出…")
        except (EOFError, KeyboardInterrupt):
            pass
    raise SystemExit(exit_code)
