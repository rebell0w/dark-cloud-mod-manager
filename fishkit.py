"""Dark Cloud Fishing Editor - the Fishing Overhaul mod's data\\fishing.json, without writing JSON.

    pyw fishkit.py                 the editor (also: Creation Kit, "Fishing...")
    py  fishkit.py --check FILE    checks a fishing.json; exit 1 on errors
    py  fishkit.py --sim FISH [ROD] [DRAG] [FILE]   the fight with a fish, 200 times careful and greedy, per rod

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
MAX_FISH, MAX_RODS, MAX_LURES, MAX_PRIZES, MAX_SLOTS = 64, 12, 16, 32, 6
MAX_QUESTS, ROD_LEVELS = 32, 5
STATS = ['boost', 'endurance', 'tenacity', 'stamina', 'battle']
CONTEST_GOALS = ['biggest', 'length', 'points', 'rare']
MAX_MUTATIONS, MAX_ODD, MAX_CLASSES, MAX_CONTESTS, MAX_TANK = 7, 32, 4, 8, 10
OVERHAUL = 'Fishing Overhaul'
TOWNS = ['Norune', 'Matataki', 'Queens', 'Muska Lacka', 'Moon Factory']
MAPS = {**dict(enumerate(TOWNS)), 23: 'Yellow Drops'}  # the maps a spot can be placed on (the game's own numbers)
# The towns' villagers by name (the game's list); a request's giver named here is asked about in that town.
VILLAGERS = {
    'Claude': (0, 1), 'Komacho': (0, 2), 'Macho': (0, 3), 'Hag': (0, 4), 'Pike': (0, 5), 'Paige': (0, 6), 'Carl': (0, 7),
    'Alnet': (0, 8), 'Gina': (0, 9), 'Laura': (0, 10), 'Gaffer': (0, 11), 'Renee': (0, 12), 'Mayor': (0, 13),
    'Bunbuku': (1, 1), 'Kululu': (1, 2), 'Cacao': (1, 3), 'Couscous': (1, 4), 'Gob': (1, 5), 'Mr. Mustache': (1, 6),
    'Pao': (1, 7), 'Kye': (1, 8), 'Momo': (1, 9), 'Ro': (1, 10), 'Annie': (1, 11),
    'Jack': (2, 0), 'Ruty': (2, 1), 'Lana': (2, 2), 'Suzy': (2, 3), 'Joker': (2, 4), 'Basker': (2, 5), 'King': (2, 6),
    'Stu': (2, 7), 'Jake': (2, 8), 'Yaya': (2, 9), 'Wilder': (2, 10), 'Sam': (2, 11), 'Phil': (2, 12),
    'Chief Bonka': (3, 0), 'Jibubu': (3, 1), 'Zabo': (3, 2), 'Mikara': (3, 3), 'Nagita': (3, 4), 'Devia': (3, 5),
    'Enga': (3, 6), 'Brooke': (3, 7), 'Gron': (3, 8), 'Toto': (3, 9), 'Gosuke': (3, 10),
    'Amuleo': (4, 0), 'Gotch': (4, 1), 'Tomahon': (4, 2), 'Boon': (4, 3),
}


# ---------------------------------------------------------------- the data (no GUI)

def defaults_path(mods_root):
    return os.path.join(mods_root, OVERHAUL, 'defaults', 'fishing.json')


def load_json(path):
    with open(path, encoding='utf-8-sig') as f:
        return json.load(f)


def merge(base, top):
    """`top` over `base` as the game reads a fishing.json over its defaults: fish and spots by number, field by
    field; rods, lures, prizes, ranks, mutations, odd catches, races, contests and quests as whole lists (rods, ranks
    and races only when not empty); foods by bait, field by field."""
    out = copy.deepcopy(base)
    out.setdefault('fish', {})
    out.setdefault('spots', {})
    if 'fights' in top:
        out['fights'] = bool(top['fights'])
    for key in ('fish', 'spots'):
        for k, v in (top.get(key) or {}).items():
            if isinstance(v, dict):
                out[key].setdefault(str(int(k)), {}).update(copy.deepcopy(v))
    for key in ('rods', 'lures', 'prizes', 'ranks', 'mutations', 'odd_catches', 'races', 'contests', 'quests', 'gear', 'boats', 'stages'):
        if isinstance(top.get(key), list) and (top[key] or key not in ('rods', 'ranks', 'races')):
            out[key] = copy.deepcopy(top[key])
    for bait, v in (top.get('foods') or {}).items():
        if isinstance(v, dict):
            out.setdefault('foods', {}).setdefault(bait, {}).update(copy.deepcopy(v))
    for key in ('tank', 'rod_levels'):
        if key in top:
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


# ---------------------------------------------------------------- the fight (fishing_overhaul.cpp, FightStep)

DRAGS = [0.6, 0.8, 1.0, 1.2, 1.4]
ESCAPE, SNAP_FRAMES = 1.6, 18


def strength_of(f, size):
    usual, largest = (f.get('size') or [10, 20])[:2]
    big = min(1.0, max(0.0, (size - usual) / max(0.1, largest - usual)))
    return min(1.5, max(0.04, float(f.get('fight', 0.3)) * (0.75 + 0.5 * big)))


def fight(strength, rod, drag, greedy, seed):
    """One fight to its end, as the self-check's angler plays it: careful reels below 72% tension and steers against
    runs; greedy always reels. Python's floats are doubles where the game's are floats, so a run can end differently
    from the game's (the console's "fish sim" is the game's own); the rates agree to a few percent."""
    rng = seed & 0xFFFFFFFF or 1

    def rand():
        nonlocal rng
        rng ^= (rng << 13) & 0xFFFFFFFF
        rng ^= rng >> 17
        rng ^= (rng << 5) & 0xFFFFFFFF
        return (rng >> 8) * (1.0 / 16777216.0)
    line_strength, reel_speed, control = float(rod.get('line', 1)), float(rod.get('reel', 1)), float(rod.get('control', 0))
    line, tension, stamina, running, run_dir, run_power, timer, over = 1.0, 0.25, 1.0, False, 0, 0.0, 30, 0
    for t in range(60 * 180):
        timer -= 1
        if timer <= 0:
            running = not running
            if running:
                run_dir = int(rand() * 3.0) - 1
                run_power = (0.6 + 0.4 * rand()) * strength
                timer = int(40.0 + rand() * 70.0 * (0.4 + strength))
            else:
                run_dir = 0
                timer = max(25, int((110.0 - 60.0 * min(strength, 1.2)) * (0.6 + 0.8 * rand())))
        reel = greedy or tension < 0.72
        steer = 0.0 if greedy else -float(run_dir)
        tired = 0.3 + 0.7 * stamina
        pull = run_power * tired * (1.0 - 0.4 * control) if running else 0.1 * strength * tired
        countered = running and run_dir != 0 and steer * run_dir < -0.4
        if countered:
            pull *= 0.45
        elif running and run_dir != 0 and steer * run_dir > 0.4:
            pull *= 1.25
        if reel:
            tension += 0.026 * pull * drag / line_strength - 0.0025
            line -= 0.003 * reel_speed * (0.5 + 0.5 * drag) / (0.7 + strength) * max(0.0, 1.0 - 1.1 * pull)
        else:
            tension += (0.75 * pull * drag / line_strength - tension) * 0.04
            line += 0.004 * pull / drag
        tension = min(1.0, max(0.0, tension))
        if running:
            stamina -= (0.0022 if reel else 0.0009) * (1.7 if countered else 1.0) * drag / (0.4 + strength)
        elif not reel:
            stamina += 0.0005
        stamina = min(1.0, max(0.0, stamina))
        if tension >= 0.999:
            over += 1
            if over >= int(SNAP_FRAMES * line_strength):
                return 'snapped', t + 1
        else:
            over = max(0, over - 2)
        if line <= 0.0:
            return 'landed', t + 1
        if line >= ESCAPE:
            return 'escaped', t + 1
    return 'fighting', 60 * 180


