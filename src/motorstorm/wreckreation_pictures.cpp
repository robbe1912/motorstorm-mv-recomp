// The pictures of the Time Trial that are not on the disc (MS_WRECKREATION).
//
// The mode draws a brush behind the chosen word of its pause menu and behind the chosen ghost, a box
// for each ghost, a tick, and the two buttons below the list. It asks for these pictures by name, gets
// none, and EVO_GUI::DrawBitmap draws nothing for the number -1. So nobody sees what is chosen.
//
// While the mode draws its pause menu or its list of ghosts, each missing picture has a number of its
// own here, and DrawBitmap draws something simple for it, in the place that the game gives. Afterwards
// the mode has its -1 again. The words of the pause menu get the brushes of the regular pause menu
// (trial_brushes.h).
//
// The pause menu of the mode also stays while the game asks whether to quit, so its words lie over the
// question. In the festival the menu goes away. Here it does too.
#include "guest_call.h"
#include "hud_place.h"
#include "pause_camera.h"
#include "pause_settings.h"
#include "trial_brushes.h"
#include "../wreckreation.h"

#include <initializer_list>

void game_original_trial_pause(ppu_context*);     // TimeAttack::osdPauseRender(RenderCallbackInfo&)
void game_original_trial_ghosts(ppu_context*);    // TimeAttack::osdStartLineRender(RenderCallbackInfo&)
void game_original_draw_bitmap(ppu_context*);     // EVO_GUI::DrawBitmap(const Rectangle&, int, const Colour&)
void func_0047C518(ppu_context*);                  // GUIAudio::PlaySound(GUISound)
void func_008DD388(ppu_context*);                 // EVO_GUI::DrawFilledRectangle(const Rectangle&, const Colour&)

namespace {

using guest::load;
using guest::store;

constexpr std::uint32_t kMissing = 0xFFFFFFFF, kNumbers = 0x7E570000;
enum Kind { kBrush, kDarkBrush, kBox, kTick, kSquare, kCross };
// Where the mode keeps the number of a picture. The name is the one that it asks for.
const struct { std::uint32_t at; Kind kind; } kPictures[] = {
    {0x53C, kDarkBrush},   // osd2_mudsplash_01_off
    {0x540, kDarkBrush},   // osd2_mudsplash_02_off
    {0x548, kBrush},    // osd2_mudsplash_01_on
    {0x54C, kBrush},    // osd2_mudsplash_02_on
    {0xAD4, kTick},     // osd2_tick
    {0xAD8, kBox},      // osd2_greybox
    {0xADC, kCross},    // osd2_button_cross
    {0xAE0, kSquare},   // osd2_button_square
};
constexpr unsigned kCount = sizeof kPictures / sizeof *kPictures;

// While it lives, the missing pictures have numbers.
class Numbers {
public:
    explicit Numbers(std::uint32_t mode) : mode_(mode) {
        for (unsigned i = 0; i < kCount; ++i) {
            if (load(mode_ + kPictures[i].at) != kMissing) continue;
            store(mode_ + kPictures[i].at, kNumbers + i);
            lent_ |= 1u << i;
        }
    }
    ~Numbers() {
        for (unsigned i = 0; i < kCount; ++i) if (lent_ >> i & 1) store(mode_ + kPictures[i].at, kMissing);
    }
    Numbers(const Numbers&) = delete;
    Numbers& operator=(const Numbers&) = delete;

private:
    std::uint32_t mode_;
    unsigned lent_ = 0;
};

// The race screen is in display mode 3 when the quit question opens and in 4 while it is there. The mode
// draws no menu and reads no button of it while its byte "there is a pause menu" is 0. The game sets that
// byte once, when the mode starts.
constexpr std::uint32_t kRaceScreen = 0x10138D98, kDisplayMode = 0x688, kOpens = 3, kQuestion = 4, kHasMenu = 0xB0D;
constexpr std::uint32_t kGhostList = 0xB0C;   // the byte "the list of the ghosts is open": the mode draws it in place of its menu

// While it lives, the pause menu is away if the game asks whether to quit.
class Covered {
public:
    explicit Covered(std::uint32_t mode) : byte_(vm_base + mode + kHasMenu), was_(*byte_) {
        static std::uint32_t asked;   // the mode whose question was open at the last call
        const std::uint32_t screen = load(kRaceScreen);
        const std::uint32_t shows = screen ? load(screen + kDisplayMode) : 0;
        const bool open = shows == kOpens || shows == kQuestion;
        // One call more: the press that answers the question is not one for the menu.
        if (open || asked == mode) *byte_ = 0;
        asked = open ? mode : 0;
    }
    ~Covered() { *byte_ = was_; }
    Covered(const Covered&) = delete;
    Covered& operator=(const Covered&) = delete;

private:
    std::uint8_t* const byte_;
    const std::uint8_t was_;
};

bool in_menu;   // the mode draws its pause menu

// The mode reads the buttons of its pause menu and of its ghost list while it draws them, and it does so without a sound.
// These are the sounds of the regular pause menu, for a cursor that moves and for a choice.
constexpr std::uint32_t kGuiAudio = 0x10138D10;                                     // g_pGUIAudio
constexpr std::uint32_t kPressed = 0x14, kCrossButton = 0x10, kSquareButton = 0x20;             // the mode: the buttons that went down
constexpr std::uint32_t kMenuCursor = 0x10139F1C, kListColumn = 0x1013A004, kListRow = 0x1013A000;
enum Sound { kSoundMove = 0, kSoundAccept = 1 };
class Sounds {
public:
    Sounds(const ppu_context* context, std::uint32_t mode, std::uint32_t choices)
        : context_(context), chose_((load(mode + kPressed) & choices) != 0), menu_(load(kMenuCursor)), column_(load(kListColumn)), row_(load(kListRow)) {}
    void play() const {
        const bool moved = menu_ != load(kMenuCursor) || column_ != load(kListColumn) || row_ != load(kListRow);
        const std::uint32_t audio = load(kGuiAudio);
        if (audio && (chose_ || moved)) guest::call(context_, func_0047C518, {audio, chose_ ? kSoundAccept : kSoundMove});
    }

private:
    const ppu_context* context_;
    bool chose_;
    std::uint32_t menu_, column_, row_;
};

void with_numbers(ppu_context* context, void (*original)(ppu_context*)) {
    if (!wreckreation::enabled()) {
        original(context);
        return;
    }
    const Numbers numbers(static_cast<std::uint32_t>(context->gpr[3]));
    original(context);
    guest::complete_calls(context);
}

struct Painter {
    const ppu_context* context;
    std::uint32_t renderer;
    void fill(int x, int y, int width, int height, std::uint32_t colour) const {
        const std::uint32_t box = guest::room(context), paint = box + 16;
        const int sides[] = {x, y, width, height};
        for (int i = 0; i < 4; ++i) store(box + 4 * i, static_cast<std::uint32_t>(sides[i]));
        store(paint, colour);   // red, green, blue, alpha
        guest::call(context, func_008DD388, {renderer, box, paint});
    }
};

}  // namespace

