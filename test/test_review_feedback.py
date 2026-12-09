import hashlib
import json
import os
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
from src.research.review_feedback import load_review_feedback


def feedback_files(root):
    report = {'ok':True,'data_identity':'real','report_kind':'review','as_of':'2026-11-20',
              'generated_at':'2026-11-20T18:00:00+08:00','task_id':'review-1',
              'summary':'订单兑现需要核实','metrics':{'matured_count':1},
              'lessons':[{'topic':'验证需求','observation':'出现偏离','evidence_ids':['evaluation:1'],
                          'adjustment':'增加交付核验','verification':'核对下一次公告'}]}
    path = root/'2026-11-20/runs/review-1/outcome.json'
    path.parent.mkdir(parents=True)
    raw = json.dumps(report,ensure_ascii=False).encode()
    path.write_bytes(raw)
    feedback = dict(report,source_report=str(path),source_sha256=hashlib.sha256(raw).hexdigest())
    (root/'review_feedback.json').write_text(json.dumps(feedback))
    return path,feedback


def test_only_verified_past_feedback_loaded(tmp_path):
    path, _ = feedback_files(tmp_path)
    result = load_review_feedback(tmp_path,'2026-11-21')
    assert result['status'] == 'AVAILABLE' and result['source_report'] == str(path)
    assert result['lessons'] == []
    assert result['pending_lessons'][0]['adjustment'] == '增加交付核验'
    assert load_review_feedback(tmp_path,'2026-11-19')['status'] == 'AFTER_CUTOFF'
    path.write_text('{}')
    assert load_review_feedback(tmp_path,'2026-11-21')['status'] == 'INVALID'


def test_feedback_edits_and_cross_output_source_cannot_override_history(tmp_path):
    _, feedback = feedback_files(tmp_path)
    feedback['lessons'][0]['adjustment'] = '未经原报告确认'
    (tmp_path/'review_feedback.json').write_text(json.dumps(feedback))
    assert load_review_feedback(tmp_path,'2026-11-21')['status'] == 'INVALID'
    other = tmp_path/'other'; other.mkdir()
    (other/'review_feedback.json').write_text(json.dumps(feedback))
    assert load_review_feedback(other,'2026-11-21')['status'] == 'INVALID'


def test_selection_agents_receive_feedback_at_each_stage(tmp_path):
    from test_industrial_selection import snapshot,payloads
    from src.research.market_selection import MarketSelectionAgents
    outputs = payloads()
    calls = []
    feedback = {'status':'AVAILABLE','lessons':[{'adjustment':'REVIEW_SENTINEL','level':'GENERAL','symbols':[],'hotspots':[]}]}
    def execute(task, *, message):
        assert 'REVIEW_SENTINEL' in message
        calls.append(task.role)
        return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload=outputs[task.role])
    agents = MarketSelectionAgents(tmp_path,settings={'default_backend':'dsh','role_backends':{}},
        runtime=SimpleNamespace(execute=execute),review_feedback=feedback)
    agents.select(snapshot())
    assert calls == ['HOTSPOT','INDUSTRY','COMPANY','SKEPTIC']


def test_review_cli_workflow_and_desktop_route(tmp_path,monkeypatch):
    from src.research.cli_parser import parse_cli_argv
    from src.research.workflow import run_research_workflow
    from src.qt.analysis_controller import AnalysisController
    from src.qt.analysis_widget import AnalysisWidget
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    args = parse_cli_argv(['--mode','review','--output-dir',str(tmp_path)])
    args.as_of = '2026-11-21'
    report = {'ok':True,'report_kind':'review','mode':'review','stocks':[]}
    received = []
    def review(options):
        received.append(options.mode)
        return report
    monkeypatch.setattr('src.research.weekend_review.run_weekend_review',review)
    assert run_research_workflow(args) == report and received == ['review']
    command = AnalysisController(tmp_path).build_command('review')
    assert command[command.index('--mode')+1] == 'review'
    widget = AnalysisWidget(tmp_path)
    try:
        widget._report_ready(report,str(tmp_path/'full_analysis.json'))
        widget._finished(0)
        assert '周末复盘完成' in widget.status_label.text()
        assert '股票池为空' not in widget.status_label.text()
    finally:
        widget.close()
