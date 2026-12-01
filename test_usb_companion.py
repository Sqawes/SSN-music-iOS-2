import hashlib,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import usb_companion as u
class USBTests(unittest.TestCase):
    def test_device_filter(self):
        valid='a'*40
        with patch.object(u,'cli',return_value=json.dumps([valid,'bad',None])) as c:
            self.assertEqual(u.devices(),[valid]);c.assert_called_once_with('usbmux','list','--usb','--simple')
    def test_bundle_rewritten(self):
        with patch.object(u,'cli',return_value=json.dumps({'com.ssnmusic.mobile.signed':{'CFBundleDisplayName':'SSN.music'},'other':{'CFBundleDisplayName':'Other'}})):
            self.assertEqual(u.find_bundle('a'*40),'com.ssnmusic.mobile.signed')
    def test_ambiguous_refused(self):
        with patch.object(u,'cli',return_value=json.dumps({'a':{'CFBundleDisplayName':'SSN.music'},'b':{'CFBundleDisplayName':'SSN.music'}})):
            with self.assertRaises(RuntimeError):u.find_bundle('a'*40)
    def test_document_access_only(self):
        with patch.object(u,'cli') as c:
            u.push('a'*40,'com.ssnmusic.mobile',Path('x'), 'ssn-usb-status.json');args=c.call_args.args
            self.assertIn('--documents',args);self.assertEqual(args[-1],'/Documents/ssn-usb-status.json')
    def test_transfer_manifest_after_payload(self):
        events=[];udid='a'*40
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'Трек.mp3';f.write_bytes(b'fake-audio')
            def push(*args,**kw):events.append(('audio',Path(args[2]).read_bytes(),args[3]))
            def manifest(*args):events.append(('manifest',args[3],args[2]))
            with patch.object(u,'devices',return_value=[udid]),patch.object(u,'push',side_effect=push),patch.object(u,'push_json',side_effect=manifest):
                ident=u.transfer(udid,'com.ssnmusic.mobile',f)
        self.assertEqual(events[0][0],'audio');m=events[1][1];self.assertEqual(m['id'],ident);self.assertEqual(m['name'],'Трек.mp3');self.assertEqual(m['sha256'],hashlib.sha256(b'fake-audio').hexdigest());self.assertEqual(m['bytes'],10)
    def test_no_manifest_on_error(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'track.wav';f.write_bytes(b'audio')
            with patch.object(u,'devices',return_value=['x']),patch.object(u,'push',side_effect=RuntimeError('disconnected')),patch.object(u,'push_json') as m:
                with self.assertRaises(RuntimeError):u.transfer('x','bundle',f)
                m.assert_not_called()
    def test_unsupported(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'bad.exe';f.write_bytes(b'x')
            with patch.object(u,'push') as p:
                with self.assertRaises(ValueError):u.transfer('x','bundle',f)
                p.assert_not_called()
    def test_status(self):
        with tempfile.TemporaryDirectory() as d,patch.object(u,'STATUS',Path(d)/'status.json'):
            u.write_status(True);self.assertTrue(json.loads(u.STATUS.read_text())['connected']);u.write_status(False);self.assertFalse(json.loads(u.STATUS.read_text())['connected'])
if __name__=='__main__':unittest.main()
