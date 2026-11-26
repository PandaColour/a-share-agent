"""Common report contract at the desktop process/display boundary."""
import math
from src.research.report_narratives import validate_business_model


def _validate_hotspots(report, symbols):
    hotspots = report.get('hotspots')
    if hotspots is None:
        if report.get('report_version') == 2 and report.get('report_kind') == 'selection':
            raise ValueError('新版选股报告缺少 hotspots')
        return
    if not isinstance(hotspots, list):
        raise ValueError('报告热点集合必须为列表')
    seen = set()
    for hotspot in hotspots:
        if not isinstance(hotspot, dict):
            raise ValueError('报告热点必须为对象')
        for key in ('id', 'name', 'heat_reason'):
            if not isinstance(hotspot.get(key), str) or not hotspot[key].strip():
                raise ValueError(f'报告热点缺少 {key}')
        if hotspot['id'] in seen:
            raise ValueError('报告热点重复')
        seen.add(hotspot['id'])
        validate_business_model(hotspot.get('business_model'))
        for key in ('evidence_ids', 'selected_symbols'):
            values = hotspot.get(key)
            if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
                raise ValueError(f'报告热点 {key} 必须为字符串列表')
        if not set(hotspot['selected_symbols']) <= symbols:
            raise ValueError('报告热点包含未入选股票')


def validate_report_identity(report):
    """Reject explicit provenance conflicts before publishing or displaying real reports."""
    if report.get('data_identity') != 'real':
        raise ValueError('仅展示真实数据报告，模拟或身份不明的报告已拒绝')
    scopes = [report]
    for row in report.get('stocks', []):
        if isinstance(row, dict):
            detail = row.get('decision_detail') or {}
            if not isinstance(detail, dict) or not isinstance(detail.get('meta', {}), dict):
                raise ValueError('决策数据身份元数据格式无效')
            scopes.extend([row, detail, detail.get('meta', {})])
    for scope in scopes:
        if (scope.get('data_identity', 'real') != 'real'
                or any(key in scope and scope[key] is not False for key in ('mock', 'is_mock'))):
            raise ValueError('真实报告数据身份冲突：包含模拟或身份无效的结果')


def validate_report(report):
    if not isinstance(report, dict) or report.get('ok') is not True:
        raise ValueError('报告未成功完成，拒绝作为成功结果展示')
    rows = report.get('stocks')
    if not isinstance(rows, list):
        raise ValueError('报告 stocks 格式无效')
    validate_report_identity(report)
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('symbol'), str) or not row['symbol'].strip():
            raise ValueError('报告股票代码无效')
        if row['symbol'] in seen:
            raise ValueError('报告包含重复股票')
        seen.add(row['symbol'])
        if 'holding_analysis' in row:
            from src.research.holding_contracts import validate_holding_result
            validate_holding_result(row)
        if 'monitor' in row and type(row['monitor']) is not bool:
            raise ValueError('监控标志必须为布尔值')
        for key in ('predicted_return_5d_pct', 'actual_return_5d_pct'):
            value = row.get(key)
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)):
                raise ValueError('报告涨跌幅必须为有限数值或缺失')
        band = row.get('forecast_range_5d_pct')
        if band is not None and (not isinstance(band, (list, tuple)) or len(band) != 2
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in band)
            or band[0] > band[1]):
            raise ValueError('预测区间无效')
    _validate_hotspots(report, seen)
    if report.get('report_kind') == 'selection' and report.get('report_version', 1) >= 4:
        from src.research.attention_contracts import validate_process_report
        validate_process_report(report)
    return report
