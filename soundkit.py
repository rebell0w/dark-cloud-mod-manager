"""Sound mods: sound effects and music played in place of the game's.

Sound effects: the game's sound banks, exported by `dcdata publish-sound` (export() does it), are folders
`sound/banks/<bank>-<hash>.sound/samples/N.wav`. A mod's `data/sound/banks/<same folder>/samples/N.wav` replaces
sample N of that bank (any length, any rate; stereo is mixed to mono; it loops if the game's did).

Music: a mod's `data/soundtrack/<track>.ogg` (or .flac, .wav) plays instead of the game's track of that name
(`e01a_a` for `e01a_a.sq`), whatever the player's Soundtrack option says. `data/soundtrack/<track>.json` may give
{"gain": 1.0, "loop": true, "loop_start": 12.5, "loop_end": 150.0} (seconds), as soundtrack.json does.
"""
import json
import os
import re
import shutil
import subprocess
import wave

MUSIC_EXT = ('.ogg', '.flac', '.wav')  # the order the game looks for them in
SETTINGS = {'gain': (int, float), 'loop': bool, 'loop_start': (int, float), 'loop_end': (int, float)}
SAMPLE = re.compile(r'^sound/banks/([^/]+)-([0-9a-f]{16})\.sound/samples/(\d+)\.wav$')
TRACK = re.compile(r'^(?:.+/)?sequences/([^/]+)\.json$')


def library(home):
    """Where export() puts the game's sounds: ModManager\\.sounds."""
    return os.path.join(home, '.sounds')


def export(data, dcdata, out):
    """The game's sounds as files to listen to and start from, in out: every bank's samples as WAV and every
    music track's name (as sequences/<track>.json). The game's data is not changed: its sound packs are linked
    into out, published there, and the links removed."""
    packs = []
    for d, _, files in os.walk(data):
        for f in files:
            rel = os.path.relpath(os.path.join(d, f), data).replace(os.sep, '/')
            if f.lower().endswith('.snd') or rel.startswith('sound/tbl/'):
                packs.append(rel)
    for rel in packs:
        dst = os.path.join(out, *rel.split('/'))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.exists(dst):
            os.remove(dst)
        try:
            os.link(os.path.join(data, *rel.split('/')), dst)
        except OSError:
            shutil.copy2(os.path.join(data, *rel.split('/')), dst)
    try:
        r = subprocess.run([dcdata, 'publish-sound', out], capture_output=True, text=True)
        if r.returncode:
            raise OSError(f'dcdata publish-sound failed: {(r.stdout + r.stderr).strip()[-300:]}')
    finally:
        for rel in packs:
            os.remove(os.path.join(out, *rel.split('/')))
    return out


def music_names(data):
    """The game's music tracks (sound/tbl/sqtbl.txt), without .sq."""
    try:
        with open(os.path.join(data, 'sound', 'tbl', 'sqtbl.txt'), encoding='latin-1') as f:
            return {line.split()[0][:-3].lower() for line in f if line.split() and line.split()[0].lower().endswith('.sq')}
    except OSError:
        return set()


def _wav_problem(path):
    """Why the game can't use this WAV, or None."""
    try:
        with wave.open(path) as w:
            if w.getnframes() == 0:
                return 'it has no sound in it'
    except wave.Error as e:
        if 'unknown format: 3' in str(e) or 'unknown format: 65534' in str(e):
            return None  # float / extensible: Python can't read it, the game can
        return f'not a WAV file the game reads ({e})'
    except (OSError, EOFError) as e:
        return f'cannot be read ({e})'
    return None


