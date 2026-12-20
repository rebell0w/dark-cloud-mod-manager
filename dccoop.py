"""Modded co-op: Dark Cloud Co-op (github.com/Jepjr/Dark-Cloud-Co-op, two to six players in lockstep) built with the
enabled mods that are made for it.

Co-op copies run the same game frame by frame and only link with a byte-for-byte identical build, so a code mod goes
in only when it says how:
  coop/              its co-op version: coop/*.patch, made against the co-op source, instead of patches/, and
                     coop/source/ instead of source/ when there is one
  "coop": true       in mod.json: its own patches and source are lockstep-safe and fit the co-op source as they are
  "coop": [names]    with coop/: these of its own patches/ go in as they are, before coop/*.patch
  coop/snapshot-allow.txt  lines for the co-op's state list (snapregions.py): "!ps2:NAME" takes a static of the game's
                     files out of what the players' games compare (scratch lists, caches, log switches)
Every other code mod is left out (and listed). A mod that reads its own pad, keyboard, clock or files, or changes the
game on one copy only, would part the copies. Content mods (data/) need nothing: the co-op launcher plays the Mod
Manager's data_modded. patches/with/OTHER (coop/with/OTHER for a coop/ mod) go on when both mods are in.

  py dccoop.py                 build the co-op game with the mods and install it in <Chronicle>/mods/INSTALL
  py dccoop.py list            which mods go in, which stay out
  py dccoop.py zip OUT.zip     zip the installed co-op game for friends (no saves)
  py dccoop.py check [ZIP]     play two linked copies (yours + a friend's fresh install from ZIP, else a zip of the
                               installed game) through your save, Norune in a winter storm and a dungeon floor;
                               exit code 1 when any of them crashes, fails to link or goes out of sync
  py dccoop.py stage DIR       (run by the co-op build script) put the mods into its source tree DIR
The co-op source and Chronicle's git checkout live in CoopBuild beside the DarkCloudPC folder (made on first use).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dcmm_core as core  # noqa: E402

COOP_URL, COOP_TAG = 'https://github.com/Jepjr/Dark-Cloud-Co-op.git', 'v0.3.1'
CHRONICLE_URL, CHRONICLE_PIN = 'https://github.com/TheMoonPeople/Chronicle.git', '9418a5506e2a08e7739aa68d70841df6bc516201'
INSTALL = 'Dark Cloud Co-op Graphics'   # the folder players already have (their saves are in it)
SHIPPED = ['FEATURES.md', 'README.md', 'Play Dark Cloud Co-op.exe', 'Set up Steam.bat', 'Make HD texture data.bat',
           'VERSION.txt', 'game', 'launcher/make-gfx-data.ps1', 'launcher/crash-report.ps1', 'launcher/steam-setup.ps1',
           'launcher/update.ps1', 'data']
CODE_DATA = 200 << 20                  # a code mod's data under this rides along too (Companions' models)
SMALL_DATA = 20 << 20                   # mods' data under this rides in the folder for friends without the Mod Manager


def plan(mgr):
    """([(mod, 'coop/' or 'own')], [(mod, why)]) for the enabled mods, in the order code goes on (core.code_order):
    two players with the same mods have the same game, however their lists are sorted. Mods without code come after:
    the pictures one player has must not change the order of the code."""
    inn, out = [], []
    on = list(mgr.enabled_mods())
    for m in core.code_order(m for m in on if m.has_code) + core.code_order(m for m in on if not m.has_code):
        meta = m.meta
        missing = [r for r in core.names(meta, 'requires') if r not in {x.id for x in on} - {x.id for x, _ in out}]
        if missing:
            out.append((m, f'needs {", ".join(missing)}'))
        elif meta.get('multiplayer') == 'none':
            out.append((m, 'single player only'))
        elif os.path.isdir(os.path.join(m.folder, 'coop')):
            inn.append((m, 'coop/'))
        elif meta.get('coop') is True or not m.has_code:
            inn.append((m, 'own'))
        else:
            out.append((m, 'not made for co-op yet' if 'coop' not in meta else 'not co-op safe'))
    return inn, out


def _services(inn):
    """The shared engine services (services/, see dcmm_core) the mods use that the co-op's base does not have yet."""
    used = {s for m, _ in inn for s in core.names(m.meta, 'services')} - {'added_models'}   # (that: coop/base/model_swap.patch)
    return [os.path.join(core.SERVICES, s + '.patch') for s in sorted(used)]


