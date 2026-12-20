"""The game's cast as avatar parts, for the Avatar Creator (web/avatar.html, served by dcck_world.py).

Every person of the game is a bending body plus rigid pieces hung on its joints (face, hair, hat, hands, bag), all
standing in the same T-pose, so each one is read here as a preset: what each joint and piece is, and which slot it
goes in (avatar_parts.json). Uses the Model Swap mod's model catalog and joint labeller, and its tool to put a
finished avatar into the game.
"""
import base64
import json
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PEOPLE = re.compile(r'[pc]\d\d[a-d]$')
HEAD = ('head', 'neck')
# the villagers' joint names; a rig without one (no toes, no thigh) uses the joint above it
NAMED = {'hip': 'hips', 'spine': 'spine', 'spain': 'spine', 'neck': 'neck', 'face': 'head', 'fase': 'head', 'head': 'head'}
SIDED = {'sdr': 'shoulder', 'srd': 'shoulder', 'arm': 'upper_arm', 'farm': 'lower_arm', 'hand': 'hand',
         'upleg': 'upper_leg', 'leg': 'lower_leg', 'foot': 'foot', 'toe': 'toes'}
SLOT_WORDS = (('hair', 'kami|hair'), ('hat', 'bou?shi|bousi|hatt|^cap'), ('beard', 'hige'), ('x:Earrings', 'earling|earring'))


def tools(mods):
    d = os.path.join(mods, 'Model Swap', 'tools')
    if not os.path.isfile(os.path.join(d, 'swap_fit.py')):
        raise RuntimeError('the Model Swap mod is missing from the mods folder: the Avatar Creator uses its tools')
    if d not in sys.path:
        sys.path.insert(0, d)
    import catalog
    import swap_fit
    return catalog, swap_fit


def by_name(t, parents):
    """{role: node} from the villagers' joint names, or None when this rig has others (the party's jnt12_1...)."""
    out = {}
    for i in t.model:
        n = re.sub(r'(_?\d+)+$', '', t.names[i])
        m = re.fullmatch(r'([lr])_?(%s)' % '|'.join(SIDED), n)
        role = f'{m[1]}_{SIDED[m[2]]}' if m else NAMED.get(n)
        if role and 'mesh' not in t.g['nodes'][i]:
            out.setdefault(role, i)
    if any(r not in out for r in ('hips', 'spine', 'l_upper_arm', 'r_upper_arm', 'l_lower_arm', 'r_lower_arm', 'l_lower_leg', 'r_lower_leg')) \
            or not ('neck' in out or 'head' in out):
        return None
    for role, up in (('head', 'neck'), ('neck', 'head')) + tuple(
            (s + a, s + b) for s in ('l_', 'r_') for a, b in (('shoulder', 'upper_arm'), ('hand', 'lower_arm'),
                                                              ('upper_leg', 'lower_leg'), ('foot', 'lower_leg'), ('toes', 'foot'))):
        if role not in out:
            out[role] = out[up]
    return out


def person(catalog, fit, data, m, parts):
    """One character of the catalog as a preset, or None when it isn't a humanoid."""
    rel, si = catalog.primary_copy(m['copies'])
    t = fit.Target(data, rel, si)
    lab = by_name(t, t.parent) or fit.label(t)[0]
    if lab is None or t.skin_node is None:
        return None
    role_of = {}
    for role, node in lab.items():
        role_of.setdefault(node, role)
    spots = list(role_of)

    def role(i, where):
        j = i
        while j is not None and j not in role_of:
            j = t.parent.get(j)
        if j is None:  # parts lying side by side under one root: the joint nearest to it
            j = min(spots, key=lambda s: np.linalg.norm(t.pos(s) - where))
        return role_of[j]
    own = parts['pieces'].get(m['id'], {})
    pieces = []
    for i in t.meshes:
        n, name = t.g['nodes'][i], t.names[i]
        prims = t.g['meshes'][n['mesh']]['primitives']
        if 'skin' in n:
            r, slot = None, parts['skin'].get(m['id'])
        else:
            P = np.concatenate([t.acc(p['attributes']['POSITION']) for p in prims]).astype(float)
            r = role(i, (P @ t.W[i][:3, :3].T + t.W[i][:3, 3]).mean(0))
            slot = own.get(name)
            if slot is None and r in HEAD:
                slot = next((s for s, w in SLOT_WORDS if re.search(w, name)), 'face')
            elif slot is None and re.match('kao|face', name):
                slot = 'face'
            if slot:
                r = 'head'
        pieces.append({'node': i, 'name': name, 'role': r, 'slot': slot})
    return {'id': m['id'], 'name': parts['names'].get(m['id'], m['name']), 'place': catalog.place_of(rel),
            'url': '/data/' + rel, 'scene': si, 'joints': lab, 'height': float(t.hi[1] - t.lo[1]), 'pieces': pieces,
            'tone': parts['tone'].get(m['id']), 'cloth': parts['cloth'].get(m['id'], []),
            'roles': {j: role(j, t.pos(j)) for j in t.joints},
            'bind': {i: [round(float(v), 5) for v in t.W[i].T.reshape(16)] for i in t.model}}  # the T-pose


