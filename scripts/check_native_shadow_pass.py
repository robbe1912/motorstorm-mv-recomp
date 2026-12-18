#!/usr/bin/env python3
"""Check of the native shadow pass producer (issue 333, work package C).

1. Audits the production text: the two hook entries and their originals, the
   game addresses of the GCM context and of the control pointer slot, the
   method addresses against rsx_commands.h, the sideband marker next to the
   flip marker of cellGcmSys.c, the include set of the producer (no RSX
   backend dependency) and the state that each fallback restores.
2. Builds scripts/fixtures/native_shadow_pass.cpp with the production
   decoder (rsx_commands.c), the production state keys of
   rsx_d3d12_backend.c and the producer in MOTORSTORM_SHADOW_PASS_FIXTURE
   mode. The fixture holds an independent rule for the reference result and
   compares the compiled pass with it: group keys, benign methods, random
   spans, each fallback reason, the hook in the three modes (a modified
   guest byte, a wrong begin, end or put, a full slot ring), and a producer
   thread with a consumer thread.
3. Mutants of the producer text must fail the fixture or the audit.
4. --lifted DIR checks the body SHA-256 of the bound functions in the
   lifted tree.
5. Audits the wiring: the two contracts and the three companion pins in
   scripts/native_game_binding.py, the cmake option with its default OFF,
   the build script, the launcher with its identity gate, the workflow step
   and the pages that name the switch. A mutant of each part must fail the
   audit.
No game input; no performance claim."""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / 'vendor/ps3recomp/libs/video'
PRODUCER = ROOT / 'src/motorstorm/shadow_pass.cpp'
HEADER = ROOT / 'src/motorstorm/native_draw_list.h'
FIXTURE = ROOT / 'scripts/fixtures/native_shadow_pass.cpp'
DECODER = VIDEO / 'rsx_commands.c'
DECODER_HEADER = VIDEO / 'rsx_commands.h'
BACKEND = VIDEO / 'rsx_d3d12_backend.c'
GCM = VIDEO / 'cellGcmSys.c'
BINDING = ROOT / 'scripts/native_game_binding.py'
PASS = 'PASS native shadow pass producer'
INCLUDES = ('src', 'src/motorstorm', 'vendor/ps3recomp/libs/video', 'vendor/ps3recomp/include')
CMAKE = ROOT / 'src/motorstorm/native_world.cmake'
BUILD = ROOT / 'scripts/project.py'
LAUNCHER = ROOT / 'scripts/run.py'
WORKFLOW = ROOT / '.github/workflows/source-audit.yml'
NATIVE_DOC = ROOT / 'docs/NATIVE_GAME.md'
OPERATIONS_DOC = ROOT / 'docs/OPERATIONS.md'
VENDOR_DOC = ROOT / 'docs/VENDOR.md'
WIRING_PARTS = {'binding': BINDING, 'cmake': CMAKE, 'build': BUILD, 'launcher': LAUNCHER,
                'workflow': WORKFLOW, 'doc': NATIVE_DOC, 'operations': OPERATIONS_DOC,
                'vendor': VENDOR_DOC}
CONTRACTS = {'SHADOW_PASS_SCOPE': 'func_00259880', 'SHADOW_PASS_LIST': 'func_00778E08'}
COMPANIONS = ('func_007974F0', 'func_00776750', 'func_0079E8A8')
CONSUMER_UNITS = ('cellGcmSys.c', 'rsx_d3d12_backend.c')
# Lifted symbol -> (original name, native entry) of the producer.
HOOKS = {'func_00259880': ('game_original_shadow_pass_scope', 'native_shadow_pass_scope'),
         'func_00778E08': ('game_original_shadow_pass_list', 'native_shadow_pass_list')}
LAUNCHER_GATE = (
    "    if args.native_shadow_pass != 'off':\n"
    "        identity=admitted['build_identity']\n"
    "        if not identity.get('native_shadow_pass') or identity.get('sha256') != admitted['exe_sha256']:\n"
    "            raise SystemExit('Native shadow pass requires a matching --native-shadow-pass 1 build; no process launched')\n")
WORKFLOW_STEP = '        run: python scripts/check_native_shadow_pass.py\n'

# docs/NATIVE_GAME.md: the body hash is SHA-256 over the definition text with
# LF line ends.
PRODUCTION_ELF_SHA256 = '3e68c72f8fbd6a30ef30d4535462cf70f1cc86d111f56574adb7dd2c255e0706'
BODY_SHA256 = {
    # ShadowMapModule::GenShadowMap
    'func_00259880': '2a9a98a13191c734db296611d97d957c81fc6508bfa7a5c045060e53585df51d',
    # evo::renderer::RenderList::Render and its three companions
    'func_00778E08': 'c6a2143fd5ff1c8b14a7b7bba4832e128116b9031ed4218d34a740cd34f00c78',
    'func_007974F0': '7caba658438f8b61ca3b69c46c51fe26e8da844a432833ed0adf9c8adac7b8cb',
    'func_00776750': 'bbd86f4bc5f7555d69fad9ca54a241f0e0ccc407c61389553f8e2e124373064d',
    'func_0079E8A8': '906045f7dd19cc313c86d5ac4f47b9d4f826fcda81e98b8ea17119f3ea6135f3',
}

