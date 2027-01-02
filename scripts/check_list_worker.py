"""Check MS_LIST_WORKER: the object lists of the renderer on helper threads.

1. The generator (scripts/gen_list_worker.py) with an authored lifted unit: the
   bound functions, calls inside and outside of the set, vector loads and
   stores, the guarded unit, and its refusals.
2. An authored game (scripts/fixtures/list_worker.cpp) with that unit and
   src/motorstorm/list_worker.cpp. A reader follows the command words and notes
   the state of each draw. The draws must be the same with the switch off and in
   each mode, also with one helper thread, with a list that leaves the set, with
   more lists than places, while the main thread changes the parameters that a
   waiting copy has still to read, with pages that hold a surface of the RSX, and
   when the game makes the table of the volumes anew in the middle of a frame.
   Mutants change one line; a run must fail.
3. The lines that connect it: binding, build option, frame submit and launcher.
No game runs.

Run: python scripts/check_list_worker.py [--generated <lifted tree>]
With --generated, the generator also runs on the real tree, with the function
list of the repository. It needs no build.
"""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import gen_list_worker as generator  # noqa: E402
import native_game_binding as binding  # noqa: E402

SOURCES = ROOT / 'src/motorstorm'
WORKER = SOURCES / 'list_worker.cpp'
UNIT = ROOT / 'scripts/fixtures/list_worker_unit.cpp'
GAME = ROOT / 'scripts/fixtures/list_worker.cpp'
PAGES = ROOT / 'scripts/fixtures/list_worker_pages.cpp'
NATIVE = SOURCES / 'bind_auto.cpp'
FUNCTIONS = ('# authored set\n006C379C 006C6C5C 0074ED74 0087D278 007BC87C\n'
             '007B0000 007B0100 007B0300 007B0400\nguard 007C0000 007BC87C\n')
