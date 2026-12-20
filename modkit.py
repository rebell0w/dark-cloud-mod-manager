"""Mod author tools on top of the Mod Manager core (no GUI): check a mod, dependencies and load order, pack a mod to
share, turn edits made in the Chronicle source into a mod's patch, and read the game's log.

mod.json (every key optional except name):
  name, version, author, description
  id            the mod's folder name, so a renamed folder is noticed (others find the mod by that name)
  requires      ["Other Mod", ...]   mods that must be on (turned on with this one; load before it)
  optional      ["Other Mod", ...]   mods it does more with when they are on (patches/with/<Other Mod>/ counts by itself)
  load_after    ["Other Mod", ...]   if those are on, they load before this one
  incompatible  ["Other Mod", ...]   must not be on together with this one
  versions      {"Other Mod": ">=0.7, <1"}   which versions of a required or optional mod fit
  services      ["added_models", ...]   engine additions it uses that the Mod Manager brings (ModManager/services)
  chronicle     "9418a55"            the Chronicle commit its code is made for (or a list)
  multiplayer   "client" only you see it, friends need nothing; "all" every player needs it (the co-op build carries
                it); "host" only the host's copy counts; "none" single player only
  save          {"keeps": what it stores and where, "off": what happens to a save when the mod is turned off,
                 "warn": true if that deserves a warning first}
  tags          [fix, qol, graphics, gameplay, world, tool, creation-kit, example]: what the built-in profiles pick by
  url           where the mod comes from
Names are the mod's folder names, as the Mod Manager lists them.
"""
import contextlib
import datetime
import difflib
import functools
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
             'id': str, 'optional': list, 'versions': dict, 'services': list, 'chronicle': (str, list),
             'multiplayer': str, 'save': str, 'tags': list,
             'coop': (bool, list)}  # dccoop.py: true, or the names of its own patches that fit Dark Cloud Co-op as they are
SKIP_IN_PACK = ('_off', '__pycache__', '.git', '.dcck')
PLAYERS = {'client': 'only you see it; friends need not have it',
           'picture': 'changes only the picture, but is in the co-op program, which is the same for everyone',
           'all': 'changes the game: every player needs it', 'host': 'only the host\'s copy counts',
           'none': 'single player only'}
TAGS = ('fix', 'qol', 'graphics', 'gameplay', 'world', 'tool', 'creation-kit', 'example')
SOURCE_ROOTS = ('port/src', 'port/include', 'ps2', 'tools', 'port/CMakeLists.txt', 'CMakeLists.txt')
SOURCE_EXT = ('.c', '.cc', '.cpp', '.h', '.hpp', '.inl', '.txt', '.cmake', '.json', '.glsl', '.vert', '.frag', '.py')


def meta_of(mod):
    return mod.meta


_names = core.names


# ---------------------------------------------------------------- dependencies and load order

def _chronicle(mgr):
    """The Chronicle commit this Mod Manager builds on."""
    try:
        return _json(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'base', 'base.json'))['chronicle']['commit']
    except (OSError, ValueError, KeyError, TypeError):
        return ''


def order_problems(mgr):
    """[(level, mod name, message)] for the enabled set: what is missing, off, of the wrong version or cannot be together."""
    mods = {m.id: m for m in mgr.mods()}
    on = set(mgr.state['enabled'])
    place = {mid: i for i, mid in enumerate(mods)}
    commit = _chronicle(mgr)
    out = []
    for mid, mod in mods.items():
        if mid not in on:
            continue
        meta, name = mod.meta, mod.name

        def version(other, level, how):
            want = mod.wants_version(other)
            try:
                if not core.version_ok(mods[other].version, want):
                    out.append((level, name, f'{how} "{other}" {want}, and {mods[other].version or "one without a version"} '
                                             'is installed - update ' + ('it' if level == ERROR else 'it to have them work together')))
            except ValueError as e:
                out.append((ERROR, name, f'mod.json: "versions" for "{other}": {e}'))
        if mod.broken:
            out.append((ERROR, name, f'mod.json cannot be read: {mod.broken}'))
        for req in _names(meta, 'requires'):
            if req not in mods:
                out.append((ERROR, name, f'needs the mod "{req}", which is not installed'))
            elif req not in on:
                out.append((ERROR, name, f'needs "{req}" to be on'))
            else:
                version(req, ERROR, 'needs')
        for other in mod.integrates():
            if other in on and other not in _names(meta, 'requires'):
                version(other, WARN, 'works with')
        for after in _names(meta, 'requires') + _names(meta, 'load_after'):
            if after in on and place[after] > place[mid]:   # the list is kept sorted: only a circle can do this
                out.append((ERROR, name, f'and "{after}" each ask to load after the other (through "requires" / "load_after")'))
        for bad in _names(meta, 'incompatible'):
            if bad in on:
                out.append((ERROR, name, f'does not work together with "{bad}" - turn one of them off'))
        for service in _names(meta, 'services'):
            if not os.path.isfile(os.path.join(core.SERVICES, service + '.patch')):
                out.append((ERROR, name, f'needs the engine service "{service}", which this Mod Manager does not have - update it'))
        made_for = meta.get('chronicle') or []
        made_for = [made_for] if isinstance(made_for, str) else made_for
        if commit and made_for and not any(commit.startswith(str(c)) for c in made_for):
            out.append((ERROR, name, f'is made for Chronicle {", ".join(map(str, made_for))}; this is {commit[:7]}'))
    return out