def _patches(folder):
    return sorted(os.path.join(folder, f) for f in os.listdir(folder) if f.lower().endswith(('.patch', '.diff'))) \
        if os.path.isdir(folder) else []


def _apply(stage, pf, label):
    with open(pf, encoding='utf-8', errors='surrogateescape') as f:
        parsed = core.parse_patch(f.read())
    for old, new, hunks in parsed:
        o, n = core.strip_prefix(old), core.strip_prefix(new)
        p = os.path.join(stage, *(n or o).split('/'))
        if n is None:
            if os.path.isfile(p):
                os.remove(p)
            continue
        text = ''
        if o is not None:
            if not os.path.isfile(p):
                raise core.PatchError(f'{label} / {o}: not in the co-op source')
            with open(p, encoding='utf-8', errors='surrogateescape', newline='') as f:
                text = f.read()
        out = core.apply_hunks(text, hunks, f'{label} / {n}')
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8', errors='surrogateescape', newline='') as f:
            f.write(out)


def stage(mgr, root, log=print):
    """Put the mods into the co-op source tree at root (the build script's stage)."""
    inn, out = plan(mgr)
    ids = {m.id: m for m, _ in inn}
    # The Mod Manager's base engine (base/chronicle-base.patch) in its co-op version, before the mods as in single
    # player: mods' own models (.mod.gltf), skinned meshes, animations and added scene objects.
    for pf in _patches(os.path.join(HERE, 'coop', 'base')):
        _apply(root, pf, f'Mod Manager base / {os.path.basename(pf)}')
        log(f'  Mod Manager base: {os.path.basename(pf)}')
    for pf in _services(inn):
        _apply(root, pf, f'Shared service / {os.path.basename(pf)}')
        log(f'  Shared service: {os.path.basename(pf)}')
    for m, how in inn:
        coop = os.path.join(m.folder, 'coop')
        src = os.path.join(coop, 'source') if how == 'coop/' and os.path.isdir(os.path.join(coop, 'source')) else m.source_dir
        for rel in core.walk_files(src) if os.path.isdir(src) else []:
            dst = os.path.join(root, *rel.split('/'))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(os.path.join(src, rel), dst)
        own = m.patch_files()
        if how == 'coop/':
            keep = m.meta.get('coop')
            own = [p for p in own if isinstance(keep, list) and os.path.basename(p) in keep] + _patches(coop)
        for pf in own:
            _apply(root, pf, f'{m.name} / {os.path.basename(pf)}')
        if m.has_code:
            log(f'  {m.name}: in ({"its co-op version" if how == "coop/" else "as it is"})')
    for m, how in inn:
        with_dir = os.path.join(m.folder, 'coop' if how == 'coop/' else 'patches', 'with')
        for other in sorted(os.listdir(with_dir)) if os.path.isdir(with_dir) else []:
            if other in ids and m.fits_version(ids, other):
                for pf in _patches(os.path.join(with_dir, other)):
                    _apply(root, pf, f'{m.name} / with {other} / {os.path.basename(pf)}')
                    log(f'  {m.name}: with {other}: {os.path.basename(pf)}')
    for m, why in out:
        log(f'  {m.name}: left out ({why})')


