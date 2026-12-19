"""Mod author tools on top of the Mod Manager core (no GUI): check a mod, dependencies and load order, pack a mod to
share, turn edits made in the Chronicle source into a mod's patch, and read the game's log.

mod.json (every key optional except name):
  name, version, author, description
  requires      ["Other Mod", ...]   mods that must be on (and load before this one)
  load_after    ["Other Mod", ...]   if those are on, they load before this one
  incompatible  ["Other Mod", ...]   must not be on together with this one
  url           where the mod comes from
Names are the mod's folder names, as the Mod Manager lists them.
"""
import contextlib
import datetime
import difflib
import io
import json
import os
import re
import struct
import zipfile

import dcmm_core as core
import dcscript
import modelkit
import soundkit

ERROR, WARN, INFO = 'error', 'warning', 'info'
META_KEYS = {'name': str, 'version': str, 'author': str, 'description': str, 'url': str,
             'requires': list, 'load_after': list, 'incompatible': list, 'music_tracks': list,
             'coop': (bool, list)}  # dccoop.py: true, or the names of its own patches that fit Dark Cloud Co-op as they are
SKIP_IN_PACK = ('_off', '__pycache__', '.git', '.dcck')
SOURCE_ROOTS = ('port/src', 'port/include', 'ps2', 'tools', 'port/CMakeLists.txt', 'CMakeLists.txt')
SOURCE_EXT = ('.c', '.cc', '.cpp', '.h', '.hpp', '.inl', '.txt', '.cmake', '.json', '.glsl', '.vert', '.frag', '.py')


def meta_of(mod):
    try:
        with open(os.path.join(mod.folder, 'mod.json'), encoding='utf-8-sig') as f:
            meta = json.load(f)
        return meta if isinstance(meta, dict) else {}
    except (OSError, ValueError):
        return {}


def _names(meta, key):
    v = meta.get(key, [])
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


# ---------------------------------------------------------------- dependencies and load order

def order_problems(mgr):
    """[(level, mod name, message)] for the enabled set: missing or off requirements, incompatible pairs, order."""
    mods = {m.id: m for m in mgr.mods()}
    order = [m.id for m in mgr.mods()]
    on = set(mgr.state['enabled'])
    out = []
    for mid in order:
        if mid not in on:
            continue
        meta = meta_of(mods[mid])
        name = mods[mid].name
        for req in _names(meta, 'requires'):
            if req not in mods:
                out.append((ERROR, name, f'needs the mod "{req}", which is not installed'))
            elif req not in on:
                out.append((ERROR, name, f'needs "{req}" to be on'))
            elif order.index(req) > order.index(mid):
                out.append((WARN, name, f'should be below "{req}" in the list (it builds on it)'))
        for after in _names(meta, 'load_after'):
            if after in on and order.index(after) > order.index(mid):
                out.append((WARN, name, f'should be below "{after}" in the list'))
        for bad in _names(meta, 'incompatible'):
            if bad in on:
                out.append((ERROR, name, f'does not work together with "{bad}" - turn one of them off'))
    return out


def sorted_order(mgr):
    """The load order with every requires / load_after satisfied where possible, otherwise as it was (stable)."""
    mods = {m.id: m for m in mgr.mods()}
    order = list(mods)
    before = {mid: {d for d in _names(meta_of(m), 'requires') + _names(meta_of(m), 'load_after') if d in mods}
              for mid, m in mods.items()}
    out, placed = [], set()
    while len(out) < len(order):
        ready = [m for m in order if m not in placed and before[m] <= placed]
        nxt = ready[0] if ready else next(m for m in order if m not in placed)  # a cycle: keep the user's order
        out.append(nxt)
        placed.add(nxt)
    return out


# ---------------------------------------------------------------- checking a mod

def _png_size(path):
    with open(path, 'rb') as f:
        head = f.read(24)
    if head[:8] != b'\x89PNG\r\n\x1a\n' or head[12:16] != b'IHDR':
        return None
    return struct.unpack('>II', head[16:24])


def _json(path):
    with open(path, encoding='utf-8-sig') as f:
        return json.load(f)


GRASS_FIELDS = {'spacing', 'height', 'width', 'blades', 'spread', 'base', 'tip', 'green', 'sway', 'slope', 'lean',
                'patches', 'patch_size', 'vary'}
GRASS_SHAPES = ('blades', 'flowers', 'mushrooms')
MOTE_FIELDS = {'count', 'size', 'radius', 'low', 'high', 'speed'}
MOTE_TYPES = ('pollen', 'fireflies', 'dust', 'spores', 'butterflies')


def _is_rgb(v):
    return isinstance(v, list) and len(v) == 3 and all(_shape(x) == 'number' for x in v)


def _check_fields(where, obj, numbers, report, extra):
    """Numbers in `numbers`, anything in `extra` (name -> check(value) -> error text or None), warns on the rest."""
    for k, v in obj.items():
        if k in numbers:
            if _shape(v) != 'number':
                report(ERROR, f'data/grass.json: {where}: "{k}" should be a number')
        elif k in extra:
            why = extra[k](v)
            if why:
                report(ERROR, f'data/grass.json: {where}: "{k}" {why}')
        else:
            report(WARN, f'data/grass.json: {where}: "{k}" is not a field the game reads '
                         f'({", ".join(sorted(set(numbers) | set(extra)))})')


def _check_grass(path, report):
    """data/grass.json (port render/grass.cpp): the game skips the whole file if it cannot read it."""
    try:
        doc = _json(path)
    except (OSError, ValueError) as e:
        return report(ERROR, f'data/grass.json cannot be read, so the game ignores it: {e}')
    if not isinstance(doc, dict):
        return report(ERROR, 'data/grass.json should be {"textures": {...}}')
    for k in doc:
        if k not in ('enabled', 'distance', 'textures', 'motes'):
            report(WARN, f'data/grass.json: "{k}" is not a key the game reads (enabled, distance, textures, motes)')
    rgb = lambda v: None if _is_rgb(v) else 'should be [r, g, b]'
    plant = {'off': lambda v: None if isinstance(v, bool) else 'should be true or false',
             'glow': lambda v: None if isinstance(v, bool) else 'should be true or false',
             'shape': lambda v: None if v in GRASS_SHAPES else f'should be one of {", ".join(GRASS_SHAPES)}',
             'colour': rgb,
             'heads': lambda v: None if isinstance(v, list) and v and all(_is_rgb(c) for c in v) else 'should be a list of [r, g, b]'}
    for name, kind in (doc.get('textures') or {}).items():
        layers = kind if isinstance(kind, list) else [kind]
        for n, layer in enumerate(layers):
            if not isinstance(layer, dict):
                report(ERROR, f'data/grass.json: "{name}" should be {{...}}, a list of them (layers), or {{"off": true}}')
                continue
            _check_fields(f'"{name}"' + (f' layer {n + 1}' if isinstance(kind, list) else ''), layer, GRASS_FIELDS, report, plant)
    air = {'type': lambda v: None if v in MOTE_TYPES else f'should be one of {", ".join(MOTE_TYPES)}',
           'colours': lambda v: None if isinstance(v, list) and v and all(_is_rgb(c) for c in v) else 'should be a list of [r, g, b]'}
    for name, motes in (doc.get('motes') or {}).items():
        if isinstance(motes, dict) and motes.get('off') is True:
            continue
        if not isinstance(motes, list) or not all(isinstance(m, dict) for m in motes):
            report(ERROR, f'data/grass.json: motes "{name}" should be a list of {{"type": ...}}, or {{"off": true}}')
            continue
        for n, m in enumerate(motes):
            _check_fields(f'motes "{name}" {n + 1}', m, MOTE_FIELDS, report, air)


