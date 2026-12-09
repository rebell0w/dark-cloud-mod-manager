"""Dark Cloud music kit: turns the game's music packs (data/sound/bgm/bgmN.snd) into files a DAW opens.

Each pack holds one instrument bank (Sony HD/BD) and the songs that use it (Sony SQ). For each pack this writes
  <stem>.sf2      the bank as a SoundFont: one preset per program (bank 0, preset = program number), with the
                  game's key splits, velocity layers, root notes, tuning, loops, pan, volume and a converted ADSR
  <song>.mid      each song as a standard MIDI file (program changes, volumes, tempo kept)
  <song>.txt      which program each MIDI channel starts on
Parsing follows Chronicle/tools/kazarov/src/cpp/audio (raw_audio.cpp, vag.cpp, synth.cpp, mixer.cpp).

  py dcmusic.py [data dir] [out dir]
"""
import math
import struct
import sys
from pathlib import Path

UNUSED = 0xFFFFFFFF
TICKS = 48000.0  # the SPU's envelope ticks per second


def u8(d, o): return d[o] if o < len(d) else 0
def s8(d, o): return struct.unpack_from('<b', d, o)[0] if o < len(d) else 0
def u16(d, o): return struct.unpack_from('<H', d, o)[0] if o + 2 <= len(d) else 0
def u32(d, o): return struct.unpack_from('<I', d, o)[0] if o + 4 <= len(d) else UNUSED


def tag(s): return struct.unpack('<I', s)[0]


def is_chunk(d, o, kind):
    a, b = u32(d, o), u32(d, o + 4)
    return a in (tag(b'SCEI'), tag(b'IECS')) and b in (tag(kind), tag(kind[::-1]))


def find_chunk(d, kind):
    for o in range(0, len(d) - 7, 4):
        if is_chunk(d, o, kind):
            return o
    return None


def chunk(d, head, field, kind):
    o = None
    if head is not None:
        p = u32(d, head + field)
        if p != UNUSED and is_chunk(d, p, kind):
            o = p
    if o is None:
        o = find_chunk(d, kind)
    if o is None:
        return b''
    c = d[o:]
    size = u32(c, 8)
    return c[:size] if 0x10 <= size <= len(c) else c