def fingerprint(inn):
    """One line per file the players' games must have alike: '<sha256> <mod>/<path>', in the order code goes on. That is
    all code, and the data, tables and text of mods that change the game. The pictures and models of the others
    ("multiplayer": "client" or "picture") are each player's own affair."""
    import hashlib
    lines = []

    def sha(p):
        with open(p, 'rb') as f:
            return hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()  # CRLF or LF checkouts match
    for rel in core.walk_files(os.path.join(HERE, 'coop', 'base')) if os.path.isdir(os.path.join(HERE, 'coop', 'base')) else []:
        lines.append(f'{sha(os.path.join(HERE, "coop", "base", rel))} base/{rel}')
    lines += [f'{sha(p)} services/{os.path.basename(p)}' for p in _services(inn)]
    for m, how in inn:
        if not m.has_code and m.meta.get('multiplayer') == 'client':
            continue                         # HD Textures and the like: one player may have them and another not
        lines.append(f'mod {m.id} {how}')
        for sub in ('patches', 'source', 'coop') + (('data', 'datapack', 'lang') if m.meta.get('multiplayer', 'all') == 'all' else ()):
            root = os.path.join(m.folder, sub)
            for rel in core.walk_files(root) if os.path.isdir(root) else []:
                lines.append(f'{sha(os.path.join(root, rel))} {m.id}/{sub}/{rel}')
    return '\n'.join(lines) + '\n'