# Producer constant -> register name of rsx_commands.h.
METHODS = {
    'kM_SetAlphaTestEnable': 'NV4097_SET_ALPHA_TEST_ENABLE',
    'kM_SetAlphaFunc': 'NV4097_SET_ALPHA_FUNC',
    'kM_SetAlphaRef': 'NV4097_SET_ALPHA_REF',
    'kM_SetBlendEnable': 'NV4097_SET_BLEND_ENABLE',
    'kM_SetBlendFuncSfactor': 'NV4097_SET_BLEND_FUNC_SFACTOR',
    'kM_SetBlendFuncDfactor': 'NV4097_SET_BLEND_FUNC_DFACTOR',
    'kM_SetBlendEquation': 'NV4097_SET_BLEND_EQUATION',
    'kM_SetColorMask': 'NV4097_SET_COLOR_MASK',
    'kM_SetStencilTestEnable': 'NV4097_SET_STENCIL_TEST_ENABLE',
    'kM_SetStencilMask': 'NV4097_SET_STENCIL_MASK',
    'kM_SetStencilFunc': 'NV4097_SET_STENCIL_FUNC',
    'kM_SetStencilFuncRef': 'NV4097_SET_STENCIL_FUNC_REF',
    'kM_SetStencilFuncMask': 'NV4097_SET_STENCIL_FUNC_MASK',
    'kM_SetStencilOpFail': 'NV4097_SET_STENCIL_OP_FAIL',
    'kM_SetStencilOpZfail': 'NV4097_SET_STENCIL_OP_ZFAIL',
    'kM_SetStencilOpZpass': 'NV4097_SET_STENCIL_OP_ZPASS',
    'kM_SetBlendEnableMrt': 'NV4097_SET_BLEND_ENABLE_MRT',
    'kM_SetColorMaskMrt': 'NV4097_SET_COLOR_MASK_MRT',
    'kM_SetScissorHoriz': 'NV4097_SET_SCISSOR_HORIZONTAL',
    'kM_SetScissorVert': 'NV4097_SET_SCISSOR_VERTICAL',
    'kM_SetShaderProgram': 'NV4097_SET_SHADER_PROGRAM',
    'kM_SetVertexTexBase': 'NV4097_SET_VERTEX_TEXTURE_OFFSET',
    'kM_SetViewportHoriz': 'NV4097_SET_VIEWPORT_HORIZONTAL',
    'kM_SetViewportVert': 'NV4097_SET_VIEWPORT_VERTICAL',
    'kM_SetPolyOffsetFillEnable': 'NV4097_SET_POLY_OFFSET_FILL_ENABLE',
    'kM_SetDepthFunc': 'NV4097_SET_DEPTH_FUNC',
    'kM_SetDepthMask': 'NV4097_SET_DEPTH_MASK',
    'kM_SetDepthTestEnable': 'NV4097_SET_DEPTH_TEST_ENABLE',
    'kM_SetPolyOffsetFactor': 'NV4097_SET_POLYGON_OFFSET_SCALE_FACTOR',
    'kM_SetPolyOffsetBias': 'NV4097_SET_POLYGON_OFFSET_BIAS',
    'kM_SetTransformProgramBase': 'NV4097_SET_TRANSFORM_PROGRAM',
    'kM_SetVertexAttrOffsetBase': 'NV4097_SET_VERTEX_DATA_ARRAY_OFFSET',
    'kM_SetVertexAttrFormatBase': 'NV4097_SET_VERTEX_DATA_ARRAY_FORMAT',
    'kM_SetBeginEnd': 'NV4097_SET_BEGIN_END',
    'kM_DrawArrays': 'NV4097_DRAW_ARRAYS',
    'kM_SetIndexArrayAddress': 'NV4097_SET_INDEX_ARRAY_ADDRESS',
    'kM_SetIndexArrayDma': 'NV4097_SET_INDEX_ARRAY_DMA',
    'kM_DrawIndexArray': 'NV4097_DRAW_INDEX_ARRAY',
    'kM_SetCullFace': 'NV4097_SET_CULL_FACE',
    'kM_SetFrontFace': 'NV4097_SET_FRONT_FACE',
    'kM_SetCullFaceEnable': 'NV4097_SET_CULL_FACE_ENABLE',
    'kM_SetTexControl3Base': 'NV4097_SET_TEXTURE_CONTROL3',
    'kM_SetFragTexBase': 'NV4097_SET_TEXTURE_OFFSET',
    'kM_SetShaderControl': 'NV4097_SET_SHADER_CONTROL',
    'kM_SetRestartIndexEnable': 'NV4097_SET_RESTART_INDEX_ENABLE',
    'kM_SetRestartIndex': 'NV4097_SET_RESTART_INDEX',
    'kM_SetTransformProgLoad': 'NV4097_SET_TRANSFORM_PROGRAM_LOAD',
    'kM_SetTransformProgStart': 'NV4097_SET_TRANSFORM_PROGRAM_START',
    'kM_SetTransformConstLoad': 'NV4097_SET_TRANSFORM_CONSTANT_LOAD',
    'kM_SetTransformConstBase': 'NV4097_SET_TRANSFORM_CONSTANT',
    'kM_SetVertexAttribInMask': 'NV4097_SET_VERTEX_ATTRIB_INPUT_MASK',
    'kM_SetVertexAttribOutMask': 'NV4097_SET_VERTEX_ATTRIB_OUTPUT_MASK',
    'kM_SetTransformBranchBits': 'NV4097_SET_TRANSFORM_BRANCH_BITS',
}


def read(path):
    return Path(path).read_text(encoding='utf-8').replace('\r\n', '\n')


def brace_end(text, start):
    """Index of the brace that closes the first '{' at or after `start`.
    Comments and string literals hold no braces."""
    depth, state, i = 0, 'code', start
    while i < len(text):
        c = text[i]
        n = text[i + 1] if i + 1 < len(text) else ''
        if state == 'code':
            if c == '/' and n == '*':
                state, i = 'comment', i + 2
                continue
            if c == '/' and n == '/':
                state, i = 'line', i + 2
                continue
            if c == '"':
                state = 'string'
            elif c == '{':
                depth += 1
            elif c == '}':
                depth -= 1
                if depth == 0:
                    return i
        elif state == 'comment':
            if c == '*' and n == '/':
                state, i = 'code', i + 2
                continue
        elif state == 'line':
            if c == '\n':
                state = 'code'
        else:
            if c == '\\':
                i += 2
                continue
            if c == '"':
                state = 'code'
        i += 1
    raise AssertionError('unterminated block at: ' + text[start:start + 60])


def body(text, signature):
    """The text of one C function from its signature to its closing brace.
    The signature must occur once."""
    assert text.count(signature) == 1, 'signature not once: ' + signature
    start = text.index(signature)
    return text[start:brace_end(text, start) + 1]