HEADER = '''#pragma once
#include <stdint.h>
#include <string.h>
#if defined(_MSC_VER)
#define PPU_THREAD_LOCAL __declspec(thread)
#else
#define PPU_THREAD_LOCAL __thread
#endif
struct alignas(16) ppu_vector { uint8_t bytes[16]; };
struct ppu_context { uint64_t gpr[32]; ppu_vector vr[4]; uint64_t ctr, lr; };
extern "C" uint8_t* vm_base;
extern "C" PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);
extern "C" PPU_THREAD_LOCAL ppu_context* g_active_ctx;
#include "ps3emu/guest_read_sync.h"
#define DRAIN_TRAMPOLINE(c) while (g_trampoline_fn) { void (*f)(void*) = g_trampoline_fn; g_trampoline_fn = nullptr; f(c); }
static inline uint32_t fx_read32(uint64_t a) { uint32_t v; vm_cpu_read_sync((uint32_t)a, 4); memcpy(&v, vm_base + (uint32_t)a, 4); return __builtin_bswap32(v); }
static inline uint64_t fx_read64(uint64_t a) { uint64_t v; vm_cpu_read_sync((uint32_t)a, 8); memcpy(&v, vm_base + (uint32_t)a, 8); return __builtin_bswap64(v); }
static inline void fx_write8(uint64_t a, uint8_t v) { vm_base[(uint32_t)a] = v; }
static inline void fx_write16(uint64_t a, uint16_t v) { v = __builtin_bswap16(v); memcpy(vm_base + (uint32_t)a, &v, 2); }
static inline void fx_write32(uint64_t a, uint64_t w) { uint32_t v = __builtin_bswap32((uint32_t)w); memcpy(vm_base + (uint32_t)a, &v, 4); }
static inline void fx_write64(uint64_t a, uint64_t v) { v = __builtin_bswap64(v); memcpy(vm_base + (uint32_t)a, &v, 8); }
#define vm_read32 fx_read32
#define vm_read64 fx_read64
#define vm_write8 fx_write8
#define vm_write16 fx_write16
#define vm_write32 fx_write32
#define vm_write64 fx_write64
void motorstorm_shadow_objects(ppu_context*);
void motorstorm_world_objects(ppu_context*);
void motorstorm_occlusion_render(ppu_context*);
void game_original_shadow_objects(ppu_context*);
void game_original_world_objects(ppu_context*);
void game_original_occlusion_render(ppu_context*);
void func_0087D278(ppu_context*);
void func_007BC87C(ppu_context*);
void func_007B0000(ppu_context*);
void func_007B0100(ppu_context*);
void func_007B0300(ppu_context*);
void func_007B0400(ppu_context*);
void func_00A00000(ppu_context*);
void func_007C0000(ppu_context*);
void fixture_hold(void);
void fixture_error(void);
void fixture_wait(uint32_t thread);
uint32_t fixture_count(void);
static inline void ps3_indirect_call(ppu_context* ctx) { if (ctx->ctr == 0x007B0000) func_007B0000(ctx); }
'''
MODES = {'parallel': '3', 'verify': '4', 'wait': '2', 'compare': '1'}
# name: (original, replacement, environment of the run that must fail)
MUTANTS = {
    'main thread stores without a copy of the page': (
        'if ((held & 24u) && job.copy(page))', 'if (held == 9 && job.copy(page))', {}),
    'a first use reads the changed page': (
        'if (__atomic_load_n(&old[page], __ATOMIC_SEQ_CST)) claim(page);', '', {}),
    'the kept page is the changed page': ('before ? before : guest_page', 'before && page == 1u ? before : guest_page', {}),
    'the kept pages stay for the next frame': ('        for (uint32_t page : passed) old[page] = nullptr;\n', '', {}),
    'remembered streams stay': ('    forget_bindings(system);\n', '', {}),
    'the registers of a call stay the active ones': ('{ g_active_ctx = active; }', '{}', {}),
    'the technique stays bound for the copy': ('    unbind_current(ctx, system);\n    forget', '    forget', {}),
    'the cull face of the copy stays': ('if (job.own(job.system + 0x360u) != job.cull)', 'if (job.own(job.system + 0x360u) == 1u)', {}),
    'volumes of the lists are lost': (
        '        all.insert(all.end(), job.occlusion.begin(), job.occlusion.end());\n', '', {}),
    'volumes of the game are lost': ('    own(have);\n', '    (void)have;\n', {}),
    'volumes of the game stand behind those of a list': ('        own(job.occlusion_from);\n', '', {}),
    'a new table that is shorter is read backwards': ('        if (to < from) anew();\n', '', {}),
    'a new table keeps the volumes of the lists before it': ('        if (job.old_table) {', '        if (false) {', {}),
    'a new table keeps the volumes of the old one': ('        all.clear();\n        from = 0;', '        from = 0;', {}),
    'an error in a copy ends the game': ('    } catch (const std::exception& error) {', '    } catch (const std::range_error& error) {', {'FIXTURE_ERROR': '1'}),
    'the process ends in the middle of a copy': ('        std::atexit(stop_helpers);\n', '', {'FIXTURE_EXIT': '1'}),
    'the end does not wait for the helpers': ('s.helpers.load() && micros(', 'false && micros(', {'FIXTURE_EXIT': '1'}),
    'the end is not told to the helpers': ('        s.stop.store(true);\n', '', {'FIXTURE_EXIT': '1'}),
    'another thread shares a page': ('    if (!main_thread) return;\n', '', {}),
    'the table keeps its volumes': ('            store(vm_base, kOcclusion + kOcclusionCount, 0);\n', '', {}),
    'the stencil mode is not noted': ('            store(vm_base, system + 0x398u, 4);\n', '', {}),
    'a stopped copy is taken': (' run_original(job);\n', ' store(vm_base, job.slot, 0x20000000u | job.back);\n', {}),
    'volumes of a stopped list are taken': ('.load(std::memory_order_acquire) == 3) return false;', '.load(std::memory_order_acquire) == 9) return false;', {}),
    'no limit for the places': ('s.count == kSlots || ', 's.count == kSlots - 1u || s.count > kSlots || ', {'expect': 'pass'}),
    'the frame does not wait': ('    finish_all();\n    find_marks();', '    find_marks();', {}),
    'a load of a marked page does not ask': (' == 16) vm_cpu_read_sync(ea, static_cast<uint32_t>(size));', ' == 99) vm_cpu_read_sync(ea, static_cast<uint32_t>(size));', {}),
    'a first use does not see the mark': ('&held, marked(page) ? 16 : 8, false', '&held, 8, false', {}),
    'a later mark is not seen': ('    find_marks();\n    s.base', '    s.base', {}),
    'a page of its own loses the mark': ('for (uint32_t page : shared) frame.pages[page] = marked(page) ? 16 : 8;', 'for (uint32_t page : shared) frame.pages[page] = 8;', {}),
    'a kept page lacks the pixels': ('    vm_cpu_read_sync(page << 12, 4096);\n', '', {}),
    'the address space stays after a failure': ('    for (Job& job : s.jobs) job.close();\n', '', {'FIXTURE_NO_IO': '1'}),
    'the main thread leaves the wait for the objects out': ('    if (job.visible.owner) wait_visible(&job.entry);\n', '', {}),
    'a new frame starts while a copy waits': ('    if (s.mode && s.count) finish_all();', '    (void)s;', {}),
    'a copy starts before its objects are known': ('i = 0; !job.visible.done(); i++', 'i = 0; false; i++', {}),
    'the objects are used while one lane still works': ('lane < 6; lane++', 'lane < 5; lane++', {}),
    'the waiting reader is not woken': ('if (cellGcm_fifo_get() == job.offset) cellGcm_put_kick();', '', {}),
}
LINES = {
    'src/motorstorm/frame_submit.cpp': ('    list_worker_join();', '#ifdef MOTORSTORM_LIST_WORKER\nvoid list_worker_join();\n#endif\n'),
    'src/motorstorm/native_world.cmake': (
        'option(PORT_NATIVE_LIST_WORKER "Build a second copy of the object lists of the renderer for helper threads" OFF)\n',
        '            message(FATAL_ERROR "The list worker requires PORT_NATIVE_FRAME_TIME")\n',
        '        list(APPEND binding_options --list-worker)\n',
        '"${MOTORSTORM_NATIVE_SOURCE_DIR}/frame_submit.cpp" APPEND PROPERTY COMPILE_DEFINITIONS MOTORSTORM_LIST_WORKER=1)\n',
        '"${MOTORSTORM_NATIVE_SOURCE_DIR}/bind_auto.cpp" APPEND PROPERTY COMPILE_DEFINITIONS MOTORSTORM_LIST_WORKER=1)\n',
        '        list(APPEND RECOMP_SOURCES "${list_code}")\n'),
    'scripts/native_game_binding.py': ('        known = (*known, *LIST_WORKER)\n', '    if args.list_worker:\n        selected.extend(LIST_WORKER)\n'),
    'scripts/project.py': ("    b.add_argument('--native-list-worker',action='store_true',",
        "                        f'-DPORT_NATIVE_LIST_WORKER={\"ON\" if list_worker else \"OFF\"}',\n",
        "        identity['list_worker']=list_worker\n"),
    'scripts/run.py': ("    ap.add_argument('--list-worker',choices=('0','compare','wait','parallel','verify'),default='0',",
        "    if args.list_worker != '0': args.put_kick=args.flip_kick=True\n",
        "        if not identity.get('list_worker') or identity.get('sha256') != admitted['exe_sha256']:\n",
        "    env['MS_LIST_WORKER']=str(('0','compare','wait','parallel','verify').index(args.list_worker))\n",
        "    env['MS_LIST_WORKER_THREADS']=str(args.list_worker_threads)\n"),
    'vendor/ps3recomp/libs/video/cellGcmSys.c': ('u32 cellGcm_fifo_get(void) { return *(volatile u32*)&s_fifo_getoff; }\n',),
}


