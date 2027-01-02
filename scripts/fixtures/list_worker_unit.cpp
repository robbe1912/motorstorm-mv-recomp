/* Authored code in the form of a lifted unit, for scripts/check_list_worker.py.
 * scripts/gen_list_worker.py makes the second copy from this text. */
#include "ppu_recomp.h"

static inline uint32_t unit_word(const uint8_t* bytes) {
    return static_cast<uint32_t>(bytes[0]) << 24 | bytes[1] << 16 | bytes[2] << 8 | bytes[3];
}
void func_006C379C(ppu_context* ctx) { motorstorm_shadow_objects(ctx); }
void func_006C6C5C(ppu_context* ctx) { motorstorm_world_objects(ctx); }
void func_0074ED74(ppu_context* ctx) { motorstorm_occlusion_render(ctx); }

/* PVSPPUThread::Wait(r3 thread): only the main thread may come here */
void func_0087D278(ppu_context* ctx) {
    g_active_ctx = ctx;   // as a call through a pointer does
    const uint32_t thread = static_cast<uint32_t>(ctx->gpr[3]);
    if (vm_read32(thread + 0x20) != 1) return;
    fixture_wait(thread);
    vm_write32(thread + 0x20, 0);
    vm_write32(thread + 0x38, 0);
    vm_write32(thread + 0x3C, 0);
}

/* emit(r3 method, r4 value) */
void func_007B0100(ppu_context* ctx) {
    vm_write64(ctx->gpr[1] - 0x10, ctx->gpr[31]);
    ctx->gpr[31] = vm_read32(0x10276F2C);
    vm_write32(ctx->gpr[31], 0x40000u | static_cast<uint32_t>(ctx->gpr[3]));
    vm_write32(ctx->gpr[31] + 4, ctx->gpr[4]);
    vm_write32(0x10276F2C, ctx->gpr[31] + 8);
    ctx->gpr[31] = vm_read64(ctx->gpr[1] - 0x10);
}

/* Technique::UnBind(r3 technique) */
void func_007BC87C(ppu_context* ctx) {
    g_active_ctx = ctx;
    vm_write32(ctx->gpr[3] + 0x108, 0);
    ctx->gpr[3] = 0x1F00;
    ctx->gpr[4] = 0;
    g_trampoline_fn = (void(*)(void*))func_007B0100; return;
}

/* bind(r3 system, r4 technique) */
void func_007B0300(ppu_context* ctx) {
    const uint32_t system = static_cast<uint32_t>(ctx->gpr[3]), technique = static_cast<uint32_t>(ctx->gpr[4]);
    const uint32_t bound = vm_read32(system + 0x24);
    if (bound == technique) return;
    if (bound) {
        ctx->gpr[3] = bound;
        func_007BC87C(ctx); DRAIN_TRAMPOLINE(ctx);
    }
    vm_write32(system + 0x24, technique);
    vm_write32(technique + 0x108, 1);
    vm_write32(technique + 0x1E0, vm_read32(technique + 0x1E0) + 1);
    ctx->gpr[3] = 0x1F00;
    ctx->gpr[4] = technique;
    func_007B0100(ctx); DRAIN_TRAMPOLINE(ctx);
    { uint64_t ea = technique + 0x10; memcpy(&ctx->vr[2], vm_base + (uint32_t)ea, 16); }
    { uint64_t ea = ctx->gpr[1] - 0x40; memcpy(vm_base + (uint32_t)ea, &ctx->vr[2], 16); }
    for (uint32_t p = 0; p < 4; p++) {
        ctx->gpr[3] = 0x1F10 + 4 * p;
        ctx->gpr[4] = p & 1 ? vm_read32(ctx->gpr[1] - 0x40 + 4 * p) : unit_word(&ctx->vr[2].bytes[4 * p]);
        func_007B0100(ctx); DRAIN_TRAMPOLINE(ctx);
    }
}

/* cull(r3 system, r4 face) */
void func_007B0400(ppu_context* ctx) {
    if (vm_read32(ctx->gpr[3] + 0x360) == static_cast<uint32_t>(ctx->gpr[4])) return;
    vm_write32(ctx->gpr[3] + 0x360, ctx->gpr[4]);
    ctx->gpr[3] = 0x1830;
    func_007B0100(ctx); DRAIN_TRAMPOLINE(ctx);
}

