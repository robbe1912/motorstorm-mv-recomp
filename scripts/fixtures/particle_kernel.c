/* Checks the native particle kernel on kernel pair files (plain data, no SPU runtime).

   A pair record holds the SPU registers and the local store at the entry of a lifted function and
   at its return address. scripts/fixtures/particle_kernel_harness.c writes the files. The kernel
   starts at the entry address of the record. Its result must equal the return state of the record
   in all 128 registers and in the whole local store (262144 bytes).

   Usage: native_particle_kernel.exe <pairs file>...
*/
#include "particle_kernel.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define LS_SIZE MOTORSTORM_PARTICLE_LS_SIZE
typedef struct { char magic[4]; unsigned entry, ret, seq, index, r0, r1, pad; } Head; /* 32 bytes */
#define BODY (2048u + 2048u + 2u * LS_SIZE)
#define RECORD (sizeof(Head) + BODY)

static u128 regs[128]; /* the registers of a kernel run */
static unsigned char ls[LS_SIZE];

/* The whole file, or NULL. */
static unsigned char* read_file(const char* path, size_t* size) {
    FILE* f = fopen(path, "rb");
    long n;
    unsigned char* data = NULL;
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    n = ftell(f);
    fseek(f, 0, SEEK_SET);
    *size = n > 0 ? (size_t)n : 0;
    if (n > 0) {
        data = (unsigned char*)malloc((size_t)n);
        if (fread(data, 1, (size_t)n, f) != (size_t)n) {
            free(data);
            data = NULL;
        }
    }
    fclose(f);
    return data;
}

static void report(const char* name, unsigned index, const Head* h, const MotorstormParticleState* s, int done) {
    unsigned w;
    uint32_t address;
    if (!done) {
        printf("BAIL %s[%u] entry %05X ret %05X: the kernel stopped at %05X\n", name, index, h->entry, h->ret,
               s->bail_pc);
        return;
    }
    if ((s->pc & 0x3ffffu) != (h->ret & 0x3ffffu)) {
        printf("DIFF %s[%u] entry %05X: return address %05X, expected %05X\n", name, index, h->entry, s->pc, h->ret);
        return;
    }
    for (w = 0; w < 512; ++w) {
        const uint32_t a = ((const uint32_t*)s->gpr)[w];
        const uint32_t e = ((const uint32_t*)(h + 1))[512 + w];
        if (a != e) {
            printf("DIFF %s[%u] entry %05X: r%u.%u is %08X, expected %08X\n", name, index, h->entry, w >> 2, w & 3, a,
                   e);
            return;
        }
    }
    for (address = 0; address < LS_SIZE; ++address)
        if (ls[address] != ((const unsigned char*)(h + 1))[4096 + LS_SIZE + address]) {
            printf("DIFF %s[%u] entry %05X: local store byte %05X is %02X, expected %02X\n", name, index, h->entry,
                   address, ls[address], ((const unsigned char*)(h + 1))[4096 + LS_SIZE + address]);
            return;
        }
    printf("OK %s[%u] entry %05X ret %05X\n", name, index, h->entry, h->ret);
}

int main(int argc, char** argv) {
    int a, bad = 0;
    unsigned total = 0, ok = 0;
    if (argc < 2) {
        fprintf(stderr, "usage: native_particle_kernel <pairs file>...\n");
        return 2;
    }
    for (a = 1; a < argc; ++a) {
        size_t n;
        unsigned i;
        const char* slash = strrchr(argv[a], '/');
        const char* back = strrchr(argv[a], '\\');
        const char* name = slash > back ? slash + 1 : back ? back + 1 : argv[a];
        unsigned char* file = read_file(argv[a], &n);
        if (!file) {
            printf("BAIL %s: cannot read the pair file\n", name);
            bad = 1;
            continue;
        }
        if (!n || n % RECORD) {
            printf("BAIL %s: bad pair file size %zu\n", name, n);
            bad = 1;
            free(file);
            continue;
        }
        for (i = 0; i < n / RECORD; ++i) {
            const unsigned char* record = file + i * RECORD;
            const Head* h = (const Head*)record;
            const unsigned char* g = record + sizeof(Head);
            MotorstormParticleState s;
            int done;
            if (memcmp(h->magic, "PKP1", 4)) {
                printf("BAIL %s[%u]: bad magic\n", name, i);
                bad = 1;
                break;
            }
            memset(&s, 0, sizeof s);
            memcpy(ls, g + 4096, LS_SIZE); /* the local store of the entry */
            memcpy(regs, g, sizeof regs); /* the registers of the entry */
            s.gpr = regs;
            s.ls = ls;
            done = motorstorm_particle_kernel(&s, h->entry);
            ++total;
            report(name, i, h, &s, done);
            if (done && (s.pc & 0x3ffffu) == (h->ret & 0x3ffffu) && !memcmp(regs, g + 2048, sizeof regs) &&
                !memcmp(ls, g + 4096 + LS_SIZE, LS_SIZE))
                ++ok;
        }
        free(file);
    }
    printf("KERNEL records=%u ok=%u different=%u\n", total, ok, total - ok);
    return bad || ok != total;
}
