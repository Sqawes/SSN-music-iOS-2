import io, json, tempfile, threading, unittest, wave
from pathlib import Path
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer
from app import Library
from mobile_bridge import MobileHandler

class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(); cls.library=Library(Path(cls.tmp.name)); stream=io.BytesIO()
        with wave.open(stream,'wb') as w:w.setparams((1,2,8000,800, 'NONE','not compressed'));w.writeframes(b'\x00\x00'*800)
        cls.data=stream.getvalue();cls.track=cls.library.add_audio('Artist - Title.wav',cls.data)
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),MobileHandler);cls.server.library=cls.library;cls.server.mobile_key='A'*43
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start();cls.url=f'http://127.0.0.1:{cls.server.server_port}';cls.base=cls.url+'/'+cls.server.mobile_key
    @classmethod
    def tearDownClass(cls):cls.server.shutdown();cls.server.server_close();cls.thread.join();cls.tmp.cleanup()
    def get(self,path,headers=None):return urlopen(Request(self.base+path,headers=headers or {}),timeout=4)
    def post(self,path,data,headers=None):return urlopen(Request(self.base+path,data=json.dumps(data).encode(),headers={'Content-Type':'application/json',**(headers or {})}),timeout=4)
    def test_auth(self):
        with self.assertRaises(HTTPError) as e:urlopen(self.url+'/bad/api/state',timeout=4)
        self.assertEqual(e.exception.code,403)
    def test_state(self):
        with self.get('/api/state') as r:d=json.load(r)
        self.assertEqual(set(d),{'tracks','playlists','sources'});self.assertEqual(d['tracks'][0]['title'],'Title');self.assertNotIn('token',str(d))
    def test_audio(self):
        with self.get('/audio/'+str(self.track)) as r:self.assertEqual(r.read(),self.data)
    def test_range(self):
        with self.get('/audio/'+str(self.track),{'Range':'bytes=10-19'}) as r:self.assertEqual(r.status,206);self.assertEqual(r.read(),self.data[10:20])
    def test_favorite(self):
        with self.post('/api/action/favorite',{'id':self.track,'value':True}) as r:self.assertTrue(json.load(r)['ok'])
        self.assertEqual(self.library.state()['tracks'][0]['favorite'],1)
    def test_admin_blocked(self):
        for p in ['/api/action/quit','/api/action/save_all_sources','/api/action/configure_source','/api/action/deleteplaylist']:
            with self.assertRaises(HTTPError) as e:self.post(p,{})
            self.assertEqual(e.exception.code,404)
        with self.assertRaises(HTTPError) as e:self.get('/api/token')
        self.assertEqual(e.exception.code,404)
    def test_cross_origin(self):
        with self.assertRaises(HTTPError) as e:self.post('/api/action/favorite',{'id':self.track,'value':False},{'Origin':'https://example.com'})
        self.assertEqual(e.exception.code,403)
    def test_health(self):
        with self.get('/health') as r:self.assertTrue(json.load(r)['ok'])
if __name__=='__main__':unittest.main()
