"""Link real owned-mode readers in isolated interpreter fixtures."""
from pathlib import Path

def write_owned_config(src: Path, out: Path):
    if not (src/'spu_native_owned.h').exists():
        return None, []
    channels=(src/'spu_channels.c').read_text(encoding='utf-8')
    readers=channels[channels.index('int spu_native_owned_enabled(void)'):channels.index('void spu_native_owned_interpret(')]
    config=out/'owned-config.c'
    # The admission gate calls the job dump probe. Compile the actual dump body in the same unit.
    dump=src/'spu_job_dump.inc';body='#include "spu_job_dump.inc"\n' if dump.exists() else ''
    config.write_text('#include "spu_native_owned.h"\n#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n#include <limits.h>\n'+readers+'\nvoid spu_native_owned_interpret(spu_context* c){(void)c;fputs("unexpected owned adapter\\n",stderr);abort();}\n'+'int g_spu_pm_svc_on=0;int spu_pm_svc_can_run(const spu_context* c,uint32_t pc){(void)c;(void)pc;fputs("unexpected policy service\\n",stderr);abort();}void spu_pm_svc_drain_done(spu_context* c,uint32_t r){(void)c;(void)r;fputs("unexpected policy service\\n",stderr);abort();}'+'\n'+body,encoding='utf-8')
    return config, [src/'spu_channels.c',src/'spu_native_owned.h',config,Path(__file__).resolve()]+([dump] if body else [])
