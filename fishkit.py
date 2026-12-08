"""Dark Cloud Fishing Editor - the Fishing Overhaul mod's data\\fishing.json, without writing JSON.

    pyw fishkit.py                 the editor (also: Creation Kit, "Fishing...")
    py  fishkit.py --check FILE    checks a fishing.json; exit 1 on errors

It starts from the game's own fishing data (mods\\Fishing Overhaul\\defaults\\fishing.json, which the game writes
with KZ_FISHING_EXPORT), puts the chosen mod's data\\fishing.json over it the way the game does, and saves the whole
thing into that mod. With the game running from the Mod Manager the change reaches it at once: the guide, tackle
and prizes at once, the fish in the water at your next visit to the spot.
"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

BAITS = ['Evy', 'Mimi', 'Prickly', 'Throbbing Cherry', 'Gooey Peach', 'Bomb Nuts', 'Poisonous Apple', 'Mellow Banana',
         'Carrot', 'Potato Cake', 'Minon', 'Battan', 'Petite Fish']
TIMES = ['day', 'evening', 'night', 'morning']
WEATHERS = ['clear', 'rain', 'storm', 'snow', 'sand']
SEASONS = ['spring', 'summer', 'autumn', 'winter']
GOALS = ['kinds', 'legends', 'catches', 'fish', 'all']
MODELS = ['Bobo', 'Gobbler', 'Nonky', 'Kaji', 'Baku Baku', 'Mardan Garayan', 'Gummy', 'Niler', 'Umadakara (unused)',
          'Umadakara', 'Tarton', 'Piccoly', 'Bon', 'Hamahama', 'Negie', 'Den', 'Heela', 'Baron Garayan']
MAX_FISH, MAX_RODS, MAX_LURES, MAX_PRIZES, MAX_SLOTS = 46, 8, 16, 32, 6
OVERHAUL = 'Fishing Overhaul'


# ---------------------------------------------------------------- the data (no GUI)

def defaults_path(mods_root):
    return os.path.join(mods_root, OVERHAUL, 'defaults', 'fishing.json')


def load_json(path):
    with open(path, encoding='utf-8-sig') as f:
        return json.load(f)


def merge(base, top):
    """`top` over `base` as the game reads a fishing.json over its defaults: fish and spots by number, field by
    field; rods, lures, prizes and ranks as whole lists (rods and ranks only when not empty)."""
    out = copy.deepcopy(base)
    out.setdefault('fish', {})
    out.setdefault('spots', {})
    if 'fights' in top:
        out['fights'] = bool(top['fights'])
    for key in ('fish', 'spots'):
        for k, v in (top.get(key) or {}).items():
            if isinstance(v, dict):
                out[key].setdefault(str(int(k)), {}).update(copy.deepcopy(v))
    for key in ('rods', 'lures', 'prizes', 'ranks'):
        if isinstance(top.get(key), list) and (top[key] or key in ('lures', 'prizes')):
            out[key] = copy.deepcopy(top[key])
    return out


def fish_name(data, fid):
    f = data.get('fish', {}).get(str(fid))
    return f.get('name', f'fish {fid}') if f else f'fish {fid} (missing)'


def odds_now(data, spot, time, weather=None, season=None, lure=None):
    """Each fish's chance (0..1) per slot at a spot, as the game picks them."""
    weights = []
    for s in data['spots'][str(spot)].get('fish', []):
        w = float(s.get('weight', 1)) * float(s.get('time', {}).get(time, 1))
        if weather is not None:
            w *= float(s.get('weather', {}).get(weather, 1))
        if season is not None:
            w *= float(s.get('season', {}).get(season, 1))
        if lure is not None:
            f = data['fish'].get(str(s.get('fish')), {})
            w *= float(lure.get('legend', 1)) if f.get('legend') else 1.0
            w *= float((lure.get('fish') or {}).get(str(s.get('fish')), 1))
        weights.append((s.get('fish'), max(0.0, w)))
    total = sum(w for _, w in weights)
    return [(fid, (w / total if total > 0 else 0.0)) for fid, w in weights]


