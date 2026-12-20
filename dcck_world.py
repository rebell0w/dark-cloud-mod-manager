"""Dark Cloud Creation Kit - World Editor (local web app with a 3D render window).

  pyw dcck_world.py          starts the editor and opens its window
  py  dcck_world.py --no-open  starts the server only (prints the address)
  pyw dcck_world.py --avatar   opens the Avatar Creator instead of the floor editor

Everything is served from 127.0.0.1 only. Floors are saved into a project (a mod in the mods folder)
as datapack documents gameplay/dungeons/d<dungeon>/floor_<floor>.json; the "Dungeon Floors" code mod
makes the game load them. Edits made to those files from outside (dcck.py, another editor) show up live.
"""
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import avatar_game  # noqa: E402
import avatarlib  # noqa: E402
import dcck_core  # noqa: E402
import floorlib as F  # noqa: E402
import scenelib as S  # noqa: E402

WEB = os.path.join(HERE, 'web')
DUNGEONS = ['Divine Beast Cave', 'Wise Owl Forest', 'Shipwreck', 'Sun and Moon Temple', 'Moon Sea',
            'Gallery of Time', 'Demon Shaft']
LOG = []
LOG_BASE = [0]           # number of lines dropped from the front


def log(s):
    LOG.append(s)
    if len(LOG) > 400:
        LOG_BASE[0] += len(LOG) - 400
        del LOG[:-400]


KIT = dcck_core.Kit(HERE, log=log)
LAST_PING = [time.time()]


def data_root():
    return KIT.mgr.base_data


def save_root():
    return os.path.join(KIT.mgr.run_dir, 'save')


def styles(dungeon):
    d = os.path.join(data_root(), 'dun')
    pre = f'd{dungeon + 1:02d}main_'
    out = sorted(f[len(pre):-4] for f in os.listdir(d) if f.startswith(pre) and f.endswith('.cfg')) if os.path.isdir(d) else []
    return out or ['a']


def partset(dungeon, style):
    name = f'd{dungeon + 1:02d}main_{style}'
    cfg_path = os.path.join(data_root(), 'dun', name + '.cfg')
    with open(cfg_path, 'rb') as f:
        cfg = F.parse_cfg(f.read().decode('cp932', 'replace'))
    assets = f'dun/mpd_pack/{name}.mpd.assets/'
    for frames in cfg['parts']:
        for fr in frames:
            stem = os.path.splitext(fr['model'])[0]
            rel = assets + stem + '.gltf'
            fr['url'] = '/data/' + rel if os.path.isfile(os.path.join(data_root(), *rel.split('/'))) else None
    cfg['name'] = name
    return cfg


def floor_file(project, dungeon, floor):
    return os.path.join(KIT.project_dir(project), 'datapack', *F.doc_path(dungeon, floor).split('/'))


def floor_mtime(project, dungeon, floor):
    try:
        return os.stat(floor_file(project, dungeon, floor)).st_mtime_ns
    except (OSError, dcck_core.KitError):
        return 0


def analyse(floor):
    return {'floor': floor, 'parts': F.filter_parts(floor['cells']), 'problems': F.problems(floor)}


def captures():
    d = os.path.join(save_root(), 'dcck', 'floors')
    out = []
    if os.path.isdir(d):
        for f in sorted(os.listdir(d), key=lambda f: -os.stat(os.path.join(d, f)).st_mtime):
            if f.endswith('.json'):
                m = re.match(r'd(\d+)_floor_(\d+)\.json', f)
                label = f'{DUNGEONS[int(m.group(1))]} - floor {m.group(2)}' if m and int(m.group(1)) < 7 else 'Last floor played'
                out.append({'file': f, 'label': label})
    return out


