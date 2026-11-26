"""Official CNINFO disclosures, with host-only URLs and bounded PDF extraction.

No supplied URL is fetched. A document must first be associated with a stock by
CNINFO's own search response. Missing permission, text or publication is a gap.
"""
from datetime import datetime, time, timedelta
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests

ZONE = ZoneInfo('Asia/Shanghai')
CNINFO_ROOT = 'https://www.cninfo.com.cn'
SEARCH_URL = CNINFO_ROOT + '/new/hisAnnouncement/query'
STOCK_LIST_URL = CNINFO_ROOT + '/new/data/szse_stock.json'
PDF_ROOT = 'https://static.cninfo.com.cn/'
MAX_PDF_BYTES = 16 * 1024 * 1024
MAX_TEXT_CHARS = 40000


class EvidenceUnavailable(ValueError):
    """Stable diagnostics safe for workspace artifacts (no upstream body)."""


def cutoff_datetime(as_of):
    value = datetime.fromisoformat(as_of)
    if len(as_of) == 10:
        value = datetime.combine(value.date(), time.max)
    return value.replace(tzinfo=ZONE) if value.tzinfo is None else value.astimezone(ZONE)


class OfficialDisclosureClient:
    def __init__(self, session=None):
        self.session = session or requests.Session()
        self._companies = None
        self._pdf_cache = {}

    def _download(self, url, *, limit, data=None):
        parsed = urlsplit(url)
        allowed = url in {SEARCH_URL, STOCK_LIST_URL} or (
            parsed.scheme == 'https' and parsed.netloc == 'static.cninfo.com.cn'
            and re.fullmatch(r'/finalpage/\d{4}-\d{2}-\d{2}/\d{6,20}\.PDF', parsed.path, re.I)
            and not parsed.query and not parsed.fragment)
        if not allowed:
            raise EvidenceUnavailable('untrusted_source')
        response = self.session.request('POST' if data is not None else 'GET', url,
            data=data, timeout=(5,20), allow_redirects=False, stream=True,
            headers={'User-Agent':'Mozilla/5.0', 'Referer':CNINFO_ROOT + '/'})
        try:
            if 300 <= response.status_code < 400:
                raise EvidenceUnavailable('source_redirect_rejected')
            if response.status_code != 200:
                raise EvidenceUnavailable(f'source_http_{response.status_code}')
            length = response.headers.get('Content-Length')
            if length and int(length) > limit:
                raise EvidenceUnavailable('source_too_large')
            body = bytearray()
            for chunk in response.iter_content(65536):
                body.extend(chunk)
                if len(body) > limit:
                    raise EvidenceUnavailable('source_too_large')
            return bytes(body)
        finally:
            response.close()

    def _json(self, url, **kwargs):
        return json.loads(self._download(url, limit=4*1024*1024, **kwargs))

    def _company(self, code):
        if self._companies is None:
            data = self._json(STOCK_LIST_URL)
            self._companies = {row['code']:row['orgId'] for row in data['stockList']
                               if isinstance(row, dict) and re.fullmatch(r'\d{6}', row.get('code',''))
                               and re.fullmatch(r'[A-Za-z0-9]{1,40}', row.get('orgId',''))}
        if code not in self._companies:
            raise EvidenceUnavailable('official_company_mapping_missing')
        return self._companies[code]

    def search(self, params, as_of):
        symbol = params['ts_code']
        code, exchange = symbol.split('.')
        org = self._company(code)
        start = datetime.strptime(params['start_date'], '%Y%m%d').date().isoformat()
        end = datetime.strptime(params['end_date'], '%Y%m%d').date().isoformat()
        payload = {'stock':code+','+org, 'tabName':'fulltext', 'pageSize':30,
                   'pageNum':params.get('page',1), 'column':{'SH':'sse','SZ':'szse','BJ':'bse'}[exchange],
                   'searchkey':params.get('keyword',''), 'seDate':start+'~'+end,
                   'sortName':'time','sortType':'desc','isHLtitle':'false'}
        data = self._json(SEARCH_URL, data=payload)
        announcements = data.get('announcements')
        if announcements is None:
            return []
        if not isinstance(announcements, list) or len(announcements) > 30:
            raise EvidenceUnavailable('invalid_official_search_response')
        result = []
        for item in announcements:
            if item.get('secCode') != code:
                raise EvidenceUnavailable('official_company_mismatch')
            identifier = item.get('announcementId','')
            path = item.get('adjunctUrl','')
            if not re.fullmatch(r'\d{6,20}', identifier) or not re.fullmatch(
                    r'finalpage/\d{4}-\d{2}-\d{2}/'+identifier+r'\.PDF', path, re.I):
                continue
            stamp = item.get('announcementTime')
            if type(stamp) not in {int,float}:
                continue
            published = datetime.fromtimestamp(stamp/1000, ZONE)
            # Midnight timestamps carry only a date; no intraday availability is proven.
            available = published + timedelta(days=1) if published.time() == time.min else published
            if not start <= published.date().isoformat() <= end or available > cutoff_datetime(as_of):
                continue
            title = item.get('announcementTitle')
            if not isinstance(title, str) or not title.strip() or len(title) > 1000:
                continue
            result.append({'ts_code':symbol, 'announcement_id':identifier,
                           'title':re.sub(r'<[^>]*>', '', title),
                           'published_at':published.isoformat(), 'available_at':available.isoformat(),
                           'source_url':PDF_ROOT+path})
        return result

    def text(self, document, params, artifact_dir):
        url = document['source_url']
        if url not in self._pdf_cache:
            content = self._download(url, limit=MAX_PDF_BYTES)
            if not content.startswith(b'%PDF-'):
                raise EvidenceUnavailable('source_is_not_pdf')
            # Limit aggregate in-memory cache to three largest allowed documents.
            if len(self._pdf_cache) >= 3:
                self._pdf_cache.pop(next(iter(self._pdf_cache)))
            self._pdf_cache[url] = content
        content = self._pdf_cache[url]
        digest = sha256(content).hexdigest()
        root = Path(artifact_dir)
        root.mkdir(parents=True,exist_ok=True)
        target = root/(digest+'.pdf')
        if target.is_symlink():
            raise EvidenceUnavailable('invalid_artifact_path')
        target.write_bytes(content)
        try:
            from pypdf import PdfReader
        except ImportError:
            raise EvidenceUnavailable('pdf_text_dependency_missing') from None
        try:
            reader = PdfReader(BytesIO(content))
            if reader.is_encrypted:
                raise EvidenceUnavailable('pdf_is_encrypted')
            total = len(reader.pages)
            start = params.get('page_start',1)-1
            count = params.get('page_count',10)
            if not 0 <= start < total or total > 2000:
                raise EvidenceUnavailable('pdf_page_out_of_range')
            pages, remaining = [], MAX_TEXT_CHARS
            for index in range(start,min(start+count,total)):
                # get_contents() is decompressed before extraction; cap each page.
                contents = reader.pages[index].get_contents()
                if contents and len(contents.get_data()) > 4*1024*1024:
                    raise EvidenceUnavailable('pdf_page_too_large')
                text = reader.pages[index].extract_text() or ''
                pages.append({'page':index+1, 'text':text[:remaining]})
                remaining -= len(pages[-1]['text'])
                if remaining <= 0:
                    break
            text = '\n\n'.join(page['text'] for page in pages)
            if not text.strip():
                raise EvidenceUnavailable('pdf_text_unavailable_no_ocr')
        except EvidenceUnavailable:
            raise
        except Exception:
            raise EvidenceUnavailable('pdf_text_extraction_failed') from None
        return [dict(document, text=text, pages=pages, page_count=total,
                     truncated=start > 0 or start+len(pages) < total or remaining <= 0,
                     sha256=digest, raw_artifact_path=str(target))]
