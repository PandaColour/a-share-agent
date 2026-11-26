import json
from pathlib import Path
from zipfile import ZipFile
import pytest
from src.research.wechat_docx import build_article_docx, read_article_docx, article_preview
from src.research.wechat_cleanup import cleanup_article_work, remove_legacy_article_outputs
from test_wechat_html import compact_content


def article():
    text,context,_=compact_content()
    context['new_stocks'][0]['discovery_label']='今天发现'
    context['tracking_signals'][0]['discovery_label']='历史跟踪'
    return dict(ok=True,report_kind='article',mode='article',data_identity='real',stocks=[],errors=[],
                task_id='article-test',as_of=context['as_of'],generated_at=context['as_of']+'T10:00:00+08:00',
                text=text,inputs=context,backend='dsh')


def test_docx_roundtrip_and_native_editable_content(tmp_path):
    r=article();path=tmp_path/'article.docx';path.write_bytes(build_article_docx(r))
    assert read_article_docx(path)['text']==r['text']
    visible=article_preview(path)
    assert visible.index('当前热点') < visible.index('生产输入') < visible.index('消费输出') < visible.index('名称')
    assert '今天发现' in visible and '历史跟踪' in visible
    assert visible.count('英维克')==visible.count('浪潮信息')==1
    assert list(tmp_path.iterdir())==[path]


def test_docx_body_edit_is_not_reported_as_original_analysis(tmp_path):
    path=tmp_path/'article.docx';path.write_bytes(build_article_docx(article()))
    with ZipFile(path) as z:parts={i.filename:z.read(i.filename) for i in z.infolist()}
    parts['word/document.xml']=parts['word/document.xml'].replace('下探等待'.encode(),'上升买入'.encode())
    with ZipFile(path,'w') as z:
        for name,data in parts.items():z.writestr(name,data)
    with pytest.raises(ValueError,match='正文已被修改'):read_article_docx(path)


def test_article_cleanup_does_not_touch_other_research(tmp_path,monkeypatch):
    work=tmp_path/'runs/article-test';work.mkdir(parents=True);(work/'result.json').write_text('{}')
    other=tmp_path/'runs/holding-test';other.mkdir();(other/'result.json').write_text('{}')
    stage=tmp_path/'temp';monkeypatch.setattr('src.agents.skill_workspace.STAGING_ROOT',stage)
    for key,workspace in [('media',work/'agents/media'),('hold',other)]:
        for category in ('prompt','skills'):
            p=stage/category/key;p.mkdir(parents=True)
            (p/'latest.json').write_text(json.dumps({'workspace':str(workspace)}))
    folder=tmp_path/'自媒体';folder.mkdir()
    for name in ['2026-11-25.docx','2026-11-25.html','2026-11-25.json','2026-11-25.md']:(folder/name).write_text('content')
    cleanup_article_work(work);remove_legacy_article_outputs(tmp_path)
    assert not work.exists() and (other/'result.json').exists()
    assert not (stage/'prompt/media').exists() and not (stage/'skills/media').exists()
    assert (stage/'prompt/hold/latest.json').exists()
    assert [p.suffix for p in folder.iterdir()]==['.docx']