def api(path, q, body):
    if path == '/api/ping':
        LAST_PING[0] = time.time()
        return {'ok': True}
    if path == '/api/log':
        since = int(q.get('since', 0))
        start = max(0, since - LOG_BASE[0])
        return {'lines': LOG[start:], 'next': LOG_BASE[0] + len(LOG)}
    if path == '/api/state':
        KIT.mgr.reload_state()
        return {'projects': [p.id for p in KIT.projects()], 'dungeons': DUNGEONS,
                'captures': captures(), 'log': LOG[-30:], 'data_ok': os.path.isdir(data_root()),
                'part_names': F.PART_NAMES}
    if path == '/api/styles':
        return {'styles': styles(int(q['dungeon']))}
    if path == '/api/partset':
        return partset(int(q['dungeon']), q.get('style', 'a'))
    if path == '/api/floor':
        project, d, f = q.get('project'), int(q['dungeon']), int(q['floor'])
        p = floor_file(project, d, f) if project else None
        if p and os.path.isfile(p):
            with open(p, encoding='utf-8') as fh:
                fl = json.load(fh)
            r = analyse(fl)
            r['saved'] = True
        else:
            r = analyse(F.new_floor(d, f))
            r['saved'] = False
        r['mtime'] = floor_mtime(project, d, f) if project else 0
        return r
    if path == '/api/mtime':
        return {'mtime': floor_mtime(q.get('project'), int(q['dungeon']), int(q['floor'])) if q.get('project') else 0}
    if path == '/api/capture':
        name = os.path.basename(q['file'])
        with open(os.path.join(save_root(), 'dcck', 'floors', name), encoding='utf-8') as fh:
            cap = json.load(fh)
        r = analyse(F.from_capture(cap))
        r['capture_parts'] = cap.get('parts')
        return r
    if path == '/api/paint':
        fl = body['floor']
        msgs = [F.paint(fl, body['tool'], c, r) for c, r in body['cells']]
        r = analyse(fl)
        r['msg'] = msgs[-1] if msgs else ''
        return r
    if path == '/api/room':
        fl = body['floor']
        try:
            F.add_room(fl, body['x'], body['y'], body['w'], body['h'])
            msg = 'room added'
        except ValueError as e:
            msg = str(e)
        r = analyse(fl)
        r['msg'] = msg
        return r
    if path == '/api/analyse':
        return analyse(body['floor'])
    if path == '/api/save':
        project = body['project']
        fl = body['floor']
        p = floor_file(project, fl['dungeon'], fl['floor'])
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p + '.tmp', 'w', encoding='utf-8') as fh:
            json.dump(F.to_document(fl), fh)
        os.replace(p + '.tmp', p)
        log(f'Saved {DUNGEONS[fl["dungeon"]]} floor {fl["floor"]} to {project}')
        return {'ok': True, 'mtime': floor_mtime(project, fl['dungeon'], fl['floor']), 'problems': F.problems(fl)}
    if path == '/api/delete':
        p = floor_file(body['project'], int(body['dungeon']), int(body['floor']))
        if os.path.isfile(p):
            os.remove(p)
        return {'ok': True}
    if path == '/api/newproject':
        return {'project': KIT.new_project(body['name'], body.get('description') or 'Custom dungeon floors made in the World Editor.')}
    if path == '/api/test':
        project = body['project']
        threading.Thread(target=lambda: _test(project, int(body['dungeon'])), daemon=True).start()
        return {'ok': True}
    # Towns & Interiors (scenelib): areas are scene files; edits go to mods/<project>/data/<rel>
    if path == '/api/areas':
        return {'areas': S.areas(data_root())}
    if path == '/api/scene':
        project = q.get('project')
        return S.load(data_root(), q['rel'], scene_file(project, q['rel']) if project else None)
    if path == '/api/scene_save':
        project, rel = body['project'], body['rel']
        if body.get('all_times'):
            done = S.save_all_times(data_root(), rel, lambda r: scene_file(project, r), body['changes'])
        else:
            done = {rel: S.save(data_root(), rel, scene_file(project, rel), body['changes'])}
        for r, n in done.items():
            log(f'Saved {r} to {project} ({n} objects differ from the game)' if n else
                f'{r}: as the game has it - nothing of it kept in {project}')
        return {'ok': True, 'changed': done}
    if path == '/api/scene_test':
        project = body['project']
        jump = body.get('jump', 'e01')
        if not re.fullmatch(r'e0[134]|room:gedit/[es]\d\d/in/[a-z0-9_/]+', jump):
            raise dcck_core.KitError('unknown start place ' + jump)
        threading.Thread(target=lambda: _test_scene(project, jump), daemon=True).start()
        return {'ok': True}
    # Avatar Creator (avatarlib)
    if path == '/api/avatar/cast':
        return {'people': avatarlib.cast(data_root(), KIT.mgr.settings['mods'], log)}
    if path == '/api/avatar/saved':
        return {'saved': avatarlib.saved(), 'game': avatar_game.listed(KIT.mgr.settings['mods'])}
    if path == '/api/avatar/open':
        return {'avatar': avatarlib.open_avatar(q['name'])}
    if path == '/api/avatar/save':
        name, file = avatarlib.save(body['name'], body['avatar'], body['glb'])
        return {'name': name, 'file': file}
    if path == '/api/avatar/game':
        args = avatarlib.game_command(data_root(), KIT.mgr.settings['mods'], body['name'], body['what'], body.get('target'))
        threading.Thread(target=_avatar_to_game, args=(args, body['name'], body['what']), daemon=True).start()
        return {'ok': True}
    raise dcck_core.KitError('unknown request ' + path)


def scene_file(project, rel):
    if '..' in rel.split('/') or not rel.startswith('gedit/') or not rel.endswith('.scn'):
        raise dcck_core.KitError('not a scene file: ' + rel)
    return os.path.join(KIT.project_dir(project), 'data', *rel.split('/'))


def _test_scene(project, jump):
    if not TESTING.acquire(blocking=False):
        log('Already starting the game - wait a moment.')
        return
    try:
        log(f'Starting the game with {project} installed (content only, no rebuild)...')
        KIT.test_in_game(project, jump=jump)
    except Exception as e:
        log(f'Test failed: {e}')
    finally:
        TESTING.release()


def _run_logged(args, cwd):
    p = subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         creationflags=0x08000000 if os.name == 'nt' else 0)
    for raw in p.stdout:
        line = raw.decode('utf-8', 'replace').rstrip()
        if line:
            log(line[-300:])
    return p.wait()


