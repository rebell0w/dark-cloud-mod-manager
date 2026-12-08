"""Dark Cloud dungeon floors: the builder grid, the game's part filter (ported 1:1 from
port/src/game/dungeonmap.cpp mapPartsFilter) and the dungeon part sets (dun/dNNmain_x.cfg).

A floor is 20 x 20 cells, row by row. Each cell is [kind, content, direction, links]:
  kind      what the builder put there before parts are chosen (17 = room floor, -1 = empty)
  content   BUILD_CELL_* bits below
  direction 0-3 (stairs: which side the corridor is on)
  links     bit i set = the cell belongs to room i's area or corridor network
Cells are 160 game units apart. The game turns this grid into map parts with filter().
"""
import json
import os
import re

N = 20
ROOM, CORRIDOR, DOOR, HEAL_SPRING = 0x001, 0x002, 0x004, 0x008
DIV_WALL, DIV_DOOR, PILLAR = 0x010, 0x020, 0x040
STAIR_DOWN, STAIR_UP, URA_ENTRANCE, ROOM_LINK = 0x080, 0x100, 0x200, 0x400
NONE = -1
NET = 15                    # link bit the editor gives every corridor, door and stair
MAX_ROOMS = 15              # room links 0..14; 15 is the corridor network
ROOM_FLOOR = 17

PART_NAMES = {
    0: 'Corridor straight', 1: 'Corridor corner', 2: 'Corridor crossing', 3: 'Corridor T', 4: 'Corridor dead end',
    5: 'Room wall N', 6: 'Room wall E', 7: 'Room wall S', 8: 'Room wall W',
    9: 'Room door N', 10: 'Room door E', 11: 'Room door S', 12: 'Room door W',
    13: 'Room corner NW', 14: 'Room corner NE', 15: 'Room corner SE', 16: 'Room corner SW', 17: 'Room floor',
    18: 'Divider end N', 19: 'Divider end E', 20: 'Divider end S', 21: 'Divider end W',
    22: 'Divider door N', 23: 'Divider door E', 24: 'Divider door S', 25: 'Divider door W',
    26: 'Divider wall N', 27: 'Divider wall E', 28: 'Divider wall S', 29: 'Divider wall W',
    30: 'Stairs (way in)', 31: 'Stairs (way out, gate key)', 32: 'Healing spring', 36: 'Room gate',
    40: 'Back-floor entrance', 44: 'Back-floor corridor', 45: 'Pillar', 46: 'Pillar (2)',
}

# chain tables: (mask, part, direction)
ROAD = [(6, 0, 0), (9, 0, 1), (5, 1, 0), (3, 1, 1), (10, 1, 2), (12, 1, 3), (0, 2, 0), (1, 3, 0), (2, 3, 1),
        (8, 3, 2), (4, 3, 3), (7, 4, 0), (11, 4, 1), (14, 4, 2), (13, 4, 3)]
ROOMT = [(1, 5, 0), (2, 6, 0), (8, 7, 0), (4, 8, 0), (5, 13, 0), (3, 14, 0), (10, 15, 0), (12, 16, 0)]
DOORT = [(14, 9), (13, 10), (7, 11), (11, 12)]
DIVT = [(0xE8, 18), (0xD4, 19), (0x71, 20), (0xB2, 21), (0xF9, 26), (0xF6, 27)]
DIVDOORT = [(9, 22), (6, 23)]


def empty_cells():
    return [[NONE, 0, 0, 0] for _ in range(N * N)]


def _get(cells, col, row):
    if 0 <= col < N and 0 <= row < N:
        return cells[col + row * N]
    return [NONE, 0, 0, 0]


