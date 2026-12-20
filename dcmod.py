"""Dark Cloud mod tools from the command line (the same as the Mod Manager's buttons), for scripts and CI.

  py dcmod.py list                       mods in load order, on/off, problems with the order
  py dcmod.py check [MOD ...]            check mods (all when none named); exit code 1 if any has errors
  py dcmod.py check --committed [REV]    check what is committed (git, default HEAD) and try its code mods together
  py dcmod.py selftest                   the Mod Manager's own self-checks (for its CI and git hooks)
  py dcmod.py hooks                      install git hooks: no push of mods or Mod Manager code that fails the checks
  py dcmod.py check --on                 the mods that are on, as a set: needs, versions, shared files, code together
  py dcmod.py info MOD                   what it needs, works with, shares and saves; who needs it in co-op
  py dcmod.py on MOD | off MOD           turn a mod on (with what it needs) or off (with what needs it)
  py dcmod.py profile [NAME]             the profiles, or change to one (Vanilla, Complete, ...: exactly its mods)
  py dcmod.py profile save|delete NAME   keep the mods that are on now as NAME, or take NAME away
  py dcmod.py pack MOD [OUT.zip]         check, then pack a mod to share (default: <mods>/MOD.zip)
  py dcmod.py sounds [DIR]               export the game's sounds as WAV files to start from (ModManager/.sounds)
  py dcmod.py edits                      source files you edited by hand since the last build
  py dcmod.py capture MOD [FILE ...]     turn those edits into a patch in MOD (all of them when none named)
  py dcmod.py test [--base DIR]          do the code mods go on together? every one, each alone, all but each
                                         (in memory, nothing changes; DIR: an original Chronicle source, for CI)
  py dcmod.py release [mods|manager] [--upload] [--out DIR]
                                         zips for players from what is committed (mods: checked and tested
                                         together first); --upload makes them the latest GitHub release
  py dcmod.py build                      apply the code mods and build the game
  py dcmod.py play [-- GAME ARGS]        install the content mods and start the game (log: port/run/logs)
  py dcmod.py log [FILE]                 the lines of the game's last log that look like problems, and their mods
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dcmm_core as core  # noqa: E402
import modkit  # noqa: E402
import soundkit  # noqa: E402


def find(mgr, name):
    for m in mgr.mods():
        if name in (m.id, m.name):
            return m
    sys.exit(f'no mod called "{name}" (see: py dcmod.py list)')


def warn_hand_edits(mgr):
    """Hand edits in files a code mod changes: the next build moves them onto the original, under the mods."""
    for rel in mgr.hand_edited():
        print(f'warning: {rel} is changed by a code mod and was edited by hand since the last build. The next build '
              'keeps the edit and puts the mods on top again; if the edit touches lines a mod changed, the build '
              f'stops and changes nothing. To make it part of a mod: py dcmod.py capture MOD {rel}', file=sys.stderr)


def run_cmd(args, cwd):
    return subprocess.call(args, cwd=cwd)


def main(argv):
    if not argv or argv[0] in ('-h', '--help', 'help'):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    mgr = core.Manager(HERE, log=print)
    if cmd == 'list':
        on = set(mgr.state['enabled'])
        for i, m in enumerate(mgr.mods(), 1):
            print(f'{i:3}. [{"x" if m.id in on else " "}] {m.name}' + (f'  v{m.version}' if m.version else '') + f'  ({m.kind})')
        print('profile: ' + (modkit.current_profile(mgr) or 'custom'))
        for level, name, msg in modkit.order_problems(mgr):
            print(f'{level}: {name} {msg}')
        return 0
    if cmd == 'check' and rest == ['--on']:
        report = modkit.check_selection(mgr)
        for level, name, msg in report:
            print(f'{level}: {name}: {msg}')
        bad = any(level == modkit.ERROR for level, _, _ in report)
        print('these mods do not go together as they are' if bad else 'the mods that are on go together')
        return 1 if bad else 0
    if cmd == 'info' and rest:
        print('\n'.join(modkit.describe(mgr, find(mgr, rest[0]))))
        return 0
    if cmd == 'profile':
        if not rest:
            now = modkit.current_profile(mgr)
            for name, (what, _) in {**modkit.BUILT_IN, **{n: ('yours', 0) for n in modkit.own_profiles(mgr)}}.items():
                print(f'{"*" if name == now else " "} {name} ({len(modkit.profile_mods(mgr, name)[0])} mods): {what}')
            return 0
        if rest[0] in ('save', 'delete') and len(rest) > 1:
            modkit.save_profile(mgr, rest[1], delete=rest[0] == 'delete')
            return 0
        if rest[0] not in modkit.BUILT_IN and rest[0] not in modkit.own_profiles(mgr):
            sys.exit(f'no profile called "{rest[0]}" (see: py dcmod.py profile)')
        missing = modkit.use_profile(mgr, rest[0])
        if missing:
            print(f'not installed here: {", ".join(missing)}')
        return main(['list'])
    if cmd == 'check' and rest[:1] == ['--committed']:
        bad = modkit.check_committed(mgr, rest[1] if len(rest) > 1 else 'HEAD')
        print('the committed mods are fine' if not bad else f'{bad} problem(s) in the committed mods')
        return 1 if bad else 0
    if cmd == 'selftest':
        import importlib
        for name in ('dcscript', 'modelkit', 'soundkit', 'texlib', 'modkit'):
            importlib.import_module(name)._self_check()
        return 0
    if cmd == 'hooks':
        for repo, check in ((mgr.settings['mods'], 'check --committed "$sha"'), (HERE, 'selftest')):
            hook = os.path.join(repo, '.git', 'hooks', 'pre-push')
            if not os.path.isdir(os.path.dirname(hook)):
                print(f'not a git repository: {repo}')
                continue
            with open(hook, 'w', newline='\n') as f:  # git runs hooks with its own sh, also on Windows
                f.write('#!/bin/sh\n# dcmod hooks: the checks run before a push; skip once with git push --no-verify\n'
                        f'py=$(command -v py || command -v python3 || command -v python)\n'
                        'while read local_ref sha remote_ref remote_sha; do\n'
                        '  [ "$sha" = 0000000000000000000000000000000000000000 ] && continue\n'
                        f'  "$py" "{HERE.replace(os.sep, "/")}/dcmod.py" {check} || exit 1\n'
                        'done\n')
            os.chmod(hook, 0o755)
            print(f'installed {hook}')
        return 0
    if cmd == 'check':
        mods = [find(mgr, n) for n in rest] or mgr.mods()
        bad = 0
        for m in mods:
            report = modkit.check_mod(mgr, m)
            print(f'== {m.name}')
            for level, msg in report:
                print(f'  {level}: {msg}')
            bad += any(level == modkit.ERROR for level, _ in report)
        for level, name, msg in modkit.order_problems(mgr):
            print(f'{level}: {name} {msg}')
            bad += level == modkit.ERROR
        warn_hand_edits(mgr)
        return 1 if bad else 0
    if cmd == 'sort':                        # (kept for scripts: the list is always in an order the mods allow)
        mgr.save()
        return main(['list'])
    if cmd in ('on', 'off') and rest:
        others = mgr.set_enabled(find(mgr, rest[0]).id, cmd == 'on')
        if others:
            print(f'with it turned {cmd}: {", ".join(others)}')
        return main(['list'])
    if cmd == 'pack' and rest:
        m = find(mgr, rest[0])
        out = rest[1] if len(rest) > 1 else os.path.join(mgr.settings['mods'], m.id + '.zip')
        print(f'{modkit.pack_mod(mgr, m, out)} file(s) -> {out}')
        return 0
    if cmd == 'sounds':
        out = rest[0] if rest else soundkit.library(mgr.home)
        soundkit.export(mgr.base_data, os.path.join(os.path.dirname(mgr.exe), 'dcdata.exe'), out)
        print(f"the game's sounds, to listen to and start from: {out}")
        return 0
    if cmd == 'edits':
        warn_hand_edits(mgr)
        for rel in modkit.changed_sources(mgr):
            print(rel)
        return 0
    if cmd == 'capture' and rest:
        path, used = modkit.capture_edits(mgr, find(mgr, rest[0]), rest[1:] or None)
        print(f'wrote {path}' + (f'\nit builds on {", ".join(used)}: added to "requires"' if used else ''))
        return 0
    if cmd == 'test':
        base = rest[rest.index('--base') + 1] if '--base' in rest else None
        bad = modkit.test_mods(mgr, base)
        print('every set of code mods goes on' if not bad else f'{bad} set(s) of code mods do not go on')
        return 1 if bad else 0
    if cmd == 'release':
        what = rest[0] if rest[:1] in (['mods'], ['manager']) else 'mods'
        out = rest[rest.index('--out') + 1] if '--out' in rest else os.path.join(HERE, '.release', what)
        if what == 'mods':
            repo, zips = mgr.settings['mods'], modkit.release_mods(mgr, out)
        else:
            repo, zips = HERE, modkit.release_manager(mgr, out)
        if '--upload' in rest:
            modkit.upload_release(repo, zips, modkit.release_notes(repo))
        return 0
    if cmd == 'build':
        with mgr.source_lock('dcmod build'):
            if mgr.apply_code() or mgr.needs_build():
                mgr.build(run_cmd)
            else:
                print('the game is built with exactly these mods already')
        return 0
    if cmd == 'play':
        for level, name, msg in modkit.order_problems(mgr):
            print(f'{level}: {name} {msg}')
        extra = rest[1:] if rest[:1] == ['--'] else rest
        saved = mgr.settings.get('launch_args', '')
        mgr.settings['launch_args'] = (saved + ' ' + ' '.join(extra)).strip()
        mgr.launch(mgr.deploy_content()).wait()
        return 0
    if cmd == 'log':
        path = rest[0] if rest else os.path.join(mgr.run_dir, 'logs', 'latest.log')
        with open(path, encoding='utf-8', errors='replace') as f:
            found = modkit.explain_log(mgr, f.read())
        for n, line, who in found:
            print(f'{n:6}: {line.strip()}' + (f'   <- {", ".join(who)}' if who else ''))
        print(f'{len(found)} line(s) that look like problems in {path}')
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except core.PatchError as e:
        sys.exit(f'error: {e}')
