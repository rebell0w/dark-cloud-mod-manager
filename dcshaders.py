"""Dark Cloud shader packs: runs OptiFine/Iris shader packs' screen passes in the PC port.

    py dcshaders.py build <pack.zip | pack folder> [--out DIR] [--set NAME=VALUE ...]
                                                     translate + compile, the game reloads it live; --set picks
                                                     a pack option as its options screen would (on top of the
                                                     Dark Cloud tuning in PROFILES)
    py dcshaders.py off [--out DIR]                              turn the pack off (pack.txt -> pack.txt.off)

What runs: deferred*, composite* and final, over the game's frame (colortex0) and depth (depthtex0).
Lighting: one gbuffers program runs per pixel over the game's frame (see gbuffers_program), its
gbuffers_water over the game's water after the deferred passes (as Iris orders them), and when
the pack reads shadowtex the engine draws the game's own meshes from the sun into it (the shadow
program itself is not run: its BSL/Solas-style distortion is built in). Engine side: tools/kazarov/src/cpp/gfx/shaderpack.cpp,
whose binding table and uniform block this file must match.
"""
import os
import re
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHRONICLE = os.environ.get('CHRONICLE') or os.path.join(os.path.dirname(HERE), 'Chronicle')
DEFAULT_OUT = os.path.join(CHRONICLE, 'port', 'build', 'windows-x64-release', 'shaderpack')
GLSLANG = os.path.join(CHRONICLE, '.kazarov', 'windows', 'deps', 'glslang', 'bin', 'glslang.exe')

# ---- the engine's contract (shaderpack.cpp) ------------------------------------------------------

BINDINGS = {f'colortex{i}': 1 + i for i in range(16)}
BINDINGS.update({'gcolor': 1, 'gdepth': 2, 'gnormal': 3, 'composite': 4,
                 'gaux1': 5, 'gaux2': 6, 'gaux3': 7, 'gaux4': 8,
                 'depthtex0': 17, 'gdepthtex': 17, 'depthtex1': 18, 'depthtex2': 19,
                 'shadowtex0': 20, 'shadow': 20, 'watershadow': 20, 'shadowtex1': 21,
                 'shadowcolor0': 22, 'shadowcolor': 22, 'shadowcolor1': 23, 'noisetex': 24,
                 # Dark Cloud packs only: surfaces without the game's lighting, their world normals (w 1 where known), the raw frame.
                 'dc_albedo': 27, 'dc_normal': 28, 'dc_frame': 29,
                 # The game's light on each surface (w its fog, 1 clear), the water's normals (w 1 on water) and depthtex0 with the water in it.
                 'dc_lit': 36, 'dc_water': 37, 'dc_water_depth': 38})
DUMMY_BINDING = 25
SCENE_BINDING = 35  # the scene's acceleration structure, with ray tracing on
CUSTOM_BINDINGS = range(31, 35)  # the pack's customTexture samplers, in shaders.properties order

UNIFORMS = """\
    mat4 gbufferModelView; mat4 gbufferModelViewInverse; mat4 gbufferProjection; mat4 gbufferProjectionInverse;
    mat4 gbufferPreviousModelView; mat4 gbufferPreviousProjection;
    mat4 shadowModelView; mat4 shadowModelViewInverse; mat4 shadowProjection; mat4 shadowProjectionInverse;
    vec3 cameraPosition; float near;
    vec3 previousCameraPosition; float far;
    vec3 sunPosition; float viewWidth;
    vec3 moonPosition; float viewHeight;
    vec3 shadowLightPosition; float aspectRatio;
    vec3 upPosition; float frameTime;
    vec3 skyColor; float frameTimeCounter;
    vec3 fogColor; float sunAngle;
    float rainStrength; float wetness; float centerDepthSmooth; float screenBrightness;
    float nightVision; float blindness; float eyeAltitude; float shadowAngle;
    int frameCounter; int worldTime; int worldDay; int isEyeInWater;
    int moonPhase; int hideGUI; int heldItemId; int heldBlockLightValue;
    ivec2 eyeBrightness; ivec2 eyeBrightnessSmooth;
    int dc_light_count; int dc_light_pad0; int dc_light_pad1; int dc_light_pad2;
    vec4 dc_lights[32]; vec4 dc_light_color[32];
    vec4 dc_weather; vec4 dc_sun; vec4 dc_key; vec4 dc_ambient; vec4 dc_fog_color; vec4 dc_fog;
    vec4 dc_p[96];
    vec4 dc_room; vec4 dc_windows[32];
"""
# A Dark Cloud pack's shaders/pack.cfg: engine directives taken over as they are (shaderpack.cpp lists them). Each
# "param" or "option" NAME is p_NAME in the shaders, as wide as the values given. Its looks go along: LOOKS.
DIRECTIVES = ('param', 'option', 'scale', 'when', 'sunpath', 'worldonly')
LOOKS = re.compile(r'(regions|quality|styles/[^/]+)\.txt')
# Dark Cloud packs: dc_lights are the torches nearest the eye (xyz camera-relative blocks, w strength).
KNOWN_UNIFORMS = set(re.findall(r'\b(\w+)(?:\[\d+\])?;', UNIFORMS))

# Fixed-function and Iris core-profile names a fullscreen pass may use.
VERTEX_MACROS = """\
#define gl_Vertex vec4(float((gl_VertexIndex << 1) & 2), float(gl_VertexIndex & 2), 0.0, 1.0)
#define gl_MultiTexCoord0 gl_Vertex
#define gl_MultiTexCoord1 vec4(240.0, 240.0, 0.0, 1.0)
#define gl_Color vec4(1.0)
#define gl_Normal vec3(0.0, 0.0, 1.0)
#define ftransform() (kz_ortho * gl_Vertex)
"""
BUILTIN_MATRICES = {
    'gl_ModelViewMatrix': 'mat4(1.0)', 'gl_ModelViewProjectionMatrix': 'kz_ortho', 'gl_ProjectionMatrix': 'kz_ortho',
    'gl_TextureMatrix': 'kz_texmat', 'gl_NormalMatrix': 'mat3(1.0)',
    'modelViewMatrix': 'mat4(1.0)', 'projectionMatrix': 'kz_ortho', 'textureMatrix': 'mat4(1.0)',
    'modelViewMatrixInverse': 'mat4(1.0)', 'projectionMatrixInverse': 'inverse(kz_ortho)',
    'normalMatrix': 'mat3(1.0)', 'chunkOffset': 'vec3(0.0)',
}
ATTRIBUTES = {'vaPosition': 'gl_Vertex.xyz', 'vaUV0': 'gl_Vertex.xy', 'vaColor': 'vec4(1.0)',
              'vaNormal': 'vec3(0.0, 0.0, 1.0)', 'vaUV1': 'ivec2(0)', 'vaUV2': 'ivec2(240)'}

