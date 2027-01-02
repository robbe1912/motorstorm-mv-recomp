// A picture with another shape than 16:9 (RSX_ASPECT, ASPECT RATIO in SETTINGS).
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
//
// The parts of the race HUD can stand at the edges of the picture instead of the edges of the page (hud_place.h). The game
// has a list of them, OsdSystemEntity, and puts each into a group by its name (SetMeshFlags). A part of the groups at the
// left or the right is moved sideways for the time of its drawing. The Time Trial has two lists besides, which are flat:
// the split times in the left half and the best times in the right one.
#include "motorstorm/hud_place.h"
#include "motorstorm/pause_camera.h"
#include "motorstorm/trial_brushes.h"
#include "ppu_recomp.h"

#include <cmath>
#include <cstdint>
#include <cstring>
#include <exception>
#include <vector>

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
void game_original_hud_parts(ppu_context*);          // OsdSystemComponent::RenderOSD(list, view): collects what the HUD shows
void game_original_hud_text(ppu_context*);           // FontRenderable::Draw3D(string, font, scale, matrix, ...): one line
void game_original_hud_lines(ppu_context*);         // FontRenderable::DrawMultiline3D(const char*, ...): several lines
void game_original_trial_lists(ppu_context*);        // TimeAttack::osdRender(RenderCallbackInfo&): the two lists, and the next one from inside
void game_original_mode_bar(ppu_context*);           // DlcMode::osdRender(RenderCallbackInfo&): the bar with the places on the track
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
constexpr std::uint32_t kSystemWorld = 0x30, kTechniqueWorldChanged = 0x29;   // the matrix of the object that is drawn, a copy
constexpr std::uint32_t kViewTarget = 0x8, kViewX = 0x1C, kViewY = 0x20, kViewSize = 0x8, kViewMatrix = 0xF0, kTargetTurned = 0x68;
constexpr std::uint32_t kFontGlyphs = 0x6C, kFontScene = 0x88, kGlyph = 0x50, kGlyphLast = 0x28;   // the end of the glyphs so far; the technique for scenes

// OsdSystemComponent, the HUD of a race. Its entities are the pictures and the texts of its scene, in that order each.
constexpr std::uint32_t kHud = 0x10138D98;                             // g_pOsdSystem
constexpr std::uint32_t kHudScene = 0x0, kHudEntities = 0x664, kHudEntitiesEnd = 0x668;
constexpr std::uint32_t kEntity = 0x94, kEntityGroup = 0x40, kEntityKind = 0x44, kEntityText = 0x84;   // the size of one; kind 0: a picture, 1: a text
constexpr std::uint32_t kSceneObjects = 0x30, kSceneObjectsEnd = 0x34, kSceneResource = 0x4C;          // GuiScene
constexpr std::uint32_t kResourceTexts = 0x6C, kText = 0x70, kTextString = 0x8, kTextRoom = 0x1C;      // SceneResource, its texts
constexpr std::uint32_t kShortString = 15;                             // up to this room a string lies in the text itself
// The groups of SetMeshFlags: lap 0x2, position 0x4, boost 0x8 and 0x100000, time 0x20, best time 0x200000.
constexpr std::uint32_t kLeftGroups = 0x100008, kRightGroups = 0x200026;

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

// The parts of the HUD that stand at an edge of the picture. The game collects its HUD once in each frame, draws the texts
// at once and the pictures later in the same frame.
class HudParts {
public:
    void collect(std::uint32_t component) {
        clear();
        const std::uint32_t scene = load(component + kHudScene), resource = scene ? load(scene + kSceneResource) : 0;
        if (!resource) return;
        scene_ = scene;
        const std::uint32_t objects = load(scene + kSceneObjects), texts = load(resource + kResourceTexts);
        const std::uint32_t count = (load(scene + kSceneObjectsEnd) - objects) / 4;
        std::uint32_t picture = 0;
        for (std::uint32_t entity = load(component + kHudEntities), end = load(component + kHudEntitiesEnd); entity != end; entity += kEntity) {
            const std::uint32_t kind = load(entity + kEntityKind), group = load(entity + kEntityGroup);
            const int side = group & kLeftGroups ? -1 : group & kRightGroups ? 1 : 0;
            if (kind == 0) {
                if (side && picture < count) pictures_.push_back({objects + 4 * picture, load(objects + 4 * picture), side});
                ++picture;
            } else if (kind == 1 && side) {
                texts_.push_back({texts + kText * load(entity + kEntityText), 0, side});
            }
        }
    }
    void clear() {
        pictures_.clear();
        texts_.clear();
    }
    void end_of_texts() { texts_.clear(); }
    // -1: at the left edge, 1: at the right one, 0: no such part.
    int side_of_picture(std::uint32_t object) const {
        for (const Part& part : pictures_) {
            if (part.object != object) continue;
            const std::uint32_t component = load(kHud);   // the game throws its HUD away after the race
            return component && load(component + kHudScene) == scene_ && load(part.at) == object ? part.side : 0;
        }
        return 0;
    }
    int side_of_text(std::uint32_t string) const {
        for (const Part& part : texts_)
            if (string == (load(part.at + kTextRoom) > kShortString ? load(part.at + kTextString) : part.at + kTextString)) return part.side;
        return 0;
    }

private:
    struct Part { std::uint32_t at, object; int side; };
    std::uint32_t scene_ = 0;
    std::vector<Part> pictures_, texts_;
};
thread_local HudParts hud;       // the main thread draws the scenes
thread_local int text_side;      // of the text that Draw3D or DrawMultiline3D draws