def filter_parts(cells, pillar_variant=45):
    """The game's mapPartsFilter: returns [[part, direction]] * 400 (part -1 = nothing)."""
    b = [list(c) for c in cells]
    for row in range(N):
        for col in range(N):
            c = b[col + row * N]
            content = c[1]
            if content & CORRIDOR:
                mask = 15
                nb = {'n': _get(b, col, row - 1), 's': _get(b, col, row + 1), 'e': _get(b, col + 1, row), 'w': _get(b, col - 1, row)}
                need_dir = {'n': 0, 's': 2, 'e': 1, 'w': 3}
                bit = {'n': 1, 's': 8, 'e': 2, 'w': 4}
                allow = {}
                for k, x in nb.items():
                    ok = (x[1] & (ROOM | DOOR)) != ROOM
                    if x[1] & (STAIR_DOWN | STAIR_UP) and x[2] != need_dir[k]:
                        ok = False
                    allow[k] = ok
                for r in range(16):
                    if (c[3] >> r) & 1:
                        for k, x in nb.items():
                            if (x[3] >> r) & 1 and allow[k]:
                                mask &= ~bit[k]
                for m, part, d in ROAD:
                    if mask == m:
                        c[0], c[2] = part, d
            if content & ROOM:
                mask = 15
                if row != 0 and _get(b, col, row - 1)[1] & ROOM:
                    mask &= ~1
                if row != 19 and _get(b, col, row + 1)[1] & ROOM:
                    mask &= ~8
                if col != 19 and _get(b, col + 1, row)[1] & ROOM:
                    mask &= ~2
                if col != 0 and _get(b, col - 1, row)[1] & ROOM:
                    mask &= ~4
                for m, part, d in ROOMT:
                    if mask == m:
                        c[0], c[2] = part, d
            if (content & (DOOR | ROOM_LINK)) == DOOR:
                mask = 0
                if _get(b, col, row - 1)[1] & ROOM:
                    mask |= 1
                if _get(b, col, row + 1)[1] & ROOM:
                    mask |= 8
                if _get(b, col + 1, row)[1] & ROOM:
                    mask |= 2
                if _get(b, col - 1, row)[1] & ROOM:
                    mask |= 4
                for m, part in DOORT:
                    if mask == m:
                        c[0] = part
            if content & HEAL_SPRING:
                c[0], c[2] = 32, 0
            if content & PILLAR:
                c[0], c[2] = pillar_variant, 0
            for flag, table, bits in ((DIV_WALL, DIVT, True), (DIV_DOOR, DIVDOORT, False)):
                if content & flag:
                    n = _get(b, col, row - 1)[1] if row != 0 else 0
                    s = _get(b, col, row + 1)[1] if row != 19 else 0
                    e = _get(b, col + 1, row)[1] if col != 19 else 0
                    w = _get(b, col - 1, row)[1] if col != 0 else 0
                    mask = (1 if n & DIV_WALL else 0) | (8 if s & DIV_WALL else 0) | (2 if e & DIV_WALL else 0) | (4 if w & DIV_WALL else 0)
                    if bits:
                        mask |= (0x10 if n & ROOM else 0) | (0x80 if s & ROOM else 0) | (0x20 if e & ROOM else 0) | (0x40 if w & ROOM else 0)
                    for m, part in table:
                        if mask == m:
                            c[0] = part
            if content & STAIR_DOWN:
                c[0] = 30
            if content & STAIR_UP:
                c[0] = 31
            if content & URA_ENTRANCE:
                c[0] = 40
    return [[c[0], c[2]] for c in b]


# ---------------------------------------------------------------- checks (the game refuses these)

def problems(floor):
    """Human-readable reasons the game would refuse (or mis-build) this floor. Empty = good."""
    cells, rooms = floor['cells'], floor['rooms']
    out = []
    if not rooms:
        out.append('Add at least one room.')
    if len(rooms) > MAX_ROOMS:
        out.append(f'At most {MAX_ROOMS} rooms.')
    downs = [i for i, c in enumerate(cells) if c[1] & STAIR_DOWN]
    ups = [i for i, c in enumerate(cells) if c[1] & STAIR_UP]
    if len(downs) != 1:
        out.append('Place exactly one "Stairs: way in" (where the party arrives).')
    if len(ups) != 1:
        out.append('Place exactly one "Stairs: way out" (needs the gate key).')
    parts = filter_parts(cells)
    for i, c in enumerate(cells):
        col, row = i % N, i // N
        if c[1] & (CORRIDOR | DOOR | STAIR_DOWN | STAIR_UP) and (col in (0, N - 1) or row in (0, N - 1)):
            out.append(f'Cell {col},{row}: corridors, doors and stairs must stay off the outer edge.')
        if c[1] & CORRIDOR and parts[i][0] not in range(0, 5):
            out.append(f'Cell {col},{row}: this corridor piece connects to nothing.')
        if c[1] & DOOR and not any(_get(cells, col + ex, row + ey)[1] & CORRIDOR for ex, ey in ((0, -1), (0, 1), (1, 0), (-1, 0))):
            out.append(f'Cell {col},{row}: this door leads nowhere (no corridor outside it).')
        if c[1] & (STAIR_DOWN | STAIR_UP):
            dx, dy = [(0, 1), (-1, 0), (0, -1), (1, 0)][c[2]]
            nb = _get(cells, col + dx, row + dy)
            if not nb[1] & CORRIDOR:
                out.append(f'Cell {col},{row}: stairs must open onto a corridor.')
    return out[:40]