# ---- gbuffers -------------------------------------------------------------------------------------------
# The game draws its own meshes, so a pack's gbuffers program runs once per pixel instead of once per mesh:
# the engine draws viewWidth * viewHeight points and these stand-ins hand the pack's vertex stage the surface
# under that pixel (position from depth, normal from neighbouring depths, the frame as its texture), then the
# point lands back on its pixel. One program stands for every kind of geometry, the first of these the pack has.
GBUFFERS_PROGRAMS = ('gbuffers_terrain', 'gbuffers_textured_lit', 'gbuffers_textured', 'gbuffers_basic')
# The water: the engine marks the game's water pixels (normal .w 1 at binding 28, depthtex0 at the water) and runs
# this program on those only, as the block block.properties gives water, so the pack's water code takes them.
WATER_PROGRAM = 'gbuffers_water'
WATER_BLOCK = re.compile(r'^block\.(\d+)\s*=(?:.*\s)?(?:minecraft:)?water(?:\s|$)', re.M)
ALBEDO_BINDING = 27
GBUFFERS_BINDINGS = {'gtexture': ALBEDO_BINDING, 'tex': ALBEDO_BINDING, 'texture': ALBEDO_BINDING,
                     'specular': DUMMY_BINDING, 'normals': DUMMY_BINDING, 'lightmap': DUMMY_BINDING}
GBUFFERS_MATRICES = {
    'gl_ModelViewMatrix': 'gbufferModelView', 'gl_ProjectionMatrix': 'gbufferProjection',
    'gl_ModelViewProjectionMatrix': '(gbufferProjection * gbufferModelView)',
    'gl_NormalMatrix': 'mat3(gbufferModelView)', 'gl_TextureMatrix': 'kz_texmat_g',
    'modelViewMatrix': 'gbufferModelView', 'projectionMatrix': 'gbufferProjection', 'textureMatrix': 'mat4(1.0)',
    'modelViewMatrixInverse': 'gbufferModelViewInverse', 'projectionMatrixInverse': 'gbufferProjectionInverse',
    'normalMatrix': 'mat3(gbufferModelView)', 'chunkOffset': 'vec3(0.0)',
}
GBUFFERS_UNIFORMS = {'atlasSize': 'ivec2(int(viewWidth), int(viewHeight))', 'renderStage': '0', 'entityId': '0',
                     'blockEntityId': '0', 'entityColor': 'vec4(0.0)'}
# Texture matrix 1 is Minecraft's lightmap one: coordinates 0-240 to (uv + 8) / 256.
GBUFFERS_COMMON = """\
#ifndef KZ_ENTITY
#define KZ_ENTITY 0.0
#endif
const mat4 kz_texmat_g[8] = mat4[8](mat4(1.0), mat4(vec4(1.0 / 256.0, 0.0, 0.0, 0.0), vec4(0.0, 1.0 / 256.0, 0.0, 0.0),
    vec4(0.0, 0.0, 1.0, 0.0), vec4(8.0 / 256.0, 8.0 / 256.0, 0.0, 1.0)), mat4(1.0), mat4(1.0), mat4(1.0), mat4(1.0), mat4(1.0), mat4(1.0));
"""
GBUFFERS_VERTEX = """\
layout(set = 0, binding = 17) uniform sampler2D kz_g_depth;
layout(set = 0, binding = 28) uniform sampler2D kz_g_surface_normal;
layout(set = 0, binding = 29) uniform sampler2D kz_g_frame;
ivec2 kz_g_pixel() { int w = int(viewWidth); return ivec2(gl_VertexIndex % w, gl_VertexIndex / w); }
vec3 kz_g_view(ivec2 px) {
    px = clamp(px, ivec2(0), ivec2(viewWidth, viewHeight) - 1);
    float d = texelFetch(kz_g_depth, px, 0).r;
    vec4 v = gbufferProjectionInverse * vec4((vec2(px) + 0.5) / vec2(viewWidth, viewHeight) * 2.0 - 1.0, d * 2.0 - 1.0, 1.0);
    return v.xyz / v.w;
}
// The world normal: the game mesh's own where the engine's surface pass drew one, else from the neighbours'
// depths on the nearer side in each direction, so edges do not bend it.
vec3 kz_g_normal() {
    ivec2 px = kz_g_pixel();
    vec4 surface = texelFetch(kz_g_surface_normal, px, 0);
    if (surface.w > 0.5) return normalize(surface.xyz);
    vec3 c = kz_g_view(px);
    vec3 l = kz_g_view(px - ivec2(1, 0)), r = kz_g_view(px + ivec2(1, 0));
    vec3 u = kz_g_view(px - ivec2(0, 1)), b = kz_g_view(px + ivec2(0, 1));
    vec3 dx = abs(r.z - c.z) < abs(c.z - l.z) ? r - c : c - l;
    vec3 dy = abs(b.z - c.z) < abs(c.z - u.z) ? b - c : c - u;
    vec3 n = normalize(cross(dy, dx));
    if (dot(n, c) > 0.0) n = -n;
    return mat3(gbufferModelViewInverse) * n;
}
// Sky light: the world's (0 underground). Block light underground: how lit the game drew the pixel, so its
// torches and lamps stay lights.
vec2 kz_g_light() {
    vec3 frame = texelFetch(kz_g_frame, kz_g_pixel(), 0).rgb;
    float lum = dot(frame, vec3(0.2126, 0.7152, 0.0722));
    float block = eyeBrightness.y == 0 ? clamp(lum * 1.3, 0.0, 1.0) * 240.0 : 0.0;
    return vec2(block, float(eyeBrightness.y));
}
vec3 kz_g_tangent() {
    vec3 n = kz_g_normal();
    return normalize(cross(abs(n.y) < 0.99 ? vec3(0.0, 1.0, 0.0) : vec3(1.0, 0.0, 0.0), n));
}
#define gl_Vertex (gbufferModelViewInverse * vec4(kz_g_view(kz_g_pixel()), 1.0))
#define gl_Normal kz_g_normal()
#define gl_MultiTexCoord0 vec4((vec2(kz_g_pixel()) + 0.5) / vec2(viewWidth, viewHeight), 0.0, 1.0)
#define gl_MultiTexCoord1 vec4(kz_g_light(), 0.0, 1.0)
#define gl_MultiTexCoord2 gl_MultiTexCoord1
#define gl_Color vec4(1.0)
#define ftransform() (gbufferProjection * gbufferModelView * gl_Vertex)
"""
GBUFFERS_ATTRIBUTES = {'mc_Entity': 'vec4(KZ_ENTITY, 0.0, 0.0, 0.0)', 'mc_midTexCoord': 'gl_MultiTexCoord0', 'at_tangent': 'vec4(kz_g_tangent(), 1.0)',
                       'at_midBlock': 'vec4(0.0)', 'vaPosition': 'gl_Vertex.xyz', 'vaUV0': 'gl_MultiTexCoord0.xy',
                       'vaColor': 'vec4(1.0)', 'vaNormal': 'gl_Normal', 'vaUV1': 'ivec2(0)', 'vaUV2': 'ivec2(kz_g_light())'}