def sorted_order(mgr):
    """The list with every requires / load_after satisfied (mods() keeps it so)."""
    return [m.id for m in mgr.mods()]


def shared_files(mgr):
    """[(level, winner, loser, how many, one of them)]: data files two turned-on mods both bring. Meant when the winner
    names the loser in "load_after" or "requires"; otherwise only the list's order decides, which is worth saying."""
    owners, text = {}, {}
    for m in mgr.enabled_mods():
        for rel, _ in m.content():
            owners.setdefault(rel.lower(), []).append(m)
        for rel in m.pack_files():
            owners.setdefault('datapack/' + rel.lower(), []).append(m)
        for lf in m.lang_files():
            try:
                ids = _json(os.path.join(m.lang_dir, lf))
            except (OSError, ValueError):
                continue
            for k, v in ids.items() if isinstance(ids, dict) else []:
                text.setdefault(f'text {lf[:-5]}/{k}', []).append((m, v))
    owners.update({k: [m for m, _ in v] for k, v in text.items() if len({str(x) for _, x in v}) > 1})
    pairs = {}
    for rel, ms in owners.items():
        for loser in ms[:-1]:
            pairs.setdefault((ms[-1].id, loser.id), []).append(rel)
    mods = {m.id: m for m in mgr.mods()}
    out = []
    for (w, l), rels in sorted(pairs.items()):
        meant = l in _names(mods[w].meta, 'load_after') + _names(mods[w].meta, 'requires')
        out.append((INFO if meant else WARN, w, l, len(rels), min(rels)))
    return out


def check_selection(mgr, log=None):
    """Everything about the turned-on mods as a set: [(level, mod name, message)]. The code mods are put together in
    memory exactly as a build does; nothing on disk changes."""
    out = order_problems(mgr)
    mgr.reload_state(core.Manager.CODE_KEYS)
    _, problems = apply_in_memory(mgr.enabled_mods(), lambda rel: clean_source(mgr, rel))
    out += [(ERROR, p.split(' / ')[0], 'does not fit on the others: ' + p) for p in problems]
    mods = {m.id: m for m in mgr.mods()}
    for level, w, l, n, one in shared_files(mgr):
        out.append((level, mods[w].name, f'replaces {n} file(s) "{mods[l].name}" brings too (e.g. {one})' +
                    ('' if level == INFO else ': the one lower in the list wins')))
    return out


def describe(mgr, mod):
    """[lines] on how a mod stands with the others: what it needs, works with, shares, saves, and who needs it in co-op."""
    mods = {m.id: m for m in mgr.mods()}
    on = {m.id for m in mgr.enabled_mods()}

    def state(i):
        if i not in mods:
            return 'not installed'
        try:
            fits = core.version_ok(mods[i].version, mod.wants_version(i))
        except ValueError:
            fits = True
        return ('on' if i in on else 'off') + ('' if fits else f', but {mod.wants_version(i)} is wanted and this is {mods[i].version}')
    needs = _names(mod.meta, 'requires')
    out = ['Needs: ' + (', '.join(f'{i} ({state(i)})' for i in needs) if needs else 'nothing else, it works on its own')]
    extra = [i for i in mod.integrates() if i not in needs]
    if extra:
        out.append('Works together with, when both are on: ' + ', '.join(f'{i} ({state(i)})' for i in extra))
    users = mgr.needed_by(mod.id)
    if users:
        out.append('Needed by: ' + ', '.join(users))
    bad = _names(mod.meta, 'incompatible')
    if bad:
        out.append('Cannot be on with: ' + ', '.join(bad))
    if mod.kind != 'Empty':
        out.append('In co-op: ' + PLAYERS.get(mod.meta.get('multiplayer'), 'not said by the mod'))
    if mod.meta.get('save'):
        out.append('Saves: ' + str(mod.meta['save']))
    for level, w, l, n, one in shared_files(mgr) if mod.id in on else []:
        if mod.id in (w, l):
            out.append(f'Shares {n} file(s) with {l if w == mod.id else w}: {w} wins' +
                       (', as it asks to' if level == INFO else f' because it is lower in the list (e.g. {one})'))
    return out


