"""Texture mods: look through a texture mod's pictures next to the layer below (HD Textures) and the game's own, and
turn single textures off or back on.

One "texture" here is one picture as the player sees it: its level-0 PNG, its smaller mip levels (the game's texture
documents list them together), and byte-identical copies of it in other files (the game often keeps the same picture
in several places). Turning one off moves all its files from <mod>/data to <mod>/_off/data (nothing is deleted), so
the mod below it, or the game's own, shows there; turning it on moves them back. The Mod Manager redeploys at the
next Play because the mod's file list changed.
"""
import hashlib
import json
import os

from scenelib import TOWNS

DUNGEONS = {'d01': 'Divine Beast Cave', 'd02': 'Wise Owl Forest', 'd03': 'Shipwreck', 'd04': 'Sun & Moon Temple',
            'd05': 'Moon Sea', 'd06': 'Gallery of Time', 'd07': 'Demon Shaft'}
OFF = '_off'


def _walk(root):
    out = []
    for d, _, files in os.walk(root):
        for f in files:
            out.append(os.path.relpath(os.path.join(d, f), root).replace('\\', '/'))
    return out


def area_of(rel):
    """Where in the game a texture is, in words, for grouping."""
    parts = rel.split('/')
    name = parts[-1]
    if name[:3] in DUNGEONS and name[3:4].isalpha():
        return 'Dungeon - ' + DUNGEONS[name[:3]]
    if len(parts) > 2 and parts[1] == 'gedit':
        place = parts[2]
        if place in TOWNS:
            return TOWNS[place] + (' - interiors' if 'in' in parts[3:-1] else '')
        if place == 'system':
            return 'Menus & system'
        return 'Other scenes - ' + place
    if len(parts) > 1 and parts[1] == 'dun':
        return 'Dungeon - other'
    return 'Other (' + (parts[1] if len(parts) > 2 else 'textures') + ')'


def _levels(node, found):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == 'levels' and isinstance(value, list):
                found.append([v for v in value if isinstance(v, str)])
            else:
                _levels(value, found)
    elif isinstance(node, list):
        for value in node:
            _levels(value, found)
    return found


def _chains(data, folder, cache):
    """{png name: its mip chain (level 0 first)} from the texture documents of one data folder."""
    if folder not in cache:
        chains = {}
        d = os.path.join(data, *folder.split('/'))
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if not f.endswith('.json'):
                continue
            try:
                with open(os.path.join(d, f), encoding='utf-8') as fh:
                    doc = json.load(fh)
            except (OSError, ValueError):
                continue
            for levels in _levels(doc, []):
                for name in levels:
                    chains.setdefault(name, levels)
        cache[folder] = chains
    return cache[folder]


def _digest(path):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.digest()


def index(data, mod_dir):
    """The mod's textures: [{'key': level-0 path, 'area', 'files': [paths], 'on': bool}], sorted by area then key.
    Paths are data-relative ('textures/...')."""
    where = {}  # rel -> True (in data) / False (in _off/data)
    for root, on in ((os.path.join(mod_dir, OFF, 'data'), False), (os.path.join(mod_dir, 'data'), True)):
        for rel in _walk(root) if os.path.isdir(root) else []:
            if rel.startswith('textures/') and rel.lower().endswith('.png'):
                where[rel] = on
    cache, groups = {}, {}
    for rel in where:
        folder, name = rel.rsplit('/', 1)
        chain = _chains(data, folder, cache).get(name) or [name]
        groups.setdefault(f'{folder}/{chain[0]}', set()).add(rel)

    def path_of(rel):
        return os.path.join(mod_dir, *([] if where[rel] else [OFF]), 'data', *rel.split('/'))

    # copies: pictures whose level 0 is the same bytes are one texture (size first, so only look-alikes are hashed)
    by_size = {}
    for key in groups:
        if key in where:
            by_size.setdefault(os.path.getsize(path_of(key)), []).append(key)
    merged = {}
    for keys in by_size.values():
        if len(keys) > 1:
            by_hash = {}
            for key in sorted(keys):
                by_hash.setdefault(_digest(path_of(key)), []).append(key)
            for same in by_hash.values():
                for other in same[1:]:
                    merged[other] = same[0]
    places = dict.fromkeys(groups, 1)
    for other, first in merged.items():
        groups[first] |= groups.pop(other)
        places[first] += places.pop(other)

    out = []
    for key, files in groups.items():
        files = sorted(files)
        on = [where[f] for f in files]
        out.append({'key': key, 'area': area_of(key), 'files': files, 'places': places[key], 'on': all(on),
                    'mixed': len(set(on)) > 1})
    out.sort(key=lambda t: (t['area'], t['key']))
    return out


def set_on(mod_dir, texture, on):
    """Move every file of one texture into data (on) or _off/data (off). Never overwrites: refuses if both exist."""
    src_root = os.path.join(mod_dir, *([OFF] if on else []), 'data')
    dst_root = os.path.join(mod_dir, *([] if on else [OFF]), 'data')
    moves = []
    for rel in texture['files']:
        src, dst = os.path.join(src_root, *rel.split('/')), os.path.join(dst_root, *rel.split('/'))
        if os.path.isfile(src):
            if os.path.exists(dst):
                raise OSError(f'{rel} is in both data and {OFF}/data - sort it out by hand first')
            moves.append((src, dst))
    for src, dst in moves:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)
        try:
            os.removedirs(os.path.dirname(src))  # folders left empty (stops at the first one that is not)
        except OSError:
            pass
    texture['on'], texture['mixed'] = on, False
    return len(moves)


