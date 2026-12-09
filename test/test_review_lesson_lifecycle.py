import copy
import json
from pathlib import Path
import pytest
from src.research import review_feedback


def report(day='2026-09-01', task='review-a', **changes):
    return dict({'ok':True, 'data_identity':'real', 'report_kind':'review', 'as_of':day,
        'generated_at':day+'T18:00:00+08:00', 'task_id':task, 'summary':'研究反馈', 'metrics':{},
        'lessons':[{'topic':'订单兑现','observation':'交付晚于预期','adjustment':'核验回款',
            'verification':'下一次公告验证','applicability':'订单驱动的设备企业','evidence_ids':['history:one']}],
        'lesson_updates':[], 'limitations':[], 'evaluations':[]}, **changes)


def archive(root, r):
    from src.research.review_lessons import archive_review
    return archive_review(root,r)


def read(root, at='2026-11-20'):
    return review_feedback.load_review_feedback(root,at)


def entries(feedback):
    return {r['id']:r for r in feedback['lesson_registry']}


def test_new_lesson_pending_and_cumulative_not_overwritten(tmp_path):
    archive(tmp_path,report())
    first=read(tmp_path,'2026-09-02')
    assert first['lessons']==[]
    assert first['pending_lessons'][0]['status']=='PENDING'
    original=first['pending_lessons'][0]
    archive(tmp_path,report('2026-09-08','review-b'))
    assert len(read(tmp_path,'2026-09-09')['pending_lessons'])==2
    assert entries(read(tmp_path,'2026-09-09'))[original['id']]['original']==original['original']


def test_expiry_without_another_review_is_not_invalidation(tmp_path):
    archive(tmp_path,report())
    before=read(tmp_path,'2026-09-02')['pending_lessons'][0]
    archive(tmp_path,report('2026-09-08','review-b',lessons=[],lesson_updates=[{
        'lesson_id':before['id'],'status':'ACTIVE','reason':'新报告支持适用条件','evidence_ids':['history:two']}]))
    assert len(read(tmp_path,'2026-09-09')['lessons'])==1
    expired=read(tmp_path,'2026-10-07')
    assert expired['lessons']==[] and expired['expired_lessons'][0]['status']=='EXPIRED'
    assert expired['expired_lessons'][0]['history'][-1]['status']=='EXPIRED'
    assert read(tmp_path,'2026-09-09')['lessons'][0]['status']=='ACTIVE'


def test_invalidation_retains_original_and_evidence_and_cannot_revive(tmp_path):
    archive(tmp_path,report())
    lesson=read(tmp_path,'2026-09-02')['pending_lessons'][0]
    change={'lesson_id':lesson['id'],'status':'INVALID','reason':'后续反例推翻原判断','evidence_ids':['evaluation:two']}
    archive(tmp_path,report('2026-09-08','review-b',lessons=[],lesson_updates=[change]))
    feedback=read(tmp_path,'2026-09-09')
    assert not feedback['lessons'] and not feedback['pending_lessons']
    old=feedback['retired_lessons'][0]
    assert old['original']==lesson['original'] and old['history'][-1]['reason']==change['reason']
    assert old['history'][-1]['evidence_ids']==['evaluation:two']
    with pytest.raises(ValueError):
        archive(tmp_path,report('2026-09-10','review-c',lessons=[],lesson_updates=[dict(change,status='ACTIVE')]))
    assert read(tmp_path,'2026-09-11')['retired_lessons'][0]['status']=='INVALID'


def test_replacement_links_new_lesson_without_deleting_old(tmp_path):
    archive(tmp_path,report())
    old=read(tmp_path,'2026-09-02')['pending_lessons'][0]
    archive(tmp_path,report('2026-09-08','review-b',lesson_updates=[{
        'lesson_id':old['id'],'status':'SUPERSEDED','reason':'缩小适用条件','evidence_ids':['history:two'],
        'replacement_id':'new:1'}]))
    feedback=read(tmp_path,'2026-09-09')
    assert feedback['retired_lessons'][0]['replacement_id']==feedback['pending_lessons'][0]['id']
    assert len(entries(feedback))==2