def cast(data, mods, log=print):
    catalog, fit = tools(mods)
    with open(os.path.join(HERE, 'avatar_parts.json'), encoding='utf-8') as f:
        parts = json.load(f)
    models = catalog.load(data)
    cache = os.path.join(HERE, '.avatars', 'cast.json')
    stamp = [os.path.getmtime(p) for p in (catalog.CACHE, fit.__file__, __file__, os.path.join(HERE, 'avatar_parts.json'))]
    try:
        with open(cache, encoding='utf-8') as f:
            c = json.load(f)
        if c['stamp'] == stamp:
            return c['people']
    except (OSError, ValueError, KeyError):
        pass
    log('Reading the cast (once)...')
    people = []
    for m in models:
        if m['skinned'] and PEOPLE.search(m['scene']) and m['id'] not in parts['skip']:
            p = person(catalog, fit, data, m, parts)
            if p:
                people.append(p)
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    with open(cache, 'w', encoding='utf-8') as f:
        json.dump({'stamp': stamp, 'people': people}, f)
    return people


# ---- finished avatars: avatars/<name>.json (the choices, opened again by the editor) and <name>.glb (the model) ----
AVATARS = os.path.join(os.path.dirname(HERE), 'avatars')


def avatar_file(name, ext):
    name = re.sub(r'[^\w \-().]', '', name).strip(' .')
    if not name:
        raise ValueError('give the avatar a name first')
    return os.path.join(AVATARS, name + ext)


def saved():
    return sorted(f[:-5] for f in os.listdir(AVATARS) if f.endswith('.json')) if os.path.isdir(AVATARS) else []


def open_avatar(name):
    with open(avatar_file(name, '.json'), encoding='utf-8') as f:
        return json.load(f)


def save(name, avatar, glb):
    path = avatar_file(name, '.glb')
    os.makedirs(AVATARS, exist_ok=True)
    for dest, blob in ((path, base64.b64decode(glb)), (path[:-4] + '.json', json.dumps(avatar).encode())):
        with open(dest + '.tmp', 'wb') as f:
            f.write(blob)
        os.replace(dest + '.tmp', dest)
    return os.path.basename(path)[:-4], path


def game_command(data, mods, name, what, target):
    """The avatar_game.py call that puts a saved avatar in the game, or takes it out."""
    path = avatar_file(name, '.glb')
    if what not in ('person', 'outfit', 'remove', 'swap') or what != 'remove' and not os.path.isfile(path):
        raise ValueError('save the avatar first')
    if what == 'swap' and target not in {p['id'] for p in cast(data, mods)}:
        raise ValueError('pick a character first')
    exe = re.sub('pythonw(?=[.]exe$|$)', 'python', sys.executable)
    return [exe, '-u', os.path.join(HERE, 'avatar_game.py'), os.path.basename(path)[:-4], what] + ([target] if what == 'swap' else [])


def check(people):
    """What the page relies on: every piece and joint has a real T-pose matrix, and the arms are out sideways in it."""
    for p in people:
        for i in [x['node'] for x in p['pieces']] + list(p['joints'].values()) + [int(j) for j in p['roles']]:
            m = p['bind'].get(str(i)) or p['bind'].get(i)
            assert m and np.isfinite(m).all() and m[3::4] == [0, 0, 0, 1] and abs(np.linalg.det(np.reshape(m, (4, 4)))) > 1e-6, (p['name'], i)
        at = {r: np.array((p['bind'].get(str(i)) or p['bind'][i])[12:15]) for r, i in p['joints'].items()}
        arm = at['l_lower_arm'] - at['l_upper_arm']
        if not p['name'].startswith(('Seda', 'King Seda')):  # modelled with the arms down
            assert abs(arm[1]) < .5 * np.linalg.norm(arm), (p['name'], 'arms', arm)
    for bad in ('../x', '..', 'a/b', ''):
        try:
            assert os.path.dirname(avatar_file(bad, '.glb')) == AVATARS
        except ValueError:
            pass
    print('check: ok')


if __name__ == '__main__':
    with open(os.path.join(HERE, 'settings.json'), encoding='utf-8') as f:
        s = json.load(f)
    everyone = cast(os.path.join(s['chronicle'], 'port', 'run', 'data'), s['mods'])
    for p in everyone:
        print(p['id'], '|', p['name'], '|', p['place'], '|', ' '.join('%s:%s:%s' % (x['name'], x['role'], x['slot']) for x in p['pieces']))
    print(len(everyone), 'people')
    check(everyone)