def compiler():
    name = os.environ.get('MV_CLANG') or os.environ.get('CXX') or shutil.which('clang-cl' if os.name == 'nt' else 'c++')
    if not name:
        raise SystemExit('no C++ compiler: set MV_CLANG or CXX')
    return name, Path(name).name.lower() in {'cl', 'cl.exe', 'clang-cl', 'clang-cl.exe'}


def command(*arguments, work):
    done = subprocess.run([str(a) for a in arguments], cwd=work, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f'build failed\n{done.stdout[-3000:]}{done.stderr[-3000:]}')


def build_object(source, target, work):
    name, windows = compiler()
    include = [f'-I{work}', f'-I{ROOT / "src"}', f'-I{ROOT / "vendor/ps3recomp/include"}']
    if windows:
        command(name, '/nologo', '/c', '/std:c++20', '/O2', '/EHsc', '/D_CRT_SECURE_NO_WARNINGS', *include, source, f'/Fo{target}', work=work)
    else:
        command(name, '-c', '-std=c++20', '-O2', '-Wall', '-Wextra', '-pthread', *include, source, '-o', target, work=work)


def link(objects, target, work):
    name, windows = compiler()
    if windows:
        command(name, '/nologo', *objects, f'/Fe:{target}', work=work)
    else:
        command(name, '-pthread', *objects, '-o', target, work=work)


