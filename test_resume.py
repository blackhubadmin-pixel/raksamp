"""Simulate interruption, partial-content resume and content deduplication."""
import io,json,hashlib,tempfile
from pathlib import Path
from unittest.mock import patch
import import_media
payload=json.dumps(dict(layers=[dict(ty=1)],fr=24,ip=0,op=60)).encode()+b' '*70000
digest=hashlib.sha256(payload).hexdigest()
class Stream(io.BytesIO):
    url='https://example.invalid/data.json'
    def read(self,n):
        if self.status==200 and self.tell()>0:raise ConnectionError()
        return super().read(n)
def fetch(req,timeout):
    assert timeout>0
    partial=req.get_header('Range')
    if partial:assert partial=='bytes=65536-'
    data=Stream(payload[65536:] if partial else payload)
    data.status=206 if partial else 200
    return data
with tempfile.TemporaryDirectory() as d:
    p=Path(d)
    folder=p/'own'
    folder.mkdir()
    (p/'gifts.json').write_text('[{"id":"a"},{"id":"b"}]')
    (folder/'manifest.json').write_text(json.dumps({'a':dict(url=Stream.url,format='json',sha256=digest)}))
    with patch.object(import_media,'web',p),patch('urllib.request.urlopen',side_effect=fetch) as f:
        assert import_media.install(folder)==1
        (folder/'b.json').write_bytes(payload)
        assert import_media.install(folder)==0
        assert import_media.install(folder)==0
        assert len(list((p/'media').iterdir()))==1
        assert f.call_count==2
print('Resume and deduplication OK')