def test_failed_archive_no_change_and_idempotent_success(tmp_path):
    path=archive(tmp_path,report())
    original=path.read_bytes()
    assert archive(tmp_path,report())==path
    assert archive(tmp_path,report('2026-09-08','review-b',ok=False)) is None
    assert path.read_bytes()==original
    with pytest.raises(ValueError):
        archive(tmp_path,report(summary='不许同编号覆盖原档'))
    assert len(entries(read(tmp_path)))==1


def test_tampered_archive_rejected_not_treated_as_no_experience(tmp_path):
    path=archive(tmp_path,report())
    data=json.loads(path.read_text());data['report']['lessons'][0]['adjustment']='篡改'
    path.write_text(json.dumps(data))
    assert read(tmp_path)['status']=='INVALID'
    assert read(tmp_path)['lessons']==[]


def test_validation_requires_known_current_evidence_and_lesson(tmp_path):
    from src.research.weekend_review import validate_review_lessons
    archive(tmp_path,report())
    previous=read(tmp_path,'2026-09-02')
    lesson=previous['pending_lessons'][0]
    context={'evidence_ids':['evaluation:new'],'review_feedback':previous}
    update={'lesson_id':lesson['id'],'status':'INVALID','reason':'被反例推翻','evidence_ids':['evaluation:new']}
    payload={'summary':'核验完成','lessons':[],'lesson_updates':[update]}
    assert validate_review_lessons(payload,context)['lesson_updates']==[update]
    for bad in [dict(update,evidence_ids=['invented']),dict(update,lesson_id='missing'),dict(update,reason=''),
                dict(update,status='DELETE'),dict(update,status='SUPERSEDED')]:
        with pytest.raises(ValueError):
            validate_review_lessons(dict(payload,lesson_updates=[bad]),context)


def test_legacy_feedback_imports_as_pending_and_survives_next_review(tmp_path):
    from test_review_feedback import feedback_files
    from src.research.review_feedback import preserve_legacy_feedback
    source,_=feedback_files(tmp_path)
    before=read(tmp_path,'2026-11-21')
    assert before['lessons']==[] and len(before['pending_lessons'])==1
    preserve_legacy_feedback(tmp_path)
    archive(tmp_path,report('2026-11-22','review-new'))
    assert len(read(tmp_path,'2026-11-23')['pending_lessons'])==2
    # The immutable archive contains its own original evidence, not just a mutable pointer.
    source.unlink()
    assert len(read(tmp_path,'2026-11-23')['pending_lessons'])==2


def test_weekend_html_and_markdown_show_status_due_reason_and_history(tmp_path):
    from src.research.weekend_review import review_markdown, review_metrics
    from src.qt.weekend_report import weekend_review_html
    archive(tmp_path,report())
    old=read(tmp_path,'2026-09-02')['pending_lessons'][0]
    archive(tmp_path,report('2026-09-08','review-b',lessons=[],lesson_updates=[{
        'lesson_id':old['id'],'status':'INVALID','reason':'反例推翻原结论','evidence_ids':['history:two']}]))
    r=report(lessons=[],status='SUCCESS',errors=[],history={},metrics=review_metrics([]),
             lesson_registry=read(tmp_path,'2026-09-09')['lesson_registry'])
    for output in [review_markdown(r),weekend_review_html(r)]:
        assert '已失效' in output and old['id'] in output
        assert '反例推翻原结论' in output and '订单驱动的设备企业' in output
        assert old['review_due_at'] in output and '待验证' in output


def test_retention_never_deletes_lesson_archives(tmp_path):
    from src.research.report_retention import cleanup_analysis_reports
    from datetime import datetime
    from zoneinfo import ZoneInfo
    path=archive(tmp_path,report())
    original=path.read_bytes()
    cleanup_analysis_reports(tmp_path,now=datetime(2026,11,21,tzinfo=ZoneInfo('Asia/Shanghai')))
    assert path.read_bytes()==original


def test_pending_evaluation_cannot_confirm_or_disprove_experience(tmp_path):
    from src.research.weekend_review import validate_review_lessons
    archive(tmp_path,report())
    previous=read(tmp_path,'2026-09-02')
    context={'evidence_ids':['evaluation:pending'],'review_feedback':previous,
             'evaluations':[{'id':'evaluation:pending','status':'PENDING'}]}
    for status in ['ACTIVE','INVALID']:
        payload={'summary':'待核验','lessons':[],'lesson_updates':[{
            'lesson_id':previous['pending_lessons'][0]['id'],'status':status,
            'reason':'不能由未到期预测证明','evidence_ids':['evaluation:pending']}]}
        with pytest.raises(ValueError,match='未到期'):
            validate_review_lessons(payload,context)


