"""Dark Cloud Mod Manager - window. Run with:  pyw dcmm.py   (or the Mod Manager.bat beside it)"""
import os
import queue
import shutil
import subprocess
import sys
import threading
import traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dcmm_core as core  # noqa: E402
import texlib  # noqa: E402
import modkit  # noqa: E402
import modelkit as modelkit_mod  # noqa: E402
import soundkit as soundkit_mod  # noqa: E402
import modelswap_page  # noqa: E402

NO_WINDOW = 0x08000000 if os.name == 'nt' else 0


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.busy = False
        self.mgr = core.Manager(HERE, log=lambda s: self.q.put(('log', s)))
        root.title('Dark Cloud Mod Manager')
        root.geometry('1220x810')
        root.minsize(760, 520)
        try:
            ttk.Style().theme_use('vista' if os.name == 'nt' else 'clam')
        except tk.TclError:
            pass

        pan = ttk.PanedWindow(root, orient='vertical')
        pan.pack(fill='both', expand=True, padx=8, pady=8)
        self.nb = ttk.Notebook(pan)
        pan.add(self.nb, weight=4)
        logf = ttk.Frame(pan)
        pan.add(logf, weight=1)
        self.logbox = tk.Text(logf, height=8, wrap='word', state='disabled', font=('Consolas', 9))
        sb = ttk.Scrollbar(logf, command=self.logbox.yview)
        self.logbox.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        self.logbox.pack(fill='both', expand=True)

        self._mods_tab()
        self._model_swap_tab()
        self._textures_tab()
        self._pcsx2_tab()
        self._settings_tab()
        self.refresh()
        self.root.after(100, self._pump)
        self.log('Ready. Mods folder: ' + self.mgr.settings['mods'])
        self.log('Making mods: ' + os.path.join(self.mgr.settings['mods'], 'MODDING_GUIDE.md'))

    # ------------------------------------------------------------ plumbing
    def log(self, s):
        self.logbox.configure(state='normal')
        self.logbox.insert('end', s + '\n')
        self.logbox.see('end')
        self.logbox.configure(state='disabled')

    def _pump(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == 'log':
                    self.log(val)
                elif kind == 'done':
                    self.busy = False
                    self._set_buttons('normal')
                    self.refresh()
                elif kind == 'report':
                    self._show_check(*val)
                elif kind == 'tex':
                    self.tex = val
                    self.tex_fill()
                elif kind == 'error':
                    messagebox.showerror('Dark Cloud Mod Manager', val)
                elif kind == 'call':  # a background job's follow-up, run on the window's thread
                    val()
        except queue.Empty:
            pass
        self.root.after(100, self._pump)

    def _set_buttons(self, state):
        for b in self.action_buttons:
            b.configure(state=state)

    def run_bg(self, fn):
        if self.busy:
            return
        self.busy = True
        self._set_buttons('disabled')

        def work():
            try:
                fn()
            except core.PatchError as e:
                self.q.put(('log', 'ERROR: ' + str(e)))
                self.q.put(('error', str(e)))
            except Exception as e:
                self.q.put(('log', traceback.format_exc()))
                self.q.put(('error', f'{type(e).__name__}: {e}'))
            finally:
                self.q.put(('done', None))
        threading.Thread(target=work, daemon=True).start()

    def run_cmd(self, args, cwd):
        p = subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        for raw in p.stdout:
            line = raw.decode('utf-8', 'replace').rstrip()
            if line:
                self.q.put(('log', line))
        return p.wait()

    # ------------------------------------------------------------ textures
    def _textures_tab(self):
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text='  Textures  ')
        self.tex_tab = f
        self.tex = []         # texlib.index() of the chosen mod
        self.tex_shown = []   # the PhotoImages on screen (tk drops them otherwise)
        top = ttk.Frame(f)
        top.pack(fill='x')
        ttk.Label(top, text='Texture mod:').pack(side='left')
        self.tex_mod = tk.StringVar()
        box = ttk.Combobox(top, textvariable=self.tex_mod, state='readonly', width=34)
        box.pack(side='left', padx=6)
        box.bind('<<ComboboxSelected>>', lambda e: self.tex_load())
        self.tex_mod_box = box
        self.tex_only_off = tk.BooleanVar()
        ttk.Checkbutton(top, text='Show only the ones turned off', variable=self.tex_only_off,
                        command=self.tex_fill).pack(side='left', padx=12)
        self.tex_count = ttk.Label(top, foreground='#555')
        self.tex_count.pack(side='right')

        body = ttk.Frame(f)
        body.pack(fill='both', expand=True, pady=(8, 0))
        left = ttk.Frame(body)
        left.pack(side='left', fill='y')
        tree = ttk.Treeview(left, columns=('on',), selectmode='browse')
        tree.heading('#0', text='Place / texture')
        tree.column('#0', width=270)
        tree.heading('on', text='Used')
        tree.column('on', width=46, anchor='center')
        tree.tag_configure('off', foreground='#b35c00')
        sb = ttk.Scrollbar(left, command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side='left', fill='y')
        sb.pack(side='left', fill='y')
        tree.bind('<<TreeviewSelect>>', lambda e: self.tex_show())
        tree.bind('<space>', lambda e: (self.tex_toggle(), 'break')[1])
        tree.bind('<Double-1>', lambda e: self.tex_toggle())
        self.tex_tree = tree

        right = ttk.Frame(body, padding=(10, 0, 0, 0))
        right.pack(side='left', fill='both', expand=True)
        pics = ttk.Frame(right)
        pics.pack(anchor='w')
        self.tex_caps, self.tex_pics = [], []
        for c in range(3):
            cap = ttk.Label(pics, font=('Segoe UI', 9, 'bold'))
            cap.grid(row=0, column=c, sticky='w', padx=4)
            pic = ttk.Label(pics, relief='sunken', cursor='hand2')
            pic.grid(row=1, column=c, padx=4, sticky='n')
            pic.bind('<Button-1>', lambda e: self.tex_zoom())
            self.tex_caps.append(cap)
            self.tex_pics.append(pic)
        self.tex_info = ttk.Label(right, foreground='#555', justify='left')
        self.tex_info.pack(anchor='w', pady=6)
        row = ttk.Frame(right)
        row.pack(anchor='w')
        self.tex_btn = ttk.Button(row, text='', command=self.tex_toggle, state='disabled')
        self.tex_btn.pack(side='left', ipadx=8, ipady=2)
        ttk.Button(row, text='Save a copy to edit...', command=self.tex_save_copy).pack(side='left', padx=6)
        ttk.Button(row, text='Replace with my picture...', command=self.tex_replace).pack(side='left')
        ttk.Button(row, text='Replace any game texture...', command=self.tex_replace_any).pack(side='left', padx=6)
        ttk.Label(right, foreground='#555', justify='left',
                  text='Up / Down: next texture.   Space or double-click: switch it.   Click a picture: see it bigger.\n'
                       'A texture turned off is moved to the mod\'s _off folder (nothing is deleted), so the one below '
                       'it shows.\nChanges are used the next time you press Play.').pack(anchor='w', pady=(10, 0))
        self.nb.bind('<<NotebookTabChanged>>', lambda e: self._tex_first_open(), add='+')

    def _tex_mods(self):
        """Mods with pictures in them (on or turned off), for the mod box."""
        out = {}
        for m in self.mgr.mods():
            out[m.name] = m  # every mod: one with no textures yet can get some with Replace
        return out

    def _tex_first_open(self):
        if self.nb.select() != str(self.tex_tab) or self.tex_mod_box['values']:
            return
        self._tex_by_name = self._tex_mods()
        names = list(self._tex_by_name)
        self.tex_mod_box['values'] = names
        if names:
            self.tex_mod.set('Remastered Textures' if 'Remastered Textures' in names else names[-1])
            self.tex_load()
        else:
            self.tex_count.configure(text='No mod has textures in it yet.')

    def _tex_mod(self):
        return self._tex_by_name.get(self.tex_mod.get())

    def tex_load(self):
        m = self._tex_mod()
        if m is None:
            return
        self.tex_count.configure(text='Reading the textures...')
        self.tex_tree.delete(*self.tex_tree.get_children())
        base, folder = self.mgr.base_data, m.folder

        def work():
            try:
                self.q.put(('tex', texlib.index(base, folder)))
            except Exception as e:
                self.q.put(('log', f'Textures: could not read {folder}: {e}'))
        threading.Thread(target=work, daemon=True).start()

    def tex_fill(self):
        tree = self.tex_tree
        keep = tree.selection()
        tree.delete(*tree.get_children())
        only_off = self.tex_only_off.get()
        areas = {}
        for i, t in enumerate(self.tex):
            if only_off and t['on']:
                continue
            if t['area'] not in areas:
                areas[t['area']] = tree.insert('', 'end', iid='area:' + t['area'], text=t['area'])
            name = t['key'].rsplit('/', 1)[1][:-4]
            tree.insert(areas[t['area']], 'end', iid=str(i), text=name, values=('yes' if t['on'] else 'off',),
                        tags=() if t['on'] else ('off',))
        for area, node in areas.items():
            tree.item(node, text=f'{area}  ({len(tree.get_children(node))})')
        off = sum(not t['on'] for t in self.tex)
        self.tex_count.configure(text=f'{len(self.tex)} textures, {off} turned off')
        first = keep[0] if keep and tree.exists(keep[0]) else next(iter(areas.values()), None)
        if first:
            if first.startswith('area:') and tree.get_children(first):
                first = tree.get_children(first)[0]
            tree.see(first)
            tree.selection_set(first)
            tree.focus(first)
        self.tex_show()

    def _tex_now(self):
        sel = self.tex_tree.selection()
        return self.tex[int(sel[0])] if sel and not sel[0].startswith('area:') else None

    def _tex_paths(self, t):
        """(caption, path or None) for: the game's own, what shows when it is off, and the mod's."""
        rel = t['key'].split('/')
        game = os.path.join(self.mgr.base_data, *rel)
        below, below_name = game, "Game's own"
        mods = self._tex_by_name
        hd = mods.get('HD Textures')
        mine = self._tex_mod()
        if hd is not None and hd is not mine and os.path.isfile(os.path.join(hd.data_dir, *rel)):
            below, below_name = os.path.join(hd.data_dir, *rel), 'HD Textures'
        own = os.path.join(mine.folder, *([] if t['on'] else [texlib.OFF]), 'data', *rel)
        return [('Original (PS2)', game), (below_name + (' - used now' if not t['on'] else ''), below),
                (mine.name + (' - used now' if t['on'] else ' - turned off'), own)]

    @staticmethod
    def _tex_images(paths, size):
        """The pictures, all shown the same size (at most size; tk scales in whole steps), None where unreadable."""
        imgs = []
        for path in paths:
            try:
                imgs.append(tk.PhotoImage(file=path) if path and os.path.isfile(path) else None)
            except (tk.TclError, OSError):
                imgs.append(None)
        biggest = max((max(i.width(), i.height()) for i in imgs if i), default=0)
        if not biggest:
            return imgs
        target = biggest // -(-biggest // size)
        out = []
        for img in imgs:
            w = max(img.width(), img.height()) if img else 0
            if w > target:
                img = img.subsample(w // target)
            elif 0 < w and w * 2 <= target:
                img = img.zoom(target // w)
            out.append(img)
        return out

    def tex_show(self):
        t = self._tex_now()
        self.tex_shown = []
        if t is None:
            for cap, pic in zip(self.tex_caps, self.tex_pics):
                cap.configure(text='')
                pic.configure(image='', text='')
            self.tex_info.configure(text='Pick a texture on the left.')
            self.tex_btn.configure(state='disabled', text='')
            return
        shown = self._tex_paths(t)
        self.tex_shown = self._tex_images([p for _, p in shown], 256)
        for (caption, _), img, cap, pic in zip(shown, self.tex_shown, self.tex_caps, self.tex_pics):
            cap.configure(text=caption)
            pic.configure(image=img or '', text='' if img else '(none)')
        copies = t['places']
        self.tex_info.configure(text=f"{t['key']}\n{len(t['files'])} file(s) in the mod"
                                     + (f', the same picture in {copies} places' if copies > 1 else ''))
        self.tex_btn.configure(state='normal', text='Turn off - use the one below instead' if t['on']
                               else 'Turn back on - use the mod\'s version')

    def tex_toggle(self):
        t = self._tex_now()
        m = self._tex_mod()
        if t is None or m is None:
            return
        try:
            n = texlib.set_on(m.folder, t, not t['on'])
        except OSError as e:
            messagebox.showerror('Dark Cloud Mod Manager', str(e))
            return
        iid = self.tex_tree.selection()[0]
        self.tex_tree.item(iid, values=('yes' if t['on'] else 'off',), tags=() if t['on'] else ('off',))
        self.log(f"Textures: {t['key'].rsplit('/', 1)[1]} {'back on' if t['on'] else 'turned off'} in {m.name} ({n} file(s) moved)")
        off = sum(not x['on'] for x in self.tex)
        self.tex_count.configure(text=f'{len(self.tex)} textures, {off} turned off')
        self.tex_show()

    def tex_save_copy(self):
        """The picture as the player sees it now (the mod's, else HD's, else the game's), to edit in any paint program."""
        t = self._tex_now()
        if t is None:
            return
        paths = [p for _, p in self._tex_paths(t) if p and os.path.isfile(p)]
        src = paths[2] if t['on'] and len(paths) > 2 else paths[-1] if paths else None
        if src is None:
            return
        out = filedialog.asksaveasfilename(title='Save a copy to edit', defaultextension='.png',
                                           initialfile=os.path.basename(t['key']), filetypes=[('PNG', '*.png')])
        if out:
            shutil.copyfile(src, out)
            self.log(f'Saved {out}. Edit it, then use "Replace with my picture" to put it in.')

    def _tex_put(self, rel, mod):
        pic = filedialog.askopenfilename(title='Your picture for ' + rel.rsplit('/', 1)[1],
                                         filetypes=[('Pictures', '*.png *.jpg *.jpeg *.bmp *.tga'), ('All files', '*.*')])
        if not pic:
            return
        try:
            scale, wrote = texlib.replace_texture(self.mgr.base_data, mod.folder, rel, pic)
        except ImportError:
            messagebox.showerror('Replace texture', 'This needs Pillow. Open PowerShell and run:  py -m pip install pillow')
            return
        except Exception as e:
            messagebox.showerror('Replace texture', f'Could not use that picture: {e}')
            return
        self.log(f'{mod.name}: {rel.rsplit("/", 1)[1]} replaced at {scale}x the game\'s size, {len(wrote)} file(s) '
                 '(every smaller level and every copy). Used the next time you press Play.'
                 + ('' if scale == 1 or 'HD Texture Loader' in modkit._names(modkit.meta_of(mod), 'requires')
                    else '  Bigger than the game\'s: the mod needs HD Texture Loader on (Check Mod says how).'))
        self.tex_load()

    def tex_replace(self):
        t, m = self._tex_now(), self._tex_mod()
        if t and m:
            self._tex_put(t['key'], m)

    def tex_replace_any(self):
        m = self._tex_mod()
        if m is None:
            messagebox.showinfo('Replace texture', 'Pick the mod to put it in at the top first (New Mod makes one).')
            return
        start = os.path.join(self.mgr.base_data, 'textures')
        game = filedialog.askopenfilename(title=f'Which game texture? (it goes into "{m.name}")', initialdir=start,
                                          filetypes=[('PNG', '*.png')])
        if not game:
            return
        rel = os.path.relpath(game, self.mgr.base_data).replace(os.sep, '/')
        if rel.startswith('..'):
            messagebox.showerror('Replace texture', f'Pick a picture inside {start}.')
            return
        self._tex_put(rel, m)

    def tex_zoom(self):
        """The three side by side, as big as the screen allows."""
        t = self._tex_now()
        if t is None:
            return
        win = tk.Toplevel(self.root)
        win.title(t['key'].rsplit('/', 1)[1])
        size = max(256, min(1024, (self.root.winfo_screenwidth() - 80) // 3))
        shown = self._tex_paths(t)
        win.images = self._tex_images([p for _, p in shown], size)
        for c, ((caption, _), img) in enumerate(zip(shown, win.images)):
            ttk.Label(win, text=caption, font=('Segoe UI', 10, 'bold')).grid(row=0, column=c, sticky='w', padx=6, pady=4)
            ttk.Label(win, image=img or '', text='' if img else '(none)').grid(row=1, column=c, padx=6, pady=(0, 6))
        win.bind('<Escape>', lambda e: win.destroy())
        win.bind('<Button-1>', lambda e: win.destroy())
        win.focus_set()

    # ------------------------------------------------------------ PC port mods
    def _model_swap_tab(self):
        """The Model Swap mod's page, when that mod is in the mods folder."""
        self.model_swap = None
        if os.path.isfile(os.path.join(self.mgr.settings['mods'], 'Model Swap', 'tools', 'model_swap.py')):
            self.model_swap = modelswap_page.ModelSwapPage(self, self.nb)

    def _mods_tab(self):
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text='  PC Port Mods  ')
        top = ttk.Frame(f)
        top.pack(fill='both', expand=True)

        left = ttk.Frame(top)
        left.pack(side='left', fill='both', expand=True)
        row = ttk.Frame(left)
        row.pack(fill='x', pady=(0, 6))
        ttk.Label(row, text='Profile:').pack(side='left')
        self.profile = ttk.Combobox(row, state='readonly', width=24)
        self.profile.pack(side='left', padx=6)
        self.profile.bind('<<ComboboxSelected>>', lambda e: self.use_profile())
        ttk.Button(row, text='Save as...', command=self.save_profile).pack(side='left')
        ttk.Button(row, text='Delete', command=self.delete_profile).pack(side='left', padx=6)
        self.profile_note = ttk.Label(row, foreground='#555')
        self.profile_note.pack(side='left', padx=6)
        cols = ('on', 'name', 'type', 'coop', 'version', 'author')
        self.tree = ttk.Treeview(left, columns=cols, show='headings', selectmode='browse')
        for c, w, t in (('on', 50, 'On'), ('name', 300, 'Mod'), ('type', 120, 'Type'),
                        ('coop', 110, 'In co-op'), ('version', 80, 'Version'), ('author', 140, 'Author')):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor='center' if c in ('on', 'version') else 'w', stretch=c == 'name')
        self.tree.tag_configure('off', foreground='#888888')
        self.tree.tag_configure('conflict', foreground='#b35c00')
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<Double-1>', lambda e: self.toggle())
        self.tree.bind('<space>', lambda e: self.toggle())
        self.tree.bind('<<TreeviewSelect>>', lambda e: self.show_details())
        ttk.Label(left, text='Double-click to turn a mod on/off: what it needs comes on with it. The order only matters for mods that '
                  'replace the same picture, model or text (orange): the lower one wins.', foreground='#555', wraplength=760,
                  justify='left').pack(anchor='w', pady=(4, 0))

        side = ttk.Frame(top, padding=(8, 0, 0, 0))
        side.pack(side='right', fill='y')
        for text, cmd in (('On / Off', self.toggle), ('Move Up', lambda: self.move(-1)),
                          ('Move Down', lambda: self.move(1)), (None, None),
                          ('Install .zip...', self.install_zip), ('New Mod...', self.new_mod),
                          ('Open Mods Folder', lambda: self.open_path(self.mgr.settings['mods'])),
                          ('Open Selected Mod', self.open_selected), ('Refresh', self.refresh), (None, None),
                          ('Check Mod', self.check_selected), ('Pack as .zip...', self.pack_selected),
                          ('Add 3D Model...', self.add_model), ('Add Sound...', self.add_sound),
                          ('Patch from My Edits...', self.capture_edits), ('Check All Mods On', self.fix_order),
                          ('Game Log', self.show_game_log)):
            if text is None:
                ttk.Separator(side).pack(fill='x', pady=6)
                continue
            ttk.Button(side, text=text, command=cmd, width=18).pack(fill='x', pady=2)

        self.details = tk.Text(f, height=9, wrap='word', state='disabled', relief='flat', font=('Segoe UI', 9),
                               background=self.root.cget('background'))
        self.details.pack(side='bottom', fill='x', pady=(8, 4), before=top)  # (the list gives way in a small window)

        bar = ttk.Frame(f)
        bar.pack(side='bottom', fill='x', before=self.details)
        self.btn_play = ttk.Button(bar, text='▶  Build & Play', command=self.build_and_play)
        self.btn_play.pack(side='right', ipadx=12, ipady=4)
        self.btn_quick = ttk.Button(bar, text='Play (no rebuild)', command=self.play_only)
        self.btn_quick.pack(side='right', padx=6)
        self.btn_build = ttk.Button(bar, text='Build only', command=self.build_only)
        self.btn_build.pack(side='right')
        self.btn_undo = ttk.Button(bar, text='Remove all code changes', command=self.undo_code)
        self.btn_undo.pack(side='left')
        self.btn_coop = ttk.Button(bar, text='Co-op Build & Play', command=self.coop_build_and_play)
        self.btn_coop.pack(side='left', padx=6)
        self.action_buttons = [self.btn_play, self.btn_quick, self.btn_build, self.btn_undo, self.btn_coop]

    def selected(self):
        s = self.tree.selection()
        return s[0] if s else None

    def refresh(self):
        self.mgr.reload_state()
        sel = self.selected()
        self.tree.delete(*self.tree.get_children())
        conf = {i for lv, w, l, _, _ in modkit.shared_files(self.mgr) if lv != modkit.INFO for i in (w, l)}
        conf |= {name for lv, name, _ in modkit.order_problems(self.mgr) if lv == modkit.ERROR}
        en = set(self.mgr.state['enabled'])
        self._mods = {m.id: m for m in self.mgr.mods()}
        for m in self._mods.values():
            on = m.id in en
            tag = ('conflict',) if on and (m.id in conf or m.name in conf) else (() if on else ('off',))
            coop = {'client': 'your choice', 'picture': 'picture only', 'all': 'everyone', 'host': 'host', 'none': 'no'}.get(
                m.meta.get('multiplayer'), '?')
            self.tree.insert('', 'end', iid=m.id, values=('✔' if on else '', m.name, m.kind, coop, m.version, m.author), tags=tag)
        if sel and self.tree.exists(sel):
            self.tree.selection_set(sel)
        self.mgr.save()
        own = modkit.own_profiles(self.mgr)
        now = modkit.current_profile(self.mgr)
        self.profile.configure(values=[*modkit.BUILT_IN, *own])
        self.profile.set(now or 'Custom')
        self.profile_note.configure(text=modkit.BUILT_IN[now][0] if now in modkit.BUILT_IN else
                                    'one of yours' if now else 'your own selection: Save as... keeps it')
        self.show_details()
        self._load_pnach()
        if getattr(self, 'model_swap', None):
            self.model_swap.refresh()

    def show_details(self):
        mid = self.selected()
        txt = 'Select a mod to see what it does.  Put mods in the mods folder (or use Install .zip).'
        if mid and mid in self._mods:
            m = self._mods[mid]
            txt = f'{m.name}' + (f'  v{m.version}' if m.version else '') + (f'  by {m.author}' if m.author else '')
            for level, name, msg in modkit.order_problems(self.mgr):
                if name == m.name:
                    txt += f'\n{"PROBLEM" if level == modkit.ERROR else "Note"}: {msg}'
            txt += '\n' + '\n'.join(modkit.describe(self.mgr, m))
            parts = []
            if m.data_files():
                parts.append(f'{len(m.data_files())} game file(s)')
            if m.patch_files():
                parts.append(f'{len(m.patch_files())} code patch(es)')
            if m.source_files():
                parts.append(f'{len(m.source_files())} source file(s)')
            if m.pack_files():
                parts.append(f'{len(m.pack_files())} data table(s)')
            if m.lang_files():
                parts.append('text in ' + ', '.join(f[:-5] for f in m.lang_files()))
            txt += '\nChanges: ' + (', '.join(parts) or 'nothing yet (empty mod)')
            txt += f'\n{m.description or "(no description)"}'
        self.details.configure(state='normal')
        self.details.delete('1.0', 'end')
        self.details.insert('1.0', txt)
        self.details.configure(state='disabled')

    def toggle(self):
        mid = self.selected()
        if not mid:
            return
        on = mid not in self.mgr.state['enabled']
        if not on:
            off = [mid] + [i for i in self.mgr.needed_by(mid) if i in self.mgr.state['enabled']]
            if not self._leave_ok(off, ask_for=off[1:]):
                return
        others = self.mgr.set_enabled(mid, on)
        if others:
            self.log(f'{mid} turned {"on" if on else "off"}, and with it: {", ".join(others)}')
        self.refresh()

    def _leave_ok(self, off, ask_for=()):
        """Before mods are turned off: what goes with them, and what becomes of what they saved."""
        notes = [f'- {self._mods[i].name}: {self._mods[i].meta["save"]}' for i in off if i in self._mods and self._mods[i].meta.get('save')]
        if not notes and not ask_for:
            return True
        return messagebox.askokcancel('Turn off', (f'These need it and go off too: {", ".join(ask_for)}\n\n' if ask_for else '') +
                                      ('In your saves:\n' + '\n'.join(notes) + '\n\nYour saves are copied to save_backups before the '
                                       'next start.' if notes else ''))

    def use_profile(self):
        name = self.profile.get()
        self.mgr.reload_state()
        on = {m.id for m in self.mgr.enabled_mods()}
        want = modkit.profile_mods(self.mgr, name)[0]
        if not modkit.current_profile(self.mgr) and not messagebox.askokcancel(
                'Profile', f'Your selection now is not saved as a profile. Change to "{name}" anyway?\n(Save as... keeps it.)'):
            self.refresh()
            return
        if self._leave_ok(sorted(on - want)):
            missing = modkit.use_profile(self.mgr, name)
            self.log(f'Profile "{name}": {len(want)} mod(s) on. Build & Play makes the game for exactly these.' +
                     (f' Not installed here: {", ".join(missing)}' if missing else ''))
        self.refresh()

    def save_profile(self):
        name = simpledialog.askstring('Save profile', 'Name for the mods that are on now:', parent=self.root)
        if name:
            try:
                modkit.save_profile(self.mgr, name)
            except core.PatchError as e:
                messagebox.showerror('Save profile', str(e))
            self.refresh()

    def delete_profile(self):
        name = self.profile.get()
        if name not in modkit.own_profiles(self.mgr):
            messagebox.showinfo('Delete profile', 'Only profiles you saved yourself can be deleted. No mod is deleted with one.')
        elif messagebox.askyesno('Delete profile', f'Delete the profile "{name}"? (The mods stay as they are.)'):
            modkit.save_profile(self.mgr, name, delete=True)
            self.refresh()

    def move(self, d):
        mid = self.selected()
        if mid:
            before = [m.id for m in self.mgr.mods()]
            self.mgr.move(mid, d)
            if before == [m.id for m in self.mgr.mods()]:
                self.log(f'{mid} stays where it is: the next mod that way is one it must stay below or above (or the list ends).')
            self.refresh()

    def install_zip(self):
        p = filedialog.askopenfilename(title='Install a mod', filetypes=[('Mod archive', '*.zip')])
        if p:
            try:
                name = self.mgr.install_zip(p)
                self.log(f'Installed {name} (turned off - double-click it to enable)')
            except Exception as e:
                messagebox.showerror('Install', str(e))
            self.refresh()

    def new_mod(self):
        name = simpledialog.askstring('New mod', 'Name of the new mod:', parent=self.root)
        if name:
            try:
                p = self.mgr.new_mod(name)
                self.log(f'Created {p}  (data\\ = game files, patches\\ = code diffs, source\\ = whole source files)')
                self.open_path(p)
            except Exception as e:
                messagebox.showerror('New mod', str(e))
            self.refresh()

    def open_selected(self):
        mid = self.selected()
        if mid:
            self.open_path(self._mods[mid].folder)

    def open_path(self, p):
        if os.name == 'nt':
            os.startfile(p)
        else:
            self.log('open: ' + p)

    # mod author tools
    def _selected_mod(self):
        mid = self.selected()
        if not mid:
            messagebox.showinfo('Dark Cloud Mod Manager', 'Select a mod in the list first.')
            return None
        return self._mods[mid]

    def _report(self, title, lines):
        win = tk.Toplevel(self.root)
        win.title(title)
        win.geometry('900x520')
        text = tk.Text(win, wrap='word', font=('Consolas', 9))
        sb = ttk.Scrollbar(win, command=text.yview)
        text.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        text.pack(fill='both', expand=True)
        text.tag_configure('error', foreground='#b00000')
        text.tag_configure('warning', foreground='#b35c00')
        text.tag_configure('info', foreground='#333333')
        text.tag_configure('head', font=('Segoe UI', 10, 'bold'))
        for tag, line in lines:
            text.insert('end', line + '\n', tag)
        text.configure(state='disabled')
        return win, text

    def check_selected(self):
        m = self._selected_mod()
        if m is None:
            return
        self.log(f'Checking {m.name}...')
        mgr = self.mgr

        def work():
            report = modkit.check_mod(mgr, m) + [(lv, f'{msg}') for lv, name, msg in modkit.order_problems(mgr)
                                                 if name == m.name]
            self.q.put(('report', (m.name, report)))
        threading.Thread(target=work, daemon=True).start()

    def _show_check(self, name, report):
        errors = sum(lv == modkit.ERROR for lv, _ in report)
        warns = sum(lv == modkit.WARN for lv, _ in report)
        head = f'{name}: ' + ('no problems found' if not errors and not warns else f'{errors} error(s), {warns} warning(s)')
        self.log('Check ' + head)
        self._report(f'Check - {name}', [('head', head), ('info', '')] +
                     [(lv, f'{lv.upper():8} {msg}') for lv, msg in report])

    def add_model(self):
        """A model made in Blender from one of the game's glTFs goes into the mod as that glTF's replacement."""
        m = self._selected_mod()
        if m is None:
            return
        base = self.mgr.base_data
        game = filedialog.askopenfilename(
            title="1 of 2: which of the game's models did you start from? (the .gltf you opened in Blender)",
            initialdir=base, filetypes=[('Game model', '*.gltf')])
        if not game:
            return
        rel = os.path.relpath(game, base).replace(os.sep, '/')
        if rel.startswith('..') or rel.endswith(modelkit_mod.SUFFIX):
            messagebox.showerror('Add 3D Model', f"Pick one of the game's own .gltf files inside {base}.")
            return
        made = filedialog.askopenfilename(title='2 of 2: your edited model (exported from Blender as glTF)',
                                          filetypes=[('glTF', '*.glb *.gltf'), ('All files', '*.*')])
        if not made:
            return
        try:
            out = modelkit_mod.install(base, m.folder, rel, made)
        except (OSError, ValueError) as e:
            messagebox.showerror('Add 3D Model', f'Could not use that file: {e}')
            return
        notes = [msg for lv, msg in modelkit_mod.check(base, m.folder) if msg.startswith(out)]
        notes += [msg for lv, msg in modelkit_mod.check_additions(base, m.folder) if msg.startswith(out.split('.offset_')[0])]
        self.log(f'{m.name}: model added as data/{out}. Used the next time you press Play.\n  ' + '\n  '.join(notes))
        self.show_details()

    def add_sound(self):
        """A recording goes into the mod in place of one of the game's sound effects or music tracks."""
        m = self._selected_mod()
        if m is None:
            return
        lib = soundkit_mod.library(self.mgr.home)
        if not os.path.isdir(os.path.join(lib, 'sound', 'banks')):
            if not messagebox.askyesno('Add Sound', "First the game's sounds are exported as WAV files to listen to "
                                       f"and start from, into {lib} (about 190 MB, a few seconds). The game's data "
                                       "is not changed. Go ahead?"):
                return
            self.root.config(cursor='watch')
            self.root.update()
            try:
                soundkit_mod.export(self.mgr.base_data, os.path.join(os.path.dirname(self.mgr.exe), 'dcdata.exe'), lib)
            except OSError as e:
                messagebox.showerror('Add Sound', f"Could not export the game's sounds: {e}")
                return
            finally:
                self.root.config(cursor='')
            self.log(f"Game sounds exported to {lib}: listen to them there (sound\\banks\\...\\samples).")
        picked = filedialog.askopenfilename(
            title="1 of 2: which game sound? A sound effect: a .wav under sound\\banks. "
                  "Music: a track's .json in a sequences folder",
            initialdir=os.path.join(lib, 'sound'), filetypes=[('Game sound or music track', '*.wav *.json')])
        if not picked:
            return
        music = picked.lower().endswith('.json')
        made = filedialog.askopenfilename(title='2 of 2: your recording',
                                          filetypes=[('Music', '*.ogg *.flac *.wav')] if music else [('WAV', '*.wav')])
        if not made:
            return
        try:
            out = soundkit_mod.install(lib, m.folder, picked, made)
        except (OSError, ValueError) as e:
            messagebox.showerror('Add Sound', f'Could not use that: {e}')
            return
        notes = [msg for lv, msg in soundkit_mod.check(self.mgr.base_data, m.folder, lib) if msg.startswith(out)]
        self.log(f'{m.name}: sound added as data/{out}. Used the next time you press Play.' +
                 ''.join('\n  ' + n for n in notes))
        self.show_details()

    def pack_selected(self):
        m = self._selected_mod()
        if m is None:
            return
        out = filedialog.asksaveasfilename(title='Pack mod as', defaultextension='.zip', initialfile=m.id + '.zip',
                                           filetypes=[('Mod archive', '*.zip')])
        if not out:
            return
        mgr = self.mgr

        def go():
            n = modkit.pack_mod(mgr, m, out)
            mgr.log(f'Packed {m.name}: {n} file(s) -> {out}  (others install it with Install .zip)')
        self.run_bg(go)

    def capture_edits(self):
        m = self._selected_mod()
        if m is None:
            return
        try:
            files = modkit.changed_sources(self.mgr)
        except core.PatchError as e:
            messagebox.showinfo('Patch from my edits', str(e))
            return
        if not files:
            messagebox.showinfo('Patch from my edits', 'No edits found: the game\'s source is exactly what the Mod '
                                'Manager left there.\n\nEdit files under Chronicle\\port\\src (or include, ps2, '
                                'tools), then come back here.')
            return
        shown = '\n'.join(files[:25]) + (f'\n... and {len(files) - 25} more' if len(files) > 25 else '')
        if not messagebox.askyesno('Patch from my edits', f'Put your edits to these {len(files)} file(s) into a patch '
                                   f'in "{m.name}"?\n\n{shown}', parent=self.root):
            return
        try:
            path, used = modkit.capture_edits(self.mgr, m, files)
        except core.PatchError as e:
            messagebox.showerror('Patch from my edits', str(e))
            return
        self.log(f'Wrote {path}' + (f' - it builds on {", ".join(used)}, added to its "requires"' if used else ''))
        if m.id not in self.mgr.state['enabled']:
            self.log(f'  {m.name} is off, so the edits were taken out of the source; turn it on to have them back.')
        self.refresh()

    def fix_order(self):
        """Everything about the mods that are on, as a set. (The list itself is always kept in an order the mods allow.)"""
        self.refresh()
        self.log('Checking the mods that are on together...')
        mgr = self.mgr

        def work():
            self.q.put(('report', ('the mods that are on', [(lv, f'{name}: {msg}') for lv, name, msg in modkit.check_selection(mgr)])))
        threading.Thread(target=work, daemon=True).start()

    def show_game_log(self):
        path = os.path.join(self.mgr.run_dir, 'logs', 'latest.log')
        if not os.path.isfile(path):
            messagebox.showinfo('Game log', 'No log yet: the game writes one each time the Mod Manager starts it.')
            return
        with open(path, encoding='utf-8', errors='replace') as f:
            text = f.read()
        found = modkit.explain_log(self.mgr, text)
        lines = [('head', f'{path}  -  {len(found)} line(s) look like problems'), ('info', '')]
        for n, line, who in found:
            lines.append(('error', f'{n:6}: {line.strip()}' + (f'    <- from {", ".join(who)}' if who else '')))
        lines += [('info', ''), ('head', 'Whole log'), ('info', '')] + [('info', l) for l in text.splitlines()[-3000:]]
        win, _ = self._report('Game log', lines)
        ttk.Button(win, text='Open logs folder', command=lambda: self.open_path(os.path.dirname(path))).pack(side='bottom')

    # actions
    def _prepare_and_build(self, force_build=False):
        self.mgr.reload_state()  # another window or tool may have applied/restored code since our last refresh
        with self.mgr.source_lock('Mod Manager build'):  # no one applies other mods between apply and build
            changed = self.mgr.apply_code()
            if changed or force_build or self.mgr.needs_build():
                self.mgr.build(self.run_cmd)
            else:
                self.mgr.log('Code mods unchanged and the game is built - skipping the build.')

    def _order_ok(self):
        """Before building or playing: say what is wrong with the enabled mods and let the player decide."""
        self.mgr.reload_state()
        probs = modkit.order_problems(self.mgr)
        if not probs:
            return True
        lines = '\n'.join(f'- {name}: {msg}' for _, name, msg in probs)
        if not any(level == modkit.ERROR for level, _, _ in probs):
            self.log('Notes on the mods that are on:\n' + lines)
            return True
        messagebox.showwarning('Dark Cloud Mod Manager', 'The mods that are on cannot be built like this:\n\n' + lines)
        return False

    def build_and_play(self):
        if not self._order_ok():
            return

        def go():
            self._prepare_and_build()
            self.mgr.launch(self.mgr.deploy_content())
        self.run_bg(go)

    def build_only(self):
        if self._order_ok():
            self.run_bg(lambda: self._prepare_and_build(force_build=True))

    def play_only(self):
        if not self._order_ok():
            return
        self.run_bg(lambda: self.mgr.launch(self.mgr.deploy_content()))

    def coop_build_and_play(self):
        """Modded co-op (dccoop.py): Dark Cloud Co-op built with the enabled mods that are made for co-op, then played
        with this manager's data. Friends need the same build: send them the zip it makes beside the Mod Manager."""
        import dccoop

        def go():
            dccoop.build(self.mgr, log=self.mgr.log)
            out = os.path.join(os.path.dirname(dccoop.HERE), 'Modded Co-op.zip')
            dccoop.make_zip(self.mgr, out + '.checking', log=self.mgr.log)
            # Two linked copies (yours + a friend's fresh install from this zip) must play in step before it is written.
            if not dccoop.check(self.mgr, out + '.checking', log=self.mgr.log):
                os.remove(out + '.checking')
                raise core.PatchError('the co-op check failed: no friend zip written - see the log above')
            os.replace(out + '.checking', out)
            data = self.mgr.deploy_content()
            subprocess.Popen([os.path.join(self.mgr.chronicle, 'mods', dccoop.INSTALL, 'Play Dark Cloud Co-op.exe')],
                             env=dict(os.environ, DCO_DATA=data))
        self.run_bg(go)

    def undo_code(self):
        if messagebox.askyesno('Remove code changes', 'Put the Chronicle source back to how it was without any code mods?\n'
                               '(Your mod files are not touched. Build again afterwards.)'):
            self.run_bg(lambda: (self.mgr.restore_source(), self.mgr.log('Source restored to the original.')))

    # ------------------------------------------------------------ PCSX2 patches
    def _pcsx2_tab(self):
        f = ttk.Frame(self.nb, padding=8)
        self.nb.add(f, text='  PCSX2 Patches  ')
        ttk.Label(f, text='Patches for Dark Cloud in PCSX2 (your .pnach files). Changes apply the next time you boot the game in PCSX2.',
                  foreground='#555').pack(anchor='w')
        cols = ('on', 'name', 'desc', 'file')
        self.ptree = ttk.Treeview(f, columns=cols, show='headings', selectmode='browse')
        for c, w, t in (('on', 50, 'On'), ('name', 300, 'Patch'), ('desc', 420, 'Description'), ('file', 200, 'File')):
            self.ptree.heading(c, text=t)
            self.ptree.column(c, width=w, anchor='center' if c == 'on' else 'w', stretch=c == 'desc')
        self.ptree.pack(fill='both', expand=True, pady=6)
        self.ptree.bind('<Double-1>', lambda e: self.toggle_pnach())
        bar = ttk.Frame(f)
        bar.pack(fill='x')
        ttk.Button(bar, text='On / Off', command=self.toggle_pnach).pack(side='left')
        ttk.Button(bar, text='Open patches folder',
                   command=lambda: self.open_path(self.mgr.settings['pcsx2_patches'])).pack(side='left', padx=6)
        ttk.Button(bar, text='Start co-op / freecam helper', command=self.start_helper).pack(side='right')

    def _load_pnach(self):
        if not hasattr(self, 'ptree'):
            return
        self.ptree.delete(*self.ptree.get_children())
        en = set(self.mgr.pnach_enabled())
        for i, (name, desc, fname) in enumerate(self.mgr.pnach_sections()):
            self.ptree.insert('', 'end', iid=str(i), values=('✔' if name in en else '', name, desc, fname))

    def toggle_pnach(self):
        s = self.ptree.selection()
        if not s:
            return
        name = self.ptree.item(s[0], 'values')[1]
        en = self.mgr.pnach_enabled()
        en = [n for n in en if n != name] if name in en else en + [name]
        self.mgr.set_pnach_enabled(en)
        self.log(f'PCSX2 patch "{name}" turned {"on" if name in en else "off"} (reboot the game in PCSX2 to apply).')
        self._load_pnach()
        self.ptree.selection_set(s[0])

    def start_helper(self):
        p = self.mgr.settings['coop_helper']
        if os.path.isfile(p) and os.name == 'nt':
            subprocess.Popen(['cmd', '/c', 'start', '', p], cwd=os.path.dirname(p))
            self.log('Started the helper.')
        else:
            messagebox.showerror('Helper', f'Helper not found:\n{p}')

    # ------------------------------------------------------------ settings
    def _settings_tab(self):
        f = ttk.Frame(self.nb, padding=12)
        self.nb.add(f, text='  Settings  ')
        self.svars = {}
        rows = (('chronicle', 'Chronicle source folder', 'dir'), ('mods', 'Mods folder', 'dir'),
                ('iso', 'Dark Cloud disc image', 'file'), ('pcsx2_patches', 'PCSX2 patches folder', 'dir'),
                ('pcsx2_gamesettings', 'PCSX2 Dark Cloud settings (.ini)', 'file'),
                ('coop_helper', 'Co-op helper (.bat)', 'file'), ('launch_args', 'Extra game arguments', None))
        for r, (key, label, kind) in enumerate(rows):
            ttk.Label(f, text=label).grid(row=r, column=0, sticky='w', pady=4)
            v = tk.StringVar(value=self.mgr.settings.get(key, ''))
            self.svars[key] = v
            ttk.Entry(f, textvariable=v, width=80).grid(row=r, column=1, sticky='we', padx=6)
            if kind:
                ttk.Button(f, text='Browse...', command=lambda v=v, k=kind: self._browse(v, k)).grid(row=r, column=2)
        f.columnconfigure(1, weight=1)
        ttk.Button(f, text='Save settings', command=self.save_settings).grid(row=len(rows), column=1, sticky='e', pady=10)
        ttk.Label(f, foreground='#555', justify='left', text=(
            'Extra game arguments examples:  --width 1920 --height 1080     --show-fps\n'
            'The game uses Chronicle\\port\\run\\save for its saves. Content mods are layered into\n'
            'port\\run\\data_modded so your extracted data is never changed.')).grid(row=len(rows) + 1, column=0, columnspan=3, sticky='w')
        self._dev_tools_section(f, len(rows) + 2)

    def _dev_tools_section(self, parent, row):
        """Test aids the Dev Tools mod gives the game; saved as soon as they change, used by Play."""
        box = ttk.LabelFrame(parent, text='Dev Tools (testing)', padding=8)
        box.grid(row=row, column=0, columnspan=3, sticky='we', pady=(12, 0))
        names = [name for name, _ in core.DUNGEONS]
        dungeon, floor = 0, 10
        try:
            dungeon, floor = (int(x) for x in self.mgr.settings.get('dev_reach', '').split(':'))
            names[dungeon]  # out of range falls back below
        except (ValueError, IndexError):
            dungeon, floor = 0, 10
        self._dev_start_line(box)
        self.dev_on = tk.BooleanVar(value=bool(self.mgr.settings.get('dev_reach')))
        self.dev_dungeon = tk.StringVar(value=names[dungeon])
        line = ttk.Frame(box)
        line.pack(anchor='w', pady=(10, 0))
        ttk.Checkbutton(line, text='Open the floor list of', variable=self.dev_on, command=self._dev_save).pack(side='left')
        pick = ttk.Combobox(line, values=names, textvariable=self.dev_dungeon, state='readonly', width=22)
        pick.pack(side='left', padx=4)
        pick.bind('<<ComboboxSelected>>', lambda e: self._dev_save())
        ttk.Label(line, text='down to floor').pack(side='left')
        self.dev_floor = ttk.Spinbox(line, from_=1, to=core.DUNGEONS[dungeon][1], width=4, command=self._dev_save)
        self.dev_floor.set(floor)
        self.dev_floor.pack(side='left', padx=4)
        self.dev_floor.bind('<FocusOut>', lambda e: self._dev_save())
        self.dev_floor.bind('<Return>', lambda e: self._dev_save())
        ttk.Label(box, foreground='#555', justify='left', text=(
            'Needs the "Dev Tools" mod on. Used each time you start the game from here, so you can test deep floors\n'
            'without playing down to them, in your own save (not used while a test game is ticked).\n'
            'Floors it opens stay open once you save: use a copy of your save.')).pack(anchor='w', pady=(6, 0))

    def _dev_start_line(self, box):
        """Start a new test game at a chapter's town or dungeon (dev_start "PLACE:FLOOR")."""
        labels = [f'{name} (chapter {chapter})' for name, _, chapter, _ in core.PLACES]
        place, floor = len(labels) - 1, 10
        try:
            place, floor = (int(x) for x in self.mgr.settings.get('dev_start', '').split(':'))
            labels[place]  # out of range falls back below
        except (ValueError, IndexError):
            place, floor = len(labels) - 1, 10
        self.start_on = tk.BooleanVar(value=bool(self.mgr.settings.get('dev_start')))
        self.start_place = tk.StringVar(value=labels[place])
        line = ttk.Frame(box)
        line.pack(anchor='w')
        ttk.Checkbutton(line, text='Start a test game in', variable=self.start_on, command=self._dev_start_save).pack(side='left')
        pick = ttk.Combobox(line, values=labels, textvariable=self.start_place, state='readonly', width=34)
        pick.pack(side='left', padx=4)
        pick.bind('<<ComboboxSelected>>', lambda e: self._dev_start_save())
        self.start_floor_label = ttk.Label(line, text='floors open down to')
        self.start_floor_label.pack(side='left')
        self.start_floor = ttk.Spinbox(line, from_=1, to=25, width=4, command=self._dev_start_save)
        self.start_floor.set(floor)
        self.start_floor.pack(side='left', padx=4)
        self.start_floor.bind('<FocusOut>', lambda e: self._dev_start_save())
        self.start_floor.bind('<Return>', lambda e: self._dev_start_save())
        ttk.Label(box, foreground='#555', justify='left', text=(
            'Play skips the title and starts a NEW game set to that chapter: story progress, party members with their\n'
            'first weapons, earlier towns and dungeons visited, every floor of earlier dungeons open. Your saves are not\n'
            'used or changed unless you save in it. Untick it to play your own save again.')).pack(anchor='w', pady=(4, 0))
        self._dev_start_save(write=False)

    def _dev_start_save(self, write=True):
        labels = [f'{name} (chapter {chapter})' for name, _, chapter, _ in core.PLACES]
        place = labels.index(self.start_place.get())
        dungeon = core.PLACES[place][3]
        top = core.DUNGEONS[dungeon][1] if dungeon is not None else 1
        try:
            floor = int(self.start_floor.get())
        except ValueError:
            floor = top
        floor = max(1, min(top, floor))
        self.start_floor.configure(to=top, state='normal')
        self.start_floor.set(floor)
        self.start_floor.configure(state='normal' if dungeon is not None else 'disabled')
        self.start_floor_label.configure(state='normal' if dungeon is not None else 'disabled')
        if not write:
            return
        self.mgr.settings['dev_start'] = f'{place}:{floor}' if self.start_on.get() else ''
        self.mgr.reload_state()  # save() writes the mod list too: keep what another window changed
        self.mgr.save()
        if self.start_on.get() and core.DEV_TOOLS not in self.mgr.state.get('enabled', []):
            self.log(f'Dev Tools: turn on the "{core.DEV_TOOLS}" mod on the PC Port Mods tab, then Build & Play.')

    def _dev_save(self):
        index = [name for name, _ in core.DUNGEONS].index(self.dev_dungeon.get())
        top = core.DUNGEONS[index][1]
        try:
            floor = int(self.dev_floor.get())
        except ValueError:
            floor = top
        floor = max(1, min(top, floor))
        self.dev_floor.configure(to=top)
        self.dev_floor.set(floor)
        self.mgr.settings['dev_reach'] = f'{index}:{floor}' if self.dev_on.get() else ''
        self.mgr.reload_state()  # save() writes the mod list too: keep what another window changed
        self.mgr.save()
        if self.dev_on.get() and core.DEV_TOOLS not in self.mgr.state.get('enabled', []):
            self.log(f'Dev Tools: turn on the "{core.DEV_TOOLS}" mod on the PC Port Mods tab, then Build & Play.')

    def _browse(self, var, kind):
        p = filedialog.askdirectory() if kind == 'dir' else filedialog.askopenfilename()
        if p:
            var.set(os.path.normpath(p))

    def save_settings(self):
        for k, v in self.svars.items():
            self.mgr.settings[k] = v.get().strip()
        os.makedirs(self.mgr.settings['mods'], exist_ok=True)
        self.mgr.save()
        self.log('Settings saved.')
        self.refresh()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
