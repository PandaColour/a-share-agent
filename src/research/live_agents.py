"""真实研究角色：隔离执行、同快照输入、完整覆盖与数值校验。"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from src.agents.runtime import AgentRuntime
from src.agents.prompts import render_prompt
from src.utils.hold_stock_io import atomic_write_text
from src.research.evidence_scope import filter_evidence_records, is_business_evidence, tracking_context_records
from src.research.contracts.task import AgentTask
from src.research.agent_settings import RESEARCH_ROLES, validate_agent_settings
from src.research.report_narratives import BUSINESS_MODEL_SHAPE, validate_business_model

TRACKING_ROLES = ('PRICE', 'EVENT', 'FLOW', 'RISK')


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('预测必须是有限数值')
    if not -100 <= value <= 300:
        raise ValueError('五交易日预测超出合法范围 [-100%, 300%]')
    return float(value)


def _range(value: Any) -> list[float]:
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError('预测区间须为两个数值')
    low, high = map(_number, value)
    if low > high:
        raise ValueError('预测区间上下界倒置')
    return [low, high]


def validate_thesis_assessment(value, *, role, symbol, evidence_ids, business_evidence_ids=None):
    if not isinstance(value, dict):
        raise ValueError(f'{role}/{symbol}: 缺少 thesis_assessment 原假设验证')
    if value.get('status') not in {'SUPPORTED', 'PENDING', 'INVALIDATED', 'UNAVAILABLE'}:
        raise ValueError('长期假设验证状态无效')
    if not isinstance(value.get('reason'), str) or not value['reason'].strip():
        raise ValueError('长期假设验证缺少 reason')
    refs = value.get('evidence_ids')
    if not isinstance(refs, list) or any(not isinstance(ref, str) or ref not in evidence_ids for ref in refs):
        raise ValueError('长期假设验证引用无效证据')
    if business_evidence_ids is None:
        # Compatibility for direct callers: only host-defined same-company IDs.
        business_evidence_ids = {ref for ref in evidence_ids if ref == f'company:{symbol}'
                                 or ref.startswith(f'event:{symbol}:')}
    if value['status'] in {'SUPPORTED', 'INVALIDATED'} and not set(refs) & set(business_evidence_ids):
        raise ValueError('长期假设不能只凭五日行情确认或否定，须引用业务/事件证据')
    return dict(value)


def validate_role_rows(rows: Any, role: str, symbols: Sequence[str], evidence_ids: Mapping[str, set[str]],
                       business_evidence_ids: Mapping[str, set[str]] | None = None) -> dict[str, dict]:
    if not isinstance(rows, list):
        raise ValueError(f'{role}: stocks 必须为列表')
    result = {}
    for raw in rows:
        if not isinstance(raw, dict):
            raise ValueError(f'{role}: 股票结果必须为对象')
        row = dict(raw)
        symbol = row.get('symbol')
        if symbol not in symbols or symbol in result:
            raise ValueError(f'{role}: 未请求或重复股票 {symbol}')
        if not isinstance(row.get('conclusion'), str) or not row['conclusion'].strip():
            raise ValueError(f'{role}/{symbol}: 缺少结论')
        refs = row.get('evidence_ids')
        if not isinstance(refs, list) or not all(isinstance(r, str) and r in evidence_ids[symbol] for r in refs):
            raise ValueError(f'{role}/{symbol}: 无效证据引用')
        for key in ('positive_drivers', 'negative_drivers', 'missing_information', 'risk_flags'):
            values = row.get(key, [])
            if not isinstance(values, list) or not all(isinstance(x, str) for x in values):
                raise ValueError(f'{role}/{symbol}: {key} 必须为字符串列表')
        if role in TRACKING_ROLES and row.get('direction') not in {'BULLISH','BEARISH','NEUTRAL','UNCERTAIN'}:
            raise ValueError(f'{role}/{symbol}: 非法方向')
        if role in {'EVENT', 'RISK'}:
            row['thesis_assessment'] = validate_thesis_assessment(
                row.get('thesis_assessment'), role=role, symbol=symbol, evidence_ids=evidence_ids[symbol],
                business_evidence_ids=None if business_evidence_ids is None else business_evidence_ids[symbol])
        if role == 'INDUSTRY':
            if type(row.get('monitor_recommended')) is not bool:
                raise ValueError('monitor_recommended 必须为布尔值')
            horizon = row.get('horizon_trading_days')
            if type(horizon) is not int or not 30 <= horizon <= 120:
                raise ValueError('产业假设周期必须为30–120交易日')
            if not isinstance(row.get('invalidation_conditions'), list):
                raise ValueError('产业假设缺少失效条件')
        if role == 'SKEPTIC' and type(row.get('veto')) is not bool:
            raise ValueError('veto 必须为布尔值')
        if role in TRACKING_ROLES and row.get('status', 'SUCCESS') not in {'SUCCESS', 'UNCERTAIN'}:
            raise ValueError(f'{role}/{symbol}: 角色未成功完成')
        if role == 'PRICE':
            point = row.get('predicted_return_5d_pct')
            if point is None:
                if not row.get('missing_information'):
                    raise ValueError('缺少预测必须说明信息缺口')
                row['forecast_range_5d_pct'] = None
            else:
                if f'bars:{symbol}' not in refs:
                    raise ValueError('数值预测缺少行情证据')
                row['predicted_return_5d_pct'] = _number(point)
                band = row['forecast_range_5d_pct'] = _range(row.get('forecast_range_5d_pct'))
                if not band[0] <= point <= band[1]:
                    raise ValueError('点预测不在区间内')
                scenarios = row.get('scenarios')
                if not isinstance(scenarios, dict) or set(scenarios) != {'bull', 'base', 'bear'}:
                    raise ValueError('缺少完整三情景')
                row['scenarios'] = {key: _range(val) for key, val in scenarios.items()}
        result[symbol] = row
    if set(result) != set(symbols):
        raise ValueError(f'{role}: 股票覆盖不完整 {sorted(set(symbols)-set(result))}')
    return result


class LiveResearchAgents:
    def __init__(self, output_dir, *, backend='dsh', role_backends=None, runtime=None):
        settings = validate_agent_settings({'default_backend': backend,
                                            'role_backends': {} if role_backends is None else role_backends})
        self.role_backends = {role: settings['role_backends'].get(role, backend) for role in RESEARCH_ROLES}
        self.output_dir = Path(output_dir).resolve()
        self.backend = backend
        self.runtime = runtime or AgentRuntime()
        self.supplemental_evidence = {}

    def run_role(self, role: str, *, context: Mapping, symbols: Sequence[str], evidence_ids: Mapping[str, set[str]]) -> dict:
        from src.utils.app_config import load_app_config
        correction = ''
        for attempt in range(1, load_app_config()['agent_max_retries'] + 2):
            try:
                return self._run_role_once(role, context=context, symbols=symbols, evidence_ids=evidence_ids,
                                           attempt=attempt, correction=correction)
            except ValueError as exc:
                if '目录已有结果' in str(exc) or role not in RESEARCH_ROLES or attempt > load_app_config()['agent_max_retries']:
                    raise
                correction = ('上次返回未通过业务校验：'+str(exc)+'。请重新研究并纠正。'
                              '所有嵌套 evidence_ids 也必须逐项属于本股白名单；不属于白名单的社交或其他公司资料不能引用，即使用于说明信息不足。')
                print(f'[{role}] {", ".join(symbols)} 业务校验失败，新会话重试 {attempt}：{exc}', flush=True)

    def _run_role_once(self, role, *, context, symbols, evidence_ids, attempt, correction):
        if role not in RESEARCH_ROLES:
            raise ValueError(f'未知研究角色：{role}')
        task_id = f"{context['snapshot_id']}-{role}" + (f'-repair-{attempt}' if attempt > 1 else '')
        role_dir = self.output_dir / 'agents' / role.lower()
        task_dir = role_dir if attempt == 1 else role_dir / f'repair-{attempt}'
        task_dir.mkdir(parents=True, exist_ok=True)
        # 每个新运行使用唯一输出目录；拒绝复用陈旧 Agent 结果。
        if (task_dir / 'result.json').exists():
            raise ValueError(f'Agent 目录已有结果，请使用新的输出目录: {task_dir}')
        task = AgentTask(task_id=task_id, role=role, as_of=context['as_of'],
                         snapshot_id=context['snapshot_id'], output_dir=str(task_dir),
                         agent_type=self.role_backends[role], timeout_seconds=None,
                         metadata={'research_symbols':list(symbols)})
        atomic_write_text(task_dir/'inputs/context.json', json.dumps(context, ensure_ascii=False, indent=2, allow_nan=False))
        shape = {'symbol':'股票代码', 'conclusion':'中文结论', 'evidence_ids':['输入中已有证据ID'],
                 'missing_information':[], 'positive_drivers':[], 'negative_drivers':[], 'risk_flags':[]}
        if role == 'INDUSTRY':
            shape.update(monitor_recommended=False, horizon_trading_days=60,
                         hypothesis='长期研究假设', demand_type='real_demand/capex/speculation/unknown',
                         invalidation_conditions=['明确失效条件'])
        elif role == 'SKEPTIC':
            shape.update(veto=False)
        else:
            shape.update(direction='BULLISH/BEARISH/NEUTRAL/UNCERTAIN', status='SUCCESS/UNCERTAIN')
        if role == 'PRICE':
            shape.update(predicted_return_5d_pct=1.0, forecast_range_5d_pct=[-3, 4],
                         prediction_reason='未来五个交易日预测的证据、推导、催化和风险',
                         scenarios={'bull':[1,4], 'base':[-1,1], 'bear':[-3,-1]})
        if role in {'EVENT', 'RISK'}:
            shape['thesis_assessment'] = {'status': 'SUPPORTED/PENDING/INVALIDATED/UNAVAILABLE',
                'reason': '逐条核对原假设、验证计划及失效条件；缺原假设必须 UNAVAILABLE',
                'evidence_ids': ['当前白名单中同公司、截止时点前可得的业务证据ID；不得只引价格记录']}
        if role == 'EVENT':
            shape['business_model'] = BUSINESS_MODEL_SHAPE
        if context.get('holding_version') == 2:
            from src.research.holding_contracts import ROLE_SHAPES
            shape.update(ROLE_SHAPES.get(role, {}))
            if role == 'EVENT' and any('longitudinal' in stock for stock in context.get('stocks', {}).values()):
                from src.research.holding_history import ENTRY_REVIEW_SHAPE
                shape['entry_review'] = ENTRY_REVIEW_SHAPE
        if any(stock.get('major_events') for stock in context.get('stocks', {}).values()):
            from src.research.event_context import EVENT_ASSESSMENT_SHAPE
            shape['event_assessments'] = EVENT_ASSESSMENT_SHAPE
        from src.research.holding_prompt import indexed_context
        prompt_context = indexed_context(context, task_dir)
        instruction = render_prompt('research', role_instruction=render_prompt('role_' + role.lower()) + '\n' + correction,
            shape=json.dumps({'task_id': task_id, 'snapshot_id': context['snapshot_id'],
                              'as_of': context['as_of'], 'stocks': [shape]}, ensure_ascii=False),
            context=json.dumps(prompt_context, ensure_ascii=False, allow_nan=False))
        print(f'[{role}] {", ".join(symbols)} 开始研究', flush=True)
        result = self.runtime.execute(task, message=instruction)
        if str(result.status.value) != 'SUCCESS' or not result.payload:
            raise RuntimeError(f'{role} Agent 失败: {result.error_message or result.status}')
        supplements = result.payload.get('supplemental_evidence', [])
        self.supplemental_evidence[role] = supplements
        allowed, business_allowed = {}, {}
        for symbol in symbols:
            stock = context.get('stocks', {}).get(symbol, {})
            originals = stock.get('thesis_evidence_catalog')
            if originals is None:
                originals = (stock.get('thesis') or {}).get('evidence_catalog', [])
            current_records = tracking_context_records(stock, symbol, context['as_of'])
            eligible = filter_evidence_records([*originals, *supplements], symbol, context['as_of'])
            original_ids = {record.get('id') for record in originals if isinstance(record, dict)}
            reserved = {ref for ref in evidence_ids[symbol]
                        if ref == f'company:{symbol}' or ref.startswith(f'event:{symbol}:')}
            allowed[symbol] = ((set(evidence_ids[symbol]) - original_ids - reserved)
                               | {record['id'] for record in [*eligible, *current_records]})
            from src.research.event_context import current_event_evidence
            allowed[symbol].update(r['id'] for r in current_event_evidence(stock, context['as_of']))
            business_allowed[symbol] = {record['id'] for record in eligible if is_business_evidence(record, symbol)}
            business_allowed[symbol].update(record['id'] for record in current_records
                                            if is_business_evidence(record, symbol))
        rows = validate_role_rows(result.payload.get('stocks'), role, symbols, allowed, business_allowed)
        for row in rows.values():
            stock_context = context.get('stocks', {}).get(row['symbol'], {})
            if stock_context.get('major_events'):
                from src.research.major_events import validate_event_assessments
                validate_event_assessments(row, stock_context['major_events'], allowed[row['symbol']])
            if role in {'EVENT', 'RISK'} and not stock_context.get('thesis'):
                if row['thesis_assessment']['status'] != 'UNAVAILABLE':
                    raise ValueError('旧股票池缺少原假设，thesis_assessment 必须为 UNAVAILABLE')
            if role == 'EVENT':
                row['business_model'] = validate_business_model(row.get('business_model'))
            if role == 'PRICE' and (not isinstance(row.get('prediction_reason'), str)
                                    or not row['prediction_reason'].strip()):
                raise ValueError('PRICE 缺少 prediction_reason')
            if context.get('holding_version') == 2:
                from src.research.holding_contracts import validate_holding_role
                validate_holding_role(row, role, allowed[row['symbol']], stock_context)
        print(f'[{role}] {", ".join(symbols)} 完成，结构化结果及股票覆盖校验通过', flush=True)
        if attempt > 1:
            atomic_write_text(role_dir/'result.json', json.dumps(result.payload, ensure_ascii=False, indent=2))
            atomic_write_text(role_dir/'validated_attempt.json', json.dumps({'task_id':task_id, 'directory':str(task_dir)}))
        return rows
