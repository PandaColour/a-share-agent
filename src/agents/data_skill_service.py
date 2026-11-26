"""Host-side read-only data bridge; CLI workspaces never receive credentials."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import re
import threading
from uuid import uuid4
from zoneinfo import ZoneInfo

from src.research.tushare_data import API_URL, TushareResearchClient, TushareTransportError
from src.research.tushare_skill import validate_query, validate_rows
from src.research.evidence_scope import source_timestamp, evidence_available_at
from src.research.industrial_evidence import (EvidenceUnavailable, OfficialDisclosureClient,
    SEARCH_URL, cutoff_datetime)
from src.utils.hold_stock_io import atomic_write_text

_QUERY_LOCK = threading.Lock()


class DataSkillService:
    def __init__(self, workspace, *, as_of, symbols=None, client=None, allow_current_observation=False):
        self.workspace = Path(workspace).resolve()
        self.root = self.workspace / '.data_requests'
        self.as_of = as_of
        self.symbols = symbols
        self.client = client
        self.allow_current_observation = allow_current_observation is True
        self._records = []
        self._stop = threading.Event()
        self._thread = None
        self._processed = set()
        self._queries = 0
        self.disclosures = OfficialDisclosureClient()
        self._announcements = {}
        # Freeze the input before the model process starts; model edits cannot
        # create host provenance for a changed snapshot.
        self._base_snapshot = None
        base_path = self.workspace/'inputs/base_data.json'
        if (not (self.workspace/'inputs').is_symlink() and not base_path.is_symlink()
                and base_path.is_file() and base_path.stat().st_size <= 64*1024*1024):
            try:
                self._base_snapshot = json.loads(base_path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                pass
        for name in ('requests', 'responses', 'evidence'):
            (self.root/name).mkdir(parents=True, exist_ok=True)

    def __enter__(self):
        # Never execute requests left behind by an earlier process/session.
        self._processed.update(p.name for p in (self.root/'requests').glob('*.json'))
        self._thread = threading.Thread(target=self._serve, daemon=True, name='tushare-data-skill')
        self._thread.start()
        self._write(self.root/'service.json', {'running':True, 'as_of':self.as_of})
        return self

    def __exit__(self, *args):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
        self._write(self.root/'service.json', {'running':False, 'as_of':self.as_of})

    def evidence(self):
        # These in-memory records, never model-written files, establish provenance.
        return deepcopy(self._records)

    @staticmethod
    def _write(path, value):
        atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))

    def _base_stock(self, params):
        snapshot = self._base_snapshot
        if not isinstance(snapshot, dict) or snapshot.get('data_identity') != 'real':
            raise EvidenceUnavailable('base_snapshot_missing_or_not_real')
        if cutoff_datetime(snapshot.get('as_of','')) != cutoff_datetime(self.as_of):
            raise EvidenceUnavailable('base_snapshot_cutoff_mismatch')
        rows = [row for row in snapshot.get('universe', [])
                if isinstance(row,dict) and row.get('ts_code') == params['ts_code']]
        if len(rows) != 1:
            raise EvidenceUnavailable('base_stock_missing_or_duplicate')
        row = deepcopy(rows[0])
        validate_rows('base_stock', [row], params, self.as_of)
        quote = row.get('daily_quote')
        if quote is not None:
            if not isinstance(quote, dict) or not quote.get('trade_date'):
                raise EvidenceUnavailable('base_quote_invalid')
            validate_rows('daily', [quote], params, self.as_of)
        return [row]

    def query(self, api, params, fields=''):
        request_id = uuid4().hex
        api = api if isinstance(api,str) else None
        source = ('base_stock' if api == 'base_stock' else
                  'cninfo_'+api if api in {'announcement_search','announcement_text'} else
                  'tushare_'+api if isinstance(api,str) else 'tushare')
        record = {'id':f'tushare:{request_id}', 'source':source,
            'source_url':SEARCH_URL if api in {'announcement_search','announcement_text'} else API_URL,
            'data_identity':'real', 'as_of':self.as_of,
            'collected_at':datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()}
        path = self.root/'evidence'/f'{request_id}.json'
        record['artifact_path'] = str(path)
        try:
            params, fields = validate_query(api, params, fields, as_of=self.as_of, symbols=self.symbols)
            record.update(api=api, params=params, fields=fields)
            if api == 'base_stock':
                rows = self._base_stock(params)
                record.update(source_url='inputs/base_data.json', available_at=self._base_snapshot['as_of'],
                              snapshot_id=self._base_snapshot.get('snapshot_id'), point_in_time=True)
            else:
                # No publication timestamp exists in fina_mainbz. Its reporting
                # period is not evidence that the numbers were public then.
                if api == 'fina_mainbz':
                    cutoff = cutoff_datetime(self.as_of)
                    observed = cutoff_datetime(record['collected_at'])
                    live_current = self.allow_current_observation and cutoff.date() == observed.date()
                    if cutoff < observed and not live_current:
                        raise EvidenceUnavailable('mainbz_historical_publication_unknown')
                if api == 'announcement_text':
                    key = (params['ts_code'],params['announcement_id'])
                    if key not in self._announcements:
                        raise EvidenceUnavailable('announcement_not_registered')
                self._queries += 1
                if self._queries > 20:
                    raise EvidenceUnavailable('supplemental_query_limit_20')
                with _QUERY_LOCK:
                    if api == 'announcement_search':
                        rows = self.disclosures.search(params, self.as_of)
                    elif api == 'announcement_text':
                        rows = self.disclosures.text(self._announcements[key],params,self.root/'documents')
                    else:
                        if self.client is None:
                            self.client = TushareResearchClient()
                        rows = self.client.query(api, params, fields)
                record['collected_at'] = datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()
                record.update(available_at=record['collected_at'],point_in_time=False)
            if not rows:
                raise EvidenceUnavailable('no_available_records')
            rows = validate_rows(api, rows, params, self.as_of)
            if api in {'announcement_search','announcement_text'}:
                for row in rows:
                    if (not row.get('published_at') or not row.get('available_at') or
                            cutoff_datetime(row['available_at']) > cutoff_datetime(self.as_of)):
                        raise EvidenceUnavailable('announcement_availability_invalid')
                record.update(available_at=max(row['available_at'] for row in rows),point_in_time=True)
                if api == 'announcement_search':
                    for row in rows:
                        self._announcements[(row['ts_code'],row['announcement_id'])] = dict(deepcopy(row),search_evidence_id=record['id'])
                else:
                    record.update(source_url=rows[0]['source_url'],published_at=rows[0]['published_at'],
                                  search_evidence_id=self._announcements[key]['search_evidence_id'])
            record.update(ok=True, rows=rows)
            source_date = {'daily':'trade_date', 'index_daily':'trade_date',
                           'adj_factor':'trade_date', 'daily_basic':'trade_date',
                           'moneyflow':'trade_date', 'block_trade':'trade_date',
                           'fina_indicator':'ann_date'}.get(api)
            financial_daily = api in {'moneyflow', 'block_trade'}
            if financial_daily and not all(row.get('trade_date') for row in rows):
                raise EvidenceUnavailable('financial_trade_date_missing')
            if source_date and all(row.get(source_date) for row in rows):
                # Share the admission gate's source-date rules: completed daily
                # bars at 15:00, date-only financial announcements at day end.
                time_key = 'financial_trade_date' if financial_daily else source_date
                available = max(source_timestamp(row[source_date], time_key) for row in rows)
                record.update(available_at=available.isoformat(),point_in_time=True)
                if not evidence_available_at(record,self.as_of):
                    raise EvidenceUnavailable('source_not_available_at_cutoff')
            json.dumps(record, allow_nan=False)
        except Exception as exc:
            safe_code = re.fullmatch(r'Tushare [a-z_]+ unavailable code=(-?\d+)', str(exc))
            if isinstance(exc, EvidenceUnavailable):
                error = str(exc)
                record['error_code'] = error
            elif isinstance(exc, TushareTransportError):
                error = str(exc)
            elif safe_code:
                error = f'Tushare unavailable code={safe_code.group(1)}'
                record['error_code'] = 'tushare_permission_or_api_unavailable'
            else:
                error = f'Data query failed ({type(exc).__name__})'
            record.pop('rows', None)
            record.update(ok=False, error=error)
        self._write(path, record)
        if record['ok']:
            self._records.append(deepcopy(record))
        return record

    def _serve(self):
        while not self._stop.wait(.05):
            for path in sorted((self.root/'requests').glob('*.json')):
                if self._stop.is_set():
                    return
                if path.name in self._processed:
                    continue
                self._processed.add(path.name)
                if path.is_symlink() or not re.fullmatch(r'[a-f0-9]{32}\.json', path.name):
                    continue
                try:
                    if path.stat().st_size > 16384:
                        raise ValueError('request too large')
                    request = json.loads(path.read_text(encoding='utf-8'))
                    response = self.query(request.get('api'), request.get('params', {}), request.get('fields', ''))
                except Exception:
                    response = {'ok':False, 'error':'invalid data skill request'}
                self._write(self.root/'responses'/path.name, response)
