// Shared by the hook of the game's shader loader (fragment_prepare.cpp) and the scan of the disc (disc_shaders.cpp).
#pragma once
#include <cstdint>

// Hands a program in the title's format (shader_blob.h) to the background compiler of the renderer. Any thread.
void motorstorm_prepare_program(const std::uint8_t* blob, std::uint32_t size);
// MS_DISC_SHADERS=1: starts the scan. Only the first call does something.
void motorstorm_disc_shaders_start();
