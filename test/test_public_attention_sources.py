from datetime import datetime
from pathlib import Path

from src.research.attention_sources.public_context import collect_public_context


NOW = datetime.fromisoformat("2026-12-02T12:00:00+08:00")
BEIJING_LIST = "https://www.beijing.gov.cn/zhengce/zhengcefagui/index.html"
BEIJING_ITEM = "https://www.beijing.gov.cn/zhengce/zhengcefagui/202612/t20261202_4962451.html"
SHANGHAI_LIST = "https://www.shanghai.gov.cn/nw12344/index.html"
SHANGHAI_ITEM = "https://www.shanghai.gov.cn/nw12344/20261201/0e9e929aece2483bac26b40033b56c27.html"
CENTRAL_LIST = "https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json"
CENTRAL_ITEM = "https://www.gov.cn/zhengce/content/202611/content_7087643.htm"


class Response:
    def __init__(self, url, body, status=200):
        self.url = url
        self.content = body.encode()
        self.status_code = status


def collect(tmp_path, pages, **kwargs):
    def get(url, **options):
        return Response(url, *pages.get(url, ("blocked", 403)))

    return collect_public_context(tmp_path, http_get=get, clock=lambda: NOW, **kwargs)


def test_beijing_reads_detail_not_listing_and_preserves_source_failures(tmp_path):
    result = collect(tmp_path, {
        BEIJING_LIST: ("""<ul class="default_news"><li>
            <a href="./202612/t20261202_4962451.html">列表占位</a>
            <span>2026-12-02</span><i class="flag">是</i></li></ul>""",),
        BEIJING_ITEM: ("""<meta charset=utf-8>
            <meta name="ArticleTitle" content="关于印发工作站管理办法的通知">
            <meta name="PubDate" content="2026-12-02T11:24:23+08:00">
            <meta name="ContentSource" content="北京市通州区人力社保局">
            <ol class="doc-info"><li class="fwzh">[发文字号] <span>通人社事业发〔2026〕19号</span></li>
            <li class="yxx">[有效性] <span>是</span></li></ol>
            <div id="mainText"><p>现将工作站管理办法印发给你们。</p><p>申请程序及实质条件。</p></div>""",),
    })
    policy, = result["policies"]
    assert policy["kind"] == "policy"
    assert policy["published_at"] == "2026-12-02T11:24:23+08:00"
    assert policy["issuer"] == "北京市通州区人力社保局"
    assert policy["document_number"] == "通人社事业发〔2026〕19号"
    assert policy["official_validity"] == "是"
    assert "申请程序及实质条件" in policy["content"]
    assert Path(policy["artifact_path"]).is_file()
    assert result["commentary"] == []
    assert len(result["context_sources"]) >= 5
    assert {source["coverage_status"] for source in result["context_sources"]} == {
        "PARTIAL", "UNAVAILABLE",
    }


def test_published_date_uses_observation_and_existing_policy_remains_context(tmp_path):
    result = collect(tmp_path, {
        SHANGHAI_LIST: (f"""<li><a href="{SHANGHAI_ITEM}">市政府办公厅文件</a>
            <span class=time>2026-12-01</span></li>""",),
        SHANGHAI_ITEM: ("""<meta charset=utf-8>
            <meta name="ArticleTitle" content="上海市人民政府办公厅印发实施意见的通知">
            <meta name="PubDate" content="2026-11-08">
            <div id="ivs_content"><p>保障性租赁住房实施意见。</p></div>""",),
        CENTRAL_LIST: (f"""[{{"TITLE":"旧政策转载","URL":"{CENTRAL_ITEM}",
            "DOCRELPUBTIME":"2026-11-30"}}]""",),
        CENTRAL_ITEM: ("""<meta charset=utf-8><meta name="firstpublishedtime" content="2026-10-01-19:00:00">
            <h1>旧政策</h1><div id="UCAP-CONTENT"><p>政策全文。</p></div>""",),
    })
    policy, = result["policies"]
    assert policy["published_at"] == "2026-11-08"
    assert policy["time_precision"] == "date"
    assert policy["available_at"] == NOW.isoformat()
    assert not policy["window_eligible"]


def test_historical_cutoff_does_not_admit_later_observed_items(tmp_path):
    result = collect(tmp_path, {}, cutoff="2026-12-01T12:00:00+08:00")
    assert not result["policies"]
    assert all(source["coverage_status"] == "UNAVAILABLE" for source in result["context_sources"])