# The D3D12 enum values that the state keys of the backend use.
D3D12 = '''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
typedef unsigned int D3D12_COMPARISON_FUNC;
typedef unsigned int D3D12_STENCIL_OP;
#define D3D12_BLEND_ZERO 1
#define D3D12_BLEND_ONE 2
#define D3D12_BLEND_SRC_COLOR 3
#define D3D12_BLEND_INV_SRC_COLOR 4
#define D3D12_BLEND_SRC_ALPHA 5
#define D3D12_BLEND_INV_SRC_ALPHA 6
#define D3D12_BLEND_DEST_ALPHA 7
#define D3D12_BLEND_INV_DEST_ALPHA 8
#define D3D12_BLEND_DEST_COLOR 9
#define D3D12_BLEND_INV_DEST_COLOR 10
#define D3D12_BLEND_SRC_ALPHA_SAT 11
#define D3D12_BLEND_BLEND_FACTOR 14
#define D3D12_BLEND_INV_BLEND_FACTOR 15
#define D3D12_BLEND_OP_ADD 1
#define D3D12_BLEND_OP_SUBTRACT 2
#define D3D12_BLEND_OP_MIN 3
#define D3D12_BLEND_OP_MAX 4
#define D3D12_BLEND_OP_REV_SUBTRACT 5
#define D3D12_STENCIL_OP_KEEP 1
#define D3D12_STENCIL_OP_ZERO 2
#define D3D12_STENCIL_OP_REPLACE 3
#define D3D12_STENCIL_OP_INCR_SAT 4
#define D3D12_STENCIL_OP_DECR_SAT 5
#define D3D12_STENCIL_OP_INVERT 6
#define D3D12_STENCIL_OP_INCR 7
#define D3D12_STENCIL_OP_DECR 8
'''
KEY_SIGNATURES = (
    'static u8 gl_blend_factor_d3d(u32 f, int is_alpha)',
    'static u8 gl_blend_op_d3d(u32 e)',
    'static u32 rsx_cull_key(const rsx_state* st)',
    'static u64 rsx_polygon_offset_key(const rsx_state* st)',
    'static u32 rsx_blend_key(const rsx_state* st, int enable)',
    'static D3D12_STENCIL_OP rsx_stencil_op_d3d(u32 op)',
    'static u64 rsx_depth_stencil_key(const rsx_state* st)',
)


def backend_keys(backend):
    """One include with the state key functions of the D3D12 backend."""
    block = re.search(r'#define RSX_DSK_DEPTH_EN.*?(?=\nstatic u64 rsx_depth_stencil_key)', backend, re.S)
    assert block, 'RSX_DSK defines not found in rsx_d3d12_backend.c'
    return ('/* Generated by scripts/check_native_shadow_pass.py. */\n'
            '#ifndef NATIVE_SHADOW_PASS_BACKEND_KEYS_H\n#define NATIVE_SHADOW_PASS_BACKEND_KEYS_H\n'
            + D3D12 + block.group(0) + '\n'
            + '\n\n'.join(body(backend, signature) for signature in KEY_SIGNATURES)
            + '\n#endif\n')


def execute(command, env, what):
    done = subprocess.run(command, env=env, capture_output=True, text=True, errors='replace', timeout=600)
    assert done.returncode == 0, '%s failed (%s):\n%s%s' % (
        what, ' '.join(str(part) for part in command), done.stdout, done.stderr)


def build(cc, env, out, producer, fixture):
    """Compiles the fixture with the producer text `producer`. Returns the exe."""
    (out / 'shadow_pass.cpp').write_text(producer, encoding='utf-8', newline='\n')
    (out / 'fixture.cpp').write_text(fixture, encoding='utf-8', newline='\n')
    keys = out / 'native_shadow_pass_backend_keys.h'
    keys.write_text(backend_keys(read(BACKEND)), encoding='utf-8', newline='\n')
    msvc = Path(cc).name.lower() in ('cl', 'cl.exe', 'clang-cl', 'clang-cl.exe')
    include = [str(ROOT / part) for part in INCLUDES]
    exe = str(out / ('native_shadow_pass.exe' if msvc else 'native_shadow_pass'))
    objects = []
    if msvc:
        common = [cc, '/nologo', '/std:c++17', '/O2', '/EHsc', '/fp:strict', '/D_CRT_SECURE_NO_WARNINGS',
                  '/W4', '/WX', '/DMOTORSTORM_SHADOW_PASS_FIXTURE']
        common += ['/I' + directory for directory in include]
        for name in ('shadow_pass', 'fixture'):
            obj = str(out / (name + '.obj'))
            execute(common + ['/c', str(out / (name + '.cpp')), '/Fo' + obj], env, name)
            objects.append(obj)
        obj = str(out / 'rsx_commands.obj')
        execute([cc, '/nologo', '/O2', '/D_CRT_SECURE_NO_WARNINGS', '/I' + include[2], '/I' + include[3],
                 '/c', str(DECODER), '/Fo' + obj], env, 'rsx_commands.c')
        objects.append(obj)
        execute([cc, '/nologo', '/Fe:' + exe, *objects], env, 'link')
    else:
        common = [cc, '-std=c++17', '-O2', '-ffp-contract=off', '-Wall', '-Wextra', '-Werror', '-pthread',
                  '-DMOTORSTORM_SHADOW_PASS_FIXTURE']
        common += [part for directory in include for part in ('-I', directory)]
        for name in ('shadow_pass', 'fixture'):
            obj = str(out / (name + '.o'))
            execute(common + ['-c', str(out / (name + '.cpp')), '-o', obj], env, name)
            objects.append(obj)
        obj = str(out / 'rsx_commands.o')
        execute([cc, '-std=gnu11', '-O2', '-x', 'c', '-I', include[2], '-I', include[3],
                 '-c', str(DECODER), '-o', obj], env, 'rsx_commands.c')
        objects.append(obj)
        execute([cc, '-pthread', '-o', exe, *objects], env, 'link')
    return exe


