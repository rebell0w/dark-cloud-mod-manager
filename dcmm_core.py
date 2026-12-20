"""Dark Cloud Mod Manager - core logic (no GUI).

Mods live in <mods>/<ModName>/ and can contain:
  mod.json   optional: {"name", "version", "author", "description"}
  data/      CONTENT: files laid out like the game's data folder (e.g. data/dun/pack/maindat.pac).
             They replace or add game files. Nothing in your real data folder is touched: the
             manager builds port/run/data_modded out of hard links plus the mod files.
  patches/   CODE: unified diffs (*.patch / *.diff) against the Chronicle source tree.
  source/    CODE: whole files copied over the Chronicle source tree (same relative paths).

Lower in the list wins when two mods replace the same data file (a picture, a model, a text).
Code never works that way: patches are merged, and one that does not fit stops the build. The code
mods go on in an order of their own (code_mods), worked out from the mods' mod.json files alone, so
the same selection gives the same source for every player, however their list is sorted.
Code changes are always undone from backups before the enabled set is applied again, so the
source tree only ever holds the original plus the mods that are currently enabled.

services/ (beside this file) holds small engine additions several mods build on. A mod names those
it uses ("services" in mod.json); each goes on once, before the mods, and only if a mod that is on
uses it.
"""
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile

CONFIG = 'windows-x64-release'
SERVICES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'services')

# Settings tab's Dev Tools section: the mod that gives the game its test options, and the dungeons
# (by number, as the game counts them) with how many floors each has (MaxFloorTbl).
DEV_TOOLS = 'Dev Tools'
DUNGEONS = (('Divine Beast Cave', 15), ('Wise Owl Forest', 17), ('Shipwreck', 18),
            ('Sun and Moon Temple', 18), ('Moon Sea', 15), ('Gallery of Time', 25))
# Where a Dev Tools test game can start: (name, --jump value, chapter for --story, dungeon number or None).
PLACES = (('Norune Village', 'edit:0', 1, None), ('Divine Beast Cave', 'dungeon:0', 1, 0),
          ('Matataki Village', 'edit:1', 2, None), ('Wise Owl Forest', 'dungeon:1', 2, 1),
          ('Queens', 'edit:2', 3, None), ('Shipwreck', 'dungeon:2', 3, 2),
          ('Muska Lacka', 'edit:3', 4, None), ('Sun and Moon Temple', 'dungeon:3', 4, 3),
          ('Yellow Drops', 'edit:4', 5, None), ('Moon Sea', 'dungeon:4', 5, 4),
          ('Gallery of Time', 'dungeon:5', 6, 5))


def sha1(path):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def read_text(path):
    """A source file's text exactly as stored (None if missing); writes back byte for byte."""
    if not os.path.isfile(path):
        return None
    with open(path, encoding='utf-8', errors='surrogateescape', newline='') as f:
        return f.read()


def write_text(path, text):
    with open(path, 'w', encoding='utf-8', errors='surrogateescape', newline='') as f:
        f.write(text)


# Another program (an editor, the indexer, the compiler of a build that just ended) may hold a source file open or
# mapped for a moment: a write then fails (OSError EINVAL / EACCES) and succeeds a little later.
RETRY_WAITS = (0.2, 0.5, 1, 2, 4, 8)


def retry_io(fn, *args):
    """fn(*args), tried again after a short wait each time it fails with OSError; the last failure is raised."""
    for wait in RETRY_WAITS:
        try:
            return fn(*args)
        except OSError:
            time.sleep(wait)
    return fn(*args)


def norm(rel):
    return rel.replace('\\', '/').strip('/')


def walk_files(root):
    """Relative '/'-separated paths of every file under root."""
    out = []
    for d, _, files in os.walk(root):
        rel = norm(d[len(root):])
        out += [f'{rel}/{f}' if rel else f for f in files]
    return sorted(out)


def _try_lock(f):
    """Takes the operating system's lock on f's first byte, or returns False if another holds it."""
    try:
        if os.name == 'nt':
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(f):
    if os.name == 'nt':
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_UN)


# ---------------------------------------------------------------- mods

def _same_file(a, b):
    """Whether a is b (a hard link to it), or a copy of it with the same size and time."""
    try:
        if os.path.samefile(a, b):
            return True
        sa, sb = os.stat(a), os.stat(b)
        return sa.st_size == sb.st_size and sa.st_mtime_ns == sb.st_mtime_ns
    except OSError:
        return False


def _link_over(src, dst):
    """Puts src at dst (a hard link, else a copy) in one step, so a game reading dst never finds it missing."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + '.dcmm-new'
    if os.path.lexists(tmp):
        os.remove(tmp)
    try:
        os.link(src, tmp)
    except OSError:
        shutil.copy2(src, tmp)
    for attempt in range(10):           # the game may have dst open for a moment
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:
            if attempt == 9:
                os.remove(tmp)
                raise
            time.sleep(0.1)


def names(meta, key):
    v = meta.get(key, [])
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []


def version_key(v):
    return [int(x) for x in re.findall(r'\d+', str(v))]


def version_ok(have, want):
    """Whether version `have` ("0.7.6") is within `want` (">=0.7, <1"); no `want`: any. ValueError if `want` is no such text."""
    for part in (want or '').split(','):
        if not part.strip():
            continue
        m = re.fullmatch(r'\s*(>=|<=|==|=|>|<)\s*(\d+(?:\.\d+)*)\s*', part)
        if not m:
            raise ValueError(f'"{part.strip()}" is not a version range (like >=0.7 or <1)')
        a, b = version_key(have), version_key(m.group(2))
        n = max(len(a), len(b))
        a, b = a + [0] * (n - len(a)), b + [0] * (n - len(b))
        if not {'>=': a >= b, '<=': a <= b, '>': a > b, '<': a < b}.get(m.group(1), a == b):
            return False
    return True


def sort_mods(mods):
    """Mods in the order given, each moved below what its mod.json requires or loads after. A cycle keeps the order given."""
    before = {m.id: set(names(m.meta, 'requires') + names(m.meta, 'load_after')) & {x.id for x in mods} for m in mods}
    out, placed, left = [], set(), list(mods)
    while left:
        m = next((m for m in left if before[m.id] <= placed), left[0])
        left.remove(m)
        out.append(m)
        placed.add(m.id)
    return out


def code_order(mods):
    """The order code mods go on: by name, then as their mod.json files ask. Not the player's list order."""
    return sort_mods(sorted(mods, key=lambda m: m.id.lower()))


def code_steps(mods):
    """[(mod or None, what, file, rel)] that turn the original source into these mods' source, in order: 'patch' a diff,
    'source' a whole file put at rel. Mods' patches for another mod (patches/with/<it>/) go on last."""
    mods = code_order([m for m in mods if m.has_code])
    on = {m.id: m for m in mods}
    out = []
    for name in sorted({s for m in mods for s in names(m.meta, 'services')}):
        out.append((None, 'patch', os.path.join(SERVICES, name + '.patch'), None))
    for m in mods:
        out += [(m, 'source', os.path.join(m.source_dir, *rel.split('/')), rel) for rel in m.source_files()]
        out += [(m, 'patch', pf, None) for pf in m.patch_files()]
    for m in mods:
        out += [(m, 'patch', pf, None) for _, pf in m.compat_patches(on)]
    return out


