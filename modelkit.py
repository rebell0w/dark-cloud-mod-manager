"""Model mods: a 3D model drawn in place of the game's.

The game publishes every model as glTF next to the file it comes from (a room's furniture in
`gedit/.../i01h01m.scn.offset_5184.gltf`, a character in `chara/c01d.gltf`). A mod replaces objects of one of them
with `<that name minus .gltf>.mod.gltf` in its `data/` folder: each mesh of a node in it is drawn in place of the
game's mesh of the object with the same node name. Any shape, any number of triangles. Made by opening the
game's glTF in Blender, changing meshes, exporting glTF (.glb or .gltf); install() puts it in place under the
right name.

Rules (check() reports them): node names must be ones the game's glTF has; each primitive's material is named
after a game texture (Blender keeps the names it imported); transforms of the objects are not used, only the
mesh (keep Blender's "Apply transform" off). Collision stays the game's.

Characters: a skinned part (Toan's body, "skin") bends with the game's skeleton by its own weights; bones the game
hasn't (new names under one of its bones) move with the mod's animations. An animation named like one of the
game's ("run", "idle", ...: the names in the game's glTF) plays in its place. Keys at 30 a second, the game's.
"""
import json
import os
import re
import shutil
import struct

SUFFIX = '.mod.gltf'
ADD = '.add.json'  # objects a mod adds to a room/town file: <file>.scn.add.json (the engine's model_gltf.hpp)
_SCENE = re.compile(r'^(.+)\.offset_(\d+)\.gltf$')


def game_name(name):
    """Blender renames a repeated name "kao.001"; the game reads it as "kao" (as the engine does)."""
    name = name or ''
    head, dot, tail = name.rpartition('.')
    return head if dot and len(tail) == 3 and tail.isdigit() else name


def _read(path):
    """(json, bin bytes or None) of a .gltf or .glb."""
    with open(path, 'rb') as f:
        raw = f.read()
    if raw[:4] == b'glTF':
        at, doc, blob = 12, None, None
        while at + 8 <= len(raw):
            size, kind = struct.unpack_from('<II', raw, at)
            chunk = raw[at + 8:at + 8 + size]
            if kind == 0x4E4F534A:
                doc = json.loads(chunk.decode('utf-8'))
            elif kind == 0x004E4942:
                blob = chunk
            at += 8 + size
        if doc is None:
            raise ValueError('a .glb without its JSON part')
        return doc, blob
    return json.loads(raw.decode('utf-8')), None


def _matrix(node):
    """A node's transform as 16 numbers (column-major, as glTF writes a matrix)."""
    if 'matrix' in node:
        return [float(v) for v in node['matrix']]
    x, y, z, w = node.get('rotation', [0, 0, 0, 1])
    sx, sy, sz = node.get('scale', [1, 1, 1])
    tx, ty, tz = node.get('translation', [0, 0, 0])
    return [(1 - 2 * (y * y + z * z)) * sx, (2 * (x * y + z * w)) * sx, (2 * (x * z - y * w)) * sx, 0,
            (2 * (x * y - z * w)) * sy, (1 - 2 * (x * x + z * z)) * sy, (2 * (y * z + x * w)) * sy, 0,
            (2 * (x * z + y * w)) * sz, (2 * (y * z - x * w)) * sz, (1 - 2 * (x * x + y * y)) * sz, 0,
            tx, ty, tz, 1]


def _buffers(doc, blob, folder):
    """The bytes of each buffer: the .glb's own, or the files next to a .gltf (None where missing)."""
    out = []
    for i, buffer in enumerate(doc.get('buffers', [])):
        uri = buffer.get('uri')
        if uri is None:
            out.append(blob if i == 0 else None)
        elif uri.startswith('data:'):
            import base64
            out.append(base64.b64decode(uri.split(',', 1)[1]))
        else:
            try:
                with open(os.path.join(folder, *uri.split('/')), 'rb') as f:
                    out.append(f.read())
            except OSError:
                out.append(None)
    return out


def _points(doc, buffers, mesh):
    """The set of a mesh's vertex positions (rounded like the engine compares them), or None if unreadable."""
    points = set()
    try:
        for prim in doc['meshes'][mesh].get('primitives', []):
            acc = doc['accessors'][prim['attributes']['POSITION']]
            view = doc['bufferViews'][acc['bufferView']]
            data = buffers[view['buffer']]
            start = view.get('byteOffset', 0) + acc.get('byteOffset', 0)
            stride = view.get('byteStride', 12)
            for i in range(acc['count']):
                points.add(tuple(round(v * 1024) for v in struct.unpack_from('<3f', data, start + i * stride)))
    except (KeyError, IndexError, TypeError, struct.error):
        return None
    return points


