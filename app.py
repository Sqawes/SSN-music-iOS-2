"""SSN.music: hybrid, single-user, loopback-only music library."""
import argparse, hashlib, io, json, os, re, secrets, sqlite3, threading, webbrowser, sys, time
from collections import OrderedDict
from contextlib import closing
import logging
from logging.handlers import RotatingFileHandler
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from playlist_import import import_public_playlist
from sources import Sources
from vault import Vault

ROOT = Path(__file__).resolve().parent
FORMATS = {'.mp3': 'audio/mpeg', '.flac': 'audio/flac', '.wav': 'audio/wav', '.ogg': 'audio/ogg', '.opus': 'audio/ogg', '.m4a': 'audio/mp4', '.aac': 'audio/aac', '.webm': 'audio/webm'}
MAX_AUDIO = 250 * 1024 * 1024
MAX_JSON = 2 * 1024 * 1024
LOG = logging.getLogger('ssn')
class ArtworkCache:
    """Thread-safe, bounded memory cache. No tokens or user audio stored."""
    def __init__(self, budget=32*1024*1024):
        self.budget=budget; self.size=0; self.items=OrderedDict(); self.lock=threading.Lock()
    def get(self,key,loader):
        with self.lock:
            entry=self.items.get(key)
            if entry and entry[0]>time.monotonic():
                self.items.move_to_end(key);return entry[1]
        value=loader()
        cost=len(value[1]) if value else 1
        if cost>self.budget:return value
        with self.lock:
            prev=self.items.pop(key,None)
            if prev:self.size-=prev[2]
            self.items[key]=(time.monotonic()+(1800 if value else 30),value,cost);self.size+=cost
            while self.size>self.budget or len(self.items)>512:
                self.size-=self.items.popitem(last=False)[1][2]
        return value

def daily_backup(path):
    db=path/'library.sqlite'
    if not db.is_file():return
    folder=path/'backups';folder.mkdir(exist_ok=True)
    dest=folder/('daily-'+time.strftime('%Y-%m-%d')+'.sqlite')
    if dest.exists():return
    tmp=dest.with_suffix('.tmp')
    try:
        with closing(sqlite3.connect(db,timeout=10)) as src,closing(sqlite3.connect(tmp,timeout=10)) as out:
            src.backup(out)
            if out.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('backup check')
        os.replace(tmp,dest)
        for old in sorted(folder.glob('daily-*.sqlite'),reverse=True)[7:]:old.unlink(missing_ok=True)
    finally:tmp.unlink(missing_ok=True)


def norm(s): return ' '.join(s.casefold().replace('ё','е').split())
def key(artist,title): return norm(artist)+'\x1f'+norm(title)
def split_track(s):
    p = re.split(r'\s+[—–-]\s+', s.strip(), maxsplit=1)
    return (p[0],p[1]) if len(p)==2 else ('',p[0])

def parse_list(raw):
    result=[]
    for line in raw.splitlines():
        line=line.strip().lstrip('\ufeff')
        if not line or line.startswith('#'): continue
        artist,title=split_track(line)
        if title: result.append((artist[:300],title[:300]))
    if not result: raise ValueError('Список пуст')
    if len(result)>5000: raise ValueError('Максимум 5000 строк')
    return result

