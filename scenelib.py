"""Dark Cloud towns and interiors: the scene files (gedit/**/*.scn) the World Editor's "Towns & Interiors" mode edits.

A .scn file holds one or more scenes (MDS) at byte offsets. The PC port publishes each as a glTF bundle beside it,
<file>.offset_<n>.gltf + .game.json (its frames: name, parent, local matrix, mesh). The game rebuilds a scene from
its bundle only while the file's bytes are the disc's; a file a mod changed is "kept as read". So an edit here is
saved as a copy of the .scn with the changed frame matrices written in place (sizes never change):
  mods/<Project>/data/gedit/.../<file>.scn
Frame record inside a scene: first at record_u32[3], next at +record_u32[0] (step); +8 name[32], +40 mdt,
+44 parent, +48 local matrix (16 floats, row-vector order: translation in 12..14).
Matrices sent to the editor are the game's; the editor shows them mirrored (x, -y, -z) as the glTF is.
"""
import glob
import json
import os
import re
import struct

TOWNS = {'e01': 'Norune Village', 'e02': 'Matataki Village', 'e03': 'Queens', 'e04': 'Muska Lacka',
         'e05': 'Yellow Drops'}
TIMES = {'m': 'day', 'e': 'evening', 'n': 'night'}


def _cfg_title(path):
    """The Japanese room title from the header comment of a .cfg next to the scene, if any."""
    try:
        text = open(path, 'rb').read(600).decode('cp932', 'replace')
    except OSError:
        return ''
    for line in text.splitlines():
        line = line.strip().lstrip('/').strip()
        if line and not set(line) <= set('/-='):
            return line
    return ''


def _offsets(data, rel):
    found = []
    for side in glob.glob(os.path.join(data, *rel.split('/')) + '.offset_*.game.json'):
        found.append(int(re.search(r'\.offset_(\d+)\.game\.json$', side).group(1)))
    return sorted(found)


def areas(data):
    """Every editable scene file, grouped for the Cell View."""
    out = []
    root = os.path.join(data, 'gedit')
    for path in sorted(glob.glob(os.path.join(root, '**', '*.scn'), recursive=True)):
        rel = os.path.relpath(path, data).replace('\\', '/')
        if not _offsets(data, rel):
            continue
        parts = rel.split('/')
        town = parts[1]
        stem = os.path.splitext(parts[-1])[0]
        if parts[-1] == 'scene.scn' and town in TOWNS:
            group, label = TOWNS[town], 'Town buildings (Georama parts)'
        elif '/in/' in rel:
            group = TOWNS.get(town, town) + ' - interiors'
            room, time = (stem[:-1], stem[-1]) if stem[-1] in TIMES else (stem, '')
            title = _cfg_title(path[:-4] + '.cfg')
            label = f'{room}' + (f' ({TIMES[time]})' if time else '') + (f'  {title}' if title else '')
        else:
            group = 'Other places'
            label = rel[len('gedit/'):]
        out.append({'rel': rel, 'group': group, 'label': label})
    return out


def _frames_at(blob, base, sidecar):
    """[(record offset, name, parent, matrix)] of one scene, checked against its sidecar."""
    at = base + sidecar['record_u32'][3]
    out = []
    for fr in sidecar['frames']:
        name = bytes(blob[at + 8:at + 40]).split(b'\0')[0].decode('ascii', 'replace')
        parent = struct.unpack_from('<i', blob, at + 44)[0]
        if parent != fr['parent']:
            raise ValueError(f'frame layout differs from the glTF sidecar at {at}')
        out.append((at, name, parent, list(struct.unpack_from('<16f', blob, at + 48))))
        at += fr['record_u32'][0]
    return out


def load(data, rel, project_file=None):
    """The scenes of one file: bundle URL, frames (name, parent, matrix now, matrix originally, has mesh)."""
    base_path = os.path.join(data, *rel.split('/'))
    original = open(base_path, 'rb').read()
    current = open(project_file, 'rb').read() if project_file and os.path.isfile(project_file) else original
    if len(current) != len(original):
        current = original  # not one of ours: start from the game's
    scenes = []
    for off in _offsets(data, rel):
        side_path = f'{base_path}.offset_{off}.game.json'
        sidecar = json.load(open(side_path, encoding='utf-8'))
        orig = _frames_at(original, off, sidecar)
        now = _frames_at(current, off, sidecar)
        frames = []
        for (rec, name, parent, m0), (_, _, _, m1), fr in zip(orig, now, sidecar['frames']):
            frames.append({'name': name, 'parent': parent, 'matrix': m1, 'original': m0,
                           'mesh': fr.get('mdt') is not None})
        scenes.append({'offset': off, 'url': f'/data/{rel}.offset_{off}.gltf',
                       'node_offset': sidecar.get('node_offset', 0), 'frames': frames,
                       'root': frames[0]['name'] if frames else ''})
    return {'rel': rel, 'scenes': scenes, 'edited': current is not original}