def game_model(data, rel):
    """The game's own glTF a .mod.gltf (data-relative) replaces objects of."""
    return os.path.join(data, *(rel[:-len(SUFFIX)] + '.gltf').split('/'))


def in_mod(mod_dir):
    """Data-relative paths of the mod's model replacements (on, i.e. under data/)."""
    out = []
    root = os.path.join(mod_dir, 'data')
    for d, _, files in os.walk(root):
        for f in files:
            if f.endswith(SUFFIX):
                out.append(os.path.relpath(os.path.join(d, f), root).replace(os.sep, '/'))
    return sorted(out)


def published(data, folder_rel):
    """The game's glTF models in one data folder (data-relative), skipping mods' .mod.gltf."""
    d = os.path.join(data, *folder_rel.split('/'))
    return sorted(f'{folder_rel}/{f}' for f in os.listdir(d) if f.endswith('.gltf') and not f.endswith(SUFFIX)) \
        if os.path.isdir(d) else []


def install(data, mod_dir, game_rel, made):
    """Put a glTF made from the game's `game_rel` (.gltf or .glb, from Blender or anything) into the mod as its
    replacement. Returns the data-relative path written."""
    if not game_rel.endswith('.gltf') or game_rel.endswith(SUFFIX):
        raise ValueError(f'{game_rel} is not one of the game\'s models')
    rel = game_rel[:-len('.gltf')] + SUFFIX
    out = os.path.join(mod_dir, 'data', *rel.split('/'))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    doc, blob = _read(made)
    if blob is not None:  # a .glb works as it is
        shutil.copyfile(made, out)
        place_new(data, mod_dir, game_rel, doc)
        return rel
    # A .gltf: its buffers are copied next to it under names that go with the new name.
    for i, buffer in enumerate(doc.get('buffers', [])):
        uri = buffer.get('uri', '')
        if uri and not uri.startswith('data:'):
            name = os.path.basename(out) + ('.bin' if i == 0 else f'.{i}.bin')
            shutil.copyfile(os.path.join(os.path.dirname(made), *uri.split('/')), os.path.join(os.path.dirname(out), name))
            buffer['uri'] = name
    doc.pop('images', None)  # the game draws with its own textures; pictures Blender wrote along are not needed
    doc.pop('textures', None)
    for mat in doc.get('materials', []):
        pbr = mat.get('pbrMetallicRoughness', {})
        pbr.pop('baseColorTexture', None)
        for key in ('normalTexture', 'occlusionTexture', 'emissiveTexture'):
            mat.pop(key, None)
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(doc, f)
    place_new(data, mod_dir, game_rel, doc)
    return rel


def _mul(a, b):
    """a * b, both column-major 4x4 (16 numbers)."""
    return [sum(a[k * 4 + r] * b[c * 4 + k] for k in range(4)) for c in range(4) for r in range(4)]


def _world(doc):
    """Each node's transform in the scene (column-major), by node index."""
    nodes = doc.get('nodes', [])
    parent = {c: i for i, n in enumerate(nodes) for c in n.get('children', [])}
    out = {}

    def world(i):
        if i not in out:
            local = _matrix(nodes[i])
            out[i] = _mul(world(parent[i]), local) if i in parent else local
        return out[i]
    for i in range(len(nodes)):
        world(i)
    return out


def scene_objects(data, scn_rel, scene):
    """The objects of the scene at byte `scene` of a game file: [(name, has a model, parent index)], or None."""
    try:
        with open(os.path.join(data, *scn_rel.split('/')), 'rb') as f:
            b = f.read()
        count = struct.unpack_from('<I', b, scene + 8)[0]
        out = []
        for i in range(count):
            at = scene + 16 + i * 112
            out.append((b[at + 8:at + 40].split(b'\0')[0].decode('ascii', 'replace'),
                        struct.unpack_from('<i', b, at + 40)[0] != 0, struct.unpack_from('<i', b, at + 44)[0]))
        return out
    except (OSError, struct.error):
        return None


