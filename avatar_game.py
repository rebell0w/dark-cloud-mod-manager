"""Puts a finished avatar (avatars/<name>.glb, written by the Avatar Creator) into the game. No Blender needed.

  py avatar_game.py <avatar name> person    a new person to place in the towns (the Avatars mod)
  py avatar_game.py <avatar name> outfit    Toan can wear the look while playing (the Avatars mod)
  py avatar_game.py <avatar name> remove    out of the Avatars mod again
  py avatar_game.py <avatar name> swap <character id>    in place of a character everywhere (the Model Swap mod)
  py avatar_game.py --check

A person is a copy of their body's own townsperson file (so they idle, walk and talk as that body does) under a new
name, with the avatar's mesh in it. An outfit is what Model Swap would write for Toan, kept in a folder of its own
(data/looks/<id>) that the game reads before the normal files while he wears it.
"""
import contextlib
import hashlib
import io
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile

import numpy as np
from PIL import Image

import avatarlib

FILL_IN = 'e12p08a'  # Carl: the townsperson whose file moves a body that has none (the opening's dancers...)


def fnv(text):
    h = 0xcbf29ce484222325
    for b in text.encode():
        h = (h ^ b) * 0x100000001b3 & 0xffffffffffffffff
    return f'{h:016x}'


def ident(name):
    """A file name for the avatar: a part a person can read, and one no other name has."""
    return (re.sub(r'[^a-z0-9]+', '', name.lower())[:12] or 'avatar') + fnv(name)[:4]


# ---- the .glb the Avatar Creator wrote ------------------------------------------------------------------------------
def read_glb(path):
    """(parts, joint names, parents, joint places, extras): a part has pos, nor, uv, the joint of each point and img."""
    raw = open(path, 'rb').read()
    n = struct.unpack_from('<I', raw, 12)[0]
    g, blob = json.loads(raw[20:20 + n]), raw[28 + n:]

    def acc(i):
        a = g['accessors'][i]
        v = g['bufferViews'][a['bufferView']]
        size = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}[a['type']]
        dt = {5126: np.float32, 5123: np.uint16, 5121: np.uint8}[a['componentType']]
        return np.frombuffer(blob, dt, a['count'] * size, v['byteOffset']).reshape(-1, size)
    parts = []
    for p in g['meshes'][0]['primitives']:
        a, v = p['attributes'], g['bufferViews'][g['images'][p['material']]['bufferView']]
        png = blob[v['byteOffset']:v['byteOffset'] + v['byteLength']]
        parts.append({'pos': acc(a['POSITION']).astype(float), 'nor': acc(a['NORMAL']).astype(float), 'uv': acc(a['TEXCOORD_0']).astype(float),
                      'J': acc(a['JOINTS_0']).astype(int), 'W': acc(a['WEIGHTS_0']).astype(float),
                      'node': acc(a['_NODE']).astype(int) if '_NODE' in a else None, 'w': acc(a['_WEIGHT']).astype(float) if '_WEIGHT' in a else None,
                      'img': np.asarray(Image.open(io.BytesIO(png)).convert('RGBA'))})
    joints = g['skins'][0]['joints']
    up = {c: i for i, x in enumerate(g['nodes']) for c in x.get('children', [])}
    at = []
    for j in joints:  # (parents come first)
        at.append(np.array(g['nodes'][j]['translation'], float) + (at[up[j]] if j in up else 0))
    return parts, [g['nodes'][j]['name'] for j in joints], [up.get(j, -1) for j in joints], np.array(at), g.get('extras') or {}


