"""Pure presentation of time-stamped intraday judgments."""
from html import escape
from src.research.intraday_state import local_time


def short_time(value):
    if not value:
        return '未提供'
    try: return local_time(value).strftime('%Y-%m-%d %H:%M:%S')
    except (TypeError,ValueError): return '未提供'


def _is_historical(value, now):
    age = (local_time(now)-local_time(value['quote']['time'])).total_seconds()
    return age > 300 or value.get('stale_at_completion', False)


def decision_text(value, now=None):
    if not value:
        return '等待盘中盯盘', '仅 watch / buy 参与；交易日每五分钟一次', '—'
    if value.get('status') != 'success':
        prior = value.get('last_valid') or {}
        if prior.get('status') == 'success' and prior.get('episode') == value.get('episode'):
            _, detail, price = decision_text(prior, now)
            age_note = '（已过时）' if _is_historical(prior, now) else ''
            fallback = '本轮未完成，沿用上次结果'
            label = f"{prior['decision']['label']}\n{fallback}\n{short_time(prior['quote']['time'])}{age_note}"
            return label, fallback + age_note + '：' + value.get('message','本轮不可用') + '\n' + detail, price
        return '暂不判断', value.get('message','本轮不可用'), '—'
    decision = value['decision']
    quote = value['quote']
    historical = _is_historical(value, now)
    label = decision['label'] + ('（较早结果）' if historical else '') + '\n' + short_time(quote['time'])
    detail = f"行情时点 {short_time(quote['time'])}；判断完成 {short_time(value['completed_at'])}\n{decision['reason']}\n变化：{decision['change']}"
    price = f"{quote['close']:.2f}\n{short_time(quote['time'])}"
    return label, detail, price


def monitor_html(value, history=()):
    label, detail, price = decision_text(value)
    e = lambda s:escape(str(s)).replace('\n','<br>')
    html = f'<h3>盘中跟踪 · {e(label)}</h3><p>{e(detail)}</p>'
    if value and value.get('quote'):
        html += f'<p>分钟价格：{e(price)} · 五分钟已完成行情</p>'
    if value and value.get('coverage'):
        lines=[]
        for kind, caption in [('news','新闻'),('social','社交')]:
            info=value['coverage'].get(kind,{})
            state={'available':'已采集','degraded':'部分缺失或过期','unavailable':'未取得'}.get(info.get('status'),'未取得')
            lines.append(f"{caption}快照 {short_time(info.get('completed_at'))} · 匹配 {info.get('matched',0)} 条 · {state}")
        html += '<p>'+e('；'.join(lines))+'</p>'
    valid = [r for r in history if r.get('status') == 'success' and r.get('as_of') != (value or {}).get('as_of')]
    if valid:
        html += '<p><b>最近跟踪变化</b><br>'+'<br>'.join(e(f"{short_time(r['as_of'])} {r['decision']['label']}：{r['decision']['change']}") for r in reversed(valid[-4:]))+'</p>'
    return html