TESTING = threading.Lock()


def _avatar_to_game(args, name, what):
    TESTING.acquire()  # (one at a time: the next waits its turn)
    try:
        log(f'{name}: working on it...')
        if _run_logged(args, HERE) != 0:
            log('That did not work - see the lines above.')
            return
        mod = 'Model Swap' if what == 'swap' else 'Avatars'
        if what != 'remove' and mod not in KIT.mgr.state.get('enabled', []):
            log(f'Now turn on "{mod}" in the Mod Manager and press Play.')
    except Exception as e:
        log(f'That did not work: {e}')
    finally:
        TESTING.release()


def _test(project, dungeon):
    if not TESTING.acquire(blocking=False):
        log('Already starting the game - wait a moment.')
        return
    try:
        mods = [m.id for m in KIT.mgr.mods()]
        if 'Dungeon Floors (Creation Kit)' not in mods:
            log('The "Dungeon Floors (Creation Kit)" mod is missing from the mods folder - custom floors need it.')
        else:
            KIT.mgr.set_enabled('Dungeon Floors (Creation Kit)', True)
        KIT.mgr.set_enabled(project, True)
        with KIT.mgr.source_lock('Creation Kit floor test'):
            if KIT.mgr.apply_code() or not os.path.isfile(KIT.mgr.exe):
                log('Rebuilding the game with the floor loader (the first time takes a few minutes)...')
                KIT.mgr.build(_run_logged)
        log('Starting the game: pick the floor you made at the floor select.')
        KIT.test_in_game(project, jump=f'dungeon:{dungeon}')
    except Exception as e:
        log(f'Test failed: {e}')
    finally:
        TESTING.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype='application/json'):
        data = body if isinstance(body, bytes) else json.dumps(body).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store' if ctype in ('application/json', 'text/html') else 'max-age=3600')
        self.end_headers()
        self.wfile.write(data)

    def _file(self, root, rel):
        rel = urllib.parse.unquote(rel)
        full = os.path.normpath(os.path.join(root, *[p for p in rel.split('/') if p not in ('', '.', '..')]))
        if not full.startswith(os.path.normpath(root)) or not os.path.isfile(full):
            return self._send(404, {'error': 'not found'})
        ctype = mimetypes.guess_type(full)[0] or 'application/octet-stream'
        if full.endswith('.js'):
            ctype = 'text/javascript'
        elif full.endswith('.gltf'):
            ctype = 'model/gltf+json'
        with open(full, 'rb') as f:
            self._send(200, f.read(), ctype)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        try:
            if u.path in ('/', '/index.html'):
                return self._file(WEB, 'editor.html')
            if u.path == '/towns':
                return self._file(WEB, 'towns.html')
            if u.path == '/avatar':
                return self._file(WEB, 'avatar.html')
            if u.path.startswith('/static/'):
                return self._file(os.path.join(WEB, 'static'), u.path[len('/static/'):])
            if u.path.startswith('/data/'):
                return self._file(data_root(), u.path[len('/data/'):])
            if u.path.startswith('/hd/'):  # the HD Textures mod's picture in place of the game's
                return self._file(os.path.join(KIT.mgr.settings['mods'], 'HD Textures', 'data'), u.path[len('/hd/'):])
            if u.path.startswith('/api/'):
                return self._send(200, api(u.path, q, None))
            self._send(404, {'error': 'not found'})
        except dcck_core.KitError as e:
            self._send(400, {'error': str(e)})
        except Exception as e:
            self._send(500, {'error': f'{type(e).__name__}: {e}'})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        try:
            n = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(n) or b'{}')
            self._send(200, api(u.path, {}, body))
        except dcck_core.KitError as e:
            self._send(400, {'error': str(e)})
        except Exception as e:
            self._send(500, {'error': f'{type(e).__name__}: {e}'})


def open_window(url):
    if os.name == 'nt':
        for edge in (r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
                     r'C:\Program Files\Microsoft\Edge\Application\msedge.exe'):
            if os.path.isfile(edge):
                subprocess.Popen([edge, f'--app={url}', '--window-size=1500,900'])
                return
    import webbrowser
    webbrowser.open(url)


class Server(ThreadingHTTPServer):
    # On Windows "reuse" lets a second editor share the first one's port, and requests then go to either at random.
    allow_reuse_address = False


def main():
    port = 8765
    srv = None
    while srv is None and port < 8800:
        try:
            srv = Server(('127.0.0.1', port), Handler)
        except OSError:
            port += 1
    url = f'http://127.0.0.1:{port}/' + ('avatar' if '--avatar' in sys.argv else '')
    print('World Editor at', url, flush=True)
    if '--no-open' not in sys.argv:
        open_window(url)
        # closes itself a while after the window goes away
        def watchdog():
            while True:
                time.sleep(15)
                if time.time() - LAST_PING[0] > 90:
                    os._exit(0)
        threading.Thread(target=watchdog, daemon=True).start()
    srv.serve_forever()


if __name__ == '__main__':
    main()
