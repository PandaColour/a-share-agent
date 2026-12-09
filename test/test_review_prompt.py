import json
from src.research import weekend_review


def test_review_input_indexes_every_report_without_losing_original_content(tmp_path):
    from src.research.review_prompt import indexed_review_context
    huge={'evidence_catalog':[{'text':'原始资料'*100000}]}
    previous=[{'id':f'history:{n}','generated_at':'2026-11-23T10:00:00+08:00',
        'week':{'predicted_return_pct':-1,'reason':'REASON-'+str(n)},'thesis':huge} for n in range(3)]
    context={'stocks':{'000001.SZ':{'name':'测试','history':{'original_thesis':huge,'previous_reports':previous}}},
        'evaluations':[{'id':'evaluation:one','status':'MATURED','prediction_reason':'完整理由'*1000,
                        'actual_return_pct':2,'entry_review':huge}], 'metrics':{'matured_count':1}}
    compact=indexed_review_context(context,tmp_path)
    assert len(json.dumps(compact,ensure_ascii=False).encode())<20000
    indexed=compact['stocks']['000001.SZ']['history']['previous_reports']
    assert len(indexed)==3
    for expected,item in zip(previous,indexed):
        assert item['id']==expected['id']
        assert json.loads((tmp_path/item['full_report_file']).read_text())==expected
    thesis=compact['stocks']['000001.SZ']['history']['original_thesis']
    assert json.loads((tmp_path/thesis['full_report_file']).read_text())==huge
    evaluation=compact['evaluations'][0]
    assert evaluation['actual_return_pct']==2 and evaluation['status']=='MATURED'
    assert json.loads((tmp_path/evaluation['full_report_file']).read_text())==context['evaluations'][0]
    assert context['stocks']['000001.SZ']['history']['previous_reports']==previous


def test_review_accepts_empty_host_supplement_metadata_but_rejects_new_external_data():
    import pytest
    payload={'summary':'核验完成','lessons':[],'lesson_updates':[], 'supplemental_evidence':[]}
    assert weekend_review.validate_review_lessons(payload,{'evidence_ids':[]})['summary']=='核验完成'
    with pytest.raises(ValueError):
        weekend_review.validate_review_lessons(dict(payload,supplemental_evidence=[{'id':'new'}]),{'evidence_ids':[]})