def _shape(value):
    return 'number' if isinstance(value, (int, float)) and not isinstance(value, bool) else type(value).__name__


def _check_table(ref, doc, label, report):
    """A Creation Kit table against the game's own export: same kind, records keep the fields and their types."""
    if not isinstance(doc, dict):
        report(ERROR, f'{label}: must be a JSON object like the exported tables')
        return
    if ref.get('kind') and doc.get('kind') != ref.get('kind'):
        report(ERROR, f'{label}: "kind" must be "{ref.get("kind")}"')
    if doc.get('schema_version') != ref.get('schema_version'):
        report(ERROR, f'{label}: "schema_version" must be {ref.get("schema_version")} (this game build reads that one)')
    key = next((k for k, v in ref.items() if isinstance(v, list)), None)
    if key is None:
        return
    rows, base = doc.get(key), ref[key]
    if not isinstance(rows, list):
        report(ERROR, f'{label}: needs the "{key}" list')
        return
    if len(rows) > len(base):
        report(WARN, f'{label}: {len(rows)} records, the game has {len(base)}; extra ones need a code mod to be used')
    fields = base[0] if base and isinstance(base[0], dict) else {}
    for i, row in enumerate(rows[:len(base)]):
        if not isinstance(row, dict):
            report(ERROR, f'{label}: record {i} is not an object')
            continue
        for k, v in row.items():
            if k not in fields:
                report(WARN, f'{label}: record {i} has "{k}", which the game does not read')
            elif v is not None and _shape(v) != _shape(fields[k]):
                report(ERROR, f'{label}: record {i} "{k}" should be a {_shape(fields[k])}, not a {_shape(v)}')


def _required_source(mgr, mod):
    """{source file: text} as the mods `mod` requires (and those they require) leave it; what does not fit is their own check's to say."""
    by_id, out = {m.id: m for m in mgr.mods()}, {}

    def add(mid, seen):
        if mid not in by_id or mid in seen:
            return
        seen.add(mid)
        m = by_id[mid]
        for r in _names(meta_of(m), 'requires'):
            add(r, seen)
        for rel in m.source_files():
            out[rel] = core.read_text(os.path.join(m.source_dir, *rel.split('/')))
        for pf in m.patch_files():
            try:
                parsed = core.parse_patch(core.read_text(pf))
            except core.PatchError:
                continue
            for old, new, hunks in parsed:
                rel = core.strip_prefix(new)
                text = '' if core.strip_prefix(old) is None else out[rel] if rel in out else clean_source(mgr, rel) if rel else None
                try:
                    if text is not None:
                        out[rel] = core.apply_hunks(text, hunks, rel)
                except core.PatchError:
                    pass

    seen = {mod.id}
    for r in _names(meta_of(mod), 'requires'):
        add(r, seen)
    return out


