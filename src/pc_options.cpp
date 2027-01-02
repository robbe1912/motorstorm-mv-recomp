#include "pc_options.h"

#include "choice_file.h"
#include "motorstorm/camera_motion.h"
#include "motorstorm/hud_place.h"
#include "motorstorm/shadow_distance.h"
#include "motorstorm/shadow_switch.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <algorithm>
#include <atomic>
#include <string>
#include <vector>

extern "C" void cellGcm_set_flip_limit_fps(unsigned fps);   // GCM_FLIP_LIMIT_FPS while the game runs
#if defined(_WIN32) || defined(PC_OPTIONS_CHECK)
extern "C" void rsx_d3d12_allow_vsync_change(void);         // before the backend starts
extern "C" void rsx_d3d12_set_vsync(int on);                // RSX_VSYNC while the game runs
extern "C" int rsx_d3d12_set_res_scale(const char* text);   // RSX_RES_SCALE, the same
extern "C" int rsx_d3d12_set_shadow_scale(const char* text);   // RSX_SHADOW_SCALE
extern "C" int rsx_d3d12_set_anisotropy(const char* text);     // RSX_ANISO
extern "C" int rsx_d3d12_set_post_aa(const char* text);     // RSX_POST_AA
extern "C" void rsx_d3d12_allow_window_change(void);        // before the backend starts
extern "C" int rsx_d3d12_set_display_mode(const char* text);   // RSX_DISPLAY_MODE
extern "C" int rsx_d3d12_set_aspect(const char* text);      // RSX_ASPECT
extern "C" void rsx_d3d12_close_window(void);               // as a click on its cross
extern "C" void cellPad_set_stick_deadzone(int right, int percent);   // PAD_DEADZONE_LEFT, PAD_DEADZONE_RIGHT
typedef struct { char id[128]; char name[128]; } CellAudioOutputName;   // libs/audio/cellAudio.h
extern "C" int cellAudio_list_outputs(CellAudioOutputName* list, int max);
extern "C" void cellAudio_choose_output(const char* id);    // AUDIO_OUTPUT
#else
static void rsx_d3d12_allow_vsync_change() {}               // the D3D12 backend is for Windows
static void rsx_d3d12_set_vsync(int) {}
static int rsx_d3d12_set_res_scale(const char*) { return 0; }
static int rsx_d3d12_set_shadow_scale(const char*) { return 0; }
static int rsx_d3d12_set_anisotropy(const char*) { return 0; }
static int rsx_d3d12_set_post_aa(const char*) { return 0; }
static void rsx_d3d12_allow_window_change() {}
static int rsx_d3d12_set_display_mode(const char*) { return 0; }
static int rsx_d3d12_set_aspect(const char*) { return 0; }
static void rsx_d3d12_close_window() {}
static void cellPad_set_stick_deadzone(int, int) {}
struct CellAudioOutputName { char id[128], name[128]; };
static int cellAudio_list_outputs(CellAudioOutputName*, int) { return 0; }
static void cellAudio_choose_output(const char*) {}
#endif

