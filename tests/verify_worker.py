"""Exercise a disposable GUI Blender over its real tunnel address, never attach to a user's session."""
import argparse
import base64
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import secrets
import signal
import shutil
import socket
import subprocess
import sys
import time
import zipfile

from jsonschema import Draft202012Validator
from PIL import Image

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'src'))
from verify_installation import MCP, case_environment, require, setup

GROUPS = ('offload', 'core', 'mesh', 'materials', 'animation', 'rig', 'physics', 'render', 'io_checks')
BOOT = '''
import os, pathlib, bpy, addon_utils
assert bpy.app.version[0] == 5, bpy.app.version_string
for key in ('CONFIG','SCRIPTS'):
    assert pathlib.Path(bpy.utils.user_resource(key)).samefile(os.environ['BLENDER_USER_'+key])
assert pathlib.Path.home().samefile(os.environ['HOME'])
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.filepaths.use_auto_save_temporary_files = False
module = addon_utils.enable('MifBlender', default_set=True, persistent=True)
assert pathlib.Path(module.__file__).is_relative_to(os.environ['BLENDER_USER_SCRIPTS'])
module.prefs().allow_run_python = True
# Count only actual worker dispatch, not local validation errors or MCP listings.
server = module.mif_server
execute = server._execute
def tracked(request):
    print('MIF_OP', request.get('endpoint'), flush=True)
    return execute(request)
server._execute = tracked
# The tokenless fixture must never accept a different tunnel peer.
admit = server.MifBlenderServer._admit
def local_peer(self, client, addr):
    if addr[0] != os.environ['MIF_BLENDER_HOST']:
        client.close()
        return False
    return admit(self, client, addr)
server.MifBlenderServer._admit = local_peer
module.start_server(host=os.environ['MIF_BLENDER_HOST'], port=int(os.environ['MIF_BLENDER_PORT']),
                    token=os.environ.get('MIF_BLENDER_TOKEN'), verbose=False)
print('MIF TEST READY',flush=True)
'''


def inventory(mcp):
    schema = {}
    params = {}
    while True:
        result = mcp.rpc('tools/list', params)
        for item in result['tools']:
            require(item['name'] not in schema, 'duplicate tool')
            schema[item['name']] = item['inputSchema']
        if not result.get('nextCursor'):
            return schema
        params = {'cursor': result['nextCursor']}


class Probe:
    def __init__(self, mcp, dest, schemas):
        self.mcp, self.dest, self.schemas = mcp, dest, schemas
        self.images = []

    def __call__(self, tool_name, **kwargs):
        start = time.monotonic()
        log = self.dest.parent / 'blender.log'
        offset = log.stat().st_size
        row = {'tool': tool_name, 'ok': False}
        schema = self.schemas[tool_name]
        invalid = [str(e.json_path) for e in Draft202012Validator(schema).iter_errors(kwargs)]
        if invalid:
            row['schema_mismatch'] = invalid
        self.images = []
        facts = {}
        try:
            result = self.mcp.rpc('tools/call', {'name': tool_name, 'arguments': kwargs})
            texts = [b['text'] for b in result['content'] if b['type'] == 'text']
            require(texts, 'no response text')
            try:
                facts = json.loads(texts[0])
            except ValueError:
                require(not result.get('isError'), texts[0][:400])
                facts = {'text': texts[0]}
            if not isinstance(facts, dict):
                facts = {'result': facts}
            require(not result.get('isError') and facts.get('ok') is not False and not facts.get('error'),
                    str(facts.get('error') or facts)[:450])
            for block in result['content']:
                if block['type'] == 'image':
                    data = base64.b64decode(block['data'], validate=True)
                    with Image.open(io.BytesIO(data)) as image:
                        image.load()
                    self.images.append(data)
            if tool_name in ('bl_render_viewport', 'bl_preview_garment'):
                require(facts.get('imageTransport') == 'tcp' and 'workerImages' not in facts,
                        'worker preview missing or returned as text')
                require(len(self.images) == len(kwargs.get('views', [None])), 'missing preview image block')
            row.update(ok=True, endpoint=facts.get('endpoint'), images=len(self.images))
            for k in ('transport', 'imageTransport', 'imageNote', 'imageError', 'route', 'previewOnly', 'code'):
                if k in facts:
                    row[k] = str(facts[k])[:240]
        except (RuntimeError, ValueError, KeyError, OSError) as exc:
            row['error'] = str(exc)[:450]
            facts = {}
            if self.mcp.proc.poll() is not None or 'response timed out' in str(exc):
                raise
        finally:
            with log.open('rb') as events:
                events.seek(offset)
                row['worker_ops'] = [line[7:].decode(errors='replace').strip() for line in events if line.startswith(b'MIF_OP ')]
            row['ms'] = round(1000 * (time.monotonic() - start))
            with self.dest.open('a') as out:
                print(json.dumps(row), file=out)
        return facts


