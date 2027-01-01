// A picture with another shape than 16:9 (RSX_ASPECT, ASPECT RATIO in PC OPTIONS).
//
// In each frame the game asks evo::kernel::GetSysAspectRatio for the shape of the screen, and its cameras follow. On a
// wider one the camera of the race sees more at both sides, and the one of the HUD and the menus shows its scenes in
// the middle, in their size. Culling, shadows, lens flares and the dirt on the lens take the shape from the same place.
//
// A narrower screen is a thing that the game knows, a television of 4:3: the menus stay 16:9 between black bars, the
// race fills the screen, and below 1.4 its HUD has a scene of its own (osd_sd), chosen when the race loads.
//
// On a wider one two layers are flat and would become wider with the picture: the texts and boxes of the interface, one
// Prim2D that counts the pixels of a 16:9 screen, and the videos. Both keep their shape in the middle here. Only a box
// over the whole width stays one, because such a box darkens or closes the whole picture.
//
// The scenes of the menus and of the HUD are made for a page of 16:9. The game keeps beside the page what it does not
// need at the moment: tickets, medals, texts, panels. A wider picture shows that place, so an object or a text that lies
// beside the page as a whole is not drawn. One that crosses its edge is drawn whole. The dark bars of the menus go from
// edge to edge of the page and have one colour. They are drawn in three parts, the outer ones up to the edges of the
// picture.
#include "ppu_recomp.h"

#include <cmath>
#include <cstdint>
#include <cstring>
#include <exception>

#if defined(_WIN32) || defined(PICTURE_SHAPE_CHECK)
extern "C" float rsx_d3d12_picture_aspect(void);   // 0: the picture has the shape of the title's display
#else
static float rsx_d3d12_picture_aspect() { return 0.0f; }   // the D3D12 backend is for Windows
#endif
extern "C" thread_local void (*g_trampoline_fn)(void*);
extern "C" PPU_THREAD_LOCAL ppu_context* g_active_ctx;   // of the last call through a pointer: the atomics of the runtime look at it
extern "C" uint8_t* vm_base;

void game_original_sys_aspect_ratio(ppu_context*);   // evo::kernel::GetSysAspectRatio()
void game_original_prim2d_point(ppu_context*);       // Prim2D::NormaliseCoord(float4&): a point in pixels becomes one from -1 to 1
void game_original_prim2d_rect(ppu_context*);        // Prim2D::DrawRect(const float4&, const float4&, 4 colours)
void game_original_prim2d_scissor(ppu_context*);     // Prim2D::SetScissorWindow(x, y, width, height)
void game_original_prim2d_corners(ppu_context*);     // Prim2D::DrawSprite(4 corners from -1 to 1, colour): the videos
void game_original_scene_object(ppu_context*);       // GuiSceneMeshRenderable::Render(RenderCommandExecutor&)
void game_original_scene_text(ppu_context*);         // FontRenderable::pushCommands(technique, glyphs, font, scale, matrix)
void func_0079F320(ppu_context*);                    // RenderSystemATG::CurrentViewSet(intrusive_ptr<View>)
void func_007BC87C(ppu_context*);                    // Technique::UnBind()