def place_new(data, mod_dir, game_rel, doc):
    """Objects of a room's export that the game doesn't have (a new name) are added to the room where they stand
    in Blender, drawn with their own mesh: entries in the mod's <file>.add.json. Returns their names."""
    m = _SCENE.match(game_rel)
    if not m:
        return []
    scn_rel, scene = m.group(1), int(m.group(2))
    objects = scene_objects(data, scn_rel, scene)
    base, _ = _read(os.path.join(data, *game_rel.split('/')))
    game_names = {n.get('name') for n in base.get('nodes', [])}
    world = _world(doc)
    new = [(game_name(n.get('name'))[:31], world[i]) for i, n in enumerate(doc.get('nodes', []))
           if n.get('mesh') is not None and 'skin' not in n and n.get('name') and game_name(n.get('name')) not in game_names]
    parents = {parent for _, _, parent in objects or []}
    # what the new object copies: a model with nothing under it (its look is replaced by the new mesh)
    copy = next((name for i, (name, model, parent) in enumerate(objects or [])
                 if model and parent >= 0 and i not in parents and not name.startswith('func_')), None)
    path = os.path.join(mod_dir, 'data', *(scn_rel + ADD).split('/'))
    try:
        with open(path, encoding='utf-8') as f:
            added = json.load(f)
    except (OSError, ValueError):
        added = {'version': 1, 'objects': []}
    # this scene's objects from an earlier export go; the room editor's copies stay
    kept = [o for o in added.get('objects', []) if not (o.get('scene') == scene and o.get('mesh'))]
    if copy is not None:
        kept += [{'scene': scene, 'copy': copy, 'name': name, 'mesh': name, 'matrix': matrix} for name, matrix in new]
    if not kept and not os.path.isfile(path):
        return []
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'version': 1, 'objects': kept}, f, indent=1)
    return [name for name, _ in new] if copy is not None else []


def additions_in_mod(mod_dir):
    """Data-relative paths of the mod's <file>.add.json files."""
    out = []
    root = os.path.join(mod_dir, 'data')
    for d, _, files in os.walk(root):
        out += [os.path.relpath(os.path.join(d, f), root).replace(os.sep, '/') for f in files if f.endswith(ADD)]
    return sorted(out)


def _whole_gltf(scn_rel):
    """A whole model file's published glTF (opdat/toan/t0101.mds -> t0101.gltf): its one scene is at byte 0."""
    return os.path.splitext(scn_rel)[0] + '.gltf'


def _added_meshes(mod_dir, game_rel):
    """Mesh names the mod's add.json files draw from the .mod.gltf of `game_rel` (a scene's published glTF, or a
    whole model file's, whose scene is 0)."""
    m = _SCENE.match(game_rel)
    if m:
        adds, scene = [m.group(1) + ADD], int(m.group(2))
    else:  # <name>.gltf of a whole model file: its <name>.<ext>.add.json
        stem = game_rel[:-len('.gltf')]
        folder = os.path.join(mod_dir, 'data', *os.path.dirname(stem).split('/'))
        prefix = os.path.basename(stem) + '.'
        adds = [f'{os.path.dirname(stem)}/{f}' for f in (os.listdir(folder) if os.path.isdir(folder) else [])
                if f.startswith(prefix) and f.endswith(ADD) and '.' not in f[len(prefix):-len(ADD)]]
        scene = 0
    meshes = set()
    for add in adds:
        try:
            with open(os.path.join(mod_dir, 'data', *add.split('/')), encoding='utf-8') as f:
                objects = json.load(f).get('objects', [])
        except (OSError, ValueError, AttributeError):
            continue
        meshes |= {o.get('mesh') for o in objects if isinstance(o, dict) and o.get('scene') == scene and o.get('mesh')}
    return meshes