def run(exe, env, timeout=600):
    done = subprocess.run([exe], env=env, capture_output=True, text=True, errors='replace',
                          cwd=os.path.dirname(exe), timeout=timeout)
    return done.returncode, (done.stdout + done.stderr).strip()


def first_failure(output, rc):
    """The first FAIL line of the fixture output, else its last line."""
    lines = [line for line in output.splitlines() if line.startswith(('FAIL', 'MUTANT'))]
    return lines[0][:240] if lines else (output.splitlines()[-1][:240] if output else 'exit %d' % rc)


def toolchain(cc):
    """The compiler and its environment: project.build_environment() on Windows
    (clang-cl with the Win32 SDK), else CC or c++."""
    environment = None
    if os.name == 'nt':
        if cc is None:
            cc = os.environ.get('MV_CLANG') or shutil.which('clang-cl')
        if cc and Path(cc).name.lower() in ('cl', 'cl.exe', 'clang-cl', 'clang-cl.exe'):
            sys.path.insert(0, str(ROOT / 'scripts'))
            from project import build_environment
            environment = build_environment()
    if environment is None:
        environment = os.environ.copy()
    return cc or os.environ.get('CC', 'c++'), environment


def audit(producer, header, decoder_header, gcm, backend):
    """The production facts that the fixture can not see."""
    def once(text, line, what, count=1):
        assert text.count(line) == count, '%s: expected %d, found %d: %s' % (
            what, count, text.count(line), line)

    once(producer, 'constexpr uint32_t kDefaultMsContextAddr = 0x10276F24u;', 'GcKernel::ms_context address')
    once(producer, 'constexpr uint32_t kDefaultMsCtrlPtrAddr = 0x102770C0u;', 'control pointer slot address')
    once(producer, 'void game_original_shadow_pass_scope(ppu_context* ctx);', 'scope original')
    once(producer, 'void game_original_shadow_pass_list(ppu_context* ctx);', 'list original')
    once(producer, 'void native_shadow_pass_scope(ppu_context* ctx) {', 'scope hook entry')
    once(producer, 'void native_shadow_pass_list(ppu_context* ctx) {', 'list hook entry')
    # Each word is read before and after the original of the list.
    once(producer, 'vm_read32(ctx_ea + 0u)', 'context begin word', 2)
    once(producer, 'vm_read32(ctx_ea + 4u)', 'context end word', 2)
    once(producer, 'vm_read32(ctx_ea + 8u)', 'context current word', 2)
    once(producer, 'vm_read32(ctrl_ea + 0u)', 'control put word')
    once(producer, 'vm_read32(end_ctrl + 0u)', 'control put word after the original')
    once(producer, 'const uint32_t marker = MS_NDL_MARKER_BASE | (slot & MS_NDL_MARKER_SLOT_MASK);', 'marker word')
    once(producer, 'vm_write32(saved_cur, marker);', 'marker write')
    once(producer, 'vm_write32(ctx_ea + 8u, saved_cur + 4u);', 'current rewind')
    once(producer, 'if (rt.mode == MS_NDL_MODE_NATIVE) {', 'native mode switch')
    once(producer, 'thread_local int tl_shadow_scope_depth = 0;', 'scope depth')
    once(producer, 'new (std::nothrow) MsNativeDrawPass[MS_NDL_RING_SLOTS]', 'ring allocation')
    assert producer.count('getenv("MS_NATIVE_SHADOW_PASS")') == 1, 'mode environment name'
    # The producer is a guest-side file: it reads guest memory and compiles
    # words. It must not include a decoder or backend header. main_split.h is
    # the timer of the MS_RENDER_SPLIT part of the host code (no decoder).
    includes = re.findall(r'^#include "([^"]+)"', producer, re.M)
    assert includes == ['main_split.h', 'native_draw_list.h', 'ppu_recomp.h'], \
        'quoted includes of the producer: %r' % includes
    # Method addresses against the decoder header.
    constants = dict(re.findall(r'constexpr uint32_t (kM_\w+)\s*=\s*(0x[0-9A-Fa-f]+)u;', producer))
    registers = dict(re.findall(r'#define (NV4097_\w+)\s+(0x[0-9A-Fa-f]+)', decoder_header))
    for name, register in sorted(METHODS.items()):
        assert name in constants, 'producer constant missing: ' + name
        assert register in registers, 'decoder register missing: ' + register
        assert int(constants[name], 16) == int(registers[register], 16), '%s is %s, %s is %s' % (
            name, constants[name], register, registers[register])
    # The sideband marker and the flip marker of the FIFO walker must not overlap.
    base = int(re.search(r'#define MS_NDL_MARKER_BASE\s+(0x[0-9A-Fa-f]+)u', header).group(1), 16)
    slot_mask = int(re.search(r'#define MS_NDL_MARKER_SLOT_MASK\s+(0x[0-9A-Fa-f]+)u', header).group(1), 16)
    flip = int(re.search(r'#define GCM_FLIP_MARKER\s+(0x[0-9A-Fa-f]+)u', gcm).group(1), 16)
    assert base == 0xFEAE0000 and slot_mask == 0x7FFF, 'sideband marker: %08X %08X' % (base, slot_mask)
    assert flip == 0xFEAD0100, 'flip marker: %08X' % flip
    assert all(((base | slot) & 0xFFFFFF00) != flip for slot in range(8)), 'marker collides with the flip marker'
    # Bits 31..29 of a packet are its type. The marker is no type 0..3 packet.
    assert all((base | slot) >> 29 >= 4 for slot in range(8)), 'marker looks like a packet'
    # The count limit of one compiled draw equals the vertex budget of the backend.
    limit = int(re.search(r'#define MS_NDL_MAX_VERTICES_PER_DRAW\s+(\d+)u', header).group(1))
    assert limit == int(re.search(r'#define MAX_VERTICES\s+(\d+)', backend).group(1)), 'draw count limit'