namespace {

constexpr std::uint32_t kRenderCallbacks = 0x10138D50;               // g_pRenderCallbackManager
constexpr std::uint32_t kCallbacksPrim = 0x18, kPrimPixel = 0x44;    // its Prim2D; one through the width of the screen in pixels
constexpr float kScreen = 16.0f / 9.0f;

// SetGuiCamera looks at the scenes from this place along -z, with 0.56 rad from the lower to the upper edge.
constexpr std::uint32_t kCameraSystem = 0x10138E20, kGuiEye = 0x850;   // g_pCameraSystem
constexpr float kHalfPage = 0.28755433f * kScreen;                     // half the width of the page at a distance of 1: tan(0.28)
constexpr std::uint32_t kObjectWorld = 0x10, kObjectTechnique = 0x70, kObjectMesh = 0xD0;
constexpr std::uint32_t kMeshBox = 0xB0, kBoxCentre = 0x10, kBoxExtents = 0x20;
constexpr std::uint32_t kSamplers = 0xD0, kSamplersEnd = 0xD4;         // of a technique: one for each texture of its shader
constexpr std::uint32_t kExecutorSystem = 0x8, kSystemWorldChanged = 0x19, kSystemView = 0x10, kSystemTechnique = 0x24;
constexpr std::uint32_t kViewTarget = 0x8, kViewX = 0x1C, kViewY = 0x20, kViewSize = 0x8, kViewMatrix = 0xF0, kTargetTurned = 0x68;
constexpr std::uint32_t kFontGlyphs = 0x6C, kFontScene = 0x88, kGlyph = 0x50, kGlyphLast = 0x28;   // the end of the glyphs so far; the technique for scenes

thread_local bool whole_width;   // DrawRect draws a box over the whole width

std::uint32_t load(std::uint32_t address) {
    const std::uint8_t* const p = vm_base + address;
    return std::uint32_t(p[0]) << 24 | std::uint32_t(p[1]) << 16 | std::uint32_t(p[2]) << 8 | p[3];
}
float load_float(std::uint32_t address) {
    const std::uint32_t bits = load(address);
    float value;
    std::memcpy(&value, &bits, sizeof value);
    return value;
}
void store(std::uint32_t address, std::uint32_t value) {
    for (int i = 0; i < 4; ++i) vm_base[address + i] = static_cast<std::uint8_t>(value >> (24 - 8 * i));
}
void store_float(std::uint32_t address, float value) {
    std::uint32_t bits;
    std::memcpy(&bits, &value, sizeof bits);
    store(address, bits);
}
void complete_calls(ppu_context* context) {
    while (g_trampoline_fn) {
        const auto next = g_trampoline_fn;
        g_trampoline_fn = nullptr;
        next(context);
    }
}
// The part of the width that a 16:9 screen takes in the middle of a wider picture, else 1.
float middle() {
    const float aspect = rsx_d3d12_picture_aspect();
    return aspect > kScreen ? kScreen / aspect : 1.0f;
}
// The interface of the game draws with the Prim2D of the callback manager. Others draw into textures.
bool of_interface(std::uint32_t prim) {
    const std::uint32_t manager = load(kRenderCallbacks);
    return manager && prim == load(manager + kCallbacksPrim);
}

// Where a box of a scene lies on the page: -1 is the left edge of the page, 1 the right one.
struct Reach {
    float from = 1e30f, to = -1e30f;
    bool beside_page() const { return to <= -1.0f || from >= 1.0f; }
    bool whole_page() const { return from <= -1.0f && to >= 1.0f; }
};
// False when a part of the box is behind the camera: such an object flies by.
bool on_page(const float (&low)[3], const float (&high)[3], std::uint32_t world, Reach& reach) {
    const std::uint32_t camera = load(kCameraSystem);
    if (!camera) return false;
    for (int corner = 0; corner < 8; ++corner) {
        float x = load_float(world + 0x30), z = load_float(world + 0x38);
        for (int i = 0; i < 3; ++i) {
            const float value = corner >> i & 1 ? high[i] : low[i];
            x += value * load_float(world + 0x10 * i);
            z += value * load_float(world + 0x10 * i + 8);
        }
        const float distance = load_float(camera + kGuiEye + 8) - z;
        if (!(distance > 0.0f)) return false;
        const float place = (x - load_float(camera + kGuiEye)) / (distance * kHalfPage);
        reach.from = std::fmin(reach.from, place);
        reach.to = std::fmax(reach.to, place);
    }
    return true;
}
bool object_on_page(std::uint32_t object, Reach& reach) {
    const std::uint32_t mesh = load(object + kObjectMesh), box = mesh ? load(mesh + kMeshBox) : 0;
    if (!box) return false;
    float low[3], high[3];
    for (int i = 0; i < 3; ++i) {
        const float centre = load_float(box + kBoxCentre + 4 * i), extent = load_float(box + kBoxExtents + 4 * i);
        low[i] = centre - extent;
        high[i] = centre + extent;
    }
    return on_page(low, high, object + kObjectWorld, reach);
}
bool one_colour(std::uint32_t object) {   // no texture, so it can be drawn out
    const std::uint32_t technique = load(object + kObjectTechnique);
    return technique && load(technique + kSamplers) == load(technique + kSamplersEnd);
}

// The view of the scenes shows a part of the page in some of its columns, until this ends.
class PartOfPage {
public:
    PartOfPage(const ppu_context* context, std::uint32_t system) : context_(context), system_(system), view_(load(system + kSystemView)) {
        const bool turned = vm_base[load(view_ + kViewTarget) + kTargetTurned] != 0;   // the picture lies on its side in this target
        word_[0] = view_ + (turned ? kViewY : kViewX);
        word_[1] = word_[0] + kViewSize;
        word_[2] = view_ + kViewMatrix;
        word_[3] = view_ + kViewMatrix + 0x20;
        for (int i = 0; i < 4; ++i) before_[i] = load(word_[i]);
    }
    ~PartOfPage() {
        for (int i = 0; i < 4; ++i) store(word_[i], before_[i]);
        if (!std::uncaught_exceptions()) set();   // the game can jump out of a drawing; the next view sets itself
    }
    PartOfPage(const PartOfPage&) = delete;
    PartOfPage& operator=(const PartOfPage&) = delete;
    int columns() const { return static_cast<int>(before_[1]); }
    void show(int first, int end, float from, float to) {
        const float half = (to - from) / 2.0f;
        store(word_[0], before_[0] + static_cast<std::uint32_t>(first));
        store(word_[1], static_cast<std::uint32_t>(end - first));
        store_float(word_[2], load_float(view_ + kViewMatrix + 0x14) / (kScreen * half));
        store_float(word_[3], (from + to) / 2.0f / half);
        set();
    }

private:
    // A function of the game with a frame and registers of its own.
    void call(void (*function)(ppu_context*), std::uint32_t object, std::uint32_t argument = 0) const {
        ppu_context c = *context_;
        ppu_context* const active = g_active_ctx;
        const std::uint32_t frame = static_cast<std::uint32_t>(context_->gpr[1]) - 0x100;
        store(frame, 0);
        store(frame + 4, static_cast<std::uint32_t>(context_->gpr[1]));
        c.gpr[1] = frame;
        c.gpr[3] = object;
        c.gpr[4] = argument;
        function(&c);
        complete_calls(&c);
        g_active_ctx = active;
    }
    void set() {
        call(func_0079F320, system_, system_ + kSystemView);
        // The target of the view switches the depth writes on. A technique sets its states only when it is bound anew, so
        // View::RenderStart unbinds the last one.
        if (const std::uint32_t technique = load(system_ + kSystemTechnique)) {
            call(func_007BC87C, technique);
            store(system_ + kSystemTechnique, 0);
        }
        // The game keeps the products of these matrices with the one of the object until another object comes.
        for (int i = 0; i < 3; ++i) vm_base[system_ + kSystemWorldChanged + i] = 1;
    }
    const ppu_context* context_;
    std::uint32_t system_, view_, word_[4], before_[4];
};

}  // namespace