def generate(text, functions, folder):
    """The generated folder of an authored unit, or the message of the refusal."""
    units = folder / 'ppu'
    units.mkdir(parents=True)
    (units / 'ppu_recomp.cpp_000.cpp').write_text(text, encoding='latin-1', newline='\n')
    (folder / 'functions.txt').write_text(functions, encoding='utf-8')
    done = subprocess.run([sys.executable, str(ROOT / 'scripts/gen_list_worker.py'), '--input', str(units),
                           '--functions', str(folder / 'functions.txt'), '--output', str(folder / 'list_worker_code.cpp')],
                          capture_output=True, text=True)
    return done.returncode, done.stdout + done.stderr


def check_wrappers():
    """Each function of the real set that another module wraps is named same or stop. Without a name every list that
    reaches it stops: the picture stays right, but the helpers gain nothing."""
    lines = [line.split('#')[0].split() for line in (SOURCES / 'list_worker_functions.txt').read_text(encoding='utf-8').splitlines()]
    wanted = {w for line in lines if line and line[0] not in ('guard', 'same', 'stop') for w in line}
    named = {w for line in lines if line and line[0] in ('same', 'stop') for w in line[1:]}
    own = {contract.symbol[5:] for contract in binding.LIST_WORKER}
    wrapped = {}
    for value in vars(binding).values():
        for contract in value if isinstance(value, tuple) else (value,):
            if isinstance(contract, binding.Contract) and contract.symbol[5:] in wanted - own:
                wrapped[contract.symbol[5:]] = contract.native
    unnamed = ', '.join(f'{address} ({native})' for address, native in sorted(wrapped.items()) if address not in named)
    assert wrapped and not unnamed, ('list_worker_functions.txt: name each of these same, when the wrapper gives what the body '
                                     'of the game gives, or stop: ' + unnamed)
    guarded = {w for line in lines if line and line[0] == 'guard' for w in line[1:]}
    natives = {contract.native for value in vars(binding).values() for contract in (value if isinstance(value, tuple) else (value,))
               if isinstance(contract, binding.Contract) and contract.symbol[5:] in guarded - own}
    # The lifted body of a guarded function stores through the guard. A wrapper in native code must do that itself.
    assert natives == {'native_bind_auto'}, f'a wrapper of a guarded function has no known guard: {natives}'
    print(f'PASS wrappers: other modules wrap {len(wrapped)} functions of the set, each one is named same or stop')