# After the pack's own main(): the point goes back onto its pixel at the pixel's depth (undoing TAA jitter and
# rounding), or off screen where there is no surface.
GBUFFERS_MAIN = """
void main() {
    kz_pack_main();
    ivec2 px = kz_g_pixel();
    float d = texelFetch(kz_g_depth, px, 0).r;
#ifdef KZ_WATER
    if (texelFetch(kz_g_surface_normal, px, 0).w < 0.5) d = 1.0;
#endif
    gl_Position = d >= 0.99998 ? vec4(2.0, 2.0, 2.0, 1.0)
                               : vec4((vec2(px) + 0.5) / vec2(viewWidth, viewHeight) * 2.0 - 1.0, d, 1.0);
    gl_PointSize = 1.0;
}
"""

PREAMBLE = """\
#version 450
#define MC_VERSION 12001
#define MC_GL_VERSION 320
#define MC_GLSL_VERSION 150
#define MC_OS_WINDOWS
#define MC_RENDER_QUALITY 1.0
#define MC_SHADOW_QUALITY 1.0
#define MC_HAND_DEPTH 0.125
#define IS_IRIS
#define DARK_CLOUD
#define texture2D texture
#define texture2DLod textureLod
#define texture2DGrad textureGrad
#define texture2DProj textureProj
#define texture3D texture
#define texelFetch2D texelFetch
#define shadow2D(s, c) vec4(1.0)
#define shadow2DLod(s, c, l) vec4(1.0)
#define gl_Fog kz_fog()
layout(std140, set = 0, binding = 0) uniform KzUniforms {
""" + UNIFORMS + """};
const mat4 kz_ortho = mat4(2.0, 0.0, 0.0, 0.0, 0.0, 2.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, -1.0, -1.0, 0.0, 1.0);
struct KzFog { vec4 color; float density; float start; float end; float scale; };
KzFog kz_fog() { return KzFog(vec4(fogColor, 1.0), 0.0, near, far, 1.0 / max(far - near, 1.0)); }
const mat4 kz_texmat[8] = mat4[8](mat4(1.0), mat4(1.0), mat4(1.0), mat4(1.0), mat4(1.0), mat4(1.0), mat4(1.0), mat4(1.0));
"""

PACK_DEFINES = '\n'.join(l for l in PREAMBLE.splitlines() if l.startswith('#define MC_') or l in ('#define IS_IRIS', '#define DARK_CLOUD'))

# Overloads standing in for reads of samplers the game cannot supply (see translate()); one per coordinate/extra-argument shape.
_COORDS = ('float', 'vec2', 'vec3', 'vec4', 'ivec2', 'ivec3', 'ivec4')
NONE_STUBS = ''.join(
    f'{ret} {fn}({a} c{", " + b + " x" if b else ""}) {{ return {ret}(0); }}\n'
    for fn, ret in (('kz_none', 'vec4'), ('kz_none_i', 'ivec4'))
    for a in _COORDS for b in ('',) + _COORDS + ('int',)) + 'ivec3 kz_none_size(int lod) { return ivec3(1); }\n'

DEFAULT_VSH = """#version 120
varying vec2 texcoord;
void main() { gl_Position = ftransform(); texcoord = gl_MultiTexCoord0.xy; }
"""

# ---- reading a pack --------------------------------------------------------------------------------


# shaders.properties custom uniforms (OptiFine/Iris "variable." and "uniform." lines) become kzv_<name> globals
# at the top of every stage, so the pack's own global initializers (Solas: sqrt(timeBrightness)) already see
# them; the engine only supplies the built-in uniforms they are made from.
CUSTOM_LINE = re.compile(r'\s*(variable|uniform)\.(float|int|bool|vec2|vec3|vec4)\.(\w+)\s*=\s*(.+)')
CUSTOM_RENAMES = {'frac': 'fract', 'fmod': 'mod', 'signum': 'sign', 'torad': 'radians', 'todeg': 'degrees',
                  'atan2': 'atan'}
GLSL_FUNCS = {'sin', 'cos', 'tan', 'asin', 'acos', 'atan', 'pow', 'exp', 'exp2', 'log', 'log2', 'sqrt', 'abs',
              'sign', 'floor', 'ceil', 'round', 'fract', 'mod', 'min', 'max', 'clamp', 'mix', 'step', 'smoothstep',
              'radians', 'degrees', 'length', 'distance', 'dot', 'normalize', 'float', 'int', 'bool',
              'vec2', 'vec3', 'vec4', 'ivec2', 'ivec3', 'ivec4'}


def _split_call(e, open_at):
    """Arguments of the call whose '(' is at open_at, split at top-level commas, and the index after ')'."""
    depth, start, args = 0, open_at + 1, []
    for i in range(open_at, len(e)):
        c = e[i]
        if c == '(':
            depth += 1
        elif c == ')':
            depth -= 1
            if depth == 0:
                args.append(e[start:i])
                return [a.strip() for a in args if a.strip() or len(args) > 1], i + 1
        elif c == ',' and depth == 1:
            args.append(e[start:i])
            start = i + 1
    raise ValueError('unbalanced ( in ' + e)