def simulate(f, size, rod, drag=1.0, greedy=False, runs=200, seed=0):
    """(landed %, snapped %, mean seconds) of `runs` fights, seeded as the game's "fish sim"."""
    landed = snapped = frames = 0
    for run in range(runs):
        end, t = fight(strength_of(f, size), rod, drag, greedy, (0x9E3779B9 * (run + 1) + seed) & 0xFFFFFFFF)
        landed += end == 'landed'
        snapped += end == 'snapped'
        frames += t
    return 100.0 * landed / runs, 100.0 * snapped / runs, frames / max(1, runs) / 60.0


def sim_text(data, fid, rods=None, drag=1.0, runs=200):
    f = data['fish'][str(fid)]
    usual, largest = (f.get('size') or [10, 20])[:2]
    lines = [f'{f.get("name")} (fight {f.get("fight", 0.3)}, magic {f.get("magic", 0)}), drag {drag}, {runs} fights each:',
             f'{"rod":22}{"usual: careful":>16}{"greedy":>14}{"largest: careful":>19}{"greedy":>14}']
    for i, rod in enumerate(data.get('rods', [])):
        if rods is not None and i not in rods:
            continue
        cells = []
        for size in (usual, largest):
            c = simulate(f, size, rod, drag, False, runs, int(fid))
            g = simulate(f, size, rod, drag, True, runs, int(fid))
            cells.append(f'{c[0]:6.0f}% {c[2]:4.0f}s' + f'{g[0]:7.0f}% {g[1]:3.0f}%x')
        slips = ' slips' if float(f.get('magic', 0)) > float(rod.get('magic', 0)) + 0.01 else ''
        lines.append(f'{i:2} {rod.get("name", "?")[:19]:19}{cells[0]:>30}{cells[1]:>33}{slips}')
    lines.append('careful: landed % and seconds; greedy: landed % and snapped % (x). "slips": its magic is more than the rod\'s.')
    return '\n'.join(lines)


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
        tint = f.get('tint', [0, 0, 0])
        if not (isinstance(tint, list) and len(tint) == 3 and all(0 <= x <= 255 for x in tint)):
            errors.append(f'{where}: tint must be three numbers 0-255')
        if not 0 <= float(f.get('magic', 0)) <= 1:
            errors.append(f'{where}: magic must be 0 to 1')
        if not 0.1 <= float(f.get('heft', 12)) <= 1000:
            errors.append(f'{where}: heft must be 0.1 to 1000 (kg at 100cm)')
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
        place = spot.get('place')
        if isinstance(place, dict):
            nums = lambda key, n: isinstance(place.get(key), list) and len(place[key]) == n and \
                all(isinstance(v, (int, float)) for v in place[key])
            if not 0 <= place.get('town', -1) <= 99:
                errors.append(f'{where}: place town must be a map number ({", ".join(f"{n} {name}" for n, name in MAPS.items())})')
            if place.get('river'):  # fished from any bank of the town's rivers: no angler or fish area of its own
                joins = place.get('joins', [])
                if not (isinstance(joins, list) and all(isinstance(j, int) and str(j) in data['spots'] for j in joins)):
                    errors.append(f'{where}: place joins must be a list of spot numbers (the pond spots its water runs into)')
            elif 'shore' in place:  # fished from any bank of the town's own water, at this height
                if isinstance(place['shore'], bool) or not isinstance(place['shore'], (int, float)):
                    errors.append(f'{where}: place shore must be a number, the height of the water')
                if not nums('fish_area', 4) or not (place['fish_area'][0] < place['fish_area'][2] and place['fish_area'][1] < place['fish_area'][3]):
                    errors.append(f'{where}: a shore place needs fish_area, the whole water: [min x, min z, max x, max z]')
            else:
                if not nums('angler', 4):
                    errors.append(f'{where}: place angler must be [x, y, z, facing] (the console\'s "fish spot" writes it)')
                if not nums('fish_area', 4):
                    errors.append(f'{where}: place fish_area must be [min x, min z, max x, max z]')
                elif not (place['fish_area'][0] < place['fish_area'][2] and place['fish_area'][1] < place['fish_area'][3]):
                    warnings.append(f'{where}: place fish_area is [min x, min z, max x, max z]; its mins are not below its maxes')
                if 'water' in place and not nums('water', 2):
                    errors.append(f'{where}: place water must be [near, far], below where the angler stands (e.g. [-13, -45])')
                if not 5 <= float(place.get('radius', 30)) <= 200:
                    errors.append(f'{where}: place radius must be 5 to 200')
            if not spot.get('fish'):
                errors.append(f'{where}: a placed spot needs its own fish')
        elif place is not None:
            errors.append(f'{where}: "place" must be an object (or left out)')
        elif int(k) > 4:
            warnings.append(f'{where}: no place, so no town has it (only a dungeon can, for the mod\'s own 8-10)')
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
    grown = set()
    for i, r in enumerate(rods):
        where = f'rod {i} ({r.get("name")})'
        if not 0.5 <= float(r.get('line', 1)) <= 3 or not 0.5 <= float(r.get('reel', 1)) <= 3:
            errors.append(f'{where}: line and reel must be 0.5 to 3')
        for key in ('sensitivity', 'control', 'magic'):
            if not 0 <= float(r.get(key, 0)) <= 1:
                errors.append(f'{where}: {key} must be 0 to 1')
        if int(r.get('price', 0)) < -1:
            errors.append(f'{where}: price must be 0 or more, or -1 (not sold: it only grows from another rod)')
        for e in r.get('evolves', []):
            if not 0 <= e.get('rod', -1) < len(rods) or e.get('rod') == i:
                errors.append(f'{where}: grows into rod {e.get("rod")}, which is not another rod')
            if not 0 <= e.get('level', ROD_LEVELS) <= ROD_LEVELS:
                errors.append(f'{where}: grows at a level 0 to {ROD_LEVELS}')
            if e.get('fish', -1) != -1 and str(e.get('fish')) not in fish:
                errors.append(f'{where}: grows after fish {e.get("fish")}, which is not in the fish list')
            grown.add(e.get('rod'))
        if len(r.get('evolves', [])) > 4:
            errors.append(f'{where}: at most 4 rods to grow into (the rest are skipped)')
    given_rods = {p.get('rod', -1) for p in data.get('prizes', [])}
    for i, r in enumerate(rods):
        if i > 0 and int(r.get('price', 0)) < 0 and i not in grown and i not in given_rods:
            warnings.append(f'rod {i} ({r.get("name")}): not sold, and no rod grows into it and no prize gives it')
    best_magic = max([float(r.get('magic', 0)) for r in rods] or [0])
    for k, f in fish.items():
        if float(f.get('magic', 0)) > best_magic + 0.01:
            warnings.append(f'fish {k} ({f.get("name")}): its magic is more than any rod has, so it always slips the hook')
    levels = data.get('rod_levels', [10, 30, 60, 100, 160])
    if not (isinstance(levels, list) and len(levels) == ROD_LEVELS and all(isinstance(x, int) and x > 0 for x in levels)
            and levels == sorted(set(levels))):
        errors.append(f'rod_levels must be {ROD_LEVELS} whole numbers, each more than the last (experience for +1 .. +{ROD_LEVELS})')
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
        if p.get('gear', -1) >= len(data.get('gear', [])):
            errors.append(f'{where}: there is no gear {p.get("gear")}')
        if not (p.get('item', 0) > 0 or p.get('lure', -1) >= 0 or p.get('rod', -1) >= 0 or p.get('points', 0) > 0 or p.get('gear', -1) >= 0):
            warnings.append(f'{where}: gives nothing')
        given_lures.add(p.get('lure', -1))
    for i, lure in enumerate(lures):
        if i not in given_lures:
            warnings.append(f'lure {i} ({lure.get("name")}): no prize gives it, so no one can have it')
    kinds = [int(r.get('kinds', 0)) for r in data.get('ranks', [])]
    if kinds != sorted(kinds):
        errors.append('ranks must go from the fewest kinds of fish to the most')
    spots = data.get('spots', {})
    muts = data.get('mutations', [])
    if len(muts) > MAX_MUTATIONS:
        errors.append(f'at most {MAX_MUTATIONS} colourings (mutations)')
    for i, m in enumerate(muts):
        tint = m.get('tint', [0, 0, 0])
        if not (isinstance(tint, list) and len(tint) == 3 and all(0 <= x <= 255 for x in tint)):
            errors.append(f'colouring {i} ({m.get("name")}): tint must be three numbers 0-255')
    if sum(m.get('chance', 0) for m in muts) > 0.5:
        warnings.append('the colourings together come on more than half the fish: rare no more')
    odd = data.get('odd_catches', [])
    if len(odd) > MAX_ODD:
        errors.append(f'at most {MAX_ODD} odd catches')
    for i, o in enumerate(odd):
        if o.get('spot', -1) != -1 and str(o.get('spot')) not in spots:
            errors.append(f'odd catch {i} ({o.get("name")}): there is no spot {o.get("spot")} (-1: anywhere)')
        if not (o.get('item', 0) > 0 or o.get('points', 0) > 0 or o.get('rumour')):
            warnings.append(f'odd catch {i} ({o.get("name")}): gives nothing')
    for bait in (data.get('foods') or {}):
        if bait not in BAITS:
            errors.append(f'foods: "{bait}" is not a bait ({", ".join(BAITS)})')
    races = data.get('races', [])
    if len(races) > MAX_CLASSES:
        errors.append(f'at most {MAX_CLASSES} race classes')
    for i, r in enumerate(races):
        if not 1 <= r.get('level', 25) <= 100:
            errors.append(f'race {i} ({r.get("name")}): level must be 1 to 100')
        if len(r.get('rivals', [])) < 5:
            warnings.append(f'race {i} ({r.get("name")}): fewer than 5 rivals; the rest race as "?"')
    contests = data.get('contests', [])
    if len(contests) > MAX_CONTESTS:
        errors.append(f'at most {MAX_CONTESTS} contests')
    for i, c in enumerate(contests):
        where = f'contest {i} ({c.get("name")})'
        if c.get('spot', 0) != -1 and str(c.get('spot', 0)) not in spots:
            errors.append(f'{where}: there is no spot {c.get("spot")} (-1: any)')
        if c.get('goal', 'biggest') not in CONTEST_GOALS:
            errors.append(f'{where}: goal must be one of {", ".join(CONTEST_GOALS)}')
        time = c.get('time', {})
        if any(t not in TIMES for t in time) or (time and not any(v > 0 for v in time.values())):
            errors.append(f'{where}: time must name some of {", ".join(TIMES)}')
        if not c.get('rivals'):
            warnings.append(f'{where}: no rivals, so any catch wins')
    if not 1 <= data.get('tank', MAX_TANK) <= MAX_TANK:
        errors.append(f'tank must be 1 to {MAX_TANK}')
    quests = data.get('quests', [])
    if len(quests) > MAX_QUESTS:
        errors.append(f'at most {MAX_QUESTS} villager requests')
    for i, q in enumerate(quests):
        where = f'request {i} ({q.get("giver")})'
        if q.get('fish', 0) != -1 and str(q.get('fish', 0)) not in fish:
            errors.append(f'{where}: fish {q.get("fish")} is not in the fish list (-1: any fish)')
        elif q.get('fish', 0) != -1 and str(q.get('fish', 0)) not in swimming:
            warnings.append(f'{where}: fish {q.get("fish")} swims at no spot, so no one can do it')
        if not -1 <= q.get('colour', -1) < len(muts):
            errors.append(f'{where}: there is no colouring {q.get("colour")} (-1: any)')
        if not -1 <= q.get('time', -1) <= 3:
            errors.append(f'{where}: time must be -1 (any) or 0-3 ({", ".join(TIMES)})')
        if q.get('spot', -1) != -1 and str(q.get('spot')) not in spots:
            errors.append(f'{where}: there is no spot {q.get("spot")} (-1: any)')
        after = q.get('after', -1)
        if after != -1 and not (0 <= after < len(quests) and after != i):
            errors.append(f'{where}: "after" must be another request\'s number (-1: none)')
        if not (q.get('item', 0) > 0 or q.get('points', 0) > 0):
            warnings.append(f'{where}: gives nothing')
        town, villager = q.get('town', -1), q.get('villager', -1)
        if town >= 0 and villager >= 0:
            if town > 4 or villager > 63:
                errors.append(f'{where}: town must be 0-4 and villager 0-63 (or -1: by the giver\'s name)')
        elif q.get('giver') not in VILLAGERS:
            warnings.append(f'{where}: "{q.get("giver")}" is no villager the mod knows, so only the Requests page tells of it '
                            '(give town and villager to have them ask)')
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
            self.build_sim()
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

        # ---- the fight test
        def build_sim(self):
            tab = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(tab, text='Fight Test')
            top = ttk.Frame(tab)
            top.pack(fill='x')
            ttk.Label(top, text='Fish:').pack(side='left')
            self.sim_fish = tk.StringVar()
            self.simbox = ttk.Combobox(top, textvariable=self.sim_fish, state='readonly', width=28)
            self.simbox.pack(side='left', padx=4)
            ttk.Label(top, text='Drag:').pack(side='left', padx=(12, 2))
            self.sim_drag = tk.StringVar(value='1.0')
            ttk.Combobox(top, textvariable=self.sim_drag, state='readonly', width=5, values=[str(d) for d in DRAGS]).pack(side='left')
            ttk.Button(top, text='Fight 100 times with each rod', command=self.run_sim).pack(side='left', padx=12)
            ttk.Label(tab, text='The fight as the game plays it, with each rod at +0: a careful angler (reels while the line '
                                'is below 72% strain, steers against runs) and a greedy one (always reels). Unsaved changes count.',
                      foreground='#555').pack(anchor='w', pady=4)
            self.sim_out = tk.Text(tab, height=20, font=('Consolas', 9))
            self.sim_out.pack(fill='both', expand=True)

        def run_sim(self):
            if not self.sim_fish.get():
                return
            fid = self.sim_fish.get().split()[0]
            self.sim_out.delete('1.0', 'end')
            self.sim_out.insert('end', 'Fighting...')
            self.root.update_idletasks()
            text = sim_text(self.data, fid, drag=float(self.sim_drag.get()), runs=100)
            self.sim_out.delete('1.0', 'end')
            self.sim_out.insert('end', text)

        def refresh_all(self):
            self.simbox['values'] = [f'{k} {fish_name(self.data, k)}' for k in sorted(self.data['fish'], key=int)]
            if self.simbox['values'] and not self.sim_fish.get():
                self.sim_fish.set(self.simbox['values'][0])
            self.fill_fish()
            self.fill_spot_list()
            for name in self.lists:
                self.fill_list(name)

        # ---- fish
        def build_fish(self):
            tab = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(tab, text='Fish')
            cols = ('id', 'name', 'looks', 'size', 'points', 'fight', 'magic', 'legend')
            self.fishtree = ttk.Treeview(tab, columns=cols, show='headings', selectmode='browse', height=20)
            for c, w in zip(cols, (40, 150, 130, 80, 90, 50, 50, 60)):
                self.fishtree.heading(c, text=c.title())
                self.fishtree.column(c, width=w, anchor='w')
            self.fishtree.pack(side='left', fill='both', expand=True)
            self.fishtree.bind('<<TreeviewSelect>>', lambda e: self.show_fish())
            form = ttk.Frame(tab, padding=(10, 0))
            form.pack(side='left', fill='y')
            self.fv = {}
            rows = [('name', 'Name'), ('looks_like', 'Looks like'), ('usual', 'Usual size'), ('largest', 'Largest size'),
                    ('pmin', 'Points, least'), ('pmax', 'Points, most'), ('fight', 'Fight (0 a minnow, 1 a legend, max 1.5)'),
                    ('tint', 'Tint: red, green, blue (0-255)'), ('magic', 'Magic (0-1: rods with less lose it)'),
                    ('heft', 'Heft (kg at 100cm)')]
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
                    f.get('fight', ''), f.get('magic', 0) or '', 'yes' if f.get('legend') else ''))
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
                             ('fight', f.get('fight', 0.3)), ('tint', ', '.join(f'{x:g}' for x in f.get('tint', [0, 0, 0]))),
                             ('magic', f.get('magic', 0)), ('heft', f.get('heft', 12))):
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
                f['tint'] = [float(x) for x in self.fv['tint'].get().replace(' ', '').split(',') if x] or [0, 0, 0]
                f['magic'] = float(self.fv['magic'].get() or 0)
                f['heft'] = float(self.fv['heft'].get() or 12)
                f['legend'] = self.legend.get()
                f['bait'] = {b: float(v.get()) for b, v in self.baitv.items() if float(v.get() or 0) > 0}
            except (ValueError, IndexError) as e:
                messagebox.showerror('Fishing Editor', f'Not a number: {e}', parent=self.root)
                return
            self.fill_fish(select=sel[0])
            self.status.set(f'Changed {f["name"]} (not saved yet).')

        def new_fish(self):
            free = [i for i in range(55, MAX_FISH) if str(i) not in self.data['fish']]  # 0-54: the mod's own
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
            ttk.Button(top, text='New Spot', command=self.new_spot).pack(side='left', padx=2)
            where = ttk.Frame(tab)
            where.pack(fill='x', pady=(6, 0))
            self.pv = {k: tk.StringVar() for k in ('town', 'angler', 'fish_area', 'water', 'radius')}
            ttk.Label(where, text='Place (spots 5-15, fished with Circle where the angler stands):').pack(side='left')
            ttk.Combobox(where, textvariable=self.pv['town'], state='readonly', width=13,
                         values=['- none -'] + [f'{i} {n}' for i, n in MAPS.items()]).pack(side='left', padx=4)
            for key, label, width in (('angler', 'Angler x, y, z, facing', 22), ('fish_area', 'Fish swim: min x, min z, max x, max z', 24),
                                      ('water', 'Water near, far', 8), ('radius', 'Radius', 4)):
                ttk.Label(where, text=label).pack(side='left', padx=(8, 2))
                ttk.Entry(where, textvariable=self.pv[key], width=width).pack(side='left')
            ttk.Label(tab, text='In the game: stand where Toan should fish, face the water, open the console (`) and type '
                                '"fish spot": it prints the place to copy here. "fish reload" then reads the saved file again.',
                      foreground='#555').pack(anchor='w')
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
            place = spot.get('place') if isinstance(spot.get('place'), dict) else {}
            town = place.get('town', -1)
            self.pv['town'].set(f'{town} {MAPS.get(town, "map")}' if town >= 0 else '- none -')
            nums = lambda v: ', '.join(f'{x:g}' for x in v) if isinstance(v, list) else ''
            self.pv['angler'].set(nums(place.get('angler')))
            self.pv['fish_area'].set(nums(place.get('fish_area')))
            self.pv['water'].set(nums(place.get('water', [-13, -45])) if place else '')
            self.pv['radius'].set(f'{place.get("radius", 30):g}' if place else '')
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
                town = self.pv['town'].get()
                if not town or town.startswith('-'):
                    spot.pop('place', None)
                else:
                    floats = lambda key, n, fallback=None: self.floats(self.pv[key].get(), n, key, fallback)
                    old = spot.get('place') if isinstance(spot.get('place'), dict) else {}
                    if old.get('river'):  # a river spot keeps its rivers and joins; only its town is edited here
                        spot['place'] = {'town': int(town.split()[0]), 'river': True, 'joins': old.get('joins', [])}
                    elif 'shore' in old:
                        spot['place'] = {'town': int(town.split()[0]), 'shore': old['shore'], 'fish_area': floats('fish_area', 4)}
                    else:
                        spot['place'] = {'town': int(town.split()[0]), 'angler': floats('angler', 4),
                                         'fish_area': floats('fish_area', 4), 'water': floats('water', 2, [-13, -45]),
                                         'radius': float(self.pv['radius'].get() or 30)}
            except ValueError as e:
                messagebox.showerror('Fishing Editor', f'Not a number: {e}', parent=self.root)
                return
            self.fill_spot_list()

        @staticmethod
        def floats(text, n, what, fallback=None):
            parts = [p for p in text.replace(',', ' ').split() if p]
            if not parts and fallback is not None:
                return fallback
            if len(parts) != n:
                raise ValueError(f'{what} needs {n} numbers')
            return [float(p) for p in parts]

        def new_spot(self):
            free = [n for n in range(5, 16) if str(n) not in self.data['spots']]
            if not free:
                messagebox.showinfo('Fishing Editor', 'Spots 5 to 15 are all made already.', parent=self.root)
                return
            k = str(free[0])
            self.data['spots'][k] = {'name': f'New spot {k}', 'count': 4, 'rain_bonus': 0, 'fish': [],
                                     'place': {'town': 0, 'angler': [0, 0, 0, 0], 'fish_area': [0, 0, 0, 0],
                                               'water': [-13, -45], 'radius': 30}}
            self.spot.set(f'{k} New spot {k}')
            self.fill_spot_list()
            self.status.set(f'Made spot {k}. Give it a place from the game ("fish spot" in the console) and fish, then Apply.')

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
            'rods': ('Rods', [('name', 'Name', 'str'), ('price', 'Price (fishing points; -1 not sold)', 'int'),
                              ('line', 'Line strength (1 = the first rod)', 'float'), ('reel', 'Reel speed', 'float'),
                              ('sensitivity', 'Sensitivity (0-1)', 'float'), ('control', 'Control (0-1)', 'float'),
                              ('magic', 'Magic (0-1)', 'float'),
                              ('evolves', 'Grows into, as rod@level or rod@level:fish, ...', 'str')]),
            'lures': ('Lures', [('name', 'Name', 'str'), ('legend', 'Legends times', 'float'),
                                ('size', 'Bigger fish (0-1)', 'float'), ('points', 'Points times', 'float'),
                                ('fish', 'Fish times, as id:times, ...', 'str')]),
            'prizes': ('Prizes', [('goal', 'Goal', GOALS), ('count', 'How many', 'int'), ('fish', 'Fish (goal "fish")', 'int'),
                                  ('item', 'Game item number (0 none)', 'int'), ('lure', 'Lure number (-1 none)', 'int'),
                                  ('rod', 'Rod number (-1 none)', 'int'), ('points', 'Fishing points', 'int'),
                                  ('gear', 'Tackle box gear number (-1 none)', 'int')]),
            'ranks': ('Ranks', [('name', 'Name', 'str'), ('kinds', 'Kinds of fish caught', 'int'), ('legends', 'Legends caught', 'int'),
                                ('contests', 'Contests won', 'int'), ('points', 'Fishing points given', 'int')]),
            'mutations': ('Rare colourings', [('name', 'Name', 'str'), ('chance', 'Chance per fish (0.01 = 1%)', 'float'),
                                              ('tint', 'Tint: red, green, blue (0-255)', 'str'), ('points', 'Points times', 'float')]),
            'odd_catches': ('Odd catches (not fish)', [('name', 'Name', 'str'), ('chance', 'Chance per bite (0.01 = 1%)', 'float'),
                                                       ('spot', 'Spot (-1 anywhere)', 'int'), ('item', 'Game item number (0 none)', 'int'),
                                                       ('points', 'Fishing points', 'int'), ('rumour', 'Tells a legend\'s rumour', 'bool')]),
            'foods': ('Aquarium foods (each bait)', [('bait', 'Bait', 'str')] + [(k, k.title() + ' +/-', 'int') for k in STATS]
                      + [('growth', 'Growth', 'int'), ('swap_sex', 'Turns its sex', 'bool')]),
            'races': ('Fish race classes', [('name', 'Name', 'str'), ('level', 'Rivals\' level (1-100)', 'int'),
                                            ('points', 'Points to the winner', 'int'), ('item', 'Item to the first winner (0 none)', 'int'),
                                            ('rivals', 'Rivals, as name, name, ...', 'str')]),
            'contests': ('Fishing contests', [('name', 'Name', 'str'), ('spot', 'Spot (-1 any)', 'int'),
                                              ('time', 'Times, as day, evening, night, morning', 'str'), ('goal', 'Goal', CONTEST_GOALS),
                                              ('catches', 'Fish to land', 'int'), ('rivals', 'Rivals, as name:skill (0-1), ...', 'str'),
                                              ('item', 'Item to the first winner (0 none)', 'int'), ('points', 'Points to each winner', 'int'),
                                              ('needs', 'Other contests won before it opens', 'int')]),
            'quests': ('Villager requests', [('giver', 'Who asks', 'str'), ('text', 'What they say', 'str'),
                                             ('fish', 'Fish (-1 any)', 'int'), ('min_cm', 'At least this long (cm, 0 any)', 'int'),
                                             ('colour', 'Colouring number (-1 any)', 'int'),
                                             ('time', 'Time: -1 any, 0 day, 1 evening, 2 night, 3 morning', 'int'),
                                             ('spot', 'Spot (-1 any)', 'int'), ('item', 'Game item number (0 none)', 'int'),
                                             ('points', 'Fishing points', 'int'), ('after', 'Offered after request number (-1 at once)', 'int'),
                                             ('town', 'Asked in town 0-4 (-1: by the giver\'s name)', 'int'),
                                             ('villager', 'Villager number there (-1: by the name)', 'int')]),
        }

        def build_lists(self):
            self.lists = {}
            tackle = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(tackle, text='Tackle')
            prizes = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(prizes, text='Prizes and Ranks')
            tank = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(tank, text='Aquarium and Races')
            odd = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(odd, text='Colourings, Odd Catches, Contests')
            quests = ttk.Frame(self.tabs, padding=6)
            self.tabs.add(quests, text='Requests')
            for name, parent in (('rods', tackle), ('lures', tackle), ('prizes', prizes), ('ranks', prizes), ('foods', tank),
                                 ('races', tank), ('mutations', odd), ('odd_catches', odd), ('contests', odd), ('quests', quests)):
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
                if name != 'foods':  # one row per bait, always
                    ttk.Button(bar, text='Add...', command=lambda n=name: self.edit_row(n, new=True)).pack(fill='x', pady=1)
                ttk.Button(bar, text='Edit...', command=lambda n=name: self.edit_row(n)).pack(fill='x', pady=1)
                if name != 'foods':
                    ttk.Button(bar, text='Remove', command=lambda n=name: self.remove_row(n)).pack(fill='x', pady=1)
                    ttk.Button(bar, text='Up', command=lambda n=name: self.move_row(n, -1)).pack(fill='x', pady=1)
                    ttk.Button(bar, text='Down', command=lambda n=name: self.move_row(n, 1)).pack(fill='x', pady=1)
                self.lists[name] = tree
            row = ttk.Frame(tank)
            row.pack(fill='x', pady=4)
            ttk.Label(row, text=f'Aquarium places (1-{MAX_TANK}):').pack(side='left')
            self.tank = tk.StringVar()
            box = ttk.Spinbox(row, from_=1, to=MAX_TANK, textvariable=self.tank, width=5,
                              command=lambda: self.data.__setitem__('tank', int(self.tank.get())))
            box.pack(side='left', padx=4)
            box.bind('<FocusOut>', lambda e: self.tank.get().isdigit() and self.data.__setitem__('tank', int(self.tank.get())))
            row = ttk.Frame(tackle)
            row.pack(fill='x', pady=4)
            ttk.Label(row, text=f'Rod experience for +1 .. +{ROD_LEVELS} (a catch gives 1 + fight x 10):').pack(side='left')
            self.levels = tk.StringVar()
            entry = ttk.Entry(row, textvariable=self.levels, width=24)
            entry.pack(side='left', padx=4)
            entry.bind('<FocusOut>', lambda e: self.set_levels())

        def set_levels(self):
            try:
                self.data['rod_levels'] = [int(x) for x in self.levels.get().replace(' ', '').split(',') if x]
            except ValueError:
                messagebox.showerror('Fishing Editor', 'Rod experience: whole numbers, as 10, 30, 60, 100, 160', parent=self.root)

        @staticmethod
        def cell(key, v):
            if key == 'fish' and isinstance(v, dict):
                return ', '.join(f'{k}:{x:g}' for k, x in v.items())
            if key == 'tint' and isinstance(v, list):
                return ', '.join(f'{x:g}' for x in v)
            if key == 'time' and isinstance(v, dict):
                return ', '.join(t for t in TIMES if v.get(t, 0) > 0)
            if key == 'evolves' and isinstance(v, list):
                return ', '.join(f'{e.get("rod")}@{e.get("level", ROD_LEVELS)}' + (f':{e["fish"]}' if e.get('fish', -1) >= 0 else '')
                                 for e in v)
            if key == 'rivals' and isinstance(v, list):
                return ', '.join(f'{r.get("name")}:{r.get("skill", 0.5):g}' if isinstance(r, dict) else str(r) for r in v)
            return '' if v is None else str(v)

        def rows_of(self, name):
            """The list a table shows; foods (an object keyed by bait) as a row per bait."""
            if name == 'foods':
                foods = self.data.setdefault('foods', {})
                return [dict(foods.get(b, {}), bait=b) for b in BAITS]
            return self.data.setdefault(name, [])

        def fill_list(self, name):
            tree, fields = self.lists[name], self.LISTS[name][1]
            tree.delete(*tree.get_children())
            for i, row in enumerate(self.rows_of(name)):
                tree.insert('', 'end', iid=str(i), values=[i] + [self.cell(f[0], row.get(f[0])) for f in fields])
            if name == 'foods':
                self.tank.set(str(self.data.get('tank', MAX_TANK)))
            if name == 'rods':
                self.levels.set(', '.join(str(x) for x in self.data.get('rod_levels', [10, 30, 60, 100, 160])))

        def edit_row(self, name, new=False):
            rows, fields = self.rows_of(name), self.LISTS[name][1]
            sel = self.lists[name].selection()
            if not new and not sel:
                return
            row = {} if new else rows[int(sel[0])]
            blank = ({'goal': 'kinds', 'count': 1, 'fish': -1, 'item': 0, 'lure': -1, 'rod': -1, 'points': 0, 'gear': -1} if name == 'prizes'
                     else {'chance': 0.005, 'tint': [0, 0, 0], 'points': 2} if name == 'mutations'
                     else {'chance': 0.01, 'spot': -1, 'item': 0, 'points': 0, 'rumour': False} if name == 'odd_catches'
                     else {'level': 25, 'points': 100, 'item': 0, 'rivals': []} if name == 'races'
                     else {'spot': 0, 'time': {t: 1 for t in TIMES}, 'goal': 'biggest', 'catches': 5, 'rivals': [], 'item': 0,
                           'points': 200, 'needs': 0} if name == 'contests'
                     else {'growth': 1, 'swap_sex': False, **{k: 0 for k in STATS}} if name == 'foods'
                     else {'giver': '', 'text': '', 'fish': 0, 'min_cm': 0, 'colour': -1, 'time': -1, 'spot': -1, 'item': 0,
                           'points': 100, 'after': -1, 'town': -1, 'villager': -1} if name == 'quests'
                     else {'line': 1, 'reel': 1, 'sensitivity': 0.2, 'control': 0, 'magic': 0, 'evolves': [], 'legend': 1,
                           'size': 0, 'points': 1, 'price': 0, 'kinds': 0})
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
            try:
                if name == 'mutations':
                    out['tint'] = [float(x) for x in str(out.get('tint', '')).replace(' ', '').split(',') if x]
                if name == 'races':
                    out['rivals'] = [r.strip() for r in str(out.get('rivals', '')).split(',') if r.strip()]
                if name == 'rods':
                    evolves = []
                    for part in str(out.get('evolves', '')).replace(' ', '').split(','):
                        if '@' in part:
                            rod, _, rest = part.partition('@')
                            level, _, fish = rest.partition(':')
                            evolves.append({'rod': int(rod), 'level': int(level), 'fish': int(fish) if fish else -1})
                    out['evolves'] = evolves
                if name == 'contests':
                    out['time'] = {t.strip(): 1 for t in str(out.get('time', '')).split(',') if t.strip()}
                    rivals = []
                    for part in str(out.get('rivals', '')).split(','):
                        if part.strip():
                            who, _, skill = part.partition(':')
                            rivals.append({'name': who.strip(), 'skill': float(skill) if skill.strip() else 0.5})
                    out['rivals'] = rivals
            except ValueError as e:
                messagebox.showerror('Fishing Editor', f'Not a number: {e}', parent=self.root)
                return
            if name == 'foods':
                bait = rows[int(sel[0])]['bait']
                out.pop('bait', None)
                self.data.setdefault('foods', {})[bait] = out
                self.fill_list(name)
                return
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
    if len(argv) >= 2 and argv[0] == '--sim':
        mods_root = os.path.join(os.path.dirname(HERE), 'mods')
        rest = argv[1:]
        path = rest.pop() if rest and rest[-1].lower().endswith('.json') else None
        data = load_json(defaults_path(mods_root))
        if path:
            data = merge(data, load_json(path))
        want = rest[0].lower()
        fid = want if want in data['fish'] else next((k for k, f in data['fish'].items()
                                                       if f.get('name', '').lower().startswith(want)), None)
        if fid is None:
            print('no such fish:', rest[0])
            return 1
        rods = None
        if len(rest) > 1:
            rods = [i for i, r in enumerate(data.get('rods', [])) if rest[1] == str(i) or r.get('name', '').lower().startswith(rest[1].lower())]
        print(sim_text(data, fid, rods, float(rest[2]) if len(rest) > 2 else 1.0))
        return 0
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
