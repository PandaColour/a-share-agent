from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
import pytest


def test_saturday_article_uses_review_without_reading_daily_selection(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import patch
    from src.research.wechat_article import run_article
    args = SimpleNamespace(output_dir=str(tmp_path), as_of='2026-12-05')
    runtime = object()
    with patch('src.research.wechat_article.today', return_value='2026-12-05'), \
         patch('src.research.weekly_article.run_weekly_article', return_value={'ok': True}) as weekly, \
         patch('src.research.wechat_article.collect_article_inputs') as daily:
        assert run_article(args, runtime=runtime) == {'ok': True}
        weekly.assert_called_once_with(args, runtime=runtime)
        daily.assert_not_called()


def sample():
    context = dict(as_of='2026-12-05', monday='2026-11-30', cutoff='2026-12-05T09:00:00+08:00', latest_complete_session='2026-12-04', review_task_id='review-test', sources=[],
        selection_rows=[dict(symbol='000001.SZ', name='测试公司', hotspot_roles=[], original_reason='订单增长等待兑现', quarter_outlook={}, quarter_progress={}, current_change='本周未见交付数据', validation_status='PENDING')],
        holding_rows=[dict(symbol='000001.SZ', name='测试公司', original_conclusion={'label':'下探等待'}, anchor={'date':'2026-11-27','price':10}, week={'original':{'predicted_return_pct':1,'range_pct':[-1,4]}, 'evaluation':{'status':'MATURED','actual_return_pct':6,'due_date':'2026-12-04','interval_hit':False,'direction_hit':True},'progress':{}}, month={'original':{'predicted_return_pct':3,'range_pct':[-2,10]},'evaluation':{'status':'PENDING','due_date':'2026-12-25'},'progress':{'return_pct':6,'start_date':'2026-11-27','end_date':'2026-12-04'}})],
        hotspots=[], lessons=[], metrics={}, limitations=['季度预测尚未到期'])
    text = dict(layout='weekly-review', title='订单之后，看兑现', deck='价格上涨，订单兑现仍待验证。', design={'background':'#102D36','ink':'#FFFFFF','accent':'#F4C36D'}, hotspots=[], selection_notes=[{'symbol':'000001.SZ','assessment':'仍待验证','original_summary':'订单增长，等待交付兑现。','evidence_ids':[],'reason':'缺少交付增量，不能把股价上涨当作盈利兑现。'}], holding_notes=[{'symbol':'000001.SZ','reason':'方向正确但低估涨幅，月度仍需等待到期。'}], lessons=['把产业验证和价格结果分开记录。'])
    return text, context


def test_text_schema_requires_all_rows_and_host_numbers():
    from src.research.weekly_article import validate_weekly_text
    text, context = sample()
    assert validate_weekly_text(text, context) == text
    invalid = deepcopy(text);invalid['holding_notes']=[]
    with pytest.raises(ValueError): validate_weekly_text(invalid, context)
    invalid = deepcopy(text);invalid['holding_notes'][0]['actual_return_pct']=99
    with pytest.raises(ValueError): validate_weekly_text(invalid, context)
    invalid = deepcopy(text);invalid['selection_notes'][0]['reason']='已实现收益99%'
    with pytest.raises(ValueError): validate_weekly_text(invalid, context)


def test_docx_contains_host_values_and_roundtrips(tmp_path):
    from src.research.weekly_docx import build_weekly_docx
    from src.research.wechat_docx import _embed_report, read_article_docx, article_preview
    text, context = sample()
    report=dict(ok=True,report_kind='article',mode='weekly_article',data_identity='real',task_id='weekly-test',as_of=context['as_of'],generated_at=context['cutoff'],stocks=[],errors=[],text=text,inputs=context,backend='dsh')
    path=tmp_path/'weekly.docx';path.write_bytes(_embed_report(build_weekly_docx(report),report))
    result=read_article_docx(path)
    assert result['inputs']['monday']=='2026-11-30'
    preview=article_preview(path)
    assert '测试公司' in preview and '+6.00%' in preview and '未到期' in preview
    assert '2026-11-27' in preview and '10.00' in preview
    assert '季度预测尚未到期' in preview


def test_run_uses_media_and_freezes_review_inputs(tmp_path):
    from src.research.weekly_article import run_weekly_article
    from src.research.wechat_docx import read_article_docx
    text, context = sample()
    tasks=[]
    class Runtime:
        def execute(self, task, *, message):
            tasks.append(task)
            assert '2026-11-30' in message
            return SimpleNamespace(status='SUCCESS',payload={'text':text},error_message=None)
    args=SimpleNamespace(output_dir=str(tmp_path), as_of='2026-12-05',backend='dsh',role_backends={'MEDIA':'claude'})
    with patch('src.research.weekly_article.today', return_value='2026-12-05'), patch('src.research.weekly_article.build_weekly_article_inputs',return_value=context):
        report=run_weekly_article(args,runtime=Runtime())
    assert report['ok'] and tasks[0].role=='MEDIA' and tasks[0].agent_type=='claude'
    assert read_article_docx(tmp_path/'自媒体/2026-12-05.docx')['mode']=='weekly_article'
    assert list((tmp_path/'自媒体').iterdir())==[tmp_path/'自媒体/2026-12-05.docx']


def test_no_business_evidence_cannot_claim_thesis_confirmed():
    from src.research.weekly_article import validate_weekly_text
    text, context = sample()
    text['selection_notes'][0]['assessment'] = '获得支持'
    with pytest.raises(ValueError, match='证据'):
        validate_weekly_text(text, context)


def test_archive_survives_original_retention_and_frozen_tamper_fails(tmp_path):
    import hashlib
    from src.research.weekly_article import _verify_sources
    frozen=tmp_path/'frozen.json';frozen.write_text('{}')
    digest=hashlib.sha256(frozen.read_bytes()).hexdigest()
    context={'sources':[dict(path=str(tmp_path/'removed.json'),sha256='original',provenance_only=True),dict(path=str(frozen),sha256=digest)]}
    _verify_sources(context)
    frozen.write_text('{"changed":true}')
    with pytest.raises(ValueError, match='证据'):
        _verify_sources(context)


def test_missing_forecasts_and_excluded_publication_are_readable():
    from src.research.weekly_docx import forecast_cell
    assert '未记录预测' in forecast_cell({},'一周')
    assert '事后' in forecast_cell({'original':{},'evaluation':{'status':'POSTHOC_EXCLUDED','reason':'已过预测开始时点'}},'一周')
    assert 'POSTHOC_EXCLUDED' not in forecast_cell({'original':{},'evaluation':{'status':'POSTHOC_EXCLUDED'}},'一周')


def test_price_evidence_does_not_confirm_business_thesis():
    from src.research.weekly_article import validate_weekly_text
    text, context = sample()
    context['selection_rows'][0]['evidence']=['evaluation:000001.SZ:week']
    text['selection_notes'][0].update(assessment='获得支持',evidence_ids=['evaluation:000001.SZ:week'])
    with pytest.raises(ValueError, match='业务证据'):
        validate_weekly_text(text, context)


def test_missing_original_selection_reason_is_not_invented(tmp_path):
    from src.research.weekly_docx import build_weekly_docx
    from src.research.wechat_docx import article_preview
    text, context = sample()
    context['selection_rows'][0]['original_reason']=None
    text['selection_notes'][0]['original_summary']='这是智能体补造的原始理由'
    path=tmp_path/'probe.docx';path.write_bytes(build_weekly_docx(dict(text=text,inputs=context)))
    preview=article_preview(path)
    assert '这是智能体补造的原始理由' not in preview
    assert '周一原报告未记录选股理由' in preview