def install(lib, mod_dir, picked, made):
    """Put the recording `made` into the mod in place of the game sound `picked` (a path inside the exported
    library: a sample .wav, or a music track's sequences/<track>.json). Returns the path under data/."""
    rel = os.path.relpath(picked, lib).replace(os.sep, '/')
    sample, track = SAMPLE.match(rel), TRACK.match(rel)
    ext = os.path.splitext(made)[1].lower()
    if sample:
        if ext != '.wav':
            raise ValueError('a sound effect must be a .wav file')
        problem = _wav_problem(made)
        if problem:
            raise ValueError(problem)
        out = rel
    elif track:
        if ext not in MUSIC_EXT:
            raise ValueError('music must be .ogg, .flac or .wav')
        name = track.group(1).lower()
        for e in MUSIC_EXT:  # one recording per track
            old = os.path.join(mod_dir, 'data', 'soundtrack', name + e)
            if os.path.isfile(old):
                os.remove(old)
        out = f'soundtrack/{name}{ext}'
    else:
        raise ValueError("pick one of the game's sounds in the exported folder: a .wav under sound\\banks, "
                         "or a music track's .json under a sequences folder")
    dst = os.path.join(mod_dir, 'data', *out.split('/'))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(made, dst)
    return out


def in_mod(mod_dir):
    """The mod's sound files under data/ (relative paths)."""
    out = []
    for top in ('sound/banks', 'soundtrack'):
        root = os.path.join(mod_dir, 'data', *top.split('/'))
        for d, _, files in os.walk(root):
            out += [os.path.relpath(os.path.join(d, f), os.path.join(mod_dir, 'data')).replace(os.sep, '/')
                    for f in files]
    return sorted(out)


def check(data, mod_dir, lib=None):
    """[(level, message)] about the mod's sound files ('error' / 'warn' / 'info'); messages start with the path
    under data/. lib: the exported library, to check banks and sample numbers against (skipped without it)."""
    out = []
    banks = {}
    if lib and os.path.isdir(os.path.join(lib, 'sound', 'banks')):
        for name in os.listdir(os.path.join(lib, 'sound', 'banks')):
            banks[name.rsplit('-', 1)[-1].removesuffix('.sound')] = os.path.join(lib, 'sound', 'banks', name)
    tracks = music_names(data)
    try:  # names the mod's own code plays (mod.json "music_tracks"), e.g. Beyond the Walls' btw_boss
        with open(os.path.join(mod_dir, 'mod.json'), encoding='utf-8') as f:
            own = {str(n).lower() for n in json.load(f).get('music_tracks', [])}
        tracks |= own if tracks else set()  # no game list: nothing is checked anyway
    except (OSError, ValueError, AttributeError):
        pass
    samples, music = 0, set()
    for rel in in_mod(mod_dir):
        path = os.path.join(mod_dir, 'data', *rel.split('/'))
        if rel.startswith('sound/banks/'):
            m = SAMPLE.match(rel)
            if not m:
                out.append(('error', f'{rel}: not a place the game looks: sound effects go in '
                                     'sound/banks/<bank>-<hash>.sound/samples/<number>.wav, as exported'))
                continue
            problem = _wav_problem(path)
            if problem:
                out.append(('error', f'{rel}: {problem}'))
                continue
            bank = banks.get(m.group(2))
            if banks and bank is None:
                out.append(('error', f'{rel}: the game has no sound bank {m.group(2)}'))
                continue
            if bank:
                try:
                    with open(os.path.join(bank, 'bank.json'), encoding='utf-8') as f:
                        vags = json.load(f)['vags']
                except (OSError, ValueError, KeyError):
                    vags = None
                n = int(m.group(3))
                if vags is not None and (n >= len(vags) or vags[n] is None):
                    out.append(('error', f'{rel}: bank {os.path.basename(bank)} has no sample {n} '
                                         f'(it has 0-{len(vags) - 1})'))
                    continue
            samples += 1
            continue
        name, ext = os.path.splitext(rel[len('soundtrack/'):])
        name = name.lower()
        if '/' in name:
            out.append(('warn', f'{rel}: not used: music goes straight in soundtrack/'))
        elif ext.lower() == '.json':
            try:
                with open(path, encoding='utf-8') as f:
                    doc = json.load(f)
                if not isinstance(doc, dict):
                    raise ValueError('it must be a JSON object')
            except ValueError as e:
                out.append(('error', f'{rel}: not valid JSON ({e})'))
                continue
            for k, v in doc.items():
                if k not in SETTINGS:
                    out.append(('warn', f'{rel}: "{k}" is not a setting the game reads ({", ".join(SETTINGS)})'))
                elif not isinstance(v, SETTINGS[k]) or (SETTINGS[k] != bool and isinstance(v, bool)):
                    out.append(('error', f'{rel}: "{k}" should be {"true or false" if SETTINGS[k] == bool else "a number"}'))
            if not any(os.path.isfile(os.path.join(mod_dir, 'data', 'soundtrack', name + e)) for e in MUSIC_EXT):
                out.append(('warn', f'{rel}: settings for {name}, but the mod has no recording of it'))
        elif ext.lower() not in MUSIC_EXT:
            out.append(('warn', f'{rel}: not used: music must be .ogg, .flac or .wav'))
        else:
            if tracks and name not in tracks:
                out.append(('error', f'{rel}: the game has no music track called {name}'))
                continue
            first = next(e for e in MUSIC_EXT if os.path.isfile(os.path.join(mod_dir, 'data', 'soundtrack', name + e)))
            if first != ext.lower():
                out.append(('warn', f'{rel}: not used: soundtrack/{name}{first} is played instead'))
                continue
            if ext.lower() == '.wav' and _wav_problem(path):
                out.append(('error', f'{rel}: {_wav_problem(path)}'))
                continue
            music.add(name)
    if samples or music:
        parts = ([f'{samples} sound effect(s)'] if samples else []) + ([f'music: {", ".join(sorted(music))}'] if music else [])
        out.append(('info', f'sound/: replaces {"; ".join(parts)}'))
    return out