def pack(parts, size=1024):
    """One picture for every part: the piece of its own picture each part uses, side by side. (picture, uv of each part)"""
    pieces = []
    for p in parts:
        h, w = p['img'].shape[:2]
        tri = p['uv'].reshape(-1, 3, 2)
        uv = (tri - np.floor(tri.min(1, keepdims=True) + 1e-4)).reshape(-1, 2) * [w, h]  # (a picture that repeats: each triangle back to its first copy)
        edge = max(2, w // 64)
        lo, hi = np.floor(uv.min(0)).astype(int) - edge, np.ceil(uv.max(0)).astype(int) + edge
        pieces.append({'img': p['img'][np.arange(lo[1], hi[1]) % h][:, np.arange(lo[0], hi[0]) % w], 'uv': uv - lo})
    order = sorted(range(len(pieces)), key=lambda i: -pieces[i]['img'].shape[0])
    side = max(max(p['img'].shape[:2]) for p in pieces)
    while True:  # rows of pieces, tallest first, in the smallest square that takes them
        x = y = row = 0
        for i in order:
            h, w = pieces[i]['img'].shape[:2]
            if x + w > side:
                x, y, row = 0, y + row, 0
            pieces[i]['at'] = (x, y)
            x, row = x + w, max(row, h)
        if y + row <= side:
            break
        side = math.ceil(side * 1.06)
    sheet = np.zeros((side, side, 4), np.uint8)
    for p in pieces:
        (x, y), (h, w) = p['at'], p['img'].shape[:2]
        sheet[y:y + h, x:x + w] = p['img']
        p['uv'] = (p['uv'] + [x, y]) / side
    return Image.fromarray(sheet).resize((size, size), Image.LANCZOS), [p['uv'] for p in pieces]


def source(path, work):
    """The avatar as Model Swap's fitter takes a downloaded model (what its bl_extract.py gets out of Blender)."""
    parts, names, parents, heads, extras = read_glb(path)
    atlas, uv = pack(parts)
    stack = {k: np.concatenate([p[k] for p in parts]) for k in ('pos', 'nor', 'J', 'W')}
    weights = np.zeros((len(stack['pos']), len(names)), np.float32)
    for k in range(4):
        np.add.at(weights, (np.arange(len(weights)), stack['J'][:, k]), stack['W'][:, k])
    tails = heads.copy()
    for i, up in enumerate(parents):
        kids = [c for c, u in enumerate(parents) if u == i]
        tails[i] = heads[kids[0]] if kids else heads[i] + (heads[i] - heads[up]) * .5
    uv = np.concatenate(uv)
    np.savez(os.path.join(work, 'source.npz'), points=stack['pos'], normals=stack['nor'], uv=np.c_[uv[:, 0], 1 - uv[:, 1]],
             triangles=np.arange(len(uv)).reshape(-1, 3), weights=weights, heads=heads, tails=tails)
    with open(os.path.join(work, 'source.json'), 'w') as f:
        json.dump({'bones': names, 'parents': parents, 'deform': [True] * len(names), 'source': path}, f)
    atlas.convert('RGB').save(os.path.join(work, 'color.png'))
    atlas.getchannel('A').save(os.path.join(work, 'alpha.png'))
    return parts, extras


# ---- the townsperson file a body moves with ---------------------------------------------------------------------------
def members(raw):
    """{name: (offset, size)} of the files in a .chr."""
    out, o = {}, 0
    while o + 80 <= len(raw) and raw[o]:
        off, size, step = struct.unpack_from('<3I', raw, o + 64)
        out[raw[o:o + 64].split(b'\0')[0].decode('ascii', 'replace')] = (o + off, size)
        if step == 0:
            break
        o += step
    return out


def motions(cfg):
    """(idle, walk, talk) by the notes the makers left beside each motion's keys, None for one it lacks."""
    keys = [m[1] for m in re.finditer(r'^[ \t]*KEY[ \t]+[-\d.]+[ \t]*,[ \t]*[-\d.]+[ \t]*,[ \t]*[-\d.]+[ \t]*,?(.*)', cfg, re.M)]
    return [next((i for i, k in enumerate(keys) if re.search(w, k)), None) for w in ('立|待', '歩', '会話')]


def town_file(fit, data, copies):
    """(path without .chr, picture file, motions) of the copy best at living in a town; None when none has its own picture."""
    best = []
    for rel, si in copies:
        path = os.path.join(data, rel[:-5] + '.chr')
        if si or not os.path.isfile(path):
            continue
        raw = open(path, 'rb').read()
        inside = members(raw)
        cfg = next((raw[o:o + n].decode('shift_jis', 'replace') for m, (o, n) in inside.items() if m.endswith('.cfg')), '')
        idle, walk, talk = motions(cfg)
        pictures = re.findall(r'^[ \t]*IMG[ \t]+\d+[ \t]*,[ \t]*"(.*?)"', cfg, re.M)
        if idle is None or not pictures:
            continue
        material = fit.Target(data, rel, si).main_material[0]
        img = next((p for p in pictures if p in inside and material in entries(raw, inside[p][0])), None)
        if img:
            best.append(((walk is None) + (talk is None), len(raw), rel[:-5], img, (idle, idle if walk is None else walk, idle if talk is None else talk)))
    return min(best)[2:] if best else None


def entries(raw, o):
    """{texture name: where that name stands} in the picture file at o."""
    return {raw[o + 16 + i * 48:o + 48 + i * 48].split(b'\0')[0].decode('ascii', 'replace'): o + 16 + i * 48
            for i in range(struct.unpack_from('<I', raw, o + 4)[0])}


def copy_body(swap, fit, data, dest, src, img, name, texture):
    """The townsperson src as avatars/<name> in dest, drawing with one texture of its own. Returns its models.json lines."""
    put = lambda rel, blob: swap.put_bytes(blob, os.path.join(dest, rel))
    js = lambda doc: json.dumps(doc, separators=(',', ':'), ensure_ascii=False).encode()
    folder, stem = os.path.split(src)
    material, picture = fit.Target(data, src + '.gltf', 0).main_material
    raw = bytearray(open(os.path.join(data, src + '.chr'), 'rb').read())
    for member, (o, _) in members(raw).items():  # its other textures are not loaded: a town has room for few
        if member.endswith('.img'):
            for entry, at in entries(raw, o).items():
                raw[at:at + 32] = (texture if member == img and entry == material else '').encode().ljust(32, b'\0')
    put(f'avatars/{name}.chr', bytes(raw))
    for ext in ('.game.json', '.gltf.bin'):
        put(f'avatars/{name}{ext}', open(os.path.join(data, src + ext), 'rb').read())
    with open(os.path.join(data, src + '.gltf'), encoding='utf-8') as f:
        g = json.load(f)
    g['buffers'][0]['uri'] = name + '.gltf.bin'
    for m in g['materials']:
        if fit.game_name(m['name']) == material:
            m['name'] = texture
    for im in g['images']:
        im['uri'] = f'../textures/avatars/{name}.png'
    put(f'avatars/{name}.gltf', js(g))
    put(f'textures/avatars/{name}.png', open(os.path.join(data, picture), 'rb').read())  # the avatar's goes over it (compose)
    leaf = os.path.basename(img)[:-4]
    with open(os.path.join(data, 'textures', folder, f'{stem}-{leaf}_img-{fnv(f"{src}.chr/{img}".lower())}.json'), encoding='utf-8') as f:
        doc = json.load(f)
    for e in doc['entries']:
        e['name'] = texture if e['name'] == material else ''
        e['pictures'] = [{'levels': [f'{name}.png']}]
    put(f'textures/avatars/{name}-{leaf}_img-{fnv(f"avatars/{name}.chr/{img}".lower())}.json', js(doc))
    with open(os.path.join(data, 'models.json'), encoding='utf-8') as f:
        index = json.load(f)
    return {k.replace(src + '.chr/', f'avatars/{name}.chr/'): dict(v, bundle=f'avatars/{name}.gltf') for k, v in index.items() if k.startswith(src + '.chr/')}


def exact(fit, data, parts, extras, copies_of, t):
    """The avatar on its own body's file t: every point keeps the joints it has in the creator."""
    rel, si = copies_of
    b, k, low = fit.Target(data, rel, si), np.array(extras['k']), extras['low']
    here = {}
    for i in t.model:
        here.setdefault(t.names[i], i)
    P = np.concatenate([p['pos'] for p in parts]) / k + [0, low, 0]
    N = np.concatenate([p['nor'] for p in parts])
    node, w = np.concatenate([p['node'] for p in parts]), np.concatenate([p['w'] for p in parts])
    to, moved, turned = {}, np.zeros_like(P), np.zeros_like(N)
    for n in np.unique(node[w > 0]):
        a = int(n)
        while a in b.parent and b.names.get(a) not in here:
            a = b.parent[a]
        to[int(n)] = here.get(b.names.get(a), t.joints[0])
        M = t.W[to[int(n)]] @ np.linalg.inv(b.W[a])
        share = (w * (node == n)).sum(1)[:, None]
        moved += share * (P @ M[:3, :3].T + M[:3, 3])
        turned += share * (N @ np.linalg.inv(M[:3, :3]))
    total = np.maximum(w.sum(1)[:, None], 1e-9)
    joints = list(t.joints) + sorted(set(to.values()) - set(t.joints))
    W = np.zeros((len(P), len(joints)))
    for n, j in to.items():
        W[:, joints.index(j)] += (w * (node == n)).sum(1)
    J, W = fit.top4(W)
    return {'kind': 'skinned', 'points': moved / total, 'normals': fit.unit_rows(turned), 'joints': joints, 'JT': J.astype(np.uint16), 'WT': W.astype(np.float32)}


# ---- the Avatars mod's data ---------------------------------------------------------------------------------------------
class Game:
    def __init__(self, data, mods):
        self.data, self.mods = data, mods
        self.catalog, self.fit = avatarlib.tools(mods)
        import model_swap
        self.swap = model_swap
        self.out = os.path.join(mods, 'Avatars', 'data')
        self.list = os.path.join(self.out, 'avatars', 'avatars.json')

    def known(self):
        return listed(self.mods)

    def write(self, avatars):
        self.swap.put_bytes(json.dumps({'avatars': avatars}, indent=1, ensure_ascii=False).encode(), self.list)

    def add(self, name, **what):
        with open(avatarlib.avatar_file(name, '.json'), encoding='utf-8') as f:
            lines = [s for s in json.load(f).get('lines', []) if s.strip()]
        rest = self.known()
        mine = next((a for a in rest if a['name'] == name), {'id': ident(name), 'name': name})
        self.write([a for a in rest if a['name'] != name] + [{**mine, 'lines': lines, **what}])

    def person(self, name, work):
        fit, aid = self.fit, ident(name)
        parts, extras = source(avatarlib.avatar_file(name, '.glb'), work)
        if not extras or parts[0]['node'] is None:
            raise SystemExit('this avatar was saved by an older Avatar Creator: open it there and save it again')
        models = {m['id']: m for m in self.catalog.load(self.data)}
        body = extras['body']
        own = town_file(fit, self.data, models[body]['copies'])
        src, img, (idle, walk, talk) = own or town_file(fit, self.data, models[FILL_IN]['copies'])
        if not own:
            print('That outfit has no motions for walking about a town: they will move like Carl.')
        stage = os.path.join(work, 'stage')  # made aside: the running game reads the mod's data
        index = copy_body(self.swap, fit, self.data, stage, src, img, aid, 'av' + aid)
        t = fit.Target(stage, f'avatars/{aid}.gltf', 0)
        s, meta, atlas = self.swap.load_source(work)
        if own:
            mesh = {**exact(fit, self.data, parts, extras, self.catalog.primary_copy(models[body]['copies']), t), 'uv': s['uv'], 'triangles': s['triangles']}
        else:
            mesh, _ = fit.fit(s, meta, t)
        w, meshes, show, skin, keep = fit.mesh_data(mesh, t)
        with self.into(os.path.join(work, 'swaps'), stage):
            self.swap.save_swap({'id': aid, 'name': name, 'copies': [[t.rel, 0]], 'material': t.main_material[0], 'show': show, 'keep': keep}, w, meshes, skin, atlas)
            self.swap.compose(stage)
        os.remove(os.path.join(stage, 'model_swap.json'))
        self.swap.put_bytes(json.dumps(index, separators=(',', ':')).encode(), os.path.join(stage, f'avatar_{aid}.models.json'))
        self.move(stage)
        self.add(name, file=f'avatars/{aid}.chr', scale=extras['scale'] if own else [1, 1, 1], idle=idle, walk=walk, talk=talk)
        print(f'{name} is in the game: press F7 in a town to give them a place to live.')

    def outfit(self, name, work):
        aid = ident(name)
        source(avatarlib.avatar_file(name, '.glb'), work)
        stage = os.path.join(work, 'stage')
        look = os.path.join(stage, 'looks', aid)
        toan = next(p['id'] for p in avatarlib.cast(self.data, self.mods) if p['name'] == 'Toan')
        with self.into(os.path.join(work, 'swaps'), look):
            self.replace(name, toan, work)
        os.remove(os.path.join(look, 'model_swap.json'))
        old = os.path.join(self.out, 'looks', aid)
        if os.path.isdir(old):
            shutil.rmtree(old)
        self.move(stage)
        self.add(name, outfit=True)
        print(f'Toan can wear {name}: press F7 in a town.')

    def replace(self, name, target, work):
        """Model Swap with the avatar already read."""
        swap = self.swap
        swap.extract = lambda model: shutil.copytree(work, tempfile.mkdtemp(prefix='avatar_'), dirs_exist_ok=True, ignore=shutil.ignore_patterns('stage', 'swaps'))
        with contextlib.redirect_stdout(io.StringIO()) as said:
            swap.swap(avatarlib.avatar_file(name, '.glb'), [target], {'fit': 'auto', 'turn': 0.0, 'size': 1.0, 'force': True, 'only': False, 'preview': None}, self.data)
        return said.getvalue()

    def remove(self, name):
        aid = ident(name)
        self.write([a for a in self.known() if a['name'] != name])
        for path in [os.path.join(self.out, 'looks', aid), os.path.join(self.out, f'avatar_{aid}.models.json')] + [
                os.path.join(self.out, d, f) for d in ('avatars', 'textures/avatars') if os.path.isdir(os.path.join(self.out, d))
                for f in os.listdir(os.path.join(self.out, d)) if re.split(r'[.-]', f)[0] == aid or f == f'swap_{aid}.bin']:
            shutil.rmtree(path) if os.path.isdir(path) else os.path.exists(path) and os.remove(path)
        print(f'{name} is out of the game.')

    @contextlib.contextmanager
    def into(self, swaps, out):
        """Model Swap writing somewhere other than its own mod."""
        s = self.swap
        was = s.SWAPS, s.DATA, s.MANIFEST
        s.SWAPS, s.DATA, s.MANIFEST = swaps, out, os.path.join(out, 'model_swap.json')
        try:
            yield
        finally:
            s.SWAPS, s.DATA, s.MANIFEST = was

    def move(self, stage):
        one = {}  # a look has the same mesh and picture in many folders: one file on the disk
        for root, _, files in os.walk(stage):
            for f in files:
                path = os.path.join(root, f)
                dest = os.path.join(self.out, os.path.relpath(path, stage))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with open(path, 'rb') as h:
                    key = hashlib.sha1(h.read()).digest()
                if os.path.exists(dest + '.new'):
                    os.remove(dest + '.new')
                os.link(one[key], dest + '.new') if key in one else shutil.copyfile(path, dest + '.new')
                os.replace(dest + '.new', dest)  # (never written in place: the game's data folder hard-links these)
                one.setdefault(key, dest)


def listed(mods):
    """The avatars the Avatars mod has now."""
    try:
        with open(os.path.join(mods, 'Avatars', 'data', 'avatars', 'avatars.json'), encoding='utf-8') as f:
            return json.load(f)['avatars']
    except (OSError, ValueError, KeyError):
        return []


def check():
    rng = np.random.default_rng(1)
    parts = [{'img': rng.integers(0, 255, (h, w, 4), np.uint8), 'uv': rng.uniform(-2, 2, (30, 1, 2)).repeat(3, 1).reshape(-1, 2) + rng.uniform(0, .4, (90, 2))}
             for w, h in ((64, 32), (128, 128), (16, 64))]
    side = 1024
    sheet, uv = pack(parts, side)
    assert all((0 <= u).all() and (u <= 1).all() for u in uv)
    flat = [{'img': np.full((32, 32, 4), c, np.uint8), 'uv': rng.uniform(-1, 1.5, (30, 2))} for c in (40, 120, 250)]
    sheet, uv = pack(flat, side)  # every point still lands on its own part's picture
    for p, u in zip(flat, uv):
        x, y = np.clip((u * side).astype(int), 0, side - 1).T
        assert (np.abs(np.asarray(sheet)[y, x].astype(int) - int(p['img'][0, 0, 0])) < 6).all()
    assert motions('KEY 1, 2, 0.1, //立ち 0\nKEY 3,4,.3, //走り 1\nKEY 3,4,.3, //歩き 2\nKEY 5,6,.1,//会話 3') == [0, 2, 3]
    assert motions('KEY 1, 2, 0.1, //会話') == [None, None, 0]
    assert ident('Bob!') != ident('Bob') and re.fullmatch('[a-z0-9]+', ident('Ünï ☺'))
    print('check: ok')


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    if sys.argv[1:] == ['--check']:
        return check()
    name, what = sys.argv[1:3]
    with open(os.path.join(avatarlib.HERE, 'settings.json'), encoding='utf-8') as f:
        s = json.load(f)
    game = Game(os.path.join(s['chronicle'], 'port', 'run', 'data'), s['mods'])
    if what == 'remove':
        return game.remove(name)
    with tempfile.TemporaryDirectory(prefix='avatar_') as work:
        if what == 'swap':
            source(avatarlib.avatar_file(name, '.glb'), work)
            print(game.replace(name, sys.argv[3], work))
        else:
            {'person': game.person, 'outfit': game.outfit}[what](name, work)


if __name__ == '__main__':
    main()