class Mod:
    def __init__(self, folder):
        self.folder = folder
        self.id = os.path.basename(folder)
        meta = {}
        self.broken = ''                                   # why mod.json could not be read
        mj = os.path.join(folder, 'mod.json')
        if os.path.isfile(mj):
            try:
                with open(mj, encoding='utf-8-sig') as f:
                    meta = json.load(f)
                if not isinstance(meta, dict):
                    raise ValueError('it must be a JSON object')
            except Exception as e:
                self.broken = str(e)
                meta = {'description': f'(mod.json could not be read: {e})'}
        self.meta = meta
        self.name = meta.get('name') or self.id
        self.version = str(meta.get('version', ''))
        self.author = meta.get('author', '')
        self.description = meta.get('description', '')
        self.data_dir = os.path.join(folder, 'data')
        self.patch_dir = os.path.join(folder, 'patches')
        self.source_dir = os.path.join(folder, 'source')
        self.pack_dir = os.path.join(folder, 'datapack')   # gameplay tables (items, weapons...) - Creation Kit
        self.lang_dir = os.path.join(folder, 'lang')       # changed game text, per language - Creation Kit

    def data_files(self):
        return walk_files(self.data_dir) if os.path.isdir(self.data_dir) else []

    def content(self):
        """(path in the game's data, file in the mod) of each data file. A script's source <path>.stb.dcs stands for
        <path>.stb (the manager compiles it, dcscript.py); <path>.stb.messages goes with it."""
        out = []
        for rel in self.data_files():
            low = rel.lower()
            if low.endswith('.stb.messages'):
                continue
            out.append((rel[:-4] if low.endswith('.stb.dcs') else rel, os.path.join(self.data_dir, rel)))
        return out

    def patch_files(self):
        if not os.path.isdir(self.patch_dir):
            return []
        return sorted(os.path.join(self.patch_dir, f) for f in os.listdir(self.patch_dir)
                      if f.lower().endswith(('.patch', '.diff')))

    def compat_patches(self, enabled):
        """[(other mod, patch file)] from patches/with/<other mod>/: changes that only make sense when that mod is on
        too. They go on after every mod's own patches, so the load order between the two does not matter. `enabled`:
        the mods that are on, {id: Mod}; one of a version this mod's "versions" rules out counts as off here."""
        root = os.path.join(self.patch_dir, 'with')
        if not os.path.isdir(root):
            return []
        return [(o, os.path.join(root, o, f)) for o in sorted(os.listdir(root))
                if o in enabled and os.path.isdir(os.path.join(root, o)) and self.fits_version(enabled, o)
                for f in sorted(os.listdir(os.path.join(root, o))) if f.lower().endswith(('.patch', '.diff'))]

    def integrates(self):
        """Mods this one does more with when they are on too: named in "optional" or with a patches/with/ folder."""
        root = os.path.join(self.patch_dir, 'with')
        return sorted(set(names(self.meta, 'optional')) | set(os.listdir(root) if os.path.isdir(root) else []))

    def wants_version(self, other):
        v = self.meta.get('versions')
        return v.get(other, '') if isinstance(v, dict) and isinstance(v.get(other, ''), str) else ''

    def fits_version(self, mods, other):
        try:
            return not isinstance(mods, dict) or version_ok(mods[other].version, self.wants_version(other))
        except ValueError:
            return False

    def source_files(self):
        return walk_files(self.source_dir) if os.path.isdir(self.source_dir) else []

    def pack_files(self):
        return walk_files(self.pack_dir) if os.path.isdir(self.pack_dir) else []

    def lang_files(self):
        return [f for f in walk_files(self.lang_dir) if f.endswith('.json') and '/' not in f] \
            if os.path.isdir(self.lang_dir) else []

    @property
    def has_content(self):
        return any(files for d in (self.data_dir, self.pack_dir, self.lang_dir) for _, _, files in os.walk(d))

    @property
    def has_code(self):
        return bool(self.patch_files() or self.source_files())

    @property
    def kind(self):
        k = [n for n, v in (('Content', self.has_content), ('Code', self.has_code)) if v]
        return ' + '.join(k) if k else 'Empty'

    def signature(self, content=True, code=True):
        parts = []
        files = []
        if content:
            files += [os.path.join(self.data_dir, r) for r in self.data_files()]
            files += [os.path.join(self.pack_dir, r) for r in self.pack_files()]
            files += [os.path.join(self.lang_dir, r) for r in self.lang_files()]
        if code:
            files += self.patch_files() + [os.path.join(self.source_dir, r) for r in self.source_files()]
            with_dir = os.path.join(self.patch_dir, 'with')
            files += [os.path.join(with_dir, r) for r in (walk_files(with_dir) if os.path.isdir(with_dir) else [])]
        for p in files:
            st = os.stat(p)
            parts.append(f'{p}|{st.st_size}|{st.st_mtime_ns}')
        return parts


# ---------------------------------------------------------------- unified diff

class PatchError(Exception):
    pass


def merge_edit(original, applied, now):
    """Three-way merge of a hand edit: the changes from `applied` (the file as the mods left it) to `now`, put onto
    `original` where they touch only lines the mods left as they were. Raises PatchError naming the first line of the
    edit that is on (or right against) a line a mod changed."""
    import difflib
    o, a, n = (t.splitlines(keepends=True) for t in (original, applied, now))
    ka, ko, kn = ([x.rstrip('\r\n') for x in t] for t in (a, o, n))  # line endings don't count
    to_original = {}  # line of `applied` -> line of `original`, for the lines no mod changed
    for tag, i1, i2, j1, _ in difflib.SequenceMatcher(None, ka, ko, autojunk=False).get_opcodes():
        if tag == 'equal':
            to_original.update((i1 + k, j1 + k) for k in range(i2 - i1))
    crlf = sum(x.endswith('\r\n') for x in o) * 2 > len(o)
    edits = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ka, kn, autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        if i2 > i1:  # lines changed or removed: all of them the original's, in one run
            if any(i not in to_original for i in range(i1, i2)) or to_original[i2 - 1] - to_original[i1] != i2 - 1 - i1:
                raise PatchError(f'your edit at line {j1 + 1} changes a line a code mod changed')
            start, end = to_original[i1], to_original[i2 - 1] + 1
        else:  # lines added: between two of the original's lines (or at an end), not against a mod's change
            at = set()
            for i, off in ((i1 - 1, 1), (i1, 0)):
                if 0 <= i < len(a):
                    if i not in to_original:
                        raise PatchError(f'your edit at line {j1 + 1} is right against a line a code mod changed')
                    at.add(to_original[i] + off)
            if len(at) > 1:
                raise PatchError(f'your edit at line {j1 + 1} is where a code mod took lines out')
            start = end = at.pop() if at else 0
        lines = [x.rstrip('\r\n') + ('\r\n' if crlf else '\n') if x.endswith('\n') else x for x in n[j1:j2]]
        edits.append((start, end, lines))
    if o and edits and edits[-1][0] == len(o) and not o[-1].endswith('\n'):
        o[-1] += '\r\n' if crlf else '\n'  # something now follows the original's unterminated last line
    for start, end, lines in reversed(edits):
        o[start:end] = lines
    return ''.join(o)