def check_mod(mgr, mod):
    """[(level, message)]: what would go wrong in game, what is suspicious, and what the mod does."""
    out = []

    def report(level, msg):
        out.append((level, msg))

    folder = mod.folder
    # mod.json
    mj = os.path.join(folder, 'mod.json')
    if not os.path.isfile(mj):
        report(WARN, 'no mod.json: add one with name, version, author and description so people know what it is')
        meta = {}
    else:
        try:
            meta = _json(mj)
            if not isinstance(meta, dict):
                raise ValueError('it must be a JSON object')
        except ValueError as e:
            report(ERROR, f'mod.json cannot be read: {e}')
            meta = {}
        for k, v in meta.items():
            if k not in META_KEYS:
                report(WARN, f'mod.json: "{k}" is not a key the tools know ({", ".join(META_KEYS)})')
            elif not isinstance(v, META_KEYS[k]):
                report(ERROR, f'mod.json: "{k}" should be ' + ('true or a list of patch names' if k == 'coop' else
                                                                 f'a {"list of mod names" if META_KEYS[k] is list else "text"}'))
        if meta and not meta.get('version'):
            report(WARN, 'mod.json: no "version" - players cannot tell an update from the old one')
    installed = {m.id for m in mgr.mods()}
    for key in ('requires', 'load_after', 'incompatible'):
        for other in _names(meta, key):
            if other == mod.id:
                report(ERROR, f'mod.json: "{key}" names the mod itself')
            elif other not in installed and key == 'requires':
                report(WARN, f'mod.json: requires "{other}", which is not installed here')

    # data: files laid over the game's
    base = mgr.base_data
    data_files = mod.data_files()
    replaced = added = 0
    upscaled = False
    for rel in data_files:
        low = rel.lower()
        if low.endswith(('.stb.dcs', '.stb.messages')):
            continue                         # scripts: below
        p = os.path.join(mod.data_dir, *rel.split('/'))
        game = os.path.join(base, *rel.split('/'))
        if os.path.isfile(game):
            replaced += 1
        else:
            added += 1
        if low == 'grass.json':
            _check_grass(p, report)
        if low.endswith('.png') and os.path.isfile(game):
            mine, theirs = _png_size(p), _png_size(game)
            if mine is None:
                report(ERROR, f'data/{rel}: not a PNG file')
            elif theirs and mine != theirs:
                sw, sh = mine[0] / theirs[0], mine[1] / theirs[1]
                if sw != sh or sw not in (2, 4, 8, 0.5, 0.25, 0.125):
                    report(ERROR, f'data/{rel}: {mine[0]}x{mine[1]}, the game\'s is {theirs[0]}x{theirs[1]}; '
                                  'a replacement must be the same size or exactly 2, 4 or 8 times it (same shape)')
                elif sw >= 2:
                    upscaled = True
        elif low.endswith('.json'):
            try:
                _json(p)
            except ValueError as e:
                report(ERROR, f'data/{rel}: not valid JSON ({e})')
        elif low.endswith('.scn') and os.path.isfile(game) and os.path.getsize(p) != os.path.getsize(game):
            report(ERROR, f'data/{rel}: a room/town file must keep the game\'s size ({os.path.getsize(game)} bytes); '
                          'edit it with the World Editor or the in-game editor (F5)')
    if upscaled and 'HD Texture Loader' not in _names(meta, 'requires') and mod.id != 'HD Texture Loader':
        report(WARN, 'has pictures bigger than the game\'s: they need the HD Texture Loader mod - add '
                     '"requires": ["HD Texture Loader"] to mod.json')
    if any(os.path.isdir(os.path.join(folder, d)) for d in ('_off',)):
        report(INFO, 'has pictures turned off in _off (not used, not packed)')
    models = modelkit.in_mod(folder)
    for level, msg in modelkit.check(base, folder):
        report({'error': ERROR, 'warn': WARN}.get(level, INFO), 'data/' + msg)
    added -= sum(1 + sum(1 for r in data_files if r.startswith(m) and r != m) for m in models)
    room_adds = modelkit.additions_in_mod(folder)
    room_report = modelkit.check_additions(base, folder)
    for level, msg in room_report:
        report({'error': ERROR, 'warn': WARN}.get(level, INFO), 'data/' + msg)
    added -= len(room_adds)
    new_objects = sum(int(msg.split(' adds ')[1].split()[0]) for lv, msg in room_report
                      if lv == 'info' and ' adds ' in msg)
    scripts = [r for r in data_files if r.lower().endswith('.stb.dcs')]
    for rel in scripts:
        try:
            dcscript.build(os.path.join(mod.data_dir, *rel.split('/')))
        except (dcscript.CompileError, dcscript.ScriptError, OSError, UnicodeError) as e:
            report(ERROR, f'data/{rel}: {e} (the game keeps its own script until this compiles)')
        if not os.path.isfile(os.path.join(base, *rel[:-4].split('/'))):
            report(WARN, f'data/{rel}: the game has no {rel[:-4]}, so nothing runs this script '
                         '(py ModManager/dcscript.py list shows the ones it has)')
    sounds = soundkit.in_mod(folder)
    for level, msg in soundkit.check(base, folder, soundkit.library(mgr.home)):
        report({'error': ERROR, 'warn': WARN}.get(level, INFO), 'data/' + msg)
    added -= sum(1 for r in sounds if not os.path.isfile(os.path.join(base, *r.split('/'))))

    # datapack: Creation Kit tables
    ref_root = os.path.join(mgr.home, '.base')
    for rel in mod.pack_files():
        p = os.path.join(mod.pack_dir, *rel.split('/'))
        if not rel.lower().endswith('.json'):
            continue
        try:
            doc = _json(p)
        except ValueError as e:
            report(ERROR, f'datapack/{rel}: not valid JSON ({e})')
            continue
        ref = os.path.join(ref_root, *rel.split('/'))
        if rel.startswith('gameplay/items/') and os.path.isfile(ref):
            _check_table(_json(ref), doc, f'datapack/{rel}', report)
        elif rel.startswith('gameplay/items/'):
            report(WARN, f'datapack/{rel}: the game reads no table by that name')

    # lang: changed text
    for lf in mod.lang_files():
        try:
            doc = _json(os.path.join(mod.lang_dir, lf))
        except ValueError as e:
            report(ERROR, f'lang/{lf}: not valid JSON ({e})')
            continue
        ref = os.path.join(ref_root, 'lang', lf)
        if not isinstance(doc, dict) or not all(isinstance(v, str) for v in doc.values()):
            report(ERROR, f'lang/{lf}: must be {{"message id": "text"}}')
        elif os.path.isfile(ref):
            known = _json(ref)
            unknown = [k for k in doc if k not in known]
            if unknown:
                report(WARN, f'lang/{lf}: {len(unknown)} message id(s) the game does not have, e.g. "{unknown[0]}"')

    # code: the mod's source files, then its patches one after another, as a build puts them on, over the mods it requires
    under = _required_source(mgr, mod)
    mine = {rel: core.read_text(os.path.join(mod.source_dir, *rel.split('/'))) for rel in mod.source_files()}
    for pf in mod.patch_files():
        name = os.path.basename(pf)
        try:
            with open(pf, encoding='utf-8', errors='surrogateescape') as f:
                parsed = core.parse_patch(f.read())
        except core.PatchError as e:
            report(ERROR, f'patches/{name}: {e}')
            continue
        if not parsed:
            report(ERROR, f'patches/{name}: has no changes in it')
            continue
        for old, new, hunks in parsed:
            rel = core.strip_prefix(new) or core.strip_prefix(old)
            if core.strip_prefix(new) is None:
                mine[rel] = None
                continue
            new_file = core.strip_prefix(old) is None
            text = '' if new_file else mine[rel] if rel in mine else under[rel] if rel in under else clean_source(mgr, rel)
            if text is None:
                report(ERROR, f'patches/{name}: changes {rel}, which is not in the game\'s source')
                continue
            try:
                mine[rel] = core.apply_hunks(text, hunks, f'patches/{name} / {rel}')
            except core.PatchError as e:
                report(ERROR, f'{e} - against the original source')
    with_dir = os.path.join(mod.patch_dir, 'with')
    installed = {m.id for m in mgr.mods()}
    for other, pf in mod.compat_patches(set(os.listdir(with_dir)) if os.path.isdir(with_dir) else set()):
        name = f'patches/with/{other}/{os.path.basename(pf)}'
        try:
            parsed = core.parse_patch(core.read_text(pf))
        except core.PatchError as e:
            report(ERROR, f'{name}: {e}')
            continue
        if not parsed:
            report(ERROR, f'{name}: has no changes in it')
        elif other not in installed:
            report(INFO, f'{name}: the mod "{other}" is not installed, so it is skipped')
    for rel in mod.source_files():
        if clean_source(mgr, rel) is not None:
            report(INFO, f'source/{rel} replaces a whole game file: other mods\' patches to it will not apply')

    # what it does
    parts = []
    if replaced:
        parts.append(f'replaces {replaced} game file(s)')
    if models:
        parts.append(f'{len(models)} model replacement(s)')
    if sounds:
        parts.append(f'{len(sounds)} sound/music file(s)')
    if new_objects:
        parts.append(f'adds {new_objects} object(s) to rooms')
    if scripts:
        parts.append(f'{len(scripts)} script(s)')
    if added:
        parts.append(f'adds {added} new file(s)')
    if mod.pack_files():
        parts.append(f'{len(mod.pack_files())} data table file(s)')
    if mod.lang_files():
        parts.append('text in ' + ', '.join(f[:-5] for f in mod.lang_files()))
    if mod.patch_files() or mod.source_files():
        parts.append(f'{len(mod.patch_files())} code patch(es), {len(mod.source_files())} source file(s) - needs a rebuild')
    report(INFO, 'Does: ' + ('; '.join(parts) if parts else 'nothing yet (empty mod)'))
    return out


# ---------------------------------------------------------------- packing

