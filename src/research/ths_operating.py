"""Read-only collection of current Tonghuashun F10 operating disclosures."""
from datetime import date, datetime
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup, UnicodeDammit
import requests

from src.research.industrial_evidence import cutoff_datetime
from src.utils.hold_stock_io import atomic_write_text

API = 'ths_operating'
SOURCE = '同花顺 F10 经营分析'
URL = 'https://basic.10jqka.com.cn/{code}/operate.html'
LIMITATION = '同花顺 F10 当前网页，按实际采集时刻可得；报告期与披露日期不同，仅作经营交叉验证。'
_MISSING = {'', '-', '--', '—', '暂无数据', '加载中...'}


def _period(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _operating_metrics(page):
    labels = {}
    for link in page.select('#invest .m_tab a.operateTab'):
        tag = link.get('tag', '')
        labels.setdefault(tag, []).append(link.get_text(strip=True))
    for table in page.find_all('table', id=re.compile(r'^operate_table\d*$')):
        tag = table['id'].removeprefix('operate_table') or '0'
        names = labels.get(tag, [])
        basis = names[0] if len(names) == 1 and names[0] in {'期末值', '累计值', '当季值'} else '未标明'
        periods = [node.get_text(strip=True) for node in table.select('thead th')][1:]
        for row in table.select('tbody tr'):
            cells = [cell.get_text(strip=True) for cell in row.find_all('td', recursive=False)]
            if not cells or len(cells) != len(periods) + 1:
                continue
            for period, value in zip(periods, cells[1:]):
                if cells[0] and _period(period) and value not in _MISSING:
                    yield {'metric': cells[0], 'period': period, 'value': value, 'basis': basis}


def _period_panels(page, section, selector):
    periods = {link.get('tag'): link.get_text(strip=True)
               for link in page.select(f'#{section} .m_tab a.operateTab')}
    panels = page.select(selector)
    # Do not remap sections by position when a publisher drops an entire panel.
    if set(periods) != {str(index) for index in range(len(panels))}:
        return
    for index, panel in enumerate(panels):
        period = periods[str(index)]
        if _period(period):
            yield period, panel


def _concentration(page):
    for period, panel in _period_panels(page, 'provider', '#provider > .bd > .m_tab_content'):
        for box in panel.select('.m_charts_box'):
            title = box.select_one('.m_charts_tit')
            if title is None:
                continue
            label = re.split('[：:]', title.get_text(strip=True), maxsplit=1)[0]
            values = [item.get_text(strip=True) for item in title.select('i')]
            if label not in {'前5大客户', '前5大供应商'} or len(values) != 2 or any(v in _MISSING for v in values):
                continue
            entities = []
            for row in box.select('tbody tr'):
                cells = [cell.get_text(strip=True) for cell in row.find_all('td', recursive=False)]
                if len(cells) == 3 and cells[0] not in _MISSING:
                    entities.append(dict(zip(('name', 'raw_value', 'share'), cells)))
            amount = values[0] if values[0].endswith('元') else values[0] + '元'
            yield {'period': period, 'label': label, 'value': amount, 'share': values[1], 'entities': entities}


def _board_excerpt(page):
    for period, panel in _period_panels(page, 'observe', '#observe > .bd > .m_tab_content2'):
        summary = panel.select_one('p.f14:not(.none)')
        if summary is not None:
            for control in summary.select('a'):
                control.decompose()
            excerpt = ' '.join(summary.stripped_strings)
            if excerpt and excerpt not in _MISSING:
                return {'period': period, 'excerpt': excerpt[:500]}
    return None


def parse_operating(document, symbol, observed_at):
    page = BeautifulSoup(document, 'html.parser')
    title = page.title.get_text(strip=True) if page.title else ''
    code = symbol.split('.')[0]
    match = re.match(r'^(.+?)[(（](\d{6})[)）]\s*经营分析', title)
    if match is None or match.group(2) != code:
        raise ValueError('同花顺经营页标题或股票代码不符')
    profile = {}
    for row in page.select('.main_intro_list > li'):
        label, value = row.find('span'), row.find('p')
        if label is not None and value is not None:
            name = label.get_text(strip=True).rstrip('：:')
            content = ' '.join(value.get_text(strip=True).split())
            if name in {'主营业务', '产品类型', '产品名称'} and content not in _MISSING:
                profile[name] = content[:500]
    rows, concentration, board = list(_operating_metrics(page)), list(_concentration(page)), _board_excerpt(page)
    if not (profile or rows or concentration or board):
        raise ValueError('同花顺经营页缺少可核验数据')
    latest = page.select_one('#invest .tip')
    latest_date = latest.get_text(strip=True) if latest else ''
    return {'id': f'{API}:{symbol}:{observed_at}', 'symbol': symbol, 'kind': 'business', 'api': API,
            'name': match.group(1).strip(), 'source': SOURCE, 'source_url': URL.format(code=code),
            'ok': True, 'data_identity': 'real', 'point_in_time': False,
            'observed_at': observed_at, 'available_at': observed_at, 'collected_at': observed_at,
            'profile': profile, 'rows': rows, 'concentration': concentration, 'board_commentary': board,
            'operating_latest_announcement_date': latest_date if _period(latest_date) else None,
            'missing_sections': [name for name, data in [('profile', profile), ('operating_metrics', rows),
                ('concentration', concentration), ('board_commentary', board), ('segments', None)] if not data],
            'limitations': [LIMITATION, '主营构成图表依赖动态加载，本来源未采集主营构成分项。']}


def collect_operating(symbol, directory, *, http_get=None):
    """Return a business record and a coverage entry, even when the source is down."""
    code = symbol.split('.')[0]
    source = {'source': SOURCE, 'api': API, 'symbol': symbol, 'url': URL.format(code=code),
              'status': 'unavailable', 'count': 0}
    try:
        if not re.fullmatch(r'\d{6}\.(SH|SZ|BJ)', symbol):
            raise ValueError('无效证券代码')
        response = (http_get or requests.get)(source['url'], headers={'User-Agent': 'Mozilla/5.0'},
                                               timeout=(4, 8))
        response.raise_for_status()
        observed = datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()
        document = UnicodeDammit(response.content, is_html=True).unicode_markup
        if document is None:
            raise ValueError('同花顺经营页无法解码')
        record = parse_operating(document, symbol, observed)
        archive = Path(directory) / f'{symbol}_ths_operating.html'
        atomic_write_text(archive, document)
    except (requests.RequestException, ValueError, OSError) as exc:
        return None, dict(source, error=type(exc).__name__,
                          **({'reason': str(exc)} if isinstance(exc, ValueError) else {}))
    record['artifact_path'] = str(archive.resolve())
    return record, dict(source, status='available', count=1, observed_at=observed,
                        artifact_path=record['artifact_path'], missing_sections=record['missing_sections'])


def collect_operating_for_holding(symbol, directory, as_of, now, collector):
    cutoff = cutoff_datetime(as_of)
    if cutoff < now or cutoff.date() != now.date():
        return None, {'source': SOURCE, 'api': API, 'symbol': symbol, 'status': 'outside_cutoff', 'count': 0}
    return collector(symbol, directory)