def custom_expr(e, known, notes):
    """One OptiFine expression as GLSL. Names it cannot back (biome ids, unsupplied uniforms) read 0 / no match."""
    out, i = [], 0
    word = re.compile(r'[A-Za-z_]\w*')
    while i < len(e):
        m = word.match(e, i)
        if not m or (i and (e[i - 1].isalnum() or e[i - 1] in '._')):
            # numbers like 1e5 or 0.5, member access like cameraPosition.y: copied as they stand
            j = m.end() if m else i + 1
            out.append(e[i:j])
            i = j
            continue
        name, j = m.group(0), m.end()
        k = j
        while k < len(e) and e[k] in ' \t':
            k += 1
        if k < len(e) and e[k] == '(':
            args, i = _split_call(e, k)
            args = [custom_expr(a, known, notes) for a in args]
            out.append(_custom_call(name, args, notes))
            continue
        i = j
        if name == 'pi':
            out.append('3.14159265359')
        elif name == 'biome' or name.startswith(('BIOME_', 'biome_')):
            out.append('-1' if name == 'biome' else '-2')  # no biomes here: nothing ever matches
        elif name in known:
            out.append(known[name])
        elif name in ('true', 'false'):
            out.append(name)
        else:
            notes.add(f'custom uniform input {name} is not supplied; it is 0')
            out.append('0')
    return ''.join(out)


def _custom_call(name, args, notes):
    f = lambda a: f'float({a})'
    if name == 'if':
        expr = f(args[-1]) if len(args) % 2 else '0.0'
        for c, v in reversed(list(zip(args[0::2], args[1::2]))):
            expr = f'(bool({c}) ? {f(v)} : {expr})'
        return expr
    if name == 'in':
        return '(' + ' || '.join(f'({args[0]}) == ({a})' for a in args[1:]) + ')'
    if name == 'between':
        return f'(({args[0]}) >= ({args[1]}) && ({args[0]}) <= ({args[2]}))'
    if name == 'equals':
        return f'(abs(({args[0]}) - ({args[1]})) <= ({args[2]}))'
    if name == 'hypot':
        return f'length(vec2({args[0]}, {args[1]}))'
    if name == 'smooth':
        # shortcut: OptiFine eases these over time; here they jump at once. Fine for slow inputs (biome, time).
        notes.add('smooth() in shaders.properties is not eased over time here')
        return args[1] if len(args) >= 2 and re.fullmatch(r'\d+', args[0]) else args[0]
    if name in ('min', 'max') and len(args) > 2:
        expr = args[0]
        for a in args[1:]:
            expr = f'{name}({f(expr)}, {f(a)})'
        return expr
    name = CUSTOM_RENAMES.get(name, name)
    if name in ('min', 'max', 'clamp', 'pow', 'mod', 'atan', 'mix', 'step', 'smoothstep'):
        args = [f(a) for a in args]
    if name not in GLSL_FUNCS:
        notes.add(f'shaders.properties function {name}() is not supported; it reads 0')
        return '0.0'
    return f'{name}(' + ', '.join(args) + ')'


def custom_uniforms(props, notes):
    """[(kind, type, name, glsl)] from shaders.properties, in file order (later lines read earlier ones);
    glsl reads the earlier entries as kzv_<name>."""
    out, known = [], {n: n for n in KNOWN_UNIFORMS}
    for line in re.sub(r'\\\r?\n', ' ', props).splitlines():
        m = CUSTOM_LINE.match(line)
        if not m:
            continue
        kind, gtype, name, expr = m.groups()
        try:
            out.append((kind, gtype, name, f'{gtype}({custom_expr(expr.strip(), known, notes)})'))
        except ValueError as e:
            notes.add(f'custom uniform {name} skipped: {e}')
            continue
        known[name] = 'kzv_' + name
    return out


def read_pack(source):
    """{path under shaders/ (posix): text} from a pack zip or folder."""
    files = {}
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as z:
            for name in z.namelist():
                if name.endswith('/'):
                    continue
                parts = name.split('/')
                if 'shaders' in parts:
                    rel = '/'.join(parts[parts.index('shaders') + 1:])
                    files[rel] = z.read(name).decode('utf-8', 'replace')
    else:
        root = os.path.join(source, 'shaders') if os.path.isdir(os.path.join(source, 'shaders')) else source
        for folder, _, names in os.walk(root):
            for n in names:
                path = os.path.join(folder, n)
                rel = os.path.relpath(path, root).replace(os.sep, '/')
                with open(path, encoding='utf-8', errors='replace') as f:
                    files[rel] = f.read()
    if not files:
        raise SystemExit(f'no shaders/ folder in {source}')
    return files


def read_pack_file(source, rel):
    """The bytes of a file under the pack's shaders/ folder (a texture), or None."""
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as z:
            for name in z.namelist():
                parts = name.split('/')
                if 'shaders' in parts and '/'.join(parts[parts.index('shaders') + 1:]) == rel:
                    return z.read(name)
        return None
    root = os.path.join(source, 'shaders') if os.path.isdir(os.path.join(source, 'shaders')) else source
    path = os.path.join(root, *rel.split('/'))
    if not os.path.isfile(path):
        return None
    with open(path, 'rb') as f:
        return f.read()


def pack_textures(source, props, out_dir, report):
    """The pack's own PNGs (texture.noise, customTexture.NAME), copied next to pack.txt: sampler name -> binding
    for translate(), and pack.txt's texture lines. Without its noise the engine's is random (Solas' clouds are made
    from it); a customTexture left out reads the dummy (white: Solas' night sky)."""
    wanted = [('noisetex', BINDINGS['noisetex'], m.group(1)) for m in
              re.finditer(r'^[ \t]*texture\.noise[ \t]*=[ \t]*(\S+)', props, re.M)][:1]
    custom = re.findall(r'^[ \t]*customTexture\.(\w+)[ \t]*=[ \t]*(\S+)', props, re.M)
    for (name, path), binding in zip(custom, CUSTOM_BINDINGS):
        wanted.append((name, binding, path))
    for name, _ in custom[len(CUSTOM_BINDINGS):]:
        report.append(f'customTexture.{name}: more than {len(CUSTOM_BINDINGS)} custom textures; it reads the dummy')
    textures, lines = {}, []
    for name, binding, path in wanted:
        data = read_pack_file(source, path.lstrip('/'))
        if not (data and data.startswith(b'\x89PNG')):
            report.append(f'{name} {path}: not a PNG in the pack; left out')
            continue
        with open(os.path.join(out_dir, f'{name}.png'), 'wb') as f:
            f.write(data)
        if name != 'noisetex':
            textures[name] = binding
        lines.append(f'texture {binding} {name}.png')
    return textures, lines