def _self_check():
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        lib, mod, data = (os.path.join(t, n) for n in ('lib', 'mod', 'data'))
        bank = os.path.join(lib, 'sound', 'banks', 'e01a_c-0123456789abcdef.sound')
        os.makedirs(os.path.join(bank, 'samples'))
        with open(os.path.join(bank, 'bank.json'), 'w') as f:
            json.dump({'vags': [{'wav': 'x'}, None]}, f)
        seq = os.path.join(lib, 'sound', 'set', 'snd0.sound', 'sequences', 'e01a_a.json')
        os.makedirs(os.path.dirname(seq))
        open(seq, 'w').write('{}')
        os.makedirs(os.path.join(data, 'sound', 'tbl'))
        open(os.path.join(data, 'sound', 'tbl', 'sqtbl.txt'), 'w').write('filename vol\ne01a_a.sq\t94\n')
        rec = os.path.join(t, 'rec.wav')
        with wave.open(rec, 'wb') as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050), w.writeframes(b'\0\0' * 10)
        assert install(lib, mod, os.path.join(bank, 'samples', '0.wav'), rec) == \
            'sound/banks/e01a_c-0123456789abcdef.sound/samples/0.wav'
        assert install(lib, mod, seq, rec) == 'soundtrack/e01a_a.wav'
        shutil.copy(rec, os.path.join(mod, 'data', 'sound', 'banks', 'e01a_c-0123456789abcdef.sound', 'samples', '1.wav'))
        open(os.path.join(mod, 'data', 'soundtrack', 'e01a_a.json'), 'w').write('{"gain": "loud"}')
        try:
            install(lib, mod, os.path.join(bank, 'bank.json'), rec)
            raise AssertionError('bank.json is not a sound')
        except ValueError:
            pass
        shutil.copy(rec, os.path.join(mod, 'data', 'soundtrack', 'my_song.wav'))
        assert ('error', 'soundtrack/my_song.wav: the game has no music track called my_song') in check(data, mod, lib)
        with open(os.path.join(mod, 'mod.json'), 'w') as f:
            json.dump({'music_tracks': ['My_Song']}, f)
        report = check(data, mod, lib)
        assert not any(m.startswith('soundtrack/my_song') for _, m in report), report
        os.remove(os.path.join(mod, 'data', 'soundtrack', 'my_song.wav'))
        report = check(data, mod, lib)
        levels = {msg.split(':')[0]: lv for lv, msg in report}
        assert levels['sound/banks/e01a_c-0123456789abcdef.sound/samples/1.wav'] == 'error', report  # vag 1 unused
        assert levels['soundtrack/e01a_a.json'] == 'error', report
        assert ('info', 'sound/: replaces 1 sound effect(s); music: e01a_a') in report, report
    print('soundkit self-check ok')


if __name__ == '__main__':
    _self_check()
