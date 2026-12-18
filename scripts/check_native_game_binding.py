"""Authored binding fixtures; never load original game inputs in CI."""
import hashlib
import json
from dataclasses import replace
import os
import shutil
import subprocess
from pathlib import Path
import tempfile
from native_game_binding import Contract, definition, digest, prepare, transform

ROOT = Path(__file__).resolve().parents[1]


def rejects(action, text):
    try:
        action()
    except ValueError as error:
        assert text in str(error), str(error)
    else:
        raise AssertionError('Expected rejection: '+text)


def main():
    out = ROOT/'build/self-tests/native-game-binding'
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as temporary:
        base = Path(temporary)
        source = base/'input'
        (source/'ppu').mkdir(parents=True)
        (source/'ppu/ppu_recomp.h').write_text('// Authored context and declaration fixture\nstruct ppu_context { int value; };\nvoid func_006BEAE0(ppu_context*);\n')
        # Braces inside comments/strings must not terminate the reference body.
        body = b'void func_006BEAE0(ppu_context* ctx) { /* } */ if(ctx) { const char* s="}"; ++ctx->value; } }'
        code = b'#include "ppu_recomp.h"\n'+body+b'\nvoid direct(ppu_context* ctx) { func_006BEAE0(ctx); }\nauto table_entry = &func_006BEAE0;\n'
        tu = source/'ppu/authored.cpp'
        tu.write_bytes(code)
        (source/'ppu/other.cpp').write_text('// Unrelated source\n')
        elf = base/'authored-input'
        elf.write_bytes(b'Authored identity fixture; not a game executable')
        contract = Contract(digest(elf), hashlib.sha256(body).hexdigest())
        output, manifest = base/'copy', base/'binding.json'
        result = prepare(source, output, elf, manifest, contract)
        changed = Path(result['copied_tu']).read_bytes()
        assert tu.read_bytes() == code
        assert (output/'ppu/other.cpp').read_bytes() == (source/'ppu/other.cpp').read_bytes()
        assert b'void game_original_scene_list_evaluate(ppu_context* ctx)' in changed
        assert b'void direct(ppu_context* ctx) { func_006BEAE0(ctx); }' in changed
        assert b'auto table_entry = &func_006BEAE0;' in changed
        assert b'void func_006BEAE0(ppu_context* ctx) { motorstorm_scene_evaluate(ctx); }' in changed
        harness = base/'caller.cpp'
        harness.write_text('#include "ppu_recomp.h"\nvoid direct(ppu_context*);\nextern void (*table_entry)(ppu_context*);\nvoid game_original_scene_list_evaluate(ppu_context*);\nvoid motorstorm_scene_evaluate(ppu_context* ctx) { ctx->value=20; }\nint main() {\n ppu_context ctx{0};direct(&ctx);if(ctx.value!=20)return 1;\n ctx.value=0;table_entry(&ctx);if(ctx.value!=20)return 2;\n game_original_scene_list_evaluate(&ctx);return ctx.value==21?0:3;\n}\n')
        compiler = os.environ.get('MV_CLANG') or os.environ.get('CXX') or shutil.which('clang-cl' if os.name=='nt' else 'c++')
        assert compiler, 'Set MV_CLANG/CXX for the native caller fixture'
        exe = base/('caller.exe' if os.name=='nt' else 'caller')
        command = [compiler, str(output/'ppu/authored.cpp'),str(harness)]
        command += ['/nologo','/std:c++17','/O2','/UNDEBUG','/I'+str(output/'ppu'),'/Fo'+str(base)+os.sep,'/Fe'+str(exe)] if os.name=='nt' else ['-std=c++17','-O2','-UNDEBUG','-I'+str(output/'ppu'),'-o',str(exe)]
        built = subprocess.run(command,cwd=base,capture_output=True,text=True)
        (out/'caller-build.log').write_text(built.stdout+built.stderr)
        assert built.returncode==0, built.stdout+built.stderr
        ran = subprocess.run([str(exe)],capture_output=True,text=True)
        assert ran.returncode==0, 'Direct/table/reference caller fixture failed: '+str(ran.returncode)
        mutant = base/'bad-caller.cpp'
        forward = b'{ motorstorm_scene_evaluate(ctx); }'
        assert changed.count(forward)==1
        mutant.write_bytes(changed.replace(forward,b'{ game_original_scene_list_evaluate(ctx); }'))
        bad_exe = base/('bad-caller.exe' if os.name=='nt' else 'bad-caller')
        bad_command = list(command)
        bad_command[1] = str(mutant)
        if os.name=='nt':
            bad_command[-1] = '/Fe'+str(bad_exe)
        else:
            bad_command[-1] = str(bad_exe)
        built = subprocess.run(bad_command,cwd=base,capture_output=True,text=True)
        (out/'caller-mutant-build.log').write_text(built.stdout+built.stderr)
        assert built.returncode==0, built.stdout+built.stderr
        assert subprocess.run([str(bad_exe)]).returncode==1, 'Wrong direct-call binding must fail the independent caller oracle'
        stamp = Path(result['copied_tu']).stat().st_mtime_ns
        prepare(source, output, elf, manifest, contract)
        assert Path(result['copied_tu']).stat().st_mtime_ns == stamp
        rejects(lambda: transform(code.replace(b'if(ctx)', b'if(!ctx)'), contract), 'body identity')
        rejects(lambda: transform(code+body, contract), 'one definition')
        rejects(lambda: definition(b'void func_006BEAE0(ppu_context* ctx) {', contract.symbol), 'Unterminated')
        rejects(lambda: prepare(source, source/'bad', elf, manifest, contract), 'separate')
        wrong = base/'wrong-input'
        wrong.write_text('wrong identity')
        rejects(lambda: prepare(source, base/'wrong-copy', wrong, manifest, contract), 'ELF identity')
        assert not (base/'wrong-copy').exists()
        (output/'ppu/other.cpp').write_text('Changed private copy')
        rejects(lambda: prepare(source, output, elf, manifest, contract), 'changed or stale')
        (output/'ppu/other.cpp').write_bytes((source/'ppu/other.cpp').read_bytes())
        # A junction inside an existing copy must never redirect a write into inputs.
        redirected = base/'redirected'
        redirected.mkdir()
        link = redirected/'ppu'
        if os.name == 'nt':
            from _winapi import CreateJunction
            CreateJunction(str(source/'ppu'), str(link))
        else:
            link.symlink_to(source/'ppu', target_is_directory=True)
        try:
            rejects(lambda: prepare(source, redirected, elf, manifest, contract), 'reparse point')
            assert tu.read_bytes() == code
        finally:
            if link.is_symlink():
                link.unlink()
            else:
                link.rmdir()
        # Independent bindings may be enabled/disabled without stale native
        # entries or rebuilding an unrelated copied TU.
        second_body=b'void func_00111110(ppu_context* ctx) { ctx->value+=2; }'
        second=Contract(contract.elf_sha256,hashlib.sha256(second_body).hexdigest(),
                        'func_00111110','original_second','native_second')
        header=source/'ppu/ppu_recomp.h'
        header.write_text(header.read_text()+'void func_00111110(ppu_context*);\n')
        second_code=b'#include "ppu_recomp.h"\n'+second_body+b'\nauto second_table=&func_00111110;\n'
        (source/'ppu/second.cpp').write_bytes(second_code)
        multi=base/'multi'
        catalog=(contract,second)
        result=prepare(source,multi,elf,base/'multi.json',contracts=catalog)
        assert [b['symbol'] for b in result['bindings']]==[c.symbol for c in catalog]
        first_stamp=(multi/'ppu/authored.cpp').stat().st_mtime_ns
        second_stamp=(multi/'ppu/second.cpp').stat().st_mtime_ns
        caller=base/'multi-caller.cpp'
        caller.write_text('#include "ppu_recomp.h"\nvoid original_second(ppu_context*);\n'
            'void game_original_scene_list_evaluate(ppu_context*);\n'
            'void motorstorm_scene_evaluate(ppu_context* c){c->value=20;}\n'
            'void native_second(ppu_context* c){c->value=40;}\n'
            'int main(){ppu_context c{};func_006BEAE0(&c);if(c.value!=20)return 1;'
            'func_00111110(&c);if(c.value!=40)return 2;original_second(&c);'
            'game_original_scene_list_evaluate(&c);return c.value==43?0:3;}\n')
        multi_exe=base/('multi-fixture.exe' if os.name=='nt' else 'multi-fixture')
        command=[compiler,str(multi/'ppu/authored.cpp'),str(multi/'ppu/second.cpp'),str(caller)]
        command += ['/nologo','/std:c++17','/O2','/UNDEBUG','/I'+str(multi/'ppu'),'/Fo'+str(base)+os.sep,'/Fe'+str(multi_exe)] if os.name=='nt' else ['-std=c++17','-O2','-UNDEBUG','-I'+str(multi/'ppu'),'-o',str(multi_exe)]
        built=subprocess.run(command,cwd=base,capture_output=True,text=True)
        (out/'multi-build.log').write_text(built.stdout+built.stderr)
        assert built.returncode==0,built.stdout+built.stderr
        assert subprocess.run([str(multi_exe)]).returncode==0,'Both direct bindings and references must execute'
        prepare(source,multi,elf,base/'multi.json',contracts=catalog)
        assert (multi/'ppu/second.cpp').stat().st_mtime_ns==second_stamp
        prepare(source,multi,elf,base/'multi.json',contracts=(contract,),known_contracts=catalog)
        assert (multi/'ppu/second.cpp').read_bytes()==second_code
        assert (multi/'ppu/authored.cpp').stat().st_mtime_ns==first_stamp
        result=prepare(source,multi,elf,base/'multi.json',contracts=(second,),known_contracts=catalog)
        assert (multi/'ppu/authored.cpp').read_bytes()==code
        assert result['symbol']==second.symbol
        (multi/'ppu/second.cpp').write_bytes(b'// Unknown change\n'+(multi/'ppu/second.cpp').read_bytes())
        rejects(lambda:prepare(source,multi,elf,base/'multi.json',contracts=catalog),'changed or stale')
        assert (multi/'ppu/authored.cpp').read_bytes()==code,'Rejected copy must not partially enable another binding'
        assert tu.read_bytes()==code
        # Both queue candidates are in the same generated translation unit.
        # Toggle each combination without accepting unknown edits or touching inputs.
        (source/'ppu/second.cpp').unlink()
        same_code = code + b'\n' + second_body + b'\nauto second_table=&func_00111110;\n'
        tu.write_bytes(same_code)
        same = base/'same'
        both = prepare(source,same,elf,base/'same.json',contracts=catalog)
        combined = (same/'ppu/authored.cpp').read_bytes()
        assert len(both['bindings']) == 2 and len({b['copied_tu_sha256'] for b in both['bindings']}) == 1
        command=[compiler,str(same/'ppu/authored.cpp'),str(caller)]
        command += ['/nologo','/std:c++17','/O2','/UNDEBUG','/I'+str(same/'ppu'),'/Fo'+str(base)+os.sep,'/Fe'+str(multi_exe)] if os.name=='nt' else ['-std=c++17','-O2','-UNDEBUG','-I'+str(same/'ppu'),'-o',str(multi_exe)]
        built=subprocess.run(command,cwd=base,capture_output=True,text=True)
        assert built.returncode==0,built.stdout+built.stderr
        assert subprocess.run([str(multi_exe)]).returncode==0
        prepare(source,same,elf,base/'same.json',contracts=(contract,),known_contracts=catalog)
        assert b'original_second' not in (same/'ppu/authored.cpp').read_bytes()
        prepare(source,same,elf,base/'same.json',contracts=(second,),known_contracts=catalog)
        assert b'game_original_scene_list_evaluate' not in (same/'ppu/authored.cpp').read_bytes()
        prepare(source,same,elf,base/'same.json',contracts=catalog)
        assert (same/'ppu/authored.cpp').read_bytes()==combined and tu.read_bytes()==same_code
        # A legacy byte-observer recipe is an alternative for the same symbol.
        observer = replace(contract, byte_observer='authored_read8')
        variants = (contract, observer, second)
        alternative = base/'alternative'
        prepare(source, alternative, elf, base/'alternative.json',
                contracts=(observer, second), known_contracts=variants)
        observed = (alternative/'ppu/authored.cpp').read_bytes()
        assert b'authored_read8' in observed and b'original_second' in observed
        prepare(source, alternative, elf, base/'alternative.json',
                contracts=(contract, second), known_contracts=variants)
        assert (alternative/'ppu/authored.cpp').read_bytes() == combined
        prepare(source, alternative, elf, base/'alternative.json',
                contracts=(second,), known_contracts=variants)
        restored = (alternative/'ppu/authored.cpp').read_bytes()
        assert b'authored_read8' not in restored
        assert b'game_original_scene_list_evaluate' not in restored
        reversed_result=prepare(source,same,elf,base/'same.json',contracts=(second,contract),known_contracts=catalog)
        assert [item['symbol'] for item in reversed_result['bindings']]==[second.symbol,contract.symbol]
        tu.write_bytes(same_code.replace(b'ctx->value+=2',b'ctx->value+=3'))
        rejects(lambda:prepare(source,same,elf,base/'same.json',contracts=catalog),'body identity')
        assert (same/'ppu/authored.cpp').read_bytes()==combined, 'failed validation must not write the copy'
        tu.write_bytes(same_code)
        (same/'ppu/authored.cpp').write_bytes(combined+b'// unauthorized\n')
        rejects(lambda:prepare(source,same,elf,base/'same.json',contracts=(contract,),known_contracts=catalog),'changed or stale')
        assert tu.read_bytes()==same_code
        # The actual CMake consumer must replace a shared TU exactly once.
        cmake = (Path(__file__).resolve().parents[1]/'src/motorstorm/native_world.cmake').read_text()
        start = cmake.index('    foreach(number RANGE 0 ${last})')
        prefix = cmake.rfind('    set(replaced_originals)', 0, start)
        if prefix != -1:
            start = prefix
        end = cmake.index('    set(RECOMP_SOURCES', start)
        replacement = cmake[start:end]
        entries = [{'original_tu': 'original.cpp', 'copied_tu': 'copied.cpp',
                    'context': 'ppu_context'}] * 2
        script = base/'source-replacement.cmake'
        script.write_text('cmake_minimum_required(VERSION 3.20)\nset(last 1)\n'
            + 'set(binding [==[' + json.dumps({'bindings': entries}) + ']==])\n'
            + 'foreach(pass RANGE 1 2)\nset(RECOMP_SOURCES keep.cpp original.cpp)\n'
            + replacement
            + 'if(NOT RECOMP_SOURCES STREQUAL "keep.cpp;copied.cpp")\n'
            + 'message(FATAL_ERROR "shared TU replacement lost or duplicated a source")\n'
            + 'endif()\nendforeach()\n', encoding='utf-8')
        configured = subprocess.run(['cmake', '-P', str(script)], capture_output=True, text=True)
        assert configured.returncode == 0, configured.stdout + configured.stderr
        whole_cmake = (Path(__file__).resolve().parents[1] / 'src/motorstorm/native_world.cmake').read_text()
        option_start = whole_cmake.index('    set(binding_options)')
        option_end = whole_cmake.index('    execute_process(', option_start)
        option_block = whole_cmake[option_start:option_end]
        for world, menu, expected in ((0, 1, '--without-world-transforms;--menu-boot'),
                                      (1, 1, '--menu-boot'), (1, 0, '')):
            option_script = base / 'menu-options.cmake'
            option_script.write_text(
                f'set(PORT_NATIVE_WORLD_TRANSFORMS {world})\n'
                f'set(PORT_NATIVE_MENU_BOOT {menu})\n' + option_block
                + f'if(NOT "${{binding_options}}" STREQUAL "{expected}")\n'
                + ' message(FATAL_ERROR "Menu boot changed the world binding selection")\nendif()\n')
            options = subprocess.run(['cmake', '-P', str(option_script)], capture_output=True, text=True)
            assert options.returncode == 0, options.stdout + options.stderr
        # A second SPU tree: the spu directory of the first tree is not an input of that build.
        (source/'spu').mkdir()
        (source/'spu'/'spu_recomp.c').write_text('int first_tree_image;\n')
        second = base/'second'
        (second/'spu').mkdir(parents=True)
        (second/'spu'/'spu_recomp.c').write_text('int second_tree_image;\n')
        prepare(source, base/'split', elf, base/'split.json', contract, spu_generated=second)
        assert (base/'split'/'spu'/'spu_recomp.c').read_text() == 'int second_tree_image;\n'
        rejects(lambda: prepare(source, base/'split', elf, base/'split.json', contract), 'changed or stale')
        prepare(source, base/'split', elf, base/'split.json', contract, spu_generated=second)
        # The same root for both trees is one input.
        prepare(source, base/'one-root', elf, base/'one-root.json', contract, spu_generated=source/'spu'/'..')
        assert (base/'one-root'/'spu'/'spu_recomp.c').read_text() == 'int first_tree_image;\n'

    # Exercise the actual CLI selection, including the derived reset used by live callers.
    import native_game_binding as binding
    from unittest.mock import patch
    import sys
    arguments = ['native_game_binding', '--generated', 'input', '--output', 'output',
                 '--elf', 'original.elf', '--manifest', 'manifest.json',
                 '--without-world-transforms', '--queue-call-observation']
    with patch.object(sys, 'argv', arguments):
        with patch.object(binding, 'prepare', return_value={'bindings': []}) as prepared:
            binding.main()
    selected = prepared.call_args.kwargs['contracts']
    assert {entry.symbol for entry in selected} == {
        'func_00C5BF38', 'func_00C5D4C0', 'func_00C5D1C0', 'func_00C5C6A0'}

    program_entry_audit()

    combination_round_trip()

    scan_equivalence()

    print('PASS native binding: exact identities, direct/table callers, unchanged originals, stable copy, duplicate/stale/junction rejection, literal scans equal the regex scans, program entry after the last contract')


