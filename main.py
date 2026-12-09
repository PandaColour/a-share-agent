#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A股多智能体研究入口。旧量化引擎已停用。"""
from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path
from src.utils.app_config import get_output_dir
from zoneinfo import ZoneInfo


def main(argv=None):
    from src.research.cli_parser import CliValidationError, parse_cli_argv

    try:
        args = parse_cli_argv(argv)
    except CliValidationError as exc:
        print(f"参数错误: {exc}", file=sys.stderr)
        return exc.exit_code
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    args.as_of = args.as_of or now.date().isoformat()
    args.output_dir = str(get_output_dir(args.output_dir))
    Path(args.output_dir).mkdir(parents=True, exist_ok=True)
    print(f"多智能体研究 mode={args.mode} data_identity={args.data_identity}", flush=True)
    try:
        if args.validate_env or args.forward_settle or args.r016_validate:
            from src.research.validation.runner import run_from_cli_args
            result = run_from_cli_args(args, output_dir=args.output_dir)
            for path in result.artifacts:
                print(f"产物: {path}", flush=True)
            return 0 if result.ok else 1
        from src.research.workflow import run_research_workflow
        report = run_research_workflow(args)
        if report.get('report_kind') == 'article':
            print('公众号草稿已生成（未发布）', flush=True)
            return 0 if report.get('ok') else 1
        if args.holding_symbol:
            from src.research.daily_reports import daily_report_path
            print(f"单股分析报告: {daily_report_path(args.output_dir, symbol=args.holding_symbol)}", flush=True)
        else:
            print(f"全分析报告: {Path(args.output_dir) / 'full_analysis.json'}", flush=True)
        if not report.get('ok'):
            print('分析失败：' + '; '.join(report.get('errors', [])), file=sys.stderr, flush=True)
            return 1
        if report.get('report_kind') == 'review':
            print('周末复盘：' + report.get('summary', ''), flush=True)
            return 0
        if report.get('report_kind') == 'selection':
            print(f"本轮入选 {len(report.get('stocks', []))} 只；"
                  f"持续跟踪池 {report.get('tracking_pool_count', '未知')} 只", flush=True)
        for row in report.get("stocks", []):
            if report.get('report_kind') == 'selection':
                status = "待验证候选" if row.get("selection_status") == "PENDING" else "审核通过候选"
                print(f"{row['symbol']} {row.get('name', '')} {status}：{row.get('selection_reason', '')}", flush=True)
                continue
            value = row.get("predicted_return_5d_pct")
            prediction = f"{value:+.2f}%" if value is not None else "信息不足"
            print(f"{row['symbol']} {row.get('name', '')} 监控={'是' if row['monitor'] else '否'} 五交易日预测={prediction}", flush=True)
        return 0 if report.get("ok") else 1
    except Exception as exc:
        logging.exception("多智能体分析失败")
        print(f"分析失败: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