# ---------------------------------------------------------------- editing

def new_floor(dungeon=0, floor=1):
    return {'schema_version': 2, 'kind': 'dungeon_floor', 'dungeon': dungeon, 'floor': floor,
            'name': '', 'style': 'a', 'rooms': [], 'cells': empty_cells()}


def from_capture(cap):
    return {'schema_version': 2, 'kind': 'dungeon_floor', 'dungeon': cap['dungeon'], 'floor': cap['floor'],
            'name': f'Copy of a random floor (seed {cap.get("seed")})', 'style': 'a',
            'rooms': cap['rooms'], 'cells': [list(c) for c in cap['cells']]}


def room_at(floor, col, row):
    for i, r in enumerate(floor['rooms']):
        if r['x'] <= col < r['x'] + r['w'] and r['y'] <= row < r['y'] + r['h']:
            return i
    return None


def add_room(floor, x, y, w, h):
    if w < 2 or h < 2:
        raise ValueError('rooms need to be at least 2 x 2')
    if x < 0 or y < 0 or x + w > N or y + h > N:
        raise ValueError('the room goes off the map')
    if len(floor['rooms']) >= MAX_ROOMS:
        raise ValueError(f'at most {MAX_ROOMS} rooms')
    cells = floor['cells']
    for j in range(-1, h + 1):
        for i in range(-1, w + 1):
            c = _get(cells, x + i, y + j)
            inside = 0 <= i < w and 0 <= j < h
            if c[1] & ROOM:
                raise ValueError('rooms need a gap of at least one cell between them')
            if inside and c[1]:
                raise ValueError('something is already there - erase it first')
    idx = len(floor['rooms'])
    floor['rooms'].append({'x': x, 'y': y, 'w': w, 'h': h})
    for j in range(h):
        for i in range(w):
            cells[x + i + (y + j) * N] = [ROOM_FLOOR, ROOM, 0, 1 << idx]
    return idx


def remove_room(floor, idx):
    r = floor['rooms'][idx]
    cells = floor['cells']
    for j in range(r['h']):
        for i in range(r['w']):
            cells[r['x'] + i + (r['y'] + j) * N] = [NONE, 0, 0, 0]
    floor['rooms'].pop(idx)
    # renumber the room links above idx
    for c in cells:
        links = c[3]
        keep = links & ((1 << idx) - 1)
        above = (links >> (idx + 1)) & ((1 << (NET - idx - 1)) - 1)
        c[3] = keep | (above << idx) | (links & (1 << NET))


def _is_edge_room_cell(floor, col, row):
    ri = room_at(floor, col, row)
    if ri is None:
        return None
    r = floor['rooms'][ri]
    on_n, on_s = row == r['y'], row == r['y'] + r['h'] - 1
    on_w, on_e = col == r['x'], col == r['x'] + r['w'] - 1
    if (on_n or on_s) and (on_w or on_e):
        return 'corner'
    if on_n or on_s or on_w or on_e:
        return 'edge'
    return 'inside'


def _close_orphan_doors(floor, col, row):
    """A door whose corridor was erased turns back into wall."""
    cells = floor['cells']
    for dx, dy in ((0, -1), (0, 1), (1, 0), (-1, 0)):
        x, y = col + dx, row + dy
        n = _get(cells, x, y)
        if n[1] & DOOR and not any(_get(cells, x + ex, y + ey)[1] & CORRIDOR for ex, ey in ((0, -1), (0, 1), (1, 0), (-1, 0))):
            n[1] &= ~DOOR
            n[3] &= ~(1 << NET)