def check(data):
    """(errors, warnings): errors the game would skip or misread, warnings that are allowed but likely mistakes."""
    errors, warnings = [], []
    fish = data.get('fish', {})
    if not isinstance(fish, dict) or not isinstance(data.get('spots', {}), dict):
        return ['"fish" and "spots" must be objects keyed by number'], []
    for k, f in fish.items():
        where = f'fish {k} ({f.get("name", "?")})'
        if not k.isdigit() or not 0 <= int(k) < MAX_FISH:
            errors.append(f'{where}: the number must be 0 to {MAX_FISH - 1}')
            continue
        like = f.get('looks_like')
        if int(k) > 22 and like is None:
            errors.append(f'{where}: a new fish needs "looks_like" (0-17), or it cannot swim')
        if like is not None and not (isinstance(like, int) and 0 <= like < 18):
            errors.append(f'{where}: looks_like must be 0 to 17')
        size = f.get('size', [1, 2])
        if not (isinstance(size, list) and len(size) == 2 and 0 < size[0] < size[1]):
            errors.append(f'{where}: size must be [usual, largest] with usual below largest')
        pts = f.get('points', [0, 0])
        if not (isinstance(pts, list) and len(pts) == 2 and 0 <= pts[0] <= pts[1] <= 9999):
            errors.append(f'{where}: points must be [least, most], 0 to 9999')
        if not 0 <= float(f.get('fight', 0.3)) <= 1.5:
            errors.append(f'{where}: fight must be 0 to 1.5')
        bait = f.get('bait', {})
        for b, v in bait.items():
            if b.lower() not in [x.lower() for x in BAITS]:
                errors.append(f'{where}: no bait called "{b}"')
            elif not 0 <= float(v) <= 1:
                errors.append(f'{where}: bait {b} must be 0 to 1')
        if not any(float(v) > 0 for v in bait.values()) and k != '8':  # 8: the game's unused Umadakara
            warnings.append(f'{where}: takes no bait, so it never bites')
    swimming = set()
    for k, spot in data.get('spots', {}).items():
        where = f'spot {k} ({spot.get("name", "?")})'
        if not k.isdigit() or int(k) > 15:
            errors.append(f'{where}: the number must be 0 to 15 (the game has 0-4)')
            continue
        if not 1 <= int(spot.get('count', 4)) <= MAX_SLOTS:
            errors.append(f'{where}: count must be 1 to {MAX_SLOTS}')
        if not spot.get('fish'):
            warnings.append(f'{where}: no fish listed, so the game\'s own pick is used')
        for s in spot.get('fish', []):
            fid = s.get('fish')
            if str(fid) not in fish:
                errors.append(f'{where}: fish {fid} is not in the fish list')
            swimming.add(str(fid))
            if float(s.get('weight', 1)) < 0:
                errors.append(f'{where}: fish {fid} has a weight below 0')
            for group, keys in (('time', TIMES), ('weather', WEATHERS), ('season', SEASONS)):
                for name in (s.get(group) or {}):
                    if name.lower() not in keys:
                        errors.append(f'{where}: fish {fid}: no {group} called "{name}" ({", ".join(keys)})')
        if spot.get('fish') and all(w <= 0 for t in TIMES for _, w in odds_now(data, k, t)):
            errors.append(f'{where}: every fish has weight 0 at every hour')
    for k, f in fish.items():
        if k not in swimming and k != '8':
            warnings.append(f'fish {k} ({f.get("name", "?")}) swims at no spot, so the guide does not list it')
    rods, lures = data.get('rods', []), data.get('lures', [])
    if not rods:
        errors.append('there must be at least one rod (the first is the one everyone starts with)')
    if len(rods) > MAX_RODS:
        errors.append(f'at most {MAX_RODS} rods')
    if rods and int(rods[0].get('price', 0)) != 0:
        warnings.append('the first rod is free whatever its price says')
    for i, r in enumerate(rods):
        if not 0.5 <= float(r.get('line', 1)) <= 3 or not 0.5 <= float(r.get('reel', 1)) <= 3:
            errors.append(f'rod {i} ({r.get("name")}): line and reel must be 0.5 to 3')
    if len(lures) > MAX_LURES:
        errors.append(f'at most {MAX_LURES} lures')
    for i, lure in enumerate(lures):
        for fid in (lure.get('fish') or {}):
            if str(fid) not in fish:
                errors.append(f'lure {i} ({lure.get("name")}): fish {fid} is not in the fish list')
    prizes = data.get('prizes', [])
    if len(prizes) > MAX_PRIZES:
        errors.append(f'at most {MAX_PRIZES} prizes')
    given_lures = set()
    for i, p in enumerate(prizes):
        where = f'prize {i} ({p.get("goal")} {p.get("count", 1)})'
        if p.get('goal', 'kinds') not in GOALS:
            errors.append(f'{where}: goal must be one of {", ".join(GOALS)}')
        if p.get('goal') == 'fish' and str(p.get('fish')) not in fish:
            errors.append(f'{where}: fish {p.get("fish")} is not in the fish list')
        if p.get('lure', -1) >= len(lures):
            errors.append(f'{where}: there is no lure {p.get("lure")}')
        if p.get('rod', -1) >= len(rods):
            errors.append(f'{where}: there is no rod {p.get("rod")}')
        if not (p.get('item', 0) > 0 or p.get('lure', -1) >= 0 or p.get('rod', -1) >= 0 or p.get('points', 0) > 0):
            warnings.append(f'{where}: gives nothing')
        given_lures.add(p.get('lure', -1))
    for i, lure in enumerate(lures):
        if i not in given_lures:
            warnings.append(f'lure {i} ({lure.get("name")}): no prize gives it, so no one can have it')
    kinds = [int(r.get('kinds', 0)) for r in data.get('ranks', [])]
    if kinds != sorted(kinds):
        errors.append('ranks must go from the fewest kinds of fish to the most')
    return errors, warnings


