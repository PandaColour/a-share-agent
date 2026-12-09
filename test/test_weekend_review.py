"""Offline regression coverage for point-in-time weekly review."""
from datetime import datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from src.research import weekend_review as review
from src.research.evaluation.price_port import OhlcBar

SYMBOL = '000001.SZ'
SESSIONS = ['2026-11-02', '2026-11-03', '2026-11-04', '2026-11-05',
            '2026-11-06', '2026-11-09', '2026-11-10', '2026-11-11']


def forecast(**overrides):
    return dict({'id': 'evaluation:one:week', 'symbol': SYMBOL, 'horizon': 'week',
                 'horizon_sessions': 5, 'anchor_date': '2026-11-02',
                 'generated_at': '2026-11-02T19:00:00+08:00',
                 'predicted_return_pct': 3, 'range_pct': [-20, 20],
                 'source_report': 'history.json'}, **overrides)


def bars():
    # Fixed adjustment scale: historical reported qfq price is intentionally irrelevant.
    return [OhlcBar(day, value, value, value, value) for day, value in
            [('2026-11-02', 100), ('2026-11-09', 110), ('2026-11-10', 90)]]


def test_exact_endpoint_and_fixed_scale_keep_old_wide_range():
    item = review.evaluate_forecast(forecast(), bars(), SESSIONS, '2026-11-10T18:00:00+08:00')
    assert item['status'] == 'MATURED'
    assert item['due_date'] == '2026-11-09'
    assert item['actual_return_pct'] == pytest.approx(10)
    assert item['error_pp'] == pytest.approx(7)
    assert item['interval_hit'] is True
    assert item['direction_hit'] is True
    assert item['range_pct'] == [-20, 20]
    assert item['range_width_pp'] == 40


def test_missing_due_bar_is_unavailable_not_next_available_session():
    item = review.evaluate_forecast(forecast(), [bars()[0], bars()[2]], SESSIONS,
                                    '2026-11-10T18:00:00+08:00')
    assert item['status'] == 'DATA_UNAVAILABLE'
    assert item['actual_return_pct'] is None


@pytest.mark.parametrize('generated', ['2026-11-09T15:00:00+08:00', '2026-11-10T09:00:00+08:00', '2026-11-09'])
def test_reconstructed_overdue_forecast_excluded(generated):
    item = review.evaluate_forecast(forecast(generated_at=generated), bars(), SESSIONS,
                                    '2026-11-10T18:00:00+08:00')
    assert item['status'] == 'POSTHOC_EXCLUDED'
    assert item['actual_return_pct'] is None


def test_intraday_endpoint_remains_pending_even_if_bar_exists():
    item = review.evaluate_forecast(forecast(), bars(), SESSIONS, '2026-11-09T14:59:00+08:00')
    assert item['status'] == 'PENDING'
    assert item['actual_return_pct'] is None


def test_future_dates_clamped_to_actual_now():
    now = datetime(2026, 11, 9, 11, tzinfo=ZoneInfo('Asia/Shanghai'))
    assert review.review_cutoff('2026-11-09', now=now) == now
    assert review.review_cutoff('2099-01-01', now=now) == now


def test_unsupported_calendar_and_unknown_generation_are_not_scored():
    assert review.evaluate_forecast(forecast(), bars(), [], '2026-11-10')['status'] == 'DATA_UNAVAILABLE'
    assert review.evaluate_forecast(forecast(generated_at=None), bars(), SESSIONS,
                                     '2026-11-10')['status'] == 'PUBLICATION_UNKNOWN'


class PricePort:
    def __init__(self, values=None):
        self.values = bars() if values is None else values
        self.client = self

    def query(self, api, params, fields):
        assert api == 'trade_cal'
        start = datetime.strptime(params['start_date'], '%Y%m%d')
        end = datetime.strptime(params['end_date'], '%Y%m%d')
        days = [start+timedelta(days=i) for i in range((end-start).days+1)]
        return [{'exchange': 'SSE', 'cal_date': d.strftime('%Y%m%d'),
                 'is_open': int(d.date().isoformat() in SESSIONS)} for d in days]

    def get_bars(self, symbol, start, end):
        return [bar for bar in self.values if start <= bar.date <= end]


