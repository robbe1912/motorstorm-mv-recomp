// SETTINGS in the pause menu of a race (MS_PC_OPTIONS, pause_settings.cpp).
#pragma once

#include "ppu_recomp.h"

#include <cstdint>

namespace pause_settings {

enum class Word { kAway, kThere, kChosen };   // the word SETTINGS below the words of the game
Word word();          // in the regular pause menu
bool page_open();     // the page covers the pause menu

// The HUD gets a button (OsdSystemComponent::onMsgPostScriptEvent). In a build with the frame time console_frames.cpp has that
// function and calls this in place of the one of the game. Null in a build without the menus.
inline void (*event)(ppu_context*) = nullptr;

constexpr int kWordLine = 486;                // the middle of the word in the regular menu, on a page of 720 lines: the other four are about 50 apart

// For the Time Trial, which draws its pause menu itself. gui is the renderer of its RenderCallbackInfo.
void draw_page(ppu_context* context, std::uint32_t gui);
void draw_trial_word(ppu_context* context, std::uint32_t gui);   // after the words of the mode

}  // namespace pause_settings