def resolve_includes(files, rel, text, depth=0):
    if depth > 32:
        raise ValueError(f'#include nested too deep at {rel}')
    out = []
    for line in text.split('\n'):
        m = re.match(r'\s*#\s*include\s+"([^"]+)"', line)
        if not m:
            out.append(line)
            continue
        target = m.group(1)
        path = target.lstrip('/') if target.startswith('/') else os.path.normpath(
            os.path.join(os.path.dirname(rel), target)).replace(os.sep, '/')
        if path not in files:
            raise ValueError(f'{rel}: #include "{target}" not found')
        out.append(resolve_includes(files, path, files[path], depth + 1))
    return '\n'.join(out)


def gbuffers_program(files, names=GBUFFERS_PROGRAMS):
    """(name, folder) of the first of names the pack has (the gbuffers program that stands for all geometry), or None."""
    for name in names:
        for folder in ('world0/', ''):
            if folder + name + '.fsh' in files:
                return name, folder
    return None


def water_block(files):
    """The block id the pack's block.properties gives water (its gbuffers_water reads it as mc_Entity.x), or 0."""
    for folder in ('world0/', ''):
        m = WATER_BLOCK.search(files.get(folder + 'block.properties', ''))
        if m:
            return int(m.group(1))
    return 0


def program_names(files):
    """Programs to run, in order, with their folder (world0/ overrides the root as Iris does)."""
    found = []
    names = ['deferred'] + [f'deferred{i}' for i in range(1, 100)] + \
            ['composite'] + [f'composite{i}' for i in range(1, 100)] + ['final']
    for name in names:
        for folder in ('world0/', ''):
            if folder + name + '.fsh' in files:
                found.append((name, folder))
                break
    return found


# ---- translation -------------------------------------------------------------------------------------

DECL = re.compile(r'^([ \t]*)((?:(?:flat|noperspective|smooth|centroid|invariant)\s+)*)(varying|attribute|in|out)\s+'
                  r'(?:(?:lowp|mediump|highp)\s+)?(\w+)\s+([^;\n]+);', re.M)
UNIFORM = re.compile(r'^[ \t]*uniform\s+(?:(?:lowp|mediump|highp)\s+)?(\w+)\s+([^;\n]+);', re.M)


def slots(gtype, name):
    size = {'mat2': 2, 'mat3': 3, 'mat4': 4}.get(gtype, 1)
    m = re.search(r'\[(\d+)\]', name)
    return size * (int(m.group(1)) if m else 1)


def split_names(names):
    return [n.strip() for n in names.split(',') if n.strip()]


def drawbuffers(text):
    """From the pragmas preprocess() leaves where the active RENDERTARGETS/DRAWBUFFERS comment stood."""
    m = re.search(r'#pragma\s+kz_rendertargets\s*([\d\s,]+)', text)
    if m:
        return [int(x) for x in m.group(1).replace(' ', '').split(',') if x]
    m = re.search(r'#pragma\s+kz_drawbuffers\s*(\d+)', text)
    if m:
        return [int(c) for c in m.group(1)]
    return [0]


def preprocess(text, stage, scratch):
    """The stage as the GLSL preprocessor leaves it, so only the active #ifdef branches are translated
    (packs like Solas keep both stages in one file behind #ifdef VSH / FSH)."""
    text = re.sub(r'/\*\s*RENDERTARGETS\s*:\s*([\d\s,]+)\*/',
                  lambda m: '\n#pragma kz_rendertargets ' + re.sub(r'\s', '', m.group(1)) + '\n', text)
    text = re.sub(r'/\*\s*DRAWBUFFERS\s*:\s*(\d+)\s*\*/', lambda m: '\n#pragma kz_drawbuffers ' + m.group(1) + '\n', text)
    m = re.search(r'^\s*#\s*version[^\n]*\n', text, re.M)
    head, body = (text[:m.end()], text[m.end():]) if m else ('#version 120\n', text)
    with open(scratch, 'w', encoding='utf-8', newline='\n') as f:
        f.write(head + PACK_DEFINES + '\n' + body)
    tool = GLSLANG if os.path.isfile(GLSLANG) else 'glslangValidator'
    result = subprocess.run([tool, '-E', '-S', stage, scratch], capture_output=True, text=True)
    out = result.stdout
    start = out.find('#version')
    if result.returncode != 0 or start < 0:
        raise ValueError('preprocessing failed: ' + (result.stdout + result.stderr).strip()[-600:])
    return out[start:]


def pack_directives(text):
    """pack.cfg's lines, and the GLSL defines that name its params."""
    lines, defines = [], []
    for line in text.splitlines():
        words = line.split('#')[0].split()
        if not words:
            continue
        if words[0] not in DIRECTIVES:
            raise SystemExit(f'pack.cfg: unknown line "{line.strip()}"')
        lines.append(' '.join(words))
        if words[0] in ('param', 'option'):
            swizzle = {1: '.x', 2: '.xy', 3: '.xyz', 4: ''}[len(words) - 2]
            defines.append(f'#define p_{words[1]} dc_p[{len(defines)}]{swizzle}')
    if len(defines) > 96:
        raise SystemExit(f'pack.cfg: {len(defines)} params, the engine takes 96')
    return lines, '\n'.join(defines) + '\n'