def check_additions(data, mod_dir):
    """[(level, message)] for the mod's add.json files (objects added to rooms and towns)."""
    out = []
    for rel in additions_in_mod(mod_dir):
        scn_rel = rel[:-len(ADD)]
        own = os.path.isfile(os.path.join(mod_dir, 'data', *scn_rel.split('/')))  # a map the mod makes itself
        root = os.path.join(mod_dir, 'data') if own else data
        if not os.path.isfile(os.path.join(root, *scn_rel.split('/'))):
            out.append(('error', f'{rel}: the game has no file {scn_rel} to add objects to'))
            continue
        try:
            with open(os.path.join(mod_dir, 'data', *rel.split('/')), encoding='utf-8') as f:
                doc = json.load(f)
            if not isinstance(doc, dict) or doc.get('version') != 1 or not isinstance(doc.get('objects'), list):
                raise ValueError('it must be {"version": 1, "objects": [...]}')
        except ValueError as e:
            out.append(('error', f'{rel}: not used: {e}'))
            continue
        good = 0
        for i, o in enumerate(doc['objects']):
            what = f'{rel}: object {i + 1}' + (f' ({o.get("name")})' if isinstance(o, dict) and o.get('name') else '')
            scene = o.get('scene') if isinstance(o, dict) else None
            # a whole model file (published as <name>.gltf, not per offset) has its one scene at byte 0
            whole = scene == 0 and not own and os.path.isfile(os.path.join(data, *_whole_gltf(scn_rel).split('/')))
            if not isinstance(scene, int) or isinstance(scene, bool) or not (
                    scene_objects(root, scn_rel, scene) if own
                    else whole or os.path.isfile(os.path.join(data, *f'{scn_rel}.offset_{scene}.gltf'.split('/')))):
                out.append(('error', f'{what}: "scene" must be the byte offset of one of the file\'s scenes '
                                     '(the number in its published <file>.offset_<n>.gltf; 0 for a whole model '
                                     'file published as <name>.gltf)'))
                continue
            names = [n for n, _, _ in scene_objects(root, scn_rel, scene) or []]
            matrix = o.get('matrix')
            if o.get('copy') not in names or str(o.get('copy')).startswith('func_'):
                out.append(('error', f'{what}: "copy" must name one of the scene\'s objects, not {o.get("copy")!r}'))
            elif not isinstance(matrix, list) or len(matrix) != 16 or \
                    not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in matrix):
                out.append(('error', f'{what}: "matrix" must be 16 numbers'))
            elif len(str(o.get('name', o.get('copy')))) > 31:
                out.append(('error', f'{what}: "name" can be at most 31 letters'))
            elif o.get('parent') and o['parent'] not in names:
                out.append(('warn', f'{what}: no object {o["parent"]!r} to put it under; it goes under the copied one\'s parent'))
                good += 1
            elif o.get('mesh'):
                # The scene's bundle beside it: the game's maps are published per offset. A mod's own map keeps its
                # bundles in <map>.assets/. shortcut: for those, any of the map's .mod.gltf files counts, not just the
                # scene's own (that needs the manifest's offset -> member map); look it up if a wrong pick matters.
                published = _whole_gltf(scn_rel) if whole else f'{scn_rel}.offset_{scene}.gltf'
                gltfs = [os.path.join(mod_dir, 'data', *(published[:-len('.gltf')] + SUFFIX).split('/'))]
                assets = os.path.join(mod_dir, 'data', *f'{scn_rel}.assets'.split('/'))
                if own and os.path.isdir(assets):
                    gltfs = [os.path.join(assets, f) for f in sorted(os.listdir(assets)) if f.endswith(SUFFIX)]
                gltf = gltfs[0] if len(gltfs) == 1 else assets
                meshes = set()
                for g in gltfs:
                    try:
                        mdoc, _ = _read(g)
                        meshes |= {game_name(n.get('name')) for n in mdoc.get('nodes', []) if n.get('mesh') is not None}
                    except (OSError, ValueError):
                        pass
                if o['mesh'] not in meshes:
                    out.append(('error', f'{what}: no mesh {o["mesh"]!r} in the mod\'s {os.path.basename(gltf)}'))
                else:
                    good += 1
            else:
                good += 1
        if good:
            out.append(('info', f'{rel}: adds {good} object(s) to {scn_rel}'))
    return out


def _texture_names(data, cache={}):
    """Every texture name the game has (the names its texture documents give their entries), lowercased."""
    if data not in cache:
        names = set()
        for d, _, files in os.walk(os.path.join(data, 'textures')):
            for f in files:
                if f.endswith('.json'):
                    try:
                        with open(os.path.join(d, f), encoding='utf-8') as fh:
                            names.update(str(e.get('name', '')).lower() for e in json.load(fh).get('entries', [])
                                         if isinstance(e, dict))
                    except (OSError, ValueError, AttributeError):
                        pass
        cache[data] = names
    return cache[data]


def _floats(doc, buffers, index):
    """The float numbers of accessor `index` (flat), or None if unreadable."""
    try:
        acc = doc['accessors'][index]
        view = doc['bufferViews'][acc['bufferView']]
        raw = buffers[view.get('buffer', 0)]
        width = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}[acc['type']]
        if raw is None or acc.get('componentType') != 5126:
            return None
        stride = view.get('byteStride', 4 * width)
        base = view.get('byteOffset', 0) + acc.get('byteOffset', 0)
        return [v for i in range(acc['count']) for v in struct.unpack_from(f'<{width}f', raw, base + i * stride)]
    except (KeyError, IndexError, TypeError, struct.error):
        return None