def test_ths_institution_commentary_keeps_full_text_and_author(tmp_path):
    portal = "https://stock.10jqka.com.cn/fupan/"
    article = "https://stock.10jqka.com.cn/20261201/c682402502.shtml"
    result = collect(tmp_path, {
        portal: (f"""<meta charset=utf-8><div id="fp_item_7"><div class="layout_width">
          <strong>机构：</strong><ul class="mod_list"><li><a href="{article}">列表标题</a></li></ul>
          </div><div class="layout_width">其他<ul><li>
          <a href="/20261201/c682422073.shtml">公司公告</a></li></ul></div></div>""",),
        article: ("""<meta charset=utf-8><h1>跨年行情蓄势</h1>
          <div>2026-12-01 14:26:56 来源：中国基金报 作者： 孙越 分享</div>
          <div>问财摘要</div>
          <div class="h-full leading-[34px]"><p>原文第一段。</p><p>原文最后一段。</p></div>""",),
    })
    item, = result["commentary"]
    assert item["author"] == "孙越"
    assert item["content"] == "原文第一段。\n原文最后一段。"
    assert item["published_at"] == "2026-12-01T14:26:56+08:00"
    assert item["source_url"] == article
    assert result["context_sources"][0]["coverage_status"] == "PARTIAL"


def test_shenzhen_uses_directory_jsonp_and_reads_authoritative_body(tmp_path):
    import json
    from urllib.parse import parse_qs, urlsplit

    article = "https://www.sz.gov.cn/zfgb/2026/gb1429/content/post_13020067.html"
    fixture = """<meta charset=utf-8>
        <meta name="ArticleTitle" content="深圳市人民政府关于废止部分规范性文件的通知">
        <meta name="PubDate" content="2026-11-25">
        <meta name="ContentSource" content="深圳市人民政府">
        <div class="news_cont_d_wrap"><p>完整正文：自2026年12月8日起施行。</p></div>"""

    def get(url, *, headers, timeout):
        parsed = urlsplit(url)
        if parsed.hostname == "search.gd.gov.cn":
            assert headers == {}
            matcher = json.loads(parse_qs(parsed.query)["json_ext_in"][0])
            rows = []
            if matcher.get("EXT_zh") == ["深府"]:
                rows = [{"post_url": article, "pub_time": "2026-11-25",
                         "content": "列表摘要", "json_ext": '{"EXT_zh":"深府规〔2026〕8号"}'}]
            return Response(url, "attentionCallback(" + json.dumps({"results": rows}) + ")")
        return Response(url, fixture) if url == article else Response(url, "", 403)

    result = collect_public_context(tmp_path, http_get=get, clock=lambda: NOW)
    policy, = result["policies"]
    assert policy["document_number"] == "深府规〔2026〕8号"
    assert policy["policy_stage"] == "repeal"
    assert policy["effective_date"] == "2026-12-08"
    assert policy["content"] == "完整正文：自2026年12月8日起施行。"


def test_ths_catalog_labels_and_undated_circle_are_distinct_from_commentary(tmp_path):
    catalog = "https://q.10jqka.com.cn/gn/"
    adviser = "https://t.10jqka.com.cn/"
    result = collect(tmp_path, {
        catalog: ("""<meta charset=utf-8><div class="cate_group">
         <span class="cate_letter">F~J</span><div class="cate_items">
          <a href="http://q.10jqka.com.cn/gn/detail/code/301459/">华为概念</a>
          <a href="http://q.10jqka.com.cn/gn/detail/code/301459/">华为概念</a>
          <a href="http://unrelated.example/gn/detail/code/308731/">伪造概念</a>
         </div></div>""",),
        adviser: ("""<meta charset=utf-8><li class="feed-item" data-date="1202" data-pid="737072673">
         <div class="feed-item-timeline-time">11:01</div>
         <div class="word-content">热门科技题材评论。</div>
         <div class="broker-name">投顾作者</div>
        </li>""",),
    })
    label, = result["concept_directory"]
    assert label["kind"] == "concept_directory"
    assert label["name"] == "华为概念"
    assert label["category"] == "F~J"
    assert label["source_item_id"] == "301459"
    assert label["url"].startswith("https://q.10jqka.com.cn/")
    assert Path(label["artifact_path"]).is_file()
    assert "published_at" not in label
    assert not result["commentary"]
    sources = {row["source"]: row for row in result["context_sources"]}
    assert sources["ths_concept_directory"]["coverage_status"] == "PARTIAL"
    assert sources["ths_adviser"]["coverage_status"] == "UNAVAILABLE"
    assert "full_publication_timestamp_unverified" in sources["ths_adviser"]["gaps"]
    assert "latest_policy" in sources["policy_central"]["scope"]