class Library:
    def __init__(self, path, vault=None, restore=False):
        self.path=Path(path); self.path.mkdir(parents=True,exist_ok=True)
        self.audio=self.path/'audio'; self.audio.mkdir(exist_ok=True)
        self.art_cache=ArtworkCache(); self.sources=Sources(); self.vault=vault or Vault(self.path/'sources.dpapi'); self.saved_sources={}; self.vault_error=False; self.db=self.path/'library.sqlite'; self.lock=threading.RLock()
        with self.connect() as c:
            c.executescript('''CREATE TABLE IF NOT EXISTS tracks(id INTEGER PRIMARY KEY, title TEXT NOT NULL, artist TEXT NOT NULL DEFAULT '', album TEXT NOT NULL DEFAULT '', matchkey TEXT NOT NULL, filename TEXT UNIQUE, original TEXT, favorite INTEGER NOT NULL DEFAULT 0, plays INTEGER NOT NULL DEFAULT 0, lastplayed TEXT);
CREATE TABLE IF NOT EXISTS playlists(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS members(playlist INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE, track INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE, pos INTEGER NOT NULL, PRIMARY KEY(playlist,track));
CREATE TABLE IF NOT EXISTS player_settings(id INTEGER PRIMARY KEY CHECK(id=1), volume INTEGER NOT NULL CHECK(volume BETWEEN 0 AND 100), muted INTEGER NOT NULL CHECK(muted IN (0,1)));''')
            cols={r[1] for r in c.execute('PRAGMA table_info(tracks)')}
            for col in ('provider','remote_id','artwork'):
                if col not in cols:c.execute('ALTER TABLE tracks ADD COLUMN '+col+' TEXT')
            if 'collected' not in cols:
                c.execute('ALTER TABLE tracks ADD COLUMN collected INTEGER NOT NULL DEFAULT 0 CHECK(collected IN (0,1))')
                # Old releases never distinguished a manual plus from import/playback.
                # Keep every track; explicitly uploaded local files are identifiable.
                c.execute('UPDATE tracks SET collected=1 WHERE filename IS NOT NULL')
            # Retire old source while retaining library records, local files and playlists.
            if 'audius_id' in cols:
                c.execute('DROP INDEX IF EXISTS idx_audius')
                c.execute('UPDATE tracks SET artwork=NULL WHERE audius_id IS NOT NULL AND provider IS NULL')
                c.execute('ALTER TABLE tracks DROP COLUMN audius_id')
            c.execute('CREATE INDEX IF NOT EXISTS idx_remote ON tracks(provider,remote_id)')
            # Migrate the former plus-based collection once; preserve all earlier hearts.
            c.execute('CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY)')
            if not c.execute("SELECT 1 FROM schema_migrations WHERE name='heart_collection'").fetchone():
                c.execute('UPDATE tracks SET favorite=1 WHERE collected=1')
                c.execute('UPDATE tracks SET collected=favorite')
                c.execute("INSERT INTO schema_migrations VALUES('heart_collection')")
            c.execute("CREATE TABLE IF NOT EXISTS playlist_meta (playlist INTEGER PRIMARY KEY REFERENCES playlists(id) ON DELETE CASCADE, folder TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '', auto INTEGER NOT NULL DEFAULT 0)")
            c.execute("CREATE TABLE IF NOT EXISTS track_meta (track INTEGER PRIMARY KEY REFERENCES tracks(id) ON DELETE CASCADE, blocked INTEGER NOT NULL DEFAULT 0, lyrics TEXT NOT NULL DEFAULT '', eq TEXT NOT NULL DEFAULT '')")
            c.execute('CREATE INDEX IF NOT EXISTS idx_matchkey ON tracks(matchkey)')
            c.execute('CREATE INDEX IF NOT EXISTS idx_members_pos ON members(playlist,pos)')
            c.execute('CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, value TEXT NOT NULL)')
            c.execute('CREATE TABLE IF NOT EXISTS listening (day TEXT NOT NULL, track INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE, seconds REAL NOT NULL, PRIMARY KEY(day,track))')
        try:self.saved_sources=self.vault.load()
        except (OSError,ValueError):self.vault_error=True
        if restore:self.restore_sources()
    def restore_sources(self):
        with self.lock:
            for provider,d in self.saved_sources.items():
                if self.sources.status().get(provider):continue
                try:self.sources.configure({'provider':provider,**d})
                except ValueError:pass # offline or expired credentials: retain IDs and credentials
    def _credentials(self,provider,d):
        if provider=='yandex':
            token=str(d.get('token','')).strip()
            if not token or len(token)>4096:raise ValueError('Введи собственный OAuth-токен Яндекс Музыки.')
            return {'token':token}
        if provider=='navidrome':
            base=str(d.get('url','')).strip().rstrip('/');user=str(d.get('user','')).strip();password=str(d.get('password',''))
            try:p=urlsplit(base)
            except ValueError:raise ValueError('Некорректный адрес Navidrome.') from None
            if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or p.query or p.fragment or not user or not password:raise ValueError('Введи адрес сервера, логин и пароль Navidrome.')
            if any(len(x)>4096 for x in (base,user,password)):raise ValueError('Слишком длинные данные Navidrome.')
            return {'url':base,'user':user,'password':password}
        raise ValueError('Неизвестный источник')
    def _persist_sources(self,next_saved):
        if self.vault_error:raise ValueError('Хранилище авторизации не читается. Старые данные не перезаписаны.')
        if not self.vault.enabled:raise ValueError('Защищённое хранилище доступно только в Windows.')
        try:self.vault.save(next_saved)
        except (OSError,ValueError):raise ValueError('Не удалось сохранить данные авторизации в Windows. Повтори попытку.') from None
        self.saved_sources=next_saved
    def save_all_sources(self,d):
        # Save first, without depending on network availability. Blank inputs preserve existing credentials.
        with self.lock:
            next_saved={k:dict(v) for k,v in self.saved_sources.items()}
            changes={}
            for provider in ('yandex','navidrome'):
                if provider not in d:continue
                raw=d[provider]
                if not isinstance(raw,dict):raise ValueError('Некорректные данные источника.')
                if provider=='yandex' and not str(raw.get('token','')).strip():continue
                if provider=='navidrome' and not any(str(raw.get(k,'')) for k in ('url','user','password')):continue
                merged={**next_saved.get(provider,{}),**{k:v for k,v in raw.items() if isinstance(v,str) and v!=''}}
                value=self._credentials(provider,merged)
                if value!=next_saved.get(provider):changes[provider]=value
                next_saved[provider]=value
            if not next_saved:raise ValueError('Нет данных авторизации для сохранения.')
            self._persist_sources(next_saved)
            # Never keep an old account active after replacing its credentials.
            for provider in changes:self.sources.configure({'provider':provider,'disconnect':True})
            self.restore_sources()
            return {'saved':list(self.saved_sources),'connected':{k:bool(self.sources.status().get(k)) for k in self.saved_sources}}
    def configure_source(self,d):
        provider=d.get('provider')
        with self.lock:
            if provider not in ('yandex','navidrome'):raise ValueError('Неизвестный источник')
            next_saved={k:dict(v) for k,v in self.saved_sources.items()}
            if d.get('disconnect'):
                next_saved.pop(provider,None)
                if self.vault.enabled:self._persist_sources(next_saved)
                return self.sources.configure(d)
            value=self._credentials(provider,d)
            result=self.sources.configure({'provider':provider,**value})
            if self.vault.enabled:
                next_saved[provider]=value
                self._persist_sources(next_saved)
            return result
    @contextmanager
    def connect(self):
        c=sqlite3.connect(self.db,timeout=10)
        try:
            c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON')
            with c:yield c
        finally:c.close()
    def state(self):
        with self.connect() as c:
            tracks=[dict(r) for r in c.execute("SELECT t.id,t.title,t.artist,t.album,t.filename,t.provider,t.remote_id,t.artwork,t.favorite,t.plays,t.lastplayed,t.collected,COALESCE(m.blocked,0) AS blocked,COALESCE(m.eq,'') AS eq FROM tracks t LEFT JOIN track_meta m ON m.track=t.id ORDER BY t.id DESC")]
            cfg=self.sources.status()
            for t in tracks:
                local=bool(t.pop('filename')); provider=t.pop('provider'); rid=t.pop('remote_id')
                remote=bool(rid and ((provider=='yandex' and cfg['yandex']) or (provider=='navidrome' and cfg['navidrome'] and rid.startswith(cfg['nav_scope']+':'))))
                if local and not t['artwork']:t['artwork']='/art/local/'+str(t['id'])
                t.update(provider=provider,remote_id=rid,available=local or remote,source='local' if local else provider if rid and provider in ('yandex','navidrome') else 'missing',linked=bool(rid),connection_required=bool(rid and not remote and not local))
            playlists=[dict(r) for r in c.execute("SELECT p.id,p.name,COALESCE(m.folder,'') AS folder,COALESCE(m.url,'') AS url,COALESCE(m.auto,0) AS auto FROM playlists p LEFT JOIN playlist_meta m ON m.playlist=p.id ORDER BY p.id")]
            members={}
            for r in c.execute('SELECT playlist,track FROM members ORDER BY playlist,pos'):members.setdefault(r[0],[]).append(r[1])
            for p in playlists:p['tracks']=members.get(p['id'],[])
            setting=c.execute('SELECT volume,muted FROM player_settings WHERE id=1').fetchone()
            prefs={r[0]:json.loads(r[1]) for r in c.execute('SELECT name,value FROM preferences')}
        return {'tracks':tracks,'playlists':playlists,'sources':{**{k:v for k,v in cfg.items() if k!='nav_scope'},'saved':list(self.saved_sources),'persistent':self.vault.enabled and not self.vault_error,'vault_error':self.vault_error},'preferences':prefs,'player':{'volume':setting[0] if setting else 75,'muted':bool(setting[1]) if setting else False}}
    def add_audio(self,name,data):
        ext=Path(name).suffix.lower()
        if ext not in FORMATS or not data:raise ValueError('Неподдерживаемый или пустой аудиофайл')
        filename=hashlib.sha256(data).hexdigest()+ext
        artist,title=split_track(Path(name).stem); album=''
        # Optional metadata parser; no dependency required for playback.
        try:
            import mutagen
            tags=mutagen.File(io.BytesIO(data),easy=True)
            if tags:
                title=(tags.get('title') or [title])[0]; artist=(tags.get('artist') or [artist])[0]; album=(tags.get('album') or [''])[0]
        except Exception:pass
        title,artist,album=(str(x)[:300] for x in (title,artist,album)); mk=key(artist,title)
        with self.lock,self.connect() as c:
            old=c.execute('SELECT id FROM tracks WHERE filename=?',(filename,)).fetchone()
            if old:
                return old[0]
            dest=self.audio/filename
            if not dest.exists():
                tmp=dest.with_suffix(ext+'.tmp'); tmp.write_bytes(data); os.replace(tmp,dest)
            pending=c.execute('SELECT id FROM tracks WHERE matchkey=? AND filename IS NULL ORDER BY id LIMIT 1',(mk,)).fetchone()
            if pending:
                c.execute('UPDATE tracks SET filename=?,original=?,album=? WHERE id=?',(filename,name,album,pending[0]));return pending[0]
            return c.execute('INSERT INTO tracks(title,artist,album,matchkey,filename,original) VALUES(?,?,?,?,?,?)',(title,artist,album,mk,filename,name)).lastrowid
    def attach(self,c,p,t):
        c.execute('INSERT OR IGNORE INTO members VALUES(?,?,(SELECT COALESCE(MAX(pos),0)+1 FROM members WHERE playlist=?))',(p,t,p))
    def save_online(self,c,t):
        old=c.execute('SELECT id FROM tracks WHERE provider=? AND remote_id=? ORDER BY id LIMIT 1',(t['source'],t['id'])).fetchone()
        if old:
            c.execute("UPDATE tracks SET artwork=COALESCE(NULLIF(?,''),artwork),album=COALESCE(NULLIF(?,''),album) WHERE id=?",(t.get('artwork',''),t.get('album',''),old[0]));return old[0]
        mk=key(t['artist'],t['title'])
        old=c.execute('SELECT id FROM tracks WHERE matchkey=? AND remote_id IS NULL ORDER BY filename IS NULL,id LIMIT 1',(mk,)).fetchone()
        if old:
            c.execute("UPDATE tracks SET provider=?,remote_id=?,artwork=?,album=COALESCE(NULLIF(?,''),album) WHERE id=?",(t['source'],t['id'],t['artwork'],t.get('album',''),old[0]));return old[0]
        return c.execute('INSERT INTO tracks(title,artist,matchkey,provider,remote_id,artwork,album) VALUES(?,?,?,?,?,?,?)',(t['title'],t['artist'],mk,t['source'],t['id'],t['artwork'],t.get('album',''))).lastrowid
    def action(self,a,d):
        if a=='configure_source':return self.configure_source(d)
        if a=='save_all_sources':return self.save_all_sources(d)
        if a=='restore_sources':self.restore_sources();return self.sources.status()
        if a=='catalog_search':return self.sources.catalog(d.get('query',''))
        if a=='catalog_detail':return self.sources.catalog_detail(d.get('source'),d.get('kind'),str(d.get('remote_id','')))
        if a=='catalog_add':
            context=d.get('context') or {}; kind=context.get('kind')
            result=self.sources.catalog_detail(context.get('source'),kind,str(context.get('remote_id',''))) if kind else self.sources.catalog(context.get('query',''))
            t=next((x for x in result['tracks'] if x['source']==d.get('source') and x['id']==d.get('remote_id') and x['playable']),None)
            if not t:raise ValueError('Трек недоступен или результат устарел.')
            with self.lock,self.connect() as c:
                tid=self.save_online(c,t)
                if d.get('collect',True) is True:c.execute('UPDATE tracks SET favorite=1,collected=1 WHERE id=?',(tid,))
                return {'id':tid}
        if a=='online_search':return {'tracks':self.sources.search(d.get('query',''))}
        if a=='online_add':
            rows=self.sources.search(d.get('query',''))
            t=next((x for x in rows if x['source']==d.get('source') and x['id']==d.get('remote_id')),None)
            if not t:raise ValueError('Результат устарел, повтори поиск.')
            with self.lock,self.connect() as c:
                tid=self.save_online(c,t)
                if d.get('collect',True) is True:c.execute('UPDATE tracks SET favorite=1,collected=1 WHERE id=?',(tid,))
                return {'id':tid}
        if a=='resolve_track':
            tid=int(d['id'])
            with self.connect() as c:r=c.execute('SELECT artist,title,matchkey,filename,provider,remote_id FROM tracks WHERE id=?',(tid,)).fetchone()
            if not r:return {'matched':False}
            if r['filename']:return {'matched':True}
            cfg=self.sources.status()
            if r['remote_id'] and ((r['provider']=='yandex' and cfg['yandex']) or (r['provider']=='navidrome' and cfg['navidrome'] and r['remote_id'].startswith(cfg['nav_scope']+':'))):return {'matched':True}
            t=self.sources.match(r['artist'],r['title'])
            if not t:return {'matched':False}
            with self.lock,self.connect() as c:
                c.execute('UPDATE tracks SET provider=?,remote_id=?,artwork=? WHERE id=? AND matchkey=? AND filename IS NULL',(t['source'],t['id'],t['artwork'],tid,r['matchkey']))
            return {'matched':True}
        if a=='import_url' and self.sources.ym:
            name,rows=self.sources.playlist(d.get('url',''))
            with self.lock,self.connect() as c:
                p=c.execute('INSERT INTO playlists(name) VALUES(?)',(name,)).lastrowid
                c.execute('INSERT INTO playlist_meta(playlist,url) VALUES(?,?)',(p,str(d['url'])))
                for t in rows:
                    if t['playable']:tid=self.save_online(c,t)
                    else:
                        mk=key(t['artist'],t['title']); old=c.execute('SELECT id FROM tracks WHERE matchkey=? ORDER BY filename IS NULL,id LIMIT 1',(mk,)).fetchone()
                        tid=old[0] if old else c.execute('INSERT INTO tracks(title,artist,matchkey,artwork,album) VALUES(?,?,?,?,?)',(t['title'],t['artist'],mk,t.get('artwork',''),t.get('album',''))).lastrowid
                    self.attach(c,p,tid)
            members=next(x['tracks'] for x in self.state()['playlists'] if x['id']==p)
            available=sum(t['available'] for t in self.state()['tracks'] if t['id'] in members)
            return {'playlist':p,'total':len(members),'available':available}
        if a in ('import','import_url'):
            if a=='import_url':
                name,rows=import_public_playlist(d.get('url',''))
            else:
                name=str(d.get('name','Импорт'))[:120].strip() or 'Импорт'
                rows=parse_list(str(d.get('text','')))
            with self.lock,self.connect() as c:
                p=c.execute('INSERT INTO playlists(name) VALUES(?)',(name,)).lastrowid
                if a=='import_url':c.execute('INSERT INTO playlist_meta(playlist,url) VALUES(?,?)',(p,str(d['url'])))
                for artist,title in rows:
                    mk=key(artist,title); t=c.execute('SELECT id FROM tracks WHERE matchkey=? ORDER BY filename IS NULL,id LIMIT 1',(mk,)).fetchone()
                    tid=t[0] if t else c.execute('INSERT INTO tracks(title,artist,matchkey) VALUES(?,?,?)',(title,artist,mk)).lastrowid
                    self.attach(c,p,tid)
                total,available=c.execute('SELECT COUNT(*),COALESCE(SUM(t.filename IS NOT NULL),0) FROM members m JOIN tracks t ON t.id=m.track WHERE m.playlist=?',(p,)).fetchone()
                return {'playlist':p,'total':total,'available':available}
        if a=='sync_playlist':
            pid=int(d['playlist'])
            with self.connect() as c:r=c.execute('SELECT url FROM playlist_meta WHERE playlist=?',(pid,)).fetchone()
            if not r or not r[0]:raise ValueError('У этого плейлиста нет сохранённой ссылки. Укажи её в настройках плейлиста.')
            name,rows=self.sources.playlist(r[0]); ids=[]
            with self.lock,self.connect() as c:
                for t in rows:
                    if t['playable']:tid=self.save_online(c,t)
                    else:
                        mk=key(t['artist'],t['title']); old=c.execute('SELECT id FROM tracks WHERE matchkey=? ORDER BY id LIMIT 1',(mk,)).fetchone()
                        tid=old[0] if old else c.execute('INSERT INTO tracks(title,artist,matchkey) VALUES(?,?,?)',(t['title'],t['artist'],mk)).lastrowid
                    ids.append(tid)
                # Add new tracks, do not erase manually added or removed upstream tracks.
                for tid in ids:self.attach(c,pid,tid)
            return {'total':len(ids),'mode':'append'}
        if a=='lyrics_online':
            tid=int(d['id'])
            with self.connect() as c:r=c.execute('SELECT provider,remote_id FROM tracks WHERE id=?',(tid,)).fetchone()
            if not r or r['provider']!='yandex' or not r['remote_id'] or self.sources.ym is None:return {'text':'','format':'TEXT'}
            for fmt in ('LRC','TEXT'):
                try:
                    with self.sources.lock:
                        item=self.sources.ym.tracks_lyrics(r['remote_id'],format_=fmt);text=item.fetch_lyrics() if item else ''
                    if isinstance(text,str) and text.strip() and len(text)<=100000:return {'text':text,'format':fmt}
                except Exception:continue
            return {'text':'','format':'TEXT'}
        if a=='diagnostics':
            self.restore_sources();cfg=self.sources.status();results={}
            for k in ('yandex','navidrome'):
                results[k]={'saved':k in self.saved_sources,'connected':bool(cfg[k]),'reachable':False}
                if cfg[k]:
                    try:
                        if k=='yandex':results[k]['reachable']=bool(self.sources.ym.account_status())
                        else:self.sources.nav_json('ping',{});results[k]['reachable']=True
                    except Exception:pass
            with self.connect() as c:check=c.execute('PRAGMA quick_check').fetchone()[0]
            return {'sources':results,'database':check,'version':'1.1.1'}
        with self.lock,self.connect() as c:
            if a=='playlist_meta':
                pid=int(d['playlist']);folder=str(d.get('folder','')).strip()[:100];url=str(d.get('url','')).strip()[:2048];auto=int(bool(d.get('auto')))
                if url:
                    from playlist_import import endpoints
                    endpoints(url)
                c.execute('INSERT INTO playlist_meta VALUES(?,?,?,?) ON CONFLICT(playlist) DO UPDATE SET folder=excluded.folder,url=excluded.url,auto=excluded.auto',(pid,folder,url,auto));return {'ok':True}
            if a in ('block','lyrics_save','track_eq'):
                tid=int(d['id']);c.execute('INSERT OR IGNORE INTO track_meta(track) VALUES(?)',(tid,))
                if a=='block':c.execute('UPDATE track_meta SET blocked=? WHERE track=?',(int(bool(d['value'])),tid))
                elif a=='lyrics_save':
                    text=str(d.get('text',''))
                    if len(text)>100000:raise ValueError('Слишком длинный текст')
                    c.execute('UPDATE track_meta SET lyrics=? WHERE track=?',(text,tid))
                else:
                    val=d.get('eq');enc=json.dumps(val,allow_nan=False) if val is not None else ''
                    if val is not None and (not isinstance(val,list) or len(val)!=10 or any(type(x) not in (int,float) or not -12<=x<=12 for x in val)):raise ValueError('Некорректный EQ')
                    c.execute('UPDATE track_meta SET eq=? WHERE track=?',(enc,tid))
                return {'ok':True}
            if a=='lyrics_get':
                r=c.execute('SELECT lyrics FROM track_meta WHERE track=?',(int(d['id']),)).fetchone();return {'text':r[0] if r else ''}
            if a=='duplicates':
                rows=[dict(r) for r in c.execute("SELECT id,title,artist,album,provider,remote_id,filename IS NOT NULL AS local,matchkey FROM tracks WHERE matchkey IN (SELECT matchkey FROM tracks GROUP BY matchkey HAVING count(*)>1) ORDER BY matchkey,id")];return {'rows':rows}
            if a=='merge_duplicate':
                keep,drop=int(d['keep']),int(d['drop']);r=c.execute('SELECT * FROM tracks WHERE id=?',(keep,)).fetchone();q=c.execute('SELECT * FROM tracks WHERE id=?',(drop,)).fetchone()
                if keep==drop or not r or not q or r['matchkey']!=q['matchkey']:raise ValueError('Не совпадают название и исполнитель')
                if q['filename'] or (q['remote_id'] and (r['provider'],r['remote_id'])!=(q['provider'],q['remote_id'])):raise ValueError('Защита: нельзя удалить отдельный файл или отличающийся источник. Выбери запись с аудио как основную.')
                for m in c.execute('SELECT playlist,pos FROM members WHERE track=?',(drop,)).fetchall():c.execute('INSERT OR IGNORE INTO members VALUES(?,?,?)',(m['playlist'],keep,m['pos']))
                for l in c.execute('SELECT day,seconds FROM listening WHERE track=?',(drop,)).fetchall():c.execute('INSERT INTO listening VALUES(?,?,?) ON CONFLICT(day,track) DO UPDATE SET seconds=seconds+excluded.seconds',(l['day'],keep,l['seconds']))
                c.execute("UPDATE tracks SET favorite=max(favorite,?),collected=max(collected,?),plays=plays+?,lastplayed=NULLIF(max(COALESCE(lastplayed,''),COALESCE(?,'')),'') WHERE id=?",(q['favorite'],q['collected'],q['plays'],q['lastplayed'],keep))
                # Preserve text and EQ if the retained entry has no custom metadata.
                m=c.execute('SELECT * FROM track_meta WHERE track=?',(drop,)).fetchone()
                if m:
                    c.execute('INSERT OR IGNORE INTO track_meta(track) VALUES(?)',(keep,));c.execute("UPDATE track_meta SET blocked=max(blocked,?),lyrics=CASE WHEN lyrics='' THEN ? ELSE lyrics END,eq=CASE WHEN eq='' THEN ? ELSE eq END WHERE track=?",(m['blocked'],m['lyrics'],m['eq'],keep))
                c.execute('DELETE FROM tracks WHERE id=?',(drop,));return {'ok':True}
            if a=='share_import':
                name=str(d.get('name','Общий плейлист'))[:120];rows=d.get('tracks',[])
                if not isinstance(rows,list) or len(rows)>5000:raise ValueError('Некорректный плейлист')
                pid=c.execute('INSERT INTO playlists(name) VALUES(?)',(name,)).lastrowid
                for t in rows:
                    artist=str(t.get('artist',''))[:300];title=str(t.get('title',''))[:300]
                    if not title:continue
                    mk=key(artist,title);r=c.execute('SELECT id FROM tracks WHERE matchkey=? ORDER BY filename IS NULL,remote_id IS NULL,id LIMIT 1',(mk,)).fetchone()
                    tid=r[0] if r else c.execute('INSERT INTO tracks(title,artist,matchkey) VALUES(?,?,?)',(title,artist,mk)).lastrowid;self.attach(c,pid,tid)
                return {'playlist':pid}
            if a=='preferences':
                allowed={'sound','session','appearance','sort','smart','layout','integrations'}
                name=d.get('name'); value=d.get('value')
                if name not in allowed or not isinstance(value,dict):raise ValueError('Некорректные настройки')
                encoded=json.dumps(value,ensure_ascii=False,allow_nan=False)
                if len(encoded)>200000:raise ValueError('Слишком много данных')
                c.execute('INSERT INTO preferences VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value',(name,encoded))
                return {'ok':True}
            if a=='listen':
                import math
                tid=int(d['id']); secs=float(d['seconds'])
                if not math.isfinite(secs) or not 0<secs<=30:raise ValueError('Некорректное время')
                c.execute("INSERT INTO listening VALUES(date('now','localtime'),?,?) ON CONFLICT(day,track) DO UPDATE SET seconds=seconds+excluded.seconds",(tid,secs))
                return {'ok':True}
            if a=='stats':
                rows=[dict(r) for r in c.execute("SELECT t.id,t.title,t.artist,SUM(l.seconds) AS seconds FROM listening l JOIN tracks t ON t.id=l.track WHERE l.day>=date('now','localtime','-29 days') GROUP BY t.id ORDER BY seconds DESC")]
                days=[dict(r) for r in c.execute("SELECT day,SUM(seconds) AS seconds FROM listening WHERE day>=date('now','localtime','-29 days') GROUP BY day ORDER BY day")]
                return {'tracks':rows,'days':days}
            if a=='bulk':
                ids=d.get('ids'); op=d.get('op')
                if not isinstance(ids,list) or len(ids)>10000 or any(type(i) is not int for i in ids) or op not in ('favorite','unfavorite','add','remove'):raise ValueError('Некорректный выбор')
                for tid in set(ids):
                    if op in ('favorite','unfavorite'):c.execute('UPDATE tracks SET favorite=?,collected=? WHERE id=?',(int(op=='favorite'),int(op=='favorite'),tid))
                    elif op=='add':self.attach(c,int(d['playlist']),tid)
                    else:c.execute('DELETE FROM members WHERE playlist=? AND track=?',(int(d['playlist']),tid))
                return {'ok':True}
            if a=='player':
                volume=d.get('volume'); muted=d.get('muted')
                if type(volume) is not int or not 0<=volume<=100 or type(muted) is not bool:raise ValueError('Некорректная громкость')
                c.execute('INSERT INTO player_settings VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET volume=excluded.volume,muted=excluded.muted',(volume,int(muted)))
                return {'ok':True}
            if a=='playlist':
                name=str(d.get('name','')).strip()[:120]
                if not name:raise ValueError('Введите название')
                return {'playlist':c.execute('INSERT INTO playlists(name) VALUES(?)',(name,)).lastrowid}
            if a=='favorite':c.execute('UPDATE tracks SET favorite=?,collected=? WHERE id=?',(int(bool(d['value'])),int(bool(d['value'])),int(d['id'])))
            elif a=='collect':
                if type(d.get('value')) is not bool:raise ValueError('Некорректный статус коллекции')
                c.execute('UPDATE tracks SET favorite=?,collected=? WHERE id=?',(int(d['value']),int(d['value']),int(d['id'])))
            elif a=='played':c.execute("UPDATE tracks SET plays=plays+1,lastplayed=datetime('now') WHERE id=? AND (filename IS NOT NULL OR remote_id IS NOT NULL)",(int(d['id']),))
            elif a=='add':self.attach(c,int(d['playlist']),int(d['id']))
            elif a=='remove':c.execute('DELETE FROM members WHERE playlist=? AND track=?',(int(d['playlist']),int(d['id'])))
            elif a=='deleteplaylist':c.execute('DELETE FROM playlists WHERE id=?',(int(d['playlist']),))
            elif a=='edit':
                title=str(d['title']).strip()[:300]; artist=str(d.get('artist','')).strip()[:300]; album=str(d.get('album','')).strip()[:300]
                if not title:raise ValueError('Введите название трека')
                c.execute('UPDATE tracks SET title=?,artist=?,album=?,matchkey=? WHERE id=?',(title,artist,album,key(artist,title),int(d['id'])))
            elif a=='link':
                # Explicitly attach an existing audio track to an imported placeholder, preserving playlists.
                src=c.execute('SELECT * FROM tracks WHERE id=? AND filename IS NOT NULL',(int(d['source']),)).fetchone(); dst=c.execute('SELECT * FROM tracks WHERE id=? AND filename IS NULL',(int(d['id']),)).fetchone()
                if not src or not dst:raise ValueError('Трек недоступен для сопоставления')
                for r in c.execute('SELECT playlist,pos FROM members WHERE track=?',(dst['id'],)).fetchall():
                    c.execute('INSERT OR IGNORE INTO members VALUES(?,?,?)',(r['playlist'],src['id'],r['pos']))
                if dst['favorite']:c.execute('UPDATE tracks SET favorite=1,collected=1 WHERE id=?',(src['id'],))
                c.execute('DELETE FROM tracks WHERE id=?',(dst['id'],))
            else:raise ValueError('Неизвестная операция')
        return {'ok':True}
    def online(self,tid):
        with self.connect() as c:r=c.execute('SELECT provider,remote_id FROM tracks WHERE id=?',(tid,)).fetchone()
        return (r[0],r[1]) if r and r[0] and r[1] else None
    def file(self,tid):
        with self.connect() as c:r=c.execute('SELECT filename FROM tracks WHERE id=?',(tid,)).fetchone()
        return self.audio/r[0] if r and r[0] else None

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def log_error(self,*a):LOG.warning('HTTP transport error')
    def headers_common(self,typ,length,status=200,extra=None):
        self.send_response(status);self.send_header('Content-Type',typ);self.send_header('Content-Length',str(length));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https:; media-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        for k,v in (extra or {}).items():self.send_header(k,v)
        self.end_headers()
    def send_json(self,d,status=200):
        b=json.dumps(d,ensure_ascii=False).encode();self.headers_common('application/json; charset=utf-8',len(b),status);self.wfile.write(b)
    def valid(self):return self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}'
    def local_art(self,tid):
        f=self.server.library.file(tid)
        if not f or not f.is_file():return None
        try:
            import mutagen, base64
            m=mutagen.File(f); tags=getattr(m,'tags',None); data=None
            pics=getattr(m,'pictures',None) or []
            if pics:data=pics[0].data
            elif tags:
                apic=next((v for k,v in tags.items() if str(k).startswith('APIC')),None)
                if apic:data=apic.data
                elif tags.get('covr'):data=bytes(tags['covr'][0])
                elif tags.get('metadata_block_picture'):
                    from mutagen.flac import Picture
                    data=Picture(base64.b64decode(tags['metadata_block_picture'][0])).data
            if not data or len(data)>8*1024*1024:return None
            typ='image/png' if data.startswith(b'\x89PNG\r\n\x1a\n') else 'image/jpeg' if data.startswith(b'\xff\xd8') else None
            return (typ,data) if typ else None
        except Exception:return None
    def do_GET(self):
        if not self.valid():return self.send_json({'error':'Host rejected'},403)
        p=urlsplit(self.path).path
        if p=='/favicon.ico':
            b=(ROOT/'SSN.music.ico').read_bytes();self.headers_common('image/x-icon',len(b));self.wfile.write(b);return
        if p in ('/','/style.css','/main.js','/pitch-worklet.js'):
            name={'/':'index.html','/style.css':'style.css','/main.js':'main.js','/pitch-worklet.js':'pitch-worklet.js'}[p]; b=(ROOT/name).read_bytes(); self.headers_common({'index.html':'text/html; charset=utf-8','style.css':'text/css; charset=utf-8','main.js':'text/javascript; charset=utf-8','pitch-worklet.js':'text/javascript; charset=utf-8'}[name],len(b));self.wfile.write(b);return
        if p=='/api/state':return self.send_json(self.server.library.state())
        if p=='/api/token':return self.send_json({'token':self.server.token})
        if re.fullmatch(r'/art/local/\d+',p) or p in ('/art/nav','/art/yandex'):
            try:
                if p=='/art/yandex':
                    q=parse_qs(urlsplit(self.path).query);url=q.get('url',[''])[0];art=self.server.library.art_cache.get(('yandex',url),lambda:self.server.library.sources.yandex_art(url))
                elif p=='/art/nav':
                    q=parse_qs(urlsplit(self.path).query);art=self.server.library.sources.nav_art(q.get('scope',[''])[0],q.get('id',[''])[0])
                else:
                    tid=int(p.rsplit('/',1)[1]);f=self.server.library.file(tid)
                    stamp=f.stat().st_mtime_ns if f and f.is_file() else 0
                    art=self.server.library.art_cache.get(('local',tid,str(f),stamp),lambda:self.local_art(tid))
                if not art:raise ValueError()
                typ,data=art;self.headers_common(typ,len(data));self.wfile.write(data);return
            except (ValueError,OSError):return self.send_json({'error':'Обложка недоступна'},404)
        if re.fullmatch(r'/audio/\d+',p):
            f=self.server.library.file(int(p.split('/')[-1]))
            if not f or not f.is_file():
                tid=self.server.library.online(int(p.split('/')[-1]))
                if tid:return self.online_audio(tid)
                return self.send_json({'error':'Файл не найден'},404)
            size=f.stat().st_size; start=0; end=size-1;status=200; extra={'Accept-Ranges':'bytes'}; rng=self.headers.get('Range')
            if rng:
                m=re.fullmatch(r'bytes=(\d*)-(\d*)',rng)
                if not m or not any(m.groups()): self.headers_common('text/plain',0,416,{'Content-Range':f'bytes */{size}'});return
                a,b=m.groups(); start=int(a) if a else max(0,size-int(b));end=min(int(b),end) if a and b else end
                if start>end or start>=size:self.headers_common('text/plain',0,416,{'Content-Range':f'bytes */{size}'});return
                status=206;extra['Content-Range']=f'bytes {start}-{end}/{size}'
            self.headers_common(FORMATS[f.suffix],end-start+1,status,extra)
            try:
                with f.open('rb') as stream:
                    stream.seek(start); left=end-start+1
                    while left:
                        b=stream.read(min(left,65536));
                        if not b:break
                        self.wfile.write(b);left-=len(b)
            except (BrokenPipeError,ConnectionResetError):pass
            return
        return self.send_json({'error':'Not found'},404)
    def online_audio(self,tid):
        rng=self.headers.get('Range')
        if rng and not re.fullmatch(r'bytes=(?:\d+-\d*|-\d+)',rng):return self.send_json({'error':'Неверный диапазон'},416)
        try:
            quality=parse_qs(urlsplit(self.path).query).get('quality',['hq'])[0]
            if quality not in ('hq','lossless'):return self.send_json({'error':'Неверное качество'},400)
            stream=self.server.library.sources.stream(*tid,rng,quality=quality) if quality=='lossless' else self.server.library.sources.stream(*tid,rng)
        except ValueError as e:return self.send_json({'error':str(e)},502)
        with stream as r:
            typ=r.headers.get_content_type()
            if not (typ.startswith('audio/') or typ=='application/octet-stream') or r.status not in (200,206):return self.send_json({'error':'Источник не предоставил аудио'},502)
            self.send_response(r.status);self.send_header('Content-Type',getattr(r,'ssn_mime','audio/mpeg') if typ=='application/octet-stream' else typ)
            for k in ('Content-Length','Content-Range','Accept-Ranges'):
                if r.headers.get(k):self.send_header(k,r.headers[k])
            self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.end_headers()
            try:
                while chunk:=r.read(65536):self.wfile.write(chunk)
            except (OSError,ConnectionResetError,BrokenPipeError):pass
    def do_POST(self):
        if not self.valid() or not secrets.compare_digest(self.headers.get('X-Token',''),self.server.token):return self.send_json({'error':'Access denied'},403)
        origin=self.headers.get('Origin')
        if origin and origin!=f'http://127.0.0.1:{self.server.server_port}':return self.send_json({'error':'Origin rejected'},403)
        p=urlsplit(self.path); upload=p.path=='/api/audio'
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=(MAX_AUDIO if upload else MAX_JSON):raise ValueError('Размер запроса превышен или файл пуст')
            body=self.rfile.read(n)
            if len(body)!=n:raise ValueError('Запрос не завершён')
            if upload:
                name=parse_qs(p.query).get('name',[''])[0];name=Path(name.replace('\\','/')).name
                return self.send_json({'id':self.server.library.add_audio(name,body)})
            if p.path=='/api/action/quit':
                self.send_json({'ok':True});threading.Thread(target=self.server.shutdown,daemon=True).start();return
            if p.path.startswith('/api/action/'):
                return self.send_json(self.server.library.action(p.path.split('/')[-1],json.loads(body)))
            return self.send_json({'error':'Not found'},404)
        except (ValueError, KeyError, TypeError, sqlite3.IntegrityError) as e:return self.send_json({'error':str(e)},400)
        except OSError:
            LOG.warning('Disk or transport failure in POST');return self.send_json({'error':'Ошибка чтения или записи диска'},500)
        except sqlite3.Error as e:
            LOG.error('SQLite failure: %s',type(e).__name__);return self.send_json({'error':'Ошибка базы данных. Проверь диагностику.'},500)