# ---------------------------------------------------------------- profiles

# name: (what it is for, the tags it takes; None: every mod that can be on together, 'coop': those fit for co-op)
BUILT_IN = {
    'Vanilla': ('the game as it was, no mods', ()),
    'Vanilla+': ('bug fixes and conveniences', ('fix', 'qol')),
    'Remastered': ('graphics only', ('fix', 'graphics')),
    'Expanded': ('more to do, the original look', ('fix', 'qol', 'gameplay')),
    'Open World': ('one land joining the towns, with the graphics that suit it', ('fix', 'qol', 'graphics', 'world')),
    'Multiplayer': ('everything that works in co-op', 'coop'),
    'Complete': ('everything that works together', None),
}


def _profile_path(mgr):
    return os.path.join(mgr.home, 'profiles.json')


def own_profiles(mgr):
    """The player's own: {name: {"enabled": [...], "order": [...]}}."""
    try:
        doc = _json(_profile_path(mgr))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in doc.items() if isinstance(v, dict) and isinstance(v.get('enabled'), list)} if isinstance(doc, dict) else {}


def profile_mods(mgr, name):
    """(the mods profile `name` turns on, those it names that are not installed)."""
    mods = {m.id: m for m in mgr.mods()}
    own = own_profiles(mgr).get(name)
    if own is not None:
        ids = [i for i in own['enabled'] if isinstance(i, str)]
        return mgr.with_requirements(ids), sorted(set(ids) - set(mods))
    want = BUILT_IN[name][1]
    out = set()
    for mid, m in mods.items():
        tags = _names(m.meta, 'tags')
        if 'example' in tags or not (
                want is None or want == 'coop' and m.meta.get('multiplayer', 'none') != 'none' or want != 'coop' and set(tags) & set(want)):
            continue
        more = mgr.with_requirements([mid], mods)
        missing = any(r not in mods for i in more for r in _names(mods[i].meta, 'requires'))
        both = out | more
        if not missing and m.kind != 'Empty' and not any(b in both for i in both for b in _names(mods[i].meta, 'incompatible')):
            out = both
    return out, []


def current_profile(mgr):
    """The profile whose mods are the ones turned on, or ''."""
    on = {m.id for m in mgr.enabled_mods()}
    return next((n for n in [*own_profiles(mgr), *BUILT_IN] if profile_mods(mgr, n)[0] == on), '')


def use_profile(mgr, name):
    """Turns on exactly the profile's mods (and puts the list in its order). -> names of mods it wants that are not installed."""
    mgr.reload_state()
    ids, missing = profile_mods(mgr, name)
    order = own_profiles(mgr).get(name, {}).get('order')
    if isinstance(order, list):
        mgr.state['order'] = [i for i in order if isinstance(i, str)] + [i for i in mgr.state['order'] if i not in order]
    mgr.set_selection(ids)
    return missing


