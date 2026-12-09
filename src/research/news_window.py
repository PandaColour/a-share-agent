"""Bounded, audited pagination of public news; a short page is not 48h coverage."""
from datetime import timedelta
import hashlib
import re
from time import monotonic


def collect_news_window(provider, cutoff, run_dir, sources, *, max_pages=50, max_items=5000, budget_seconds=120):
    from src.research.market_news import SINA_URL, THS_URL, CLS_URL, _datetime
    end = cutoff or _datetime(provider.clock())
    start = end - timedelta(hours=48)
    feeds = [('sina_7x24', SINA_URL, {'page':1,'page_size':100,'zhibo_id':152,'tag_id':0,'dire':'f','dpc':1,'pagesize':100,'type':1}),
             ('ths_realtime', THS_URL, {'page':1,'tag':'','track':'website'}),
             ('cls_telegraph', CLS_URL, {})]
    articles = {}
    for source, url, initial in feeds:
        began=monotonic(); seen=set(); timestamps=[]; last_page=None; last_min=None
        summary={'source':source, 'url':url, 'fetched_at':_datetime(provider.clock()).isoformat(),
                 'status':'unavailable', 'coverage_status':'UNAVAILABLE', 'window_start':start.isoformat(),
                 'window_end':end.isoformat(), 'scope':'指定快讯栏目48小时分页样本', 'method_version':1,
                 'pages':0, 'accepted':0, 'stop_reason':'budget', 'rejected_stale':0,'rejected_future':0,'rejected_invalid':0}
        for page in range(1,max_pages+1):
            if monotonic()-began>=budget_seconds or len(seen)>=max_items:break
            params=dict(initial)
            if source=='cls_telegraph':
                if last_min is not None:params['lastTime']=int(last_min.timestamp())
            else:params['page']=page
            try:
                response=provider.http_get(url,params=params,timeout=(5,15),headers={'User-Agent':'Mozilla/5.0','Referer':url})
                response.raise_for_status(); payload=response.json()
                raw=provider._save_raw(run_dir,sources,source,url,payload,page=page,params=params)
                summary['raw_path']=raw['raw_path']; summary['pages']+=1
                if source=='sina_7x24':records=payload['result']['data']['feed']['list']
                else:records=payload['data']['roll_data' if source=='cls_telegraph' else 'list']
                if not isinstance(records,list):raise ValueError('invalid page')
                if not records:
                    summary.update(coverage_status='COMPLETE',stop_reason='source_end');break
                parsed=[]
                for row in records:
                    try:parsed.append(provider._article(row,source))
                    except (ValueError,KeyError,TypeError,OverflowError,OSError):summary['rejected_invalid']+=1
                ids=tuple(row['id'] for row in parsed)
                if ids and (ids==last_page or set(ids)<=seen):
                    summary.update(stop_reason='repeated_page');break
                if not ids:
                    summary.update(stop_reason='invalid_page');break
                last_page=ids; seen.update(ids)
                stamps=[_datetime(r['published_at']) for r in parsed]
                ordered=all(a>=b for a,b in zip(stamps,stamps[1:]))
                if last_min and max(stamps)>last_min:ordered=False
                last_min=min(stamps)
                effective_cutoff=cutoff or _datetime(raw['fetched_at'])
                counts=dict(rejected_stale=0,rejected_future=0,rejected_invalid=summary['rejected_invalid'],accepted=0)
                for row,stamp in zip(parsed,stamps):
                    if stamp>effective_cutoff:counts['rejected_future']+=1
                    elif stamp<start:counts['rejected_stale']+=1
                    else:
                        row.update(kind='news',data_identity='real',observed_at=raw['fetched_at'],
                                   available_at=raw['fetched_at'] if cutoff is None else row['published_at'],raw_path=raw['raw_path'])
                        articles[row['id']]=row; timestamps.append(stamp);counts['accepted']+=1
                raw.update(counts)
                for key in ('accepted','rejected_stale','rejected_future'):summary[key]+=counts[key]
                if not ordered:
                    summary['unordered']=True
                if max(stamps)<start and not summary.get('unordered'):
                    summary.update(coverage_status='COMPLETE',stop_reason='time_boundary');break
            except Exception as exc:
                summary.update(error_type=type(exc).__name__,stop_reason='source_error');break
        if summary['pages']:
            summary['status']='ok'
            if summary['coverage_status']!='COMPLETE':summary['coverage_status']='PARTIAL'
        if summary['rejected_invalid'] and summary['coverage_status']=='COMPLETE':
            summary.update(coverage_status='PARTIAL',stop_reason='invalid_records')
        if timestamps:summary.update(actual_start=min(timestamps).isoformat(),actual_end=max(timestamps).isoformat())
        sources.append(summary)
    ordered = sorted(articles.values(), key=lambda row: row['published_at'])
    originals = {}
    for row in ordered:
        content = row.get('content') or row.get('title') or row['id']
        digest = hashlib.sha256(re.sub(r'\W+', '', content).casefold().encode()).hexdigest()
        original = originals.setdefault(digest, row['id'])
        row.update(event_cluster_id='news-content:' + digest[:24],
                   duplicate_of=original if original != row['id'] else None)
    return list(reversed(ordered))