class Runtime:
    def __init__(self, invalid=False):
        self.calls = []
        self.invalid = invalid

    def execute(self, task, message):
        context = json.loads((Path(task.output_dir)/'inputs/context.json').read_text())
        assert Path(context['raw_input_path']).exists()
        assert task.timeout_seconds is None
        self.calls.append(task)
        lesson = {'topic': '区间覆盖', 'observation': '历史区间过宽需结合样本核验',
                  'evidence_ids': ['invented'] if self.invalid else [context['evaluations'][0]['id']],
                  'adjustment': '下一轮以催化兑现条件解释区间', 'verification': '后续到期样本继续核对', 'applicability':'本股',
                  'level':'STOCK', 'symbols':[SYMBOL], 'hotspots':[]}
        return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'), payload={
            'task_id': task.task_id, 'as_of': task.as_of, 'snapshot_id': task.snapshot_id,
            'summary': '到期结果与原研究存在偏差，样本有限。', 'lessons': [lesson],
            'stock_reviews':[{'symbol':s,'summary':'对照本周变化','evidence_ids':[r['id'] for r in context['evaluations'] if r['symbol']==s and r['review_role']!='BACKGROUND']} for s in context['focus_symbols']],
            'hotspot_reviews':[]})


def seed_history(root):
    (root/'hold_stock.json').write_text(json.dumps({'hold_stocks': [
        {'symbol': SYMBOL, 'buy_flag': 'watch', 'first_selected_at': '2026-11-02T09:00:00+08:00'}]}))
    path = root/SYMBOL/'2026-11-02.json'
    path.parent.mkdir()
    path.write_text(json.dumps({'ok': True, 'data_identity': 'real', 'report_kind': 'prediction',
        'task_id': 'historical', 'as_of': '2026-11-02', 'generated_at': '2026-11-02T19:00:00+08:00',
        'stocks': [{'symbol': SYMBOL, 'last_bar_date': '2026-11-02', 'reference_close': 10,
                    'predicted_return_5d_pct': 3, 'forecast_range_5d_pct': [-20, 20]}]}))
    return path


def args(root):
    return SimpleNamespace(output_dir=str(root), as_of='2026-11-10T18:00:00+08:00', backend='dsh')


def test_run_saves_immutable_inputs_outcome_and_feedback_without_mutating_history(tmp_path):
    source = seed_history(tmp_path)
    original, pool = source.read_bytes(), (tmp_path/'hold_stock.json').read_bytes()
    runtime = Runtime()
    report = review.run_weekend_review(args(tmp_path), price_port=PricePort(), runtime=runtime)
    assert report['ok'] is True
    assert report['report_kind'] == report['mode'] == 'review'
    assert report['metrics']['matured_count'] == 1
    assert source.read_bytes() == original
    assert (tmp_path/'hold_stock.json').read_bytes() == pool
    assert (tmp_path/'review_feedback.json').exists()
    assert (tmp_path/'复盘/2026-11-10.json').exists()
    assert json.loads((tmp_path/'full_analysis.json').read_text())['task_id'] == report['task_id']
    assert Path(report['artifact_path']).exists()
    assert runtime.calls[0].agent_type == 'dsh'


def test_review_agent_receives_original_monday_comparison_and_separate_metrics(tmp_path):
    source = seed_history(tmp_path)
    monday = json.loads(source.read_text())
    monday.update(task_id='prediction-monday', as_of='2026-11-09', generated_at='2026-11-09T16:00:00+08:00')
    monday['stocks'][0]['last_bar_date'] = '2026-11-09'
    (source.parent/'2026-11-09.json').write_text(json.dumps(monday))
    runtime = Runtime()
    report = review.run_weekend_review(args(tmp_path), price_port=PricePort(), runtime=runtime)
    assert report['ok']
    context = json.loads((Path(runtime.calls[0].output_dir)/'inputs/context.json').read_text())
    assert context['monday_baseline'] == report['monday_baseline']
    row, = context['monday_baseline']['holding_rows']
    assert row['source']['task_id'] == 'prediction-monday'
    assert row['week']['evaluation']['status'] == 'PENDING'
    assert row['week']['progress']['return_pct'] == pytest.approx((90/110 - 1)*100)
    assert context['monday_metrics'] == report['monday_metrics']
    assert report['monday_metrics']['matured_count'] == 0
    assert report['metrics']['matured_count'] == 1
    assert report['scope_version'] == 2
    documents = (Path(runtime.calls[0].output_dir)/'inputs/review').glob('*.json')
    assert any(json.loads(path.read_text()) == row for path in documents)