void motorstorm_sys_aspect_ratio(ppu_context* context) {
    game_original_sys_aspect_ratio(context);
    const float aspect = rsx_d3d12_picture_aspect();
    if (aspect > 0.0f) context->fpr[1] = aspect;
}

void motorstorm_prim2d_point(ppu_context* context) {
    const std::uint32_t prim = static_cast<std::uint32_t>(context->gpr[3]), point = static_cast<std::uint32_t>(context->gpr[4]);
    game_original_prim2d_point(context);
    const float part = middle();
    if (part < 1.0f && !whole_width && of_interface(prim)) store_float(point, load_float(point) * part);
}

void motorstorm_prim2d_rect(ppu_context* context) {
    const std::uint32_t prim = static_cast<std::uint32_t>(context->gpr[3]);
    const std::uint32_t first = static_cast<std::uint32_t>(context->gpr[4]), last = static_cast<std::uint32_t>(context->gpr[5]);
    whole_width = load_float(first) <= 0.0f && (load_float(last) + 1.0f) * load_float(prim + kPrimPixel) >= 1.0f;
    game_original_prim2d_rect(context);
    complete_calls(context);
    whole_width = false;
}

void motorstorm_prim2d_scissor(ppu_context* context) {
    const std::uint32_t prim = static_cast<std::uint32_t>(context->gpr[3]);
    const float part = middle();
    if (part < 1.0f && of_interface(prim)) {
        const float x = static_cast<float>(context->fpr[1]), width = static_cast<float>(context->fpr[3]), screen = 1.0f / load_float(prim + kPrimPixel);
        if (x > 0.0f || x + width < screen) {   // else it is open over the whole width
            context->fpr[1] = x * part + screen * (1.0f - part) / 2.0f;
            context->fpr[3] = width * part;
        }
    }
    game_original_prim2d_scissor(context);
}

