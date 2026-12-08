"""Dark Cloud mod tools from the command line (the same as the Mod Manager's buttons), for scripts and CI.

  py dcmod.py list                       mods in load order, on/off, problems with the order
  py dcmod.py check [MOD ...]            check mods (all when none named); exit code 1 if any has errors
  py dcmod.py sort                       put the load order right for every requires / load_after
  py dcmod.py on MOD | off MOD           turn a mod on or off
  py dcmod.py pack MOD [OUT.zip]         check, then pack a mod to share (default: <mods>/MOD.zip)
  py dcmod.py sounds [DIR]               export the game's sounds as WAV files to start from (ModManager/.sounds)
  py dcmod.py edits                      source files you edited by hand since the last build
  py dcmod.py capture MOD [FILE ...]     turn those edits into a patch in MOD (all of them when none named)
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
        for level, name, msg in modkit.order_problems(mgr):
            print(f'{level}: {name} {msg}')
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
    if cmd == 'sort':
        mgr.state['order'] = modkit.sorted_order(mgr)
        mgr.save()
        return main(['list'])
    if cmd in ('on', 'off') and rest:
        mgr.set_enabled(find(mgr, rest[0]).id, cmd == 'on')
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
    if cmd == 'build':
        mgr.apply_code()
        mgr.build(run_cmd)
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
