"""Windows user-bound DPAPI storage; never write credentials in plaintext."""
import ctypes, json, os, sys
from pathlib import Path
from ctypes import wintypes

class Blob(ctypes.Structure):
    _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]

def crypt(data, protect):
    if sys.platform!='win32':raise OSError('DPAPI is available only on Windows')
    crypt32=ctypes.WinDLL('crypt32',use_last_error=True); kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    arr=(ctypes.c_ubyte*len(data)).from_buffer_copy(data); src=Blob(len(data),arr); dst=Blob()
    fn=crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    fn.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
    fn.restype=wintypes.BOOL
    kernel.LocalFree.argtypes=[ctypes.c_void_p];kernel.LocalFree.restype=ctypes.c_void_p
    if not fn(ctypes.byref(src),None,None,None,None,1,ctypes.byref(dst)):raise ctypes.WinError(ctypes.get_last_error())
    try:return ctypes.string_at(dst.data,dst.size)
    finally:kernel.LocalFree(dst.data)

class Vault:
    def __init__(self,path):self.path=Path(path);self.enabled=sys.platform=='win32'
    def load(self):
        if not self.enabled or not self.path.exists():return {}
        obj=json.loads(crypt(self.path.read_bytes(),False))
        if not isinstance(obj,dict):raise ValueError('Invalid vault')
        return {k:v for k,v in obj.items() if k in ('yandex','navidrome') and isinstance(v,dict)}
    def save(self,data):
        if not self.enabled:raise OSError('DPAPI unavailable')
        if not data:
            self.path.unlink(missing_ok=True);return
        tmp=self.path.with_suffix('.tmp')
        try:
            with tmp.open('wb') as f:
                f.write(crypt(json.dumps(data,ensure_ascii=False).encode(),True));f.flush();os.fsync(f.fileno())
            os.replace(tmp,self.path)
        finally:tmp.unlink(missing_ok=True)