def translate(text, stage, locations, notes, shadows, custom=(), gbuffers=False, water=None, textures=None, params=''):
    """One stage to Vulkan GLSL. locations: varying name -> location, shared by the pass's two stages.
    custom: custom_uniforms() of the pack's shaders.properties. gbuffers: the per-pixel gbuffers program;
    water: also, the block id of water when it is the per-water-pixel gbuffers_water.
    textures: the pack's customTexture sampler name -> binding."""
    bindings = {**BINDINGS, **(textures or {}), **(GBUFFERS_BINDINGS if gbuffers else {})}
    matrices = GBUFFERS_MATRICES if gbuffers else BUILTIN_MATRICES
    attributes = GBUFFERS_ATTRIBUTES if gbuffers else ATTRIBUTES
    custom_names = {c[2]: c[1] for c in custom if c[0] == 'uniform'}
    text = re.sub(r'^\s*#\s*version[^\n]*', '', text, count=1, flags=re.M)
    text = re.sub(r'^\s*#\s*extension[^\n]*', '', text, flags=re.M)
    samplers = set()
    defines = []

    def uniform(m):
        gtype, names = m.group(1), split_names(m.group(2))
        out = []
        for name in names:
            base = re.sub(r'\s*\[.*', '', name).split('=')[0].strip()
            if gtype == 'accelerationStructureEXT':
                # The scene for ray queries (raytrace.cpp); only in a pack's DC_RAYTRACE variant.
                out.append(f'layout(set = 0, binding = {SCENE_BINDING}) uniform accelerationStructureEXT {base};')
            elif gtype == 'sampler2DShadow':
                binding = bindings.get(base, DUMMY_BINDING)
                shadows.add(binding)
                samplers.add(base)
                out.append(f'layout(set = 0, binding = {binding}) uniform sampler2DShadow {base};')
            elif gtype.startswith(('sampler', 'usampler', 'isampler')) and gtype != 'sampler2D':
                # Iris voxel volumes etc.: nothing in the game backs them, so every read of one gives 0.
                notes.add(f'{base} is a {gtype} the game cannot supply; it reads 0')
                none.append((base, 'kz_none_i' if gtype[0] in 'ui' else 'kz_none'))
            elif gtype == 'sampler2D':
                binding = bindings.get(base, DUMMY_BINDING)
                if binding == DUMMY_BINDING:
                    notes.add(f'texture {base} is not supplied; it reads white')
                samplers.add(base)
                out.append(f'layout(set = 0, binding = {binding}) uniform sampler2D {base};')
            elif base in KNOWN_UNIFORMS:
                continue
            elif base in custom_names:
                out.append(f'{gtype} {base} = {gtype}(kzv_{base});')
            elif base in matrices:
                out.append(f'#define {base} {matrices[base]}')
            elif gbuffers and base in GBUFFERS_UNIFORMS:
                out.append(f'#define {base} {GBUFFERS_UNIFORMS[base]}')
            elif '[' in name:
                notes.add(f'uniform {base} is not supplied; it is undefined')
                out.append(f'{gtype} {name};')
            else:
                notes.add(f'uniform {base} is not supplied; it is 0')
                out.append(f'{gtype} {base} = {gtype}(0);')
        return '\n'.join(out)

    none = []
    text = UNIFORM.sub(uniform, text)
    for base, stub in none:
        # texture(X, ...) / texelFetch(X, ...) / textureSize(X, ...) -> stub(...); the stub ignores its arguments.
        text = re.sub(r'\b(texture\w*|texelFetch\w*|textureSize)\s*\(\s*' + re.escape(base) + r'\s*,',
                      lambda m: ('kz_none_size(' if m.group(1) == 'textureSize' else stub + '('), text)
    for name, expr in matrices.items():
        if name.startswith('gl_'):
            defines.append(f'#define {name} {expr}')

    out_count = 0
    explicit_outs = []

    def decl(m):
        nonlocal out_count
        indent, quals, kind, gtype, names = m.groups()
        if kind == 'out' and stage == 'frag':
            explicit_outs.append(names)
            loc = out_count
            out_count += len(split_names(names))
            return f'{indent}layout(location = {loc}) {quals}out {gtype} {names};'
        if kind == 'attribute' or (kind == 'in' and stage == 'vert'):
            lines = []
            for name in split_names(names):
                if name in attributes:
                    lines.append(f'#define {name} {attributes[name]}')
                else:
                    lines.append(f'const {gtype} {name} = {gtype}(0);')
            return indent + ('\n' + indent).join(lines)
        direction = 'out' if stage == 'vert' else 'in'
        lines = []
        for name in split_names(names):
            base = re.sub(r'\s*\[.*', '', name)
            if base not in locations:
                locations[base] = locations.get('__next__', 0)
                locations['__next__'] = locations[base] + slots(gtype, name)
            lines.append(f'layout(location = {locations[base]}) {quals}{direction} {gtype} {name};')
        return indent + ' '.join(lines)


    # Lines already carrying layout() keep it; DECL only sees declarations that start with the qualifier.
    text = DECL.sub(decl, text)
    header = PREAMBLE + params
    if water is not None:
        header += f'#define KZ_WATER\n#define KZ_ENTITY {water}.0\n'
    if gbuffers:
        header += GBUFFERS_COMMON
    if stage == 'vert':
        header += GBUFFERS_VERTEX if gbuffers else VERTEX_MACROS
        if gbuffers:
            text, n = re.subn(r'\bvoid\s+main\s*\(\s*(?:void)?\s*\)', 'void kz_pack_main()', text, count=1)
            text += GBUFFERS_MAIN
    header += '\n'.join(defines) + '\n'
    header += ''.join(f'{gtype} kzv_{name} = {glsl};\n' for _, gtype, name, glsl in custom)
    if none:
        header += NONE_STUBS
    if stage == 'frag' and not explicit_outs and re.search(r'\bgl_Frag(Data|Color)\b', text):
        indices = [int(i) for i in re.findall(r'gl_FragData\s*\[\s*(\d+)\s*\]', text)]
        dynamic = re.search(r'gl_FragData\s*\[\s*[^\d\s]', text)
        count = 8 if dynamic else max(indices + [0]) + 1
        header += f'layout(location = 0) out vec4 kz_FragData[{count}];\n'
        header += '#define gl_FragData kz_FragData\n#define gl_FragColor kz_FragData[0]\n'
    return header + '#line 1\n' + text, samplers


def compile_stage(glsl_path, spv_path, stage):
    tool = GLSLANG if os.path.isfile(GLSLANG) else 'glslangValidator'
    result = subprocess.run([tool, '-V', '--target-env', 'vulkan1.3', '-S', stage, '-o', spv_path, glsl_path],
                            capture_output=True, text=True)
    return result.returncode == 0, (result.stdout + result.stderr).strip()


# Packs that end with pow(color, 1/2.2) expect colortex0 in linear light, as their gbuffers write it (Solas,
# BSL, Complementary). The game's frame is display colour, so a first pass takes it to linear.
GAMMA_OUT = re.compile(r'1\.0\s*/\s*2\.2|\b0\.4545')
LINEAR_VERT = """#version 450
void main() { vec2 c = vec2((gl_VertexIndex << 1) & 2, gl_VertexIndex & 2); gl_Position = vec4(c * 2.0 - 1.0, 0.0, 1.0); }
"""
LINEAR_FRAG = """#version 450
layout(set = 0, binding = 1) uniform sampler2D colortex0;
layout(location = 0) out vec4 color;
void main() {
    vec4 c = texelFetch(colortex0, ivec2(gl_FragCoord.xy), 0);
    color = vec4(pow(max(c.rgb, vec3(0.0)), vec3(2.2)), c.a);
}
"""