# Producer text mutants: (name, before, after[, count]). Each must compile and
# must fail the fixture.
MUTANTS = (
    ('coalesce-without-contiguity', 'prev->first_index + prev->count == first &&', 'true &&'),
    ('coalesce-across-group-state', '!any_group_pending &&', 'true &&'),
    ('coalesce-across-draw-state', '!any_draw_pending &&', '(!any_draw_pending || word_count != 0u) &&'),
    ('coalesce-other-primitive', 'cur_prim == kRsxPrimTriangles &&', 'true &&'),
    ('coalesce-without-count-limit', 'prev->count + draw_cnt <= MS_NDL_MAX_VERTICES_PER_DRAW', 'true'),
    ('coalesce-across-begin-end', 'draws_in_this_begin > 0u &&', 'pass->draw_count > 0u &&'),
    ('coalesce-mixed-indexed', 'prev_indexed == is_indexed &&',
     '(prev_indexed == is_indexed || word_count != 0u) &&'),
    ('draw-count-without-last-index', '((data >> 24) & 0xFFu) + 1u', '((data >> 24) & 0xFFu)'),
    ('4ub-divided-by-256', '/ 255.0f;', '/ 256.0f;'),
    ('short-inline-data-unsigned', 'static_cast<int16_t>', 'static_cast<uint16_t>', 4),
    ('vertex-texture-not-group-state', '(sc.vtex_pending_count > 0u) ||', 'false ||'),
    # One mutant per tracking block: a register of the unit is known after the
    # first write of any register of that unit.
    ('fragment-texture-first-write-known',
     'sc.record_end_reg(kEndRegBaseFragTex + u * 8u + r, m, data, ord);\n'
     '                sc.state_present_mask |= MS_NDL_ST_TEXTURES;\n'
     '                const uint16_t rbit = static_cast<uint16_t>(1u << r);\n'
     '                const bool known = (sc.ftex_known_gen[u] == sc.gen) &&\n'
     '                                   ((sc.ftex_known_mask[u] & rbit) != 0u);',
     'sc.record_end_reg(kEndRegBaseFragTex + u * 8u + r, m, data, ord);\n'
     '                sc.state_present_mask |= MS_NDL_ST_TEXTURES;\n'
     '                const uint16_t rbit = static_cast<uint16_t>(1u << r);\n'
     '                const bool known = (sc.ftex_known_gen[u] == sc.gen) && (true);'),
    ('texture-control3-first-write-known',
     'sc.record_end_reg(kEndRegBaseFragTexC3 + u, m, data, ord);\n'
     '                sc.state_present_mask |= MS_NDL_ST_TEXTURES;\n'
     '                const uint16_t rbit = static_cast<uint16_t>(1u << r);\n'
     '                const bool known = (sc.ftex_known_gen[u] == sc.gen) &&\n'
     '                                   ((sc.ftex_known_mask[u] & rbit) != 0u);',
     'sc.record_end_reg(kEndRegBaseFragTexC3 + u, m, data, ord);\n'
     '                sc.state_present_mask |= MS_NDL_ST_TEXTURES;\n'
     '                const uint16_t rbit = static_cast<uint16_t>(1u << r);\n'
     '                const bool known = (sc.ftex_known_gen[u] == sc.gen) && (true);'),
    ('vertex-texture-first-write-known',
     'sc.record_end_reg(kEndRegBaseVertTex + u * 8u + r, m, data, ord);\n'
     '                sc.state_present_mask |= MS_NDL_ST_VTEXTURES;\n'
     '                const uint16_t rbit = static_cast<uint16_t>(1u << r);\n'
     '                const bool known = (sc.vtex_known_gen[u] == sc.gen) &&\n'
     '                                   ((sc.vtex_known_mask[u] & rbit) != 0u);',
     'sc.record_end_reg(kEndRegBaseVertTex + u * 8u + r, m, data, ord);\n'
     '                sc.state_present_mask |= MS_NDL_ST_VTEXTURES;\n'
     '                const uint16_t rbit = static_cast<uint16_t>(1u << r);\n'
     '                const bool known = (sc.vtex_known_gen[u] == sc.gen) && (true);'),
    ('vp-store-bound-8192', 'constexpr uint32_t kVpUcodeBytes = 1024u * 16u;',
     'constexpr uint32_t kVpUcodeBytes = 512u * 16u;'),
    # Both branches set the flag. The right branch keeps the form of an
    # expression: GCC 14 folds `c ? a : a` and then stops with
    # -Wunused-but-set-variable, and clang stops at `c || !c`
    # (-Wtautological-negation-compare). A mutant must compile.
    ('vp-upload-always-at-load',
     'u.flags = vp_load_fresh ? static_cast<uint8_t>(MS_NDL_VP_UPLOAD_AT_LOAD) : 0u;',
     'u.flags = vp_load_fresh ? static_cast<uint8_t>(MS_NDL_VP_UPLOAD_AT_LOAD) : MS_NDL_VP_UPLOAD_AT_LOAD * 1u;'),
    ('load-word-not-in-list',
     '                    const_load_known = true;\n'
     '                    cur_const_load = data;\n',
     '                    const_load_known = true;\n'
     '                    cur_const_load = data;\n'
     '                    stored = false;\n'),
    ('every-second-constant-word-lost',
     '                    stored = cur_const_load + (reg_off >> 2) < 512u;\n',
     '                    stored = (cur_const_load + (reg_off >> 2) < 512u) && (write_order & 1u) == 0u;\n'),
    ('empty-begin-count-lost',
     'uint32_t extra = (count > replayed_begins) ? count - replayed_begins : 0u;',
     'uint32_t extra = (count > replayed_begins) ? 0u : 0u;'),
    ('empty-begin-primitive-lost',
     '        apply_fn(userdata, kM_SetBeginEnd, pass->end_state.final_prim_type);\n'
     '        apply_fn(userdata, kM_SetBeginEnd, 0u);\n', ''),
    ('benign-color-mask', 'm == 0x031Cu || m == 0x0368u || m == 0x0378u || m == 0x037Cu ||',
     'm == 0x031Cu || m == 0x0368u || m == 0x0324u || m == 0x037Cu ||'),
    ('span-hash-covers-no-word', 'for (uint32_t i = 1u; i < word_count; ++i) {',
     'for (uint32_t i = word_count; i < word_count; ++i) {'),
    ('native-mode-keeps-guest-span', 'vm_write32(ctx_ea + 8u, saved_cur + 4u);', ''),
    ('native-mode-writes-no-marker', 'vm_write32(saved_cur, marker);', '(void)marker;'),
    ('compare-mode-rewrites-fifo', 'if (rt.mode == MS_NDL_MODE_NATIVE) {', 'if (rt.mode != MS_NDL_MODE_OFF) {'),
    ('no-put-guard', ' || end_put != saved_put) {', ' || ((void)saved_put, (void)end_put, false)) {'),
    ('no-begin-end-guard', 'end_begin != saved_begin || end_end != saved_end ||\n',
     '(end_begin == saved_begin && end_end == saved_end ? false : false) ||\n'),
    ('slot-stays-busy-after-compile-failure',
     '        rt.slot_state[slot].store(kSlotFree, std::memory_order_release);\n'
     '        rt.record_fallback(reason, partial_draws);\n',
     '        rt.record_fallback(reason, partial_draws);\n'),
    ('list-hook-needs-no-scope', 'if (tl_shadow_scope_depth <= 0) {', 'if (false) {'),
    ('current-rewinds-to-begin', 'vm_write32(ctx_ea + 8u, saved_cur + 4u);', 'vm_write32(ctx_ea + 8u, saved_cur);'),
)