void motorstorm_prim2d_corners(ppu_context* context) {
    const float part = middle();
    if (part == 1.0f) {
        game_original_prim2d_corners(context);
        return;
    }
    std::uint32_t corner[4];
    float x[4];
    for (int i = 0; i < 4; ++i) {
        corner[i] = static_cast<std::uint32_t>(context->gpr[4 + i]);
        x[i] = load_float(corner[i]);
    }
    for (int i = 0; i < 4; ++i) store_float(corner[i], x[i] * part);
    game_original_prim2d_corners(context);
    complete_calls(context);
    for (int i = 0; i < 4; ++i) store_float(corner[i], x[i]);
}

void motorstorm_scene_object(ppu_context* context) {
    const std::uint32_t object = static_cast<std::uint32_t>(context->gpr[3]), executor = static_cast<std::uint32_t>(context->gpr[4]);
    const float part = middle();
    Reach reach;
    if (part == 1.0f || !object_on_page(object, reach) || !(reach.beside_page() || (reach.whole_page() && one_colour(object)))) {
        game_original_scene_object(context);
        return;
    }
    if (reach.beside_page()) return;
    PartOfPage view(context, load(executor + kExecutorSystem));
    const auto draw = [&](int first, int end, float from, float to) {
        view.show(first, end, from, to);
        ppu_context c = *context;
        ppu_context* const active = g_active_ctx;
        game_original_scene_object(&c);
        complete_calls(&c);
        g_active_ctx = active;
    };
    const int columns = view.columns(), side = static_cast<int>(std::ceil(static_cast<float>(columns) * (1.0f - part) / 2.0f));
    const float edge = (1.0f - 2.0f * static_cast<float>(side) / static_cast<float>(columns)) / part;   // of the page, in whole columns
    draw(0, side, -1.0f, -0.9f);   // the last tenth of the bar, drawn out: a bar with a hole for the logo is whole there
    draw(columns - side, columns, 0.9f, 1.0f);
    draw(side, columns - side, -edge, edge);
}

void motorstorm_scene_text(ppu_context* context) {
    const std::uint32_t font = static_cast<std::uint32_t>(context->gpr[3]), technique = static_cast<std::uint32_t>(context->gpr[4]);
    const int glyphs = static_cast<int>(context->gpr[5]);
    if (technique == font + kFontScene && middle() < 1.0f) {
        const std::uint32_t first = load(font + kFontGlyphs) - static_cast<std::uint32_t>(glyphs) * kGlyph;
        const float scale = static_cast<float>(context->fpr[1]);
        float low[3] = {1e30f, 1e30f, 0.0f}, high[3] = {-1e30f, -1e30f, 0.0f};
        for (int i = 0; i < 2 * glyphs; ++i) {   // two opposite corners of each glyph
            const std::uint32_t corner = first + static_cast<std::uint32_t>(i / 2) * kGlyph + (i & 1 ? kGlyphLast : 0);
            for (int axis = 0; axis < 2; ++axis) {
                const float value = load_float(corner + 4 * axis) * scale;
                low[axis] = std::fmin(low[axis], value);
                high[axis] = std::fmax(high[axis], value);
            }
        }
        Reach reach;
        if (on_page(low, high, static_cast<std::uint32_t>(context->gpr[8]), reach) && reach.beside_page()) {
            store(font + kFontGlyphs, first);   // the next text takes the place of its glyphs
            return;
        }
    }
    game_original_scene_text(context);
}