def copies_in_game(data, rel):
    """[rel] of the game's own textures that are the same picture as rel (byte for byte), rel first."""
    path = os.path.join(data, *rel.split('/'))
    size, me = os.path.getsize(path), None
    out = [rel]
    for root, _, files in os.walk(os.path.join(data, 'textures')):
        for f in files:
            p = os.path.join(root, f)
            if f.lower().endswith('.png') and p != path and os.path.getsize(p) == size:
                me = me or _digest(path)
                if _digest(p) == me:
                    out.append(os.path.relpath(p, data).replace(os.sep, '/'))
    return out


def replace_texture(data, mod_dir, rel, picture):
    """Put your own picture into the mod in place of the game's texture rel: every mip level made from it at the
    same scale, and the same for every copy of that picture in the game. The picture is fitted to exactly 1, 2, 4
    or 8 times the game's size (the sizes the game takes). Returns (scale, [written rels]). Needs Pillow."""
    from PIL import Image
    game = os.path.join(data, *rel.split('/'))
    with Image.open(game) as g:
        w, h = g.size
    img = Image.open(picture).convert('RGBA')
    scale = max((s for s in (8, 4, 2, 1) if w * s <= img.width * 1.25 and h * s <= img.height * 1.25), default=1)
    if img.size != (w * scale, h * scale):
        img = img.resize((w * scale, h * scale), Image.LANCZOS)
    cache, written = {}, []
    for copy in copies_in_game(data, rel):
        folder, name = copy.rsplit('/', 1)
        chain = _chains(data, folder, cache).get(name) or [name]
        for level, lv_name in enumerate(chain[chain.index(name):] if name in chain else [name]):
            size = (max(1, (w * scale) >> level), max(1, (h * scale) >> level))
            out = os.path.join(mod_dir, 'data', *folder.split('/'), lv_name)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            (img if level == 0 else img.resize(size, Image.LANCZOS)).save(out)
            written.append(f'{folder}/{lv_name}')
    return scale, written


def _self_check():
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        data, mod = os.path.join(t, 'data'), os.path.join(t, 'mod')
        for d in ('data/textures/gedit/e01', 'data/textures/dun/mpd_pack', 'mod/data/textures/gedit/e01',
                  'mod/data/textures/dun/mpd_pack'):
            os.makedirs(os.path.join(t, *d.split('/')))
        doc = {'entries': [{'pictures': [{'levels': ['a_0.png', 'a_1.png']}, {'levels': ['b_0.png']}]}]}
        json.dump(doc, open(os.path.join(data, 'textures', 'gedit', 'e01', 'a.json'), 'w'))
        json.dump({'entries': [{'pictures': [{'levels': ['d01b01_c_0.png']}]}]},
                  open(os.path.join(data, 'textures', 'dun', 'mpd_pack', 'c.json'), 'w'))
        for rel, body in (('gedit/e01/a_0.png', b'A' * 10), ('gedit/e01/a_1.png', b'a'), ('gedit/e01/b_0.png', b'B' * 10),
                          ('dun/mpd_pack/d01b01_c_0.png', b'A' * 10)):
            open(os.path.join(mod, 'data', 'textures', *rel.split('/')), 'wb').write(body)
        tex = index(data, mod)
        assert len(tex) == 2, tex  # a (+ its mip, + its copy c) and b (same size as a, different bytes)
        a = next(x for x in tex if len(x['files']) == 3)
        assert a['area'] == 'Dungeon - Divine Beast Cave' and a['on'] and a['places'] == 2, a
        assert set_on(mod, a, False) == 3
        assert os.path.isfile(os.path.join(mod, OFF, 'data', 'textures', 'gedit', 'e01', 'a_1.png'))
        again = index(data, mod)
        assert [x['on'] for x in again if len(x['files']) == 3] == [False], again
        set_on(mod, a, True)
        assert all(x['on'] for x in index(data, mod))
        assert area_of('textures/gedit/e01/in/i01h01/x.png') == 'Norune Village - interiors'
        try:
            from PIL import Image
        except ImportError:
            Image = None
        if Image:  # replacing: fitted to 4x, mip made, the copy in the dungeon folder too
            for d, n in (('gedit/e01', 'a'), ('dun/mpd_pack', 'd01b01_c')):
                Image.new('RGBA', (32, 16), (9, 9, 9, 255)).save(os.path.join(data, 'textures', *d.split('/'), n + '_0.png'))
            Image.new('RGBA', (16, 8)).save(os.path.join(data, 'textures', 'gedit', 'e01', 'a_1.png'))
            Image.new('RGB', (120, 70), (200, 10, 10)).save(os.path.join(t, 'mine.png'))
            mod2 = os.path.join(t, 'mod2')
            scale, wrote = replace_texture(data, mod2, 'textures/gedit/e01/a_0.png', os.path.join(t, 'mine.png'))
            assert scale == 4 and sorted(wrote) == ['textures/dun/mpd_pack/d01b01_c_0.png', 'textures/gedit/e01/a_0.png',
                                                    'textures/gedit/e01/a_1.png'], (scale, wrote)
            assert Image.open(os.path.join(mod2, 'data', 'textures', 'gedit', 'e01', 'a_1.png')).size == (64, 32)
    print('texlib self-check ok')


if __name__ == '__main__':
    _self_check()