# Audit text mutants: (name, part, before, after).
AUDIT_MUTANTS = (
    ('wrong-context-address', 'producer', 'kDefaultMsContextAddr = 0x10276F24u;',
     'kDefaultMsContextAddr = 0x10276F28u;'),
    ('wrong-control-pointer-address', 'producer', 'kDefaultMsCtrlPtrAddr = 0x102770C0u;',
     'kDefaultMsCtrlPtrAddr = 0x102770C4u;'),
    ('wrong-method-address', 'producer', 'kM_SetBeginEnd             = 0x1808u;',
     'kM_SetBeginEnd             = 0x180Cu;'),
    ('producer-includes-decoder', 'producer', '#include "native_draw_list.h"\n',
     '#include "native_draw_list.h"\n#include "rsx_commands.h"\n'),
    ('marker-on-flip-page', 'header', '#define MS_NDL_MARKER_BASE              0xFEAE0000u',
     '#define MS_NDL_MARKER_BASE              0xFEAD0000u'),
    ('flip-marker-moved', 'gcm', '#define GCM_FLIP_MARKER 0xFEAD0100u', '#define GCM_FLIP_MARKER 0xFEAE0100u'),
)


def changed(text, mutant):
    """`text` with one mutant applied."""
    name, before, after = mutant[:3]
    count = mutant[3] if len(mutant) > 3 else 1
    assert text.count(before) == count, 'mutant control %s: expected %d, found %d' % (
        name, count, text.count(before))
    return text.replace(before, after)


def lifted_check(tree):
    """The body SHA-256 of each bound function in the lifted tree, with the
    rule of the binding generator (scripts/native_game_binding.py)."""
    sys.path.insert(0, str(ROOT / 'scripts'))
    import native_game_binding as binding
    units = [(path.name, path.read_bytes()) for path in sorted(Path(tree).glob('ppu_recomp.cpp_*.cpp'))]
    assert units, 'no lifted unit below ' + str(tree)
    for symbol, expected in sorted(BODY_SHA256.items()):
        found = [(name, source) for name, source in units
                 if binding._definitions(source, symbol, 'ppu_context')]
        assert len(found) == 1, '%s: found in %d units' % (symbol, len(found))
        name, source = found[0]
        match, end = binding.definition(source, symbol)
        body = source[match.start():end].replace(b'\r\n', b'\n')
        digest = hashlib.sha256(body).hexdigest()
        assert digest == expected, '%s in %s: body SHA-256 %s, expected %s' % (symbol, name, digest, expected)
        # Control: one modified byte of the body must give another digest.
        middle = len(body) // 2
        changed = body[:middle] + bytes([body[middle] ^ 1]) + body[middle + 1:]
        assert hashlib.sha256(changed).hexdigest() != expected, '%s: a modified byte is not seen' % symbol
    print('lifted: %d bound bodies match in %s (modified byte control: %d)' % (
        len(BODY_SHA256), tree, len(BODY_SHA256)))


