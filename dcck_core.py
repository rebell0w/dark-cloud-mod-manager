"""Dark Cloud Creation Kit - core (no GUI).  Used by the editor window AND the command line (dcck.py),
so a person and a script can work on the same project at the same time.

A project is a mod folder in the mods folder:
  mods/<Project>/mod.json
  mods/<Project>/datapack/gameplay/items/<table>.json   whole tables, only those the project changed
  mods/<Project>/lang/<language>.json                   only the messages the project changed
The Mod Manager installs these into the game (datapacks/ beside the data folder, and save/lang/).

The unchanged ("base") game data comes from the built game itself:
  darkcloud.exe --export-gameplay <base>       (item tables, no disc needed)
  darkcloud.exe --data <data> --export-text <base>/lang
"""
import copy
import json
import os
import re
import subprocess

import dcmm_core

TABLES = {   # name: (file under gameplay/items, rows key, friendly title)
    'weapons': ('weapons.json', 'weapons', 'Weapons'),
    'attachments': ('attachments.json', 'attachments', 'Attachments & Gems'),
    'items': ('items.json', 'items', 'Items'),
    'prices': ('prices.json', 'prices', 'Prices'),
    'bait': ('bait.json', 'bait', 'Fishing Bait'),
    'item_common': ('item_common.json', 'records', 'Item Info (icons, models)'),
    'shops': ('shops.json', 'shops', 'Shops'),
    'enemies': ('enemies.json', 'enemies', 'Enemies'),
    'chests': ('chests.json', 'chests', 'Chests'),
}
KEYS = {'shops': 'shop_no', 'enemies': 'monster_no', 'chests': 'list_no'}   # a row's key field; item_no unless listed
OPTIONAL = {'shops': 'Shops (Creation Kit)', 'enemies': 'Enemies (Creation Kit)', 'chests': 'Chests (Creation Kit)'}   # tables only a code mod's game exports
ITEM_LISTS = {('shops', 'goods'): 20, ('chests', 'items'): 127}   # fields holding item lists: their longest
DUNGEONS = ['Divine Beast Cave', 'Wise Owl Forest', 'Shipwreck', 'Sun & Moon Temple', 'Moon Sea', 'Gallery of Time', 'Demon Shaft']
FLOOR_SPLIT = [8, 9, 9, 9, 8, 12, 50]   # the game's floorNum: the first list covers floors up to this one


def key(table):
    return KEYS.get(table, 'item_no')
LOCKED = {'item_common': {'kind', 'index'}, 'weapons': {'owner', 'hole_num'}, 'enemies': {'name_no'},
          'chests': {'dungeon', 'back_floors', 'floor'}}   # the port refuses changes to these
FIELD_HELP = {
    'attack': 'Attack', 'endurance': 'Endurance (defence)', 'speed': 'Speed', 'magic': 'Magic',
    'durability': 'Durability (WHP)', 'attack_max': 'Attack cap', 'magic_max': 'Magic cap',
    'hole': 'Attachment slots', 'hole_num': 'Max slots (locked)', 'owner': 'Owner (locked)',
    'elem': 'Elements', 'vs_monster': 'Anti-monster stats', 'exp_base': 'Level-up exp (base)',
    'exp_per_level': 'Level-up exp (per level)', 'buildup_mask0': 'Build-up mask 0', 'buildup_mask1': 'Build-up mask 1',
    'buy_price': 'Buy price', 'sell_price': 'Sell price', 'radius': 'Fish notice radius',
    'vol': 'Effect amount', 'stack_kind': 'Stacking (0 multi, 1 single, 2 never)', 'sort_key': 'Menu group',
    'use_flags': 'Use flags (0x20 status, 0x40 HP, 0x80 water)', 'kind_flags': 'Kind flags (4 consumable, 0x10 throw)',
    'icon_index': 'Icon', 'msg': 'Name/description message', 'model': 'Model file',
    'sphere_weapon_no': 'Synth sphere: weapon', 'sphere_level': 'Synth sphere: level',
    'goods': 'Goods (item numbers, up to 20)',
    'max_hp': 'HP', 'defense': 'Defence (taken off each hit)', 'hardness': 'Weapon wear per hit', 'exp': 'Weapon exp',
    'money': 'Money dropped (least)', 'money_chance': 'Money drop chance %', 'drops_items': 'Drops things (0 = never)',
    'attachment_weight': 'Attachment drop weights (5)', 'steal_item': 'Steal item (-1 none)',
    'rare_item': 'Rare drop item (-1 none)', 'status_chance': 'Status hit chance %',
    'item_damage_rate': 'Damage % from items', 'effect_parameter': 'Damage % per attacker (6)',
    'knockback_scale': 'Knockback scale', 'name_no': 'Name (locked)',
    'items': 'Items (small chests take items, big ones weapons; repeat one to make it commoner)',
    'dungeon': 'Dungeon (locked)', 'back_floors': 'Back floors (locked)', 'floor': 'Floors (locked)',
}
OWNERS = {0: 'Toan', 1: 'Xiao', 2: 'Goro', 3: 'Ruby', 4: 'Ungaga', 5: 'Osmond'}