def _game_actions(game):
    """(names of the actions the game's glTF plays from its own motions, {animation name: the model file it
    plays from} for the ones it only shows, e.g. an event's moves of the character), from its .game.json."""
    own, elsewhere = set(), {}
    try:
        with open(game[:-len('.gltf')] + '.game.json', encoding='utf-8') as f:
            side = json.load(f)
        with open(game, encoding='utf-8') as f:
            names = [a.get('name', '') for a in json.load(f).get('animations', [])]
    except (OSError, ValueError):
        return own, elsewhere
    for res in side.get('resources', {}).get('animations', []):
        if 'source' in res:
            own.update(a.get('name') for a in res.get('actions', []))
        elif 'external' in res:
            for variant in res.get('variants', []):
                for i in variant.get('animations', []):
                    if 0 <= i < len(names):
                        elsewhere[names[i]] = res['external'].split('#')[0]
    return own, elsewhere


def check(data, mod_dir):
    """[(level, message)] for each model replacement in the mod (level 'error' / 'warn' / 'info')."""
    out = []
    for rel in in_mod(mod_dir):
        path = os.path.join(mod_dir, 'data', *rel.split('/'))
        game = game_model(data, rel)
        if not os.path.isfile(game):  # a model the mod adds under a new name (its <name>.models.json indexes it)
            game = game_model(os.path.join(mod_dir, 'data'), rel)
        if not os.path.isfile(game):  # an outfit (Avatars mod): looks/<id>/ and the game's own path
            game = game_model(data, re.sub(r'^looks/[^/]+/', '', rel))
        if not os.path.isfile(game):
            out.append(('error', f'{rel}: the game has no model {os.path.basename(game)} there to replace objects of'))
            continue
        try:
            doc, blob = _read(path)
            base, base_blob = _read(game)
        except (OSError, ValueError) as e:
            out.append(('error', f'{rel}: can\'t be read: {e}'))
            continue
        if blob is None:
            for buffer in doc.get('buffers', []):
                uri = buffer.get('uri', '')
                if uri and not uri.startswith('data:') and \
                        not os.path.isfile(os.path.join(os.path.dirname(path), *uri.split('/'))):
                    out.append(('error', f'{rel}: its data file {uri} is missing'))
        game_nodes = {}  # a character's models repeat part names: any of them may be the one
        for n in base.get('nodes', []):
            game_nodes.setdefault(n.get('name'), []).append(_matrix(n))
        game_names = set(game_nodes)
        nodes = doc.get('nodes', [])
        meshes = doc.get('meshes', [])
        used, unknown, skinned, new = [], [], [], []
        placed = _added_meshes(mod_dir, rel[:-len(SUFFIX)] + '.gltf')
        for n in nodes:
            mesh = n.get('mesh')
            if mesh is None:  # joints and markers: only objects with a mesh replace anything
                continue
            if 'skin' in n:
                skinned.append(n.get('name') or '(no name)')
            name = game_name(n.get('name'))
            (used if name in game_names else new if name in placed else unknown).append(n.get('name') or '(no name)')
        if skinned:
            out.append(('info', f'{rel}: {", ".join(skinned[:6])} bend(s) with the skeleton by the mod\'s own weights'))
        new_bones, still, unweighted = [], [], []
        parent = {c: i for i, n in enumerate(nodes) for c in n.get('children', [])}
        for n in nodes:
            if 'skin' not in n or n.get('mesh') is None:
                continue
            for p in meshes[n['mesh']].get('primitives', []) if n['mesh'] < len(meshes) else []:
                if 'JOINTS_0' not in p.get('attributes', {}):
                    unweighted.append(n.get('name') or '(no name)')
            skin = doc.get('skins', [])[n['skin']] if 0 <= n['skin'] < len(doc.get('skins', [])) else {}
            for j in skin.get('joints', []):
                if j >= len(nodes) or game_name(nodes[j].get('name')) in game_names:
                    continue
                at, guard = parent.get(j), 0
                while at is not None and game_name(nodes[at].get('name')) not in game_names and guard < 256:
                    at, guard = parent.get(at), guard + 1
                (new_bones if at is not None else still).append(nodes[j].get('name') or '(no name)')
        if new_bones:
            out.append(('info', f'{rel}: new bone(s) {", ".join(sorted(set(new_bones))[:8])}: they move with the '
                                "mod's animations (as exported where none moves them)"))
        if still:
            out.append(('warn', f'{rel}: bone(s) {", ".join(sorted(set(still))[:8])} are under none of the game\'s '
                                'bones: their points stay still (parent them to one of the game\'s bones)'))
        if unweighted:
            out.append(('warn', f'{rel}: {", ".join(sorted(set(unweighted))[:6])} has a part without weights: it '
                                'moves with the first bone only'))
        if unknown:
            out.append(('warn', f'{rel}: no object in the game\'s model is called {", ".join(unknown[:8])}'
                                f'{" ..." if len(unknown) > 8 else ""} (not drawn: keep the names the game\'s glTF has)'))
        if new:
            out.append(('info', f'{rel}: new object(s) {", ".join(new[:8])} are added to the room (its .add.json)'))
        if not used and not new:
            out.append(('error', f'{rel}: replaces nothing: none of its objects has a name from the game\'s model'))
            continue
        textures = _texture_names(data)
        mats = doc.get('materials', [])
        bad = set()
        for m in meshes:
            for p in m.get('primitives', []):
                if 'POSITION' not in p.get('attributes', {}):
                    out.append(('error', f'{rel}: mesh {m.get("name", "")} has a part without positions'))
                if p.get('mode', 4) not in (4, 5, 6):
                    out.append(('warn', f'{rel}: mesh {m.get("name", "")} has lines or points (only triangles are drawn)'))
                name = mats[p['material']].get('name', '') if 'material' in p and p['material'] < len(mats) else ''
                if name.split('.')[0].lower() not in textures:
                    bad.add(name or '(none)')
        if bad:
            out.append(('warn', f'{rel}: material(s) {", ".join(sorted(bad)[:6])} are not game textures; those parts '
                                'draw with the object\'s first texture (name a material after a game texture, e.g. i01t04)'))
        moved = [n.get('name') for n in nodes if game_name(n.get('name')) in game_names and n.get('mesh') is not None
                 and all(max(abs(a - b) for a, b in zip(_matrix(n), m)) > 1e-3 for m in game_nodes[game_name(n.get('name'))])]
        # Objects whose shape is the game's stay the game's own (the engine compares the same way).
        mine_buf = _buffers(doc, blob, os.path.dirname(path))
        game_buf = _buffers(base, base_blob, os.path.dirname(game))
        game_shapes = {}
        for n in base.get('nodes', []):
            if n.get('mesh') is not None:
                game_shapes.setdefault(n.get('name'), []).append(_points(base, game_buf, n['mesh']))
        changed = []
        for n in nodes:
            name = n.get('name') or ''
            if n.get('mesh') is None or game_name(name) not in game_names:
                continue
            mine = _points(doc, mine_buf, n['mesh'])
            if mine is None or mine not in game_shapes.get(game_name(name), []):
                changed.append(name)
        own, elsewhere = _game_actions(game)
        played, slow, other, unknown_anims = [], [], [], []
        for a in doc.get('animations', []):
            name = game_name(a.get('name'))
            if name in own:
                played.append(name)
                times = [t for s in a.get('samplers', []) for t in (_floats(doc, mine_buf, s.get('input')) or [])]
                if any(abs(t * 30 - round(t * 30)) > 1e-3 for t in times) and \
                        all(abs(t * 24 - round(t * 24)) < 1e-3 for t in times):
                    slow.append(name)
            elif name in elsewhere:
                other.append(f'{name} ({elsewhere[name]})')
            elif name:
                unknown_anims.append(name)
        if played:
            out.append(('info', f'{rel}: {len(played)} animation(s) play in place of the game\'s: '
                                f'{", ".join(played[:10])}{" ..." if len(played) > 10 else ""}'))
        if slow:
            out.append(('warn', f'{rel}: {", ".join(slow[:6])} keyed 24 times a second: the game\'s keys are 30 '
                                'a second, so its moves come out a little off. In Blender set Output Properties > '
                                'Frame Rate to 30 before importing the game\'s glTF'))
        if other:
            out.append(('warn', f'{rel}: animation(s) {", ".join(other[:4])} play from another model: edit them in '
                                'that model\'s .mod.gltf (its own glTF has them under their short names)'))
        if unknown_anims and played:
            out.append(('info', f'{rel}: animation(s) {", ".join(unknown_anims[:6])} are not the game\'s and don\'t '
                                'play (only the names in the game\'s glTF do)'))
        elif unknown_anims and own:
            out.append(('warn', f'{rel}: animation(s) {", ".join(unknown_anims[:6])} are not the game\'s and don\'t '
                                f'play: name one like the game\'s ({", ".join(sorted(own)[:6])} ...)'))
        if changed:
            out.append(('info', f'{rel}: changes {len(changed)} object(s): {", ".join(changed[:10])}'
                                f'{" ..." if len(changed) > 10 else ""} (the other {len(used) - len(changed)} are as the '
                                "game has them and stay the game's own)"))
        elif not new and not played:
            out.append(('warn', f"{rel}: changes nothing: every object in it is shaped exactly like the game's"))
        if moved:
            out.append(('info', f"{rel}: moves, turns and scales of the game's objects are not used, only mesh edits "
                                f'({", ".join(moved[:5])}); move furniture with the room editor instead'))
    return out


