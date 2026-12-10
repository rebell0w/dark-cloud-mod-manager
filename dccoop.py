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
  py dccoop.py stage DIR       (run by the co-op build script) put the mods into its source tree DIR
The co-op source and Chronicle's git checkout live in CoopBuild beside the DarkCloudPC folder (made on first use).
"""
import json
import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dcmm_core as core  # noqa: E402

COOP_URL, COOP_TAG = 'https://github.com/Jepjr/Dark-Cloud-Co-op.git', 'v0.3.1'
CHRONICLE_URL, CHRONICLE_PIN = 'https://github.com/TheMoonPeople/Chronicle.git', '9418a5506e2a08e7739aa68d70841df6bc516201'
INSTALL = 'Dark Cloud Co-op Graphics'   # the folder players already have (their saves are in it)
SHIPPED = ['FEATURES.md', 'README.md', 'Play Dark Cloud Co-op.exe', 'Set up Steam.bat', 'Make HD texture data.bat',
           'VERSION.txt', 'game', 'launcher/make-gfx-data.ps1', 'launcher/crash-report.ps1', 'launcher/steam-setup.ps1', 'data']
CODE_DATA = 200 << 20                  # a code mod's data under this rides along too (Companions' models)
SMALL_DATA = 20 << 20                   # mods' data under this rides in the folder for friends without the Mod Manager


def plan(mgr):
    """([(mod, 'coop/' or 'own')], [(mod, why)]) for the enabled mods, in load order."""
    inn, out = [], []
    for m in mgr.enabled_mods():
        meta = _meta(m)
        missing = [r for r in meta.get('requires', []) if r not in {x.id for x, _ in inn}]
        if missing:
            out.append((m, f'needs {", ".join(missing)}'))
        elif os.path.isdir(os.path.join(m.folder, 'coop')):
            inn.append((m, 'coop/'))
        elif meta.get('coop') is True or not m.has_code:
            inn.append((m, 'own'))
        else:
            out.append((m, 'not made for co-op yet' if 'coop' not in meta else 'not co-op safe'))
    return inn, out


def _meta(m):
    try:
        with open(os.path.join(m.folder, 'mod.json'), encoding='utf-8-sig') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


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
    ids = {m.id for m, _ in inn}
    for m, how in inn:
        coop = os.path.join(m.folder, 'coop')
        src = os.path.join(coop, 'source') if how == 'coop/' and os.path.isdir(os.path.join(coop, 'source')) else m.source_dir
        for rel in core.walk_files(src) if os.path.isdir(src) else []:
            dst = os.path.join(root, *rel.split('/'))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(os.path.join(src, rel), dst)
        own = m.patch_files()
        if how == 'coop/':
            keep = _meta(m).get('coop')
            own = [p for p in own if isinstance(keep, list) and os.path.basename(p) in keep] + _patches(coop)
        for pf in own:
            _apply(root, pf, f'{m.name} / {os.path.basename(pf)}')
        if m.has_code:
            log(f'  {m.name}: in ({"its co-op version" if how == "coop/" else "as it is"})')
    for m, how in inn:
        with_dir = os.path.join(m.folder, 'coop' if how == 'coop/' else 'patches', 'with')
        for other in sorted(os.listdir(with_dir)) if os.path.isdir(with_dir) else []:
            if other in ids:
                for pf in _patches(os.path.join(with_dir, other)):
                    _apply(root, pf, f'{m.name} / with {other} / {os.path.basename(pf)}')
                    log(f'  {m.name}: with {other}: {os.path.basename(pf)}')
    for m, why in out:
        log(f'  {m.name}: left out ({why})')


def fingerprint(inn):
    """One line per code file the co-op build can read from the mods: '<sha256> <mod>/<path>', in load order."""
    import hashlib
    lines = []
    for m, how in inn:
        lines.append(f'mod {m.id} {how}')
        for sub in ('patches', 'source', 'coop'):
            root = os.path.join(m.folder, sub)
            for rel in core.walk_files(root) if os.path.isdir(root) else []:
                with open(os.path.join(root, rel), 'rb') as f:
                    lines.append(f'{hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()} {m.id}/{sub}/{rel}')  # CRLF or LF checkouts match
    return '\n'.join(lines) + '\n'


def allow_state(coop, inn):
    """build/snapshot-allow.txt: the co-op's own (as committed) plus each mod's coop/snapshot-allow.txt. A mod's game-file
    statics are compared between the players by default; its list takes out what is not shared state (scratch lists,
    log switches) or cannot be copied (heap memory), as snapregions.py asks."""
    base = subprocess.run(['git', '-C', coop, 'show', 'HEAD:build/snapshot-allow.txt'], check=True, capture_output=True,
                          text=True, encoding='utf-8').stdout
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