def pack_mod(mgr, mod, zip_path):
    """Write the mod to a .zip the Mod Manager's Install .zip takes. Refuses while the check finds errors."""
    errors = [m for lv, m in check_mod(mgr, mod) if lv == ERROR]
    if errors:
        raise core.PatchError('fix these first:\n  ' + '\n  '.join(errors))
    n = 0
    with zipfile.ZipFile(zip_path + '.tmp', 'w', zipfile.ZIP_DEFLATED) as z:
        for rel in core.walk_files(mod.folder):
            if rel.split('/')[0] in SKIP_IN_PACK or rel.endswith(('.tmp', '.pyc')):
                continue
            z.write(os.path.join(mod.folder, *rel.split('/')), f'{mod.id}/{rel}')
            n += 1
    os.replace(zip_path + '.tmp', zip_path)
    return n


# ---------------------------------------------------------------- do the code mods go on together?

def mod_sets(mgr):
    """[(label, [mods in load order])] worth trying: every code mod together, each alone, and all but each one - with
    whatever they require, and never two that are incompatible."""
    mods = [m for m in mgr.mods() if m.has_code]
    by_id = {m.id: m for m in mgr.mods()}
    order = sorted_order(mgr)

    def closure(ids):
        out, todo = set(), list(ids)
        while todo:
            mid = todo.pop()
            if mid in out or mid not in by_id:
                continue
            out.add(mid)
            todo += _names(meta_of(by_id[mid]), 'requires')
        return out

    def clash(ids):
        return any(b in ids for a in ids for b in _names(meta_of(by_id[a]), 'incompatible'))

    everything = set()
    for m in mods:
        more = closure(everything | {m.id})
        if not clash(more):
            everything = more
    sets, seen = [], set()

    def add(label, ids):
        key = frozenset(ids)
        if ids and key not in seen and not clash(ids) and any(by_id[i].has_code for i in ids):
            seen.add(key)
            sets.append((label, [by_id[i] for i in order if i in ids]))
    add('every code mod', everything)
    for m in mods:
        add(f'{m.name} alone', closure({m.id}))
    for m in mods:
        if m.id in everything:
            add(f'all but {m.name}', {i for i in everything if m.id not in closure({i})})
    return sets


def apply_in_memory(mods, read_base):
    """Puts mods' source files and patches (then their compatibility patches) on the original source the way a build
    does, without touching the disk. -> ({rel: text}, [problems])."""
    files, problems = {}, []
    enabled = {m.id for m in mods}

    def get(rel):
        if rel not in files:
            files[rel] = read_base(rel)
        return files[rel]

    def put(m, pf):
        try:
            parsed = core.parse_patch(core.read_text(pf) or '')
        except core.PatchError as e:
            problems.append(f'{m.name} / {os.path.basename(pf)}: {e}')
            return
        for old, new, hunks in parsed:
            o, n = core.strip_prefix(old), core.strip_prefix(new)
            rel = n or o
            label = f'{m.name} / {os.path.relpath(pf, m.patch_dir)} / {rel}'
            if n is None:
                files[rel] = None
                continue
            text = '' if o is None else get(rel)
            if text is None:
                problems.append(f'{label}: file not found in the source')
                continue
            try:
                files[rel] = core.apply_hunks(text, hunks, label)
            except core.PatchError as e:
                problems.append(str(e))
    for m in mods:
        for rel in m.source_files():
            files[rel] = core.read_text(os.path.join(m.source_dir, *rel.split('/')))
        for pf in m.patch_files():
            put(m, pf)
    for m in mods:
        for _, pf in m.compat_patches(enabled):
            put(m, pf)
    return files, problems


def test_mods(mgr, base=None, log=print):
    """Tries every set from mod_sets in memory; nothing on disk changes. `base`: a folder with the original Chronicle
    source (as Setup_Chronicle.bat makes it); default: this machine's. -> how many sets do not go on."""
    if base:
        read_base = lambda rel: core.read_text(os.path.join(base, *rel.split('/')))  # noqa: E731
    else:
        mgr.reload_state(('touched', 'code_sig'))
        read_base = lambda rel: clean_source(mgr, rel)  # noqa: E731
    bad = 0
    for label, mods in mod_sets(mgr):
        _, problems = apply_in_memory(mods, read_base)
        log(f'{"ok  " if not problems else "FAIL"} {label} ({len(mods)} mod(s))')
        for p in problems:
            log(f'       {p}')
        bad += bool(problems)
    return bad


# ---------------------------------------------------------------- releases

RELEASE_SKIP = ('.gitignore', '.github', 'README.md', '_release')  # in the repo, not for players


def zip_name(mod_id):
    """'Modern Grass & Relief' -> 'Modern-Grass-Relief.zip' (the names the download page links to)."""
    return re.sub(r'[^A-Za-z0-9]+', '-', mod_id).strip('-') + '.zip'


def _git(repo, *args, binary=False):
    import subprocess
    r = subprocess.run(['git', '-C', repo, *args], capture_output=True)
    if r.returncode != 0:
        raise core.PatchError(f'git {" ".join(args)}: {r.stderr.decode(errors="replace").strip()}')
    return r.stdout if binary else r.stdout.decode('utf-8', errors='replace')


@contextlib.contextmanager
def committed_mods(mgr, rev='HEAD', log=print):
    """The mods folder as committed at rev (a git commit), unpacked into a temporary folder: (a Manager that sees those
    mods - the same source and build records, never saved - and its mods with a mod.json)."""
    import tempfile
    repo = mgr.settings['mods']
    if rev == 'HEAD':
        dirty = _git(repo, 'status', '--porcelain', '--untracked-files=no').splitlines()
        if dirty:
            log(f'note: {len(dirty)} changed file(s) in the mods folder are not committed and are left out')
    with tempfile.TemporaryDirectory() as t:
        with zipfile.ZipFile(io.BytesIO(_git(repo, 'archive', '--format=zip', rev, binary=True))) as z:
            z.extractall(t)
        snap = core.Manager(mgr.home, log=lambda *a: None)
        snap.settings['mods'] = t
        snap.state['enabled'] = [m.id for m in mgr.enabled_mods()]
        yield snap, [m for m in snap.mods() if m.id not in RELEASE_SKIP and os.path.isfile(os.path.join(m.folder, 'mod.json'))]


def check_committed(mgr, rev='HEAD', base=None, log=print):
    """Every committed mod checked (errors only) and the code mods tried together. -> how many problems."""
    with committed_mods(mgr, rev, log) as (snap, mods):
        errors = [f'{m.name}: {msg}' for m in mods for lv, msg in check_mod(snap, m) if lv == ERROR]
        for e in errors:
            log(f'error: {e}')
        return len(errors) + test_mods(snap, base, log=log)