def entries(c):
    if len(c) < 0x10 or u32(c, 0x0C) == UNUSED:
        return []
    out = []
    for i in range(min(u32(c, 0x0C) + 1, (len(c) - 0x10) // 4)):
        o = u32(c, 0x10 + i * 4)
        out.append(c[o:] if o != UNUSED and o < len(c) else b'')
    return out


def parse_hd(hd):
    head = find_chunk(hd, b'Head')
    progs = []
    for p in entries(chunk(hd, head, 0x14, b'Prog')):
        if len(p) < 0x24:
            progs.append(None)
            continue
        base, count, size = u32(p, 0), u8(p, 4), max(u8(p, 5), 0x14)
        prog = dict(volume=u8(p, 6), pan=u8(p, 7), transpose=s8(p, 8), detune=s8(p, 9), splits=[])
        for i in range(count):
            a = base + i * size
            if base == UNUSED or a + 0x14 > len(p):
                break
            prog['splits'].append(dict(set=u16(p, a), lo=u8(p, a + 2), hi=u8(p, a + 4), volume=u8(p, a + 0x10),
                                       pan=u8(p, a + 0x11), transpose=s8(p, a + 0x12), detune=s8(p, a + 0x13)))
        progs.append(prog)
    sets = []
    for p in entries(chunk(hd, head, 0x18, b'Sset')):
        if len(p) < 4:
            sets.append(dict(lo=0, hi=127, samples=[]))
            continue
        n = u8(p, 3)
        sets.append(dict(lo=u8(p, 1), hi=u8(p, 2), samples=[u16(p, 4 + i * 2) for i in range(n) if 6 + i * 2 <= len(p)]))
    samples = []
    for p in entries(chunk(hd, head, 0x1C, b'Smpl')):
        if len(p) < 0x2A:
            samples.append(None)
            continue
        samples.append(dict(vag=u16(p, 0), lo=u8(p, 2), hi=u8(p, 4), base=u8(p, 0x0B), detune=s8(p, 0x0C),
                            pan=u8(p, 0x0D), volume=u8(p, 0x10), adsr1=u16(p, 0x12), adsr2=u16(p, 0x14)))
    vags = []
    for p in entries(chunk(hd, head, 0x20, b'Vagi')):
        vags.append((u32(p, 0), u16(p, 4)) if len(p) >= 8 else (UNUSED, 0))
    return progs, sets, samples, vags


FILTER = [(0, 0), (60, 0), (115, -52), (98, -55), (122, -60)]


def decode_vag(bd, offset):
    """PS ADPCM from offset to the block flagged end: (pcm, loop_start or None)."""
    pcm, h0, h1, loop = [], 0, 0, None
    for b in range(offset, len(bd) - 15, 16):
        shift, filt, flags = bd[b] & 15, min(bd[b] >> 4, 4), bd[b + 1]
        if shift > 12:
            shift = 9
        if flags & 4:
            loop = len(pcm)
        f0, f1 = FILTER[filt]
        for i in range(28):
            byte = bd[b + 2 + i // 2]
            n = (byte >> 4) if i & 1 else (byte & 15)
            s = ((n << 12) - (0x10000 if n >= 8 else 0)) >> shift
            s = max(-32768, min(32767, s + ((h0 * f0 + h1 * f1 + 32) >> 6)))
            h1, h0 = h0, s
            pcm.append(s)
        if flags & 1:
            return pcm, (loop if flags & 2 and loop is not None and loop < len(pcm) else None)
    return pcm, None


def env_seconds(shift, step, exponential, decrease, start=0x7FFF, end=0):
    """Seconds for the SPU envelope (synth.cpp Envelope::Step) to go from start to end at one rate."""
    cycles = 1 << max(0, shift - 11)
    step = abs(step << max(0, 11 - shift))
    if exponential and decrease:  # level falls by step*level/32768 each cycle: down to -100 dB
        return math.log(start / max(end, start * 1e-5)) * 32768.0 / step * cycles / TICKS
    if exponential and not decrease:  # 4 times slower above 0x6000
        return (0x6000 / step * cycles + (0x7FFF - 0x6000) / step * cycles * 4) / TICKS
    return abs(start - end) / step * cycles / TICKS


def timecents(sec):
    return -12000 if not sec or sec <= 0.001 else max(-12000, min(8000, round(1200 * math.log2(sec))))


def envelope(adsr1, adsr2):
    """SoundFont attack, decay, sustain (cB down) and release generators for an SPU ADSR."""
    ar = (adsr1 >> 8) & 0x7F  # 0x7F would never rise; no bank should use it
    attack = env_seconds(ar >> 2, 7 - (ar & 3), bool(adsr1 & 0x8000), False) if ar < 0x7F else 0
    level = min(0x7FFF, (((adsr1 & 15) + 1) << 11))
    decay = env_seconds((adsr1 >> 4) & 15, -8, True, True)  # SF2 decay runs to -100 dB; it stops at sustain
    sustain = round(-200 * math.log10(level / 0x7FFF))
    sr, falls = (adsr2 >> 6) & 0x7F, bool(adsr2 & 0x4000)
    if falls and sr < 0x7F:  # a sustain that fades (pianos, plucks): SF2 sustain is flat, so fade to silence instead
        decay = env_seconds(sr >> 2, -8 + (sr & 3), bool(adsr2 & 0x8000), True)
        sustain = 1440
    release = env_seconds(adsr2 & 0x1F, -8, bool(adsr2 & 0x20), True)
    return timecents(attack), timecents(decay), max(0, min(1440, sustain)), timecents(release)


def db_cb(*volumes):
    gain = 1.0
    for v in volumes:
        gain *= v / 128.0
    return 1440 if gain <= 0 else max(0, min(1440, round(-200 * math.log10(gain))))


# SoundFont generators
PAN, ATTACK, DECAY, SUSTAIN, RELEASE, INSTRUMENT, KEYS, VELS, ATTEN, COARSE, FINE, SAMPLE, MODES, ROOT = \
    17, 34, 36, 37, 38, 41, 43, 44, 48, 51, 52, 53, 54, 58


def ck(name, data):
    return name + struct.pack('<I', len(data)) + data + (b'\0' if len(data) & 1 else b'')


def name20(s):
    return s.encode('ascii', 'replace')[:19].ljust(20, b'\0')


def write_sf2(path, stem, hd, bd):
    progs, sets, samples, vags = parse_hd(hd)
    pcm_all, shdr, vag_index = [], [], {}

    def sample_id(v):
        if v not in vag_index:
            off, rate = vags[v] if v < len(vags) else (UNUSED, 0)
            if off == UNUSED or off >= len(bd) or rate == 0:
                vag_index[v] = None
            else:
                pcm, loop = decode_vag(bd, off)
                start = len(pcm_all)
                pcm_all.extend(pcm)
                pcm_all.extend([0] * 46)
                ls, le = (start + loop, start + len(pcm)) if loop is not None else (start, start + len(pcm))
                shdr.append(name20(f'{stem}_{v}') + struct.pack('<IIIIIBbHH', start, start + len(pcm), ls, le,
                                                                 rate, 60, 0, 0, 1))
                vag_index[v] = (len(shdr) - 1, loop is not None)
        return vag_index[v]

    inst, ibag, igen, phdr, pbag, pgen = [], [], [], [], [], []
    for number, prog in enumerate(progs):
        if not prog or not prog['splits']:
            continue
        zones = []
        for sp in prog['splits']:
            if sets:
                if sp['set'] >= len(sets):
                    continue
                st = sets[sp['set']]
                members, vlo, vhi = st['samples'], st['lo'], st['hi']
            else:
                members, vlo, vhi = [sp['set']], 0, 127
            for m in members:
                sm = samples[m] if m < len(samples) else None
                found = sm and sample_id(sm['vag'])
                lo, hi = max(vlo, sm['lo']) if sm else 0, min(vhi, sm['hi']) if sm else 0
                if not found or lo > hi:
                    continue
                a, d, s, r = envelope(sm['adsr1'], sm['adsr2'])
                pan = (prog['pan'] + sp['pan'] + sm['pan'] - 192) / 64.0 * 500
                fine = round((prog['detune'] + sp['detune'] + sm['detune']) * 100 / 128)
                g = [(KEYS, sp['lo'] | sp['hi'] << 8), (VELS, lo | hi << 8),
                     (PAN, max(-500, min(500, round(pan)))), (ATTACK, a), (DECAY, d), (SUSTAIN, s), (RELEASE, r),
                     (ATTEN, db_cb(prog['volume'], sp['volume'], sm['volume'])),
                     (COARSE, prog['transpose'] + sp['transpose']), (FINE, fine),
                     (MODES, 1 if found[1] else 0), (ROOT, sm['base']), (SAMPLE, found[0])]
                zones.append(g)
        if not zones:
            continue
        inst.append(name20(f'{stem} {number}') + struct.pack('<H', len(ibag)))
        for g in zones:
            ibag.append(struct.pack('<HH', len(igen), 0))
            igen.extend(struct.pack('<Hh' if op not in (KEYS, VELS) else '<HH', op, amount) for op, amount in g)
        phdr.append(name20(f'{stem} program {number}') + struct.pack('<HHHIII', number, 0, len(pbag), 0, 0, 0))
        pbag.append(struct.pack('<HH', len(pgen), 0))
        pgen.append(struct.pack('<HH', INSTRUMENT, len(inst) - 1))
    if not phdr:
        return 0
    inst.append(name20('EOI') + struct.pack('<H', len(ibag)))
    ibag.append(struct.pack('<HH', len(igen), 0))
    igen.append(b'\0' * 4)
    phdr.append(name20('EOP') + struct.pack('<HHHIII', 0, 0, len(pbag), 0, 0, 0))
    pbag.append(struct.pack('<HH', len(pgen), 0))
    pgen.append(b'\0' * 4)
    shdr.append(name20('EOS') + b'\0' * 26)
    info = ck(b'ifil', struct.pack('<HH', 2, 1)) + ck(b'isng', b'EMU8000\0') + ck(b'INAM', f'Dark Cloud {stem}\0'.encode())
    sdta = ck(b'smpl', struct.pack(f'<{len(pcm_all)}h', *pcm_all))
    pdta = b''.join(ck(n, b''.join(x)) for n, x in [
        (b'phdr', phdr), (b'pbag', pbag), (b'pmod', [b'\0' * 10]), (b'pgen', pgen), (b'inst', inst),
        (b'ibag', ibag), (b'imod', [b'\0' * 10]), (b'igen', igen), (b'shdr', shdr)])
    body = b'sfbk' + ck(b'LIST', b'INFO' + info) + ck(b'LIST', b'sdta' + sdta) + ck(b'LIST', b'pdta' + pdta)
    path.write_bytes(b'RIFF' + struct.pack('<I', len(body)) + body)
    return len(phdr) - 1


def varlen(v):
    out = [v & 0x7F]
    v >>= 7
    while v:
        out.append(0x80 | (v & 0x7F))
        v >>= 7
    return bytes(reversed(out))


def sq_songs(sq):
    """Each song of a Sony SQ as (division, [(delta, bytes)]), read as raw_audio.cpp's RawSqReader does."""
    midi = find_chunk(sq, b'Midi')
    if midi is None:
        return []
    end_all = midi + u32(sq, midi + 8)
    offs = [u32(sq, midi + 0x10 + i * 4) for i in range(u32(sq, midi + 0x0C) + 1)]
    starts = [midi + o for o in offs if o != UNUSED]
    songs = []
    for o in offs:
        if o == UNUSED:
            continue
        block = midi + o
        end = min([s for s in starts if s > block] + [end_all])
        data_off = max(6, u32(sq, block))
        division = u16(sq, block + 4)
        d, p, running, no_delta, events = sq[block + data_off:end], 0, 0, False, []
        while p < len(d):
            if no_delta:
                delta, no_delta = 0, False
            else:
                delta = 0
                for _ in range(4):
                    if p >= len(d):
                        break
                    b = d[p]
                    p += 1
                    delta = delta << 7 | (b & 0x7F)
                    if not b & 0x80:
                        break
            if p >= len(d):
                break
            status = d[p]
            if status & 0x80:
                p += 1
            elif running:
                status = running
            else:
                p += 1
                continue
            if status == 0xFF:
                if p + 1 >= len(d):
                    break
                meta = d[p]
                p += 1
                length = 0
                for _ in range(4):
                    b = d[p] if p < len(d) else 0
                    p += 1
                    length = length << 7 | (b & 0x7F)
                    if not b & 0x80:
                        break
                events.append((delta, bytes([0xFF, meta]) + varlen(length) + d[p:p + length]))
                p += length
                if meta == 0x2F:
                    break
                continue
            if status >= 0xF0:  # sysex and system messages: nothing a DAW needs
                p = len(d) if status in (0xF0, 0xF7) else p + {0xF2: 2, 0xF1: 1, 0xF3: 1}.get(status, 0)
                events.append((delta, b''))
                continue
            running = status
            n = 1 if status & 0xF0 in (0x80, 0xC0, 0xD0) else 2
            raw = d[p:p + n]
            p += n
            no_delta = bool(raw and raw[-1] & 0x80)
            data = bytes(b & 0x7F for b in raw)
            if status & 0xF0 == 0x80:  # Sony's note-off carries the note alone
                data += b'\x40'
            events.append((delta, bytes([status]) + data))
        songs.append((division if 0 < division < 0x8000 else 480, events))
    return songs


def write_midi(path, division, events):
    track, carry, programs = b'', 0, {}
    for delta, e in events:
        carry += delta
        if not e:
            continue
        if e[0] & 0xF0 == 0xC0:
            programs.setdefault(e[0] & 15, e[1])
        track += varlen(carry) + e
        carry = 0
    if not track.endswith(b'\xFF\x2F\x00'):
        track += varlen(carry) + b'\xFF\x2F\x00'
    path.write_bytes(b'MThd' + struct.pack('>IHHH', 6, 0, 1, division) + b'MTrk' + struct.pack('>I', len(track)) + track)
    return programs


def unpack(path):
    d, o, out = path.read_bytes(), 0, {}
    while o + 76 <= len(d) and d[o]:
        name = d[o:o + 64].split(b'\0')[0].decode('latin1')
        off, size, nxt = struct.unpack_from('<iii', d, o + 64)
        out[name] = d[o + off:o + off + size]
        if nxt < 76:
            break
        o += nxt
    return out


def main():
    data = Path(sys.argv[1] if len(sys.argv) > 1 else r'D:\Games\PCSX2\DarkCloudPC\Chronicle\port\run\data')
    out = Path(sys.argv[2] if len(sys.argv) > 2 else r'D:\Games\PCSX2\DarkCloudPC\Dark Cloud Music Kit')
    done, written = set(), set()
    for pack in sorted((data / 'sound' / 'bgm').glob('bgm*.snd'), key=lambda p: int(p.stem[3:])):
        members = unpack(pack)
        for name, hd in members.items():
            if not name.endswith('.hd') or name[:-3] + '.bd' not in members:
                continue
            stem = name[:-3]
            folder = out / stem
            folder.mkdir(parents=True, exist_ok=True)
            if stem not in done:
                presets = write_sf2(folder / f'{stem}.sf2', stem, hd, members[stem + '.bd'])
                done.add(stem)
                print(f'{pack.name}: {stem}.sf2, {presets} instruments')
            for sq_name, sq in members.items():
                if not sq_name.endswith('.sq') or not sq_name.isascii():
                    continue
                for i, (division, events) in enumerate(sq_songs(sq)):
                    song = sq_name[:-3] + (f'_{i}' if i else '')
                    if song in written:  # another pack has a different song of the same name
                        song += f'_{pack.stem}'
                    written.add(song)
                    programs = write_midi(folder / f'{song}.mid', division, events)
                    (folder / f'{song}.txt').write_text(
                        f'{song}.mid uses {stem}.sf2 (from {pack.name}). Program per MIDI channel:\n' +
                        ''.join(f'  channel {c + 1}: program {p}\n' for c, p in sorted(programs.items())))
                    print(f'  {song}.mid, {len(events)} events, channels {sorted(c + 1 for c in programs)}')


if __name__ == '__main__':
    main()
