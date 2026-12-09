"""Read bounded samples from public THS and government publications."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import re
from time import monotonic
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import requests


SHANGHAI = ZoneInfo("Asia/Shanghai")
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "text/html,application/json,*/*"}
DATE = r"\d{4}[-年]\d{1,2}[-月]\d{1,2}日?"
STAMP = DATE + r"(?:[ T-]\d{2}[:∶]\d{2}(?:[:∶]\d{2})?(?:[+-]\d{2}:\d{2}|Z)?)?"
THS_ITEM = re.compile(r"/(\d{8})/c(\d+)\.shtml$")
OPINION_TITLE = re.compile(r"收评|午评|盘[后前中]点评|复盘|机构观点|券商观点|投顾观点|行情[研预]判|市场展望")
DOCUMENT_NUMBER = re.compile(r"[\u4e00-\u9fff]{1,16}〔\d{4}〕\d{1,5}号|(?:国令|政府令)第\d+号")
ATTACHMENT = re.compile(r"\.(pdf|docx?|xlsx?|pptx?|zip|rar)$", re.I)
SOURCE_SECONDS = 100
MAX_DETAILS = 44
MAX_LIST_PAGES = 8
MAX_RESPONSE_BYTES = 8 * 1024 * 1024

PORTALS = {
    "ths_commentary": "https://stock.10jqka.com.cn/fupan/",
    "ths_news_commentary": "https://news.10jqka.com.cn/clientinfo/index.html",
    "ths_adviser": "https://t.10jqka.com.cn/",
    "ths_concept_directory": "https://q.10jqka.com.cn/gn/",
    "policy_central": "https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json",
    "policy_beijing": "https://www.beijing.gov.cn/zhengce/zhengcefagui/index.html",
    "policy_shanghai": "https://www.shanghai.gov.cn/nw12344/index.html",
    "policy_shenzhen": "https://www.sz.gov.cn/cn/xxgk/zfxxgj/zfwj/index.html",
}
THS_ARTICLES = {"ths_commentary", "ths_news_commentary"}
SCOPES = {
    "ths_commentary": "ths_recap_institution_and_market_commentary",
    "ths_news_commentary": "ths_news_editorial_market_commentary",
    "ths_adviser": "ths_adviser_public_featured_feed",
    "ths_concept_directory": "ths_public_concept_labels",
    "policy_central": "gov_cn_latest_policy_curated_list",
    "policy_beijing": "beijing_active_policy_portal",
    "policy_shanghai": "shanghai_recent_information_disclosure",
    "policy_shenzhen": "shenzhen_government_gazette_directory_selected_filters",
}
DETAILS = {
    "policy_central": ("gov.cn", r"/zhengce/.+/content_\d+\.htm$", "#UCAP-CONTENT, #UCAP-content"),
    "policy_beijing": ("beijing.gov.cn", r"/zhengce/zhengcefagui/\d{6}/t\d{8}_\d+\.html$", "#mainText"),
    "policy_shanghai": ("shanghai.gov.cn", r"/nw\d+/\d{8}/[\w-]+\.html$", "#ivs_content"),
    "policy_shenzhen": ("sz.gov.cn", r"/zfgb/[^?#]+/content/post_\d+\.html$", ".news_cont_d_wrap"),
    "ths_commentary": ("10jqka.com.cn", THS_ITEM, '[class~="leading-[34px]"], #content, .art_content'),
    "ths_news_commentary": ("10jqka.com.cn", THS_ITEM, '[class~="leading-[34px]"], #content, .art_content'),
}
REGIONS = {
    "policy_central": "中央", "policy_beijing": "北京",
    "policy_shanghai": "上海", "policy_shenzhen": "深圳",
}


def _now(value):
    stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    return stamp.astimezone(SHANGHAI) if stamp.tzinfo else stamp.replace(tzinfo=SHANGHAI)


def _publication(value):
    match = re.search(STAMP, value) if isinstance(value, str) else None
    if not match:
        return None, None
    raw = match[0]
    day = re.match(DATE, raw)
    parts = re.findall(r"\d+", day[0])
    try:
        iso_day = datetime(*(int(part) for part in parts)).date().isoformat()
        clock = raw[day.end():].replace("∶", ":")
        if not clock:
            return iso_day, "date"
        stamp = _now(iso_day + "T" + clock[1:])
        return stamp.isoformat(), "second" if re.match(r"[ T-]\d{2}:\d{2}:\d{2}", clock) else "minute"
    except ValueError:
        return None, None


def _text(node, separator=" "):
    return node.get_text(separator, strip=True) if node else ""


def _hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _detail_url(source, href, base):
    if not isinstance(href, str):
        return None
    parsed = urlsplit(urljoin(base, href))
    domain, pattern, _ = DETAILS[source]
    if (parsed.scheme not in {"http", "https"} or parsed.username or parsed.password
            or not parsed.hostname or parsed.netloc != parsed.hostname
            or (parsed.hostname != domain and not parsed.hostname.endswith("." + domain))
            or not re.search(pattern, parsed.path)):
        return None
    return urlunsplit(("https", parsed.hostname, parsed.path, "", ""))


def _decode_html(raw):
    return BeautifulSoup(raw, "html.parser")


def _native_get(http_get, url, timeout):
    hostname = urlsplit(url).hostname
    headers = {} if hostname == "search.gd.gov.cn" else HEADERS
    try:
        return http_get(url, timeout=timeout, headers=headers)
    except (requests.exceptions.SSLError, requests.exceptions.ProxyError):
        if http_get is not requests.get or hostname not in {"www.sz.gov.cn", "search.gd.gov.cn"}:
            raise
        # The OpenSSL transport can report Shenzhen's TLS curve as a proxy error.
        from curl_cffi.requests import get
        return get(url, timeout=timeout, headers=headers)


@dataclass
class _Fetch:
    source: str
    directory: Path
    http_get: object
    clock: object
    deadline: float = field(default_factory=lambda: monotonic() + SOURCE_SECONDS)
    raw_files: list = field(default_factory=list)
    gaps: set = field(default_factory=set)
    list_pages: int = 0
    detail_pages: int = 0

    def __call__(self, url, *, detail=False):
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            self.gaps.add("request_time_budget_reached")
            return None
        try:
            response = _native_get(self.http_get, url, min(6, remaining))
            raw = response.content
        except Exception as exc:
            self.gaps.add(f"transport_{type(exc).__name__}")
            return None
        observed = _now(self.clock())
        if len(raw) > MAX_RESPONSE_BYTES:
            self.gaps.add("response_size_budget_reached")
            return None
        revision = hashlib.sha256(raw).hexdigest()[:16]
        path = self.directory / f"{_hash(url)[:16]}-{revision}.raw"
        path.write_bytes(raw)
        code = response.status_code
        self.raw_files.append({
            "url": url, "response_url": getattr(response, "url", url), "http_status": code,
            "observed_at": observed.isoformat(), "raw_path": str(path),
        })
        if code != 200:
            self.gaps.add(f"http_{code}")
            return None
        if detail:
            self.detail_pages += 1
            if _detail_url(self.source, getattr(response, "url", url), url) is None:
                self.gaps.add("unexpected_detail_redirect")
                return None
        else:
            self.list_pages += 1
        return raw, observed, path


def _html_links(source, page, base):
    for node in page.select(".default_news li" if source == "policy_beijing" else "li"):
        link = node.find("a", href=True)
        if link is None:
            continue
        if source == "policy_beijing" and _text(node.select_one(".flag")) != "是":
            continue
        if source in THS_ARTICLES:
            box = node.find_parent("div", class_="layout_width")
            institution = box and box.find_parent(id="fp_item_7") and _text(box).startswith("机构")
            if not institution and not OPINION_TITLE.search(_text(link)):
                continue
            match = THS_ITEM.search(urlsplit(link["href"]).path)
            try:
                listed = datetime.strptime(match[1], "%Y%m%d").date().isoformat() if match else None
            except ValueError:
                continue
        else:
            date_node = node.select_one(".time") if source == "policy_shanghai" else node.find("span")
            listed, _ = _publication(_text(date_node))
        url = _detail_url(source, link["href"], base)
        if listed and url:
            yield url, listed, {}


def _central_links(fetch):
    base = PORTALS[fetch.source]
    result = fetch(base)
    if not result:
        return
    try:
        rows = json.loads(result[0])
    except (ValueError, UnicodeDecodeError):
        fetch.gaps.add("invalid_policy_list")
        return
    if not isinstance(rows, list):
        fetch.gaps.add("invalid_policy_list")
        return
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = _detail_url(fetch.source, row.get("URL"), base)
        listed, _ = _publication(row.get("DOCRELPUBTIME"))
        if url and listed:
            yield url, listed, {}


def _shenzhen_links(fetch, lower):
    # The public government directory's own request and filter settings.
    endpoint = "https://search.gd.gov.cn/jsonp/site/755001"
    filters = (
        {"EXT_zh": ["深府"], "EXT_fwdw": ["深圳市人民政府"]},
        {"EXT_zh": ["深府办"], "EXT_fwdw": ["深圳市人民政府办公厅"]},
        {"EXT_sort": ["部门文件"]},
    )
    for matcher in filters:
        for page in range(1, 3):
            url = endpoint + "?" + urlencode({
                "classify_1": 1, "classify_2": 32,
                "json_ext_in": json.dumps(matcher, ensure_ascii=False, separators=(",", ":")),
                "order": 1, "including_link_doc": 1, "pagesize": 20, "page": page,
                "callback": "attentionCallback",
            })
            result = fetch(url)
            if not result:
                break
            try:
                wrapped = result[0].decode("utf-8").strip()
                match = re.fullmatch(r"attentionCallback\((.*)\)\s*;?", wrapped, re.S)
                rows = json.loads(match[1])["results"] if match else None
                if not isinstance(rows, list):
                    raise ValueError("invalid JSONP")
            except (ValueError, KeyError, TypeError):
                fetch.gaps.add("invalid_policy_list")
                break
            dates = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                href = _detail_url(fetch.source, row.get("post_url") or row.get("url"), endpoint)
                listed, _ = _publication(row.get("pub_time"))
                if href and listed:
                    dates.append(listed)
                    try:
                        ext = json.loads(row.get("json_ext") or "{}")
                    except (TypeError, ValueError):
                        ext = {}
                    yield href, listed, ext if isinstance(ext, dict) else {}
            if not dates or len(rows) < 20 or min(dates) < lower:
                break


def _listing(fetch, lower):
    source, base = fetch.source, PORTALS[fetch.source]
    if source == "policy_central":
        yield from _central_links(fetch)
        return
    if source == "policy_shenzhen":
        yield from _shenzhen_links(fetch, lower)
        return

    urls = [base]
    if source == "policy_shanghai":
        urls.extend(urljoin(base, f"index_{page}.html") for page in range(2, MAX_LIST_PAGES + 1))
    seen = set()
    for url in urls:
        result = fetch(url)
        if not result:
            continue
        links = list(_html_links(source, _decode_html(result[0]), url))
        signature = tuple(dict.fromkeys(link[0] for link in links))
        if source == "policy_shanghai" and signature in seen:
            fetch.gaps.add("repeated_listing_page")
            break
        seen.add(signature)
        yield from links
        if source == "policy_shanghai" and links and min(link[1] for link in links) < lower:
            break
    else:
        if source == "policy_shanghai":
            fetch.gaps.add("listing_page_budget_reached")


def _meta(page, *names):
    fields = {
        str(node.get("name") or node.get("property") or "").lower(): node.get("content", "").strip()
        for node in page.find_all("meta")
    }
    return next((fields[name.lower()] for name in names if fields.get(name.lower())), "")


def _policy_field(page, label):
    for node in page.select(".doc-info li, .PBtime label, .border-table td, .mxxgkabstract h2"):
        match = re.match(r"^[\[【]?(?:" + label + r")[\]】：:]\s*(.*)", _text(node), re.S)
        if match:
            if match[1]:
                span = node.find("span")
                return _text(span, "") or match[1]
            if node.name in {"td", "h2"}:
                return _text(node.find_next_sibling())
    return None


def _policy_stage(title, document_number):
    for pattern, stage in (
        (r"征求意见|征求.*意见稿", "consultation"),
        (r"废止|宣布失效", "repeal"),
        (r"中标|成交结果", "award"),
        (r"招标公告|采购公告", "tender"),
        (r"签约|签订.*合同", "contract"),
        (r"验收|实施结果", "implementation"),
        (r"资金.*计划|预算", "budget"),
        (r"申报|申领", "application"),
        (r"修[订改]|修正", "revision"),
    ):
        if re.search(pattern, title):
            return stage
    if document_number or re.search(r"印发|发布|公布", title):
        return "issued"
    return "unknown"


def _attachments(page, body, url):
    links = {}
    for node in [*body.select("a[href]"), *page.select(".fujian a[href], .pdf-content a[href]")]:
        href = urljoin(url, node["href"])
        parsed = urlsplit(href)
        if parsed.scheme in {"http", "https"} and ATTACHMENT.search(parsed.path):
            links.setdefault(href, {"title": _text(node), "url": href})
    return list(links.values())


def _article(fetch, url, extra):
    result = fetch(url, detail=True)
    if result is None:
        return None
    raw, observed, path = result
    source = fetch.source
    page = _decode_html(raw)
    body = page.select_one(DETAILS[source][2])
    heading = page.select_one("h1, #ivs_title")
    title = _meta(page, "ArticleTitle", "og:title") or _policy_field(page, r"标\s*题") or _text(heading)
    publication = _meta(page, "firstpublishedtime", "PubDate", "article:published_time")
    author = publisher = None
    if source in THS_ARTICLES and heading:
        details = _text(heading.find_next_sibling()) or _text(page.select_one(".time, .article-info"))
        publication = publication or details
        match = re.search(r"作者\s*[：:]\s*(.+?)(?:\s+分享|\s+来源[：:]|$)", details)
        author = _meta(page, "author") or (match[1].strip() if match else None)
        match = re.search(r"来源\s*[：:]\s*(.+?)(?:\s+作者[：:]|\s+分享|$)", details)
        publisher = match[1].strip() if match else None
    published, precision = _publication(publication or _policy_field(page, "发布日期"))
    content = _text(body, "\n")
    if not title or not content or not published:
        fetch.gaps.add("detail_missing_title_body_or_publication")
        return None

    item_id = THS_ITEM.search(urlsplit(url).path)[2] if source in THS_ARTICLES else url
    digest = _hash(re.sub(r"\s+", "", content))
    value = {
        "id": f"{source}:{_hash(item_id)[:24]}", "source_item_id": item_id,
        "source": source, "title": title, "content": content, "url": url, "source_url": url,
        "artifact_path": str(path), "published_at": published, "time_precision": precision,
        "observed_at": observed.isoformat(), "available_at": observed.isoformat(),
        "window_eligible": precision != "date", "data_identity": "real",
        "content_hash": digest, "duplicate_of": None, "author": author,
        "publisher": publisher, "issuer": None,
        "event_cluster_id": f"content:{digest[:24]}", "scope": "A股",
        "kind": "commentary" if source in THS_ARTICLES else "policy",
    }
    if source in THS_ARTICLES:
        return value

    number = _policy_field(page, "发文字号") or extra.get("EXT_zh")
    if not number:
        match = DOCUMENT_NUMBER.search(_text(page.select_one(".PBtime")) + " " + content)
        number = match[0] if match else None
    issuer = (_policy_field(page, "发文机关|发文机构") or extra.get("EXT_fwdw")
              or _meta(page, "ContentSource"))
    if not issuer and source == "policy_shanghai":
        match = re.match(r"(上海市人民政府(?:办公厅)?)(?:关于|印发)", title)
        issuer = match[1] if match else None
    effective = _policy_field(page, "实施日期|生效日期")
    if not effective:
        match = re.search(r"自(" + DATE + r")起施行", content)
        effective = match[1] if match else None
    if issuer and number:
        value["event_cluster_id"] = f"policy:{_hash(str(issuer) + ':' + str(number))[:24]}"
    value.update({
        "issuer": issuer or None, "region": REGIONS[source], "scope": REGIONS[source],
        "document_number": number, "policy_stage": _policy_stage(title, number),
        "document_date": _publication(_policy_field(page, "成文日期|印发日期"))[0],
        "effective_date": _publication(effective)[0],
        "expiration_date": _publication(_policy_field(page, "废止日期|失效日期"))[0],
        "official_validity": _policy_field(page, "有效性|效力状态") or extra.get("EXT_isable"),
        "document_version": _meta(page, "lastmodifiedtime") or digest,
        "attachments": _attachments(page, body, url),
    })
    return value


def _concept_directory(fetch):
    base = PORTALS[fetch.source]
    result = fetch(base)
    if result is None:
        return []
    raw, observed, path = result
    labels = {}
    for link in _decode_html(raw).select(".cate_items a[href]"):
        parsed = urlsplit(urljoin(base, link["href"]))
        code = re.fullmatch(r"/gn/detail/code/(\d+)/", parsed.path)
        name = _text(link)
        if parsed.scheme not in {"http", "https"} or parsed.netloc != "q.10jqka.com.cn" or not code or not name:
            continue
        group = link.find_parent(class_="cate_group")
        category = _text(group.select_one(".cate_letter")) if group else None
        labels.setdefault(code[1], {
            "id": f"{fetch.source}:{code[1]}", "kind": "concept_directory",
            "source": fetch.source, "source_item_id": code[1], "name": name, "category": category,
            "url": urlunsplit(("https", parsed.netloc, parsed.path, "", "")),
            "observed_at": observed.isoformat(), "artifact_path": str(path),
            "data_identity": "real", "window_eligible": False,
        })
    if not labels:
        fetch.gaps.add("concept_labels_missing")
    return list(labels.values())


def _adviser_coverage(fetch):
    result = fetch(PORTALS[fetch.source])
    if result:
        page = _decode_html(result[0])
        if page.select_one(".feed-item .word-content"):
            # Featured cards show month/day and wall-clock minute. Public circle
            # pages did not supply an authoritative per-post publication date.
            fetch.gaps.add("full_publication_timestamp_unverified")
        else:
            fetch.gaps.add("public_adviser_posts_missing")


def _collect_source(source, run_dir, http_get, clock, started, cutoff):
    directory = run_dir / "public_context" / source
    directory.mkdir(parents=True, exist_ok=True)
    fetch = _Fetch(source, directory, http_get, clock)
    records = []
    kind = ("policy" if source in REGIONS else
            "concept_directory" if source == "ths_concept_directory" else "commentary")
    legacy_cutoff = cutoff is not None and cutoff < started
    lower = started - timedelta(days=30 if source in REGIONS else 2)
    lower_day = lower.date().isoformat()
    found = {}
    if legacy_cutoff:
        fetch.gaps.add("frozen_historical_artifacts_required")
    elif source == "ths_concept_directory":
        records = _concept_directory(fetch)
        if cutoff is not None:
            records = [record for record in records if _now(record["observed_at"]) <= cutoff]
    elif source == "ths_adviser":
        _adviser_coverage(fetch)
    else:
        for url, listed, extra in _listing(fetch, lower_day):
            if listed >= lower_day:
                found.setdefault(url, (listed, extra))
        if not found:
            fetch.gaps.add("no_eligible_listing_links")
        if len(found) > MAX_DETAILS:
            fetch.gaps.add("detail_request_budget_reached")
        for url, (_, extra) in sorted(found.items(), key=lambda item: item[1][0], reverse=True)[:MAX_DETAILS]:
            record = _article(fetch, url, extra)
            if record is None:
                continue
            published = record["published_at"]
            observed = _now(record["observed_at"])
            upper = min(observed, cutoff) if cutoff is not None else observed
            if record["time_precision"] == "date":
                eligible = lower_day <= published <= upper.date().isoformat()
            else:
                eligible = lower < _now(published) <= upper
            if eligible and (cutoff is None or observed <= cutoff):
                records.append(record)
    if records:
        coverage = "PARTIAL"
        fetch.gaps.add("sample_only_full_scope_not_verified")
    else:
        coverage = "UNAVAILABLE"
        fetch.gaps.add("no_usable_in_scope_documents" if kind != "concept_directory" else "no_usable_labels")
    dates = sorted(record["published_at"] for record in records if record.get("published_at"))
    status = {
        "source": source, "url": PORTALS[source], "status": "ok" if records else "unavailable",
        "coverage_status": coverage, "kind": kind, "scope": SCOPES[source],
        "data_identity": "real", "method_version": "public-context-v2",
        "requested_start": lower.isoformat() if kind != "concept_directory" else None,
        "requested_end": (cutoff or _now(clock())).isoformat(),
        "coverage_start": dates[0] if dates else None, "coverage_end": dates[-1] if dates else None,
        "pages": fetch.list_pages, "detail_pages": fetch.detail_pages, "count": len(records),
        "gaps": sorted(fetch.gaps), "fetched_at": _now(clock()).isoformat(),
        "raw_responses": fetch.raw_files,
        "raw_path": fetch.raw_files[0]["raw_path"] if fetch.raw_files else None,
    }
    return records, status


def collect_public_context(run_dir, *, http_get, clock, cutoff=None, max_workers=4):
    """Collect source-attributed commentary and policy with frozen raw artifacts."""
    started = _now(clock())
    cutoff = _now(cutoff) if cutoff is not None else None
    destination = Path(run_dir).resolve()
    result = {"commentary": [], "policies": [], "concept_directory": [], "context_sources": []}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        jobs = [
            executor.submit(_collect_source, source, destination, http_get, clock, started, cutoff)
            for source in PORTALS
        ]
        for job in jobs:
            records, status = job.result()
            result["policies" if status["kind"] == "policy" else status["kind"]].extend(records)
            result["context_sources"].append(status)
    return result