def save_profile(mgr, name, delete=False):
    """Keeps the mods that are on now, and the list's order, as the player's profile `name` (or takes it away)."""
    name = name.strip()
    if not name or name in BUILT_IN:
        raise core.PatchError(f'"{name}" is a built-in profile: pick another name' if name else 'a profile needs a name')
    doc = own_profiles(mgr)
    if delete:
        doc.pop(name, None)
    else:
        doc[name] = {'enabled': [m.id for m in mgr.enabled_mods()], 'order': [m.id for m in mgr.mods()]}
    with open(_profile_path(mgr) + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(doc, f, indent=1, ensure_ascii=False)
    os.replace(_profile_path(mgr) + '.tmp', _profile_path(mgr))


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


def _picture_sizes(doc_path):
    """{picture name: (w, h) of its first level} that a textures/*.json beside its PNGs describes."""
    out = {}
    for entry in _json(doc_path).get('entries', []):
        for picture in entry.get('pictures', []) if isinstance(entry, dict) else []:
            level = (picture.get('levels') or [None])[0] if isinstance(picture, dict) else None
            path = os.path.join(os.path.dirname(doc_path), *level.split('/')) if isinstance(level, str) else ''
            if os.path.isfile(path):
                out.setdefault(entry.get('name'), _png_size(path))
    return out


_PICTURE_DOC = re.compile(r'([A-Za-z0-9+]+_img)-[0-9a-f]{16}\.json$')


@functools.lru_cache(None)
def _game_pictures(base):
    """{an image file's name ("c04cat_img"): the game's textures/*.json for it}"""
    out = {}
    for rel in core.walk_files(os.path.join(base, 'textures')):
        m = _PICTURE_DOC.search(rel)
        if m:
            out.setdefault(m.group(1), []).append(os.path.join(base, 'textures', *rel.split('/')))
    return out


def bigger_pictures(base, mod):
    """New pictures of the mod (for its own models) that are bigger than the place the game has for them:
    without HD Texture Loader the game stops when it loads one."""
    out = []
    for rel in mod.data_files():
        m = _PICTURE_DOC.search(rel)
        if not m or not rel.startswith('textures/') or os.path.isfile(os.path.join(base, *rel.split('/'))):
            continue
        try:
            mine = _picture_sizes(os.path.join(mod.data_dir, *rel.split('/')))
            theirs = [_picture_sizes(p) for p in _game_pictures(base).get(m.group(1), [])]
        except (OSError, ValueError, AttributeError):
            continue
        for name, size in mine.items():
            game = {t[name] for t in theirs if t.get(name)}
            if size and game and size not in game:
                places = ' or '.join(f'{w}x{h}' for w, h in sorted(game))
                out.append(f'{rel}: {name} is {size[0]}x{size[1]}, the game has {places} for it')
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
                report(ERROR, f'mod.json: "{k}" should be ' + ('true or a list of patch names' if k == 'coop' else 'a ' + {
                    list: 'list of names', dict: 'JSON object'}.get(META_KEYS[k], 'text')))
        if meta and not meta.get('version'):
            report(WARN, 'mod.json: no "version" - players cannot tell an update from the old one')
        if meta.get('id', mod.id) != mod.id:
            report(ERROR, f'mod.json: this is the mod "{meta["id"]}", so its folder must have that name (it is "{mod.id}"): '
                          'other mods find it by it')
        if meta.get('multiplayer') is None:
            report(WARN, f'mod.json: no "multiplayer" - say who needs it in co-op ({", ".join(PLAYERS)})')
        elif meta['multiplayer'] not in PLAYERS:
            report(ERROR, f'mod.json: "multiplayer" is one of {", ".join(PLAYERS)}')
        for t in _names(meta, 'tags'):
            if t not in TAGS:
                report(WARN, f'mod.json: no profile picks by the tag "{t}" ({", ".join(TAGS)})')
        for other, want in (meta.get('versions') if isinstance(meta.get('versions'), dict) else {}).items():
            try:
                core.version_ok('1', want if isinstance(want, str) else '?')
            except ValueError as e:
                report(ERROR, f'mod.json: "versions" for "{other}": {e}')
        for service in _names(meta, 'services'):
            if not os.path.isfile(os.path.join(core.SERVICES, service + '.patch')):
                report(ERROR, f'mod.json: there is no engine service "{service}" in {core.SERVICES}')
        if mod.has_code and not meta.get('chronicle'):
            report(WARN, f'mod.json: no "chronicle" - say which Chronicle its code is made for ("{_chronicle(mgr)[:7]}")')
    installed = {m.id for m in mgr.mods()}
    for key in ('requires', 'optional', 'load_after', 'incompatible'):
        for other in _names(meta, key):
            if other == mod.id:
                report(ERROR, f'mod.json: "{key}" names the mod itself')
            elif other not in installed and key == 'requires':
                report(WARN, f'mod.json: requires "{other}", which is not installed here')

    # data: files laid over the game's
    base = mgr.base_data
    data_files = mod.data_files()
    if any('/' not in r and r.lower().endswith('.models.json') for r in data_files) and 'added_models' not in _names(meta, 'services'):
        report(ERROR, 'data/*.models.json adds models, which the game reads only with "services": ["added_models"] in mod.json')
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
    bigger = bigger_pictures(base, mod) if 'HD Texture Loader' not in _names(meta, 'requires') else []
    if bigger:
        report(ERROR, f'{len(bigger)} picture(s) of its own are bigger than the game takes (data/{bigger[0]}): the game stops '
                      'when it loads one without the HD Texture Loader mod - add "requires": ["HD Texture Loader"] to mod.json')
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

    # code: put on the original source in memory as a build does: with what it requires, then with each other mod too
    mods = {m.id: m for m in mgr.mods()}
    if mod.has_code:
        cache = {}

        def read_base(rel):
            if rel not in cache:
                cache[rel] = clean_source(mgr, rel)
            return cache[rel]
        alone = mgr.with_requirements([mod.id])
        doubts = []
        _, problems = apply_in_memory([mods[i] for i in alone], read_base, doubts)
        for p in doubts:
            if p.startswith(mod.name + ' / '):
                report(ERROR, p)
        for p in problems:
            report(ERROR, f'{p} - ' + ('with only the mods it requires' if len(alone) > 1 else 'against the original source'))
        for other in mods.values() if not problems else []:
            both = mgr.with_requirements([mod.id, other.id])
            if other.has_code and other.id not in alone and not any(b in both for i in both for b in _names(mods[i].meta, 'incompatible')):
                for p in apply_in_memory([mods[i] for i in both], read_base)[1]:
                    report(ERROR, f'together with {other.name}: {p}')
    with_dir = os.path.join(mod.patch_dir, 'with')
    for other in sorted(os.listdir(with_dir)) if os.path.isdir(with_dir) else []:
        if other not in installed:
            report(INFO, f'patches/with/{other}: that mod is not installed, so it is skipped')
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
    """[(label, [mods])] worth trying: every code mod together, each alone, all but each one, every two and the built-in
    profiles - with whatever they require, and never two that are incompatible."""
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
    for name in BUILT_IN:
        add(f'the profile {name}', profile_mods(mgr, name)[0])
    for i, a in enumerate(mods):
        for b in mods[i + 1:]:
            add(f'{a.name} + {b.name}', closure({a.id, b.id}))
    return sets


def apply_in_memory(mods, read_base, doubts=None):
    """Puts the mods (and the services they use) on the original source the way a build does, without touching the
    disk. -> ({rel: text}, [problems]). doubts: see core.apply_hunks."""
    files, problems = {}, []

    def get(rel):
        if rel not in files:
            files[rel] = read_base(rel)
        return files[rel]
    for m, what, f, rel in core.code_steps(mods):
        if what == 'source':
            files[rel] = core.read_text(f)
            continue
        who = f'{m.name} / {os.path.relpath(f, m.patch_dir)}' if m else f'Shared service / {os.path.basename(f)}'
        try:
            parsed = core.parse_patch(core.read_text(f) or '')
        except core.PatchError as e:
            problems.append(f'{who}: {e}')
            continue
        if not parsed:
            problems.append(f'{who}: has no changes in it')
        for old, new, hunks in parsed:
            o, n = core.strip_prefix(old), core.strip_prefix(new)
            rel = n or o
            if n is None:
                files[rel] = None
                continue
            text = '' if o is None else get(rel)
            if text is None:
                problems.append(f'{who} / {rel}: file not found in the source')
                continue
            try:
                files[rel] = core.apply_hunks(text, hunks, f'{who} / {rel}', doubts)
            except core.PatchError as e:
                problems.append(str(e))
    return files, problems


def test_mods(mgr, base=None, log=print):
    """Tries every set from mod_sets in memory; nothing on disk changes. `base`: a folder with the original Chronicle
    source (as Setup_Chronicle.bat makes it); default: this machine's. -> how many sets do not go on."""
    if base:
        read_base = lambda rel: core.read_text(os.path.join(base, *rel.split('/')))  # noqa: E731
    else:
        mgr.reload_state(('touched', 'code_sig'))
        read_base = lambda rel: clean_source(mgr, rel)  # noqa: E731
    read_base = functools.lru_cache(None)(read_base)
    bad = pairs = 0
    for label, mods in mod_sets(mgr):
        _, problems = apply_in_memory(mods, read_base)
        if ' + ' in label and not problems:
            pairs += 1                       # (hundreds: only counted)
        else:
            log(f'{"ok  " if not problems else "FAIL"} {label} ({len(mods)} mod(s))')
        for p in problems:
            log(f'       {p}')
        bad += bool(problems)
    if pairs:
        log(f'ok   {pairs} pairs of mods')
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
    for _, what, f, to in core.code_steps(mgr.enabled_mods()):
        if what == 'source':
            text = core.read_text(f) if to == rel else text
            continue
        for old, new, hunks in core.parse_patch(core.read_text(f)):
            o, n = core.strip_prefix(old), core.strip_prefix(new)
            if (n or o) == rel:
                text = None if n is None else core.apply_hunks('' if o is None else (text or ''), hunks, rel)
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
    if used_by:  # the patch was made on top of those mods' changes: needed only if it does not go on without them
        meta = meta_of(mod) or {'name': mod.name, 'version': '1.0'}
        mods = {m.id: m for m in mgr.mods()}
        own = mgr.with_requirements([mod.id])
        needed = {u for u in used_by - own if apply_in_memory(
            [mods[i] for i in (own | mgr.with_requirements(used_by)) if u not in mgr.with_requirements([i])],
            lambda rel: clean_source(mgr, rel))[1]}
        if needed:
            meta['requires'] = sorted(set(_names(meta, 'requires')) | needed)
        if used_by - needed - own:
            meta['load_after'] = sorted(set(_names(meta, 'load_after')) | (used_by - needed - own))
        used_by = needed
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

_ERROR_AT = re.compile(r'((?:port|tools)[\\/][^:\n]*?\.(?:cpp|cc|c|hpp|h|inl|glsl|vert|frag|comp)):(\d+)(?::\d+)?: (?:fatal )?error: (.*)|'
                       r'(?:lld|ld)[^\n]*?error: (?:undefined symbol|duplicate symbol): ([^\n]+)')


def blame_errors(mgr, text):
    """['file:line: what the compiler says   <- the mods that wrote that line (or else change that file)'] of a build's output."""
    mods = [m for m in mgr.enabled_mods() if m.has_code]
    owns, adds = {}, {}                      # file -> mods that change it; (file, line of text) -> mods that add it
    for m in mods:
        for rel in m.source_files():
            owns.setdefault(rel, []).append(m.name)
        for pf in m.patch_files() + [p for _, p in m.compat_patches({x.id: x for x in mods})]:
            for old, new, hunks in core.parse_patch(core.read_text(pf) or ''):
                rel = core.strip_prefix(new)
                if rel and m.name not in owns.setdefault(rel, []):
                    owns[rel].append(m.name)
                for tag, line in (x for _, body in hunks for x in body):
                    if tag == '+' and line.strip():
                        adds.setdefault((rel, line.strip()), set()).add(m.name)
    out = []
    for at in _ERROR_AT.finditer(text):
        rel = (at.group(1) or '').replace('\\', '/')
        if rel:
            lines = (core.read_text(mgr._src(rel)) or '').splitlines()
            n = int(at.group(2))
            who = sorted(adds.get((rel, lines[n - 1].strip()), ())) if 0 < n <= len(lines) else []
            said = f'{rel}:{n}: {at.group(3).strip()}'
            who = who or owns.get(rel, [])
        else:
            said = at.group(4).strip()
            word = re.findall(r'\w+', said.split('(')[0])[-1:]
            said = 'not found, or there twice: ' + said
            who = [m.name for m in mods if word and any(re.search(rf'\b{word[0]}\b', core.read_text(f) or '') for f in
                   m.patch_files() + [os.path.join(m.source_dir, r) for r in m.source_files()])]
        line = said + (f'   <- {", ".join(who)}' if who else '')
        if line not in out:
            out.append(line)
    return out


def blame_build(mgr, since):
    """blame_errors of the build that began at time `since`, from the build's own log; [] when it left none."""
    log = os.path.join(os.path.dirname(mgr.exe), 'build.log')
    if not os.path.isfile(log) or os.path.getmtime(log) < since - 2:
        return []
    with open(log, encoding='utf-8', errors='replace') as f:
        return blame_errors(mgr, f.read())[:12]


def _check_rules():
    """Requirements, versions, order, profiles, a broken build, kept settings: on small made-up mods."""
    import tempfile
    ok = core.version_ok
    assert ok('0.7.6', '>=0.7') and not ok('0.7.6', '>=0.7, <0.7.6') and ok('1', '=1.0') and ok('', '') and not ok('', '>=1')
    line = [f'int l{i};\n' for i in range(40)]
    with tempfile.TemporaryDirectory() as t:
        mgr = core.Manager(os.path.join(t, 'MM'), log=lambda *a: None) if os.makedirs(os.path.join(t, 'MM')) is None else None
        chron = os.path.join(t, 'Chronicle')
        mgr.settings.update(chronicle=chron, mods=os.path.join(t, 'mods'))
        for d in ('port/src', 'port/run/data', f'port/build/{core.CONFIG}'):
            os.makedirs(os.path.join(chron, *d.split('/')))
        src, exe = os.path.join(chron, 'port', 'src', 'x.cpp'), mgr.exe

        def write(p, text):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w', newline='') as f:
                f.write(text)
        write(os.path.join(chron, 'build.bat'), '')
        write(src, ''.join(line))
        write(os.path.join(chron, 'port', 'run', 'data', 'pic.txt'), 'game')

        def mod(mid, at=None, text='', data=None, **meta):
            d = os.path.join(t, 'mods', mid)
            write(os.path.join(d, 'mod.json'), json.dumps({'name': mid, 'version': '1.0', **meta}))
            if at is not None:
                write(os.path.join(d, 'patches', 'p.patch'), _diff('port/src/x.cpp', ''.join(line), ''.join(line[:at] + [text + '\n'] + line[at:])))
            if data:
                write(os.path.join(d, 'data', 'pic.txt'), data)
        mod('Zoo', 10, 'int zoo;', tags=['fix'], multiplayer='all')
        mod('App', 20, 'int app;', data='app', requires=['Zoo'], versions={'Zoo': '>=1'}, tags=['gameplay'])
        mod('Old', 30, 'int old;', requires=['Zoo'], versions={'Zoo': '>=2'})
        mod('Pic', data='pic', tags=['graphics'], multiplayer='client')
        # on brings what it needs, off takes what needs it
        assert mgr.set_enabled('App', True) == ['Zoo'] and not order_problems(mgr)
        assert mgr.set_enabled('Zoo', False) == ['App'] and mgr.state['enabled'] == []
        # a version that does not fit stops the build before anything is written
        mgr.set_enabled('Old', True)
        try:
            mgr.apply_code()
            raise AssertionError('built with a requirement of the wrong version')
        except core.PatchError as e:
            assert 'Zoo' in str(e) and core.read_text(src) == ''.join(line)
        # the same mods give the same source whatever the list's order
        texts = set()
        for order in (['Zoo', 'App', 'Pic', 'Old'], ['Pic', 'App', 'Old', 'Zoo']):
            mgr.state['order'] = order
            mgr.set_selection({'Zoo', 'App', 'Pic'})
            mgr.apply_code()
            texts.add((core.read_text(src), tuple(m for m in mgr.code_signature() if '|' not in m)))
        assert len(texts) == 1, texts

        # a build that fails is not taken for a finished one; neither is another program in its place
        def building(code, text='x'):
            def run(args, cwd):
                write(os.path.join(os.path.dirname(exe), 'build.log'),
                      f'{chron}/port/src/x.cpp:12:1: error: no such thing\n' if code else '')
                if not code:
                    write(exe, text)
                return code
            return run
        assert mgr.needs_build()
        mgr.build(building(0))
        assert not mgr.needs_build() and not mgr.wrong_build()
        mgr.set_enabled('App', False)
        assert 'App is off now' in mgr.wrong_build()
        assert mgr.apply_code() is True
        try:
            mgr.build(building(1))
            raise AssertionError('a failed build passed')
        except core.PatchError as e:
            assert 'x.cpp:12' in str(e), e
        assert mgr.apply_code() is False and mgr.needs_build() and 'did not finish' in mgr.wrong_build()
        mgr.build(building(0, 'yy'))
        assert not mgr.needs_build()
        write(exe, 'someone else\'s')
        assert mgr.needs_build()
        assert 'Zoo' in blame_errors(mgr, f'D:/x/port/src/x.cpp:{11}:1: error: bad')[0]

        # profiles: exactly their mods; vanilla is the original source and data
        assert profile_mods(mgr, 'Vanilla')[0] == set() and profile_mods(mgr, 'Expanded')[0] == {'Zoo', 'App'}
        assert profile_mods(mgr, 'Multiplayer')[0] == {'Zoo', 'Pic'} and current_profile(mgr) == 'Remastered'
        mgr.set_selection({'Pic'})
        save_profile(mgr, 'Mine')
        for name in ('Expanded', 'Vanilla'):
            use_profile(mgr, name)
            mgr.apply_code()
            assert current_profile(mgr) == name and mgr.deploy_content() == (mgr.modded_data if name == 'Expanded' else mgr.base_data)
        assert core.read_text(src) == ''.join(line) and not mgr.state['touched']
        assert use_profile(mgr, 'Mine') == [] and mgr.state['enabled'] == ['Pic'] and current_profile(mgr) == 'Mine'
        assert core.read_text(os.path.join(mgr.deploy_content(), 'pic.txt')) == 'pic'
        assert core.read_text(os.path.join(mgr.base_data, 'pic.txt')) == 'game'
        mgr.set_selection({'Pic', 'App', 'Zoo'})
        assert [x[0] for x in shared_files(mgr)] == [WARN], shared_files(mgr)
        told = '\n'.join(describe(mgr, {m.id: m for m in mgr.mods()}['App']))
        assert 'Needs: Zoo (on)' in told and 'Shares 1 file(s) with Pic' in told, told

        # settings of a mod that is off come back; saves are copied before they are played with other mods
        save = os.path.join(mgr.run_dir, 'save')
        cfg = os.path.join(save, 'config.json')
        write(cfg, '{"video": {"width": 5, "mod_row": true}}')
        mgr._keep_settings(cfg)
        write(cfg, '{"video": {"width": 6}}')
        mgr._keep_settings(cfg)
        assert _json(cfg) == {'video': {'width': 6, 'mod_row': True}}, _json(cfg)
        write(os.path.join(save, 'saves', '1', 'save.dat'), 'progress')
        mgr._keep_saves(save)
        assert not os.path.isdir(os.path.join(mgr.run_dir, 'save_backups'))
        mgr.set_selection(set())
        mgr._keep_saves(save)
        kept = os.path.join(mgr.run_dir, 'save_backups')
        assert core.read_text(os.path.join(kept, os.listdir(kept)[0], 'saves', '1', 'save.dat')) == 'progress'


def _self_check():
    import tempfile
    import threading
    # a hand edit round-trips through a patch
    before = 'int a;\nint b;\nint c;\nint d;\n'
    after = 'int a;\nint b2;\nint c;\nint d;\nint e;\n'
    parsed = core.parse_patch(_diff('port/src/x.cpp', before, after))
    assert core.apply_hunks(before, parsed[0][2], 'x') == after
    assert core.apply_hunks(before.replace('\n', '\r\n'), parsed[0][2], 'x') == after.replace('\n', '\r\n')
    doubts = []                              # a change that fits in two places is told, not guessed at
    core.apply_hunks('a\nb\nc\na\nb\n', [(1, [(' ', 'a'), ('+', 'x'), (' ', 'b')])], 'x', doubts)
    core.apply_hunks(before, parsed[0][2], 'x', doubts)
    assert len(doubts) == 1 and 'line 4' in doubts[0], doubts
    new_file = core.parse_patch(_diff('port/src/new.cpp', None, 'x\n'))
    assert core.strip_prefix(new_file[0][0]) is None and core.apply_hunks('', new_file[0][2], 'n') == 'x\n'
    with tempfile.TemporaryDirectory() as t:  # a file a patch makes is not the game's own, though a past build noted it so
        class Home(core.Manager):
            chronicle = t

            def __init__(self):
                self.home, self.pristine, self.log = t, os.path.join(t, 'backup'), print
                self.state = {'touched': {'new.cpp': {'existed': True, 'after': None}}}
        with open(os.path.join(t, 'new.cpp'), 'w') as f:
            f.write('left behind\n')
        with open(os.path.join(t, 'p.patch'), 'w') as f:
            f.write('--- /dev/null\n+++ b/new.cpp\n@@ -0,0 +1,1 @@\n+mod\n')
        home = Home()
        home._apply_patch_file(type('M', (), {'name': 'm'}), os.path.join(t, 'p.patch'))
        assert home.state['touched']['new.cpp']['existed'] is False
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

    _check_rules()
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
        with open(os.path.join(a, 'mod.json'), 'w') as f:
            json.dump({'name': 'A', 'version': '1', 'requires': ['B']}, f)
        b = os.path.join(mods, 'B')
        png(os.path.join(b, 'data', 'textures', 'a.png'), 100, 32)
        with open(os.path.join(b, 'mod.json'), 'w') as f:
            json.dump({'name': 'B', 'version': '1', 'incompatible': ['C']}, f)
        os.makedirs(os.path.join(mods, 'C'))
        ms = {m.id: m for m in mgr.mods()}
        ca = check_mod(mgr, ms['A'])
        assert any(lv == WARN and 'HD Texture Loader' in m for lv, m in ca), ca  # 4x: needs the HD loader
        assert not any(lv == ERROR for lv, _ in ca), ca
        assert any(lv == ERROR and '100x32' in m for lv, m in check_mod(mgr, ms['B']))
        mgr.state['enabled'] = ['A', 'C', 'B']
        probs = order_problems(mgr)
        assert [m.id for m in mgr.mods()] == ['B', 'A', 'C'], mgr.state['order']  # A requires B: the list puts it below
        assert any('together with "C"' in m for _, _, m in probs), probs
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
    with tempfile.TemporaryDirectory() as d:     # saving while another program has the file open
        for n in ('settings.json', 'state.json'):
            with open(os.path.join(d, n), 'w') as f:
                f.write('{}')
        m = core.Manager(d, log=lambda s: None)
        reader = open(os.path.join(d, 'state.json'))
        threading.Timer(0.3, reader.close).start()
        m.state['order'] = ['X']
        m.save()
        with open(os.path.join(d, 'state.json'), encoding='utf-8') as f:
            assert json.load(f)['order'] == ['X']
    print('modkit self-check ok')


if __name__ == '__main__':
    _self_check()
