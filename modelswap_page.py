"""Mod Manager page for the Model Swap mod: what is swapped now, and a model file put in place of any game model.
The work is done by the mod's own tools\\model_swap.py (run as a separate process, its output goes to the log)."""
import json
import os
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

NO_WINDOW = 0x08000000 if os.name == 'nt' else 0
FILES = [('3D models', '*.fbx *.glb *.gltf *.vrm *.obj *.blend'), ('All files', '*.*')]
KINDS = ['everything', 'party', 'enemy', 'character', 'weapon', 'item', 'town', 'dungeon', 'story', 'other']
ORDER = {k: i for i, k in enumerate(KINDS[1:])}


def python():
    """A console Python for the tool (the manager itself may run under pythonw)."""
    exe = sys.executable
    if os.path.basename(exe).lower() == 'pythonw.exe':
        exe = os.path.join(os.path.dirname(exe), 'python.exe')
    return exe if os.path.isfile(exe) else (shutil.which('py') or 'py')


def group_key(s):
    """Swaps made in one go (Toan's three models) share a key; older swaps have no 'group': same file + same name."""
    return s.get('group') or '%s|%s' % (s.get('source_key', s.get('source', '')), s['name'].split(' (')[0])


class ModelSwapPage:
    def __init__(self, app, nb):
        self.app = app
        self.mod = os.path.join(app.mgr.settings['mods'], 'Model Swap')
        self.tool = os.path.join(self.mod, 'tools', 'model_swap.py')
        self.cache = os.path.join(self.mod, 'tools', '.cache', 'catalog.json')
        self.models, self.groups = [], {}
        f = ttk.Frame(nb, padding=8)
        nb.add(f, text='  Model Swap  ')

        self.status = ttk.Label(f, foreground='#555')
        self.status.pack(anchor='w', pady=(0, 6))

        now = ttk.LabelFrame(f, text='Swapped now', padding=6)
        now.pack(fill='x')
        self.on = ttk.Treeview(now, columns=('model', 'file', 'how'), show='headings', height=5, selectmode='extended')
        for c, w, t in (('model', 220, 'Game model'), ('file', 220, 'Looks like'), ('how', 520, 'How it was fitted')):
            self.on.heading(c, text=t)
            self.on.column(c, width=w, stretch=c == 'how')
        self.on.pack(side='left', fill='x', expand=True)
        side = ttk.Frame(now, padding=(8, 0, 0, 0))
        side.pack(side='right', fill='y')
        self.btn_remove = ttk.Button(side, text='Remove', width=16, command=self.remove)
        self.btn_remove.pack(pady=2)
        self.btn_remove_all = ttk.Button(side, text='Remove All', width=16, command=lambda: self.remove(everything=True))
        self.btn_remove_all.pack(pady=2)
        self.btn_play = ttk.Button(side, text='Play (no rebuild)', width=16, command=app.play_only)
        self.btn_play.pack(pady=(10, 2))

        new = ttk.LabelFrame(f, text='New swap: pick a model file, then the game model it replaces', padding=6)
        new.pack(fill='both', expand=True, pady=(8, 0))
        row = ttk.Frame(new)
        row.pack(fill='x')
        ttk.Label(row, text='Model file:', width=11).pack(side='left')
        self.file = tk.StringVar()
        ttk.Entry(row, textvariable=self.file).pack(side='left', fill='x', expand=True)
        ttk.Button(row, text='Browse...', command=self.browse).pack(side='left', padx=(6, 0))

        row = ttk.Frame(new)
        row.pack(fill='x', pady=(6, 4))
        ttk.Label(row, text='Replaces:', width=11).pack(side='left')
        self.words = tk.StringVar()
        self.words.trace_add('write', lambda *a: self.fill())
        ttk.Entry(row, textvariable=self.words, width=40).pack(side='left')
        ttk.Label(row, text='  show').pack(side='left')
        self.kind = tk.StringVar(value='everything')
        kinds = ttk.Combobox(row, textvariable=self.kind, values=KINDS, state='readonly', width=12)
        kinds.pack(side='left', padx=4)
        kinds.bind('<<ComboboxSelected>>', lambda e: self.fill())
        self.count = ttk.Label(row, foreground='#555')
        self.count.pack(side='left', padx=8)

        lst = ttk.Frame(new)
        lst.pack(fill='both', expand=True)
        self.list = ttk.Treeview(lst, columns=('name', 'id', 'kind', 'shape', 'copies', 'swapped'), show='headings',
                                 selectmode='browse')
        for c, w, t in (('name', 260, 'Game model'), ('id', 120, 'Id'), ('kind', 90, 'Kind'), ('shape', 150, 'Shape'),
                        ('copies', 60, 'Copies'), ('swapped', 200, 'Swapped with')):
            self.list.heading(c, text=t)
            self.list.column(c, width=w, stretch=c in ('name', 'swapped'), anchor='center' if c == 'copies' else 'w')
        sb = ttk.Scrollbar(lst, command=self.list.yview)
        self.list.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        self.list.pack(fill='both', expand=True)
        self.list.bind('<Double-1>', lambda e: self.swap())

        row = ttk.Frame(new)
        row.pack(fill='x', pady=(6, 0))
        self.only = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Only this model (not the character's other models)", variable=self.only).pack(side='left')
        ttk.Label(row, text='   Turn').pack(side='left')
        self.turn = tk.StringVar(value='0')
        ttk.Spinbox(row, from_=0, to=345, increment=15, textvariable=self.turn, width=5).pack(side='left', padx=4)
        ttk.Label(row, text='degrees   Size').pack(side='left')
        self.size = tk.StringVar(value='1.0')
        ttk.Spinbox(row, from_=0.25, to=4, increment=0.05, textvariable=self.size, width=5).pack(side='left', padx=4)
        self.btn_swap = ttk.Button(row, text='Swap', command=self.swap)
        self.btn_swap.pack(side='right', ipadx=14, ipady=2)
        ttk.Label(new, text='Turn and Size are for models fitted by their shape (an animal, an item, a model with no '
                  'skeleton). Swapping a model again replaces its old swap. Needs Blender. After any change press Play.',
                  foreground='#555').pack(anchor='w', pady=(4, 0))

        for b in (self.btn_remove, self.btn_remove_all, self.btn_swap):
            app.action_buttons.append(b)
        self.refresh()
        self.load_catalog()

    # ---------------------------------------------------------------- state
    def enabled(self):
        try:
            return 'Model Swap' in self.app.mgr.state.get('enabled', [])
        except AttributeError:
            return True

    def swaps(self):
        out = []
        for d in sorted(os.listdir(os.path.join(self.mod, 'swaps'))) if os.path.isdir(os.path.join(self.mod, 'swaps')) else []:
            try:
                with open(os.path.join(self.mod, 'swaps', d, 'swap.json'), encoding='utf-8') as fh:
                    out.append(json.load(fh))
            except (OSError, ValueError):
                pass
        return out

    def refresh(self):
        self.on.delete(*self.on.get_children())
        self.groups = {}
        for s in self.swaps():
            self.groups.setdefault(group_key(s), []).append(s)
        self.swapped = {}
        for key, ss in self.groups.items():
            first = next((s for s in ss if s['id'] == s.get('group')), ss[0])
            name = first.get('group_name') or first['name'].split(' (')[0]
            more = ' (and %d more of its models)' % (len(ss) - 1) if len(ss) > 1 else ''
            self.on.insert('', 'end', iid=key, values=(name + more, os.path.basename(first['source']), first['how']))
            for s in ss:
                self.swapped[s['id']] = os.path.basename(s['source'])
        on = self.enabled()
        self.status.configure(
            text=('%d game model(s) swapped. ' % sum(len(v) for v in self.groups.values()) if self.groups else 'Nothing swapped. ')
            + ('Model Swap is on: press Play after a change to see it.' if on else
               'Model Swap is OFF: turn it on in PC Port Mods (after HD Texture Loader) to see the swaps.'),
            foreground='#555' if on else '#b35c00')
        self.fill()

    # ---------------------------------------------------------------- the game's models
    def load_catalog(self):
        """The tool keeps a list of every model the game has (built once, about a minute); ask it to make sure it is
        current, then read it."""
        self.count.configure(text='reading the game\'s models...')

        def work():
            if os.path.isfile(self.tool):
                subprocess.run([python(), self.tool, '--list', '__nothing__'], cwd=os.path.dirname(self.tool),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                               creationflags=NO_WINDOW)
            try:
                with open(self.cache, encoding='utf-8') as fh:
                    models = json.load(fh)['models']
            except (OSError, ValueError, KeyError):
                models = []
            models.sort(key=lambda m: (ORDER.get(m['kind'], 99), m['name'].lower()))
            self.app.q.put(('call', lambda: self._got(models)))
        threading.Thread(target=work, daemon=True).start()

    def _got(self, models):
        self.models = models
        if not models:
            self.count.configure(text='could not read the game\'s models (see the log; is the Chronicle folder set in '
                                      'Settings?)')
        self.fill()

    def fill(self):
        if not self.models:
            return
        words = self.words.get().lower().split()
        kind = self.kind.get()
        self.list.delete(*self.list.get_children())
        shown = 0
        for m in self.models:
            if kind != 'everything' and m['kind'] != kind:
                continue
            text = ' '.join((m['name'], m['id'], m['scene'], m['kind'])).lower()
            if any(w not in text for w in words):
                continue
            shape = '%s, %d part%s' % ('bends' if m['skinned'] else 'rigid', m['parts'], '' if m['parts'] == 1 else 's')
            self.list.insert('', 'end', iid=m['id'], values=(m['name'], m['id'], m['kind'], shape, len(m['copies']),
                                                             self.swapped.get(m['id'], '')))
            shown += 1
        self.count.configure(text='%d of %d game models' % (shown, len(self.models)))

    # ---------------------------------------------------------------- actions
    def browse(self):
        p = filedialog.askopenfilename(title='A model to put in the game', filetypes=FILES)
        if p:
            self.file.set(p)

    def run(self, args, then=None):
        """Runs the tool in the background; its output goes to the log. then(output) runs on the window afterwards."""
        def go():
            p = subprocess.Popen([python(), '-u', self.tool] + args, cwd=os.path.dirname(self.tool),
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 creationflags=NO_WINDOW)
            lines = []
            for raw in p.stdout:
                line = raw.decode('utf-8', 'replace').rstrip()
                if line:
                    lines.append(line)
                    self.app.q.put(('log', line))
            code = p.wait()
            self.app.q.put(('call', self.refresh))
            if then:
                self.app.q.put(('call', lambda: then(code, '\n'.join(lines))))
        self.app.run_bg(go)

    def swap(self, force=False):
        path = self.file.get().strip().strip('"')
        sel = self.list.selection()
        if not os.path.isfile(path):
            messagebox.showinfo('Model Swap', 'Pick a model file first (Browse...).')
            return
        if not sel:
            messagebox.showinfo('Model Swap', 'Pick the game model it replaces in the list (type in the search box to '
                                              'find it).')
            return
        args = [path, sel[0]]
        try:
            if float(self.turn.get()) % 360:
                args += ['--turn', str(float(self.turn.get()))]
            if abs(float(self.size.get()) - 1) > 1e-6:
                args += ['--size', str(float(self.size.get()))]
        except ValueError:
            messagebox.showinfo('Model Swap', 'Turn and Size need numbers.')
            return
        if self.only.get():
            args.append('--only')
        if force:
            args.append('--force')
        self.app.log('Model Swap: %s -> %s (reading the model takes a minute or two)...' % (
            os.path.basename(path), self.list.set(sel[0], 'name')))

        def after(code, out):
            if 'left as it is' in out:
                shared = [l.strip() for l in out.splitlines() if 'other model(s) use too' in l]
                if messagebox.askyesno('Model Swap', '\n\n'.join(shared) + '\n\nSwap it anyway?'):
                    self.app.root.after(300, lambda: self.swap(force=True))
            elif code == 0:
                messagebox.showinfo('Model Swap', out.splitlines()[-2] if len(out.splitlines()) > 1 else 'Done.')
            else:
                messagebox.showerror('Model Swap', 'It did not work: see the log below.\n\n' + out.splitlines()[-1]
                                     if out else 'It did not work: see the log below.')
        self.run(args, after)

    def remove(self, everything=False):
        if everything:
            if not self.groups or not messagebox.askyesno('Model Swap', 'Take every swap off? The game models go back to '
                                                                        'how they were.'):
                return
            self.run(['--remove', 'all'])
            return
        keys = self.on.selection()
        if not keys:
            messagebox.showinfo('Model Swap', 'Pick a swap in the list above first.')
            return
        ids = [s['id'] for k in keys for s in self.groups.get(k, [])]
        self.run(['--remove'] + ids)