def save(data, rel, project_file, changes):
    """changes: {offset: {frame index: 16 floats}} -> the project's copy of the file, other frames as they were."""
    base_path = os.path.join(data, *rel.split('/'))
    original = open(base_path, 'rb').read()
    blob = bytearray(open(project_file, 'rb').read() if os.path.isfile(project_file) else original)
    if len(blob) != len(original):
        blob = bytearray(original)
    n = 0
    for off, frames in changes.items():
        off = int(off)
        sidecar = json.load(open(f'{base_path}.offset_{off}.game.json', encoding='utf-8'))
        recs = _frames_at(blob, off, sidecar)
        for idx, matrix in frames.items():
            if len(matrix) != 16 or not all(isinstance(v, (int, float)) and abs(v) < 1e7 for v in matrix):
                raise ValueError('a matrix must be 16 finite numbers')
            at = recs[int(idx)][0] + 48
            # JSON turns the game's -0.0 into 0: a value equal to the disc's keeps the disc's exact bytes
            orig = struct.unpack_from('<16f', original, at)
            matrix = [o if abs(v - o) < 1e-6 else v for v, o in zip(matrix, orig)]
            struct.pack_into('<16f', blob, at, *matrix)
    for off in _offsets(data, rel):  # objects in the whole file that now differ from the disc
        sidecar = json.load(open(f'{base_path}.offset_{off}.game.json', encoding='utf-8'))
        n += sum(blob[r + 48:r + 112] != original[r + 48:r + 112] for r, *_ in _frames_at(blob, off, sidecar))
    os.makedirs(os.path.dirname(project_file), exist_ok=True)
    if bytes(blob) == original:
        if os.path.isfile(project_file):
            os.remove(project_file)  # back to the game's own: nothing to ship
        return 0
    with open(project_file + '.tmp', 'wb') as f:
        f.write(blob)
    os.replace(project_file + '.tmp', project_file)
    return n


def siblings(data, rel):
    """The same room at the other times of day (i01h01m.scn -> i01h01e.scn, i01h01n.scn), those that exist."""
    d, name = rel.rsplit('/', 1)
    stem = name[:-4]
    if '/in/' not in rel or stem[-1] not in TIMES:
        return []
    return [f'{d}/{stem[:-1]}{t}.scn' for t in TIMES if t != stem[-1]
            and os.path.isfile(os.path.join(data, *d.split('/'), f'{stem[:-1]}{t}.scn'))]


def save_all_times(data, rel, project_file_of, changes):
    """Saves rel, then the same changes into its other times of day: a frame gets the new matrix where it has the
    same name and the same original matrix there (scenes matched by order). Returns {rel: frames differing}."""
    out = {rel: save(data, rel, project_file_of(rel), changes)}
    main = load(data, rel)
    for sib in siblings(data, rel):
        other = load(data, sib)
        sib_changes = {}
        for si, (sa, sb) in enumerate(zip(main['scenes'], other['scenes'])):
            frames = changes.get(str(sa['offset'])) or changes.get(sa['offset']) or {}
            for idx, matrix in frames.items():
                idx = int(idx)
                if idx < len(sb['frames']):
                    fa, fb = sa['frames'][idx], sb['frames'][idx]
                    if fa['name'] == fb['name'] and all(abs(x - y) < 1e-3 for x, y in zip(fa['original'], fb['original'])):
                        sib_changes.setdefault(sb['offset'], {})[idx] = matrix
        out[sib] = save(data, sib, project_file_of(sib), sib_changes)
    return out


if __name__ == '__main__':
    # self-check on the installed data: every area loads, and a save round-trips one matrix exactly
    import sys, tempfile
    data = sys.argv[1]
    a = areas(data)
    print(len(a), 'areas;', len({x['group'] for x in a}), 'groups')
    rel = next(x['rel'] for x in a if '/in/' in x['rel'])
    s = load(data, rel)
    tmp = os.path.join(tempfile.mkdtemp(), 'x.scn')
    m = list(s['scenes'][0]['frames'][1]['matrix']); m[12] += 10.0
    assert save(data, rel, tmp, {s['scenes'][0]['offset']: {1: m}}) == 1
    s2 = load(data, rel, tmp)
    assert abs(s2['scenes'][0]['frames'][1]['matrix'][12] - m[12]) < 1e-4 and s2['edited']
    assert save(data, rel, tmp, {s['scenes'][0]['offset']: {1: s['scenes'][0]['frames'][1]['original']}}) == 0
    assert not os.path.isfile(tmp)
    # back to the disc's via the editor: JSON has turned every -0.0 into 0, and the file must still go
    rel, fr = next((x['rel'], (sc['offset'], i, f['original'])) for x in a for sc in load(data, x['rel'])['scenes']
                   for i, f in enumerate(sc['frames']) if any(str(v) == '-0.0' for v in f['original']))
    m = list(fr[2]); m[12] += 10.0
    assert save(data, rel, tmp, {fr[0]: {fr[1]: m}}) == 1
    assert save(data, rel, tmp, {fr[0]: {fr[1]: json.loads(json.dumps([0 if v == 0 else v for v in fr[2]]))}}) == 0
    assert not os.path.isfile(tmp)
    for x in a:
        load(data, x['rel'])
    print('ok:', rel)
