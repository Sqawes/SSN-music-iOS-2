"""Authorized streaming sources. Credentials live in memory only."""
import hashlib, json, os, re, secrets, threading, unicodedata
from urllib.parse import urlsplit, urlencode, parse_qs, quote
from urllib.request import Request, urlopen, build_opener
from playlist_import import endpoints, NoRedirect


def normalized(s):
    return ' '.join(re.findall(r'\w+', unicodedata.normalize('NFKC',str(s)).casefold().replace('ё','е')))

def exact_match(artist,title,rows):
    if not artist:return None
    candidates=[r for r in rows if normalized(r['artist'])==normalized(artist) and normalized(r['title'])==normalized(title)]
    return candidates[0] if candidates else None

class Sources:
    def __init__(self):
        self.ym=None; self.nav=None; self.lock=threading.RLock()
    def status(self):
        return {'yandex':self.ym is not None,'navidrome':self.nav is not None,'nav_scope':self.nav[3] if self.nav else ''}
    def configure(self,d):
        provider=d.get('provider')
        if provider=='yandex':
            if d.get('disconnect'):
                self.ym=None;return self.status()
            token=str(d.get('token','')).strip()
            if not token or len(token)>4096:raise ValueError('Введи собственный OAuth-токен Яндекс Музыки.')
            try:
                from yandex_music import Client
            except ImportError:raise ValueError('Запусти INSTALL_YANDEX.cmd для установки библиотеки.') from None
            try:
                client=Client(token).init()
                if not client.account_status():raise ValueError()
            except Exception:raise ValueError('Яндекс не подтвердил авторизацию. Проверь токен и доступ к сервису.') from None
            self.ym=client
        elif provider=='navidrome':
            if d.get('disconnect'):
                self.nav=None;return self.status()
            base=str(d.get('url','')).strip().rstrip('/'); user=str(d.get('user','')).strip(); password=str(d.get('password',''))
            p=urlsplit(base)
            if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or p.query or p.fragment or not user or not password:raise ValueError('Введи адрес сервера, логин и пароль Navidrome.')
            # HTTP is acceptable for a trusted local server; remote servers should use HTTPS.
            scope=hashlib.sha256((base+'\0'+user).encode()).hexdigest()[:24]
            conf=(base,user,password,scope)
            self.nav_json('ping',{},conf)
            self.nav=conf
        else:raise ValueError('Неизвестный источник')
        return self.status()
    def nav_url(self,method,params,conf=None):
        base,user,pwd,_=conf or self.nav
        salt=secrets.token_hex(12); token=hashlib.md5((pwd+salt).encode()).hexdigest()
        return base+'/rest/'+method+'.view?'+urlencode({'u':user,'t':token,'s':salt,'v':'1.16.1','c':'SSN.music','f':'json',**params})
    def nav_json(self,method,params,conf=None):
        try:
            with build_opener(NoRedirect()).open(self.nav_url(method,params,conf),timeout=15) as r:
                payload=json.loads(r.read(8*1024*1024))['subsonic-response']
            if payload.get('status')!='ok':raise ValueError()
            return payload
        except Exception:raise ValueError('Navidrome: сервер недоступен или не принял авторизацию.') from None
    def ym_row(self,t):
        if not t or not getattr(t,'title',None):return None
        cover=self.ym_cover(t)
        albums=getattr(t,'albums',None) or []
        if not cover and albums:cover=self.ym_cover(albums[0])
        return {'source':'yandex','id':str(t.id),'artist':', '.join(a.name for a in (t.artists or []) if a.name),'title':t.title,'album':getattr(albums[0],'title','') if albums else '', 'artwork':cover,'playable':getattr(t,'available',False) is True}
    @staticmethod
    def ym_cover(t):
        cover=getattr(t,'cover_uri',None) or getattr(getattr(t,'cover',None),'uri',None) or ''
        if not isinstance(cover,str) or not cover:return ''
        return 'https://'+cover.removeprefix('https://').replace('%%','400x400')
    @staticmethod
    def nav_cover(t,conf):
        return '/art/nav?'+urlencode({'scope':conf[3],'id':t['coverArt']}) if t.get('coverArt') else ''
    def nav_row(self,t,conf):
        return {'source':'navidrome','id':conf[3]+':'+str(t['id']),'artist':t.get('artist',''),'title':t['title'],'album':t.get('album',''),'artwork':self.nav_cover(t,conf),'playable':True}
    def catalog(self,query):
        query=str(query).strip()[:300]; result={'tracks':[],'albums':[],'artists':[],'warnings':[]}
        if not query:return result
        if not self.ym and not self.nav:raise ValueError('Подключи музыкальный источник в меню «Источники».')
        if self.ym:
            # Separate queries avoid the tiny, mixed result sets returned by type=all.
            for kind in ('track','album','artist'):
                try:
                    with self.lock:r=self.ym.search(query,type_=kind)
                    for t in (getattr(getattr(r,kind+'s',None),'results',None) or [])[:30]:
                        if kind=='track':
                            row=self.ym_row(t)
                            if row:result['tracks'].append(row)
                        elif getattr(t,'id',None) is not None:
                            result[kind+'s'].append({'source':'yandex','id':str(t.id),'title':getattr(t,'title',None) or getattr(t,'name',''),'artist':', '.join(a.name for a in (getattr(t,'artists',None) or []) if a.name),'artwork':self.ym_cover(t)})
                except Exception:result['warnings'].append('Яндекс: '+{'track':'треки','album':'альбомы','artist':'исполнители'}[kind]+' недоступны')
        if self.nav:
            try:
                conf=self.nav;r=self.nav_json('search3',{'query':query,'artistCount':30,'albumCount':30,'songCount':30},conf).get('searchResult3',{})
                result['tracks'].extend(self.nav_row(t,conf) for t in r.get('song',[]) if t.get('id') and t.get('title'))
                for kind in ('album','artist'):
                    result[kind+'s'].extend({'source':'navidrome','id':conf[3]+':'+str(t['id']),'title':t.get('name') or t.get('title',''),'artist':t.get('artist',''),'artwork':self.nav_cover(t,conf)} for t in r.get(kind,[]) if t.get('id'))
            except Exception:result['warnings'].append('Navidrome недоступен')
        return result
    def catalog_detail(self,provider,kind,remote_id):
        result={'tracks':[],'albums':[],'artists':[],'warnings':[]}
        if kind not in ('album','artist'):raise ValueError('Неизвестный тип результата')
        try:
            if provider=='yandex' and self.ym:
                with self.lock:
                    if kind=='album':
                        album=self.ym.albums_with_tracks(remote_id); songs=[t for vol in (album.volumes or []) for t in vol]
                    else:
                        songs=self.ym.artists_tracks(remote_id,page=0,page_size=100).tracks or []
                result['tracks']=[r for t in songs if (r:=self.ym_row(t))]
            elif provider=='navidrome' and self.nav and remote_id.startswith(self.nav[3]+':'):
                conf=self.nav; rid=remote_id.split(':',1)[1]
                if kind=='album':
                    songs=self.nav_json('getAlbum',{'id':rid},conf).get('album',{}).get('song',[])
                    result['tracks']=[self.nav_row(t,conf) for t in songs if t.get('id') and t.get('title')]
                else:
                    albums=self.nav_json('getArtist',{'id':rid},conf).get('artist',{}).get('album',[])
                    result['albums']=[{'source':'navidrome','id':conf[3]+':'+str(t['id']),'title':t.get('name') or t.get('title',''),'artist':t.get('artist',''),'artwork':self.nav_cover(t,conf)} for t in albums if t.get('id')]
            else:raise ValueError()
        except Exception:raise ValueError('Не удалось открыть карточку. Проверь подключение источника.') from None
        return result
    def yandex_art(self,url):
        u=urlsplit(url)
        if u.scheme!='https' or u.hostname not in ('avatars.yandex.net','avatars.mds.yandex.net','avatars.yandex.ru','avatars.mds.yandex.ru') or u.username or u.password or u.port not in (None,443) or len(url)>2048:raise ValueError('Обложка недоступна')
        try:
            with build_opener(NoRedirect()).open(Request(url,headers={'Accept':'image/*'}),timeout=10) as r:
                typ=r.headers.get_content_type(); data=r.read(8*1024*1024+1)
            if typ not in ('image/jpeg','image/png','image/webp','image/gif') or len(data)>8*1024*1024:raise ValueError()
            return typ,data
        except Exception:raise ValueError('Обложка недоступна') from None
    def nav_art(self,scope,rid):
        conf=self.nav
        if not conf or scope!=conf[3] or not rid or len(rid)>512:raise ValueError('Обложка недоступна')
        try:
            with build_opener(NoRedirect()).open(self.nav_url('getCoverArt',{'id':rid,'size':400},conf),timeout=10) as r:
                typ=r.headers.get_content_type(); data=r.read(8*1024*1024+1)
            if typ not in ('image/jpeg','image/png','image/webp','image/gif') or len(data)>8*1024*1024:raise ValueError()
            return typ,data
        except Exception:raise ValueError('Обложка недоступна') from None
    def playlist(self,link):
        # Validate all input via the existing strict URL parser.
        endpoint=endpoints(link)[0]; client=self.ym
        if client is None:raise ValueError('Сначала подключи Яндекс Музыку в «Источники».')
        try:
            with self.lock:
                if '/playlist/' in endpoint: p=client.playlist(endpoint.rsplit('/',1)[1])
                else:
                    q=parse_qs(urlsplit(endpoint).query);p=client.users_playlists(q['kinds'][0],user_id=q['owner'][0])
                if not p:raise ValueError()
                entries=p.tracks or []
                if not entries or len(entries)<(p.track_count or 0) or len(entries)>5000:raise ValueError()
                # Fetch sparse entries in batches, preserving the original ordering.
                sparse=[str(e.id) for e in entries if not getattr(e,'track',None) or not getattr(e.track,'title',None)]
                fetched={}
                for i in range(0,len(sparse),100):
                    for t in client.tracks(sparse[i:i+100]) or []:fetched[str(t.id)]=t
                rows=[]
                for e in entries:
                    t=getattr(e,'track',None)
                    if not t or not getattr(t,'title',None):t=fetched.get(str(e.id))
                    row=self.ym_row(t)
                    if not row:raise ValueError()
                    rows.append(row)
                return p.title or 'Яндекс Музыка',rows
        except Exception:raise ValueError('Яндекс не вернул полный плейлист. Проверь авторизацию, доступ к списку и регион.') from None
    def search(self,query,provider=None):
        query=str(query).strip()[:300];rows=[];errors=[]
        if not query:return rows
        if self.ym and provider in (None,'yandex'):
            try:
                with self.lock:
                    r=self.ym.search(query,type_='track'); songs=getattr(r,'tracks',None)
                    rows.extend(x for t in (getattr(songs,'results',None) or []) if (x:=self.ym_row(t)) and x['playable'])
            except Exception:errors.append('Яндекс Музыка недоступна')
        if self.nav and provider in (None,'navidrome'):
            try:
                conf=self.nav
                r=self.nav_json('search3',{'query':query,'artistCount':0,'albumCount':0,'songCount':30},conf)
                rows.extend(self.nav_row(t,conf) for t in r.get('searchResult3',{}).get('song',[]) if t.get('id') and t.get('title'))
            except ValueError:errors.append('Navidrome недоступен')
        if not rows and errors:raise ValueError('; '.join(errors))
        return rows
    def match(self,artist,title):
        if not self.ym and not self.nav:raise ValueError('Подключи хотя бы один источник в настройках.')
        return exact_match(artist,title,self.search(artist+' '+title))
    def stream(self,provider,tid,rng,quality="hq"):
        headers={'Accept-Encoding':'identity'}
        if rng:headers['Range']=rng
        try:
            if provider=='yandex':
                client=self.ym
                if not client:raise ValueError()
                def get_raw(q,codecs):
                    with self.lock:
                        info=client.tracks_file_info(tid,quality=q,codecs=codecs,transport='raw')
                    d=info.download_info if info else None
                    if not d or d.transport!='raw' or d.codec not in codecs or d.quality not in ('hq','nq','lossless') or getattr(d,'key',None):raise ValueError()
                    if d.codec=='flac' and d.quality!='lossless':raise ValueError()
                    p=urlsplit(d.url)
                    if p.scheme!='https' or not p.hostname or not any(p.hostname==h or p.hostname.endswith('.'+h) for h in ('yandex.net','yandex.ru','yandex.com')):raise ValueError()
                    return d
                if quality=='lossless':
                    try:d=get_raw('lossless',['flac','mp3'])
                    except Exception:d=get_raw('hq',['mp3'])
                else:d=get_raw('hq',['mp3'])
                url=d.url
            elif provider=='navidrome':
                conf=self.nav
                if not conf or not tid.startswith(conf[3]+':'):raise ValueError()
                url=self.nav_url('stream',{'id':tid.split(':',1)[1],'format':'raw' if quality=='lossless' else 'mp3'},conf)
            else:raise ValueError()
            response=build_opener(NoRedirect()).open(Request(url,headers=headers),timeout=20)
            if provider=='yandex':response.ssn_mime='audio/flac' if d.codec=='flac' else 'audio/mpeg'
            return response
        except Exception:raise ValueError('Аудиопоток недоступен. Проверь подписку/права доступа, подключение и источник.') from None