def parse_patch(text):
    """-> list of (old_path, new_path, hunks); hunk = (old_start, [(tag, line)])."""
    files = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].startswith('--- ') and i + 1 < len(lines) and lines[i + 1].startswith('+++ '):
            old = lines[i][4:].split('\t')[0].strip()
            new = lines[i + 1][4:].split('\t')[0].strip()
            i += 2
            hunks = []
            while i < len(lines) and lines[i].startswith('@@'):
                m = re.match(r'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@', lines[i])
                if not m:
                    raise PatchError(f'bad hunk header: {lines[i]}')
                old_n = int(m.group(2)) if m.group(2) is not None else 1
                new_n = int(m.group(4)) if m.group(4) is not None else 1
                start = int(m.group(1))
                i += 1
                body = []
                o = n = 0
                while i < len(lines) and (o < old_n or n < new_n):
                    l = lines[i]
                    if l.startswith('\\'):
                        i += 1
                        continue
                    tag, s = (l[:1], l[1:]) if l else (' ', '')
                    if tag == ' ':
                        o += 1; n += 1
                    elif tag == '-':
                        o += 1
                    elif tag == '+':
                        n += 1
                    else:
                        raise PatchError(f'bad line in hunk: {l!r}')
                    body.append((tag, s))
                    i += 1
                while i < len(lines) and lines[i].startswith('\\'):
                    i += 1
                hunks.append((start, body))
            files.append((old, new, hunks))
        else:
            i += 1
    return files


def strip_prefix(p):
    if p == '/dev/null':
        return None
    p = norm(p)
    if p.startswith(('a/', 'b/')):
        p = p[2:]
    return p


def apply_hunks(text, hunks, label, doubts=None):
    """Apply hunks to text (any line endings). Searches near the stated line if code moved. doubts: a list that gets
    a line for each hunk that fits in more places than one (with other mods on it may go to the wrong one)."""
    eol = '\r\n' if '\r\n' in text else '\n'
    had_final_eol = text.endswith(('\n', '\r'))
    lines = text.splitlines()
    offset = 0
    for start, body in hunks:
        old = [s for t, s in body if t in ' -']
        new = [s for t, s in body if t in ' +']
        want = max(0, start - 1 + offset) if old else max(0, start + offset)
        want = min(want, len(lines))  # so the search below reaches every line

        def match(at):
            if at < 0 or at + len(old) > len(lines):
                return False
            return all(lines[at + k].rstrip() == old[k].rstrip() for k in range(len(old)))

        at = None
        for d in range(0, len(lines) + 1):
            for cand in (want - d, want + d) if d else (want,):
                if match(cand):
                    at = cand
                    break
            if at is not None:
                break
        if at is None:
            raise PatchError(f'{label}: hunk at line {start} does not match (the code it changes has moved or changed)')
        if doubts is not None and old:
            others = [i + 1 for i in range(len(lines)) if i != at and match(i)]
            if others:
                doubts.append(f'{label}: the hunk at line {start} also fits at line {", ".join(map(str, others[:4]))} - '
                              'give it more lines of context')
        lines[at:at + len(old)] = new
        # = not +=: (at - start) already holds every earlier shift; adding it again sent later hunks off the file
        offset = (at - (start - 1 if old else start)) + len(new) - len(old)
    out = eol.join(lines)
    if lines and (had_final_eol or not text):
        out += eol
    return out


# ---------------------------------------------------------------- manager


def split_hd_loader(mods_dir, log=print):
    """HD Textures up to 0.3.1 (the texture downloads) carry the big-texture engine change that is now the mod
    HD Texture Loader: with both installed it would go in twice. Move the old copy aside (HD Textures/_old_loader)
    and have HD Textures require the loader, as 0.4 does."""
    hd, loader = os.path.join(mods_dir, 'HD Textures'), os.path.join(mods_dir, 'HD Texture Loader')
    old = [os.path.join(hd, 'patches', 'hd_textures.patch'), os.path.join(hd, 'coop', 'hd_textures_coop.patch')]
    if not os.path.isdir(loader) or not any(os.path.isfile(p) for p in old):
        return
    aside = os.path.join(hd, '_old_loader')
    os.makedirs(aside, exist_ok=True)
    for p in old:
        if os.path.isfile(p):
            shutil.move(p, os.path.join(aside, os.path.basename(p)))
            try:
                os.rmdir(os.path.dirname(p))
            except OSError:
                pass
    mj = os.path.join(hd, 'mod.json')
    try:
        with open(mj, encoding='utf-8-sig') as f:
            meta = json.load(f)
    except (OSError, ValueError):
        meta = {'name': 'HD Textures'}
    meta.pop('coop', None)
    meta['requires'] = ['HD Texture Loader'] + [r for r in meta.get('requires', []) if r != 'HD Texture Loader']
    with open(mj, 'w', encoding='utf-8') as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    log('HD Textures: its old copy of the engine change moved to HD Textures\\_old_loader (HD Texture Loader has it now)')