def _self_check():
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        data, mod = os.path.join(t, 'data'), os.path.join(t, 'mod')
        os.makedirs(os.path.join(data, 'room'))
        os.makedirs(os.path.join(data, 'textures', 'x'))
        json.dump({'entries': [{'name': 'i01t04', 'pictures': []}]}, open(os.path.join(data, 'textures', 'x', 'a.json'), 'w'))
        base = {'nodes': [{'name': 'candle', 'mesh': 0}, {'name': 'door1', 'children': [2]}, {'name': 'knob', 'mesh': 1}],
                'meshes': [{}, {}]}
        json.dump(base, open(os.path.join(data, 'room', 'a.gltf'), 'w'))
        made = {'nodes': [{'name': 'candle', 'mesh': 0, 'scale': [2, 2, 2]}, {'name': 'lamp', 'mesh': 0},
                          {'name': 'door1', 'mesh': 0, 'skin': 0}],
                'meshes': [{'primitives': [{'attributes': {'POSITION': 0}, 'material': 0},
                                           {'attributes': {'POSITION': 0}, 'material': 1}]}],
                'materials': [{'name': 'i01t04', 'pbrMetallicRoughness': {'baseColorTexture': {'index': 0}}},
                              {'name': 'Material.001'}],
                'buffers': [{'uri': 'made.bin', 'byteLength': 4}], 'images': [{'uri': 'x.png'}]}
        json.dump(made, open(os.path.join(t, 'made.gltf'), 'w'))
        open(os.path.join(t, 'made.bin'), 'wb').write(b'1234')
        rel = install(data, mod, 'room/a.gltf', os.path.join(t, 'made.gltf'))
        assert rel == 'room/a.mod.gltf' and in_mod(mod) == [rel]
        doc = json.load(open(os.path.join(mod, 'data', 'room', 'a.mod.gltf')))
        assert doc['buffers'][0]['uri'] == 'a.mod.gltf.bin' and 'images' not in doc
        assert os.path.isfile(os.path.join(mod, 'data', 'room', 'a.mod.gltf.bin'))
        found = check(data, mod)
        levels = [lv for lv, _ in found]
        assert 'error' not in levels, found
        assert any('lamp' in m for _, m in found) and any('Material.001' in m for _, m in found), found
        assert any('door1 bend(s) with the skeleton' in m for _, m in found), found
        assert any('changes 2 object(s): candle, door1' in m for _, m in found) and any('not used' in m for _, m in found)
        assert any('door1 has a part without weights' in m for _, m in found), found
        # a new bone under one of the game's, an animation of the game's (keyed 24 a second), one of an event's, one misnamed
        json.dump({'resources': {'animations': [{'source': 'room/a.mot', 'actions': [{'name': 'run'}]},
                                                {'external': 'ev/e1.gltf#0', 'variants': [{'animations': [1]}]}]}},
                  open(os.path.join(data, 'room', 'a.game.json'), 'w'))
        base['animations'] = [{'name': 'run'}, {'name': 'e1/wave'}]
        json.dump(base, open(os.path.join(data, 'room', 'a.gltf'), 'w'))
        times = struct.pack('<3f', 0, 1 / 24, 2 / 24)
        rigged = {'nodes': [{'name': 'door1', 'children': [1]}, {'name': 'tail'}, {'name': 'knob', 'mesh': 0, 'skin': 0},
                            {'name': 'float'}],
                  'skins': [{'joints': [0, 1, 3]}],
                  'meshes': [{'primitives': [{'attributes': {'POSITION': 0, 'JOINTS_0': 0}}]}],
                  'buffers': [{'uri': 'rig.bin', 'byteLength': 12}], 'bufferViews': [{'buffer': 0, 'byteLength': 12}],
                  'accessors': [{'bufferView': 0, 'componentType': 5126, 'count': 3, 'type': 'SCALAR'}],
                  'animations': [{'name': 'run.001', 'samplers': [{'input': 0}]}, {'name': 'e1/wave'}, {'name': 'dance'}]}
        json.dump(rigged, open(os.path.join(t, 'rig.gltf'), 'w'))
        open(os.path.join(t, 'rig.bin'), 'wb').write(times)
        install(data, mod, 'room/a.gltf', os.path.join(t, 'rig.gltf'))
        found = check(data, mod)
        assert any('new bone(s) tail' in m for _, m in found), found
        assert any('float are under none' in m for _, m in found), found
        assert any('1 animation(s) play' in m and 'run' in m for _, m in found), found
        assert any('run keyed 24 times' in m for _, m in found), found
        assert any('e1/wave (ev/e1.gltf) play from another model' in m for _, m in found), found
        assert any('dance are not the game' in m for _, m in found), found
        os.remove(os.path.join(data, 'room', 'a.game.json'))
        # a glb goes in as it is
        js = json.dumps({'nodes': [{'name': 'door1', 'mesh': 0}], 'meshes': [{'primitives': []}]}).encode()
        js += b' ' * (-len(js) % 4)
        glb = struct.pack('<III', 0x46546C67, 2, 12 + 8 + len(js) + 8 + 4) + struct.pack('<II', len(js), 0x4E4F534A) + js \
            + struct.pack('<II', 4, 0x004E4942) + b'abcd'
        open(os.path.join(t, 'm.glb'), 'wb').write(glb)
        install(data, mod, 'room/a.gltf', os.path.join(t, 'm.glb'))
        assert any('changes 1 object(s): door1' in m for _, m in check(data, mod))
        os.remove(os.path.join(data, 'room', 'a.gltf'))
        assert check(data, mod)[0][0] == 'error'
        turned = {'rotation': [0, 0.7071068, 0, 0.7071068], 'translation': [1, 2, 3]}
        assert max(abs(a - b) for a, b in zip(_matrix(turned), [0, 0, -1, 0, 0, 1, 0, 0, 1, 0, 0, 0, 1, 2, 3, 1])) < 1e-6
        assert game_name('kao.001') == 'kao' and game_name('obj.58') == 'obj.58' and game_name(None) == ''
        # a new object in a room's export is added to the room (its .add.json), where it stands in Blender
        def rec(name, model, parent):
            return b'\0' * 8 + name.encode().ljust(32, b'\0') + struct.pack('<ii', model, parent) + b'\0' * 64
        open(os.path.join(data, 'room', 'r.scn'), 'wb').write(
            struct.pack('<IIII', 0, 0, 2, 0) + rec('kabe', 0, -1) + rec('candle', 1, 0))
        json.dump({'nodes': [{'name': 'kabe', 'children': [1]}, {'name': 'candle', 'mesh': 0}], 'meshes': [{}]},
                  open(os.path.join(data, 'room', 'r.scn.offset_0.gltf'), 'w'))
        json.dump({'nodes': [{'name': 'kabe', 'children': [1, 2]}, {'name': 'candle', 'mesh': 0},
                             {'name': 'lamp', 'mesh': 0, 'translation': [0, 1, 2]}],
                   'meshes': [{'primitives': [{'attributes': {'POSITION': 0}}]}]}, open(os.path.join(t, 'new.gltf'), 'w'))
        install(data, mod, 'room/r.scn.offset_0.gltf', os.path.join(t, 'new.gltf'))
        add = json.load(open(os.path.join(mod, 'data', 'room', 'r.scn' + ADD)))['objects']
        assert [(o['copy'], o['name'], o['mesh'], o['matrix'][12:15]) for o in add] == [('candle', 'lamp', 'lamp', [0, 1, 2])], add
        assert ('info', 'room/r.scn.add.json: adds 1 object(s) to room/r.scn') in check_additions(data, mod)
        assert any('lamp are added' in m for _, m in check(data, mod))
        add[0]['copy'] = 'nothing'
        json.dump({'version': 1, 'objects': add}, open(os.path.join(mod, 'data', 'room', 'r.scn' + ADD), 'w'))
        assert check_additions(data, mod)[0][0] == 'error'
    print('modelkit self-check ok')


if __name__ == '__main__':
    _self_check()