# ---------------------------------------------------------------- the editor window

def run_gui(mods_root=None):
    import tkinter as tk
    from tkinter import ttk, messagebox, simpledialog

    class RowDialog(simpledialog.Dialog):
        """Edits one row: fields is [(key, label, kind)], kind: str, int, float, bool or a list of choices."""

        def __init__(self, parent, title, fields, values):
            self.fields, self.values, self.vars, self.result = fields, values, {}, None
            super().__init__(parent, title)

        def body(self, master):
            for r, (key, label, kind) in enumerate(self.fields):
                ttk.Label(master, text=label).grid(row=r, column=0, sticky='w', padx=4, pady=2)
                v = self.values.get(key, '')
                if kind == 'bool':
                    var = tk.BooleanVar(value=bool(v))
                    ttk.Checkbutton(master, variable=var).grid(row=r, column=1, sticky='w')
                elif isinstance(kind, list):
                    var = tk.StringVar(value=str(v))
                    ttk.Combobox(master, textvariable=var, values=kind, width=30).grid(row=r, column=1, sticky='w')
                else:
                    var = tk.StringVar(value='' if v is None else str(v))
                    ttk.Entry(master, textvariable=var, width=34).grid(row=r, column=1, sticky='w')
                self.vars[key] = (var, kind)
            return None

        def validate(self):
            out = {}
            try:
                for key, (var, kind) in self.vars.items():
                    v = var.get()
                    out[key] = (int(v) if kind == 'int' else float(v) if kind == 'float' else v)
            except ValueError as e:
                messagebox.showerror('Fishing Editor', f'Not a number: {e}', parent=self)
                return False
            self.result = out
            return True

    class Kit:
        def __init__(self, root, mods_root):
            import dcmm_core as core
            self.root, self.mgr = root, core.Manager(HERE, log=lambda s: None)
            self.mods_root = mods_root or self.mgr.settings['mods']
            root.title('Dark Cloud Fishing Editor')
            root.geometry('1180x720')
            top = ttk.Frame(root, padding=8)
            top.pack(fill='x')
            ttk.Label(top, text='Save into mod:').pack(side='left')
            self.target = tk.StringVar()
            self.targetbox = ttk.Combobox(top, textvariable=self.target, state='readonly', width=34)
            self.targetbox.pack(side='left', padx=4)
            self.targetbox.bind('<<ComboboxSelected>>', lambda e: self.load())
            ttk.Button(top, text='New Mod...', command=self.new_mod).pack(side='left', padx=2)
            ttk.Button(top, text='Save', command=self.save).pack(side='right', padx=2)
            ttk.Button(top, text='Check', command=self.show_check).pack(side='right', padx=2)
            ttk.Button(top, text='Reload', command=self.load).pack(side='right', padx=2)
            self.fights = tk.BooleanVar(value=True)
            ttk.Checkbutton(top, text='Fights (off: the game lands every fish by itself)', variable=self.fights,
                            command=lambda: self.data.__setitem__('fights', self.fights.get())).pack(side='right', padx=12)
            self.tabs = ttk.Notebook(root)
            self.tabs.pack(fill='both', expand=True, padx=8)
            self.status = tk.StringVar()
            ttk.Label(root, textvariable=self.status, padding=(8, 4), foreground='#333').pack(fill='x')
            self.build_fish()
            self.build_spots()
            self.build_lists()
            self.fill_targets()
            self.load()

        # ---- mods and files
        def fill_targets(self):
            mods = [m for m in sorted(os.listdir(self.mods_root)) if os.path.isdir(os.path.join(self.mods_root, m))
                    and not m.startswith(('.', '_'))]
            self.targetbox['values'] = mods
            enabled = [m.id for m in self.mgr.enabled_mods()] if self.mods_root == self.mgr.settings['mods'] else []
            having = [m for m in enabled if os.path.isfile(self.file_of(m)) and m != OVERHAUL]
            self.target.set(having[-1] if having else (OVERHAUL if OVERHAUL in mods else (mods[0] if mods else '')))

        def file_of(self, mod):
            return os.path.join(self.mods_root, mod, 'data', 'fishing.json')

        def load(self):
            base_path = defaults_path(self.mods_root)
            if not os.path.isfile(base_path):
                messagebox.showerror('Fishing Editor', f'The game\'s fishing data is missing:\n{base_path}\n\n'
                                     'It comes with the Fishing Overhaul mod.', parent=self.root)
                self.data = {'fish': {}, 'spots': {}, 'rods': [], 'lures': [], 'prizes': [], 'ranks': []}
            else:
                self.data = load_json(base_path)
                mine = self.file_of(self.target.get())
                if os.path.isfile(mine):
                    try:
                        self.data = merge(self.data, load_json(mine))
                    except (ValueError, OSError) as e:
                        messagebox.showerror('Fishing Editor', f'{mine} could not be read:\n{e}', parent=self.root)
            self.fights.set(bool(self.data.get('fights', True)))
            self.refresh_all()
            self.status.set(f'Editing the fishing of "{self.target.get()}". Save writes {self.file_of(self.target.get())}')

        def new_mod(self):
            name = simpledialog.askstring('New Mod', 'Name of the new mod (a folder in mods):', parent=self.root)
            if not name:
                return
            folder = os.path.join(self.mods_root, name.strip())
            if os.path.exists(folder):
                messagebox.showerror('Fishing Editor', 'A mod with that name is there already.', parent=self.root)
                return
            os.makedirs(os.path.join(folder, 'data'))
            with open(os.path.join(folder, 'mod.json'), 'w', encoding='utf-8') as f:
                json.dump({'name': name.strip(), 'version': '0.1', 'author': '', 'description': 'Fishing changes.',
                           'load_after': [OVERHAUL]}, f, indent=2)
            self.fill_targets()
            self.target.set(name.strip())
            self.status.set(f'Made the mod "{name.strip()}". Turn it on in the Mod Manager to play it.')

        def save(self):
            errors, warnings = check(self.data)
            if errors and not messagebox.askyesno('Fishing Editor', 'The check found problems:\n\n' + '\n'.join(errors[:12]) +
                                                  '\n\nSave anyway?', parent=self.root):
                return
            path = self.file_of(self.target.get())
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + '.tmp', 'w', encoding='utf-8', newline='\n') as f:
                json.dump(self.data, f, indent=2)
                f.write('\n')
            os.replace(path + '.tmp', path)
            self.status.set(f'Saved {path}. A game started from the Mod Manager picks it up now (the fish in the '
                            'water at your next visit); otherwise press Play.')

        def show_check(self):
            errors, warnings = check(self.data)
            text = ('No problems.' if not errors and not warnings else '') + \
                ''.join(f'Error: {e}\n' for e in errors) + ''.join(f'Note: {w}\n' for w in warnings)
            messagebox.showinfo('Fishing Editor - Check', text[:3000], parent=self.root)

        def refresh_all(self):
            self.fill_fish()
            self.fill_spot_list()
            for name in self.lists:
                self.fill_list(name)

        # ---- fish
        def build_fish(self):
            tab = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(tab, text='Fish')
            cols = ('id', 'name', 'looks', 'size', 'points', 'fight', 'legend')
            self.fishtree = ttk.Treeview(tab, columns=cols, show='headings', selectmode='browse', height=20)
            for c, w in zip(cols, (40, 150, 130, 80, 90, 50, 60)):
                self.fishtree.heading(c, text=c.title())
                self.fishtree.column(c, width=w, anchor='w')
            self.fishtree.pack(side='left', fill='both', expand=True)
            self.fishtree.bind('<<TreeviewSelect>>', lambda e: self.show_fish())
            form = ttk.Frame(tab, padding=(10, 0))
            form.pack(side='left', fill='y')
            self.fv = {}
            rows = [('name', 'Name'), ('looks_like', 'Looks like'), ('usual', 'Usual size'), ('largest', 'Largest size'),
                    ('pmin', 'Points, least'), ('pmax', 'Points, most'), ('fight', 'Fight (0 a minnow, 1 a legend, max 1.5)')]
            for r, (key, label) in enumerate(rows):
                ttk.Label(form, text=label).grid(row=r, column=0, sticky='w', pady=2)
                var = tk.StringVar()
                if key == 'looks_like':
                    ttk.Combobox(form, textvariable=var, values=[f'{i} {n}' for i, n in enumerate(MODELS)],
                                 state='readonly', width=24).grid(row=r, column=1, sticky='w')
                else:
                    ttk.Entry(form, textvariable=var, width=26).grid(row=r, column=1, sticky='w')
                self.fv[key] = var
            self.legend = tk.BooleanVar()
            ttk.Checkbutton(form, text='Legend (gold in the guide, "Something huge!")', variable=self.legend).grid(
                row=len(rows), column=0, columnspan=2, sticky='w', pady=4)
            ttk.Label(form, text='Bait it takes (0 never .. 1 loves)').grid(row=len(rows) + 1, column=0, columnspan=2,
                                                                          sticky='w', pady=(8, 2))
            self.baitv = {}
            for i, b in enumerate(BAITS):
                ttk.Label(form, text=b).grid(row=len(rows) + 2 + i // 2, column=(i % 2) * 2, sticky='e', padx=2)
            for i, b in enumerate(BAITS):
                var = tk.StringVar()
                ttk.Entry(form, textvariable=var, width=6).grid(row=len(rows) + 2 + i // 2, column=(i % 2) * 2 + 1,
                                                                sticky='w')
                self.baitv[b] = var
            bar = ttk.Frame(form)
            bar.grid(row=len(rows) + 10, column=0, columnspan=4, sticky='w', pady=10)
            ttk.Button(bar, text='Apply', command=self.apply_fish).pack(side='left', padx=2)
            ttk.Button(bar, text='New Fish', command=self.new_fish).pack(side='left', padx=2)

        def fill_fish(self, select=None):
            self.fishtree.delete(*self.fishtree.get_children())
            for k in sorted(self.data['fish'], key=int):
                f = self.data['fish'][k]
                like = f.get('looks_like')
                self.fishtree.insert('', 'end', iid=k, values=(
                    k, f.get('name', ''), MODELS[like] if isinstance(like, int) and 0 <= like < 18 else '?',
                    '{}-{}'.format(*f.get('size', ['?', '?'])), '{}-{}'.format(*f.get('points', ['?', '?'])),
                    f.get('fight', ''), 'yes' if f.get('legend') else ''))
            if select is not None and self.fishtree.exists(select):
                self.fishtree.selection_set(select)
                self.fishtree.see(select)

        def show_fish(self):
            sel = self.fishtree.selection()
            if not sel:
                return
            f = self.data['fish'][sel[0]]
            like = f.get('looks_like', 0)
            size, pts = f.get('size', [10, 20]), f.get('points', [10, 30])
            for key, val in (('name', f.get('name', '')), ('looks_like', f'{like} {MODELS[like]}' if 0 <= like < 18 else ''),
                             ('usual', size[0]), ('largest', size[1]), ('pmin', pts[0]), ('pmax', pts[1]),
                             ('fight', f.get('fight', 0.3))):
                self.fv[key].set(str(val))
            self.legend.set(bool(f.get('legend')))
            bait = {k.lower(): v for k, v in (f.get('bait') or {}).items()}
            for b, var in self.baitv.items():
                var.set(str(bait.get(b.lower(), 0)))

        def apply_fish(self):
            sel = self.fishtree.selection()
            if not sel:
                return
            try:
                f = self.data['fish'][sel[0]]
                f['name'] = self.fv['name'].get().strip() or f.get('name', '')
                f['looks_like'] = int(self.fv['looks_like'].get().split()[0])
                f['size'] = [float(self.fv['usual'].get()), float(self.fv['largest'].get())]
                f['points'] = [int(self.fv['pmin'].get()), int(self.fv['pmax'].get())]
                f['fight'] = float(self.fv['fight'].get())
                f['legend'] = self.legend.get()
                f['bait'] = {b: float(v.get()) for b, v in self.baitv.items() if float(v.get() or 0) > 0}
            except (ValueError, IndexError) as e:
                messagebox.showerror('Fishing Editor', f'Not a number: {e}', parent=self.root)
                return
            self.fill_fish(select=sel[0])
            self.status.set(f'Changed {f["name"]} (not saved yet).')

        def new_fish(self):
            free = [i for i in range(23, MAX_FISH) if str(i) not in self.data['fish']]
            if not free:
                messagebox.showerror('Fishing Editor', f'All {MAX_FISH} fish numbers are used.', parent=self.root)
                return
            k = str(free[0])
            self.data['fish'][k] = {'name': 'New Fish', 'looks_like': 1, 'size': [10, 20], 'points': [20, 50],
                                    'bait': {'Evy': 1}, 'fight': 0.3, 'legend': False}
            self.fill_fish(select=k)
            self.status.set(f'Made fish {k}. Add it to a spot on the Spots page so it swims somewhere.')

        # ---- spots
        def build_spots(self):
            tab = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(tab, text='Spots')
            top = ttk.Frame(tab)
            top.pack(fill='x')
            ttk.Label(top, text='Spot:').pack(side='left')
            self.spot = tk.StringVar()
            self.spotbox = ttk.Combobox(top, textvariable=self.spot, state='readonly', width=24)
            self.spotbox.pack(side='left', padx=4)
            self.spotbox.bind('<<ComboboxSelected>>', lambda e: self.show_spot())
            self.sv = {k: tk.StringVar() for k in ('name', 'count', 'rain_bonus')}
            for key, label in (('name', 'Name'), ('count', 'Fish at once (1-6)'), ('rain_bonus', 'More when wet')):
                ttk.Label(top, text=label).pack(side='left', padx=(12, 2))
                ttk.Entry(top, textvariable=self.sv[key], width=12 if key == 'name' else 4).pack(side='left')
            ttk.Button(top, text='Apply', command=self.apply_spot).pack(side='left', padx=8)
            cols = ('fish', 'weight', 'time', 'weather', 'season')
            self.spawntree = ttk.Treeview(tab, columns=cols, show='headings', selectmode='browse', height=10)
            for c, w in zip(cols, (180, 60, 260, 260, 220)):
                self.spawntree.heading(c, text=c.title())
                self.spawntree.column(c, width=w, anchor='w')
            self.spawntree.pack(fill='x', pady=6)
            self.spawntree.bind('<Double-1>', lambda e: self.edit_spawn())
            bar = ttk.Frame(tab)
            bar.pack(fill='x')
            ttk.Button(bar, text='Add Fish...', command=lambda: self.edit_spawn(new=True)).pack(side='left', padx=2)
            ttk.Button(bar, text='Edit...', command=self.edit_spawn).pack(side='left', padx=2)
            ttk.Button(bar, text='Remove', command=self.remove_spawn).pack(side='left', padx=2)
            ttk.Label(bar, text='Weights are relative; time, weather and season multiply them (1 = no change, '
                               '0 = never).', foreground='#555').pack(side='left', padx=12)
            ttk.Label(tab, text='Chances per fish now (clear weather, any season):').pack(anchor='w', pady=(8, 0))
            self.preview = tk.Text(tab, height=10, font=('Consolas', 9))
            self.preview.pack(fill='both', expand=True)

        def fill_spot_list(self):
            keys = sorted(self.data['spots'], key=int)
            self.spotbox['values'] = [f'{k} {self.data["spots"][k].get("name", "")}' for k in keys]
            if keys and not self.spot.get():
                self.spot.set(self.spotbox['values'][0])
            self.show_spot()

        def spot_key(self):
            return self.spot.get().split()[0] if self.spot.get() else None

        def show_spot(self):
            k = self.spot_key()
            self.spawntree.delete(*self.spawntree.get_children())
            if k is None or k not in self.data['spots']:
                return
            spot = self.data['spots'][k]
            for key in self.sv:
                self.sv[key].set(str(spot.get(key, '')))
            fmt = lambda d, keys: ' '.join(f'{n[:3]} {d.get(n, 1):g}' for n in keys if float(d.get(n, 1)) != 1) or '-'
            for i, s in enumerate(spot.get('fish', [])):
                self.spawntree.insert('', 'end', iid=str(i), values=(
                    f'{s.get("fish")} {fish_name(self.data, s.get("fish"))}', s.get('weight', 1),
                    fmt(s.get('time', {}), TIMES), fmt(s.get('weather', {}), WEATHERS), fmt(s.get('season', {}), SEASONS)))
            self.preview.delete('1.0', 'end')
            lines = [f'{"":22}' + ''.join(f'{t:>10}' for t in TIMES)]
            table = {t: dict(odds_now(self.data, k, t, 'clear')) for t in TIMES}
            for fid in dict.fromkeys(s.get('fish') for s in spot.get('fish', [])):
                lines.append(f'{fish_name(self.data, fid)[:21]:22}' + ''.join(f'{table[t].get(fid, 0) * 100:9.1f}%' for t in TIMES))
            self.preview.insert('end', '\n'.join(lines))

        def apply_spot(self):
            k = self.spot_key()
            if k is None:
                return
            try:
                spot = self.data['spots'][k]
                spot['name'] = self.sv['name'].get().strip() or spot.get('name', '')
                spot['count'] = int(self.sv['count'].get())
                spot['rain_bonus'] = int(self.sv['rain_bonus'].get() or 0)
            except ValueError as e:
                messagebox.showerror('Fishing Editor', f'Not a number: {e}', parent=self.root)
                return
            self.fill_spot_list()

        def edit_spawn(self, new=False):
            k = self.spot_key()
            if k is None:
                return
            fish = self.data['spots'][k].setdefault('fish', [])
            sel = self.spawntree.selection()
            if not new and not sel:
                return
            s = {'fish': 0, 'weight': 10} if new else fish[int(sel[0])]
            fields = [('fish', 'Fish', [f'{fid} {fish_name(self.data, fid)}' for fid in sorted(self.data['fish'], key=int)]),
                      ('weight', 'Weight', 'float')]
            values = {'fish': f'{s.get("fish")} {fish_name(self.data, s.get("fish"))}', 'weight': s.get('weight', 1)}
            for group, keys in (('time', TIMES), ('weather', WEATHERS), ('season', SEASONS)):
                for n in keys:
                    fields.append((f'{group}.{n}', f'{group.title()}: {n}', 'float'))
                    values[f'{group}.{n}'] = (s.get(group) or {}).get(n, 1)
            d = RowDialog(self.root, 'Fish at this spot', fields, values)
            if d.result is None:
                return
            row = {'fish': int(str(d.result['fish']).split()[0]), 'weight': d.result['weight']}
            for group, keys in (('time', TIMES), ('weather', WEATHERS), ('season', SEASONS)):
                row[group] = {n: d.result[f'{group}.{n}'] for n in keys}
            if new:
                fish.append(row)
            else:
                fish[int(sel[0])] = row
            self.show_spot()

        def remove_spawn(self):
            k, sel = self.spot_key(), self.spawntree.selection()
            if k is not None and sel:
                del self.data['spots'][k]['fish'][int(sel[0])]
                self.show_spot()

        # ---- rods, lures, prizes, ranks: lists of rows
        LISTS = {
            'rods': ('Rods', [('name', 'Name', 'str'), ('price', 'Price (fishing points)', 'int'),
                              ('line', 'Line strength (1 = the first rod)', 'float'), ('reel', 'Reel speed', 'float')]),
            'lures': ('Lures', [('name', 'Name', 'str'), ('legend', 'Legends times', 'float'),
                                ('size', 'Bigger fish (0-1)', 'float'), ('points', 'Points times', 'float'),
                                ('fish', 'Fish times, as id:times, ...', 'str')]),
            'prizes': ('Prizes', [('goal', 'Goal', GOALS), ('count', 'How many', 'int'), ('fish', 'Fish (goal "fish")', 'int'),
                                  ('item', 'Game item number (0 none)', 'int'), ('lure', 'Lure number (-1 none)', 'int'),
                                  ('rod', 'Rod number (-1 none)', 'int'), ('points', 'Fishing points', 'int')]),
            'ranks': ('Ranks', [('name', 'Name', 'str'), ('kinds', 'Kinds of fish caught', 'int')]),
        }

        def build_lists(self):
            self.lists = {}
            tackle = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(tackle, text='Tackle')
            prizes = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(prizes, text='Prizes and Ranks')
            for name, parent in (('rods', tackle), ('lures', tackle), ('prizes', prizes), ('ranks', prizes)):
                title, fields = self.LISTS[name]
                box = ttk.LabelFrame(parent, text=title, padding=4)
                box.pack(fill='both', expand=True, pady=4)
                cols = ['#'] + [f[0] for f in fields]
                tree = ttk.Treeview(box, columns=cols, show='headings', selectmode='browse', height=6)
                for c in cols:
                    tree.heading(c, text=c.title())
                    tree.column(c, width=40 if c == '#' else 120, anchor='w')
                tree.pack(side='left', fill='both', expand=True)
                tree.bind('<Double-1>', lambda e, n=name: self.edit_row(n))
                bar = ttk.Frame(box)
                bar.pack(side='left', fill='y', padx=4)
                ttk.Button(bar, text='Add...', command=lambda n=name: self.edit_row(n, new=True)).pack(fill='x', pady=1)
                ttk.Button(bar, text='Edit...', command=lambda n=name: self.edit_row(n)).pack(fill='x', pady=1)
                ttk.Button(bar, text='Remove', command=lambda n=name: self.remove_row(n)).pack(fill='x', pady=1)
                ttk.Button(bar, text='Up', command=lambda n=name: self.move_row(n, -1)).pack(fill='x', pady=1)
                ttk.Button(bar, text='Down', command=lambda n=name: self.move_row(n, 1)).pack(fill='x', pady=1)
                self.lists[name] = tree

        @staticmethod
        def cell(key, v):
            if key == 'fish' and isinstance(v, dict):
                return ', '.join(f'{k}:{x:g}' for k, x in v.items())
            return '' if v is None else str(v)

        def fill_list(self, name):
            tree, fields = self.lists[name], self.LISTS[name][1]
            tree.delete(*tree.get_children())
            for i, row in enumerate(self.data.setdefault(name, [])):
                tree.insert('', 'end', iid=str(i), values=[i] + [self.cell(f[0], row.get(f[0])) for f in fields])

        def edit_row(self, name, new=False):
            rows, fields = self.data.setdefault(name, []), self.LISTS[name][1]
            sel = self.lists[name].selection()
            if not new and not sel:
                return
            row = {} if new else rows[int(sel[0])]
            blank = {'goal': 'kinds', 'count': 1, 'fish': -1, 'item': 0, 'lure': -1, 'rod': -1, 'points': 0}                 if name == 'prizes' else {'line': 1, 'reel': 1, 'legend': 1, 'size': 0, 'points': 1, 'price': 0, 'kinds': 0}
            values = {f[0]: self.cell(f[0], row.get(f[0], blank.get(f[0], ''))) for f in fields}
            d = RowDialog(self.root, title=self.LISTS[name][0], fields=fields, values=values)
            if d.result is None:
                return
            out = dict(d.result)
            if name == 'lures':
                boosts = {}
                for part in str(out.get('fish', '')).replace(' ', '').split(','):
                    if ':' in part:
                        k, x = part.split(':', 1)
                        boosts[str(int(k))] = float(x)
                out['fish'] = boosts
            if new:
                rows.append(out)
            else:
                rows[int(sel[0])] = out
            self.fill_list(name)

        def remove_row(self, name):
            sel = self.lists[name].selection()
            if sel:
                del self.data[name][int(sel[0])]
                self.fill_list(name)

        def move_row(self, name, step):
            sel = self.lists[name].selection()
            if not sel:
                return
            i, rows = int(sel[0]), self.data[name]
            j = i + step
            if 0 <= j < len(rows):
                rows[i], rows[j] = rows[j], rows[i]
                self.fill_list(name)
                self.lists[name].selection_set(str(j))

    root = tk.Tk()
    try:
        ttk.Style().theme_use('vista' if os.name == 'nt' else 'clam')
    except tk.TclError:
        pass
    kit = Kit(root, mods_root)
    return root, kit


def main(argv):
    if len(argv) >= 2 and argv[0] == '--check':
        errors, warnings = check(load_json(argv[1]))
        for e in errors:
            print('error:', e)
        for w in warnings:
            print('note:', w)
        print('fishing.json:', 'ok' if not errors else f'{len(errors)} error(s)')
        return 1 if errors else 0
    root, _ = run_gui()
    root.mainloop()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