def test_data_failure_preserves_good_feedback(tmp_path):
    seed_history(tmp_path)
    feedback = tmp_path/'review_feedback.json'
    feedback.write_text('{"previous":true}')
    report = review.run_weekend_review(args(tmp_path), price_port=PricePort([]), runtime=Runtime())
    assert report['ok'] is False
    assert report['evaluations'][0]['status'] == 'DATA_UNAVAILABLE'
    assert feedback.read_text() == '{"previous":true}'


def test_no_history_needs_no_agent_and_keeps_previous_learning(tmp_path):
    (tmp_path/'hold_stock.json').write_text('{"hold_stocks":[]}')
    feedback = tmp_path/'review_feedback.json'
    feedback.write_text('{"previous":true}')
    runtime = Runtime()
    report = review.run_weekend_review(args(tmp_path), price_port=PricePort(), runtime=runtime)
    # Invalid legacy feedback is explicitly reported; it must not be silently replaced.
    assert report['ok'] is False and report['status'] == 'PARTIAL'
    assert report['lessons'] == []
    assert report['metrics']['matured_count'] == 0
    assert not runtime.calls
    assert feedback.read_text() == '{"previous":true}'


def test_invalid_agent_evidence_uses_new_task_directory_and_preserves_feedback(tmp_path, monkeypatch):
    seed_history(tmp_path)
    monkeypatch.setattr(review, '_max_retries', lambda: 1)
    runtime = Runtime(invalid=True)
    report = review.run_weekend_review(args(tmp_path), price_port=PricePort(), runtime=runtime)
    assert report['ok'] is False
    assert len(runtime.calls) == 2
    assert len({task.task_id for task in runtime.calls}) == 2
    assert len({task.output_dir for task in runtime.calls}) == 2
    assert not (tmp_path/'review_feedback.json').exists()


def test_recorded_due_date_mismatch_excluded_instead_of_rewritten():
    item = review.evaluate_forecast(forecast(due_date='2026-11-10'), bars(), SESSIONS, '2026-11-10')
    assert item['status'] == 'CALENDAR_MISMATCH'
    assert item['due_date'] == '2026-11-10'
    assert item['derived_due_date'] == '2026-11-09'
    assert item['actual_return_pct'] is None


def test_prediction_generated_after_first_outcome_close_excluded():
    item = review.evaluate_forecast(forecast(generated_at='2026-11-04T09:00:00+08:00'),
                                    bars(), SESSIONS, '2026-11-10')
    assert item['status'] == 'POSTHOC_EXCLUDED'
    assert item['actual_return_pct'] is None


def test_partial_month_with_already_known_forecast_window_is_excluded():
    item = review.evaluate_forecast(forecast(horizon='month', horizon_sessions=20,
        generated_at='2026-11-05T18:00:00+08:00'), bars(), SESSIONS, '2026-11-10')
    assert item['status'] == 'POSTHOC_EXCLUDED'


def test_exact_interval_endpoint_uses_numerical_tolerance():
    item = review.evaluate_forecast(forecast(range_pct=[5, 10]), bars(), SESSIONS, '2026-11-10')
    assert item['interval_hit'] is True


def test_no_numeric_forecast_remains_no_forecast_before_maturity():
    item = review.evaluate_forecast(forecast(horizon='month', horizon_sessions=20,
        predicted_return_pct=None, range_pct=None), bars(), SESSIONS, '2026-11-10')
    assert item['status'] == 'NO_FORECAST'


def test_pending_month_needs_no_future_calendar():
    item = review.evaluate_forecast(forecast(horizon='month', horizon_sessions=20),
                                    bars(), SESSIONS, '2026-11-10')
    assert item['status'] == 'PENDING'
    assert item['due_date'] is None


def test_agent_cannot_inject_quantitative_metrics_or_unknown_lesson_fields():
    context = {'evidence_ids': ['evaluation:one']}
    with pytest.raises(ValueError, match='量化指标'):
        review.validate_review_lessons({'summary': '说明', 'lessons': [], 'accuracy': 1}, context)
    with pytest.raises(ValueError, match='数值统计'):
        review.validate_review_lessons({'summary': '命中率100%', 'lessons': []}, context)


