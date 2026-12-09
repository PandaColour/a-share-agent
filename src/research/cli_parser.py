# -*- coding: utf-8 -*-
"""
V2/Legacy CLI 参数定义（R-014 / CAP-13）。

抽离 argparse 便于单测；仅支持多智能体引擎；旧量化参数明确拒绝。
"""

from __future__ import annotations

import argparse
from src.utils.app_config import get_output_dir
from typing import Sequence

LEGACY_MODES = frozenset({"select", "hold", "both", "backtest", "research"})
V2_MODES = frozenset({"select", "hold", "both", "industry", "tracking", "evaluate", "review", "article", "weekly_article"})
ALL_MODES = tuple(sorted(V2_MODES))


class CliValidationError(ValueError):
    """可诊断的 CLI 参数错误。"""

    def __init__(self, message: str, *, exit_code: int = 2) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class _BackendAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        namespace.backend_explicit = True


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="A股多智能体研究系统（旧量化引擎已停用）")
    parser.add_argument(
        "--mode",
        type=str,
        default="both",
        choices=sorted(V2_MODES),
        help=(
            "select=大盘新闻选股；hold=股票池逐股预测；both=依次执行选股和预测；review=周末复盘；article=写公众号草稿；weekly_article=写复盘公众号；evaluate=真实预测结算"
        ),
    )
    parser.add_argument(
        "--engine",
        type=str,
        default="v2",
        choices=["v2"],
        help="仅支持 v2 多智能体研究引擎",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default=None,
        help="输出根目录，默认读取 config.json 的 output_dir；包含 hold_stock.json、大盘与各股票日报",
    )
    parser.add_argument(
        "--as-of",
        type=str,
        default=None,
        help="V2 研究 as_of（YYYY-MM-DD）；缺省用当日",
    )
    parser.add_argument(
        "--data-identity",
        type=str,
        default="real",
        choices=["real"],
        help="仅允许真实行情和 Agent，数据缺失直接报错",
    )
    parser.add_argument(
        "--task-id",
        type=str,
        default=None,
        help="V2 任务 ID；缺省自动生成",
    )
    # ---- R-016 真实验证扩展（CAP-13 薄接入；仅V2）----
    parser.add_argument(
        "--evidence-tier",
        type=str,
        default=None,
        choices=["real"],
        help="R-016：证据层级；若指定则对齐/覆盖 --data-identity",
    )
    parser.add_argument(
        "--validate-env",
        action="store_true",
        help="R-016：仅输出环境能力矩阵（版本/契约/认证/结果分列）",
    )
    parser.add_argument(
        "--r016-validate",
        action="store_true",
        help="已停用的集成演示参数；真实运行请用 select/hold/both",
    )
    parser.add_argument(
        "--forward-settle",
        action="store_true",
        help="R-016：前向结算（可配合 --record-id / --archive-db）",
    )
    parser.add_argument(
        "--record-id",
        type=str,
        default=None,
        help="R-016：前向档案 prediction_id（同记录恢复结算）",
    )
    parser.add_argument(
        "--archive-db",
        type=str,
        default=None,
        help="R-016：预测档案 SQLite 路径（禁止 Legacy backtest.db）",
    )
    # ---- 生产装配 / 触发（R-014/R-013 接线；仅V2）----
    parser.add_argument(
        "--work-dir",
        type=str,
        default=None,
        help="V2 持久工作目录（watchlist/档案/编排状态）；缺省输出目录下 v2_work",
    )
    parser.add_argument(
        "--state-dir",
        type=str,
        default=None,
        help="保留的历史参数；旧周期演示入口已停用",
    )
    parser.add_argument(
        "--price-source",
        type=str,
        default="auto",
        choices=["auto", "real"],
        help="结算价格源：auto / real，均只能使用真实行情",
    )
    parser.add_argument(
        "--events-file",
        type=str,
        default=None,
        help="保留的历史参数；当前选股由真实在线新闻驱动",
    )
    parser.add_argument(
        "--volume-price-file",
        type=str,
        default=None,
        help="保留的历史参数；当前预测只使用真实行情",
    )
    parser.add_argument(
        "--hold-stock-path",
        type=str,
        default=None,
        help="股票池路径；固定为输出目录下 hold_stock.json",
    )
    parser.add_argument(
        "--symbols",
        type=str,
        default=None,
        help="已停用：研究范围由大盘选股与输出目录下 hold_stock.json 决定",
    )
    parser.add_argument(
        "--research-as-of",
        type=str,
        default=None,
        help="保留的历史参数；历史重放入口已停用",
    )
    parser.add_argument('--cleanup-after-article', action='store_true', help='公众号成功生成后清理昨日及以前可重建的过程文件')
    parser.add_argument('--holding-symbol', default=None, help='仅重新分析股票池中这一只符合持股分析条件的股票；仅 hold 模式')
    parser.add_argument("--resume-selection-run", default=None, metavar="PATH",
                        help="复用已有真实选股run的冻结快照与阶段结果，仅select/both；不重新采集新闻")
    parser.set_defaults(backend_explicit=False)
    parser.add_argument("--backend", choices=["codex", "claude", "dsh"], default="dsh", action=_BackendAction, help="真实研究 Agent 后端")
    parser.add_argument("--agent-config", default=None, help="研究角色后端设置 JSON 文件")
    parser.add_argument("--role-backends", default=None, help='角色后端覆盖 JSON，例如 {"PRICE":"codex","RISK":"claude"}')
    return parser


