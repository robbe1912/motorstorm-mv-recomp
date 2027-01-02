// The right stick moves the camera in the pause menu, and the game then leaves its HUD out of the picture: viewRenderWorld
// 0x282238 asks the camera whether it is in use. The Time Trial draws its times and its pause menu itself and does not ask.
// While this lives, a mode draws with an alpha of 0 in that case. It still sees the buttons.
#pragma once
#include "guest_call.h"

#include <cstdint>

namespace pause_camera {

constexpr std::uint32_t kCamera = 0x10138E20, kOnlyScene = 0x954, kInUse = 0x902;   // CameraSystem: a word that is 1, or a byte that is not 0
constexpr std::uint32_t kGlobals = 0x10138E40, kPaused = 0x6C;                       // GlobalVars: a byte
constexpr std::uint32_t kAlpha = 0x1C;                                               // Common_GUI: the product of its PushAlpha

inline bool moved() {
    const std::uint32_t camera = guest::load(kCamera), globals = guest::load(kGlobals);
    return camera && globals && vm_base[globals + kPaused] && (guest::load(camera + kOnlyScene) == 1 || vm_base[camera + kInUse]);
}

class OutOfPicture {
public:
    explicit OutOfPicture(const ppu_context* context) : gui_(moved() ? guest::load(static_cast<std::uint32_t>(context->gpr[4])) : 0) {   // RenderCallbackInfo
        if (!gui_) return;
        alpha_ = guest::load(gui_ + kAlpha);
        guest::store(gui_ + kAlpha, 0);
    }
    ~OutOfPicture() { if (gui_) guest::store(gui_ + kAlpha, alpha_); }
    OutOfPicture(const OutOfPicture&) = delete;
    OutOfPicture& operator=(const OutOfPicture&) = delete;

private:
    std::uint32_t gui_, alpha_ = 0;
};

}  // namespace pause_camera
