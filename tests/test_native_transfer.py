"""Exercise both native transfer codecs with real sockets and a local disposable store."""
import hashlib
import importlib.util
from pathlib import Path
import socket
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch


SRC = Path(__file__).resolve().parents[1] / 'src/mifblender_mcp'


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


worker = load(SRC/'blender-addon/MifBlender/remote_worker.py')
framing = load(SRC/'blender-addon/MifBlender/framing.py')
client = load(SRC/'mcp-server/mif_remote_render.py')


class NativeTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(worker, 'STORAGE', str(root/'store')))
        self.store = root/'store'
        self.store.mkdir()
        self.local = root/'local.blend'
        self.local.write_bytes(b'BLENDER' + b'\0' * 1100000)
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=1))

    def pair(self, fn, peer=None):
        a, b = socket.socketpair()
        def run():
            with b:
                b.settimeout(3)
                msg = framing.receive_framed_json(b)
                self.assertEqual(msg['endpoint'], 'worker_transfer_v1')
                if peer:
                    peer(b)
                else:
                    worker.serve_native(b, framing, msg['params'])
        task = self.pool.submit(run)
        try:
            with a:
                a.settimeout(3)
                return fn(a)
        finally:
            task.result(timeout=5)

    def connect(self, token, params, pairs):
        return self.pair(lambda s: client.exchange(s, framing.recv_exact, token, params, pairs))

    def test_chunked_transfer_and_collision(self):
        def request(action, **kwargs):
            return client.blend_tool(action, name='bundle.blend', worker_url=self.connect, **kwargs)
        self.assertTrue(request('save', file=str(self.local))['ok'])
        self.assertFalse(request('save', file=str(self.local))['ok'])
        dest = self.local.with_name('copy.blend')
        self.assertEqual(request('download', output=str(dest))['transport'], 'tcp')
        self.assertEqual(self.local.read_bytes(), dest.read_bytes())
        self.assertFalse(request('download', output=str(dest))['ok'])
        self.assertTrue(request('delete')['removed'])
        self.assertEqual(request('list')['blends'], [])

    def test_picture_results_carry_worker_bytes_only_when_requested(self):
        images = [self.local.with_suffix(f'.{i}.png') for i in range(5)]
        for path in images:
            path.write_bytes(b'\x89PNG\r\n\x1a\n' + path.name.encode())
        for endpoint, fields in [('preview_garment', {'views': [{'file': str(p)} for p in images]}),
                                 ('capture_views', {'views': [{'file': str(p)} for p in images]}),
                                 ('look', {'pictures': [{'file': str(p), 'width': 32} for p in images]}),
                                 ('render_viewport', {'files': list(map(str, images))})]:
            result: dict = dict(ok=True, **fields)
            worker.prepare_reply(endpoint, {}, result)
            self.assertNotIn('workerImages', result)
            worker.prepare_reply(endpoint, {'returnPictures': True}, result)
            self.assertEqual(result.get('imageTransport'), 'tcp')
            self.assertEqual(list(result['workerImages']), list(map(str, images[:4])))
            self.assertEqual(client.base64.b64decode(result['workerImages'][str(images[0])]), images[0].read_bytes())

    def test_look_never_attaches_a_caller_supplied_file(self):
        path = str(self.local)
        reply = {'ok': True, 'pictures': [{'show': path, 'file': path}]}
        with patch('builtins.open', side_effect=AssertionError('input opened')):
            worker.prepare_reply('look', {'returnPictures': True}, reply)
        self.assertEqual(reply.get('workerImages'), {})

    def test_only_unchanged_worker_outputs_can_be_read_back(self):
        path = self.local.with_suffix('.fbx')
        path.write_bytes(b'Kaydara FBX Binary  \x00\x1a\x00test')
        params = dict(action='artifact', path=str(path))
        self.assertFalse(self.connect(None, params, ())[0]['ok'])
        worker.prepare_reply('export_mesh', {}, dict(ok=True, fileExists=True, file=str(path)))
        self.assertEqual(self.connect(None, params, ())[1], path.read_bytes())
        path.write_bytes(b'changed')
        self.assertFalse(self.connect(None, params, ())[0]['ok'])
        path.unlink()
        path.symlink_to(self.local)
        worker.prepare_reply('export_mesh', {}, dict(ok=True, fileExists=True, file=str(path)))
        self.assertFalse(self.connect(None, params, ())[0]['ok'])

    def test_audio_release_is_scoped_to_generated_scratch(self):
        self.enterContext(patch.object(worker, 'WORK_ROOT', str(self.store)))
        name = 'normalize_' + '1'*32 + '.wav'
        scratch, final = self.store/name, self.store/'final.wav'
        for path in (scratch, final):
            path.write_bytes(b'fixture')
            self.assertFalse(self.connect(None, dict(action='release_audio', name=path.name), ())[0]['ok'])
            worker.prepare_reply('extract_audio', {}, dict(ok=True, wroteFile=str(path)))
        for bad in (final.name, '../'+name, str(scratch)):
            self.assertFalse(self.connect(None, dict(action='release_audio', name=bad), ())[0]['ok'])
        self.assertTrue(self.connect(None, dict(action='release_audio', name=name), ())[0]['ok'])
        self.assertFalse(scratch.exists())
        self.assertTrue(final.exists())

    def test_corrupt_and_incomplete_upload_preserve_previous(self):
        bundle = self.store/'kept.blend'
        bundle.mkdir()
        (bundle/'scene.blend').write_bytes(b'original')
        for payload in (b'bad', b'b'):
            def send(s):
                params = dict(action='overwrite', name='kept.blend', files=[dict(
                    path='scene.blend', bytes=3, sha256=hashlib.sha256(b'new').hexdigest())])
                framing.send_json_message(s, dict(endpoint='worker_transfer_v1', params=params))
                self.assertTrue(framing.receive_framed_json(s)['ready'])
                s.sendall(payload)
                s.shutdown(socket.SHUT_WR)
                return framing.receive_framed_json(s)
            self.assertFalse(self.pair(send)['ok'])
            self.assertEqual((bundle/'scene.blend').read_bytes(), b'original')

    def test_reject_before_upload(self):
        for key, value in [('path', '../file'), ('bytes', -1), ('bytes', worker.TRANSFER_LIMIT+1), ('sha256', None)]:
            item: dict[str, object] = dict(path='scene.blend', bytes=1, sha256='0'*64)
            item[key] = value
            params = dict(action='save', name='sample.blend', files=[item])
            response, _ = self.connect(None, params, ())
            self.assertFalse(response['ok'])
            self.assertNotIn('ready', response)
            self.assertFalse(list(self.store.iterdir()))

    def test_bad_download_digest_never_publishes(self):
        def peer(s):
            framing.send_json_message(s, dict(ok=True, transport='tcp', bytes=3, sha256='0'*64))
            s.sendall(b'bad')
        def connect(token, params, pairs):
            return self.pair(lambda s: client.exchange(s, framing.recv_exact, token, params, pairs), peer)
        dest = self.local.with_name('corrupt.blend')
        result = client.blend_tool('download', name=dest.name, output=str(dest), worker_url=connect)
        self.assertIn('SHA-256', result['error'])
        self.assertFalse(dest.exists())


if __name__ == '__main__':
    unittest.main()
