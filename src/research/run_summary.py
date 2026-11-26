"""Desktop/CLI shared result presentation; predictions are never actual returns."""
from __future__ import annotations
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from src.research.report_narratives import narrative_markdown, selection_pool_summary

PREDICTION_NOTE = '5交易日百分比为相对各股基准收盘的期末目标涨跌，不是从当前时点起的剩余涨幅；非实际收益，实际收益需到期后结算。'


def write_summary(report, output_dir):
    from src.research.desktop_report import validate_report_identity
    validate_report_identity(report)
    from src.utils.hold_stock_io import atomic_write_text
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    report.setdefault('generated_at', datetime.now(ZoneInfo('Asia/Shanghai')).isoformat())
    selection = report.get('report_kind') == 'selection'
    report.setdefault('prediction_note', '本次选股，未执行持股五日预测。' if selection else PREDICTION_NOTE)
    atomic_write_text(root / 'full_analysis.json', json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    if selection:
        lines = [f"# 大盘与新闻选股 {report.get('as_of', '')}", '',
                 f"执行状态：{'成功' if report.get('ok') else '失败'}；真实数据", '', str(report.get('market_summary', '')), '']
        if report.get('report_version', 1) < 4:
            lines += [selection_pool_summary(report), '', '| 股票 | 名称 | 入选理由 |', '|---|---|---|']
            lines += [f"| {row['symbol']} | {row.get('name', '')} | {row.get('selection_reason', '')} |" for row in report.get('stocks', [])]
        lines += [''] + narrative_markdown(report)
        lines += ['', report['prediction_note']] + [f'错误：{error}' for error in report.get('errors', [])]
        atomic_write_text(root / 'full_analysis.md', '\n'.join(lines)+'\n')
        return report
    lines = [f"# 多智能体分析 {report.get('as_of', '')}", '',
             f"数据身份：{report['data_identity']}；{report['prediction_note']}", '',
             '| 股票 | 名称 | 纳入监控 | 基准日期 / 收盘价 | 5交易日期末目标涨跌（相对基准） | 预测区间 | 结论 / 预测状态 |',
             '|---|---|---|---|---:|---|---|']
    for row in report.get('stocks', []):
        point = row.get('predicted_return_5d_pct')
        band = row.get('forecast_range_5d_pct')
        pred = f'{point:+.2f}%' if point is not None else '信息不足'
        interval = f'{band[0]:+.2f}% ～ {band[1]:+.2f}%' if band else '—'
        conclusion = (row.get('holding_analysis') or {}).get('final_conclusion') or {}
        state = conclusion.get('label') or row.get('forecast_status', '')
        lines.append(f"| {row['symbol']} | {row.get('name','')} | {'是' if row['monitor'] else '否'} | {row.get('last_bar_date','未知')} / {row.get('reference_close','未知')} | {pred} | {interval} | {state} |")
    lines += ['', '监控理由：', '']
    lines += [f"- {row['symbol']}：{row.get('monitor_reason', '')}" for row in report.get('stocks', [])]
    lines += [''] + narrative_markdown(report)
    lines += ['', '数据缺口：'] + [f'- {item}' for item in report.get('limitations', [])]
    lines += ['', '执行错误：'] + [str(error) for error in report.get('errors', [])]
    atomic_write_text(root / 'full_analysis.md', '\n'.join(lines)+'\n')
    return report


def write_mock_summary(result, output_dir):
    payload = result.payload
    rows = []
    members = set()
    for source in payload.get('research_sources', []):
        for member in source.get('members', []):
            members.add(member.get('stock_code') or member.get('symbol'))
    forecasts = {f['stock_code']: f for f in payload.get('forecasts', [])}
    for decision in result.decisions:
        symbol = decision['stock_code']
        forecast = forecasts.get(symbol, {}).get('forecast', {})
        band = None
        for scene in forecast.get('scenarios', []):
            if str(scene.get('kind')).upper() == 'RANGE':
                try:
                    band = [float(v)*100 for v in scene['return_range'].split('~')]
                except (ValueError, KeyError):
                    pass
        rows.append({'symbol':symbol, 'name':symbol, 'monitor':symbol in members,
                     'monitor_reason':'模拟工作流结果，仅供软件验证',
                     'predicted_return_5d_pct':sum(band)/2 if band else None,
                     'forecast_range_5d_pct':band, 'forecast_status':'MOCK',
                     'decision':decision.get('status'), 'actual_return_5d_pct':None})
    return write_summary({'ok':True, 'data_identity':result.data_identity,
                          'as_of':payload.get('as_of'), 'stocks':rows,
                          'limitations':result.limitations, 'errors':[],
                          'artifact_path':result.artifact_path}, output_dir)
