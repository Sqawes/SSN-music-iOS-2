"""SSN.music mobile companion. Loopback only; expose via private HTTPS, never Funnel."""
import argparse, json, os, re, secrets, threading, time
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from http.server import ThreadingHTTPServer
from app import Handler, Library, default_data, daily_backup, FORMATS

ALLOWED = {'catalog_search', 'catalog_detail', 'catalog_add', 'favorite', 'import_url', 'restore_sources'}

class MobileHandler(Handler):
    def valid(self):
        return getattr(self, '_authorized', False)
    def authorize(self):
        self._authorized = False
        path = urlsplit(self.path)
        parts = path.path.split('/', 2)
        if len(parts) != 3 or not secrets.compare_digest(parts[1], self.server.mobile_key):
            self.send_json({'error':'Access denied'}, 403); return False
        self.path = '/' + parts[2] + (('?' + path.query) if path.query else '')
        self._authorized = True
        return True
    def do_GET(self):
        if not self.authorize(): return
        p = urlsplit(self.path).path
        if p == '/health': return self.send_json({'version':'1.1.1-mobile','ok':True})
        if p == '/api/state':
            state = self.server.library.state()
            return self.send_json({'tracks':state['tracks'], 'playlists': [{'id':x['id'],'name':x['name'],'tracks':x['tracks']} for x in state['playlists']], 'sources': {k:bool(state['sources'].get(k)) for k in ('yandex','navidrome')}})
        if re.fullmatch(r'/(?:audio|art/local)/\d+',p) or p in ('/art/nav','/art/yandex'):
            return super().do_GET()
        return self.send_json({'error':'Not found'},404)
    def do_POST(self):
        if not self.authorize(): return
        p = urlsplit(self.path).path
        action = p.removeprefix('/api/action/')
        if not p.startswith('/api/action/') or action not in ALLOWED:
            return self.send_json({'error':'Not found'},404)
        # Browser-based cross-origin requests are not supported.
        if self.headers.get('Origin'): return self.send_json({'error':'Origin rejected'},403)
        try:
            n = int(self.headers.get('Content-Length','0'))
            if not 0 < n <= 65536: raise ValueError()
            d = json.loads(self.rfile.read(n))
            if not isinstance(d,dict): raise ValueError()
            return self.send_json(self.server.library.action(action,d))
        except (ValueError,TypeError,KeyError): return self.send_json({'error':'Запрос не выполнен. Проверь источник и данные.'},400)
        except Exception: return self.send_json({'error':'Ошибка музыкального источника'},502)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--data',default=str(default_data())); ap.add_argument('--port',type=int,default=18765); a=ap.parse_args()
    root=Path(a.data); root.mkdir(parents=True,exist_ok=True)
    keyfile=root/'mobile-bridge.key'
    if keyfile.exists(): key=keyfile.read_text().strip()
    else:
        key=secrets.token_urlsafe(32)
        fd=os.open(keyfile,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as f:f.write(key)
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}',key): raise RuntimeError('Invalid bridge key')
    s=ThreadingHTTPServer(('127.0.0.1',a.port),MobileHandler); s.mobile_key=key; s.library=Library(root)
    def restore():
        while True:
            try:s.library.restore_sources(); daily_backup(root)
            except Exception:pass
            time.sleep(300)
    threading.Thread(target=restore,daemon=True).start()
    print(f'SSN.music Mobile Bridge\n127.0.0.1:{a.port}\nКлюч подключения (не передавай другим): {key}\nДержи окно открытым. Только приватный HTTPS-прокси.',flush=True)
    try:s.serve_forever()
    except KeyboardInterrupt:pass
    finally:s.server_close()
if __name__=='__main__':main()