_V2_ONLY_FLAGS = (
    ("forward_settle", "--forward-settle"),
    ("validate_env", "--validate-env"),
    ("r016_validate", "--r016-validate"),
    ("state_dir", "--state-dir"),
    ("events_file", "--events-file"),
    ("volume_price_file", "--volume-price-file"),
)


def _validate_mode_engine(mode: str, engine: str) -> None:
    if engine != "v2":
        raise CliValidationError("旧量化引擎已停用，仅支持 v2")
    if mode not in V2_MODES:
        raise CliValidationError(f"engine=v2 不支持 mode={mode}；允许: {sorted(V2_MODES)}")


def _validate_v2_only_flags(args: argparse.Namespace, engine: str) -> None:
    for attr, flag in _V2_ONLY_FLAGS:
        if getattr(args, attr, None) and engine != "v2":
            raise CliValidationError(f"{flag} 需要 --engine v2")


def validate_cli_args(args: argparse.Namespace) -> None:
    """校验 mode/engine 组合；非法则抛 CliValidationError。"""
    if getattr(args, "research_generate_factors", False):
        raise CliValidationError("旧因子生成已停用")
    if getattr(args, "engine", "v2") != "v2":
        raise CliValidationError("旧量化引擎已停用，仅支持 v2")
    mode = str(args.mode)
    engine = str(getattr(args, "engine", "v2") or "v2")
    _validate_mode_engine(mode, engine)
    if getattr(args, 'holding_symbol', None):
        from src.utils.hold_stock_io import validate_stock_symbol
        if mode != 'hold':
            raise CliValidationError('--holding-symbol 只允许 --mode hold')
        try:
            args.holding_symbol = validate_stock_symbol(args.holding_symbol)
        except ValueError as exc:
            raise CliValidationError(str(exc)) from exc
    if getattr(args, 'resume_selection_run', None) and mode not in {'select', 'both'}:
        raise CliValidationError('--resume-selection-run 只允许 --mode select/both')
    identity = str(getattr(args, "data_identity", "real") or "real")
    evidence_tier = getattr(args, "evidence_tier", None)
    if evidence_tier:
        identity = str(evidence_tier)
        args.data_identity = identity
    if identity != "real" or getattr(args, "price_source", "auto") == "mock":
        raise CliValidationError("仅允许真实数据，禁止 Mock 或模拟降级")
    if getattr(args, 'symbols', None):
        raise CliValidationError('股票范围由 outputs/hold_stock.json 决定，--symbols 已停用')
    if getattr(args, 'hold_stock_path', None):
        from pathlib import Path
        root = get_output_dir(args.output_dir)
        if Path(args.hold_stock_path).resolve() != root / 'hold_stock.json':
            raise CliValidationError('股票池固定为输出目录下 hold_stock.json，请使用 --output-dir 指定根目录')
    if any(getattr(args, key, None) for key in ('events_file', 'volume_price_file', 'state_dir', 'research_as_of')):
        raise CliValidationError('旧事件重放入口已停用；选股必须获取真实在线市场与新闻')
    if getattr(args, 'r016_validate', False):
        raise CliValidationError('模拟集成验证入口已停用；可使用 --validate-env 检查真实环境')
    if mode == 'evaluate' and not getattr(args, 'forward_settle', False):
        raise CliValidationError('真实预测结算须使用 --forward-settle')
    _validate_v2_only_flags(args, engine)
    from src.research.agent_settings import resolve_agent_settings
    try:
        settings = resolve_agent_settings(args)
    except (OSError, ValueError) as exc:
        raise CliValidationError(str(exc)) from exc
    args.backend = settings['default_backend']
    args.role_backends = settings['role_backends']
    args._agent_settings_resolved = True


def parse_cli_argv(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    validate_cli_args(args)
    return args
