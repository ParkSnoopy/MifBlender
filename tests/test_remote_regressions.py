"""Live regressions for cross-machine paths and missing MCP image blocks.

Opt in with MIF_TEST_REMOTE_HOST and run this file with mcp installed:
    PYTHONPATH=src MIF_TEST_REMOTE_HOST=darwin.on.snoo \
        python tests/test_remote_regressions.py -v

These are ordinary success assertions, NOT expectedFailure tests. The affected
APIs should fail these tests until fixed. A temporary scene and task-owned files
are created; the original scene is reactivated and never saved or reset. The
JSONL evidence lives in the printed local scratch directory. No outside service,
SSH seat, package update, or preference write is needed.
"""
import base64
import hashlib
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import uuid

from verify_installation import MCP, verify_png


REPO = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get('MIF_TEST_REMOTE_HOST'),
                     'set MIF_TEST_REMOTE_HOST to opt into the live remote tests')
class RemoteRegressions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.local = Path(tempfile.mkdtemp(prefix='mif-remote-regressions-'))
        print('\nRemote regression evidence: %s' % cls.local, flush=True)
        env = dict(os.environ, PYTHONPATH=str(REPO / 'src'),
                   MIF_BLENDER_HOST=os.environ['MIF_TEST_REMOTE_HOST'],
                   MIF_BLENDER_PORT=os.environ.get('MIF_TEST_REMOTE_PORT', '8792'),
                   MIF_BLENDER_ALLOW_REMOTE='1', MIF_TOOL_PACKS='blender')
        # Exercise the native live listener, not a separately configured HTTP worker.
        env.pop('MIF_RENDER_URL', None)
        cls.client = MCP(env, cls.local)
        cls.addClassCleanup(cls.client.close)
        cls.client.initialize()
        cls.sequence = 0
        status, _ = cls.invoke('bl_status')
        cls.require_setup(status.get('ok'), status)
        cls.require_setup(status.get('nativeTransfer') == 1, status)
        original, _ = cls.invoke('bl_scene_info')
        cls.original_scene = original['sceneName']
        cls.scene = 'RemoteRegression_' + uuid.uuid4().hex[:12]
        cls.remote = Path(status['tempDir']['python']) / cls.scene
        cls.material = cls.scene + '_Material'
        cls.cube = cls.scene + '_Cube'
        cls.camera = cls.scene + '_Camera'
        # Restore even if a later fixture fails. Never reset the user's file.
        cls.addClassCleanup(cls.restore_scene)
        facts, _ = cls.invoke('bl_create_scene', name=cls.scene)
        cls.require_setup(facts.get('ok'), facts)
        facts, _ = cls.invoke('bl_set_current_scene', name=cls.scene)
        cls.require_setup(facts.get('ok'), facts)
        cls.python("from pathlib import Path\n"
                   f"Path({str(cls.remote)!r}).mkdir(parents=True, exist_ok=True)\n"
                   "result = True")
        fixtures = [
            ('bl_create_primitive', dict(kind='cube', name=cls.cube, size=2)),
            ('bl_create_material', dict(name=cls.material, base_color=[.1, .4, .8, 1])),
            ('bl_set_material_slots', dict(object=cls.cube, slots=[cls.material], allow_resize=True)),
            ('bl_create_camera', dict(name=cls.camera, location=[5, -7, 4],
                                      look_at=[0, 0, 0], lens=50, make_active=True)),
            ('bl_create_light', dict(name=cls.scene + '_Light', type='AREA', energy=500,
                                     location=[3, -4, 5], look_at=[0, 0, 0], size=4)),
            ('bl_set_render_settings', dict(engine='EEVEE', resolution_x=128, resolution_y=96,
                                            percentage=100, samples=4, file_format='PNG', color_depth=8,
                                            file_path=str(cls.remote / 'frame.png'))),
        ]
        for tool, args in fixtures:
            facts, _ = cls.invoke(tool, **args)
            cls.require_setup(facts.get('ok'), facts)
        cls.fbx = str(cls.remote / 'cube.fbx')
        exported, _ = cls.invoke('bl_export_mesh', object_name=cls.cube, file=cls.fbx,
                                 profile='roblox', object_types=['MESH'], bake_anim=False,
                                 overwrite=True)
        cls.require_setup(exported.get('ok'), exported)
        # Independently prove this is a real remote export, not a missing fixture.
        payload = cls.python("import base64, hashlib\nfrom pathlib import Path\n"
                             f"data = Path({cls.fbx!r}).read_bytes()\n"
                             "result = {'data': base64.b64encode(data).decode(),\n"
                             "          'sha256': hashlib.sha256(data).hexdigest()}")
        raw = base64.b64decode(payload['data'], validate=True)
        cls.require_setup(hashlib.sha256(raw).hexdigest() == payload['sha256'], 'FBX transfer checksum')
        cls.local_fbx = cls.local / 'control.fbx'
        cls.local_fbx.write_bytes(raw)
        # The exact same FBX must parse locally before testing the remote path.
        sys.path.insert(0, str(REPO / 'src/mifblender_mcp/mcp-server'))
        try:
            fbx_mesh = importlib.import_module('mif_roblox.fbx_mesh')
            parsed = fbx_mesh.load(str(cls.local_fbx))
            cls.size, cls.center = fbx_mesh.scene_rbx_box(parsed)
            cls.require_setup(bool(parsed.meshes) and parsed.rbx_axes(), 'invalid FBX fixture')
        finally:
            sys.path.pop(0)
        cls.require_setup(not Path(cls.fbx).exists(), 'remote FBX is also mounted locally; not a cross-host test')
        cls.noise = str(cls.remote / 'noise.wav')
        cls.python("import random, struct, wave\n"
                   "rng = random.Random(7)\n"
                   f"with wave.open({cls.noise!r}, 'wb') as audio:\n"
                   "    audio.setnchannels(1)\n    audio.setsampwidth(2)\n    audio.setframerate(24000)\n"
                   "    audio.writeframes(b''.join(struct.pack('<h', rng.randint(-1500,1500))\n"
                   "                              for _ in range(24000)))\nresult = True")

    @classmethod
    def require_setup(cls, condition, facts):
        if not condition:
            raise RuntimeError('remote regression fixture failed: %s' % facts)

    @classmethod
    def invoke(cls, tool, **args):
        cls.sequence += 1
        result = cls.client.rpc('tools/call', {'name': tool, 'arguments': args})
        texts = [b['text'] for b in result.get('content', []) if b.get('type') == 'text']
        if not texts:
            raise RuntimeError('%s returned no text result' % tool)
        try:
            facts = json.loads(texts[0])
        except ValueError:
            facts = {'ok': False, 'error': texts[0]}
        if result.get('isError'):
            facts = dict(facts, ok=False)
        images = [base64.b64decode(b['data'], validate=True)
                  for b in result.get('content', []) if b.get('type') == 'image']
        metadata = []
        for index, data in enumerate(images):
            name = '%03d-%s-%d.png' % (cls.sequence, tool, index)
            (cls.local / name).write_bytes(data)
            metadata.append(dict(file=name, bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))
        # Large fixture bytes are not repeated in the trace; the local FBX remains.
        logged = facts
        payload = facts.get('result')
        if isinstance(payload, dict) and 'data' in payload:
            logged = dict(facts, result={k: v for k, v in payload.items() if k != 'data'})
        with (cls.local / 'regressions.jsonl').open('a', encoding='utf-8') as log:
            log.write(json.dumps(dict(tool=tool, arguments=args, facts=logged, images=metadata)) + '\n')
        return facts, images

    @classmethod
    def python(cls, code):
        facts, _ = cls.invoke('bl_run_python', code=code, fresh=True)
        cls.require_setup(facts.get('ok'), facts)
        return facts.get('result')

    @classmethod
    def restore_scene(cls):
        restored, _ = cls.invoke('bl_set_current_scene', name=cls.original_scene)
        cls.require_setup(restored.get('ok'), restored)
        # Remove only the fixtures created in our own scene, not user datablocks.
        cls.python(f"scene = bpy.data.scenes.get({cls.scene!r})\n"
                   "removed = []\nif scene:\n"
                   "    for obj in list(scene.objects):\n"
                   "        if len(obj.users_scene) == 1:\n"
                   "            removed.append(obj.name)\n"
                   "            bpy.data.objects.remove(obj, do_unlink=True)\n"
                   "result = removed")
        removed, _ = cls.invoke('bl_delete_scene', name=cls.scene)
        cls.require_setup(removed.get('ok'), removed)
        current, _ = cls.invoke('bl_scene_info')
        cls.require_setup(current.get('sceneName') == cls.original_scene, current)
        cls.python(f"result = {{'testSceneAbsent': {cls.scene!r} not in bpy.data.scenes}}")

    def assert_success(self, facts):
        self.assertTrue(facts.get('ok'), json.dumps(facts, ensure_ascii=False))

    def assert_picture(self, tool, **args):
        facts, images = self.invoke(tool, **args)
        self.assert_success(facts)
        files = ([row['file'] for row in facts.get('pictures', [])]
                 + [row['file'] for row in facts.get('views', [])]
                 + ([facts['file']] if isinstance(facts.get('file'), str) else [])
                 + facts.get('files', []))
        self.assertTrue(files, 'the renderer did not report any output files')
        # A real remote PNG must exist before blaming image-block delivery.
        outputs = self.python("from pathlib import Path\n"
                              f"result = [Path(p).read_bytes()[:8].hex() for p in {files!r}]")
        self.assertTrue(all(header == '89504e470d0a1a0a' for header in outputs), outputs)
        self.assertGreater(len(images), 0,
                           '%s returned ok:true but no MCP image block: %s' %
                           (tool, facts.get('imageNote') or facts.get('imageError') or facts))
        for data in images:
            self.assertTrue(data.startswith(b'\x89PNG\r\n\x1a\n'), 'not a PNG image block')

    def test_control_remote_export_exists_and_identical_bytes_parse_locally(self):
        remote = self.python("import hashlib\nfrom pathlib import Path\n"
                             f"p = Path({self.fbx!r})\n"
                             "result = {'bytes': p.stat().st_size,\n"
                             "          'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}")
        self.assertGreater(remote['bytes'], 0)
        self.assertEqual(remote['sha256'], hashlib.sha256(self.local_fbx.read_bytes()).hexdigest())

    def test_control_render_still_returns_remote_png_image_block(self):
        facts, images = self.invoke('bl_render_still', file_path=str(self.remote / 'still.png'),
                                    return_image=True, write_still=True, resolution_x=128,
                                    resolution_y=96, samples=4, no_gpu='refuse', allow_cpu_fallback=False)
        self.assert_success(facts)
        self.assertEqual(len(images), 1, facts)
        verify_png(images[0], (128, 96))

    def test_control_render_viewport_returns_remote_png_image_block(self):
        self.assert_picture('bl_render_viewport', file_path=str(self.remote / 'viewport.png'),
                            camera=self.camera, shading='SOLID', resolution_x=128,
                            resolution_y=96, no_gpu='refuse')

    def test_look_returns_remote_images_not_just_paths(self):
        self.assert_picture('bl_look', objects=[self.cube], show=['front'], resolution=128, samples=2)

    def test_capture_views_returns_remote_images_not_just_paths(self):
        self.assert_picture('bl_capture_views', folder=str(self.remote / 'views'),
                            objects=[self.cube], views=['FRONT'], resolution=128)

    def test_material_preview_returns_remote_images_not_just_paths(self):
        self.assert_picture('bl_material_preview_render', material=self.material, shape='CUBE',
                            size=32, samples=1, filepath=str(self.remote / 'material.png'))

    def test_normalize_audio_does_not_send_client_scratch_path_to_worker(self):
        output = str(self.remote / 'normalized.wav')
        facts, _ = self.invoke('bl_normalize_audio', filepath=self.noise, out_path=output,
                               target='ebu_r128', set_scene_volume=False)
        self.assert_success(facts)
        saved = self.python("import wave\n"
                            f"with wave.open({output!r}, 'rb') as audio:\n"
                            "    result = {'frames': audio.getnframes(), 'channels': audio.getnchannels()}")
        self.assertGreater(saved['frames'], 0)

    def test_mirrored_export_reads_remote_export_back(self):
        facts, _ = self.invoke('bl_export_mirrored_side', object=self.cube,
                               file=str(self.remote / 'side.fbx'),
                               mirrored_file=str(self.remote / 'side_mirrored.fbx'),
                               name=self.scene + '_Mirrored', local_space=True)
        exported = self.python("from pathlib import Path\n"
                               f"result = Path({str(self.remote / 'side.fbx')!r}).stat().st_size")
        self.assertGreater(exported, 0, 'the remote export itself did not produce an FBX')
        self.assert_success(facts)
        self.assertEqual(len(facts['files']), 2)
        self.assertTrue(all(row['signedVolume'] > 0 for row in facts['files'].values()))

    def test_kit_preview_reads_remote_fbx(self):
        manifest = {'meshes': {'cube': {'file': self.fbx, 'size': self.size, 'offset': [0, 0, 0]}},
                    'rules': [{'pattern': '^RegressionBlock$', 'mesh': 'cube'}]}
        facts, _ = self.invoke('bl_kit_preview',
                               parts=[{'name': 'RegressionBlock', 'size': self.size,
                                       'cframe': [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1]}],
                               manifest=manifest, output=str(self.remote / 'kit'),
                               resolution=[64, 64], keep_scene=False)
        self.assert_success(facts)
        self.assertGreater(facts['matched'], 0)

    def test_roblox_fit_check_reads_remote_fbx(self):
        facts, _ = self.invoke('bl_roblox_fit_check', manifest={'pieces': [
            {'name': 'RegressionAccessory', 'file': self.fbx, 'attachment': 'HatAttachment',
             'center': self.center}]})
        self.assert_success(facts)
        self.assertTrue(facts['pieces'])

    def test_roblox_kit_check_reads_remote_fbx(self):
        facts, _ = self.invoke('bl_roblox_kit_check', manifest={
            'parts': {'cube': {'slot': 'body', 'file': self.fbx, 'size': self.size,
                               'center': self.center, 'sockets': {}}},
            'assembly': {'body': {'root': True}}, 'budgets': {'body': 100}, 'assemblyCap': 100})
        self.assert_success(facts)


if __name__ == '__main__':
    unittest.main()