def check_generator(work):
    text = UNIT.read_text(encoding='utf-8')
    code, message = generate(text, FUNCTIONS, work / 'set')
    assert code == 0, message
    assert '9 functions, 2 outside' in message, message
    copy = (work / 'set/list_worker_code.cpp').read_text(encoding='latin-1')
    for part in ('static void lw_006C379C(ppu_context* ctx) {\n    const uint32_t scene',   # the body of the bound function
                 'static void lw_miss_00A00000(ppu_context* ctx) { list_worker_miss(ctx, 0x00A00000u); }',
                 'static void lw_miss_0087D278(ppu_context* ctx) { (void)ctx; }',            # the main thread has waited
                 'lw_load(ctx, &ctx->vr[2], (uint32_t)ea, 16)', 'memcpy(lw_write(ctx, (uint32_t)ea), &ctx->vr[2], 16)',
                 'list_worker_indirect(ctx);', '(void(*)(void*))lw_007B0100; return;', 'static inline uint32_t unit_word(',
                 '    { 0x007B0000u, lw_007B0000 },\n'):
        assert part in copy, part
    assert not re.search(r'\bfunc_[0-9A-F]{8}', copy.split('#define LIST_WORKER_CODE 1')[1]), 'a call leaves the copy'
    unit = (work / 'set/list_worker_units/ppu_recomp.cpp_000.cpp').read_text(encoding='latin-1')
    for part in ('    vm_write32(ctx->gpr[1] - 8, ctx->gpr[4]);\n    lwg_write32(ctx->gpr[3] + 0x10, ',
                 '    lwg_write32(ctx->gpr[3] + 0x108, 0);\n', '#include "motorstorm/list_worker_guard.h"\n',
                 '    vm_write32(system + 0x24, technique);\n'):
        assert part in unit, part
    assert unit.replace('lwg_write', 'vm_write').replace('\n#include "motorstorm/list_worker_guard.h"\n', '', 1) == text
    # A function with a wrapper of another module: the copy has only the body of the game, so it stops there.
    foreign = binding.AI_ACTION
    wrapped, functions = text + ('\nvoid %s(ppu_context* ctx) {\n    ctx->gpr[3] = 1;\n}\nvoid %s(ppu_context* ctx) { %s(ctx); }\n'
                             % (foreign.original, foreign.symbol, foreign.native)), FUNCTIONS.replace('0074ED74', '0074ED74 ' + foreign.symbol[5:])
    address = foreign.symbol[5:]
    for name, decision, stops, decided in (('foreign', '', 1, 0), ('stop', 'stop ' + address + '\n', 1, 1), ('same', 'same ' + address + '\n', 0, 1)):
        code, message = generate(wrapped, functions + decision, work / name)
        assert code == 0 and f'{10 - stops} functions, 2 outside' in message, message
        assert ('wrapper of another module: ' + address in message) == bool(stops) and ('neither same nor stop in functions.txt: ' + address in message) == (not decided), message
        copy = (work / name / 'list_worker_code.cpp').read_text(encoding='latin-1')
        assert ('static void lw_' + address + '(ppu_context* ctx) {\n    ctx->gpr[3] = 1;\n}' in copy) == (not stops)   # the body of the game
        assert ('lw_' + address in copy) == (not stops)
    refusals = {
        'no lifted body for 00000004': (text, FUNCTIONS.replace('0074ED74', '0074ED74 00000004')),
        'no lifted body to guard for 00000008': (text, FUNCTIONS + 'guard 00000008\n'),
        'same or stop for functions outside of the set, or both for one: 0000000C': (text, FUNCTIONS + 'same 0000000C\n'),
        'same or stop for functions outside of the set, or both for one: 00000010': (text, FUNCTIONS + 'stop 00000010\n'),
        'same or stop for functions outside of the set, or both for one: 0074ED74': (text, FUNCTIONS + 'same 0074ED74\nstop 0074ED74\n'),
        'unknown memory access in 007B0400': (text.replace('    ctx->gpr[3] = 0x1830;\n', '    ctx->gpr[3] = vm_base[0];\n'), FUNCTIONS),
    }
    for number, (expected, (body, functions)) in enumerate(refusals.items()):
        code, message = generate(body, functions, work / f'refused{number}')
        assert code and expected in message, (expected, message)
    print(f'PASS generator: {len(refusals)} refusals')


def run(target, environment, limit=30):
    clean = {k: v for k, v in os.environ.items() if not k.startswith(('MS_LIST_WORKER', 'FIXTURE_'))}
    done = subprocess.run([str(target)], env={**clean, 'MS_LIST_WORKER_MIN': '2', **environment},
                          capture_output=True, text=True, timeout=limit)
    return done.returncode, done.stdout, done.stderr


def problem(target, reference, environment, limit=30):
    """Why the runs in the four modes are not as they must be, or None."""
    for mode, value in MODES.items():
        for threads in ('1', '2') if value > '2' else ('2',):
            name = f'{mode}, {threads} threads'
            try:
                code, draws, log = run(target, {**environment, 'MS_LIST_WORKER': value, 'MS_LIST_WORKER_THREADS': threads}, limit)
            except subprocess.TimeoutExpired:
                return name + ': no end'
            if code or f'[listw] mode={value} ' not in log:
                return f'{name}: exit code {code}\n{log[-800:]}'
            if draws != reference:
                mine, theirs = draws.splitlines(), reference.splitlines()
                at = next((i for i, (a, b) in enumerate(zip(mine, theirs)) if a != b), min(len(mine), len(theirs)))
                return f'{name}: draw {at} of {len(theirs)}\n  off  {theirs[at:at + 1]}\n  mode {mine[at:at + 1]}'
            if 'WRONG' in log or not re.search(r'\[listw\] world runs=\d+ wrong=0 ', log):
                return f'{name}: {log[-800:]}'
            stopped = re.search(r'frames=1 stopped=(\d+) ', log)
            # The list that leaves the set, and the volumes after it unless the main thread was faster.
            if not stopped or int(stopped[1]) not in ((1,) if value == '1' else (1, 2)):
                return f'{name}: stopped {stopped and stopped[0]}'
            if value > '2' and 'kicks=0\n' in log:
                return f'{name}: the reader was not woken'
    return None