class KitError(Exception):
    pass


def _read_json(path):
    with open(path, encoding='utf-8-sig') as f:
        return json.load(f)


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
        f.write('\n')
    os.replace(tmp, path)


class Kit:
    def __init__(self, home, log=print):
        self.mgr = dcmm_core.Manager(home, log=log)
        self.log = log
        self.base = os.path.join(home, '.base')
        self._names = None

    # ------------------------------------------------------------ base data
    def base_ready(self):
        return all(os.path.isfile(os.path.join(self.base, 'gameplay', 'items', t[0])) for k, t in TABLES.items() if k not in OPTIONAL)

    def refresh_base(self):
        exe = self.mgr.exe
        if not os.path.isfile(exe):
            raise KitError('the PC port is not built yet - run Setup_Chronicle.bat (or Build in the Mod Manager) first')
        self.log('Exporting item tables from the game...')
        r = subprocess.run([exe, '--export-gameplay', self.base], cwd=self.mgr.run_dir, capture_output=True, text=True)
        if r.returncode != 0:
            raise KitError('export-gameplay failed: ' + (r.stderr or r.stdout).strip())
        if os.path.isdir(self.mgr.base_data):
            self.log('Exporting game text...')
            r = subprocess.run([exe, '--data', self.mgr.base_data, '--export-text', os.path.join(self.base, 'lang')],
                               cwd=self.mgr.run_dir, capture_output=True, text=True)
            if r.returncode != 0:
                self.log('text export failed (text editing unavailable): ' + (r.stderr or r.stdout).strip()[:400])
        self.log('Base data ready.')

    # ------------------------------------------------------------ names
    def item_names(self):
        """item_no -> readable name, from the port's enum Item."""
        if self._names is None:
            self._names = {}
            hdr = os.path.join(self.mgr.chronicle, 'port', 'include', 'game', 'itemdata.hpp')
            try:
                text = open(hdr, encoding='utf-8', errors='replace').read()
                body = text[text.index('enum Item {'):]
                body = body[:body.index('};')]
                for name, num in re.findall(r'ITEM_([A-Z0-9_]+)\s*=\s*(\d+)', body):
                    if re.search(r'(_START|_END|_COUNT|_MAX|_NUM)$', name):
                        continue
                    n = int(num)
                    if n not in self._names:
                        pretty = name.lower()
                        kind = ''
                        for pre, k in (('weapon_', ' (weapon)'), ('attach_', ' (attachment)')):
                            if pretty.startswith(pre):
                                pretty, kind = pretty[len(pre):], k
                        self._names[n] = pretty.replace('_', ' ').title() + kind
            except (OSError, ValueError):
                pass
        return self._names

    def name(self, item_no):
        return self.item_names().get(item_no, f'Item {item_no}')

    def enemy_name(self, n):
        """An enemy's name as the lock-on cursor shows it (message 3000 + name_no)."""
        try:
            no = next(r['name_no'] for r in self.base_table('enemies')['enemies'] if r['monster_no'] == n)
            name = self.base_text('en_us').get(f'dun.message.old_data.dungeon.{3000 + no}', '').strip() if no > 0 else ''
        except (KitError, StopIteration):
            name = ''
        return f'{n}: {name}' if name else f'Enemy {n}'

    def chest_name(self, n):
        """A chest list by its dungeon and the floors it covers."""
        try:
            r = next(r for r in self.base_table('chests')['chests'] if r['list_no'] == n)
        except (KitError, StopIteration):
            return f'Chest list {n}'
        d, f = r['dungeon'], r['floor']
        where = DUNGEONS[d] + (' back floors' if r['back_floors'] else '')
        floors = {256: f'floors 1-{FLOOR_SPLIT[d]}', 255: f'floors {FLOOR_SPLIT[d] + 1}+'}.get(f, f'floor {f} only')
        return f'{where}, {floors}'

    def label(self, table, n):
        """A row's readable name: the item's, or for a shop what it sells first."""
        if table == 'enemies':
            return self.enemy_name(n)
        if table == 'chests':
            return self.chest_name(n)
        if table != 'shops':
            return self.name(n)
        try:
            goods = next(r['goods'] for r in self.base_table('shops')['shops'] if r['shop_no'] == n)
        except (KitError, StopIteration):
            return f'Shop {n}'
        first = ', '.join(dict.fromkeys(self.name(g) for g in goods))
        return f'Shop {n}: {first[:60]}' + ('...' if len(first) > 60 else '')

    # ------------------------------------------------------------ projects
    def projects(self):
        return [m for m in self.mgr.mods() if os.path.isdir(os.path.join(m.folder, 'datapack'))
                or os.path.isdir(os.path.join(m.folder, 'lang')) or os.path.isfile(os.path.join(m.folder, '.dcck'))]

    def project_dir(self, project):
        p = os.path.join(self.mgr.settings['mods'], project)
        if not os.path.isdir(p):
            raise KitError(f'no project called "{project}" in {self.mgr.settings["mods"]}')
        return p

    def new_project(self, name, description=''):
        p = self.mgr.new_mod(name)
        for sub in ('datapack', 'lang'):
            os.makedirs(os.path.join(p, sub), exist_ok=True)
        open(os.path.join(p, '.dcck'), 'w').close()
        mj = os.path.join(p, 'mod.json')
        meta = _read_json(mj)
        meta['description'] = description or 'Made with the Dark Cloud Creation Kit.'
        _write_json(mj, meta)
        return os.path.basename(p)

    # ------------------------------------------------------------ tables
    def _table_paths(self, project, table):
        if table not in TABLES:
            raise KitError(f'unknown table "{table}" - one of: {", ".join(TABLES)}')
        f = TABLES[table][0]
        base = os.path.join(self.base, 'gameplay', 'items', f)
        proj = os.path.join(self.project_dir(project), 'datapack', 'gameplay', 'items', f) if project else None
        return base, proj

    def base_table(self, table):
        base, _ = self._table_paths(None, table)
        if not os.path.isfile(base):
            if table in OPTIONAL:
                raise KitError(f'{TABLES[table][2]} needs the "{OPTIONAL[table]}" code mod: turn it on in the Mod Manager, '
                               'Build & Play once, then press "Refresh base data"')
            raise KitError('base data not exported yet - press "Refresh base data" (needs the PC port built)')
        return _read_json(base)

    def table(self, project, table):
        """The table as the project has it (its own copy, else the base)."""
        _, proj = self._table_paths(project, table)
        if proj and os.path.isfile(proj):
            return _read_json(proj)
        return self.base_table(table)

    def rows(self, project, table):
        return self.table(project, table)[TABLES[table][1]]

    def row(self, project, table, item_no):
        for r in self.rows(project, table):
            if r[key(table)] == item_no:
                return r
        raise KitError(f'{TABLES[table][2]} has no row {item_no} ({self.label(table, item_no)})')

    @staticmethod
    def coerce(old, value):
        """Turn text/JSON into the same shape as the field's current value."""
        if isinstance(value, str):
            v = value.strip()
            if isinstance(old, list):
                try:
                    value = json.loads(v if v.startswith('[') else '[' + v + ']')
                except json.JSONDecodeError:
                    raise KitError(f'expected a list like {json.dumps(old)}')
            elif old is None or isinstance(old, str):
                value = None if v.lower() in ('null', 'none', '') else v
            else:
                try:
                    value = json.loads(v.lower() if v.lower() in ('true', 'false') else v)
                except json.JSONDecodeError:
                    raise KitError(f'expected a number, got "{value}"')
        if isinstance(old, list):
            if not isinstance(value, list) or len(value) != len(old):
                raise KitError(f'expected a list of {len(old)} values')
            return [Kit.coerce(o, x) for o, x in zip(old, value)]
        if isinstance(old, bool):
            return bool(value)
        if isinstance(old, int) and not isinstance(old, bool):
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            if not isinstance(value, int):
                raise KitError(f'expected a whole number, got {value!r}')
        if isinstance(old, float) and isinstance(value, (int, float)):
            value = float(value)
        return value

    def set_field(self, project, table, item_no, field, value):
        if not project:
            raise KitError('pick or create a project first - the original game data is never edited')
        if field in LOCKED.get(table, ()):
            raise KitError(f'"{field}" is locked: the game refuses tables that change it (it decides where saves keep the item)')
        doc = copy.deepcopy(self.table(project, table))
        for r in doc[TABLES[table][1]]:
            if r[key(table)] == item_no:
                if field not in r or field == key(table):
                    raise KitError(f'{TABLES[table][2]} rows have no field "{field}" (fields: {", ".join(k for k in r if k != key(table))})')
                r[field] = self.item_list(value, ITEM_LISTS[table, field]) if (table, field) in ITEM_LISTS else self.coerce(r[field], value)
                break
        else:
            raise KitError(f'{TABLES[table][2]} has no row for item {item_no}')
        _, proj = self._table_paths(project, table)
        if doc == self.base_table(table):
            if os.path.isfile(proj):
                os.remove(proj)            # back to vanilla: drop the project's copy
        else:
            _write_json(proj, doc)
        return r[field]

    def item_list(self, value, longest):
        """A shop's goods or a chest's items: item numbers (or text "1,2,3"), each an item the price table has."""
        if isinstance(value, str):
            v = value.strip()
            try:
                value = json.loads(v if v.startswith('[') else '[' + v + ']')
            except json.JSONDecodeError:
                raise KitError('expected item numbers like 148, 149, 150')
        if not isinstance(value, list) or not all(isinstance(x, int) and not isinstance(x, bool) for x in value):
            raise KitError('expected a list of item numbers')
        if len(value) > longest:
            raise KitError(f'at most {longest} items, got {len(value)}')
        priced = {r['item_no'] for r in self.base_table('prices')['prices']}
        bad = [x for x in value if x not in priced]
        if bad:
            raise KitError(f'not items a shop or chest can hold (no price): {", ".join(map(str, bad))}')
        return value

    def reset_row(self, project, table, item_no):
        if not project:
            raise KitError('pick or create a project first')
        base = {r[key(table)]: r for r in self.base_table(table)[TABLES[table][1]]}[item_no]
        for k, v in base.items():
            if k != key(table) and k not in LOCKED.get(table, ()):
                self.set_field(project, table, item_no, k, v)

    def changes(self, project):
        """[(table, item_no, field, base_value, project_value)] + [('text', lang, key, base, new)]"""
        out = []
        for t in TABLES:
            _, proj = self._table_paths(project, t)
            if not os.path.isfile(proj):
                continue
            base = {r[key(t)]: r for r in self.base_table(t)[TABLES[t][1]]}
            for r in _read_json(proj)[TABLES[t][1]]:
                b = base.get(r[key(t)], {})
                for k, v in r.items():
                    if b.get(k) != v:
                        out.append((t, r[key(t)], k, b.get(k), v))
        for lang in self.project_langs(project):
            base = self.base_text(lang)
            for k, v in self.project_text(project, lang).items():
                out.append(('text', lang, k, base.get(k), v))
        return out

    def find_items(self, query, table=None):
        q = query.lower()
        tables = [table] if table else list(TABLES)
        hits = []
        for t in tables:
            try:
                rows = self.base_table(t)[TABLES[t][1]]
            except KitError:
                continue
            for r in rows:
                nm = self.label(t, r[key(t)])
                if q in nm.lower() or q == str(r[key(t)]):
                    hits.append((t, r[key(t)], nm))
        return hits

    # ------------------------------------------------------------ text
    def languages(self):
        d = os.path.join(self.base, 'lang')
        return sorted(f[:-5] for f in os.listdir(d) if f.endswith('.json')) if os.path.isdir(d) else []

    def base_text(self, lang):
        p = os.path.join(self.base, 'lang', lang + '.json')
        if not os.path.isfile(p):
            raise KitError(f'no exported text for {lang} - press "Refresh base data"')
        return _read_json(p)

    def project_langs(self, project):
        d = os.path.join(self.project_dir(project), 'lang')
        return sorted(f[:-5] for f in os.listdir(d) if f.endswith('.json')) if os.path.isdir(d) else []

    def project_text(self, project, lang):
        p = os.path.join(self.project_dir(project), 'lang', lang + '.json')
        return _read_json(p) if os.path.isfile(p) else {}

    def text(self, project, lang):
        merged = dict(self.base_text(lang))
        if project:
            merged.update(self.project_text(project, lang))
        return merged

    def set_text(self, project, lang, key, value):
        if not project:
            raise KitError('pick or create a project first')
        base = self.base_text(lang)
        if key not in base:
            raise KitError(f'no message "{key}" in {lang}')
        p = os.path.join(self.project_dir(project), 'lang', lang + '.json')
        cur = self.project_text(project, lang)
        if value == base[key]:
            cur.pop(key, None)
        else:
            cur[key] = value
        if cur:
            _write_json(p, cur)
        elif os.path.isfile(p):
            os.remove(p)

    def find_text(self, project, lang, query, limit=200):
        q = query.lower()
        out = []
        for k, v in self.text(project, lang).items():
            if q in k.lower() or q in str(v).lower():
                out.append((k, v))
                if len(out) >= limit:
                    break
        return out

    # ------------------------------------------------------------ test
    def test_in_game(self, project, give=(), jump='dungeon:0'):
        """Turn the project on in the Mod Manager, install it and start the game with test hooks."""
        self.mgr.set_enabled(project, True)
        data = self.mgr.deploy_content()
        extra = []
        if jump:
            extra += ['--jump', jump]
        if give:
            extra += ['--give', ','.join(str(g) for g in give)]
        saved = self.mgr.settings.get('launch_args', '')
        self.mgr.settings['launch_args'] = (saved + ' ' + ' '.join(extra)).strip()
        try:
            self.mgr.launch(data, edit_dir=self.project_dir(project))  # F5 edits land in the project
        finally:
            self.mgr.settings['launch_args'] = saved

    def snapshot(self, project):
        """Fingerprint of a project's files, so the window can notice edits made from outside."""
        p = self.project_dir(project) if project else None
        sig = []
        if p:
            for d, _, files in os.walk(p):
                for f in files:
                    if f.endswith('.json'):
                        st = os.stat(os.path.join(d, f))
                        sig.append((os.path.join(d, f), st.st_size, st.st_mtime_ns))
        return sorted(sig)