def audit_wiring(parts):
    """The binding generator, the cmake option, the build script, the
    launcher, the workflow and the pages that name the switch."""
    def once(text, line, what, count=1):
        assert text.count(line) == count, '%s: expected %d, found %d: %s' % (
            what, count, text.count(line), line[:120])

    binding, cmake, build, launcher = (parts[name] for name in ('binding', 'cmake', 'build', 'launcher'))
    assert ("'%s',\n" % PRODUCTION_ELF_SHA256) in binding, 'production ELF SHA-256 of the binding generator'
    for name, symbol in sorted(CONTRACTS.items()):
        # The block of the contract: from its first line to the next line at column 0.
        match = re.search(r'^%s = Contract\((.*?)(?=^\S)' % name, binding, re.M | re.S)
        assert match, 'contract missing: ' + name
        literals = re.findall(r"'([^']*)'", match.group(1))
        expected = [BODY_SHA256[symbol], symbol, *HOOKS[symbol]]
        if symbol == CONTRACTS['SHADOW_PASS_LIST']:
            expected += [item for companion in COMPANIONS for item in (companion, BODY_SHA256[companion])]
        assert literals == expected, '%s contract: %r' % (name, literals)
    once(binding, 'BIND_AUTO, SHADOW_PASS_SCOPE, SHADOW_PASS_LIST, MENU_VIDEO', 'known list holds the two contracts')
    once(binding, "parser.add_argument('--native-shadow-pass', action='store_true',", 'binding flag')
    once(binding, 'selected.extend((SHADOW_PASS_SCOPE, SHADOW_PASS_LIST))', 'binding selection')
    once(cmake, 'option(PORT_NATIVE_SHADOW_PASS "Bind the native shadow pass producer hooks of issue 333" OFF)',
         'cmake option with default OFF')
    once(cmake, 'AND NOT PORT_NATIVE_BIND_AUTO AND NOT PORT_NATIVE_SHADOW_PASS)', 'cmake early returns', 2)
    once(cmake, 'list(APPEND binding_options --native-shadow-pass)', 'cmake binding option')
    once(cmake, 'list(APPEND baseline_sources "${MOTORSTORM_NATIVE_SOURCE_DIR}/shadow_pass.cpp")', 'cmake producer source')
    # The pins of the consumer units hold in the block of the shadow pass only.
    # MS_MAIN_SPLIT sets other properties of cellGcmSys.c in a block of its own.
    shadow = re.search(r'^    if\(PORT_NATIVE_SHADOW_PASS\)\n'
                       r'(?=        list\(APPEND baseline_sources "\$\{MOTORSTORM_NATIVE_SOURCE_DIR\}/shadow_pass\.cpp"\)\n)'
                       r'.*?^    endif\(\)', cmake, re.M | re.S)
    assert shadow, 'cmake block of the shadow pass'
    shadow = shadow.group(0)
    for unit in CONSUMER_UNITS:
        once(shadow, '"${PS3RECOMP_DIR}/libs/video/%s"' % unit, 'cmake consumer unit ' + unit)
    once(shadow, 'TARGET_DIRECTORY ps3recomp_runtime', 'cmake consumer target')
    once(shadow, 'PROPERTIES INCLUDE_DIRECTORIES "${MOTORSTORM_NATIVE_ROOT}/src"', 'cmake consumer include path')
    once(shadow, 'COMPILE_DEFINITIONS "MOTORSTORM_NATIVE_SHADOW_PASS=1")', 'cmake consumer macro')
    once(build, "b.add_argument('--native-shadow-pass',choices=('0','1'),default='0',", 'build flag with default 0')
    once(build, "shadow_pass = args.native_shadow_pass == '1' and hashlib.sha256(c['elf'].read_bytes()).hexdigest() == PRODUCTION.elf_sha256",
         'build ELF identity gate')
    once(build, '''f'-DPORT_NATIVE_SHADOW_PASS={"ON" if shadow_pass else "OFF"}',''', 'build option')
    once(build, "identity['native_shadow_pass']=shadow_pass", 'build identity')
    once(build, 'or bind_auto or shadow_pass or args.capture_jobs or memory_copy or frame_time:',
         'build records the binding manifest')
    once(launcher, "ap.add_argument('--native-shadow-pass',choices=('off','native','compare'),default='off',",
         'launcher flag with default off')
    once(launcher, LAUNCHER_GATE, 'launcher identity gate')
    once(launcher, "env['MS_NATIVE_SHADOW_PASS']=args.native_shadow_pass", 'launcher environment')
    assert launcher.index(LAUNCHER_GATE) < launcher.index("env['MS_NATIVE_SHADOW_PASS']=args.native_shadow_pass"), \
        'the launcher gate must stand before the environment'
    once(launcher, "record['environment']['MS_NATIVE_SHADOW_PASS'] = env['MS_NATIVE_SHADOW_PASS']", 'launch record')
    once(parts['workflow'], WORKFLOW_STEP, 'workflow steps', 2)
    for symbol, digest in sorted(BODY_SHA256.items()):
        assert digest in parts['doc'] and symbol in parts['doc'], 'docs/NATIVE_GAME.md: no identity of %s' % symbol
    assert PRODUCTION_ELF_SHA256 in parts['doc'], 'docs/NATIVE_GAME.md: no production ELF SHA-256'
    assert '--native-shadow-pass' in parts['operations'] and 'MS_NATIVE_SHADOW_PASS' in parts['operations'], \
        'docs/OPERATIONS.md: no switch'
    assert '0xFEAE0000' in parts['vendor'] and 'cellGcmSys.c' in parts['vendor'], 'docs/VENDOR.md: no marker entry'