// A part of the HUD stands at its edge of the picture until this ends. world is the matrix that the drawing takes.
class AtEdge {
public:
    AtEdge(std::uint32_t world, int side, float part) : place_(world + 0x30), before_(load(place_)) {
        const float distance = load_float(load(kCameraSystem) + kGuiEye + 8) - load_float(world + 0x38);
        store_float(place_, load_float(place_) + static_cast<float>(side) * (1.0f / part - 1.0f) * distance * kHalfPage);
    }
    ~AtEdge() { store(place_, before_); }
    AtEdge(const AtEdge&) = delete;
    AtEdge& operator=(const AtEdge&) = delete;

private:
    std::uint32_t place_, before_;
};

// The products of the system with the matrix of an object are old, those of the technique that is bound too.
void products_are_old(std::uint32_t system) {
    for (int i = 0; i < 3; ++i) vm_base[system + kSystemWorldChanged + i] = 1;
    if (const std::uint32_t technique = load(system + kSystemTechnique)) vm_base[technique + kTechniqueWorldChanged] = 1;
}

// The same for a picture. RenderCommandExecutor::Execute gives the renderer a copy of the matrix of an object, and marks the
// products with the old one, right before the object draws itself.
class PictureAtEdge {
public:
    PictureAtEdge(std::uint32_t system, int side, float part) : system_(system), moved_(system + kSystemWorld, side, part) {}
    ~PictureAtEdge() { products_are_old(system_); }   // those with the moved one
    PictureAtEdge(const PictureAtEdge&) = delete;
    PictureAtEdge& operator=(const PictureAtEdge&) = delete;

private:
    std::uint32_t system_;
    AtEdge moved_;
};

// The same for a picture that goes down by some lines of the page: a brush of the Time Trial.
class PictureAtLine {
public:
    PictureAtLine(std::uint32_t system, int down) : system_(system), place_(system + kSystemWorld + 0x34), before_(load(place_)) {
        store_float(place_, load_float(place_) + trial_brushes::up(system + kSystemWorld, down));
        products_are_old(system_);
    }
    ~PictureAtLine() {
        store(place_, before_);
        products_are_old(system_);
    }
    PictureAtLine(const PictureAtLine&) = delete;
    PictureAtLine& operator=(const PictureAtLine&) = delete;

private:
    std::uint32_t system_, place_, before_;
};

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
    if (part == 1.0f || whole_width || !of_interface(prim)) return;
    const float x = load_float(point);
    store_float(point, x * part + (hud_place::flat_at_edges ? std::copysign(1.0f - part, x) : 0.0f));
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
            const float side = !hud_place::flat_at_edges ? 0.0f : 2.0f * x + width < screen ? -1.0f : 1.0f;
            context->fpr[1] = x * part + screen * (1.0f - part) / 2.0f * (1.0f + side);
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
    bool brush = false;
    for (std::size_t i = 0; i < trial_brushes::brushes.size(); ++i) {
        const trial_brushes::Brush one = trial_brushes::brushes[i];
        if (one.object != object) continue;
        brush = true;
        const PictureAtLine moved(load(executor + kExecutorSystem), one.down);
        ppu_context c = *context;
        ppu_context* const active = g_active_ctx;
        game_original_scene_object(&c);
        complete_calls(&c);
        g_active_ctx = active;
    }
    if (brush) return;
    const float part = middle();
    Reach reach;
    if (part == 1.0f || !object_on_page(object, reach)) {
        game_original_scene_object(context);
        return;
    }
    if (reach.beside_page()) return;
    if (const int side = hud.side_of_picture(object)) {
        const PictureAtEdge moved(load(executor + kExecutorSystem), side, part);
        game_original_scene_object(context);
        complete_calls(context);
        return;
    }
    if (!reach.whole_page() || !one_colour(object)) {
        game_original_scene_object(context);
        return;
    }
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
    const float part = middle();
    if (technique == font + kFontScene && part < 1.0f) {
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
        if (text_side) {
            const AtEdge moved(static_cast<std::uint32_t>(context->gpr[8]), text_side, part);
            game_original_scene_text(context);
            complete_calls(context);
            return;
        }
    }
    game_original_scene_text(context);
}

void motorstorm_hud_parts(ppu_context* context) {
    if (middle() < 1.0f && hud_place::edges()) hud.collect(static_cast<std::uint32_t>(context->gpr[3]));
    else hud.clear();
    struct Texts {
        ~Texts() { hud.end_of_texts(); }
    } const drawn_until_here;
    const trial_brushes::Shown brushes;
    game_original_hud_parts(context);
    complete_calls(context);
}

// A text of a scene is one line, or several ones with a width of their own (its byte +0x44). Each way is a function.
static void text_of_hud(ppu_context* context, void (*original)(ppu_context*)) {
    struct Text {
        explicit Text(int side) { text_side = side; }
        ~Text() { text_side = 0; }
    } const text(hud.side_of_text(static_cast<std::uint32_t>(context->gpr[4])));
    original(context);
    complete_calls(context);
}
void motorstorm_hud_text(ppu_context* context) { text_of_hud(context, game_original_hud_text); }
void motorstorm_hud_lines(ppu_context* context) { text_of_hud(context, game_original_hud_lines); }

void motorstorm_trial_lists(ppu_context* context) {
    const hud_place::FlatAtEdges lists(hud_place::edges());
    const pause_camera::OutOfPicture out(context);
    game_original_trial_lists(context);
    complete_calls(context);
}

void motorstorm_mode_bar(ppu_context* context) {
    const hud_place::FlatAtEdges middle(false);
    game_original_mode_bar(context);
    complete_calls(context);
}