def allow_state(coop, inn):
    """build/snapshot-allow.txt: the co-op's own (as committed) plus each mod's coop/snapshot-allow.txt. A mod's game-file
    statics are compared between the players by default; its list takes out what is not shared state (scratch lists,
    log switches) or cannot be copied (heap memory), as snapregions.py asks."""
    base = subprocess.run(['git', '-C', coop, 'show', 'HEAD:build/snapshot-allow.txt'], check=True, capture_output=True,
                          text=True, encoding='utf-8').stdout
    own = os.path.join(HERE, 'coop', 'base', 'snapshot-allow.txt')
    if os.path.isfile(own):
        with open(own, encoding='utf-8') as f:
            base += '\n# --- the Mod Manager base (coop/base/snapshot-allow.txt)\n' + f.read()
    for m, how in inn:
        extra = os.path.join(m.folder, 'coop', 'snapshot-allow.txt')
        if how == 'coop/' and os.path.isfile(extra):
            with open(extra, encoding='utf-8') as f:
                base += f'\n# --- {m.name} (its coop/snapshot-allow.txt, added by the Mod Manager)\n' + f.read()
    with open(os.path.join(coop, 'build', 'snapshot-allow.txt'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(base)


def workspace(mgr):
    return mgr.settings.get('coop_workspace') or os.path.join(os.path.dirname(os.path.dirname(mgr.chronicle)), 'CoopBuild')


def _git(*args, cwd=None):
    subprocess.run(['git', *args], cwd=cwd, check=True)


def setup(mgr, log=print):
    """CoopBuild/Chronicle (git, at the co-op's pin) and its mods/Dark Cloud Co-op at COOP_TAG with coop/ (this
    folder's changes to the co-op mod itself: the build script's hook, the launcher's data choice)."""
    chron = os.path.join(workspace(mgr), 'Chronicle')
    coop = os.path.join(chron, 'mods', 'Dark Cloud Co-op')
    if not os.path.isdir(os.path.join(chron, '.git')):
        log(f'Getting Chronicle (git) into {chron} ...')
        _git('clone', '--filter=blob:none', '--no-checkout', CHRONICLE_URL, chron)
        _git('-C', chron, 'checkout', '--detach', CHRONICLE_PIN)
    if not os.path.isdir(os.path.join(coop, '.git')):
        log(f'Getting Dark Cloud Co-op {COOP_TAG} into {coop} ...')
        _git('clone', '--branch', COOP_TAG, COOP_URL, coop)
    with open(os.path.join(coop, 'build', 'build.ps1'), encoding='utf-8') as f:
        hooked = 'DCO_MODS' in f.read()
    if not hooked:
        _git('-C', coop, 'apply', '--whitespace=nowarn', os.path.join(HERE, 'coop', 'co-op.patch'))
    for rel in core.walk_files(os.path.join(HERE, 'coop', 'files')):
        dst = os.path.join(coop, *rel.split('/'))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(os.path.join(HERE, 'coop', 'files', rel), dst)
    return coop


def build(mgr, log=print):
    coop = setup(mgr, log)
    inn, out = plan(mgr)
    # The link's content version hashes the co-op mod's build\ folder: this puts the mods' code in it, so two builds
    # with different mods (or versions of them) refuse to link instead of parting mid-game.
    with open(os.path.join(coop, 'build', 'mods.txt'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(fingerprint(inn))
    allow_state(coop, inn)
    # What the game tells a friend who can't join: the mods fingerprint() compares, by name (coop/base/mods_list.patch).
    with open(os.path.join(coop, 'src', 'coop', 'coop_mods_list.inc'), 'w', encoding='utf-8', newline='\n') as f:
        f.writelines('{%s, %s},\n' % (json.dumps(m.name), json.dumps(str(m.version))) for m, _ in inn
                     if m.has_code or m.meta.get('multiplayer') != 'client')
    args = ['pwsh', '-NoProfile', '-File', os.path.join(coop, 'build', 'build.ps1'),
            '-Root', os.path.join(mgr.chronicle, '.kazarov', 'windows')]
    if os.path.isfile(os.path.join(coop, 'game', 'dcdata.exe')):
        args.append('-NoDcdata')            # keep the shipped disc extractor (no Rust needed)
    log('Building the co-op game ...')
    env = dict(os.environ, DCO_MODS=os.path.abspath(__file__), DCO_PYTHON=sys.executable)
    lines = []
    with subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          encoding='utf-8', errors='replace') as p:
        for line in p.stdout:
            lines.append(line.rstrip())
            log(lines[-1])
    if p.returncode:
        raise core.PatchError(f'the co-op build failed (exit code {p.returncode}) - see the log above')
    content = next((l.split('content ')[1].split()[0] for l in lines if l.startswith('version:')), '?')
    version = open(os.path.join(coop, 'build', 'version.txt'), encoding='utf-8').read().strip()
    install(mgr, coop, inn, out, version, content, log)


def shaders(inn, out):
    """The shader pack a mod brings (its folder with shaders/pack.cfg), made beside the game's exe, where the game looks for it."""
    import dcshaders
    shutil.rmtree(out, ignore_errors=True)
    for m, _ in inn:
        for name in sorted(os.listdir(m.folder)):
            if os.path.isfile(os.path.join(m.folder, name, 'shaders', 'pack.cfg')):
                if dcshaders.main(['build', os.path.join(m.folder, name), '--out', out]):
                    raise core.PatchError(f'the shader pack {name} did not build')
                shutil.rmtree(os.path.join(out, 'src'), ignore_errors=True)  # only for finding faults
                return


def install(mgr, coop, inn, out, version, content, log=print):
    dst = os.path.join(mgr.chronicle, 'mods', INSTALL)
    data = os.path.join(coop, 'data')
    if os.path.isdir(data):
        shutil.rmtree(data)
    # Mod data rides along for friends without the Mod Manager: a code mod's up to CODE_DATA (its code may load it:
    # Companions' models), any other's when small (HD Textures and the like come from "Make HD texture data.bat").
    for m, _ in inn:
        files = m.content()
        if files and sum(os.path.getsize(s) for _, s in files) < (CODE_DATA if m.has_code else SMALL_DATA):
            for rel, s in files:
                src = mgr._source(s)         # (a script source .stb.dcs compiled, as the manager does)
                if src is not None:
                    os.makedirs(os.path.dirname(os.path.join(data, rel)), exist_ok=True)
                    shutil.copyfile(src, os.path.join(data, rel))
    shaders(inn, os.path.join(coop, 'game', 'shaderpack'))
    if os.path.isdir(os.path.join(dst, 'game', 'shaderpack')):
        shutil.rmtree(os.path.join(dst, 'game', 'shaderpack'))
    exe = os.path.join(coop, 'game', 'darkcloud.exe')
    with open(os.path.join(coop, 'VERSION.txt'), 'w', encoding='utf-8') as f:
        f.write(f'Dark Cloud Co-op {COOP_TAG}, modded: {version}\n'
                f'content-version {content} (links only with this same build: the same mods, same versions)\n'
                f'game\\darkcloud.exe SHA-256 {_sha256(exe)}\n'
                'Mods in it:\n' + ''.join(f'  {m.name} {m.version}\n' for m, _ in inn) +
                ('Left out (not co-op safe yet):\n' + ''.join(f'  {m.name}\n' for m, _ in out) if out else '') +
                "Run 'Make HD texture data.bat' once after updating if you don't use the Mod Manager.\n")
    if os.path.isdir(os.path.join(dst, 'data')):
        shutil.rmtree(os.path.join(dst, 'data'))  # (this build's copy, made anew below: a mod taken out leaves nothing)
    for rel in SHIPPED:
        s, d = os.path.join(coop, *rel.split('/')), os.path.join(dst, *rel.split('/'))
        if os.path.isdir(s):
            shutil.copytree(s, d, dirs_exist_ok=True)
        elif os.path.isfile(s):
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copyfile(s, d)
    log(f'Installed the co-op game ({version}, content {content}) in {dst}')
    if os.path.isdir(os.path.join(mgr.run_dir, 'data_gfx')):  # the shortcut's data: again, with the new mod data
        subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                        os.path.join(dst, 'launcher', 'make-gfx-data.ps1')], check=True)


def _sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest().upper()


def make_zip(mgr, out_zip, log=print):
    src = os.path.join(mgr.chronicle, 'mods', INSTALL)
    with zipfile.ZipFile(out_zip, 'w', zipfile.ZIP_DEFLATED, compresslevel=7) as z:
        for rel in SHIPPED:
            p = os.path.join(src, *rel.split('/'))
            for f in ([rel] if os.path.isfile(p) else [rel + '/' + r for r in core.walk_files(p)] if os.path.isdir(p) else []):
                z.write(os.path.join(src, *f.split('/')), f'mods/{INSTALL}/{f}')
    log(f'Wrote {out_zip}')


# ------------------------------------------------------------------ check: two linked copies, as two players have them
CHECK_TICKS = 1500                       # link ticks each pair must play in step
_BAD = re.compile(r'access violation|assertion|file open error|unhandled exception', re.I)
_TITLE_HOST = ['720 start', '726', '1300 start', '1306', '1360 down', '1366', '1420 cross', '1426', '1500 cross',
               '1506', '1560 down', '1566', '1620 cross', '1626', '1800 cross', '1806', '1900 cross', '1906',
               '2000 cross', '2006']      # Multi-player > Host > Continue, then the save list's last save
_P1_MOVES = ['400 128 0 128 128', '400 128 0 255 128', '460 circle 128 0 128 128', '462 128 0 128 128',
             '520 128 0 0 60', '560 circle', '562', '640 200 0 128 255', '700 circle 255 128 128 128',
             '702 255 128 128 128', '760 128 0 128 0', '800', '880 circle 128 0 255 128', '882 128 0 255 128', '1000']
_P2_MOVES = ['2600 pad2 128 0 255 128', '2700 pad2 circle 128 0 128 128', '2702 pad2 128 0 128 128',
             '2900 pad2 128 0 0 60', '3000 pad2 circle', '3002 pad2', '3100 pad2 200 0 128 255',
             '3200 pad2 circle 0 128 128 128', '3202 pad2 0 128 128 128', '3400 pad2']


def _junction(link, target):
    link, target = os.path.normpath(link), os.path.normpath(target)  # mklink takes "/" for a switch
    os.makedirs(os.path.dirname(link), exist_ok=True)
    subprocess.run(['cmd', '/c', 'mklink', '/J', link, target], check=True, stdout=subprocess.DEVNULL)


def _clear(folder):
    """Delete a check folder; its junctions are unlinked first so nothing they point at is touched."""
    for dirpath, dirs, _ in os.walk(folder):
        for d in list(dirs):
            p = os.path.join(dirpath, d)
            if os.path.isjunction(p):
                os.rmdir(p)
                dirs.remove(d)
    shutil.rmtree(folder, ignore_errors=True)


def _friend_install(mgr, zip_path, root, log):
    """A friend's PC from the zip alone: unzipped into root/Chronicle/mods, the game's data and the texture mods
    linked in where theirs are, data_gfx made by the zip's own make-gfx-data.ps1 (as its launcher does)."""
    chron = os.path.join(root, 'Chronicle')
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(chron)
    _junction(os.path.join(chron, 'port', 'run', 'data'), os.path.join(mgr.run_dir, 'data'))
    for tex in ('HD Textures', 'Remastered Textures'):
        src = os.path.join(os.path.dirname(mgr.chronicle), 'mods', tex)
        if os.path.isdir(src):
            _junction(os.path.join(root, 'mods', tex), src)
    log('  friend: making the HD data from the zip ...')
    subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                    os.path.join(chron, 'mods', INSTALL, 'launcher', 'make-gfx-data.ps1')],
                   check=True, stdout=subprocess.DEVNULL)
    return os.path.join(chron, 'mods', INSTALL, 'game'), os.path.join(chron, 'port', 'run', 'data_gfx')