def release_mods(mgr, out_dir, log=print):
    """The mods as committed (git HEAD of the mods folder, never half-done work in the folder), checked and tried
    together, packed one .zip per mod plus All-Dark-Cloud-Mods.zip into out_dir. -> [zip paths]. Stops on any error."""
    head = _git(mgr.settings['mods'], 'rev-parse', '--short', 'HEAD').strip()
    if check_committed(mgr, log=log):
        raise core.PatchError('the committed mods have problems (above) - fix them first')
    os.makedirs(out_dir, exist_ok=True)
    with committed_mods(mgr, log=lambda *a: None) as (snap, mods):
        out = []
        for m in mods:
            path = os.path.join(out_dir, zip_name(m.id))
            pack_mod(snap, m, path)
            out.append(path)
        everything = os.path.join(out_dir, 'All-Dark-Cloud-Mods.zip')
        root = snap.settings['mods']
        with zipfile.ZipFile(everything + '.tmp', 'w', zipfile.ZIP_DEFLATED) as z:
            for rel in core.walk_files(root):
                if rel.split('/')[0] not in RELEASE_SKIP:
                    z.write(os.path.join(root, *rel.split('/')), rel)
        os.replace(everything + '.tmp', everything)
        out.append(everything)
    log(f'{len(out)} zip(s) of the mods at commit {head} -> {out_dir}')
    return out


def release_manager(mgr, out_dir, log=print):
    """The Mod Manager as committed: Dark-Cloud-Mod-Manager.zip, its files under ModManager/ and the launchers beside
    it (they start ModManager\\...)."""
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, 'Dark-Cloud-Mod-Manager.zip')
    with zipfile.ZipFile(io.BytesIO(_git(mgr.home, 'archive', '--format=zip', 'HEAD', binary=True))) as src, \
            zipfile.ZipFile(path + '.tmp', 'w', zipfile.ZIP_DEFLATED) as z:
        for info in src.infolist():
            if info.is_dir() or info.filename.startswith('.github/'):
                continue
            data = src.read(info)
            z.writestr('ModManager/' + info.filename, data)
            if info.filename.startswith('launchers/'):
                z.writestr(info.filename[len('launchers/'):], data)
    os.replace(path + '.tmp', path)
    log(f'Dark-Cloud-Mod-Manager.zip of commit {_git(mgr.home, "rev-parse", "--short", "HEAD").strip()} -> {out_dir}')
    return [path]


def upload_release(repo_dir, zips, notes, log=print):
    """A GitHub release of repo_dir's HEAD (gh must be signed in), tagged vYYYY.MM.DD (.2, .3... on the same day),
    made the latest: the download page's releases/latest/download/<zip> links then get these. -> its URL."""
    import shutil
    import subprocess
    gh = shutil.which('gh') or r'C:\Program Files\GitHub CLI\gh.exe'
    if not os.path.isfile(gh) and not shutil.which('gh'):
        raise core.PatchError('GitHub CLI (gh) not found - install it and run: gh auth login')
    if _git(repo_dir, 'status', '-sb').splitlines()[0].find('ahead') >= 0:
        raise core.PatchError(f'{repo_dir} has commits that are not pushed yet - push them first')
    tags = set(_git(repo_dir, 'ls-remote', '--tags', 'origin').split())
    tag = 'v' + datetime.date.today().strftime('%Y.%m.%d')
    n = 1
    while f'refs/tags/{tag if n == 1 else f"{tag}.{n}"}' in tags:
        n += 1
    tag = tag if n == 1 else f'{tag}.{n}'
    head = _git(repo_dir, 'rev-parse', 'HEAD').strip()
    r = subprocess.run([gh, 'release', 'create', tag, '--target', head, '--latest', '--title', tag, '--notes', notes,
                        *zips], cwd=repo_dir, capture_output=True, text=True)
    if r.returncode != 0:
        raise core.PatchError(f'gh release create: {r.stderr.strip()}')
    log(r.stdout.strip())
    return r.stdout.strip()


def release_notes(repo_dir):
    """The commit subjects since the last release tag (or the last 20)."""
    try:
        _git(repo_dir, 'fetch', '-q', '--tags')  # releases made on GitHub tag there
    except core.PatchError:
        pass
    try:
        last = _git(repo_dir, 'describe', '--tags', '--abbrev=0', 'HEAD').strip()
        span = [f'{last}..HEAD']
    except core.PatchError:
        span = ['-20']
    subjects = _git(repo_dir, 'log', '--format=- %s', *span).strip()
    return subjects or '- (no changes since the last release)'


# ---------------------------------------------------------------- source edits -> a mod's patch

def _base_zip(mgr):
    return os.path.join(mgr.home, '.source_base.zip')


def _source_files(chronicle):
    out = []
    for root in SOURCE_ROOTS:
        p = os.path.join(chronicle, *root.split('/'))
        if os.path.isfile(p):
            out.append(root)
        elif os.path.isdir(p):
            out += [f'{root}/{r}' for r in core.walk_files(p) if r.lower().endswith(SOURCE_EXT)]
    return out


def _in_source(rel):
    """Whether _source_files would list rel (so the snapshot has it if it existed then)."""
    return any(rel == r or rel.startswith(r + '/') and rel.lower().endswith(SOURCE_EXT) for r in SOURCE_ROOTS)


def clean_source(mgr, rel):
    """The file as it is with no code mod applied (None if it does not exist then)."""
    info = mgr.state['touched'].get(rel)
    if info is not None:
        if not info['existed']:
            return None
        p = os.path.join(mgr.pristine, *rel.split('/'))
    else:
        zp = _base_zip(mgr)
        if os.path.isfile(zp):
            with zipfile.ZipFile(zp) as z:
                try:
                    return z.read(rel).decode('utf-8', 'surrogateescape')
                except KeyError:
                    if _in_source(rel):  # the snapshot holds every source file: it is new since (made by hand)
                        return None
        p = mgr._src(rel)  # outside the source the snapshot covers: the file as it is
    if not os.path.isfile(p):
        return None
    with open(p, encoding='utf-8', errors='surrogateescape', newline='') as f:
        return f.read()


def snapshot_source(mgr):
    """Remember the source as it is with no code mod (call after apply_code): what "your edits" are compared with."""
    files = _source_files(mgr.chronicle)
    with zipfile.ZipFile(_base_zip(mgr) + '.tmp', 'w', zipfile.ZIP_DEFLATED) as z:
        for rel in files:
            text = clean_source_from_disk(mgr, rel)
            if text is not None:
                z.writestr(rel, text.encode('utf-8', 'surrogateescape'))
        for rel, info in mgr.state['touched'].items():  # files the mods changed: their originals
            if info['existed'] and rel not in files:
                z.write(os.path.join(mgr.pristine, *rel.split('/')), rel)
    os.replace(_base_zip(mgr) + '.tmp', _base_zip(mgr))
    return len(files)