def offload(call, root, local, args):
    # The client uses downloaded copies, not the worker's absolute paths.
    status = call('bl_status')
    require(status.get('nativeTransfer') == 1, 'no native TCP transfer support in ping')
    c = call('bl_create_primitive', kind='cube', name='TCPProof', size=1, location=[2, 0, 0])
    require(c.get('name') == 'TCPProof', 'create failed')
    require(call('bl_object_info', object_name='TCPProof')['object']['verts'] == 8, 'mesh readback')
    call('bl_set_render_settings', engine='EEVEE', resolution_x=128, resolution_y=96, percentage=100,
         samples=4, file_format='PNG', color_depth=8)
    native = root / 'proof.png'
    rendered = call('bl_render_still', file_path=str(native), return_image=True, write_still=True,
                    no_gpu='refuse', allow_cpu_fallback=False)
    require(rendered.get('device', {}).get('rendersOn') == 'GPU' and call.images, 'no GPU still')
    require(Image.open(io.BytesIO(call.images[0])).size == (128, 96), 'missing still')
    view = call('bl_render_viewport', file_path=str(root / 'view.png'), shading='SOLID',
                resolution_x=128, resolution_y=96, no_gpu='refuse')
    require(view.get('route') == 'viewport' and call.images and view.get('imageTransport') == 'tcp', 'no TCP viewport')
    require(call.images[0] == (root/'view.png').read_bytes(), 'viewport bytes differ')
    saved = root.parent / 'home/.mifbridge/remote_blends/native.blend/scene.blend'
    require(call('bl_save_file', filepath=str(saved), copy=True).get('ok'), 'managed save')
    def transfer(action, **kw):
        result = call('bl_remote_blend', action=action, **kw)
        require(result.get('transport') == 'tcp', 'not transferred via TCP: ' + action)
        return result
    def listing():
        return [b['blend'] for b in transfer('list')['blends']]
    require('native.blend' in listing(), 'new scene missing')
    downloaded = local / 'download.blend'
    transfer('download', name='native.blend', output=str(downloaded))
    require(downloaded.read_bytes() == saved.read_bytes(), 'download mismatch')
    dependency = local / 'texture.png'
    shutil.copyfile(native, dependency)
    for action in ('save', 'overwrite'):
        reply = transfer(action, name='upload.blend', file=str(downloaded), files=[str(dependency)])
        require(reply['files'] == ['texture.png'] and reply['overwritten'] == (action == 'overwrite'), 'bundle upload')
        require((saved.parent.parent / 'upload.blend/texture.png').read_bytes() == dependency.read_bytes(), 'dependency')
    render = call('bl_remote_render', blend='upload.blend', frame=1, scene='Scene')
    require(render.get('transport') == 'tcp' and len(call.images) == 1, 'missing remote PNG')
    require(hashlib.sha256(call.images[0]).hexdigest() == render['sha256'], 'PNG digest')
    with Image.open(io.BytesIO(call.images[0])) as im:
        require(im.size == (128, 96) and len(set(im.convert('RGB').get_flattened_data())) > 8, 'blank PNG')
    require(transfer('delete', name='upload.blend')['removed'] and 'upload.blend' not in listing(), 'delete readback')
    if not args.auth:
        # An explicitly configured HTTP URL must work over the same tunnel port.
        url = f'http://{args.host}:{args.port}'
        def http(action, **kw):
            result = call('bl_remote_blend', action=action, worker_url=url, name='http.blend', **kw)
            require(result.get('ok') and result.get('transport') != 'tcp', 'HTTP ' + action)
            return result
        http('save', file=str(downloaded))
        require('http.blend' in listing(), 'HTTP and native stores differ')
        http('overwrite', file=str(downloaded), files=[str(dependency)])
        http('download', output=str(local/'http.blend'))
        require((local/'http.blend').read_bytes() == saved.read_bytes(), 'HTTP download mismatch')
        picture = call('bl_remote_render', blend='http.blend', frame=1, scene='Scene', worker_url=url)
        require(picture.get('ok') and len(call.images) == 1 and
                Image.open(io.BytesIO(call.images[0])).size == (128, 96), 'HTTP render missing')
        require(http('delete')['removed'] and 'http.blend' not in listing(), 'HTTP delete readback')
    call('bl_long_job', action='list')
    call('bl_fidelity_pass', out=str(root/'proofs.png'), resolution=128, samples=2,
         views=[dict(name='main', reference=str(native), camera='Camera')],
         subject_key={'background': 'auto', 'tolerance': 0.025})
    call('bl_save_file', filepath=str(root/'local.blend'), copy=False)
    call('bl_render_seats')
    call('bl_render_offload', route='local', output_dir=str(root/'offloaded'), frame_start=1, frame_end=1)


def close_review(parent, work):
    # The review tool intentionally leaves a GUI running even on some errors.
    children = subprocess.run(['ps', '-axo', 'pid=,ppid=,command='], capture_output=True, text=True, check=True)
    for line in children.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) != 3 or parts[1] != str(parent):
            continue
        if f'--disable-autoexec {work}/base.blend --python {work}/mif_review_' in parts[2]:
            try:
                os.kill(int(parts[0]), signal.SIGTERM)
            except ProcessLookupError:
                pass