PAGE_MUTANTS = {   # file, original, replacement
    'a load over the border of two pages has one place': ('memory', 'if (__builtin_expect((ea & 4095u) + size > 4096u, 0)) lw_load_parts(', 'if (false) lw_load_parts('),
    'the second part of a load is one byte off': ('memory', 'ea + (uint32_t)left, size - left', 'ea + (uint32_t)left + 1u, size - left'),
    'a store over the border of two pages has one place': ('memory', 'if (__builtin_expect((ea & 4095u) + size > 4096u, 0)) for (', 'if (false) for ('),
    **{f'a native store of {bits} bits has no guard': ('native', f'ppu_fm_write{bits}(list_worker_guard(a), v)', f'ppu_fm_write{bits}(a, v)') for bits in (8, 16, 32, 64)},
    'a native store of a vector has no guard': ('native', 'vm_base + list_worker_guard(ea & ~0xFULL)', 'vm_base + (uint32_t)(ea & ~0xFULL)'),
    'the guard looks at another page': ('guard', 'list_worker_share(ea >> 12)', 'list_worker_share((ea >> 12) + 1u)'),
}


def check_pages(work):
    """Loads and stores of a copy over the border of two pages, and the guard of each store of native_bind_auto."""
    header = (SOURCES / 'list_worker_memory.h').read_text(encoding='utf-8')
    guard = (SOURCES / 'list_worker_guard.h').read_text(encoding='utf-8')
    source = NATIVE.read_text(encoding='utf-8')
    assert source.count('#ifdef MOTORSTORM_LIST_WORKER\n#include "motorstorm/list_worker_guard.h"') == 1
    start = source.index('struct Native {\n')
    texts = {'memory': header, 'guard': guard, 'native': source[start:source.index('\n};\n', start) + 4]}
    def passes(name, changed):
        folder = work / name
        (folder / 'motorstorm').mkdir(parents=True)
        (folder / 'ppu_recomp.h').write_text(HEADER, encoding='utf-8', newline='\n')
        (folder / 'motorstorm/list_worker_memory.h').write_text(changed['memory'], encoding='utf-8', newline='\n')
        (folder / 'motorstorm/list_worker_guard.h').write_text(changed['guard'], encoding='utf-8', newline='\n')
        (folder / 'native_memory.inc').write_text(changed['native'], encoding='utf-8', newline='\n')
        target, item = folder / 'pages.exe', folder / 'pages.obj'
        build_object(PAGES, item, folder)
        link([item], target, folder)
        done = subprocess.run([str(target)], capture_output=True, text=True, timeout=60)
        return done.returncode == 0 and 'pages: passed' in done.stdout, done.stdout
    good, log = passes('pages', texts)
    assert good, log
    for number, (name, (file, before, after)) in enumerate(PAGE_MUTANTS.items()):
        assert texts[file].count(before) == 1, f'{name}: {texts[file].count(before)} places'
        assert not passes(f'pages{number}', {**texts, file: texts[file].replace(before, after)})[0], f'mutant "{name}" passed'
    print(f'PASS pages: loads, stores and the guard of the native stores, {len(PAGE_MUTANTS)} mutants')


def ended(target):
    """The process ends while a copy runs: it waits for the helpers, or not."""
    code, _, log = run(target, {'MS_LIST_WORKER': '3', 'FIXTURE_EXIT': '1'})
    return code == 0 and '[fixture] the helpers are at rest' in log and 'helpers did not end' not in log, (code, log[-800:])


def gives_back(target, reference):
    """No IO mapping: the game's lists draw, and the address space of the copies is free again."""
    code, draws, log = run(target, {'MS_LIST_WORKER': '3', 'FIXTURE_NO_IO': '1'})
    return code == 0 and draws == reference and "no IO mapping, the game's lists stay" in log and '[fixture] the address space is free again' in log, log[-800:]