def program_entry_audit():
    """The configure runs scripts/native_game_binding.py as a program, so a
    contract or an observer list that stands after the program entry is not
    bound (build 10: three observers after the entry, undefined originals at
    the link). The entry line must come after the last line that defines a
    Contract or a list of contracts. Mutants: the entry moved before that last
    line, and no entry."""
    import re
    source = (ROOT/'scripts/native_game_binding.py').read_text(encoding='utf-8')

    def defines(row):
        return 'Contract(' in row or re.match(r'[A-Z][A-Z_0-9]*\s*(?:\+=|=\s*\()', row)

    def last_row(rows):
        return max(i for i, row in enumerate(rows) if defines(row))

    def entry_after_last(text):
        rows = text.splitlines()
        entry = [i for i, row in enumerate(rows) if row.startswith("if __name__ == '__main__':")]
        assert len(entry) == 1, 'one program entry expected in native_game_binding.py, found %d' % len(entry)
        last = last_row(rows)
        assert entry[0] > last, ('the program entry of native_game_binding.py (line %d) stands before a contract '
                                 'or an observer list (line %d): the configure binds without it' % (entry[0] + 1, last + 1))

    entry_after_last(source)
    entry = "if __name__ == '__main__':\n    main()\n"
    without = source.replace(entry, '')
    assert without != source and "if __name__" not in without, 'the program entry text changed'
    rows = without.splitlines(keepends=True)
    rows.insert(last_row(rows), entry + '\n')
    for name, mutant in (('entry-before-the-last-contract', ''.join(rows)), ('entry-missing', without)):
        try:
            entry_after_last(mutant)
        except AssertionError as error:
            print('mutant %s: %s' % (name, str(error)[:120]))
            continue
        raise AssertionError('mutant survived: ' + name)