# (name, part, before, after[, count]). Each must fail audit_wiring.
WIRING_MUTANTS = (
    ('scope body hash', 'binding', BODY_SHA256['func_00259880'], '0' * 64),
    ('list companion removed', 'binding', "        ('func_0079E8A8', '%s'),\n" % BODY_SHA256['func_0079E8A8'], ''),
    ('list companion hash', 'binding', BODY_SHA256['func_007974F0'], '0' * 64),
    ('list native name', 'binding', "'native_shadow_pass_list',", "'native_shadow_pass_lst',"),
    ('known list without restore', 'binding', 'BIND_AUTO, SHADOW_PASS_SCOPE, SHADOW_PASS_LIST, MENU_VIDEO',
     'BIND_AUTO, MENU_VIDEO'),
    ('binding flag removed', 'binding', "    parser.add_argument('--native-shadow-pass', action='store_true',\n", ''),
    ('binding selection removed', 'binding',
     '    if args.native_shadow_pass:\n        selected.extend((SHADOW_PASS_SCOPE, SHADOW_PASS_LIST))\n', ''),
    ('cmake default on', 'cmake', 'native shadow pass producer hooks of issue 333" OFF)',
     'native shadow pass producer hooks of issue 333" ON)'),
    ('cmake early returns', 'cmake', 'AND NOT PORT_NATIVE_BIND_AUTO AND NOT PORT_NATIVE_SHADOW_PASS)',
     'AND NOT PORT_NATIVE_BIND_AUTO)', 2),
    ('cmake binding option removed', 'cmake', '        list(APPEND binding_options --native-shadow-pass)\n', ''),
    ('cmake producer source removed', 'cmake',
     '        list(APPEND baseline_sources "${MOTORSTORM_NATIVE_SOURCE_DIR}/shadow_pass.cpp")\n', ''),
    ('cmake consumer unit removed', 'cmake', ' "${PS3RECOMP_DIR}/libs/video/rsx_d3d12_backend.c"', ''),
    ('cmake consumer include path removed', 'cmake',
     'INCLUDE_DIRECTORIES "${MOTORSTORM_NATIVE_ROOT}/src"\n                        COMPILE_DEFINITIONS', 'COMPILE_DEFINITIONS'),
    ('cmake consumer macro removed', 'cmake',
     '\n                        COMPILE_DEFINITIONS "MOTORSTORM_NATIVE_SHADOW_PASS=1")', ')'),
    ('build default one', 'build', "--native-shadow-pass',choices=('0','1'),default='0',help='1 binds",
     "--native-shadow-pass',choices=('0','1'),default='1',help='1 binds"),
    ('build ELF gate removed', 'build', "shadow_pass = args.native_shadow_pass == '1' and hashlib",
     "shadow_pass = args.native_shadow_pass == '1' or hashlib"),
    ('build option removed', 'build',
     '''                        f'-DPORT_NATIVE_SHADOW_PASS={"ON" if shadow_pass else "OFF"}',\n''', ''),
    ('build identity removed', 'build', "        identity['native_shadow_pass']=shadow_pass\n", ''),
    ('build manifest condition', 'build', 'or bind_auto or shadow_pass or args.capture_jobs',
     'or bind_auto or args.capture_jobs'),
    ('launcher default native', 'launcher', "choices=('off','native','compare'),default='off',help='Native shadow pass",
     "choices=('off','native','compare'),default='native',help='Native shadow pass"),
    ('launcher choices removed', 'launcher', "ap.add_argument('--native-shadow-pass',choices=('off','native','compare'),",
     "ap.add_argument('--native-shadow-pass',"),
    ('launcher gate removed', 'launcher', LAUNCHER_GATE, ''),
    ('launcher gate without sha', 'launcher',
     "if not identity.get('native_shadow_pass') or identity.get('sha256') != admitted['exe_sha256']:\n"
     "            raise SystemExit('Native shadow pass", "if not identity.get('native_shadow_pass'):\n"
     "            raise SystemExit('Native shadow pass"),
    ('launcher environment removed', 'launcher', "    env['MS_NATIVE_SHADOW_PASS']=args.native_shadow_pass\n", ''),
    ('launch record removed', 'launcher',
     "    record['environment']['MS_NATIVE_SHADOW_PASS'] = env['MS_NATIVE_SHADOW_PASS']\n", ''),
    ('workflow step removed', 'workflow', WORKFLOW_STEP, '', 2),
    ('doc body hash removed', 'doc', BODY_SHA256['func_00778E08'], ''),
    ('doc companion removed', 'doc', '`func_0079E8A8`', '`func_0079E8A9`'),
    ('operations switch removed', 'operations', 'MS_NATIVE_SHADOW_PASS', 'MS_NATIVE_SHADOW_PAS'),
    ('vendor marker changed', 'vendor', 'The word is `0xFEAE0000 | slot`.', 'The word is `0xFEAE0001 | slot`.'),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cc', default=None)
    parser.add_argument('--skip-mutants', action='store_true')
    parser.add_argument('--lifted', default=None, help='the ppu directory of the lifted tree')
    args = parser.parse_args()
    cc, env = toolchain(args.cc)
    producer = read(PRODUCER)
    header = read(HEADER)
    texts = {'producer': producer, 'header': header, 'decoder_header': read(DECODER_HEADER),
             'gcm': read(GCM), 'backend': read(BACKEND)}
    audit(**texts)
    print('audit: producer, header and method addresses ok')
    failures = 0
    for name, part, before, after in AUDIT_MUTANTS:
        mutant = dict(texts)
        mutant[part] = changed(texts[part], (name, before, after))
        try:
            audit(**mutant)
        except AssertionError as error:
            print('audit mutant %s: rejected (%s)' % (name, str(error).splitlines()[0]))
        else:
            failures += 1
            print('AUDIT MUTANT SURVIVED %s' % name)
    wiring = {name: read(path) for name, path in WIRING_PARTS.items()}
    audit_wiring(wiring)
    print('audit: wiring ok')
    if not args.skip_mutants:
        for mutant in WIRING_MUTANTS:
            # A missing anchor is a control failure of this check.
            mutant_parts = dict(wiring)
            try:
                mutant_parts[mutant[1]] = changed(wiring[mutant[1]], (mutant[0], *mutant[2:]))
            except AssertionError as error:
                failures += 1
                print('WIRING MUTANT CONTROL %s: %s' % (mutant[0], error))
                continue
            try:
                audit_wiring(mutant_parts)
            except AssertionError as error:
                print('wiring mutant %s: rejected (%s)' % (mutant[0], str(error).splitlines()[0][:200]))
            else:
                failures += 1
                print('WIRING MUTANT SURVIVED %s' % mutant[0])
    fixture = read(FIXTURE)
    with tempfile.TemporaryDirectory(prefix='native_shadow_pass_') as folder:
        out = Path(folder)
        exe = build(cc, env, out, producer, fixture)
        rc, output = run(exe, env)
        if rc != 0 or PASS not in output:
            failures += 1
            print('FAIL fixture (%d)\n%s' % (rc, output))
        else:
            print('fixture: %s' % output.splitlines()[-1])
        if not args.skip_mutants:
            for mutant in MUTANTS:
                # A missing anchor is a control failure of this check.
                source = changed(producer, mutant)
                try:
                    exe = build(cc, env, out, source, fixture)
                except AssertionError as error:
                    failures += 1
                    print('MUTANT DOES NOT COMPILE %s:\n%s' % (mutant[0], str(error)[:600]))
                    continue
                rc, output = run(exe, env)
                if rc == 0 and PASS in output:
                    failures += 1
                    print('MUTANT SURVIVED %s' % mutant[0])
                else:
                    print('mutant %s: failed as required: %s' % (mutant[0], first_failure(output, rc)))
    if args.lifted:
        lifted_check(args.lifted)
    if failures:
        raise SystemExit('FAIL native shadow pass producer: %d failure(s)' % failures)
    print('%s: %d audit mutants, %d producer mutants, %d wiring mutants' % (
        PASS, len(AUDIT_MUTANTS), 0 if args.skip_mutants else len(MUTANTS),
        0 if args.skip_mutants else len(WIRING_MUTANTS)))


if __name__ == '__main__':
    main()