/* draw(r3 system, r4 object) */
void func_007B0000(ppu_context* ctx) {
    const uint32_t system = static_cast<uint32_t>(ctx->gpr[3]), object = static_cast<uint32_t>(ctx->gpr[4]);
    const uint32_t kind = vm_read32(object + 16), late = vm_read32(object + 20), stream = vm_read32(object + 4);
    if (kind == 1) fixture_hold();
    if (kind == 4) fixture_error();
    ctx->gpr[4] = vm_read32(object);
    func_007B0300(ctx); DRAIN_TRAMPOLINE(ctx);
    if (vm_read32(system + 0x2C4) != stream) {
        vm_write32(system + 0x2C4, stream);
        ctx->gpr[3] = 0x1680;
        ctx->gpr[4] = stream;
        func_007B0100(ctx); DRAIN_TRAMPOLINE(ctx);
    }
    ctx->gpr[3] = system;
    ctx->gpr[4] = vm_read32(object + 8);
    func_007B0400(ctx); DRAIN_TRAMPOLINE(ctx);
    if (late) {
        ctx->gpr[3] = 0x1F20;
        ctx->gpr[4] = vm_read32(late + 0x10);
        func_007B0100(ctx); DRAIN_TRAMPOLINE(ctx);
    }
    if (vm_read32(object + 12)) {
        const uint32_t count = vm_read32(0x101A9260 + 0x5A4), entry = 0x101A9264 + 12 * count;
        vm_write32(entry, object);
        vm_write32(entry + 4, stream);
        vm_write32(entry + 8, count);
        vm_write32(0x101A9260 + 0x5A4, count + 1);
    }
    if (kind == 2) { func_00A00000(ctx); DRAIN_TRAMPOLINE(ctx); }
    if (kind == 3) {
        ctx->gpr[3] = 0x1F30;
        ctx->gpr[4] = fixture_count();
        func_007B0100(ctx); DRAIN_TRAMPOLINE(ctx);
    }
    ctx->gpr[3] = 0x1814;
    ctx->gpr[4] = object;
    g_trampoline_fn = (void(*)(void*))func_007B0100; return;
}

void game_original_shadow_objects(ppu_context* ctx) {
    const uint32_t scene = static_cast<uint32_t>(ctx->gpr[3]), list = vm_read32(vm_read32(scene + 0x58) + 0x28);
    ctx->gpr[3] = vm_read32(vm_read32(scene + 0x58));
    func_0087D278(ctx); DRAIN_TRAMPOLINE(ctx);
    for (uint32_t i = 0; i < vm_read32(list + 0x10); i++) {
        ctx->gpr[3] = vm_read32(scene + 4);
        ctx->gpr[4] = vm_read32(list + 0x20 + 4 * i);
        func_007B0000(ctx); DRAIN_TRAMPOLINE(ctx);
    }
}

void game_original_world_objects(ppu_context* ctx) {
    const uint32_t scene = static_cast<uint32_t>(ctx->gpr[3]), list = vm_read32(vm_read32(scene + 0x58) + 0x28);
    ctx->gpr[3] = vm_read32(vm_read32(scene + 0x58));
    func_0087D278(ctx); DRAIN_TRAMPOLINE(ctx);
    for (uint32_t i = 0; i < vm_read32(list + 0x10); i++) {
        ctx->gpr[3] = vm_read32(scene + 4);
        ctx->gpr[4] = vm_read32(list + 0x20 + 4 * i);
        ctx->ctr = 0x007B0000;
        ps3_indirect_call(ctx); DRAIN_TRAMPOLINE(ctx);
    }
}

void game_original_occlusion_render(ppu_context* ctx) {
    const uint32_t system = vm_read32(ctx->gpr[4] + 8), count = vm_read32(0x101A9260 + 0x5A4);
    if (vm_read32(system + 0x398) != 4) {
        ctx->gpr[3] = 0x1348;
        ctx->gpr[4] = 4;
        func_007B0100(ctx); DRAIN_TRAMPOLINE(ctx);
    }
    vm_write32(system + 0x398, 4);
    vm_write32(system + 0x39C, 0);
    for (uint32_t i = 0; i < count; i++) {
        ctx->gpr[3] = system;
        ctx->gpr[4] = 0x31007000;
        func_007B0300(ctx); DRAIN_TRAMPOLINE(ctx);
        ctx->gpr[3] = system;
        ctx->gpr[4] = 0x404;
        func_007B0400(ctx); DRAIN_TRAMPOLINE(ctx);
        for (uint32_t w = 0; w < 2; w++) {
            ctx->gpr[3] = 0x1F40 + 4 * w;
            ctx->gpr[4] = vm_read32(0x101A9264 + 12 * i + 4 * w);
            func_007B0100(ctx); DRAIN_TRAMPOLINE(ctx);
        }
        ctx->gpr[3] = 0x1814;
        ctx->gpr[4] = i;
        func_007B0100(ctx); DRAIN_TRAMPOLINE(ctx);
    }
    vm_write32(0x101A9260 + 0x5A4, 0);
}

/* A function that is not in the set of the copy. */
void func_00A00000(ppu_context* ctx) {
    ctx->gpr[3] = 0x1F34;
    ctx->gpr[4] = 0xA0;
    func_007B0100(ctx); DRAIN_TRAMPOLINE(ctx);
}

/* The main thread sets a parameter: Technique r3, value r4. A guard line of the set. */
void func_007C0000(ppu_context* ctx) {
    vm_write32(ctx->gpr[1] - 8, ctx->gpr[4]);
    vm_write32(ctx->gpr[3] + 0x10, vm_read32(ctx->gpr[1] - 8));
}