def check_game(work):
    (work / 'ppu_recomp.h').write_text(HEADER, encoding='utf-8', newline='\n')
    extension = '.obj' if os.name == 'nt' else '.o'
    objects = {}
    for name, source in (('game', GAME), ('unit', work / 'set/list_worker_units/ppu_recomp.cpp_000.cpp'),
                         ('copy', work / 'set/list_worker_code.cpp'), ('worker', WORKER)):
        objects[name] = work / (name + extension)
        build_object(source, objects[name], work)
    target = work / 'list_worker.exe'
    link(objects.values(), target, work)
    code, reference, log = run(target, {})
    assert code == 0 and '[listw]' not in log, (code, log)
    assert reference.count('\n') > 200 and reference.count('volumes left 0\n') == 4, reference[-400:]
    wrong = problem(target, reference, {})
    assert not wrong, wrong
    print(f'PASS game: {reference.count(chr(10))} lines are the same in {len(MODES)} modes')
    code, _, log = run(target, {'MS_LIST_WORKER': '1', 'FIXTURE_COUNT': '1'})
    assert code == 0 and '[listw] WRONG world: command word' in log and not re.search(r'world runs=\d+ wrong=0 ', log), log
    good, log = gives_back(target, reference)
    assert good, log
    code, draws, log = run(target, {'MS_LIST_WORKER': '3', 'FIXTURE_ERROR': '1'})
    assert code == 0 and draws == reference and '[listw] a copy of the world list stopped: ' in log, (code, log[-800:])
    good, log = ended(target)
    assert good, log
    for name, value in (('MS_LIST_WORKER', '5'), ('MS_LIST_WORKER', 'on'), ('MS_LIST_WORKER_THREADS', '0'), ('MS_LIST_WORKER_LISTS', '8')):
        code, _, log = run(target, {'MS_LIST_WORKER': '3', name: value})
        assert code, f'{name}={value} was accepted'
    print('PASS switch values, a wrong copy, an error in a copy, the end of the process, and no IO mapping')
    source = WORKER.read_text(encoding='utf-8')
    for number, (name, (before, after, environment)) in enumerate(MUTANTS.items()):
        assert source.count(before) == 1, f'{name}: {source.count(before)} places'
        changed = work / f'mutant{number}.cpp'
        changed.write_text(source.replace(before, after), encoding='utf-8', newline='\n')
        build_object(changed, objects['worker'], work)
        mutant = work / f'mutant{number}.exe'
        link(objects.values(), mutant, work)
        environment = dict(environment)
        survives = environment.pop('expect', '') == 'pass'
        if 'FIXTURE_EXIT' in environment:   # no draws here: only the end counts
            good, log = ended(mutant)
            wrong = None if good else log
        elif 'FIXTURE_NO_IO' in environment:
            good, log = gives_back(mutant, reference)
            wrong = None if good else log
        else:
            wrong = problem(mutant, reference, environment, 30 if survives else 10)
        assert survives == (wrong is None), f'mutant "{name}": {wrong}'
    print(f'PASS {len(MUTANTS)} mutants')


def check_lines():
    for file, lines in LINES.items():
        text = (ROOT / file).read_text(encoding='utf-8')
        for line in lines:
            assert text.count(line) == 1, f'{file}: {text.count(line)} times: {line}'
    names = {contract.symbol: contract.native for contract in binding.LIST_WORKER}
    assert names == {'func_006C379C': 'motorstorm_shadow_objects', 'func_006C6C5C': 'motorstorm_world_objects',
                     'func_0074ED74': 'motorstorm_occlusion_render'}, names
    worker = WORKER.read_text(encoding='utf-8')
    for symbol, native in names.items():
        assert f'0x{symbol[5:]}u' in worker and f'void {native}(ppu_context* ctx) {{' in worker, symbol
    print('PASS connection')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--generated', type=Path, help='lifted tree with a ppu folder: run the generator on it')
    args = parser.parse_args()
    check_lines()
    check_wrappers()
    with tempfile.TemporaryDirectory(prefix='list-worker-', ignore_cleanup_errors=True) as directory:
        work = Path(directory)
        check_generator(work)
        check_pages(work)
        check_game(work)
        if args.generated:
            units = args.generated / 'ppu' if (args.generated / 'ppu').is_dir() else args.generated
            done = subprocess.run([sys.executable, str(ROOT / 'scripts/gen_list_worker.py'), '--input', str(units),
                                   '--functions', str(SOURCES / 'list_worker_functions.txt'), '--output', str(work / 'real.cpp')],
                                  capture_output=True, text=True)
            assert done.returncode == 0, done.stdout + done.stderr
            print('PASS lifted tree:', done.stdout.strip())


if __name__ == '__main__':
    main()