def linear_pass(out_dir, src_dir):
    """The kz_linear pass's pack.txt line, or None when it did not compile."""
    for stage, glsl in (('vert', LINEAR_VERT), ('frag', LINEAR_FRAG)):
        path = os.path.join(src_dir, f'kz_linear.{stage}')
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(glsl)
        if not compile_stage(path, os.path.join(out_dir, f'kz_linear.{stage}.spv'), stage)[0]:
            return None
    return 'pass kz_linear kz_linear.vert.spv kz_linear.frag.spv 0'


# ---- the pack ------------------------------------------------------------------------------------------

# Dark Cloud tuning for known packs (name -> options), applied before --set. Its towns are deep canyons and
# rooms, so most of what the camera sees is in shade: Minecraft-tuned ambient light leaves them grey.
PROFILES = {
    'solas': {'AMBIENT_SRI': '0.50', 'AMBIENT_MI': '0.85', 'AMBIENT_DI': '0.80', 'AMBIENT_EI': '0.85',
              'AMBIENT_SSI': '0.50', 'AMBIENT_NI': '0.50', 'LIGHT_SRI': '2.20', 'LIGHT_MI': '2.40', 'LIGHT_DI': '2.40',
              'LIGHT_EI': '2.40', 'LIGHT_NI': '0.70', 'VIBRANCE': '1.20', 'SATURATION': '1.25',
              # Its 3.6 exposure is set for Minecraft's darker scenes: on the game's it pushes everything into the
              # tonemap's shoulder, pale and grey. Torches (block light) make up for the dungeons.
              'TONEMAP_BRIGHTNESS': '2.40', 'BLOCKLIGHT_I': '2.20'},
}


def set_options(files, options, report):
    """A pack's options as OptiFine sets them: `#define NAME value` and `const T NAME = value;` take the value,
    and NAME=true/false turns a bare `#define NAME` on or off (commented out)."""
    for name, value in options.items():
        hits = 0
        for rel, text in list(files.items()):
            if not rel.endswith(('.glsl', '.fsh', '.vsh', '.gsh', '.csh')):
                continue
            n = 0
            if value in ('true', 'false'):
                on = r'^([ \t]*)#define[ \t]+' + re.escape(name) + r'[ \t]*(?=//|$)'
                off = r'^([ \t]*)//[ \t]*#define[ \t]+' + re.escape(name) + r'[ \t]*(?=//|$)'
                pattern, repl = (off, r'\g<1>#define ' + name) if value == 'true' else (on, r'\g<1>//#define ' + name)
                text, n = re.subn(pattern, repl, text, flags=re.M)
                n += len(re.findall(on if value == 'true' else off, text, flags=re.M))
            else:
                text, n = re.subn(r'^([ \t]*#define[ \t]+' + re.escape(name) + r'[ \t]+)[^\s/]+', r'\g<1>' + value, text, flags=re.M)
                text, m = re.subn(r'(\bconst[ \t]+\w+[ \t]+' + re.escape(name) + r'[ \t]*=[ \t]*)[^;]+', r'\g<1>' + value, text)
                n += m
            files[rel] = text
            hits += n
        report.append(f'option {name}={value}' + ('' if hits else ' (not in this pack)'))