void motorstorm_trial_pause(ppu_context* context) {
    const hud_place::FlatAtEdges middle(false);   // the game draws the menu while it draws the lists
    if (!wreckreation::enabled()) {
        game_original_trial_pause(context);
        return;
    }
    const pause_camera::OutOfPicture out(context);
    const std::uint32_t mode = static_cast<std::uint32_t>(context->gpr[3]);
    const Covered covered(mode);
    if (pause_settings::page_open()) {
        pause_settings::draw_page(context, load(static_cast<std::uint32_t>(context->gpr[4])));
        return;
    }
    if (vm_base[mode + kGhostList]) {
        const Sounds sounds(context, mode, kCrossButton | kSquareButton);
        with_numbers(context, game_original_trial_pause);
        sounds.play();
        return;
    }
    const Sounds sounds(context, mode, kCrossButton);
    struct Menu {
        Menu() { in_menu = true; trial_brushes::begin(); }
        ~Menu() { in_menu = false; trial_brushes::end(); }
    } const menu;
    const std::uint32_t gui = load(static_cast<std::uint32_t>(context->gpr[4]));
    with_numbers(context, game_original_trial_pause);
    if (!trial_brushes::lines.empty()) pause_settings::draw_trial_word(context, gui);
    if (!trial_brushes::lines.empty()) sounds.play();   // without lines there is no menu, and the buttons drive
}
void motorstorm_trial_ghosts(ppu_context* context) {
    const hud_place::FlatAtEdges middle(false);
    const pause_camera::OutOfPicture out(context);
    with_numbers(context, game_original_trial_ghosts);
    guest::complete_calls(context);
}

void motorstorm_draw_bitmap(ppu_context* context) {
    const std::uint32_t picture = static_cast<std::uint32_t>(context->gpr[5]) - kNumbers;
    if (picture >= kCount) {
        game_original_draw_bitmap(context);
        return;
    }
    const std::uint32_t place = static_cast<std::uint32_t>(context->gpr[4]);
    const int x = static_cast<int>(load(place)), y = static_cast<int>(load(place + 4));
    const int width = static_cast<int>(load(place + 8)), height = static_cast<int>(load(place + 12));
    const Painter paint{context, static_cast<std::uint32_t>(context->gpr[3])};
    const int size = std::min(width, height) * 3 / 5, left = x + (width - size) / 2, top = y + (height - size) / 2, line = std::max(size / 8, 2);
    const Kind kind = kPictures[picture].kind;
    if (in_menu && (kind == kBrush || kind == kDarkBrush)) {
        trial_brushes::add(y + height / 2, kind == kBrush);
        return;
    }
    switch (kind) {
    case kDarkBrush:   // only in the menu
        break;
    case kBrush:   // the pictures of the disc have much air around the brush
        paint.fill(x + width / 12, y + height * 5 / 16, width * 5 / 6, height * 3 / 8, 0xE0A818B8);
        break;
    case kBox:
        paint.fill(x, y, width, height, 0x00000060);
        break;
    case kTick:    // a third of the way down to the right, the rest up
        for (int i = 0; i + 2 * line <= size; i += line / 2) {
            const int down = std::min(i, size / 3), up = i - down;
            paint.fill(left + i, top + size * 2 / 5 + down - up, 2 * line, 2 * line, 0x50C840FF);
        }
        break;
    case kSquare:
        paint.fill(left, top, size, line, 0xE884B8FF);
        paint.fill(left, top + size - line, size, line, 0xE884B8FF);
        paint.fill(left, top + line, line, size - 2 * line, 0xE884B8FF);
        paint.fill(left + size - line, top + line, line, size - 2 * line, 0xE884B8FF);
        break;
    case kCross:
        for (int i = 0; i + line <= size; i += line / 2) {
            paint.fill(left + i, top + i, line, line, 0x80B0F0FF);
            paint.fill(left + size - line - i, top + i, line, line, 0x80B0F0FF);
        }
        break;
    }
}