class Manager:
    def __init__(self, home, log=print):
        self.home = home                       # folder that holds dcmm.py
        self.log = log
        self.settings_path = os.path.join(home, 'settings.json')
        self.state_path = os.path.join(home, 'state.json')
        self.pristine = os.path.join(home, '.backup_source')
        self.applied = os.path.join(home, '.applied_source')  # touched files as the last apply left them
        root = os.path.dirname(home)
        self.settings = {
            'chronicle': os.path.join(root, 'Chronicle'),
            'mods': os.path.join(root, 'mods'),
            'iso': r'F:\Emulators\Playstation\ISOs\Dark Cloud (USA).iso',
            'pcsx2_patches': r'F:\Documents\PCSX2\patches',
            'pcsx2_gamesettings': r'F:\Documents\PCSX2\gamesettings\SCUS-97111_A5C05C78.ini',
            'pcsx2_crc': 'A5C05C78',
            'coop_helper': r'D:\Games\PCSX2\DarkCloudCoop\coop_helper.bat',
            'launch_args': '',
        }
        self.settings.update(self._load(self.settings_path, {}))
        self.state = {'order': [], 'enabled': [], 'touched': {}, 'code_sig': None, 'content_sig': None,
                      'lang_owned': []}
        self.state.update(self._load(self.state_path, {}))
        self._seen = {}  # CODE_KEYS as last loaded/saved here, to tell our changes from another process's
        self._locked = threading.local()  # source_lock's depth on this thread
        self._mark_seen()
        os.makedirs(self.settings['mods'], exist_ok=True)
        split_hd_loader(self.settings['mods'], log)

    CODE_KEYS = ('touched', 'code_sig', 'built')  # the build's records: written only right after a reload (apply/restore/capture)

    def _mark_seen(self):
        self._seen = {k: json.loads(json.dumps(self.state.get(k))) for k in self.CODE_KEYS}

    # -- persistence
    @staticmethod
    def _load(path, default):
        try:
            with open(path, encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return default

    def reload_state(self, keys=None):
        """Pick up changes another window (Mod Manager / Creation Kit / dcmod) saved; only `keys` if given."""
        disk = self._load(self.state_path, {})
        for k, v in disk.items():
            if keys is None or k in keys:
                self.state[k] = v
                if k in self.CODE_KEYS:
                    self._seen[k] = json.loads(json.dumps(v))

    def save(self):
        """Several windows and dcmod runs share these files. The build's records (CODE_KEYS) are written only if this
        instance changed them: an old window saving something else must not put back old records of the source."""
        disk = self._load(self.state_path, {})
        for k in self.CODE_KEYS:
            if k in disk and self.state.get(k) == self._seen.get(k):
                self.state[k] = disk[k]
        for path, obj in ((self.settings_path, self.settings), (self.state_path, self.state)):
            tmp = path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(obj, f, indent=2)
            for left in range(40, -1, -1):               # Windows refuses while another window or dcmod reads it
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if not left:
                        raise
                    time.sleep(0.05)
        self._mark_seen()

    @contextlib.contextmanager
    def source_lock(self, what):
        """One change of the Chronicle source at a time. Mod Manager windows, the Creation Kit, dcmod runs and scripts
        all apply mods into the same source tree and build it: two at once would build one set of mods while the other
        rewrites the files. The lock is the operating system's (on .source.lock), so it goes with the process that
        held it - a crash leaves nothing to clean up. Whoever comes second waits. Re-entrant on one thread."""
        depth = getattr(self._locked, 'depth', 0)
        if depth:
            self._locked.depth = depth + 1
            try:
                yield
            finally:
                self._locked.depth = depth
            return
        path = os.path.join(self.home, '.source.lock')
        who = path + '.who'
        f = open(path, 'a+b')
        try:
            told = 0.0
            while not _try_lock(f):
                if time.time() - told > 60:
                    holder = (read_text(who) or '').strip() or 'another Mod Manager window or dcmod run'
                    self.log(f'Waiting for the source: {holder} is using it...')
                    told = time.time()
                time.sleep(0.5)
            try:
                with open(who, 'w', encoding='utf-8') as w:
                    w.write(f'{what} (process {os.getpid()}, since {time.strftime("%H:%M:%S")})')
            except OSError:
                pass
            self._locked.depth = 1
            try:
                yield
            finally:
                self._locked.depth = 0
                _unlock(f)
        finally:
            f.close()

    # -- paths
    @property
    def chronicle(self):
        return self.settings['chronicle']

    @property
    def run_dir(self):
        return os.path.join(self.chronicle, 'port', 'run')

    @property
    def base_data(self):
        return os.path.join(self.run_dir, 'data')

    @property
    def modded_data(self):
        return os.path.join(self.run_dir, 'data_modded')

    @property
    def exe(self):
        return os.path.join(self.chronicle, 'port', 'build', CONFIG, 'darkcloud.exe')

    # -- mod list
    def mods(self):
        root = self.settings['mods']
        found = {}
        for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
            p = os.path.join(root, name)
            if os.path.isdir(p) and not name.startswith(('.', '_')):
                found[name] = Mod(p)
        order = [m for m in self.state['order'] if m in found]
        order += [m for m in found if m not in order]
        out = sort_mods([found[m] for m in order])   # the list always follows the mods' own rules
        self.state['order'] = [m.id for m in out]
        self.state['enabled'] = [m for m in self.state['enabled'] if m in found]
        return out

    def enabled_mods(self):
        en = set(self.state['enabled'])
        return [m for m in self.mods() if m.id in en]

    def with_requirements(self, ids, mods=None):
        """ids and every installed mod they need, and those need. mods: {id: Mod} when they were read already."""
        mods = mods or {m.id: m for m in self.mods()}
        out, todo = set(), list(ids)
        while todo:
            i = todo.pop()
            if i in mods and i not in out:
                out.add(i)
                todo += names(mods[i].meta, 'requires')
        return out

    def needed_by(self, mod_id):
        """The turned-on mods that cannot run without mod_id."""
        mods = {m.id: m for m in self.mods()}
        return [i for i in mods if i in self.state['enabled'] and i != mod_id and mod_id in self.with_requirements([i], mods)]

    def set_enabled(self, mod_id, on):
        """Turns a mod on with what it needs, or off with what needs it. -> the other mods that changed with it."""
        self.reload_state()
        en = set(self.state['enabled'])
        change = self.with_requirements([mod_id]) - en if on else {mod_id, *self.needed_by(mod_id)} & en
        self.set_selection(en | change if on else en - change)
        return sorted(change - {mod_id})

    def set_selection(self, ids):
        """Exactly these mods on."""
        self.state['enabled'] = [m.id for m in self.mods() if m.id in ids]
        self.save()

    def move(self, mod_id, delta):
        self.reload_state()
        self.mods()
        o = self.state['order']
        i = o.index(mod_id)
        j = max(0, min(len(o) - 1, i + delta))
        o.insert(j, o.pop(i))
        self.save()

    def new_mod(self, name):
        safe = re.sub(r'[<>:"/\\|?*]', '_', name).strip() or 'New Mod'
        p = os.path.join(self.settings['mods'], safe)
        if os.path.exists(p):
            raise FileExistsError(f'a mod folder called "{safe}" already exists')
        for sub in ('data', 'patches', 'source'):
            os.makedirs(os.path.join(p, sub))
        with open(os.path.join(p, 'mod.json'), 'w', encoding='utf-8') as f:
            json.dump({'name': name, 'version': '1.0', 'author': '', 'description': 'What this mod does.',
                       'requires': [], 'load_after': [], 'incompatible': []}, f, indent=2)
        return p

    def install_zip(self, zpath):
        with zipfile.ZipFile(zpath) as z:
            names = [n for n in z.namelist() if not n.endswith('/')]
            tops = {n.split('/')[0] for n in z.namelist()}
            strip = len(tops) == 1 and all('/' in n for n in names) and \
                not {n.split('/')[0] for n in names} & {'data', 'patches', 'source', 'mod.json'}
            base = next(iter(tops)) if strip else os.path.splitext(os.path.basename(zpath))[0]
            dest = os.path.join(self.settings['mods'], base)
            if os.path.exists(dest):
                raise FileExistsError(f'"{base}" is already installed - remove it first')
            for n in names:
                rel = n.split('/', 1)[1] if strip else n
                target = os.path.normpath(os.path.join(dest, rel))
                if not target.startswith(os.path.normpath(dest) + os.sep):
                    raise PatchError(f'unsafe path in zip: {n}')
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(n) as src, open(target, 'wb') as dst:
                    shutil.copyfileobj(src, dst)
        return base

    # -- content
    def content_signature(self):
        return [m.id for m in self.enabled_mods()] + \
            [s for m in self.enabled_mods() for s in m.signature(code=False)]

    def deploy_packs(self):
        """Creation Kit output: datapacks beside the data folder, merged text in save/lang."""
        root = os.path.join(self.run_dir, 'datapacks')
        cfg = os.path.join(root, 'datapacks.json')
        order = []
        if os.path.isfile(cfg):
            try:
                with open(cfg, encoding='utf-8-sig') as f:
                    order = [p for p in json.load(f).get('load_order', []) if not str(p).startswith('dcmm_')]
            except Exception:
                order = []
        if os.path.isdir(root):
            for d in os.listdir(root):
                if d.startswith('dcmm_') and os.path.isdir(os.path.join(root, d)):
                    shutil.rmtree(os.path.join(root, d))
        for m in self.enabled_mods():
            if m.pack_files():
                name = 'dcmm_' + re.sub(r'[^a-z0-9_]+', '_', m.id.lower()).strip('_')
                shutil.copytree(m.pack_dir, os.path.join(root, name))
                order.append(name)
                self.log(f'  {m.name}: data pack installed')
        if order or os.path.isfile(cfg):
            os.makedirs(root, exist_ok=True)
            with open(cfg, 'w', encoding='utf-8') as f:
                json.dump({'schema_version': 1, 'load_order': order}, f, indent=2)

        lang_dir = os.path.join(self.run_dir, 'save', 'lang')
        layers = {}
        for m in self.enabled_mods():
            for lf in m.lang_files():
                with open(os.path.join(m.lang_dir, lf), encoding='utf-8-sig') as f:
                    layers.setdefault(lf[:-5], []).append(json.load(f))
        owned = set(self.state.get('lang_owned', []))
        for code in owned - set(layers):            # a language no enabled mod changes any more
            p = os.path.join(lang_dir, code + '.json')
            if os.path.isfile(p):
                os.remove(p)
            if os.path.isfile(p + '.user-backup'):
                os.replace(p + '.user-backup', p)
        for code, parts in layers.items():
            p = os.path.join(lang_dir, code + '.json')
            os.makedirs(lang_dir, exist_ok=True)
            if os.path.isfile(p) and code not in owned:
                os.replace(p, p + '.user-backup')    # your own translation file stays the bottom layer
            merged = {}
            if os.path.isfile(p + '.user-backup'):
                with open(p + '.user-backup', encoding='utf-8-sig') as f:
                    merged.update(json.load(f))
            for part in parts:
                merged.update(part)
            with open(p, 'w', encoding='utf-8') as f:
                json.dump(merged, f, indent=2, ensure_ascii=False)
            self.log(f'  text: {code} ({len(merged)} message(s) changed)')
        self.state['lang_owned'] = sorted(layers)
        self.save()

    def deploy_content(self, force=False):
        """Returns the data folder the game should use."""
        self.deploy_packs()
        mods = [m for m in self.enabled_mods() if m.data_files()]
        if not mods:
            return self.base_data
        if not os.path.isdir(self.base_data) or not os.listdir(self.base_data):
            raise PatchError(f'no extracted game data in {self.base_data} - run Setup_Chronicle.bat first')
        sig = self.content_signature()
        if not force and sig == self.state.get('content_sig') and os.path.isdir(self.modded_data):
            self.log('Content mods unchanged, reusing data_modded.')
            return self.modded_data
        self.log('Building data_modded (links to your original data + mod files)...')
        self.state['content_sig'] = None     # until it is whole again: one broken off here is never taken for finished
        self.save()
        if os.path.isdir(self.modded_data):
            shutil.rmtree(self.modded_data)
        linked = copied = 0
        for rel in walk_files(self.base_data):
            src = os.path.join(self.base_data, rel)
            dst = os.path.join(self.modded_data, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            try:
                os.link(src, dst); linked += 1
            except OSError:
                shutil.copy2(src, dst); copied += 1
        self.log(f'  {linked} files linked' + (f', {copied} copied' if copied else ''))
        existing = {r.lower(): r for r in walk_files(self.modded_data)}
        for m in mods:                       # later mods overwrite earlier ones
            n = 0
            for rel, src in m.content():
                src = self._source(src)
                if src is None:
                    continue
                dst = os.path.join(self.modded_data, existing.get(rel.lower(), rel))
                if os.path.lexists(dst):
                    os.remove(dst)           # break the hard link first so the original stays untouched
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                try:
                    os.link(src, dst)        # the game only reads: a link is as good as a copy
                except OSError:
                    shutil.copy2(src, dst)
                existing[rel.lower()] = existing.get(rel.lower(), rel)
                n += 1
            self.log(f'  {m.name}: {n} file(s)')
        self.state['content_sig'] = sig
        self.save()
        return self.modded_data

    # -- code
    def code_signature(self):
        mods = code_order([m for m in self.enabled_mods() if m.has_code])
        out = [m.id for m in mods] + [s for m in mods for s in m.signature(content=False)]
        for m, _, f, _ in code_steps(mods):  # what mod.json decides: the services used, the patches for other mods
            out.append(f'{m.id if m else "service"}>{os.path.basename(f)}' + ('' if m or not os.path.isfile(f) else sha1(f)))
        return out

    def _src(self, rel):
        return os.path.join(self.chronicle, *rel.split('/'))

    def _remember(self, rel):
        t = self.state['touched']
        if rel in t:
            return
        p = self._src(rel)
        existed = os.path.isfile(p)
        if existed:
            b = os.path.join(self.pristine, *rel.split('/'))
            os.makedirs(os.path.dirname(b), exist_ok=True)
            shutil.copy2(p, b)
        t[rel] = {'existed': existed, 'after': None}

    def _keep_applied(self, rel):
        """Note rel as the code mods left it (hash and a copy), so a later hand edit can be told apart from them."""
        p = self._src(rel)
        info = self.state['touched'][rel]
        info['after'] = sha1(p) if os.path.isfile(p) else None
        if info['after'] is not None:
            a = os.path.join(self.applied, *rel.split('/'))
            os.makedirs(os.path.dirname(a), exist_ok=True)
            shutil.copyfile(p, a)

    def _is_hand_edited(self, rel, info):
        if info.get('after') is None:
            return False
        p, a = self._src(rel), os.path.join(self.applied, *rel.split('/'))
        now = sha1(p) if os.path.isfile(p) else None
        # the kept copy wins over the record: an older process may have saved an old record over the newer one
        return now != info['after'] and not (now is not None and os.path.isfile(a) and sha1(a) == now)

    def hand_edited(self):
        """[rel] of files the code mods change that were edited by hand since the mods were applied."""
        return sorted(rel for rel, info in self.state['touched'].items() if self._is_hand_edited(rel, info))

    def _applied_text(self, rel, info):
        a = os.path.join(self.applied, *rel.split('/'))
        if os.path.isfile(a):  # written with the record by the last apply; newer than an overwritten record
            return read_text(a)
        import modkit  # no copy (applied by an older Mod Manager): rebuild it from the original and the enabled mods
        try:
            text = modkit._expected(self, rel)
        except (PatchError, OSError):
            text = None
        if text is not None and hashlib.sha1(text.encode('utf-8', 'surrogateescape')).hexdigest() == info['after']:
            return text
        raise PatchError(f'{rel} was edited by hand after the code mods were applied, and the Mod Manager cannot tell '
                         'your edit apart from the mods\' changes (the enabled mods or their patches changed since). '
                         'Nothing was changed. Copy your edit out and undo it in the file, then build again.')

    def restore_source(self, fresh=True):
        """Undo every code change the manager made. A file edited by hand since keeps the edit: it is taken as a diff
        against the file as the mods left it and put onto the original. If any edit does not fit, nothing changes."""
        with self.source_lock('putting the original source back'):
            self._restore_source(fresh)

    def _restore_source(self, fresh):
        import modkit
        if fresh:  # another window or dcmod run may have built since we loaded (apply_code's undo passes False)
            self.reload_state(('touched', 'code_sig'))
        t = self.state['touched']
        plan = {}  # rel -> ('copy', backup) | ('text', str) | None (remove)
        for rel, info in t.items():
            p, b = self._src(rel), os.path.join(self.pristine, *rel.split('/'))
            orig = ('copy', b) if info['existed'] else None
            plan[rel] = orig
            if not self._is_hand_edited(rel, info):
                continue
            fix = (f'Nothing was changed. Put the edit into a mod (py dcmod.py capture MOD {rel}, or the Mod Manager\'s '
                   '"Patch from My Edits") or undo it in the file, then build again.')
            now = read_text(p)
            if now is None:
                self.log(f'  {rel} was deleted by hand - leaving it deleted')
                plan[rel] = None
                continue
            try:
                if now == modkit._expected(self, rel):
                    continue  # the edit is already in a mod (its own copy or patch): the mods give this file again
            except PatchError:
                pass
            if not info['existed']:
                raise PatchError(f'{rel} is a file a code mod adds, and it was edited by hand: rebuilding the source '
                                 f'would lose the edit. {fix}')
            applied = self._applied_text(rel, info)
            diff = modkit._diff(rel, applied, now)
            try:
                whole = [m.name for m in self.enabled_mods() if rel in m.source_files()]
                if whole:
                    raise PatchError(f'{whole[0]} replaces the whole file')
                merged = merge_edit(read_text(b), applied, now)
                modkit._expected(self, rel, merged)  # the enabled mods must still go on top of it
                plan[rel] = ('text', merged)
            except PatchError as e:
                shown = diff.splitlines()
                shown = '\n'.join(shown[:40] + (['...'] if len(shown) > 40 else []))
                raise PatchError(f'{rel} was edited by hand where a code mod changed it, so the edit does not fit the '
                                 f'original file ({e}).\nYour edit, against the file as the mods left it:\n{shown}\n'
                                 f'{fix}') from None
            self.log(f'  {rel}: your hand edit is kept - moved onto the original, the mods go on top again')
        for rel, how in plan.items():
            p = self._src(rel)
            try:
                if how is None:
                    if os.path.isfile(p):
                        retry_io(os.remove, p)
                else:
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    if how[0] == 'copy':
                        retry_io(shutil.copyfile, how[1], p)  # a new mtime: the build must recompile what was put back
                    else:
                        retry_io(write_text, p, how[1])
            except OSError:
                # Half done: the files put back leave the record, the rest stay in it with their backups, so the next
                # build finishes this restore. This file may be half written: not a hand edit, just put back next time
                # (unless it holds a hand edit: that stays one, to be merged again).
                if how is None or how[0] == 'copy':
                    t[rel]['after'] = None
                self.state['code_sig'] = None
                self.save()
                self.log(f'  could not write {rel} (another program has it open?) - the restore is half done; '
                         'the next build finishes it')
                raise
            del t[rel]
        for d in (self.pristine, self.applied):
            if os.path.isdir(d):
                shutil.rmtree(d)
        self.state['code_sig'] = None
        self.save()

    def apply_code(self, force=False):
        """Returns True if the source changed (needs a build). To build right after, hold source_lock around both, so
        no one else applies other mods in between."""
        with self.source_lock('applying code mods'):
            return self._apply_code(force)

    def _apply_code(self, force):
        if not os.path.isfile(os.path.join(self.chronicle, 'build.bat')):
            raise PatchError(f'Chronicle source not found at {self.chronicle} - run Setup_Chronicle.bat first')
        self.reload_state(('touched', 'code_sig'))  # another window or dcmod run may have built since we loaded
        sig = self.code_signature()
        if not force and sig == self.state.get('code_sig'):
            if not os.path.isfile(os.path.join(self.home, '.source_base.zip')):
                self._snapshot()
            return False
        import modkit
        wrong = [f'{name} {msg}' for level, name, msg in modkit.order_problems(self) if level == modkit.ERROR]
        if wrong:
            raise PatchError('these mods cannot be built together:\n  ' + '\n  '.join(wrong) + '\nNothing was changed.')
        self.log('Applying code mods...')
        self.restore_source()
        self.state['built'] = {}  # the game on disk is no longer this source's
        try:
            for m, what, f, rel in code_steps(self.enabled_mods()):
                if what == 'source':
                    self._remember(rel)
                    dst = self._src(rel)
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    retry_io(shutil.copyfile, f, dst)  # a new mtime, so it rebuilds
                else:
                    self._apply_patch_file(m, f)
            for m in code_order([m for m in self.enabled_mods() if m.has_code]):
                self.log(f'  {m.name}: applied')
        except Exception:
            self.log('Undoing partial changes...')
            self.restore_source(fresh=False)
            raise
        for rel in self.state['touched']:
            self._keep_applied(rel)
        self.state['code_sig'] = sig
        self.save()
        self._snapshot()
        return True

    def _apply_patch_file(self, m, pf):
        who = m.name if m else 'Shared service'
        with open(pf, encoding='utf-8', errors='surrogateescape') as f:
            parsed = parse_patch(f.read())
        if not parsed:
            raise PatchError(f'{who}: {os.path.basename(pf)} has no changes in it')
        for old, new, hunks in parsed:
            o, n = strip_prefix(old), strip_prefix(new)
            rel = n or o
            self._remember(rel)
            if o is None:  # a file the patch makes is never the game's own, also where a past build noted it so
                self.state['touched'][rel]['existed'] = False
            p = self._src(rel)
            label = f'{who} / {os.path.basename(pf)} / {rel}'
            if n is None:                         # deleted file
                if os.path.isfile(p):
                    os.remove(p)
                continue
            if o is None:
                text = ''
            else:
                if not os.path.isfile(p):
                    raise PatchError(f'{label}: file not found in the source')
                with open(p, encoding='utf-8', errors='surrogateescape', newline='') as f:
                    text = f.read()
            out = apply_hunks(text, hunks, label)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            retry_io(write_text, p, out)

    def _snapshot(self):
        """The source with no code mod, kept so the Mod Manager can tell your own edits apart (modkit)."""
        try:
            import modkit
            modkit.snapshot_source(self)
        except Exception as e:  # only "Make patch from my edits" needs it
            self.log(f'  (could not keep a copy of the original source: {e})')

    # -- build / run
    def build(self, run_cmd):
        """run_cmd(args, cwd) -> exit code; streams its own output."""
        with self.source_lock('building the game'):
            self.reload_state(('touched', 'code_sig', 'built'))
            self.state['built'] = {}  # while it builds, and after a build that failed, the game is nobody's
            self.save()
            self.log(f'Building Chronicle ({CONFIG})...')
            began = time.time()
            # The full path: with NoDefaultCurrentDirectoryInExePath set, cmd does not look in the current folder.
            code = run_cmd(['cmd', '/c', os.path.join(self.chronicle, 'build.bat'), CONFIG], self.chronicle)
            if code == 0 and os.path.isfile(self.exe):
                self.state['built'] = {'sig': self.state.get('code_sig'), 'exe': self._exe_stamp(),
                                       'mods': [m.id for m in self.enabled_mods() if m.has_code]}
                self.save()
        if code != 0:
            import modkit
            blame = modkit.blame_build(self, began)
            raise PatchError(f'build failed (exit code {code}) - ' + ('\n  '.join(['it stopped here:'] + blame) if blame
                                                                      else 'see the log above'))
        self.log('Build finished.')

    def _exe_stamp(self):
        st = os.stat(self.exe)
        return [st.st_size, st.st_mtime_ns]

    def needs_build(self):
        """Whether the game on disk is not the one the applied source gives: never built, a build that failed, or a
        program put there by something else."""
        built = self.state.get('built')
        if not os.path.isfile(self.exe):
            return True
        if built is None:                    # built by a Mod Manager that kept no record
            return False
        return built.get('sig') != self.state.get('code_sig') or built.get('exe') != self._exe_stamp()

    def wrong_build(self):
        """Why the built game is not the turned-on mods' game ('' when it is), for playing without a build."""
        built, want = self.state.get('built'), {m.id for m in self.enabled_mods() if m.has_code}
        if built is None:
            sig = self.state.get('code_sig') or []
            have = {s for s in sig if '|' not in s and '>' not in s}
        elif not built:
            return 'the last build did not finish'
        else:
            have = set(built['mods'])
        diff = [f'{i} is on now' for i in sorted(want - have)] + [f'{i} is off now' for i in sorted(have - want)]
        return 'it was built with other code mods: ' + ', '.join(diff) if diff else ''

    def dev_args(self):
        """Game options from the Settings tab's Dev Tools section; only while the Dev Tools mod is on."""
        reach = self.settings.get('dev_reach', '')
        start = self.settings.get('dev_start', '')
        if not reach and not start:
            return []
        if DEV_TOOLS not in self.state.get('enabled', []):
            self.log(f'Dev Tools: not used - turn on the "{DEV_TOOLS}" mod and Build & Play to use it.')
            return []
        if start:  # a new test game: the floors to open come with it
            return self._dev_start_args(start)
        try:
            dungeon, floor = (int(x) for x in reach.split(':'))
            ok = 0 <= dungeon < len(DUNGEONS) and 1 <= floor <= DUNGEONS[dungeon][1]
        except ValueError:
            ok = False
        if not ok:
            self.log(f'Dev Tools: "{reach}" is not a dungeon and floor - set it again on the Settings tab.')
            return []
        self.log(f'Dev Tools: {DUNGEONS[dungeon][0]} floors open down to floor {floor}.')
        return ['--reach', reach]

    def _dev_start_args(self, start):
        """dev_start "PLACE:FLOOR" (PLACES index): a new test game at that place's chapter, started there."""
        try:
            place, floor = (int(x) for x in start.split(':'))
            ok = 0 <= place < len(PLACES)
        except ValueError:
            ok = False
        if ok:
            name, jump, chapter, dungeon = PLACES[place]
            ok = dungeon is None or 1 <= floor <= DUNGEONS[dungeon][1]
        if not ok:
            self.log(f'Dev Tools: "{start}" is not a place to start - set it again on the Settings tab.')
            return []
        args = ['--jump', jump, '--story', str(chapter)]
        where = name
        if dungeon is not None and floor > 1:
            args += ['--reach', f'{dungeon}:{floor}']
            where += f', floors open down to {floor}'
        self.log(f'Dev Tools: new test game at chapter {chapter}, starting in {where} '
                 '(title screen skipped; your saves are not touched unless you save).')
        return args

    def _keep_saves(self, save):
        """A copy of the saves before they are first played with another selection of mods (the last ten are kept)."""
        now = [f'{m.id} {m.version}'.strip() for m in code_order(self.enabled_mods())]
        saves = os.path.join(save, 'saves')
        if self.state.get('played_with') == now:
            return
        if self.state.get('played_with') is not None and os.path.isdir(saves):
            root = os.path.join(self.run_dir, 'save_backups')
            to = os.path.join(root, time.strftime('%Y%m%d-%H%M%S'))
            shutil.copytree(saves, os.path.join(to, 'saves'), dirs_exist_ok=True)
            with open(os.path.join(to, 'mods.txt'), 'w', encoding='utf-8') as f:
                f.write('Saves as they were last played with these mods:\n' + '\n'.join(self.state['played_with']) + '\n')
            for old in sorted(os.listdir(root))[:-10]:
                shutil.rmtree(os.path.join(root, old))
            self.log(f'  Other mods than last time: your saves were copied to {to} first.')
        self.state['played_with'] = now
        self.save()

    def _keep_settings(self, path):
        """The game forgets settings it does not know when it writes config.json, so those of a mod that is off would be
        gone when it is turned on again. They are kept in mod_settings.json beside it and put back before each start
        (the game passes over the ones it does not know)."""
        keep = os.path.join(os.path.dirname(path), 'mod_settings.json')
        now, kept = self._load(path, {}), self._load(keep, {})
        if not isinstance(now, dict) or not now or not isinstance(kept, dict):
            return                           # no settings yet, or a file the game will deal with itself
        both = {s: {**kept[s], **now[s]} if isinstance(kept.get(s), dict) and isinstance(now.get(s), dict) else now.get(s, kept.get(s))
                for s in {**kept, **now}}
        for p, doc, old in ((keep, both, kept), (path, both, now)):
            if doc != old:
                with open(p + '.tmp', 'w', encoding='utf-8') as f:
                    json.dump(doc, f, indent=4, ensure_ascii=False)
                os.replace(p + '.tmp', p)

    def launch(self, data_dir, edit_dir=None):
        """edit_dir: where the room editor (F5 in a room) saves; default the "Room Edits" mod folder."""
        if not os.path.isfile(self.exe):
            raise PatchError('the game has not been built yet - press Build & Play')
        wrong = self.wrong_build()
        if wrong:
            raise PatchError(f'the built game does not match the mods that are on ({wrong}) - press Build & Play')
        save = os.path.join(self.run_dir, 'save')
        self._keep_saves(save)
        self._keep_settings(os.path.join(save, 'config.json'))
        args = [self.exe, '--data', data_dir, '--save', save] + self.settings.get('launch_args', '').split()
        if not {'--reach', '--jump', '--story'} & set(args):
            args += self.dev_args()
        if '--edit-dir' not in args:
            args += ['--edit-dir', edit_dir or os.path.join(self.settings['mods'], 'Room Edits')]
        self.log('Starting: ' + ' '.join(f'"{a}"' if ' ' in a else a for a in args))
        logs = os.path.join(self.run_dir, 'logs')
        os.makedirs(logs, exist_ok=True)
        latest = os.path.join(logs, 'latest.log')
        out = open(latest, 'w', encoding='utf-8', errors='replace')
        p = subprocess.Popen(args, cwd=self.run_dir, stdout=out, stderr=subprocess.STDOUT)
        self.log(f'  The game writes its log to {latest}')

        def watch():
            code = p.wait()
            out.close()
            stamp = time.strftime('%Y%m%d-%H%M%S')
            shutil.copyfile(latest, os.path.join(logs, f'game-{stamp}.log'))
            for old in sorted(f for f in os.listdir(logs) if f.startswith('game-'))[:-10]:  # keep the last 10
                os.remove(os.path.join(logs, old))
            if code != 0:
                self.log(f'The game stopped with an error (exit code {code}). Open "Game log" to see what happened.')
                try:
                    import modkit
                    with open(latest, encoding='utf-8', errors='replace') as f:
                        for n, line, who in modkit.explain_log(self, f.read())[-5:]:
                            self.log(f'  line {n}: {line.strip()[:160]}' + (f'   <- from {", ".join(who)}' if who else ''))
                except Exception:
                    pass
        threading.Thread(target=watch, daemon=True).start()
        if os.path.normcase(os.path.abspath(data_dir)) == os.path.normcase(os.path.abspath(self.modded_data)):
            threading.Thread(target=self._live, args=(p,), daemon=True).start()
            self.log('  Live: save a file of a turned-on mod while the game runs and it is used at once '
                     '(the room you are in is rebuilt; F6 in the game reloads by hand).')
        return p

    # -- live: mods' files changed while the game runs
    def _wanted(self):
        """rel.lower() -> (rel, file): the turned-on mods' data files, later mods winning, as deploy_content links them."""
        out = {}
        for m in self.enabled_mods():
            for rel, src in m.content():
                out[rel.lower()] = (rel, src)
        return out

    def _source(self, src):
        """The file to put in the game's data for a mod file: a script source (.stb.dcs) compiled into .scripts/
        (a new file each time it changes, never written in place: data_modded links to it). None when it doesn't
        compile: the game keeps its own script, and the log says why."""
        if not src.lower().endswith('.dcs'):
            return src
        import dcscript
        try:
            data = dcscript.build(src)
        except (dcscript.CompileError, dcscript.ScriptError, OSError, UnicodeError) as e:
            self.log(f'  Script {src} not used: {e}')
            return None
        folder = os.path.join(self.home, '.scripts')
        os.makedirs(folder, exist_ok=True)
        out = os.path.join(folder, hashlib.sha1(os.path.abspath(src).lower().encode()).hexdigest()[:16] + '.stb')
        try:
            with open(out, 'rb') as f:
                if f.read() == data:
                    return out
        except OSError:
            pass
        with open(out + '.new', 'wb') as f:
            f.write(data)
        os.replace(out + '.new', out)
        return out

    def live_stamp(self):
        """Changes whenever a turned-on mod's data file is saved, added or removed."""
        out = []
        for key, (_, src) in sorted(self._wanted().items()):
            try:
                st = os.stat(src)
            except OSError:
                continue
            out.append((key, src, st.st_size, st.st_mtime_ns))
        return out

    def sync_content(self, before):
        """Brings data_modded up to date with the turned-on mods without building it again, while the game runs on
        it. before: _wanted() at the last sync (or deploy). Returns (_wanted() now, how many files changed).
        Only links in data_modded are replaced; the original data is never written."""
        now = self._wanted()
        changed = 0
        for key, (rel, src) in now.items():
            dst = os.path.join(self.modded_data, *rel.split('/'))
            src = self._source(src)
            if src is None:                  # a script that doesn't compile: the game's own
                src = os.path.join(self.base_data, *rel.split('/'))
                if not os.path.isfile(src):
                    if os.path.lexists(dst):
                        os.remove(dst)
                        changed += 1
                    continue
            if not _same_file(dst, src):
                _link_over(src, dst)
                changed += 1
        for key, (rel, _) in before.items():
            if key in now:
                continue
            dst = os.path.join(self.modded_data, *rel.split('/'))
            base = os.path.join(self.base_data, *rel.split('/'))
            if os.path.isfile(base):
                _link_over(base, dst)        # the game's own file again
            elif os.path.lexists(dst):
                os.remove(dst)
            changed += 1
        return now, changed

    def _live(self, p):
        """While the game runs: when a turned-on mod's files change, update data_modded and ask the game to reload
        (it watches reload.request beside its data folder)."""
        request = os.path.join(os.path.dirname(os.path.abspath(self.modded_data)), 'reload.request')
        before, stamp = self._wanted(), self.live_stamp()
        while p.poll() is None:
            time.sleep(1)
            if self.live_stamp() == stamp:
                continue
            stamp = self.live_stamp()
            while p.poll() is None:          # wait until the files stop changing: a tool writing many files = one reload
                time.sleep(3)
                now = self.live_stamp()
                if now == stamp:
                    break
                stamp = now
            if p.poll() is not None:
                break
            try:
                before, n = self.sync_content(before)
                with open(request, 'w') as f:
                    f.write(time.strftime('%H:%M:%S'))
                self.log(f'Live: mod files changed{f" ({n} relinked)" if n else ""} - the game reloads them.')
            except OSError as e:
                self.log(f'Live: could not update the running game: {e}')

    # -- PCSX2 pnach patches
    def pnach_files(self):
        d = self.settings['pcsx2_patches']
        crc = self.settings['pcsx2_crc'].upper()
        if not os.path.isdir(d):
            return []
        return [os.path.join(d, f) for f in sorted(os.listdir(d))
                if f.lower().endswith('.pnach') and crc in f.upper()]

    def pnach_sections(self):
        """-> [(name, description, file)]"""
        out = []
        for pf in self.pnach_files():
            cur = None
            with open(pf, encoding='utf-8', errors='replace') as f:
                for line in f:
                    s = line.strip()
                    m = re.match(r'^\[(.+)\]$', s)
                    if m:
                        cur = [m.group(1), '', os.path.basename(pf)]
                        out.append(cur)
                    elif cur is not None and s.lower().startswith('description=') and not cur[1]:
                        cur[1] = s.split('=', 1)[1].strip()
        return [tuple(x) for x in out]

    def _ini_lines(self):
        p = self.settings['pcsx2_gamesettings']
        if not os.path.isfile(p):
            return []
        with open(p, encoding='utf-8', errors='replace') as f:
            return f.read().splitlines()

    def pnach_enabled(self):
        en, sec = [], None
        for line in self._ini_lines():
            s = line.strip()
            if s.startswith('['):
                sec = s
            elif sec == '[Patches]' and re.match(r'(?i)^Enable\s*=', s):
                en.append(s.split('=', 1)[1].strip())
        return en

    def set_pnach_enabled(self, names):
        lines = self._ini_lines()
        out, sec, wrote = [], None, False
        block = [f'Enable = {n}' for n in names]
        for line in lines:
            s = line.strip()
            if s.startswith('['):
                if sec == '[Patches]' and not wrote:
                    while out and not out[-1].strip():
                        out.pop()
                    out += block + ['']
                    wrote = True
                sec = s
                out.append(line)
                continue
            if sec == '[Patches]' and re.match(r'(?i)^Enable\s*=', s):
                continue
            out.append(line)
        if not wrote:
            if sec != '[Patches]':
                if out and out[-1].strip():
                    out.append('')
                out.append('[Patches]')
            out += block
        p = self.settings['pcsx2_gamesettings']
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8', newline='\r\n') as f:
            f.write('\n'.join(out) + '\n')