def combination_round_trip():
    """Several functions in one translation unit: the prepared copy may hold
    the wanted text, the original, or the text of the manifest of the run
    before, so a feature switch builds on the same copy. The walk applies one
    recipe per selected function in a fixed order. Sixty-four functions pass,
    sixty-five fail."""
    code = (b'#include "ppu_recomp.h"\n'
            b'void func_A(ppu_context* ctx) { ++ctx->value; }\n'
            b'void func_B(ppu_context* ctx) { ctx->value += 2; }\n'
            b'void func_C(ppu_context* ctx) { ctx->value += 3; }\n'
            b'void direct(ppu_context* ctx) { func_A(ctx); func_B(ctx); func_C(ctx); }\n')
    header = b'struct ppu_context { int value; };\nvoid func_A(ppu_context*);\nvoid func_B(ppu_context*);\nvoid func_C(ppu_context*);\n'
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        source, elf = base/'input', base/'authored-input'
        (source/'ppu').mkdir(parents=True)
        (source/'ppu/ppu_recomp.h').write_bytes(header)
        (source/'ppu/authored.cpp').write_bytes(code)
        elf.write_bytes(b'Authored identity fixture; not a game executable')

        def contract(name, native):
            start = code.index(('void '+name+'(ppu_context* ctx) {').encode())
            return Contract(digest(elf), hashlib.sha256(code[start:code.index(b'}', start)+1]).hexdigest(),
                            name, 'game_original_'+name[-1].lower(), native)

        a, b, c = contract('func_A', 'motorstorm_a'), contract('func_B', 'motorstorm_b'), contract('func_C', 'motorstorm_c')
        a2 = replace(a, native='motorstorm_a2')
        known = (a, a2, b, c)
        out, manifest = base/'copy', base/'binding.json'
        marks = (b'motorstorm_a(', b'motorstorm_a2(', b'motorstorm_b(', b'motorstorm_c(',
                 b'game_original_a(', b'game_original_b(', b'game_original_c(')

        def prepare_copy(selected):
            result = prepare(source, out, elf, manifest, contracts=selected, known_contracts=known)
            text = (out/'ppu/authored.cpp').read_bytes()
            return len(result['bindings']), ''.join('1' if mark in text else '0' for mark in marks)

        def rejects_copy(selected):
            rejects(lambda: prepare(source, out, elf, manifest, contracts=selected, known_contracts=known),
                    'changed or stale')

        for names, wanted in (((a, b, c), (3, '1011111')), ((a2, b, c), (3, '0111111')),
                              ((a, b, c), (3, '1011111')), ((a,), (1, '1000100')), ((b, c), (2, '0011011')),
                              ((c,), (1, '0001001')), ((a, b, c), (3, '1011111'))):
            got = prepare_copy(names)
            assert got == wanted, (names, got, wanted)
        (out/'ppu/authored.cpp').write_bytes((out/'ppu/authored.cpp').read_bytes()+b'// an edit\n')
        rejects_copy((a, b, c))
        # Sixty-four functions in one unit pass; sixty-five fail.
        lines = [header]+[('void func_%02d(ppu_context* ctx) { ++ctx->value; }\n' % i).encode() for i in range(65)]
        (source/'ppu/authored.cpp').write_bytes(b''.join(lines))
        many = tuple(Contract(digest(elf), hashlib.sha256(('void func_%02d(ppu_context* ctx) { ++ctx->value; }' % i).encode()).hexdigest(),
                              'func_%02d' % i, 'game_original_%02d' % i, 'motorstorm_%02d' % i) for i in range(65))
        assert len(prepare(source, base/'many', elf, base/'many.json', contracts=many[:64])['bindings']) == 64
        rejects(lambda: prepare(source, base/'many', elf, base/'many.json', contracts=many), 'Too many bindings')
        # The text of another selection is accepted only when the manifest of
        # the run before records it. A copy that holds a selection that this
        # manifest does not record is rejected and stays as it is.
        solo = base/'solo'
        prepare(source, solo, elf, base/'solo.json', contracts=many[:1])
        (base/'many/ppu/authored.cpp').write_bytes((solo/'ppu/authored.cpp').read_bytes())
        rejects(lambda: prepare(source, base/'many', elf, base/'many.json', contracts=many[:2]), 'changed or stale')
        assert (base/'many/ppu/authored.cpp').read_bytes() == (solo/'ppu/authored.cpp').read_bytes(), \
            'failed validation must not write the copy'
    print('combination round trip: 7 builds on one copy, an edit and an unrecorded selection rejected, 64 pass, 65 rejected')


