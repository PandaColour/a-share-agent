"""Retrieve credited editorial illustrations; images never become research evidence."""
from io import BytesIO
import ipaddress
import re
import socket
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PIL import Image

MAX_BYTES = 10 * 1024 * 1024
HEADERS = {'User-Agent': 'AShareResearchArticle/1.0'}


def _public_url(url):
    parts = urlsplit(url)
    if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.port not in (None, 443):
        raise ValueError('配图仅接受公网 HTTPS 地址')
    addresses = socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError('配图地址不是公网资源')


def _get(url, *, params=None):
    for _ in range(4):
        _public_url(url)
        with requests.get(url, params=params, headers=HEADERS, timeout=(5, 12),
                          allow_redirects=False, stream=True) as response:
            if response.is_redirect:
                from urllib.parse import urljoin
                url = urljoin(url, response.headers['Location'])
                params = None
                continue
            response.raise_for_status()
            chunks, size = [], 0
            for chunk in response.iter_content(65536):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError('配图响应过大')
                chunks.append(chunk)
            return b''.join(chunks)
    raise ValueError('配图跳转次数过多')


def _json(url, params=None):
    import json
    return json.loads(_get(url, params=params))


def _openverse(query):
    data = _json('https://api.openverse.org/v1/images/',
                 {'q': query, 'license': 'cc0,by', 'page_size': 5})
    for row in data.get('results', []):
        if row.get('license') not in {'cc0', 'by'} or not row.get('creator') or not row.get('foreign_landing_url'):
            continue
        yield dict(url=row.get('thumbnail') or row.get('url'), source_url=row['foreign_landing_url'],
                   title=row.get('title') or query, credit=row['creator'],
                   license='CC0' if row['license'] == 'cc0' else 'CC BY '+row.get('license_version', ''),
                   license_url=row.get('license_url', ''), provider='Openverse')


def _nasa(query):
    # NASA's library is a relevant supplementary source only for computing/space imagery.
    if re.search(r'server|data cent[er]+|supercomputer|服务器|机房|算力', query, re.I):
        query = 'supercomputer'
    elif not re.search(r'satellite|spacecraft|卫星|航天', query, re.I):
        return
    data = _json('https://images-api.nasa.gov/search', {'q': query, 'media_type': 'image', 'page_size': 5})
    for row in data.get('collection', {}).get('items', []):
        info = (row.get('data') or [{}])[0]
        links = [x['href'] for x in row.get('links', []) if x.get('render') == 'image']
        if not links or not info.get('nasa_id'):
            continue
        description = re.sub('<[^>]*>', '', info.get('description', ''))
        credit = re.search(r'Credit:\s*([^\n<]+?)(?:\s{2}|$)', description)
        credit = credit.group(1).strip() if credit else info.get('photographer', 'NASA')
        # Do not assume externally supplied NASA-library imagery is NASA-owned.
        if 'NASA' not in credit or any(x in credit.lower() for x in ('getty', 'copyright', 'shutterstock')):
            continue
        yield dict(url=links[0], source_url='https://images.nasa.gov/details/'+info['nasa_id'],
                   title=info.get('title', query), credit=credit,
                   license='NASA media guidelines', license_url='https://www.nasa.gov/nasa-brand-center/images-and-media/', provider='NASA')


def _download(candidate, target):
    data = _get(candidate['url'])
    with Image.open(BytesIO(data)) as image:
        if image.width * image.height > 30_000_000 or min(image.size) < 200:
            raise ValueError('配图尺寸不适用')
        if image.format not in {'JPEG', 'PNG', 'WEBP'}:
            raise ValueError('配图格式不适用')
        # Use the complete photograph, resized only; no invented content or cropped evidence.
        image.convert('RGB').save(target, format='JPEG', quality=88)
    return dict(candidate, path=str(target))


def collect_images(cards, folder):
    folder = Path(folder)
    assets = {}
    for index, card in enumerate(cards):
        query = card.get('image_query', '').strip()
        if not query:
            continue
        for provider in (_openverse, _nasa):
            try:
                for candidate in provider(query):
                    try:
                        folder.mkdir(parents=True, exist_ok=True)
                        assets[card['id']] = _download(candidate, folder/f'{index}.jpg')
                        print(f"[自媒体] 配图 {card['id']}：{candidate['provider']} · {candidate['title']}", flush=True)
                        break
                    except (requests.RequestException, OSError, ValueError, socket.gaierror):
                        continue
            except (requests.RequestException, OSError, ValueError, KeyError):
                print(f'[自媒体] {provider.__name__[1:]} 配图检索不可用，尝试补充来源', flush=True)
            if card['id'] in assets:
                break
        if card['id'] not in assets:
            print(f"[自媒体] {card['id']} 未取得合适配图，使用商业模式关系图", flush=True)
    return assets
