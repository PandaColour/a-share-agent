from test_tracking_async import wait_for_refresh
import json
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest
from src.utils import hold_stock_io as pool
from src.research.tracking_metrics import calculate_tracking_metrics,collect_tracking_metrics

QUOTE={'price':10.0,'date':'2026-11-20','source':'tushare.daily'}

def make_pool(root):
    path=root/'hold_stock.json'
    path.write_text(json.dumps({'hold_stocks':[{'symbol':'000001.SZ','buy_flag':'watch',
        'cost':0,'purchase_date':'','entry_origin':{'entered_at':'2026-11-01'}}]}))
    return path

def test_watch_point_persists_resets_and_calculates_without_historical_query(tmp_path):
    path=make_pool(tmp_path)
    pool.set_stock_tracking_status('000001.SZ','watch',watch_quote=QUOTE,hold_stock_path=path,as_of='2026-11-23T10:00:00+08:00')
    row=json.loads(path.read_text())['hold_stocks'][0]
    assert row['watch_price']==10 and row['watch_quote_date']=='2026-11-20'
    assert row['watch_started_at']=='2026-11-23T10:00:00+08:00'
    assert (row['cost'],row['purchase_date'])==(0,'')
    now=calculate_tracking_metrics(row,QUOTE,as_of='2026-11-23')
    assert now['profit_percent']==0 and now['holding_days']==0
    calls=[]
    def loader(symbol,**kw):
        calls.append(symbol);return dict(QUOTE,price=11,date='2026-11-24')
    result=collect_tracking_metrics([row],quote_loader=loader)[0]
    assert result['profit_percent']==pytest.approx(10) and calls==['000001.SZ']
    pool.set_stock_tracking_status('000001.SZ','watch',watch_quote=dict(QUOTE,price=11,date='2026-11-24'),
        hold_stock_path=path,as_of='2026-11-24T17:00:00+08:00')
    row=json.loads(path.read_text())['hold_stocks'][0]
    assert row['watch_price']==11 and row['watch_started_at'].startswith('2026-11-24')
    assert row['entry_origin']=={'entered_at':'2026-11-01'}
    pool.replace_selected_stocks([{'symbol':'000001.SZ','name':'平安','selection_reason':'test','evidence_ids':['n:1'],
        'watch_price':999}],output_dir=tmp_path,selection_metadata={'ok':True,'data_identity':'real'})
    assert json.loads(path.read_text())['hold_stocks'][0]['watch_price']==11

@pytest.mark.parametrize('quote',[None,dict(QUOTE,price=0),dict(QUOTE,price=float('nan')),dict(QUOTE,date='2026-12-01')])
def test_invalid_watch_quote_leaves_file_unchanged(tmp_path,quote):
    path=make_pool(tmp_path);before=path.read_bytes()
    with pytest.raises(ValueError):
        pool.set_stock_tracking_status('000001.SZ','watch',watch_quote=quote,hold_stock_path=path,as_of='2026-11-23')
    assert path.read_bytes()==before

def test_legacy_watch_does_not_reconstruct_price():
    row={'symbol':'000001.SZ','buy_flag':'watch','watch_started_at':'2026-11-01','cost':0}
    calls=[]
    def loader(*a,**kw): calls.append(kw);return QUOTE
    result=collect_tracking_metrics([row],quote_loader=loader)[0]
    assert result['profit_percent'] is None and len(calls)==1

def test_ui_capture_cancel_failure_and_concurrent_change(tmp_path,monkeypatch):
    from PyQt6.QtWidgets import QApplication,QWidget,QDialog
    from src.qt import watch_point as ui
    app=QApplication.instance() or QApplication([]);parent=QWidget();path=make_pool(tmp_path)
    before=path.read_bytes()
    monkeypatch.setattr(ui.WatchQuoteDialog,'exec',lambda self:QDialog.DialogCode.Rejected)
    assert not ui.record_watch_point(parent,'000001.SZ',path,can_save=lambda:True,watch_only=True)
    assert path.read_bytes()==before
    def accept(self):
        self.quote=QUOTE
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(ui.WatchQuoteDialog,'exec',accept)
    assert ui.record_watch_point(parent,'000001.SZ',path,can_save=lambda:True,watch_only=True)
    assert json.loads(path.read_text())['hold_stocks'][0]['watch_price']==10
    before=path.read_bytes()
    assert not ui.record_watch_point(parent,'000001.SZ',path,can_save=lambda:False)
    assert path.read_bytes()==before
    def race(self):
        d=json.loads(path.read_text());d['hold_stocks'][0]['buy_flag']='sell';path.write_text(json.dumps(d))
        return accept(self)
    monkeypatch.setattr(ui.WatchQuoteDialog,'exec',race)
    with pytest.raises(ValueError,match='已变化'):
        ui.record_watch_point(parent,'000001.SZ',path,can_save=lambda:True)
    assert json.loads(path.read_text())['hold_stocks'][0]['buy_flag']=='sell'
    parent.close()

def test_update_watch_button_records_price_and_immediately_shows_zero(tmp_path,monkeypatch):
    from PyQt6.QtWidgets import QApplication,QDialog,QPushButton
    from src.qt.holdings_widget import HoldingsWidget
    from src.qt.watch_point import WatchQuoteDialog
    app=QApplication.instance() or QApplication([]);path=make_pool(tmp_path)
    def accept(self): self.quote=QUOTE;return QDialog.DialogCode.Accepted
    monkeypatch.setattr(WatchQuoteDialog,'exec',accept)
    w=HoldingsWidget(tmp_path)
    wait_for_refresh(w)
    try:
        buttons=w.holdings_table.cellWidget(0,10).findChildren(QPushButton)
        next(b for b in buttons if b.text()=='更新观察点').click()
        wait_for_refresh(w)
        row=json.loads(path.read_text())['hold_stocks'][0]
        assert row['watch_price']==10
        assert w.holdings_table.item(0,4).text()=='10.00'
        assert w.holdings_table.item(0,7).text()=='+0.00%'
    finally: w.close()