def _copy(folder, exe, data, args, env, inputs=None, seed=None):
    os.makedirs(folder, exist_ok=True)
    save = os.path.join(folder, 'save')
    if seed is None:
        os.makedirs(save, exist_ok=True)
        with open(os.path.join(save, 'config.json'), 'w', encoding='utf-8') as f:
            json.dump({'game': {'coop': True, 'language': 'en'}, 'video': {'fullscreen': False}}, f)
    cmd = [os.path.join(exe, 'darkcloud.exe'), '--data', data, '--save', save, '--headless', '--fast-load',
           '--screenshot', os.path.join(folder, 'shot.png'), *args] + (['--seed-save', seed] if seed else [])
    e = dict(os.environ, DC_AUDIO='off', DC_NETPLAY_CATCHUP='1', DC_NETPLAY_SNAPSHOT='1', DC_NETPLAY_PORT='47300',
             DC_WORLDS_TEST_CRASHLOG='1', **env)
    if inputs:
        with open(os.path.join(folder, 'input.txt'), 'w', encoding='utf-8') as f:
            f.write('\n'.join(inputs) + '\n')
        e['DC_INPUT'] = os.path.join(folder, 'input.txt')
    log = open(os.path.join(folder, 'log.txt'), 'w', encoding='utf-8', errors='replace')
    return subprocess.Popen(cmd, cwd=exe, env=e, stdout=log, stderr=subprocess.STDOUT), os.path.join(folder, 'log.txt')