def paint(floor, tool, col, row):
    """Apply a tool to one cell. Returns a short message."""
    cells = floor['cells']
    i = col + row * N
    c = cells[i]
    if tool == 'erase':
        ri = room_at(floor, col, row)
        if ri is not None and not c[1] & (DOOR | HEAL_SPRING | PILLAR | URA_ENTRANCE | DIV_WALL | DIV_DOOR):
            remove_room(floor, ri)
            return 'room removed'
        if ri is not None:
            cells[i] = [ROOM_FLOOR, ROOM, 0, 1 << ri]
            return 'cleared'
        cells[i] = [NONE, 0, 0, 0]
        _close_orphan_doors(floor, col, row)
        return 'erased'
    if tool == 'corridor':
        if c[1] & ROOM:
            return paint(floor, 'door', col, row)
        if c[1]:
            return 'cell taken'
        cells[i] = [4, CORRIDOR, 0, 1 << NET]
        # a corridor that touches a room's wall opens a door in it
        for dx, dy in ((0, -1), (0, 1), (1, 0), (-1, 0)):
            if _is_edge_room_cell(floor, col + dx, row + dy) == 'edge':
                n = cells[col + dx + (row + dy) * N]
                if not n[1] & DOOR:
                    n[1] |= DOOR
                    n[3] |= 1 << NET
        return 'corridor'
    if tool == 'door':
        kind = _is_edge_room_cell(floor, col, row)
        if kind != 'edge':
            return 'doors go on a room wall (not a corner)'
        c[1] |= DOOR
        c[3] |= 1 << NET
        return 'door'
    if tool in ('stair_in', 'stair_out'):
        if c[1]:
            return 'stairs go on an empty cell next to a corridor'
        flag = STAIR_DOWN if tool == 'stair_in' else STAIR_UP
        for j, x in enumerate(cells):          # only one of each
            if x[1] & flag:
                cells[j] = [NONE, 0, 0, 0]
        for d, (dx, dy) in enumerate([(0, 1), (-1, 0), (0, -1), (1, 0)]):
            if _get(cells, col + dx, row + dy)[1] & CORRIDOR:
                cells[i] = [NET, flag, d, 1 << NET]
                return 'stairs placed'
        return 'stairs need a corridor next to them'
    if tool == 'spring':
        ri = room_at(floor, col, row)
        if ri is None or row != floor['rooms'][ri]['y'] or _is_edge_room_cell(floor, col, row) != 'edge' or c[1] & DOOR:
            return 'healing springs go on the top (north) wall of a room'
        c[1] |= HEAL_SPRING
        return 'spring'
    if tool == 'pillar':
        if _is_edge_room_cell(floor, col, row) != 'inside':
            return 'pillars go inside a room, away from the walls'
        c[1] |= PILLAR
        return 'pillar'
    if tool == 'backdoor':
        ri = room_at(floor, col, row)
        if ri is None or row != floor['rooms'][ri]['y'] or _is_edge_room_cell(floor, col, row) != 'edge':
            return 'the back-floor entrance goes on the top wall of a room'
        for j, x in enumerate(cells):
            if x[1] & URA_ENTRANCE:
                x[1] = ROOM
                x[0] = ROOM_FLOOR
        cells[i] = [36, ROOM | URA_ENTRANCE, 0, c[3]]
        return 'back-floor entrance'
    return f'unknown tool {tool}'


def to_document(floor):
    """The datapack document the game reads (gameplay/dungeons/d<n>/floor_<f>.json)."""
    return {'schema_version': 2, 'kind': 'dungeon_floor', 'dungeon': floor['dungeon'], 'floor': floor['floor'],
            'name': floor.get('name', ''), 'style': floor.get('style', 'a'),
            'rooms': floor['rooms'], 'cells': floor['cells']}


def doc_path(dungeon, floor):
    return f'gameplay/dungeons/d{dungeon}/floor_{floor}.json'


# ---------------------------------------------------------------- part sets (dun/dNNmain_x.cfg)

def parse_cfg(text):
    """-> {'path': 'dun/d01/floor_main/', 'parts': [[{model, x, y, z, turn}...], ...], 'fog', 'light'}"""
    out = {'path': '', 'parts': [], 'fog': None, 'ambient': None}
    cur = None
    for raw in text.splitlines():
        line = raw.split('//')[0].strip()
        if not line:
            continue
        m = re.match(r'(\w+)\s*(.*)', line)
        cmd, rest = m.group(1), m.group(2)
        args = [a.strip() for a in rest.split(',')] if rest else []
        if cmd == 'SET_PATH' and args:
            out['path'] = args[0].strip('"')
        elif cmd == 'FOG' and len(args) >= 2:
            out['fog'] = [float(args[0]), float(args[1])]
        elif cmd == 'DEF_PATS':
            cur = []
        elif cmd == 'DEF_ENDS':
            if cur is not None:
                out['parts'].append(cur)
            cur = None
        elif cmd == 'PT_BASE' and cur is not None and len(args) >= 6:
            try:
                cur.append({'model': args[0].strip('"'), 'x': 10 * float(args[2]), 'y': 10 * float(args[3]),
                            'z': 10 * float(args[4]), 'turn': int(float(args[5]))})
            except ValueError:
                pass
    return out


def model_turn(direction, frame_turn):
    """The game's quirk included: a sum over 3 wraps by subtracting 3."""
    t = direction + frame_turn
    if t > 3:
        t -= 3
    return t
