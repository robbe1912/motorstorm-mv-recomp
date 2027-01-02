"""Regenerate smaa_hlsl.h: SMAA.hlsl without its comments, as the C string that rsx_post_aa.inc compiles.

    python third_party/smaa/gen_smaa_hlsl.py            writes the header
    python third_party/smaa/gen_smaa_hlsl.py --check    fails when it is not the one of SMAA.hlsl"""
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
HEADER = """/* SMAA.hlsl without its comments, made by gen_smaa_hlsl.py. Do not edit.
 * Copyright (C) 2013 Jorge Jimenez, Jose I. Echevarria, Belen Masia, Fernando Navarro and Diego Gutierrez.
 * MIT License: LICENSE.txt beside this file. */
"""


def text():
    source = (HERE / 'SMAA.hlsl').read_text(encoding='utf-8')
    assert '"' not in re.sub(r'/\*.*?\*/|//[^\n]*', '', source, flags=re.S), 'a string in the shader'
    source = re.sub(r'/\*.*?\*/', ' ', source, flags=re.S)
    lines = [re.sub(r'//.*', '', line).rstrip() for line in source.splitlines()]
    return HEADER + ''.join('"%s\\n"\n' % line.replace('\\', '\\\\') for line in lines if line.strip())


def main():
    target = HERE / 'smaa_hlsl.h'
    if '--check' in sys.argv[1:]:
        if target.read_text(encoding='utf-8') != text():
            sys.exit('smaa_hlsl.h is not the one of SMAA.hlsl: run gen_smaa_hlsl.py')
        return
    target.write_text(text(), encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main()