def default_data(base=None):
    root=Path(base) if base is not None else Path(os.getenv('LOCALAPPDATA',str(Path.home()/'.local/share')))
    old=root/'VOID Music'; new=root/'SSN.music'
    # Reuse the existing database in place rather than copying or moving music.
    return new if (new/'library.sqlite').exists() or not (old/'library.sqlite').exists() else old

def backup_for_upgrade(path):
    path.mkdir(parents=True,exist_ok=True)
    marker=path/'release.txt';version='1.1.1'
    if marker.exists() and marker.read_text(encoding='utf-8').strip()==version:return
    db=path/'library.sqlite'
    if db.exists():
        backups=path/'backups';backups.mkdir(exist_ok=True)
        dest=backups/('before-'+version+'.sqlite')
        if not dest.exists():
            tmp=dest.with_suffix('.tmp')
            try:
                with closing(sqlite3.connect(db)) as src,closing(sqlite3.connect(tmp)) as out:
                    src.backup(out)
                    if out.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('backup check')
                os.replace(tmp,dest)
            finally:tmp.unlink(missing_ok=True)
    marker.write_text(version,encoding='utf-8')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--data',default=str(default_data()));parser.add_argument('--no-browser',action='store_true');parser.add_argument('--port',type=int,default=0);parser.add_argument('--desktop',action='store_true');args=parser.parse_args()
    data=Path(args.data);data.mkdir(parents=True,exist_ok=True)
    handler=RotatingFileHandler(data/'diagnostics.log',maxBytes=512*1024,backupCount=2,encoding='utf-8');handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'));LOG.addHandler(handler);LOG.setLevel(logging.INFO)
    LOG.info('Backend start')
    backup_for_upgrade(data)
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler);server.library=Library(args.data,restore=False);server.token=secrets.token_urlsafe(32)
    def maintenance():
        try:server.library.restore_sources()
        except Exception as e:LOG.warning('Authorization recovery: %s',type(e).__name__)
        while True:
            try:daily_backup(data)
            except Exception as e:LOG.warning('Daily backup: %s',type(e).__name__)
            time.sleep(3600)
    threading.Thread(target=maintenance,daemon=True).start()
    url=f'http://127.0.0.1:{server.server_port}/'
    if args.desktop:
        # The desktop host owns the server. EOF also stops it if the host crashes.
        def monitor_parent():
            try:
                while os.read(sys.stdin.fileno(),4096):pass
            except OSError:pass
            server.shutdown()
        threading.Thread(target=monitor_parent,daemon=True).start()
        print('SSN_READY '+url,flush=True)
    else:
        print(f'SSN.music 1.1.1: {url}\nДанные: {args.data}',flush=True)
        if not args.no_browser:
            timer=threading.Timer(.25,lambda:webbrowser.open(url));timer.daemon=True;timer.start()
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
if __name__=='__main__':main()
