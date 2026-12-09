"""Admission to today's research is separate from evidence approval and user tracking."""
from copy import deepcopy


def selection_admissions(result):
    rows = []
    seen = set()
    for key, status in (('selected_stocks', 'APPROVED'), ('pending_candidates', 'PENDING')):
        for original in result.get(key, []):
            review = original.get('review') or (original.get('thesis') or {}).get('review') or {}
            verdict = review.get('verdict')
            if verdict == 'REJECT' or (status == 'PENDING' and verdict != 'PENDING'):
                raise ValueError('待验证新增必须保留 PENDING 审核，拒绝项不得入池')
            if original['symbol'] in seen:
                raise ValueError('新增研究股票重复')
            seen.add(original['symbol'])
            rows.append(dict(deepcopy(original), selection_status=status))
    hotspots = deepcopy(result.get('hotspots', []))
    for hotspot in hotspots:
        hotspot['selected_symbols'] = [
            row['symbol'] for row in rows
            if hotspot['id'] in row.get('hotspot_ids', [])
            or row['symbol'] in hotspot.get('selected_symbols', [])
        ]
    return rows, hotspots
