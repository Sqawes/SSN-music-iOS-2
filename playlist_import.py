"""Read public Yandex Music playlist metadata; never download audio or credentials."""
import json, re, time
from urllib.parse import urlsplit, urlencode, unquote, quote
from urllib.request import build_opener, HTTPRedirectHandler, Request
from urllib.error import URLError, HTTPError

HOSTS = {'music.yandex.ru', 'music.yandex.com', 'music.yandex.by', 'music.yandex.kz', 'music.yandex.uz'}
MAX_BYTES = 16 * 1024 * 1024
MAX_TRACKS = 5000

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def endpoints(link):
    if not isinstance(link, str) or len(link)>2048:
        raise ValueError('Вставь ссылку на публичный плейлист Яндекс Музыки.')
    try:
        p=urlsplit(link.strip())
        if p.scheme!='https' or p.hostname not in HOSTS or p.username or p.password or p.port not in (None,443):
            raise ValueError()
    except ValueError:
        raise ValueError('Поддерживаются только HTTPS-ссылки music.yandex.ru и региональных доменов Яндекс Музыки.') from None
    path=unquote(p.path).rstrip('/')
    m=re.fullmatch(r'/playlists/([A-Za-z0-9._-]{1,120})',path)
    if m and m[1] not in ('.','..'):
        return ['https://api.music.yandex.ru/playlist/'+quote(m[1],safe='')]
    m=re.fullmatch(r'/(?:users/([A-Za-z0-9._-]{1,120})/playlists|iframe/playlist/([A-Za-z0-9._-]{1,120}))/([A-Za-z0-9._-]{1,120})',path)
    if m:
        owner,kind=m[1] or m[2],m[3]
        if owner in ('.','..') or kind in ('.','..'):raise ValueError('Некорректная ссылка.')
        if kind.isdecimal():
            return ['https://music.yandex.ru/handlers/playlist.jsx?'+urlencode({'owner':owner,'kinds':kind})]
        return ['https://api.music.yandex.ru/playlist/'+quote(kind,safe='')]
    raise ValueError('Нужна ссылка на плейлист, а не на трек, альбом или страницу профиля.')

def fetch_json(url):
    req=Request(url,headers={'Accept':'application/json','User-Agent':'SSN.music/0.5.0'})
    try:
        with build_opener(NoRedirect()).open(req,timeout=10) as r:
            data=bytearray(); deadline=time.monotonic()+25
            while True:
                if time.monotonic()>deadline:raise ValueError('Время ожидания Яндекс Музыки истекло.')
                chunk=r.read1(65536)
                if not chunk:break
                data.extend(chunk)
                if len(data)>MAX_BYTES:raise ValueError('Плейлист слишком большой.')
    except HTTPError as e:
        raise ValueError(f'Яндекс Музыка не предоставила плейлист (HTTP {e.code}). Проверь публичный доступ или используй TXT.') from None
    except (URLError, OSError):
        raise ValueError('Не удалось подключиться к Яндекс Музыке. Проверь интернет или используй TXT.') from None
    try:return json.loads(data)
    except (ValueError, UnicodeError):raise ValueError('Яндекс вернул не список треков. Возможно, нужна авторизация или изменился API. Используй TXT.') from None

def parse_playlist(data):
    if not isinstance(data,dict):raise ValueError('Неизвестный формат ответа Яндекс Музыки.')
    p=data.get('result') or data.get('playlist')
    if not isinstance(p,dict) or p.get('visibility')=='private':raise ValueError('Плейлист недоступен. Проверь публичный доступ.')
    tracks=p.get('tracks')
    if not isinstance(tracks,list) or not tracks:raise ValueError('Плейлист пуст или недоступен.')
    count=p.get('trackCount')
    if type(count) is int and count>len(tracks):raise ValueError('Яндекс вернул неполный плейлист. Используй импорт TXT.')
    if len(tracks)>MAX_TRACKS:raise ValueError('Максимум 5000 треков за один импорт.')
    rows=[]
    for entry in tracks:
        t=entry.get('track',entry) if isinstance(entry,dict) else None
        if not isinstance(t,dict) or not isinstance(t.get('title'),str) or not t['title'].strip():raise ValueError('В ответе отсутствуют данные некоторых треков. Импорт остановлен; используй TXT.')
        artists=t.get('artists') or []
        if not isinstance(artists,list):raise ValueError('Некорректный список исполнителей.')
        artist=', '.join(a['name'] for a in artists if isinstance(a,dict) and isinstance(a.get('name'),str))
        title=t['title'].strip()
        rows.append((artist[:300],title[:300]))
    name=p.get('title')
    return (name.strip()[:120] if isinstance(name,str) and name.strip() else 'Яндекс Музыка',rows)

def import_public_playlist(link, fetch=None):
    return parse_playlist((fetch or fetch_json)(endpoints(link)[0]))