def test_failed_attempt_does_not_replace_previous_success_feedback(tmp_path, monkeypatch):
    seed_history(tmp_path)
    good = review.run_weekend_review(args(tmp_path), price_port=PricePort(), runtime=Runtime())
    feedback = (tmp_path/'review_feedback.json').read_bytes()
    assert good['ok']
    monkeypatch.setattr(review, '_max_retries', lambda: 0)
    bad = review.run_weekend_review(args(tmp_path), price_port=PricePort(), runtime=Runtime(invalid=True))
    assert not bad['ok']
    assert (tmp_path/'review_feedback.json').read_bytes() == feedback
    assert Path(good['artifact_path']).exists()
    assert Path(bad['artifact_path']).exists()


def test_filtered_pool_never_invents_holdings_from_unknown_states(tmp_path):
    (tmp_path/'hold_stock.json').write_text(json.dumps({'hold_stocks': [
        {'symbol': SYMBOL, 'buy_flag': 'sell'}, {'symbol': '600519.SH', 'buy_flag': 'unknown'},
        {'symbol': '600000.SH', 'first_selected_at': '2026-10-01'}]}))
    report = review.run_weekend_review(args(tmp_path), price_port=PricePort(), runtime=Runtime())
    assert not report['history']


def test_twenty_session_month_uses_its_own_endpoint():
    sessions = [(datetime(2025, 11, 3)+timedelta(days=n)).date().isoformat() for n in range(35)
                if (datetime(2025, 11, 3)+timedelta(days=n)).weekday() < 5]
    due = sessions[20]
    values = [OhlcBar(sessions[0], 100, 100, 100, 100), OhlcBar(due, 90, 90, 90, 90)]
    item = review.evaluate_forecast(forecast(horizon='month', horizon_sessions=20,
        anchor_date=sessions[0], generated_at=sessions[0]+'T18:00:00+08:00',
        predicted_return_pct=-5, range_pct=[-11, -1]), values, sessions, '2025-12-10')
    assert item['due_date'] == due
    assert item['actual_return_pct'] == pytest.approx(-10)
    assert item['direction_hit'] is True


def test_incomplete_calendar_is_truthful_failure(tmp_path):
    seed_history(tmp_path)
    port = PricePort()
    port.query = lambda *a, **k: [{'exchange': 'SSE', 'cal_date': '20261102', 'is_open': 1}]
    report = review.run_weekend_review(args(tmp_path), price_port=port, runtime=Runtime())
    assert not report['ok']
    assert report['evaluations'][0]['status'] == 'DATA_UNAVAILABLE'
    assert report['errors']


def test_markdown_keeps_evaluation_rows_in_one_table(tmp_path):
    seed_history(tmp_path)
    report = review.run_weekend_review(args(tmp_path), price_port=PricePort(), runtime=Runtime())
    report['evaluations'] *= 2
    markdown = review.review_markdown(report)
    lines = markdown.splitlines()
    rows = [i for i, line in enumerate(lines) if line.startswith('| '+SYMBOL)]
    assert rows[1] == rows[0]+1


@pytest.mark.parametrize('fails', [False, True])
def test_generated_at_records_completion_and_feedback_is_not_visible_early(tmp_path, monkeypatch, fails):
    from src.research.review_feedback import load_review_feedback

    seed_history(tmp_path)
    started = datetime(2026, 11, 10, 18, tzinfo=ZoneInfo('Asia/Shanghai'))
    finished = started + timedelta(hours=1)

    class ControlledClock(datetime):
        current = started

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)

    class LongRunningRuntime(Runtime):
        def execute(self, task, message):
            response = super().execute(task, message)
            ControlledClock.current = finished
            if fails:
                raise RuntimeError('controlled failure after execution')
            return response

    monkeypatch.setattr(review, 'datetime', ControlledClock)
    report = review.run_weekend_review(args(tmp_path), price_port=PricePort(), runtime=LongRunningRuntime())
    assert report['ok'] is not fails
    if not fails:
        assert load_review_feedback(tmp_path, '2026-11-10T18:30:00+08:00')['status'] == 'AFTER_CUTOFF'
        # The source hash and source/feedback timestamps still agree after publication.
        assert load_review_feedback(tmp_path, '2026-11-10T19:30:00+08:00')['status'] == 'AVAILABLE'
    assert report['started_at'] == started.isoformat()
    assert report['generated_at'] == finished.isoformat()
    assert json.loads(Path(report['artifact_path']).read_text())['generated_at'] == finished.isoformat()