def _wait(p, seconds=600):
    try:
        return p.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        return 'timed out'


def _read(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        return f.read()


def _judge(host_log, join_log, join_exit, host_exit=0):
    """'' when the pair played in step, else why not."""
    why = []
    for who, path, code in (('your copy', host_log, host_exit), ("friend's copy", join_log, join_exit)):
        text = _read(path)
        if code != 0:
            why.append(f'{who} ended with {code}')
        if 'linked (the first link)' not in text:
            why.append(f'{who} never linked')
        if 'OUT OF SYNC' in text:
            why.append(f'{who} went out of sync {text.count("OUT OF SYNC")} times')
        bad = _BAD.search(text)
        if bad:
            why.append(f'{who}: "{text[text.rfind(chr(10), 0, bad.start()) + 1:text.find(chr(10), bad.end())].strip()[:160]}"')
        desync = os.path.join(os.path.dirname(path), 'save', 'desync')
        if os.path.isdir(desync) and os.listdir(desync):
            why.append(f'{who} wrote desync dumps')
    ticks = max((int(t) for t in re.findall(r'link tick (\d+)', _read(join_log))), default=0)
    if ticks < CHECK_TICKS:
        why.append(f'played {ticks} link ticks together (needs {CHECK_TICKS})')
    return '; '.join(why)


def check(mgr, zip_path=None, log=print):
    """Two linked copies, yours (the installed game) and a friend's fresh install from the zip, through: your latest
    save with the friend joining from the title (the way friends join), Norune in a winter storm, a dungeon floor.
    True when all pass. Logs stay in CoopBuild/check."""
    root = os.path.join(workspace(mgr), 'check')
    _clear(root)
    os.makedirs(root)
    mine = os.path.join(mgr.chronicle, 'mods', INSTALL)
    if zip_path is None:
        zip_path = os.path.join(root, 'friend.zip')
        make_zip(mgr, zip_path, log=lambda *_: None)
    log(f'Co-op check: {open(os.path.join(mine, "VERSION.txt"), encoding="utf-8").readline().strip()}')
    friend_exe, friend_data = _friend_install(mgr, zip_path, os.path.join(root, 'friend'), log)
    my_exe, my_data = os.path.join(mine, 'game'), os.path.join(mgr.run_dir, 'data_gfx')
    if not os.path.isfile(os.path.join(my_data, 'data.hd2')):
        my_data = os.path.join(mgr.run_dir, 'data')
    results = []

    # 1. Your save: you host it from the title (Continue), the friend joins by address from their title screen.
    t = os.path.join(root, 'your save')
    saves = os.path.join(mine, 'save', 'saves')
    if os.path.isdir(saves) and any(n.isdigit() for n in os.listdir(saves)):
        seed = os.path.join(t, 'seed')
        shutil.copytree(saves, os.path.join(seed, 'saves'))
        with open(os.path.join(seed, 'config.json'), 'w', encoding='utf-8') as f:
            json.dump({'game': {'coop': True, 'language': 'en'}, 'video': {'fullscreen': False}}, f)
        lobby = {'DC_NETPLAY': '3', 'DC_LOBBY_TEST_AUTOSTART': '1'}
        host, hlog = _copy(os.path.join(t, 'you'), my_exe, my_data, ['--frames', '400000'], lobby, _TITLE_HOST, seed)
        for _ in range(240):                    # till your copy stands in the save's town or dungeon
            if 'player 1 in ' in _read(hlog) or host.poll() is not None:
                break
            time.sleep(1)
        join, jlog = _copy(os.path.join(t, 'friend'), friend_exe, friend_data, ['--jump', 'title', '--frames', '6000'],
                           dict(lobby, DC_NETPLAY_TEST_JOIN='127.0.0.1:47301'), _P2_MOVES)
        jcode = _wait(join)
        hcode = host.poll()
        if hcode is None:                       # still hosting, as it should be: stop it
            host.kill()
            host.wait()
            hcode = 0
        results.append(('Your latest save, friend joins from the title', _judge(hlog, jlog, jcode, hcode)))
    else:
        results.append(('Your latest save, friend joins from the title', 'no co-op saves in ' + saves))

    # 2-3. Both start in the same place and play: walking, jumping, the weather and season at their busiest.
    for name, jump, env in (('Norune, winter storm, both walk and jump', 'e01', {'KZ_SEASON': 'winter', 'KZ_WEATHER': 'storm'}),
                            ('Dungeon floor (Dark Cloud Forest 1)', 'dungeon:0:1', {})):
        t = os.path.join(root, name.split(',')[0].split(' (')[0])
        host, hlog = _copy(os.path.join(t, 'you'), my_exe, my_data, ['--jump', jump, '--frames', '3200'],
                           dict(env, DC_NETPLAY='1'), _P1_MOVES)
        time.sleep(3)
        join, jlog = _copy(os.path.join(t, 'friend'), friend_exe, friend_data, ['--jump', jump, '--frames', '3300'],
                           dict(env, DC_NETPLAY='2', DC_NETPLAY_PEER='127.0.0.1'),
                           _P2_MOVES)
        jcode = _wait(join)
        results.append((name, _judge(hlog, jlog, jcode, _wait(host))))

    for name, why in results:
        log(f'  {"PASS" if not why else "FAIL"}  {name}' + (f': {why}' if why else ''))
    ok = all(not why for _, why in results)
    log('Co-op check passed: safe to play and to send the zip.' if ok else
        f'Co-op check FAILED: do not send this build. Logs: {root}')
    return ok


def main(argv):
    mgr = core.Manager(HERE, log=print)
    cmd = argv[0] if argv else 'build'
    if cmd == 'list':
        inn, out = plan(mgr)
        for m, how in inn:
            print(f'in   {m.name} {m.version}' + (' (co-op version)' if how == 'coop/' else ''))
        for m, why in out:
            print(f'out  {m.name}: {why}')
        return 0
    if cmd == 'stage' and len(argv) == 2:
        stage(mgr, argv[1])
        return 0
    if cmd == 'check' and len(argv) <= 2:
        return 0 if check(mgr, argv[1] if len(argv) == 2 else None) else 1
    if cmd == 'zip' and len(argv) == 2:
        make_zip(mgr, argv[1])
        return 0
    if cmd == 'build':
        build(mgr)
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except core.PatchError as e:
        sys.exit(f'error: {e}')