def clean_source_from_disk(mgr, rel):
    info = mgr.state['touched'].get(rel)
    if info is not None and not info['existed']:
        return None
    p = os.path.join(mgr.pristine, *rel.split('/')) if info is not None else mgr._src(rel)
    if not os.path.isfile(p):
        return None
    with open(p, encoding='utf-8', errors='surrogateescape', newline='') as f:
        return f.read()


_CLEAN = object()


def _expected(mgr, rel, text=_CLEAN):
    """The file as the Mod Manager last left it: the original plus the enabled code mods, from their own files.
    Given `text`, the mods go on that instead of the original (PatchError if one doesn't fit)."""
    if text is _CLEAN:
        text = clean_source(mgr, rel)
    mods = mgr.enabled_mods()
    enabled = {m.id for m in mods}

    def put(text, pf):
        with open(pf, encoding='utf-8', errors='surrogateescape') as f:
            for old, new, hunks in core.parse_patch(f.read()):
                o, n = core.strip_prefix(old), core.strip_prefix(new)
                if (n or o) == rel:
                    text = None if n is None else core.apply_hunks('' if o is None else (text or ''), hunks, rel)
        return text
    for m in mods:
        if rel in m.source_files():
            with open(os.path.join(m.source_dir, *rel.split('/')), encoding='utf-8', errors='surrogateescape',
                      newline='') as f:
                text = f.read()
        for pf in m.patch_files():
            text = put(text, pf)
    for m in mods:  # compatibility patches go on last, as apply_code puts them
        for _, pf in m.compat_patches(enabled):
            text = put(text, pf)
    return text


def changed_sources(mgr):
    """[rel] of source files that differ from what the Mod Manager left: edits made by hand."""
    mgr.reload_state(('touched', 'code_sig'))  # another window or dcmod run may have built since mgr loaded
    if not os.path.isfile(_base_zip(mgr)):
        raise core.PatchError('no snapshot of the source yet - press Build once, then make your edits')
    if mgr.state.get('code_sig') != mgr.code_signature():
        raise core.PatchError('the enabled code mods changed since the last build - press Build first, then edit')
    with zipfile.ZipFile(_base_zip(mgr)) as z:
        known = set(z.namelist())
    out = []
    lf = lambda s: s if s is None else s.replace('\r\n', '\n')  # noqa: E731  a patch cannot carry line endings
    for rel in sorted(set(_source_files(mgr.chronicle)) | known | set(mgr.state['touched'])):
        if lf(core.read_text(mgr._src(rel))) != lf(_expected(mgr, rel)):
            out.append(rel)
    return out


def _diff(rel, before, after):
    a = (before or '').replace('\r\n', '\n').splitlines(keepends=True)
    b = (after or '').replace('\r\n', '\n').splitlines(keepends=True)
    for lines in (a, b):
        if lines and not lines[-1].endswith('\n'):
            lines[-1] += '\n'
    return ''.join(difflib.unified_diff(a, b, 'a/' + rel if before is not None else '/dev/null',
                                        'b/' + rel if after is not None else '/dev/null', n=3))


def capture_edits(mgr, mod, files=None):
    """Turn hand edits in the Chronicle source into a patch in mod/patches. The edits stay in the source if the mod
    is on (it now owns them); if it is off they are taken out again until it is turned on."""
    with mgr.source_lock(f'making a patch for {mod.name}'):
        return _capture_edits(mgr, mod, files)


def _capture_edits(mgr, mod, files):
    mgr.reload_state(('touched', 'code_sig'))
    files = changed_sources(mgr) if files is None else files
    if not files:
        raise core.PatchError('no edits found: the source is exactly what the Mod Manager left')
    text, used_by = [], set()
    for rel in files:
        p = mgr._src(rel)
        now = None
        if os.path.isfile(p):
            with open(p, encoding='utf-8', errors='surrogateescape', newline='') as f:
                now = f.read()
        before = _expected(mgr, rel)
        text.append(_diff(rel, before, now))
        for m in mgr.enabled_mods():
            if m.id != mod.id and (rel in m.source_files() or any(
                    rel in open(pf, encoding='utf-8', errors='surrogateescape').read() for pf in m.patch_files())):
                used_by.add(m.id)
    os.makedirs(mod.patch_dir, exist_ok=True)
    stamp = 'zz-edits-' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')  # sorts after the mod's own patches, in time order
    path, n = os.path.join(mod.patch_dir, stamp + '.patch'), 1
    while os.path.exists(path):
        n += 1
        path = os.path.join(mod.patch_dir, f'{stamp}-{n}.patch')
    with open(path, 'w', encoding='utf-8', errors='surrogateescape', newline='\n') as f:
        f.write(''.join(text))
    if used_by:  # the patch was made on top of those mods' changes
        meta = meta_of(mod) or {'name': mod.name, 'version': '1.0'}
        meta['requires'] = sorted(set(_names(meta, 'requires')) | used_by)
        with open(os.path.join(mod.folder, 'mod.json'), 'w', encoding='utf-8') as f:
            json.dump(meta, f, indent=2)
    on = mod.id in mgr.state['enabled']
    for rel in files:
        if on:  # bookkeeping: the file as it is now is what the enabled mods produce
            if rel not in mgr.state['touched']:  # its original is the snapshot, not the edited file on disk
                clean = clean_source(mgr, rel)
                mgr.state['touched'][rel] = {'existed': clean is not None, 'after': None}
                if clean is not None:
                    b = os.path.join(mgr.pristine, *rel.split('/'))
                    os.makedirs(os.path.dirname(b), exist_ok=True)
                    with open(b, 'w', encoding='utf-8', errors='surrogateescape', newline='') as f:
                        f.write(clean)
            mgr._keep_applied(rel)
        else:  # put the source back; the edits come back when the mod is turned on
            before = _expected(mgr, rel)
            p = mgr._src(rel)
            if before is None:
                if os.path.isfile(p):
                    os.remove(p)
            else:
                with open(p, 'w', encoding='utf-8', errors='surrogateescape', newline='') as f:
                    f.write(before)
    if on:
        mgr.state['code_sig'] = mgr.code_signature()
    mgr.save()
    return path, sorted(used_by)


# ---------------------------------------------------------------- the game's log

LOG_DIR = 'logs'
PROBLEM = re.compile(r'error|fail|cannot|can\'t|could not|missing|invalid|unsafe|skipped|crash|assert|exception',
                     re.IGNORECASE)
PATHISH = re.compile(r'[\w./\\-]+\.(?:png|json|scn|pak|pac|bin|img|tm2|snd|gltf|mds|chr|dat)\b', re.IGNORECASE)