def test_full_review_then_evidence_based_invalidation_and_next_analysis(tmp_path,monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from types import SimpleNamespace
    from test_weekend_review import seed_history, PricePort, Runtime, args
    from src.research import weekend_review as review
    seed_history(tmp_path)
    class Clock(datetime):
        current=datetime(2026,11,10,19,tzinfo=ZoneInfo('Asia/Shanghai'))
        @classmethod
        def now(cls,tz=None):
            return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)
    monkeypatch.setattr(review,'datetime',Clock)
    first=review.run_weekend_review(args(tmp_path),price_port=PricePort(),runtime=Runtime())
    assert first['ok'] and first['lesson_registry'][0]['status']=='PENDING'
    old_id=first['lesson_registry'][0]['id']
    first_archive=list((tmp_path/'复盘/经验档案').glob('*.json'))[0]
    original_bytes=first_archive.read_bytes()
    class Recheck(Runtime):
        def execute(self,task,message):
            context=json.loads((Path(task.output_dir)/'inputs/context.json').read_text())
            assert context['review_feedback']['lesson_registry'][0]['id']==old_id
            assert 'lesson_updates' in message
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload={
                'task_id':task.task_id,'snapshot_id':task.snapshot_id,'as_of':task.as_of,
                'summary':'后续证据反驳旧经验','lessons':[], 'lesson_updates':[{
                    'lesson_id':old_id,'status':'INVALID','reason':'原建议缺少适用条件，反例已出现',
                    'evidence_ids':[next(r['history_id'] for r in context['evaluations'] if r['review_role']=='NEW_THIS_WEEK')]}],
                'stock_reviews':[{'symbol':'000001.SZ','summary':'本周新增反证','evidence_ids':[next(r['history_id'] for r in context['evaluations'] if r['review_role']=='NEW_THIS_WEEK')]}],
                'hotspot_reviews':[]})
    source=tmp_path/'000001.SZ/2026-11-02.json'
    new_report=json.loads(source.read_text())
    new_report.update(task_id='new-evidence',as_of='2026-11-16',generated_at='2026-11-16T19:00:00+08:00')
    (source.parent/'2026-11-16.json').write_text(json.dumps(new_report))
    Clock.current=datetime(2026,11,17,19,tzinfo=ZoneInfo('Asia/Shanghai'))
    options=args(tmp_path);options.as_of='2026-11-17T18:00:00+08:00'
    second=review.run_weekend_review(options,price_port=PricePort(),runtime=Recheck())
    assert second['ok'] and second['lesson_registry'][0]['status']=='INVALID'
    assert first_archive.read_bytes()==original_bytes
    next_input=read(tmp_path,'2026-11-18')
    assert next_input['lessons']==[] and next_input['retired_lessons'][0]['id']==old_id
    assert len(list((tmp_path/'复盘/经验档案').glob('*.json')))==2


def test_replacement_cycle_and_empty_reason_rejected(tmp_path):
    from src.research.review_lessons import validate_updates
    archive(tmp_path,report())
    archive(tmp_path,report('2026-09-08','review-b'))
    rows=read(tmp_path,'2026-09-09')['pending_lessons']
    updates=[{'lesson_id':rows[i]['id'],'status':'SUPERSEDED','reason':'换用新观点',
        'evidence_ids':['history:one'],'replacement_id':rows[1-i]['id']} for i in range(2)]
    with pytest.raises(ValueError):
        validate_updates(updates,rows,[],allowed={'history:one'})


def test_same_evidence_cannot_keep_extending_active_lesson(tmp_path):
    from src.research.review_lessons import validate_updates
    archive(tmp_path,report())
    row=read(tmp_path,'2026-09-02')['pending_lessons'][0]
    for status in ['ACTIVE','PENDING']:
        with pytest.raises(ValueError,match='新证据'):
            validate_updates([{'lesson_id':row['id'],'status':status,'reason':'重复确认',
                'evidence_ids':['history:one']}],[row],[],allowed={'history:one'})