def scan_equivalence():
    """The literal-search scans (#367) give the same matches as the full regex
    scans they replace: word boundaries, every bytes \\s, `avoid`, longer
    names, non-ASCII neighbours, several and nested candidates."""
    import random
    import re
    import native_game_binding as binding

    def regex_definitions(source, symbol, context):
        pattern = (rb'\bvoid\s+(?P<symbol>' + re.escape(symbol.encode()) + rb')\s*\(\s*'
                   + re.escape(context.encode()) + rb'\s*\*\s*ctx\s*\)\s*\{')
        return [(m.start(), m.end(), m.start('symbol')) for m in re.finditer(pattern, source)]

    def regex_word(source, word):
        return bool(re.search(rb'\b' + word + rb'\b', source))

    atoms = [b'void', b' ', b'\t', b'\r\n', b'\n', b'\x0b', b'\x0c', b'func_A', b'func_AB', b'xfunc_A',
             b'(', b')', b'*', b'ctx', b'{', b'ppu_context', b'spu_context', b'avoid', b'_', b'1',
             b'game_original_a', b'game_original_ab', b'\x80', b'\xe9', b'voidvoid', b'/*', b'*/']
    fixed = [b'void func_A(ppu_context* ctx) {', b'avoid func_A(ppu_context* ctx) {',
             b'void\x0bfunc_A(ppu_context*ctx){', b'void func_AB(ppu_context* ctx) {',
             b'\xe9void func_A(ppu_context* ctx) {', b'_void func_A(ppu_context* ctx) {',
             b'void  void func_A(ppu_context* ctx) { void func_A(ppu_context* ctx) {']
    generator = random.Random(367)
    cases = fixed + [b''.join(generator.choice(atoms) for _ in range(generator.randint(0, 24)))
                     for _ in range(20000)]
    for source in cases:
        for symbol, context in (('func_A', 'ppu_context'), ('func_AB', 'spu_context')):
            found = [(m.start(), m.end(), m.start('symbol'))
                     for m in binding._definitions(source, symbol, context)]
            assert found == regex_definitions(source, symbol, context), (source, symbol)
        for word in (b'game_original_a', b'func_A', b'ctx'):
            assert binding._has_word(source, word) == regex_word(source, word), (source, word)
    assert len(binding._definitions(fixed[0], 'func_A', 'ppu_context')) == 1
    assert not binding._definitions(fixed[1], 'func_A', 'ppu_context')
    assert len(binding._definitions(fixed[6], 'func_A', 'ppu_context')) == 2


if __name__ == '__main__':
    main()
