#pragma once
#include <cstdint>
#include <cstddef>
struct ppu_context { std::uint64_t gpr[32]; };
extern std::uint8_t* vm_base;
std::uint8_t vm_read8(std::uint64_t);
std::uint32_t vm_read32(std::uint64_t);
void motorstorm_scene_fixture_swap_copy(const unsigned char* source,unsigned char* target,std::size_t bytes);
bool motorstorm_scene_fixture_swap_differs(const unsigned char* guest,const unsigned char* host,std::size_t bytes);
void motorstorm_scene_fixture_select(bool avx2);
