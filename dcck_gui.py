"""Dark Cloud Creation Kit - editor window.   pyw dcck_gui.py"""
import json
import os
import sys
import threading
import queue
import subprocess
import traceback
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dcck_core  # noqa: E402
import dcck  # noqa: E402
from dcck_core import TABLES, KitError, FIELD_HELP, LOCKED, OWNERS, key  # noqa: E402

SECTIONS = [(k, v[2]) for k, v in TABLES.items()] + [('text', 'Game Text'), ('changes', 'My Changes')]
INBOX = os.path.join(HERE, 'inbox')
OUTBOX = os.path.join(HERE, 'outbox')


def short(v):
    s = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
    return s if len(s) <= 40 else s[:37] + '...'


class Kit:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.kit = dcck_core.Kit(HERE, log=lambda s: self.q.put(('log', s)))
        self.section = 'weapons'
        self.current = None           # selected item_no / text key
        self.snap = None
        root.title('Dark Cloud Creation Kit')
        root.geometry('1280x780')
        root.minsize(980, 600)
        try:
            ttk.Style().theme_use('vista' if os.name == 'nt' else 'clam')
        except tk.TclError:
            pass
        os.makedirs(INBOX, exist_ok=True)
        os.makedirs(OUTBOX, exist_ok=True)

        # top bar
        top = ttk.Frame(root, padding=(8, 8, 8, 4))
        top.pack(fill='x')
        ttk.Label(top, text='Project:').pack(side='left')
        self.proj = tk.StringVar()
        self.projbox = ttk.Combobox(top, textvariable=self.proj, state='readonly', width=34)
        self.projbox.pack(side='left', padx=4)
        self.projbox.bind('<<ComboboxSelected>>', lambda e: self.reload())
        ttk.Button(top, text='New Project...', command=self.new_project).pack(side='left', padx=2)
        ttk.Button(top, text='Open Folder', command=self.open_project).pack(side='left', padx=2)
        ttk.Button(top, text='Fishing...', command=self.fishing).pack(side='left', padx=(12, 2))
        ttk.Button(top, text='▶ Test in Game', command=self.test).pack(side='right', padx=2)
        ttk.Button(top, text='Refresh base data', command=self.refresh_base).pack(side='right', padx=2)

        body = ttk.PanedWindow(root, orient='horizontal')
        body.pack(fill='both', expand=True, padx=8)
        self.body = body

        # sections
        nav = ttk.Frame(body)
        body.add(nav, weight=0)
        self.navlist = tk.Listbox(nav, width=22, activestyle='none', exportselection=False, font=('Segoe UI', 10))
        for _, title in SECTIONS:
            self.navlist.insert('end', '  ' + title)
        self.navlist.selection_set(0)
        self.navlist.pack(fill='both', expand=True)
        self.navlist.bind('<<ListboxSelect>>', self.pick_section)

        # grid
        mid = ttk.Frame(body)
        body.add(mid, weight=3)
        sbar = ttk.Frame(mid)
        sbar.pack(fill='x', pady=(0, 4))
        ttk.Label(sbar, text='Search:').pack(side='left')
        self.search = tk.StringVar()
        self.search.trace_add('write', lambda *a: self.fill_grid())
        ttk.Entry(sbar, textvariable=self.search).pack(side='left', fill='x', expand=True, padx=4)
        self.lang = tk.StringVar(value='en_us')
        self.langbox = ttk.Combobox(sbar, textvariable=self.lang, state='readonly', width=8)
        self.langbox.bind('<<ComboboxSelected>>', lambda e: self.fill_grid())
        gf = ttk.Frame(mid)
        gf.pack(fill='both', expand=True)
        self.grid = ttk.Treeview(gf, show='headings', selectmode='browse')
        ys = ttk.Scrollbar(gf, command=self.grid.yview)
        xs = ttk.Scrollbar(gf, orient='horizontal', command=self.grid.xview)
        self.grid.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        ys.pack(side='right', fill='y')
        xs.pack(side='bottom', fill='x')
        self.grid.pack(fill='both', expand=True)
        self.grid.tag_configure('changed', foreground='#0a6b2f', font=('Segoe UI', 9, 'bold'))
        self.grid.bind('<<TreeviewSelect>>', self.pick_row)

        # detail form
        right = ttk.Frame(body, padding=(8, 0, 0, 0))
        body.add(right, weight=2)
        self.title = ttk.Label(right, text='', font=('Segoe UI', 12, 'bold'))
        self.title.pack(anchor='w')
        self.subtitle = ttk.Label(right, text='', foreground='#555')
        self.subtitle.pack(anchor='w', pady=(0, 6))
        canvas = tk.Canvas(right, highlightthickness=0)
        self.form = ttk.Frame(canvas)
        fs = ttk.Scrollbar(right, command=canvas.yview)
        canvas.configure(yscrollcommand=fs.set)
        fs.pack(side='right', fill='y')
        canvas.pack(fill='both', expand=True)
        canvas.create_window((0, 0), window=self.form, anchor='nw')
        self.form.bind('<Configure>', lambda e: canvas.configure(scrollregion=canvas.bbox('all')))
        self.formbar = ttk.Frame(right)
        self.formbar.pack(fill='x', pady=6)

        # log
        self.status = tk.StringVar(value='')
        ttk.Label(root, textvariable=self.status, padding=(8, 2), foreground='#333').pack(fill='x')
        self.logbox = tk.Text(root, height=5, state='disabled', font=('Consolas', 9))
        self.logbox.pack(fill='x', padx=8, pady=(0, 8))

        self.load_projects()
        self.reload()
        if not self.kit.base_ready():
            self.log('First time? Press "Refresh base data" once the PC port is built (Setup_Chronicle.bat).')
        self.log('Claude / scripts can drive this window: drop commands into ' + INBOX + ' (see dcck.py).')
        root.after(300, self.tick)
        root.after(50, lambda: (self.body.sashpos(0, 190), self.body.sashpos(1, max(500, root.winfo_width() - 520))))

    # ------------------------------------------------------------ helpers
    def log(self, s):
        self.logbox.configure(state='normal')
        self.logbox.insert('end', s + '\n')
        self.logbox.see('end')
        self.logbox.configure(state='disabled')

    def project(self):
        return self.proj.get() or None

    def guard(self, fn, *a):
        try:
            return fn(*a)
        except KitError as e:
            messagebox.showerror('Creation Kit', str(e))
        except Exception as e:
            self.log(traceback.format_exc())
            messagebox.showerror('Creation Kit', f'{type(e).__name__}: {e}')

    def bg(self, fn):
        def work():
            try:
                fn()
            except KitError as e:
                self.q.put(('error', str(e)))
            except Exception as e:
                self.q.put(('log', traceback.format_exc()))
                self.q.put(('error', f'{type(e).__name__}: {e}'))
            self.q.put(('reload', None))
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ projects
    def load_projects(self, select=None):
        names = [p.id for p in self.kit.projects()]
        self.projbox['values'] = names
        if select:
            self.proj.set(select)
        elif self.proj.get() not in names:
            self.proj.set(names[0] if names else '')

    def new_project(self):
        name = simpledialog.askstring('New project', 'Name your mod (e.g. "Stronger Weapons"):', parent=self.root)
        if not name:
            return
        p = self.guard(self.kit.new_project, name)
        if p:
            self.log(f'Created project {p} in the mods folder.')
            self.load_projects(select=p)
            self.reload()

    def open_project(self):
        if self.project() and os.name == 'nt':
            os.startfile(self.kit.project_dir(self.project()))

    def refresh_base(self):
        self.log('Exporting the original data from the built game...')
        self.bg(self.kit.refresh_base)

    def fishing(self):
        # The fishing editor (fish, spots, rods, lures, prizes): its own window, fishkit.py.
        pyw = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
        subprocess.Popen([pyw if os.path.isfile(pyw) else sys.executable, os.path.join(HERE, 'fishkit.py')], cwd=HERE)

    def test(self):
        p = self.project()
        if not p:
            messagebox.showinfo('Test', 'Pick or create a project first.')
            return
        give = [self.current] if isinstance(self.current, int) and self.section in TABLES and key(self.section) == 'item_no' else []
        self.log(f'Testing {p}' + (f' (giving item {give[0]})' if give else '') + ' - starting in the first dungeon.')
        self.bg(lambda: self.kit.test_in_game(p, give=give))

    # ------------------------------------------------------------ views
    def pick_section(self, e=None):
        s = self.navlist.curselection()
        if s:
            self.section = SECTIONS[s[0]][0]
            self.current = None
            self.search.set('')
            self.reload()

    def reload(self):
        try:
            self.snap = self.kit.snapshot(self.project())
        except KitError:
            self.snap = None
        if self.section == 'text':
            self.langbox['values'] = self.kit.languages()
            self.langbox.pack(side='right')
        else:
            self.langbox.pack_forget()
        self.fill_grid()
        self.show_detail()

    def fill_grid(self):
        g = self.grid
        g.delete(*g.get_children())
        q = self.search.get().lower().strip()
        p = self.project()
        try:
            if self.section in TABLES:
                rows = self.kit.rows(p, self.section)
                kf = key(self.section)
                base = {r[kf]: r for r in self.kit.base_table(self.section)[TABLES[self.section][1]]}
                fields = [k for k in rows[0] if k != kf] if rows else []
                cols = ['no', 'name'] + fields
                g.configure(columns=cols)
                g.heading('no', text='#'); g.column('no', width=50, stretch=False, anchor='e')
                g.heading('name', text='Name'); g.column('name', width=190, stretch=False)
                for f in fields:
                    g.heading(f, text=f)
                    g.column(f, width=max(70, min(160, len(f) * 9)), stretch=False, anchor='center')
                for r in rows:
                    n = r[kf]
                    nm = self.kit.label(self.section, n)
                    if q and q not in nm.lower() and q != str(n):
                        continue
                    changed = r != base.get(n)
                    g.insert('', 'end', iid=str(n), values=[n, ('* ' if changed else '') + nm] + [short(r.get(f, '')) for f in fields],
                             tags=('changed',) if changed else ())
                self.status.set(f'{TABLES[self.section][2]}: {len(rows)} rows.  Green = changed by this project.  '
                                f'Select a row to edit it on the right.')
            elif self.section == 'text':
                lang = self.lang.get() or 'en_us'
                g.configure(columns=['key', 'text'])
                g.heading('key', text='Message'); g.column('key', width=220, stretch=False)
                g.heading('text', text='Text'); g.column('text', width=600, stretch=True)
                own = self.kit.project_text(p, lang) if p else {}
                hits = self.kit.find_text(p, lang, q, limit=3000) if q else list(self.kit.text(p, lang).items())[:3000]
                for k, v in hits:
                    g.insert('', 'end', iid='t:' + k, values=[k, str(v).replace('\n', ' / ')],
                             tags=('changed',) if k in own else ())
                self.status.set('Game text: search for a word, select a message, edit it on the right.  '
                                '(Shows the first 3000; search to narrow down.)')
            else:
                g.configure(columns=['what', 'field', 'old', 'new'])
                for c, w in (('what', 260), ('field', 140), ('old', 220), ('new', 220)):
                    g.heading(c, text={'what': 'What', 'field': 'Field', 'old': 'Original', 'new': 'Now'}[c])
                    g.column(c, width=w)
                if p:
                    for i, (t, n, k, old, new) in enumerate(self.kit.changes(p)):
                        what = f'{TABLES[t][2]}: {self.kit.label(t, n)}' if t in TABLES else f'Text ({n})'
                        g.insert('', 'end', iid=f'c{i}', values=[what, k, short(old), short(new)])
                self.status.set('Everything this project changes. It goes into the game when the project is ON in the Mod Manager.')
        except KitError as e:
            self.status.set(str(e))

    def pick_row(self, e=None):
        s = self.grid.selection()
        if not s:
            return
        iid = s[0]
        if self.section in TABLES:
            self.current = int(iid)
        elif self.section == 'text':
            self.current = iid[2:]
        else:
            return
        self.show_detail()

    def clear_form(self):
        self._vars = []
        for w in self.form.winfo_children() + self.formbar.winfo_children():
            w.destroy()

    def show_detail(self):
        self.clear_form()
        p = self.project()
        if self.current is None or self.section not in TABLES and self.section != 'text':
            self.title.configure(text='')
            self.subtitle.configure(text='' if p else 'Create a project first (New Project...) - the original game is never edited.')
            return
        if self.section == 'text':
            return self.show_text_detail()
        n = self.current
        try:
            row = self.kit.row(p, self.section, n)
            base = self.kit.row(None, self.section, n)
        except KitError as e:
            self.subtitle.configure(text=str(e))
            return
        self.title.configure(text=self.kit.label(self.section, n))
        extra = ''
        if self.section == 'weapons' and 'owner' in row:
            extra = f'  ·  {OWNERS.get(row["owner"], "owner " + str(row["owner"]))}\'s weapon'
        what = {'shops': 'shop', 'enemies': 'enemy'}.get(self.section, 'item')
        self.subtitle.configure(text=f'{TABLES[self.section][2]} · {what} #{n}{extra}')
        r = 0
        for k, v in row.items():
            if k == key(self.section):
                continue
            locked = k in LOCKED.get(self.section, ())
            ttk.Label(self.form, text=FIELD_HELP.get(k, k)).grid(row=r, column=0, sticky='w', pady=2)
            var = tk.StringVar(value=json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v)
            self._vars.append(var)
            ent = ttk.Entry(self.form, textvariable=var, width=60 if k == 'goods' else 20, state='disabled' if locked else 'normal')
            ent.grid(row=r, column=1, sticky='w', padx=6)
            changed = base.get(k) != v
            ttk.Label(self.form, text=('was ' + short(base.get(k))) if changed else '',
                      foreground='#0a6b2f').grid(row=r, column=2, sticky='w')
            if not locked:
                ent.bind('<Return>', lambda e, k=k, var=var, n=n: self.commit(k, var, n))
                ent.bind('<FocusOut>', lambda e, k=k, var=var, n=n: self.commit(k, var, n))
            r += 1
        ttk.Label(self.form, text='Type a value and press Enter. Lists: 1,2,3', foreground='#777').grid(row=r, column=0, columnspan=3, sticky='w', pady=6)
        ttk.Button(self.formbar, text='Reset to original', command=self.reset_row).pack(side='left')
        ttk.Button(self.formbar, text='▶ Test with this item', command=self.test).pack(side='right')

    def commit(self, field, var, n):
        p = self.project()
        try:
            cur = self.kit.row(p, self.section, n)[field]
        except KitError:
            return
        text = var.get()
        shown = json.dumps(cur, ensure_ascii=False) if not isinstance(cur, str) else cur
        if text == shown:
            return
        try:
            v = self.kit.set_field(p, self.section, n, field, text)
            self.log(f'{self.kit.label(self.section, n)}: {field} = {json.dumps(v)}')
        except KitError as e:
            messagebox.showerror('Creation Kit', str(e))
            var.set(shown)
            return
        self.root.after(10, self.reload_keep)

    def reload_keep(self):
        cur = self.current
        self.reload()
        if cur is not None and self.grid.exists(str(cur)):
            self.grid.selection_set(str(cur))
            self.grid.see(str(cur))

    def reset_row(self):
        if self.guard(self.kit.reset_row, self.project(), self.section, self.current) is None:
            self.log(f'{self.kit.label(self.section, self.current)} reset to the original.')
            self.reload_keep()

    def show_text_detail(self):
        p = self.project()
        lang = self.lang.get() or 'en_us'
        key = self.current
        try:
            base = self.kit.base_text(lang).get(key, '')
            now = self.kit.text(p, lang).get(key, '')
        except KitError as e:
            self.subtitle.configure(text=str(e))
            return
        self.title.configure(text=key)
        self.subtitle.configure(text=f'Game text · {lang}')
        ttk.Label(self.form, text='Text (line breaks are kept):').grid(row=0, column=0, sticky='w')
        box = tk.Text(self.form, width=48, height=10, wrap='word', font=('Segoe UI', 10))
        box.insert('1.0', now)
        box.grid(row=1, column=0, sticky='we', pady=4)
        if now != base:
            ttk.Label(self.form, text='Original: ' + base, wraplength=380, foreground='#0a6b2f').grid(row=2, column=0, sticky='w')

        def save():
            v = box.get('1.0', 'end-1c')
            if self.guard(self.kit.set_text, p, lang, key, v) is None:
                self.log(f'text {key} saved')
                cur = self.current
                self.reload()
                self.current = cur
                if self.grid.exists('t:' + cur):
                    self.grid.selection_set('t:' + cur)
        ttk.Button(self.formbar, text='Save text', command=save).pack(side='left')
        ttk.Button(self.formbar, text='Back to original',
                   command=lambda: (box.delete('1.0', 'end'), box.insert('1.0', base), save())).pack(side='left', padx=6)

    # ------------------------------------------------------------ live link
    def tick(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == 'log':
                    self.log(val)
                elif kind == 'error':
                    messagebox.showerror('Creation Kit', val)
                elif kind == 'reload':
                    self.load_projects()
                    self.reload_keep()
        except queue.Empty:
            pass
        # edits made from outside (Claude, the command line, another editor) show up by themselves
        try:
            snap = self.kit.snapshot(self.project())
        except KitError:
            snap = None
        if snap != self.snap:
            self.log('Project files changed outside the editor - reloaded.')
            self.load_projects()
            self.reload_keep()
        self.run_inbox()
        self.root.after(1000, self.tick)

    def run_inbox(self):
        for f in sorted(os.listdir(INBOX)) if os.path.isdir(INBOX) else []:
            if not f.endswith('.json'):
                continue
            path = os.path.join(INBOX, f)
            try:
                with open(path, encoding='utf-8-sig') as fh:
                    cmds = json.load(fh).get('commands', [])
            except (OSError, ValueError):
                continue                    # still being written
            results = []
            for c in cmds:
                try:
                    results.append({'command': c, 'ok': True, 'output': dcck.run(self.kit, list(c))})
                except KitError as e:
                    results.append({'command': c, 'ok': False, 'output': str(e)})
                except Exception as e:
                    results.append({'command': c, 'ok': False, 'output': f'{type(e).__name__}: {e}'})
            with open(os.path.join(OUTBOX, f[:-5] + '.result.json'), 'w', encoding='utf-8') as fh:
                json.dump(results, fh, indent=2, ensure_ascii=False)
            os.remove(path)
            ok = sum(r['ok'] for r in results)
            self.log(f'Ran {len(results)} command(s) from {f}: {ok} ok' + (f', {len(results) - ok} failed' if ok < len(results) else ''))
            self.load_projects()
            self.reload_keep()


def main():
    root = tk.Tk()
    Kit(root)
    root.mainloop()


if __name__ == '__main__':
    main()
