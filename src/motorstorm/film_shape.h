#pragma once
// The films of the menus and of the start in a picture that is wider than 16:9.
//
// VideoPlayer::Render (0x2644D0) draws a film over the whole picture, so in a wider picture everybody in it became wider.
// While a Crop lives, the texture of the film begins some rows lower and ends as many rows higher. The film then fills the
// width in its own shape, and the picture loses a part above and below. Its memory does not change: the decoder goes on
// writing whole pictures.
//
// The player: +0x4 what it draws with, there +0xC the PixelBuffer, there +0x8C the GcTexture: +0x14 its offset, and from
// +0x20 on the registers of the RSX: offset, format, address, control, remap, filter, size (width << 16 | height), border,
// pitch. The film is a linear picture of 1280 x 720. Guest addresses are those of the debug ELF.
#include "ppu_recomp.h"
#include <cstdint>

namespace film_shape {
constexpr std::uint32_t kDrawing = 0x4, kPixels = 0xC, kTexture = 0x8C;
constexpr std::uint32_t kOffset = 0x14, kRegisters = 0x20, kFormat = kRegisters + 0x4, kSize = kRegisters + 0x18, kPitch = kRegisters + 0x20;
constexpr std::uint32_t kLinear = 0x2000;   // of the format: rows one after the other

// The rows that go above, and as many below: none in a picture of 16:9 or narrower.
inline std::uint32_t rows(std::uint32_t width, std::uint32_t height, float aspect) {
    const float shape = height ? static_cast<float>(width) / static_cast<float>(height) : 0.0f;
    if (!(shape > 0.0f) || !(aspect > shape)) return 0;
    return static_cast<std::uint32_t>(static_cast<float>(height) * (1.0f - shape / aspect) / 2.0f + 0.5f);
}

class Crop {
public:
    Crop(std::uint32_t player, float aspect) {
        const std::uint32_t drawing = aspect > 0.0f && player ? vm_read32(player + kDrawing) : 0;
        const std::uint32_t pixels = drawing ? vm_read32(drawing + kPixels) : 0, texture = pixels ? vm_read32(pixels + kTexture) : 0;
        if (!texture || !(vm_read32(texture + kFormat) & kLinear)) return;
        const std::uint32_t size = vm_read32(texture + kSize), pitch = vm_read32(texture + kPitch) & 0xFFFFFu;
        const std::uint32_t cut = rows(size >> 16, size & 0xFFFFu, aspect);
        if (!cut || !pitch) return;
        texture_ = texture;
        for (int i = 0; i < 3; ++i) before_[i] = vm_read32(texture + kWords[i]);
        vm_write32(texture + kWords[0], before_[0] + cut * pitch);
        vm_write32(texture + kWords[1], before_[1] + cut * pitch);
        vm_write32(texture + kWords[2], size - 2 * cut);
    }
    ~Crop() {
        if (texture_)
            for (int i = 0; i < 3; ++i) vm_write32(texture_ + kWords[i], before_[i]);
    }
    Crop(const Crop&) = delete;
    Crop& operator=(const Crop&) = delete;
    explicit operator bool() const { return texture_ != 0; }

private:
    static constexpr std::uint32_t kWords[3] = {kOffset, kRegisters, kSize};
    std::uint32_t texture_ = 0, before_[3] = {};
};
}  // namespace film_shape