def scenario(args, group, dest):
    root = dest / group
    root.mkdir()
    env = case_environment(root)
    local = root / 'client'
    local.mkdir()
    work = root / 'tmp'
    archive = setup.build_addon_zip(root/'MifBlender.zip')
    with zipfile.ZipFile(archive) as z:
        z.extractall(root/'scripts/addons')
    env.update(MIF_BLENDER_HOST=args.host, MIF_BLENDER_PORT=str(args.port),
               MIF_BLENDER_ALLOW_REMOTE='1', MIF_CHANGE_CAP='0', MIF_TOOL_PACKS='blender', NO_PROXY='*')
    if args.auth:
        env['MIF_BLENDER_TOKEN'] = secrets.token_hex(32)
    client = dict(env, HOME=str(local), USERPROFILE=str(local), TMPDIR=str(local), PYTHONPATH=str(REPO/'src'))
    with (root/'blender.log').open('wb') as log:
        proc = subprocess.Popen([args.blender, '--factory-startup', '--disable-autoexec', '--python-exit-code', '5',
                                 '--python-expr', BOOT], env=env, cwd=root, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(240):
                require(proc.poll() is None, 'disposable Blender exited; check blender.log')
                if b'MIF TEST READY' in (root/'blender.log').read_bytes():
                    break
                time.sleep(.25)
            else:
                raise RuntimeError('Blender failed to start')
            with MCP(client, local) as mcp:
                mcp.initialize()
                tools = inventory(mcp)
                (root/'tools.json').write_text(json.dumps(sorted(tools)))
                call = Probe(mcp, root/'calls.jsonl', tools)
                status = call('bl_status', echo=group)
                require(status.get('pid') == proc.pid and status.get('echo') == group and
                        status['sourceHashAtImport'] == setup.addon_source_hash() and status['install']['ok']
                        and status['tokenSource'] == ('argument' if args.auth else 'none') and not status['background'], 'wrong worker or source')
                print(group, 'ready', proc.pid, len(tools), status['sourceHashAtImport'], flush=True)
                Image.new('RGB', (128,96), (30,120,210)).save(work/'sample.png')
                require(call('bl_save_file', filepath=str(work/'base.blend'), copy=True).get('ok'), 'save base')
                if group == 'offload':
                    offload(call, work, local, args)
                else:
                    importlib.import_module('worker_cases.'+group).run(call, work)
                require(call('bl_status').get('pid') == proc.pid, 'worker did not survive')
        finally:
            if group == 'core' and proc.poll() is None and os.name == 'posix':
                close_review(proc.pid, work)
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
            proc.wait()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', required=True)
    ap.add_argument('--auth', action='store_true', help='exercise an ephemeral token instead of the default NONE')
    ap.add_argument('--port', type=int, default=18792)
    ap.add_argument('--blender', default=shutil.which('blender'))
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('groups', nargs='*')
    args = ap.parse_args()
    import ipaddress
    require(not ipaddress.IPv4Address(args.host).is_unspecified, 'bind to one assigned IPv4 address')
    dest = args.out.resolve()
    require(dest.is_relative_to(REPO) and not os.environ.get('MIF_TEST_CONFIG_ROOT'), 'use a new directory inside repo')
    require(all(g in GROUPS for g in args.groups), 'invalid group')
    dest.mkdir(parents=True)
    errors, rows, expected = {}, [], set()
    for group in args.groups or GROUPS:
        try:
            with socket.socket() as check:
                check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                check.bind((args.host, args.port))
            scenario(args, group, dest)
        except Exception as exc:
            errors[group] = str(exc)
            print(group, 'ERROR', exc, flush=True)
        tools = dest/group/'tools.json'
        if tools.exists():
            expected.update(json.loads(tools.read_text()))
        trace = dest/group/'calls.jsonl'
        if trace.exists():
            rows.extend(json.loads(s) for s in trace.read_text().splitlines())
        called = {t['tool'] for t in rows}
        passed = {t['tool'] for t in rows if t['ok'] and not t.get('schema_mismatch')}
        bad_schema = sorted({t['tool'] for t in rows if t.get('schema_mismatch')})
        dispatched = {t['tool'] for t in rows if t['worker_ops'] or t.get('transport') == 'tcp'
                      or t.get('endpoint') == 'request_status'}
        summary = dict(host=args.host, port=args.port, auth='explicit' if args.auth else 'none', total=len(expected), attempts=len(rows), called=len(called),
                       passed=len(passed), failed=sorted(called-passed), missing=sorted(expected-called), errors=errors,
                       schema_mismatches=bad_schema, worker_dispatch=len(dispatched),
                       client_only=sorted(called-dispatched), failed_calls=sum(not t['ok'] for t in rows))
        (dest/'summary.json').write_text(json.dumps(summary,indent=2))
        print(group, 'cumulative called',len(called),'passed',len(passed),flush=True)
    return int(bool(errors or bad_schema or summary['failed_calls'] or (not args.groups and expected-called)))


if __name__ == '__main__':
    sys.exit(main())