def log_path(mgr, latest=True):
    d = os.path.join(mgr.run_dir, LOG_DIR)
    os.makedirs(d, exist_ok=True)
    if latest:
        return os.path.join(d, 'latest.log')
    return os.path.join(d, 'game-' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S') + '.log')


def explain_log(mgr, text):
    """[(line number, line, [mod names whose files it names])] for the lines that look like problems."""
    owners = {}
    for m in mgr.enabled_mods():
        for rel in m.data_files() + [f'gameplay/{r}' for r in m.pack_files()] + m.pack_files():
            owners.setdefault(rel.lower(), []).append(m.name)
            owners.setdefault(rel.lower().rsplit('/', 1)[-1], []).append(m.name)
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        if not PROBLEM.search(line):
            continue
        who = []
        for p in PATHISH.findall(line):
            p = p.replace('\\', '/').lower()
            for key in (p, p.rsplit('/', 1)[-1]):
                for name in owners.get(key, []):
                    if name not in who:
                        who.append(name)
        out.append((i, line, who))
    return out


# ---------------------------------------------------------------- self-check

def _self_check():
    import tempfile
    # a hand edit round-trips through a patch
    before = 'int a;\nint b;\nint c;\nint d;\n'
    after = 'int a;\nint b2;\nint c;\nint d;\nint e;\n'
    parsed = core.parse_patch(_diff('port/src/x.cpp', before, after))
    assert core.apply_hunks(before, parsed[0][2], 'x') == after
    assert core.apply_hunks(before.replace('\n', '\r\n'), parsed[0][2], 'x') == after.replace('\n', '\r\n')
    new_file = core.parse_patch(_diff('port/src/new.cpp', None, 'x\n'))
    assert core.strip_prefix(new_file[0][0]) is None and core.apply_hunks('', new_file[0][2], 'n') == 'x\n'
    with tempfile.TemporaryDirectory() as t:  # grass.json: a typo'd field and a text number are caught
        g, said = os.path.join(t, 'grass.json'), []
        with open(g, 'w') as f:
            json.dump({'textures': {'e01b01': {'hieght': 5, 'spacing': '1'}, 'e02b04': {'off': True}}}, f)
        _check_grass(g, lambda level, text: said.append(level))
        assert said == [WARN, ERROR], said
        with open(g, 'w') as f:  # layers and motes: a bad shape, a bad colour, a bad mote type; the rest fine
            json.dump({'textures': {'e01b01': [{'height': 5}, {'shape': 'tulips', 'colour': [1, 2], 'heads': [[1, 1, 1]]}]},
                       'motes': {'e01b01': [{'type': 'snow'}, {'type': 'pollen', 'count': 10, 'colours': [[255, 250, 220]]}],
                                 'e02b01': {'off': True}}}, f)
        said.clear()
        _check_grass(g, lambda level, text: said.append(level))
        assert said == [ERROR, ERROR, ERROR], said

    with tempfile.TemporaryDirectory() as t:  # the source lock: a second user waits for the first; re-entrant
        import threading
        import time
        first, second, said = core.Manager(t, log=lambda *a: None), core.Manager(t, log=lambda *a: None), []
        held = threading.Event()

        def hold():
            with first.source_lock('test'), first.source_lock('inner'):
                held.set()
                time.sleep(1.2)
                said.append('first done')
        th = threading.Thread(target=hold)
        th.start()
        held.wait()
        with second.source_lock('test'):
            said.append('second in')
        th.join()
        assert said == ['first done', 'second in'], said

    with tempfile.TemporaryDirectory() as t:  # test_mods: two mods changing the same line clash only together
        mgr = core.Manager(os.path.join(t, 'MM'), log=lambda *a: None)
        mgr.settings['mods'] = os.path.join(t, 'mods')
        src = os.path.join(t, 'src')
        os.makedirs(os.path.join(src, 'port', 'src'))
        with open(os.path.join(src, 'port', 'src', 'x.cpp'), 'w', newline='') as f:
            f.write(before)
        for mid, line in (('P', 'int b_p;'), ('Q', 'int b_q;')):
            os.makedirs(os.path.join(t, 'mods', mid, 'patches'))
            with open(os.path.join(t, 'mods', mid, 'patches', 'p.patch'), 'w', newline='') as f:
                f.write(_diff('port/src/x.cpp', before, before.replace('int b;', line)))
        said = []
        assert test_mods(mgr, src, log=said.append) == 1, said
        assert said[0].startswith('FAIL every code mod') and 'Q / p.patch' in said[1], said
        assert said[2:] == ['ok   P alone (1 mod(s))', 'ok   Q alone (1 mod(s))'], said  # "all but P" is Q alone

    with tempfile.TemporaryDirectory() as t:
        home = os.path.join(t, 'ModManager')
        os.makedirs(home)
        mods = os.path.join(t, 'mods')
        chron = os.path.join(t, 'Chronicle')
        data = os.path.join(chron, 'port', 'run', 'data', 'textures')
        os.makedirs(data)
        open(os.path.join(chron, 'build.bat'), 'w').close()
        os.makedirs(os.path.join(chron, 'port', 'src'))
        with open(os.path.join(chron, 'port', 'src', 'x.cpp'), 'w', newline='') as f:
            f.write(before)

        def png(path, w, h):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'wb') as f:
                f.write(b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>II', w, h) + b'\x08\x06\0\0\0')
        png(os.path.join(data, 'a.png'), 64, 32)
        mgr = core.Manager(home, log=lambda s: None)
        mgr.settings.update(chronicle=chron, mods=mods)
        os.makedirs(mods, exist_ok=True)
        a = os.path.join(mods, 'A')
        png(os.path.join(a, 'data', 'textures', 'a.png'), 256, 128)
        json.dump({'name': 'A', 'version': '1', 'requires': ['B']}, open(os.path.join(a, 'mod.json'), 'w'))
        b = os.path.join(mods, 'B')
        png(os.path.join(b, 'data', 'textures', 'a.png'), 100, 32)
        json.dump({'name': 'B', 'version': '1', 'incompatible': ['C']}, open(os.path.join(b, 'mod.json'), 'w'))
        os.makedirs(os.path.join(mods, 'C'))
        ms = {m.id: m for m in mgr.mods()}
        ca = check_mod(mgr, ms['A'])
        assert any(lv == WARN and 'HD Texture Loader' in m for lv, m in ca), ca  # 4x: needs the HD loader
        assert not any(lv == ERROR for lv, _ in ca), ca
        assert any(lv == ERROR and '100x32' in m for lv, m in check_mod(mgr, ms['B']))
        mgr.state['enabled'] = ['A', 'C', 'B']
        probs = order_problems(mgr)
        assert any('below "B"' in m for _, _, m in probs) and any('together with "C"' in m for _, _, m in probs), probs
        assert sorted_order(mgr).index('B') < sorted_order(mgr).index('A')
        try:
            pack_mod(mgr, ms['B'], os.path.join(t, 'b.zip'))
            raise AssertionError('packed a broken mod')
        except core.PatchError:
            pass
        assert pack_mod(mgr, ms['A'], os.path.join(t, 'a.zip')) == 2
        assert sorted(zipfile.ZipFile(os.path.join(t, 'a.zip')).namelist()) == ['A/data/textures/a.png', 'A/mod.json']

        # scripts: compiled by Check Mod, an error names its line
        scr = os.path.join(mods, 'C', 'data', 'dun', 'x.stb.dcs')
        os.makedirs(os.path.dirname(scr))
        with open(scr, 'w') as f:
            f.write('script monster;\nmain = main;\nfunc main() {\n    v0 = 1;\n}\n')
        cc = check_mod(mgr, ms['C'])
        assert any(lv == ERROR and 'line 4' in m for lv, m in cc), cc
        assert any(lv == WARN and 'nothing runs this script' in m for lv, m in cc), cc
        assert any('1 script(s)' in m for lv, m in cc if m.startswith('Does')), cc
        os.remove(scr)

        # source edits -> patch in mod C (off): the source goes back; on: it stays and the manager agrees
        mgr.state['enabled'] = []
        mgr.apply_code(force=True)
        snapshot_source(mgr)
        src = os.path.join(chron, 'port', 'src', 'x.cpp')
        with open(src, 'w', newline='') as f:
            f.write(after)
        assert changed_sources(mgr) == ['port/src/x.cpp']
        path, _ = capture_edits(mgr, mgr.mods()[2])
        assert open(src, newline='').read() == before and os.path.isfile(path)
        mgr.state['enabled'] = ['C']
        assert mgr.apply_code() is True and open(src, newline='').read() == after
        assert changed_sources(mgr) == []
        with open(src, 'a', newline='') as f:
            f.write('int f;\n')
        path2, _ = capture_edits(mgr, [m for m in mgr.mods() if m.id == 'C'][0])
        assert mgr.apply_code() is False  # the manager already agrees with the source
        assert mgr.apply_code(force=True) is True and open(src, newline='').read() == after + 'int f;\n'

        # capture into the enabled mod C a file no mod touched yet (its original stays the snapshot's, not the edited
        # file), then a hand edit away from C's change: the next build keeps both, once each; restore keeps the edit
        y = os.path.join(chron, 'port', 'src', 'y.cpp')
        ys = [f'int y{i};\n' for i in range(12)]
        modded = ys[:2] + ['int mod;\n'] + ys[2:]
        hand = modded[:10] + ['int hand;\n'] + modded[10:]

        def put(lines):
            with open(y, 'w', newline='') as f:
                f.write(''.join(lines))
        put(ys)
        mgr.apply_code(force=True)
        put(modded)
        capture_edits(mgr, [m for m in mgr.mods() if m.id == 'C'][0], ['port/src/y.cpp'])
        assert mgr.apply_code(force=True) is True and open(y, newline='').read() == ''.join(modded)
        put(hand)
        assert mgr.hand_edited() == ['port/src/y.cpp']
        assert mgr.apply_code(force=True) is True and open(y, newline='').read() == ''.join(hand)
        mgr.restore_source()
        assert open(y, newline='').read() == ''.join(ys[:9] + ['int hand;\n'] + ys[9:])

        # a new source file made by hand is an edit too (the snapshot does not have it); a file outside it is not
        mgr.apply_code(force=True)
        z, notes = (os.path.join(chron, 'port', 'src', n) for n in ('z.cpp', 'notes.md'))
        for p in (z, notes):
            with open(p, 'w') as f:
                f.write('int z;\n')
        assert changed_sources(mgr) == ['port/src/z.cpp'], changed_sources(mgr)
        capture_edits(mgr, [m for m in mgr.mods() if m.id == 'C'][0])
        assert changed_sources(mgr) == []
        mgr.restore_source()
        assert not os.path.exists(z) and os.path.isfile(notes)
        assert mgr.apply_code(force=True) is True and open(z).read() == 'int z;\n'

        # an old window saving later does not put back old build records; an overwritten record is not a hand edit
        old = core.Manager(home, log=lambda s: None)
        old.settings.update(chronicle=chron, mods=mods)
        put(hand + ['int tail;\n'])  # so this build's records differ from the ones the old window holds
        mgr.apply_code(force=True)
        old.state['content_sig'] = ['x']
        old.save()
        assert core.Manager(home, log=lambda s: None).state['touched'] == mgr.state['touched']
        mgr.state['touched']['port/src/y.cpp']['after'] = '0' * 40
        mgr.save()
        assert mgr.hand_edited() == []
        assert mgr.apply_code(force=True) is True and open(y, newline='').read() == ''.join(hand + ['int tail;\n'])

        # a source file another program holds (EINVAL on write) is tried again; if it stays held, the restore is half
        # done and the next build finishes it, instead of taking the files already put back for hand edits
        files = [os.path.join(chron, 'port', 'src', n) for n in ('x.cpp', 'y.cpp', 'z.cpp')]
        mgr.restore_source()
        orig = [core.read_text(p) for p in files]
        mgr.apply_code(force=True)
        modded_now = [core.read_text(p) for p in files]
        real_copy, waits, held = core.shutil.copyfile, core.RETRY_WAITS, []

        def held_copy(src_, dst, times):
            if os.path.normcase(dst) == os.path.normcase(y) and len(held) < times:
                held.append(dst)
                raise OSError(22, 'Invalid argument', dst)
            return real_copy(src_, dst)
        core.RETRY_WAITS = (0, 0)
        try:
            core.shutil.copyfile = lambda s, d: held_copy(s, d, 1)
            mgr.restore_source()
            assert held and [core.read_text(p) for p in files] == orig and mgr.state['touched'] == {}
            mgr.apply_code(force=True)
            held.clear()
            core.shutil.copyfile = lambda s, d: held_copy(s, d, 99)
            try:
                mgr.restore_source()
                raise AssertionError('a held file was written')
            except OSError:
                pass
        finally:
            core.shutil.copyfile, core.RETRY_WAITS = real_copy, waits
        later = core.Manager(home, log=lambda s: None)
        later.settings.update(chronicle=chron, mods=mods)
        t = later.state['touched']  # x.cpp went back before y.cpp failed; z.cpp (a file C adds) is still to remove
        assert later.state['code_sig'] is None and sorted(t) == ['port/src/y.cpp', 'port/src/z.cpp'], t
        assert t['port/src/y.cpp']['after'] is None
        assert later.hand_edited() == [], later.hand_edited()
        assert later.apply_code() is True and [core.read_text(p) for p in files] == modded_now
        later.restore_source()
        assert [core.read_text(p) for p in files] == orig
        mgr.reload_state()

        # the log
        mgr.state['enabled'] = ['A']
        found = explain_log(mgr, 'ok\ntexture: baked asset resolution failed for textures/a.png: dimensions differ\n')
        assert found == [(2, found[0][1], ['A'])], found
    print('modkit self-check ok')


if __name__ == '__main__':
    _self_check()