namespace pc_options {
namespace {

unsigned limit = 0;                 // FPS LIMIT
std::atomic<bool> racing{false};
void hold_limit() {
    constexpr unsigned kMenus = 60;
    cellGcm_set_flip_limit_fps(limit && !racing ? std::max(limit, kMenus) : limit);
}

const char* const kSwitchNames[] = {"OFF", "ON"};
const char* const kSwitchValues[] = {"0", "1"};
const char* const kLimitNames[] = {"OFF", "30", "60", "90", "120", "144", "165"};
const char* const kLimitValues[] = {"0", "30", "60", "90", "120", "144", "165"};
// The lines of the picture, and its scale: the game draws 1280 x 720.
const char* const kLinesNames[] = {"720", "800", "1080", "1440", "2160"};   // 800: the Steam Deck
const char* const kLinesValues[] = {"1", "10/9", "1.5", "2", "3"};
const char* const kShadowNames[] = {"OFF", "NORMAL", "HIGH", "ULTRA"};
const char* const kShadowValues[] = {"off", "1", "2", "4"};
const char* const kReachNames[] = {"100%", "200%", "400%", "1000%"};   // shadow_distance::kValues
const char* const kFilterNames[] = {"NORMAL", "4X", "8X", "16X"};   // NORMAL: the filters of the game
const char* const kFilterValues[] = {"1", "4", "8", "16"};
// MSAA: the two samples a pixel of the game itself. The words 0 and fxaa keep their meaning in older files.
const char* const kEdgeNames[] = {"NONE", "MSAA", "MSAA + FXAA", "MSAA + SMAA", "FXAA", "SMAA"};
const char* const kEdgeValues[] = {"none", "0", "fxaa", "smaa", "fxaa-only", "smaa-only"};
const char* const kModeNames[] = {"WINDOWED", "BORDERLESS", "EXCLUSIVE"};
const char* const kModeValues[] = {"windowed", "borderless", "exclusive"};
const char* const kShapes[] = {"4:3", "16:10", "16:9", "21:9", "32:9"};
const char* const kPlaceNames[] = {"MIDDLE", "EDGES"};
const char* const kPlaceValues[] = {"middle", "edges"};

const char* const kPartNames[] = {"0%", "5%", "10%", "15%", "20%", "25%", "30%", "35%", "40%", "45%", "50%", "55%", "60%", "65%", "70%", "75%", "80%", "85%",
                                  "90%", "95%", "100%"};
const char* const kPartValues[] = {"0", "5", "10", "15", "20", "25", "30", "35", "40", "45", "50", "55", "60", "65", "70", "75", "80", "85", "90", "95", "100"};

const Option kOptions[] = {
    {kPicture, "VSYNC", "vsync", "RSX_VSYNC", kSwitchNames, kSwitchValues, 2, 1,
     [](const char* value) { rsx_d3d12_set_vsync(*value == '1'); return true; }},
    {kPicture, "FPS LIMIT", "fps_limit", "GCM_FLIP_LIMIT_FPS", kLimitNames, kLimitValues, 7, 0,
     [](const char* value) {
         limit = static_cast<unsigned>(std::atoi(value));
         hold_limit();
         return true;
     }},
    {kPicture, "RESOLUTION", "resolution", "RSX_RES_SCALE", kLinesNames, kLinesValues, 5, 0,
     [](const char* value) { return rsx_d3d12_set_res_scale(value) == 0; }},
    {kPicture, "SHADOWS", "shadows", "RSX_SHADOW_SCALE", kShadowNames, kShadowValues, 4, 1,
     [](const char* value) {
         if (rsx_d3d12_set_shadow_scale(value)) return false;
         shadow_switch::choose(value);
         return true;
     }},
    {kPicture, "SHADOW DISTANCE", "shadow_distance", "MS_SHADOW_DISTANCE", kReachNames, shadow_distance::kValues, shadow_distance::kCount, 0,
     [](const char* value) { shadow_distance::choose(value); return true; }},
    {kPicture, "TEXTURE FILTER", "texture_filter", "RSX_ANISO", kFilterNames, kFilterValues, 4, 0,
     [](const char* value) { return rsx_d3d12_set_anisotropy(value) == 0; }},
    {kPicture, "ANTI-ALIASING", "anti_aliasing", "RSX_POST_AA", kEdgeNames, kEdgeValues, 6, 0,
     [](const char* value) { return rsx_d3d12_set_post_aa(value) == 0; }},
    {kPicture, "DISPLAY MODE", "display_mode", "RSX_DISPLAY_MODE", kModeNames, kModeValues, 3, 0,
     [](const char* value) { return rsx_d3d12_set_display_mode(value) == 0; }},
    {kPicture, "ASPECT RATIO", "aspect_ratio", "RSX_ASPECT", kShapes, kShapes, 5, 2,
     [](const char* value) { return rsx_d3d12_set_aspect(value) == 0; }},
    {kPicture, "HUD", "hud", "MS_HUD_PLACE", kPlaceNames, kPlaceValues, 2, 0,
     [](const char* value) { hud_place::choose(value); return true; }},
    {kPicture, "MOTION BLUR", "motion_blur", "MS_MOTION_BLUR", kSwitchNames, kSwitchValues, 2, 1,
     [](const char* value) { camera_motion::blur.choose(value); return true; }},
    {kPicture, "SCREEN SHAKE", "screen_shake", "MS_SCREEN_SHAKE", kSwitchNames, kSwitchValues, 2, 1,
     [](const char* value) { camera_motion::shake.choose(value); return true; }},
    // 25 %: next to the 24 % that Windows recommends for the left stick, and that both sticks had before.
    {kControls, "LEFT STICK DEADZONE", "deadzone_left", "PAD_DEADZONE_LEFT", kPartNames, kPartValues, 21, 5,
     [](const char* value) { cellPad_set_stick_deadzone(0, std::atoi(value)); return true; }},
    {kControls, "RIGHT STICK DEADZONE", "deadzone_right", "PAD_DEADZONE_RIGHT", kPartNames, kPartValues, 21, 5,
     [](const char* value) { cellPad_set_stick_deadzone(1, std::atoi(value)); return true; }},
};
constexpr int kCount = static_cast<int>(sizeof kOptions / sizeof *kOptions);

int chosen[kCount];        // index into names and values; -1: the launcher set a value that is not in the list
int saved[kCount];         // what the file keeps: the choices of the player, without the values of the launcher
std::string file;

// OUTPUT, the one option of the page AUDIO. Its values are the devices of the moment, and the file keeps the id of one.
// Without an id the sound follows the default device of Windows. So it does while the chosen device is not there.
constexpr char kOutputKey[] = "output", kOutputVariable[] = "AUDIO_OUTPUT";
std::string output;
std::vector<CellAudioOutputName> outputs;

int find(const Option& option, const char* value) {
    for (int i = 0; i < option.count; ++i) if (!std::strcmp(option.values[i], value)) return i;
    return -1;
}

void set_variable(const char* name, const char* value) {
#ifdef _WIN32
    _putenv_s(name, value);
#else
    setenv(name, value, 1);
#endif
}

void read_file() {
    std::FILE* in = std::fopen(file.c_str(), "rb");
    if (!in) return;   // the first start
    std::string line;
    while (choice_file::next_line(in, line)) {
        const std::size_t sign = line.find('=');
        if (sign == std::string::npos) continue;
        const std::string key = line.substr(0, sign), value = line.substr(sign + 1);
        if (key == kOutputKey) output = value;
        for (int i = 0; i < kCount; ++i) {
            if (key != kOptions[i].key) continue;
            const int index = find(kOptions[i], value.c_str());
            if (index >= 0) chosen[i] = index;
            else std::fprintf(stderr, "[pc-options] %s: %s is not a choice\n", file.c_str(), line.c_str());
        }
    }
    std::fclose(in);
}

void write_file() {
    const std::string fresh = file + ".new";
    std::FILE* out = std::fopen(fresh.c_str(), "wb");
    bool good = out != nullptr;
    for (int i = 0; good && i < kCount; ++i)
        good = std::fprintf(out, "%s=%s\n", kOptions[i].key, kOptions[i].values[saved[i]]) > 0;
    if (good && !output.empty()) good = std::fprintf(out, "%s=%s\n", kOutputKey, output.c_str()) > 0;
    if (out) good = std::fclose(out) == 0 && good;
    if (good && choice_file::replace(fresh.c_str(), file.c_str())) return;
    std::remove(fresh.c_str());
    std::fprintf(stderr, "[pc-options] cannot write %s; the choice holds for this run\n", file.c_str());
}

// The place of an option of a page in kOptions.
int place(Page page, int option) {
    for (int i = 0; i < kCount; ++i) if (kOptions[i].page == page && option-- == 0) return i;
    return 0;
}

std::string text(int i) {
    const Option& o = kOptions[i];
    const char* const given = std::getenv(o.variable);
    return std::string(o.label) + " " + (chosen[i] >= 0 ? o.names[chosen[i]] : given ? given : "");
}

// The font of the menu has the letters of ASCII.
std::string plain(const char* name) {
    std::string out;
    for (const char* c = name; *c && out.size() < 40; ++c)
        if (*c >= ' ' && *c <= '~') out += static_cast<char>(*c >= 'a' && *c <= 'z' ? *c - 32 : *c);
    return out.empty() ? "DEVICE" : out;
}

}  // namespace

bool enabled() { return !file.empty(); }
int count(Page page) {
    if (page == kAudio) return 1;
    return static_cast<int>(std::count_if(kOptions, kOptions + kCount, [page](const Option& o) { return o.page == page; }));
}

void load() {
    const char* const path = std::getenv("MS_PC_OPTIONS");
    file = path ? path : "";
    if (!enabled()) return;
    rsx_d3d12_allow_vsync_change();
    rsx_d3d12_allow_window_change();
    for (int i = 0; i < kCount; ++i) chosen[i] = kOptions[i].preset;
    read_file();
    std::memcpy(saved, chosen, sizeof saved);
    if (!output.empty() && !std::getenv(kOutputVariable)) set_variable(kOutputVariable, output.c_str());
    for (int i = 0; i < kCount; ++i) {
        const char* const given = std::getenv(kOptions[i].variable);
        if (given && *given) chosen[i] = find(kOptions[i], given);
        else set_variable(kOptions[i].variable, kOptions[i].values[chosen[i]]);
        std::fprintf(stderr, "[pc-options] %s%s\n", text(i).c_str(), given && *given ? " (from the launcher)" : "");
    }
    limit = static_cast<unsigned>(std::max(0, std::atoi(std::getenv("GCM_FLIP_LIMIT_FPS"))));
    hold_limit();
}

std::string word(Page page, int option) {
    if (page == kAudio) return "OUTPUT";
    const int i = place(page, option);
    return two(page, option) ? text(i) : kOptions[i].label;
}
std::string label(Page page, int option) { return page == kAudio ? "OUTPUT" : kOptions[place(page, option)].label; }
bool two(Page page, int option) { return page != kAudio && kOptions[place(page, option)].count == 2; }

std::vector<std::string> values(Page page, int option) {
    if (page == kAudio) {
        outputs.resize(16);
        outputs.resize(static_cast<std::size_t>(cellAudio_list_outputs(outputs.data(), 16)));
        std::vector<std::string> out{"DEFAULT"};
        for (const CellAudioOutputName& o : outputs) out.push_back(plain(o.name));
        return out;
    }
    const Option& o = kOptions[place(page, option)];
    return {o.names, o.names + o.count};
}

int current(Page page, int option) {
    if (page != kAudio) return std::max(chosen[place(page, option)], 0);
    for (std::size_t i = 0; i < outputs.size(); ++i) if (output == outputs[i].id) return static_cast<int>(i) + 1;
    return 0;
}

void choose(Page page, int option, int value) {
    if (page == kAudio) {
        output = value > 0 && value <= static_cast<int>(outputs.size()) ? outputs[value - 1].id : "";
        cellAudio_choose_output(output.c_str());
        std::fprintf(stderr, "[pc-options] OUTPUT %s\n", output.empty() ? "DEFAULT" : "of the player");   // names of devices stay out of the log
    } else {
        const int i = place(page, option);
        if (!kOptions[i].apply(kOptions[i].values[value])) {
            std::fprintf(stderr, "[pc-options] this run cannot have %s %s\n", kOptions[i].label, kOptions[i].names[value]);
            return;
        }
        saved[i] = chosen[i] = value;
    }
    write_file();
}

void set_race(bool there) {
    if (!enabled()) return;
    racing = there;
    hold_limit();
}

void quit() {
    std::fputs("[pc-options] QUIT GAME\n", stderr);
    rsx_d3d12_close_window();
}

}  // namespace pc_options
