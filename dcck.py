"""Dark Cloud Creation Kit - command line.

  py dcck.py projects                                   list projects
  py dcck.py new "<name>" ["description"]               make a project
  py dcck.py tables                                     list editable tables
  py dcck.py find <text> [table]                        find items by name or number
  py dcck.py show <project|-> <table> <item>            one row (project's version, or "-" for the original)
  py dcck.py set <project> <table> <item> <field> <value>
  py dcck.py reset <project> <table> <item>             put a row back to the original
  py dcck.py changes <project>                          everything the project changes
  py dcck.py text-find <project|-> <lang> <text>        search game text (e.g. lang en_us)
  py dcck.py text-set <project> <lang> <key> <text>
  py dcck.py refresh-base                               re-export the original data from the built game
  py dcck.py test <project> [give=258,259] [jump=dungeon:0]   install the project and start the game

Dungeon floors (dungeon 0-6, floor as the game counts it; cells are col,row on the 20x20 grid):
  py dcck.py floor-show  <project> <dungeon> <floor>          ASCII map + anything the game would refuse
  py dcck.py floor-new   <project> <dungeon> <floor> [name]
  py dcck.py floor-room  <project> <dungeon> <floor> <x> <y> <w> <h>
  py dcck.py floor-paint <project> <dungeon> <floor> <tool> <cells...>
        tools: corridor door stair_in stair_out spring pillar backdoor erase
        cells: 5,3  or ranges 5-9,3  (columns 5 to 9 on row 3)  or 5,3-8
  py dcck.py floor-capture <project> <capture.json>          copy a floor the game built into the project

<item> is a number or a unique part of a name ("dagger", "258").
The same commands can be dropped into ModManager/inbox/<anything>.json as
  {"commands": [["set", "My Mod", "weapons", "dagger", "attack", "40"], ...]}
while the Creation Kit window is open; results appear in ModManager/outbox/.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dcck_core  # noqa: E402
from dcck_core import KitError, TABLES, key  # noqa: E402
import floorlib as F  # noqa: E402

GLYPH = [(F.STAIR_DOWN, 'v'), (F.STAIR_UP, '^'), (F.URA_ENTRANCE, 'B'), (F.HEAL_SPRING, 'H'), (F.PILLAR, 'o'),
         (F.DOOR, 'D'), (F.CORRIDOR, '#'), (F.ROOM, '.')]


def _floor_path(kit, project, d, f):
    return os.path.join(kit.project_dir(project), 'datapack', *F.doc_path(int(d), int(f)).split('/'))


def _floor_load(kit, project, d, f):
    p = _floor_path(kit, project, d, f)
    if not os.path.isfile(p):
        raise KitError(f'{project} has no floor {f} for dungeon {d} yet (floor-new makes one)')
    with open(p, encoding='utf-8') as fh:
        return json.load(fh)


def _floor_save(kit, project, floor):
    p = _floor_path(kit, project, floor['dungeon'], floor['floor'])
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + '.tmp', 'w', encoding='utf-8') as fh:
        json.dump(F.to_document(floor), fh)
    os.replace(p + '.tmp', p)


def _cells(args):
    out = []
    for a in args:
        c, r = a.split(',')
        cs = range(int(c.split('-')[0]), int(c.split('-')[-1]) + 1)
        rs = range(int(r.split('-')[0]), int(r.split('-')[-1]) + 1)
        out += [(x, y) for y in rs for x in cs]
    return out


def _ascii(floor):
    lines = ['    ' + ''.join(str(c % 10) for c in range(F.N))]
    for r in range(F.N):
        row = ''
        for c in range(F.N):
            flags = floor['cells'][c + r * F.N][1]
            row += next((g for bit, g in GLYPH if flags & bit), ' ')
        lines.append(f'{r:>3} {row}')
    probs = F.problems(floor)
    lines.append('legend: . room  D door  # corridor  v way in  ^ way out  H spring  o pillar  B back-floor door')
    lines.append('problems: ' + ('; '.join(probs) if probs else 'none - ready to play'))
    return '\n'.join(lines)


def _item(kit, table, arg):
    s = str(arg).strip()
    if s.isdigit():
        return int(s)
    hits = [h for h in kit.find_items(s, table)]
    exact = [h for h in hits if h[2].lower() == s.lower()]
    if len(exact) == 1 or len(hits) == 1:
        return (exact or hits)[0][1]
    if not hits:
        raise KitError(f'no item matching "{s}" in {table}')
    raise KitError(f'"{s}" matches {len(hits)} items: ' + ', '.join(f'{h[1]} {h[2]}' for h in hits[:12]))


def _proj(arg):
    return None if arg in ('-', '', None) else arg


def run(kit, argv):
    """Run one command; returns printable text. Raises KitError for user mistakes."""
    if not argv:
        return __doc__
    cmd, a = argv[0].lower(), [str(x) for x in argv[1:]]
    need = {'new': 1, 'find': 1, 'show': 3, 'set': 5, 'reset': 3, 'changes': 1, 'text-find': 3, 'text-set': 4, 'test': 1,
            'floor-show': 3, 'floor-new': 3, 'floor-room': 7, 'floor-paint': 5, 'floor-capture': 2}
    if len(a) < need.get(cmd, 0):
        raise KitError(f'"{cmd}" needs {need[cmd]} argument(s); run with no arguments for help')
    if cmd == 'projects':
        return '\n'.join(f'{p.id}  [{"on" if p.id in kit.mgr.state["enabled"] else "off"}]  {p.description}' for p in kit.projects()) or '(none yet)'
    if cmd == 'new':
        return 'created ' + kit.new_project(a[0], a[1] if len(a) > 1 else '')
    if cmd == 'tables':
        return '\n'.join(f'{k:12} {v[2]}' for k, v in TABLES.items())
    if cmd == 'find':
        hits = kit.find_items(a[0], a[1] if len(a) > 1 else None)
        return '\n'.join(f'{t:12} {n:4} {nm}' for t, n, nm in hits) or 'nothing found'
    if cmd == 'show':
        t = a[1]
        n = _item(kit, t, a[2])
        row = kit.row(_proj(a[0]), t, n)
        base = kit.row(None, t, n)
        lines = [f'{t} {n} {kit.label(t, n)}']
        for k, v in row.items():
            if k != key(t):
                mark = '' if base.get(k) == v else f'   (original {json.dumps(base.get(k))})'
                lines.append(f'  {k:16} {json.dumps(v)}{mark}')
        return '\n'.join(lines)
    if cmd == 'set':
        t = a[1]
        n = _item(kit, t, a[2])
        v = kit.set_field(_proj(a[0]), t, n, a[3], ' '.join(a[4:]))
        return f'{a[0]}: {t} {n} {kit.label(t, n)} {a[3]} = {json.dumps(v)}'
    if cmd == 'reset':
        n = _item(kit, a[1], a[2])
        kit.reset_row(_proj(a[0]), a[1], n)
        return f'{a[0]}: {a[1]} {n} {kit.label(a[1], n)} back to the original'
    if cmd == 'changes':
        ch = kit.changes(a[0])
        out = []
        for t, n, k, old, new in ch:
            label = f'{t} {n} {kit.label(t, n)}' if t != 'text' else f'text {n}'
            out.append(f'{label} {k}: {json.dumps(old, ensure_ascii=False)} -> {json.dumps(new, ensure_ascii=False)}')
        return '\n'.join(out) or 'no changes'
    if cmd == 'text-find':
        hits = kit.find_text(_proj(a[0]), a[1], ' '.join(a[2:]))
        return '\n'.join(f'{k}: {v}' for k, v in hits) or 'nothing found'
    if cmd == 'text-set':
        kit.set_text(_proj(a[0]), a[1], a[2], ' '.join(a[3:]))
        return f'{a[0]}: {a[1]} {a[2]} set'
    if cmd == 'refresh-base':
        kit.refresh_base()
        return 'base data refreshed'
    if cmd == 'floor-show':
        return _ascii(_floor_load(kit, a[0], a[1], a[2]))
    if cmd == 'floor-new':
        fl = F.new_floor(int(a[1]), int(a[2]))
        fl['name'] = ' '.join(a[3:])
        _floor_save(kit, a[0], fl)
        return f'new empty floor {a[2]} for dungeon {a[1]} in {a[0]}'
    if cmd == 'floor-room':
        fl = _floor_load(kit, a[0], a[1], a[2])
        try:
            F.add_room(fl, int(a[3]), int(a[4]), int(a[5]), int(a[6]))
        except ValueError as e:
            raise KitError(str(e))
        _floor_save(kit, a[0], fl)
        return _ascii(fl)
    if cmd == 'floor-paint':
        fl = _floor_load(kit, a[0], a[1], a[2])
        msgs = [F.paint(fl, a[3], c, r) for c, r in _cells(a[4:])]
        _floor_save(kit, a[0], fl)
        return 'results: ' + ', '.join(sorted(set(msgs))) + '\n' + _ascii(fl)
    if cmd == 'floor-capture':
        name = os.path.basename(a[1])
        with open(os.path.join(kit.mgr.run_dir, 'save', 'dcck', 'floors', name), encoding='utf-8') as fh:
            fl = F.from_capture(json.load(fh))
        _floor_save(kit, a[0], fl)
        return f'copied {name} into {a[0]} as dungeon {fl["dungeon"]} floor {fl["floor"]}\n' + _ascii(fl)
    if cmd == 'test':
        opts = dict(x.split('=', 1) for x in a[1:] if '=' in x)
        give = [g for g in opts.get('give', '').split(',') if g]
        kit.test_in_game(a[0], give=give, jump=opts.get('jump', 'dungeon:0'))
        return f'started the game with {a[0]}'
    raise KitError(f'unknown command "{cmd}"; run with no arguments for help')


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    kit = dcck_core.Kit(HERE)
    try:
        print(run(kit, sys.argv[1:]))
    except KitError as e:
        print('error:', e)
        sys.exit(1)


if __name__ == '__main__':
    main()