def build(source, out_dir, options=None):
    files = read_pack(source)
    report_options = []
    name = os.path.basename(os.path.normpath(source)).lower()
    chosen = {}
    for key, profile in PROFILES.items():
        if key in name:
            chosen.update(profile)
    chosen.update(options or {})
    set_options(files, chosen, report_options)
    programs = program_names(files)
    if not programs:
        raise SystemExit('the pack has no deferred/composite/final programs')
    src_dir = os.path.join(out_dir, 'src')
    os.makedirs(src_dir, exist_ok=True)
    everything = '\n'.join(files.values())
    lines, used, keep, report = [], {0}, set(), report_options
    rt_lines = []  # raytrace NAME FRAG: passes with a ray-traced variant
    custom_notes = set()
    sun_path = None
    shadow_size, shadow_distance, reads_shadow = 2048, 160.0, False  # OptiFine's default distance
    directives, params = pack_directives(files.get('pack.cfg', ''))
    for rel, text in files.items():
        if LOOKS.fullmatch(rel):
            os.makedirs(os.path.dirname(os.path.join(out_dir, rel)), exist_ok=True)
            with open(os.path.join(out_dir, rel), 'w', encoding='utf-8') as f:
                f.write(text)
    custom = custom_uniforms(files.get('shaders.properties', ''), custom_notes)
    textures, texture_lines = pack_textures(source, files.get('shaders.properties', ''), out_dir, report)
    if custom:
        report.append(f'shaders.properties: {len(custom)} custom uniforms' +
                      ''.join(f'\n    note: {n}' for n in sorted(custom_notes)))
    if any(GAMMA_OUT.search(text) for rel, text in files.items()
           if rel.endswith(('.fsh', '.glsl')) and not os.path.basename(rel).startswith(('gbuffers', 'shadow', 'dh_'))):
        line = linear_pass(out_dir, src_dir)
        if line:
            lines.append(line)
            report.append('kz_linear: the pack works in linear light; the game frame is converted first')
    # DCSHADERS_GBUFFERS=0 leaves the pack's own lighting out (screen passes only).
    gb = gbuffers_program(files) if os.environ.get('DCSHADERS_GBUFFERS') != '0' else None
    if gb:
        programs = [gb] + programs
        # The water after the deferred passes, before the composites, as Iris draws translucents.
        wp = gbuffers_program(files, (WATER_PROGRAM,))
        if wp:
            at = 1 + sum(1 for n, _ in programs if n.startswith('deferred'))
            programs.insert(at, wp)
    water_id = water_block(files)
    for name, folder in programs:
        is_water = name == WATER_PROGRAM
        is_gb = name in GBUFFERS_PROGRAMS or is_water
        notes = set()
        locations = {}
        try:
            fsh = resolve_includes(files, folder + name + '.fsh', files[folder + name + '.fsh'])
            fsh_raw = fsh
            vsh_rel = folder + name + '.vsh'
            vsh = resolve_includes(files, vsh_rel, files[vsh_rel]) if vsh_rel in files else DEFAULT_VSH
        except ValueError as e:
            report.append(f'{name}: skipped, {e}')
            continue
        # The vertex stage first: it numbers the varyings the fragment stage then reads.
        shadows = set()
        try:
            vsh = preprocess(vsh, 'vert', os.path.join(src_dir, f'{name}.pre.vert'))
            fsh = preprocess(fsh, 'frag', os.path.join(src_dir, f'{name}.pre.frag'))
        except ValueError as e:
            report.append(f'{name}: skipped, {e}')
            continue
        targets = drawbuffers(fsh)
        m = re.search(r'\bconst\s+float\s+sunPathRotation\s*=\s*(-?)\s*([\d.]+)', fsh + vsh)  # glslang -E writes "- 40.0"
        if m and sun_path is None:
            sun_path = float(m.group(1) + m.group(2))
        m = re.search(r'\bconst\s+int\s+shadowMapResolution\s*=\s*(\d+)', fsh + vsh)
        if m:
            shadow_size = int(m.group(1))
        m = re.search(r'\bconst\s+float\s+shadowDistance\s*=\s*([\d.]+)', fsh + vsh)
        if m:
            shadow_distance = float(m.group(1))
        water = water_id if is_water else None
        vert, vert_samplers = translate(vsh, 'vert', locations, notes, shadows, custom, is_gb, water, textures, params)
        frag, frag_samplers = translate(fsh, 'frag', locations, notes, shadows, custom, is_gb, water, textures, params)
        ok = True
        for stage, glsl in (('vert', vert), ('frag', frag)):
            path = os.path.join(src_dir, f'{name}.{stage}')
            with open(path, 'w', encoding='utf-8') as f:
                f.write(glsl)
            good, log = compile_stage(path, os.path.join(out_dir, f'{name}.{stage}.spv'), stage)
            if not good:
                ok = False
                report.append(f'{name}.{stage}: did not compile (see src/{name}.{stage})\n    ' +
                              '\n    '.join(log.splitlines()[:12]))
        if not ok:
            continue
        # A program that tests DC_RAYTRACE gets a second fragment stage with it defined and ray queries on; the
        # engine runs that one where the GPU can trace (and KZ_RAYTRACING is not 0).
        if 'DC_RAYTRACE' in fsh_raw and not is_gb:
            rt_src = fsh_raw if re.search(r'^\s*#\s*version', fsh_raw, re.M) else '#version 120\n' + fsh_raw
            rt_src = re.sub(r'^(\s*#\s*version[^\n]*\n)', r'\g<1>#define DC_RAYTRACE 1\n', rt_src, count=1, flags=re.M)
            try:
                rt_src = preprocess(rt_src, 'frag', os.path.join(src_dir, f'{name}.rt.pre.frag'))
                rt_frag, _ = translate(rt_src, 'frag', dict(locations), set(), set(), custom, False, None, textures, params)
                # Ray queries need GLSL 460.
                rt_frag = rt_frag.replace('#version 450\n', '#version 460\n#extension GL_EXT_ray_query : require\n', 1)
                path = os.path.join(src_dir, f'{name}.rt.frag')
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(rt_frag)
                good, log = compile_stage(path, os.path.join(out_dir, f'{name}.rt.frag.spv'), 'frag')
            except ValueError as e:
                good, log = False, str(e)
            if good:
                rt_lines.append(f'raytrace {name} {name}.rt.frag.spv')
                report.append(f'{name}: ray-traced variant ok')
            else:
                report.append(f'{name}.rt.frag: did not compile (see src/{name}.rt.frag); the plain pass runs\n    ' +
                              '\n    '.join(log.splitlines()[:12]))
        for s in vert_samplers | frag_samplers:
            b = BINDINGS.get(s, DUMMY_BINDING)
            reads_shadow |= b in (20, 21)
            if 1 <= b <= 16:
                used.add(b - 1)
        if name == 'final':
            lines.append(f'final {name}.vert.spv {name}.frag.spv')
        else:
            used.update(targets)
            kind = 'water' if is_water else 'gbuffers' if is_gb else 'pass'
            lines.append(f'{kind} {name} {name}.vert.spv {name}.frag.spv ' +
                         ' '.join(map(str, targets)))
        if shadows:
            lines.append('shadowsamplers ' + ' '.join(map(str, sorted(shadows))))
        report.append(f'{name}: ok, writes ' + ('the screen' if name == 'final' else
                                                 ', '.join(f'colortex{t}' for t in targets)) +
                      ''.join(f'\n    note: {n}' for n in sorted(notes)))
    for i in range(16):
        aliases = [f'colortex{i}'] + [k for k, v in BINDINGS.items() if v == i + 1 and not k.startswith('colortex')]
        if any(re.search(rf'\b{a}Clear\s*=\s*false', everything) for a in aliases):
            keep.add(i)
    header = ['buffers ' + ' '.join(map(str, sorted(used))), 'clear 1 1 1 1 1']
    if keep:
        header.append('keep ' + ' '.join(map(str, sorted(keep))))
    header += directives
    if sun_path is not None and not any(d.startswith('sunpath') for d in directives):
        header.append(f'sunpath {sun_path:g}')
    header += rt_lines
    if reads_shadow:
        header.append(f'shadow {shadow_size} {shadow_distance:g}')  # the engine draws the scene from the sun
    header += texture_lines
    tmp = os.path.join(out_dir, 'pack.txt.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write('\n'.join(header + lines) + '\n')
    os.replace(tmp, os.path.join(out_dir, 'pack.txt'))  # last: the game reloads on this file
    return report, len(lines)


def main(argv):
    out = DEFAULT_OUT
    if '--out' in argv:
        i = argv.index('--out')
        out = argv[i + 1]
        del argv[i:i + 2]
    options = {}
    while '--set' in argv:
        i = argv.index('--set')
        key, _, value = argv[i + 1].partition('=')
        options[key] = value
        del argv[i:i + 2]
    if len(argv) >= 2 and argv[0] == 'build':
        os.makedirs(out, exist_ok=True)
        report, passes = build(argv[1], out, options)
        print('\n'.join(report))
        print(f'{passes} passes written to {out}' + ('' if passes else ' - nothing will run'))
        return 0 if passes else 1
    if argv[:1] == ['off']:
        pack = os.path.join(out, 'pack.txt')
        if os.path.isfile(pack):
            os.replace(pack, pack + '.off')
        print('shader pack off')
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
