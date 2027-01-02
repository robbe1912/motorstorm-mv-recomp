// The race of WRECKREATION (MS_WRECKREATION, src/wreckreation.h).
//
// START RACE uses the race setup of the festival, LoadGameState::SetupGame. It asks for a
// race description and for a start grid. In the mode Wreckreation the game has neither, so
// both come from here: the description of a festival race with the chosen time of day, with
// the chosen number of laps, and a grid of drawn rivals with the player at the end. The page
// Loading then runs the race and comes back to the options.
//
// What this mode leaves open is closed here, only while it runs (`ours`): the rubber band
// of the rivals, the loading picture, and the vehicles that the festival has not given yet.
//
// TIME TRIAL is a mode that the game has complete, with ghosts and best times. It belongs to
// the same pages, and only its own page starts it (wreckreation_time_trial).
//
// It has a ghost of each class, which drives the best lap of that class. The game also puts in
// those without a lap. Nobody drives them, and it hides them only until the start: then seven
// vehicles stand around or roll down the hills. A lap of this race can only be one of the
// player's class. So the other ghosts without a lap do not come at all (their places show the
// ghost of the player's class, because the game looks at all seven), and that one stays hidden
// until it has a lap.
#include "ghost_effects.h"
#include "ghost_volumes.h"
#include "guest_call.h"
#include "wreckreation_menu.h"
#include "../wreckreation.h"

#include <cstdio>
#include <string>
#include <vector>

void game_original_race_info(ppu_context*);            // LoadGameState::getRaceInfo() const
void game_original_race_grid(ppu_context*);            // Organiser::GetGrid(int)
void game_original_event_file(ppu_context*);           // AIHelperSystems::FileParser::EventSpecificLoading(std::string&)
void game_original_loading_picture(ppu_context*);      // DLC_Loading::showLoadingScreen()
void game_original_vehicle_liveries(ppu_context*);     // Organiser::GetLiveries(int, int, std::vector<int>&, LiveryMask, bool) const
void game_original_flocking_response(ppu_context*);    // DRIVER::GetFlockingResponse(float&, float&, float&, float&)
void game_original_create_player(ppu_context*);        // GameManager::CreatePlayer(bool, const char* name, const char*, const char* vehicle, const char*)
void game_original_trial_execute(ppu_context*);        // TimeAttack::execute()
void game_original_world_update(ppu_context*);         // MotorStormRender::worldUpdate()
void game_original_continual_effects(ppu_context*);    // VehicleComponent::UpdateContinualEffects(), see motorstorm_ghost_turn
void game_original_render_world(ppu_context*);         // MotorStormRender::viewRenderWorld()
void game_original_shadow_list(ppu_context*);          // ShadowScene::RenderListBuild(RenderList*, View, int)
void game_original_engine_sound(ppu_context*);         // VehicleAudioSystem::UpdateVehicle(UpdateParams&)
void game_original_tyre_sound(ppu_context*);           // SurfaceAudioManager::UpdateState(int, SurfaceAudioProcessInfo&)
void game_original_world_transforms(ppu_context*);     // MotorStormRender::EvaluateWorldTransforms()
void game_original_view_execute(ppu_context*);         // evo::renderer::View::Execute(const Renderable&)
void game_original_wheel_effect(ppu_context*);         // ParticleEffects::WheelCollision(int, wheelCollisionInfo&)
void game_original_effect(ppu_context*);               // ParticleEffects::Generate(int, generateInfo)
void game_original_hit_event(ppu_context*);            // WorldCollisionListener::ProcessEvent(damage_info_struct&)
void game_original_box_debris(ppu_context*);           // VehicleComponent::boxDebris(DebrisType, ...)
void game_original_hit_sound(ppu_context*);            // AudioCallbacks::OnAudioCPConfirmedCallback(hkContactPointConfirmedEvent&, ContactPointInfoItem&, float, unsigned)
void game_original_dark_patches(ppu_context*);         // AmbOccVolRenderManager::Render
void func_00031BA8(ppu_context*);   // std::string::assign(const std::string&, unsigned, unsigned)
void func_00151C60(ppu_context*);   // AIDriverState::SetCatchup(bool)
void func_002C63DC(ppu_context*);   // PageManager::Show(DLCPage, const PageParams*)
void func_002DF090(ppu_context*);   // operator new(size)
void func_002E17AC(ppu_context*);   // DLC_TimeTrial::HandleEvent(Event)
void func_00306F24(ppu_context*);   // TimeAttack::turnGhostOff(int)
void func_008B0D44(ppu_context*);            // VehicleAudioSystem::VehicleReset(int)
void func_0088E658(ppu_context*);            // SurfaceAudioManager::ResetState(int)
void func_003571F0(ppu_context*);   // Organiser::SetPlayerVehicleFilename(const char*)
void func_00357B60(ppu_context*);   // Organiser::GetCharacterRecord(const char*, const CharacterRecord**)
void func_00517060(ppu_context*);   // LoadGameState::SetupGame()
void func_006266C8(ppu_context*);   // the table of the vehicles, from their system
void func_00629048(ppu_context*);   // a vehicle in it, by its number, or 0

namespace {

using guest::call;
using guest::load;
using guest::store;

constexpr std::uint32_t kPageManager = 0x10138CD0, kOrganiser = 0x10138D18;
constexpr std::uint32_t kStates = 0x10139F14, kStatesInside = 0x29B0, kLoadState = 0xD0;   // the state machine; its LoadGameState
constexpr std::uint32_t kPictureOfFestival = 0x1013BB8C, kPictureOfPages = 0x10139EF4;     // std::string: the picture that is in the scene
constexpr std::uint32_t kParamsTable = 0x10063168, kParamsBytes = 0xC;                      // PageParams: its virtual functions
constexpr std::uint32_t kPageShown = 0x28, kNextParams = 0x38;                              // PageManager
constexpr int kLoadingPage = 2, kVehiclePage = 3, kOptionsPage = 4, kNoPage = -1;
constexpr std::uint32_t kNothing = 0x30;                                                    // an event
constexpr std::uint32_t kWorldNames = 0x100663B8;                                           // eight texts, by the number of the track
constexpr std::uint32_t kGhosts = 0x1013A7A0, kNoGhost = 0xFFFFFFFF;                         // g_ghostEntityID: one of each class, or -1
constexpr std::uint32_t kGhostVehicles = 0x100658C0;                                         // g_defaultGhostVehicleName: for a class without a lap
constexpr int kGhostCount = 7;
constexpr std::uint32_t kBestLaps = 0x1013A12C, kTrackBytes = 0x7B0, kLapBytes = 0x5C;       // g_pBestTrackTimes: the best lap of each class on each track
constexpr std::uint32_t kLapWay = 0x74, kLapShown = 0x7C;                                    // where its way is, or 0; and whether its ghost is switched on
constexpr std::uint32_t kTrialTrack = 0xAC8;                                                 // TimeAttack: the number of the track in that table
// TimeAttack::turnGhostOff only sets the visibility of the ghost to 0, but the ghost material of the disc draws each ghost
// with 0.15, whatever its visibility is. So a ghost with 0 is left out of the drawing here, and out of the shadows.
constexpr std::uint32_t kVehicles = 0x10138EF0, kVisibility = 0x51C;                         // the system; a float of a vehicle
constexpr std::uint32_t kDrawnVehicles = 0x32C, kDrawnLists = 0x180;                         // MotorStormRender: numbers of vehicles, or -1; object lists
constexpr std::uint32_t kFirstList = 2, kDrawnCount = 16;                                    // the lists of the vehicles come after two others
constexpr std::uint32_t kBoostsAtOnce = 0xE6;                                                 // a byte of a vehicle: no wait for the boost at the start
constexpr std::uint32_t kFirstVehicle = 0xF0C0FF;                                            // the sound systems count the vehicles of GameVehicleSystem from this number
constexpr std::uint32_t kDrivenNumber = 0xEC, kShape = 0x130, kInstance = 0x314;             // a vehicle: its number there; its evo::motorstorm::Vehicle, and the SceneObjectInstance in that
constexpr std::uint32_t kCharacters = 0x10138E78, kAllCharacters = 0x18;                      // evo::game::CharacterSystem; its vector of characters
constexpr std::uint32_t kCharacterVehicle = 0x310, kCharacterInstance = 0x90;                // a character: the number of its vehicle; its SceneObjectInstance
constexpr std::uint32_t kEntity = 0x2C;                                                       // a vehicle: its own number
constexpr std::uint32_t kFirstBody = 0x28, kSecondBody = 0x2C;                               // damage_info_struct: two rigid bodies
constexpr std::uint32_t kFirstOfPoint = 0xC, kSecondOfPoint = 0x10;                          // ContactPointInfoItem: the same
constexpr std::uint32_t kProperties = 0x4C, kPropertyBytes = 0x10, kPropertyValue = 0xC;     // hkRigidBody: array of properties: a key, and a value
constexpr std::uint32_t kEntityKey = 0, kTypeKey = 1, kVehicleType = 1;
constexpr std::uint32_t kEffectVehicles = 0x15C, kBoosts = 0x438;                             // MotorStormRender: vector of numbers; a byte of a vehicle
constexpr std::uint32_t kShadowRender = 0x4;                                                  // ShadowScene: its MotorStormRender
constexpr std::uint32_t kListViews = 0x80, kViewNumber = 0x410;                              // SceneObjectList: one view of it for each View
constexpr std::uint32_t kSolidParts = 0x30, kClearParts = 0xA0;                              // the Renderables of a view of a list
constexpr std::uint32_t kTrialPages = 0x58, kTrialWorld = 0x6C, kTrialSky = 0x70;           // DLC_TimeTrial

// The Organiser: the mode, the ticket and its race; the player's class and vehicle.
constexpr std::uint32_t kMode = 0x4, kTicket = 0x8, kRace = 0xC, kPlayerClass = 0x2C, kPlayerVehicle = 0x30;
constexpr std::uint32_t kTickets = 0x138, kGrids = 0x1B0;   // tables: begin and end
constexpr std::uint32_t kOwnRace = 0x2A8;                   // the race description of this mode
constexpr std::uint32_t kGrid = 0x2D0, kGridCount = 0x378;  // the grid of the next race: a name and a 0 for each place
constexpr int kGridPlaces = 21;
constexpr std::uint32_t kWreckreationMode = 2;
// A row of the ticket table and the race description in it.
constexpr std::uint32_t kTicketBytes = 0x40, kInfo = 0x18, kInfoBytes = 0x28, kInfoLaps = 0xC, kInfoSky = 0x20;

// The rubber band: a driver and its state, and in that how far it is ahead, its limit of speed, and whether it catches up.
constexpr std::uint32_t kDriverState = 0x25C, kAhead = 0x94, kTopSpeed = 0xBC, kCatchesUp = 0x4;

bool setting_up;                   // SetupGame runs for our race
bool trial;                        // the last start was a Time Trial: that race is the one of the game
std::uint32_t ghost = kNoGhost;    // one that is there
std::vector<std::uint32_t> grid;   // names of the rivals, the player, and "none"
struct {
    bool held;
    std::uint32_t mode, ticket, race, player_class;
    std::string vehicle;
} festival;

bool ours() {
    const std::uint32_t organiser = load(kOrganiser), pages = load(kPageManager);
    return wreckreation::enabled() && !trial && organiser && pages && load(organiser + kMode) == kWreckreationMode &&
           load(pages + kPageShown) == static_cast<std::uint32_t>(kLoadingPage);
}

// The names of the festival grids are texts of the game that stay, so the new grid points to them.
bool draw_grid(std::uint32_t organiser) {
    std::vector<std::string> names;
    std::vector<std::uint32_t> places;
    std::uint32_t player = 0, none = 0;
    for (std::uint32_t at = load(organiser + kGrids); at < load(organiser + kGrids + 4); at += 4) {
        const std::uint32_t text = load(at);
        const std::string name = guest::chars(text);
        if (name == "player") player = text;
        else if (name == "none") none = text;
        else { names.push_back(name); places.push_back(text); }
    }
    if (!player || !none) return false;
    grid.clear();
    for (const std::string& rival : wreckreation::draw(names))
        grid.push_back(places[std::find(names.begin(), names.end(), rival) - names.begin()]);
    if (grid.empty()) return false;
    grid.push_back(player);
    grid.resize(kGridPlaces, none);
    return true;
}

// A race needs a vehicle of an allowed class and a sky. The tickets of the festival have each sky: the row of the first
// race under it, or 0.
std::uint32_t ready(const ppu_context* context, std::uint32_t organiser, const wreckreation::Choice& w) {
    if (!wreckreation::vehicle_fits() ||
        !call(context, func_00357B60, {organiser, w.vehicle.c_str(), guest::room(context)})) return 0;
    std::uint32_t ticket = load(organiser + kTickets);
    const std::uint32_t end = load(organiser + kTickets + 4);
    while (ticket < end && std::strcmp(guest::chars(load(ticket + kInfo + kInfoSky)), w.sky)) ticket += kTicketBytes;
    if (ticket < end) return ticket;
    std::fprintf(stderr, "[wreck] no race with %s\n", w.sky);
    return 0;
}

std::uint32_t ghost_of(int number) { return load(kGhosts + 4 * static_cast<std::uint32_t>(number)); }
// The vehicle comes from the list that the game takes for the places without a lap, not from a lap or from the player.
bool without_lap(std::uint32_t vehicle) {
    for (int i = 0; i < kGhostCount; ++i)
        if (vehicle == load(kGhostVehicles + 4 * static_cast<std::uint32_t>(i))) return true;
    return false;
}
void hide_ghosts(const ppu_context* context, std::uint32_t mode) {
    const std::uint32_t table = load(kBestLaps), track = load(mode + kTrialTrack);
    if (!table || static_cast<std::int32_t>(track) < 0) return;
    bool shown[kGhostCount];
    for (int i = 0; i < kGhostCount; ++i) {
        const std::uint32_t lap = table + track * kTrackBytes + static_cast<std::uint32_t>(i) * kLapBytes;
        shown[i] = load(lap + kLapWay) && load(lap + kLapShown);
    }
    for (int i = 0; i < kGhostCount; ++i) {
        bool drives = ghost_of(i) == kNoGhost;
        for (int j = 0; j < kGhostCount; ++j) drives = drives || (shown[j] && ghost_of(j) == ghost_of(i));
        if (!drives) call(context, func_00306F24, {mode, i});
    }
}

// The object lists of the ghosts that are switched off, while the game draws the world.
std::uint32_t hidden[kGhostCount];
int hidden_count = 0;
bool is_ghost(std::uint32_t number) {
    for (int i = 0; i < kGhostCount; ++i) if (ghost_of(i) == number) return true;
    return false;
}
bool is_ghost_of_trial(std::uint32_t number) { return wreckreation::enabled() && trial && number != kNoGhost && is_ghost(number); }

// A ghost makes no sound: its engine and its tyres are put to rest once, and then they get no news of it. The sound
// systems know a vehicle by its number in GameVehicleSystem, not by the one in the table of the ghosts.
std::vector<std::uint32_t> quiet, quiet_engines, quiet_tyres;
bool is_quiet(std::uint32_t number) { return trial && std::find(quiet.begin(), quiet.end(), number) != quiet.end(); }
bool first_of(std::vector<std::uint32_t>& numbers, std::uint32_t number) {
    if (std::find(numbers.begin(), numbers.end(), number) != numbers.end()) return false;
    numbers.push_back(number);
    return true;
}
// Before each update of the world, which has the sounds and the effects, and the picture after it. Each vehicle also shows or takes away the seconds to the boost, and TimeAttack::init lets only the
// player boost at once: so the ghosts may do that too.
void know_ghosts(const ppu_context* context) {
    const std::uint32_t system = load(kVehicles), vehicles = system ? call(context, func_006266C8, {system}) : 0;
    static std::vector<std::uint32_t> known;
    std::vector<std::uint32_t> now, sounds;
    for (int i = 0; i < kGhostCount; ++i) {
        const std::uint32_t number = ghost_of(i);
        const std::uint32_t vehicle = trial && vehicles && number != kNoGhost ? call(context, func_00629048, {vehicles, number}) : 0;
        const std::uint32_t shape = vehicle ? load(vehicle + kShape) : 0;
        ghost_volumes::instances[static_cast<std::size_t>(i)] = shape ? load(shape + kInstance) : 0;
        ghost_effects::numbers[static_cast<std::size_t>(i)] = vehicle ? number : 0;
        if (!vehicle) continue;
        vm_base[vehicle + kBoostsAtOnce] = 1;
        now.push_back(number);
        sounds.push_back(load(vehicle + kDrivenNumber));
    }
    std::size_t rider = kGhostCount;
    if (const std::uint32_t characters = now.empty() ? 0 : load(kCharacters)) {
        const std::uint32_t end = load(characters + kAllCharacters + 4);
        for (std::uint32_t at = load(characters + kAllCharacters); at && at < end && rider < ghost_volumes::instances.size(); at += 4) {
            const std::uint32_t one = load(at);
            if (one && std::find(now.begin(), now.end(), load(one + kCharacterVehicle)) != now.end())
                ghost_volumes::instances[rider++] = load(one + kCharacterInstance);
        }
    }
    while (rider < ghost_volumes::instances.size()) ghost_volumes::instances[rider++] = 0;
    if (now != known) {   // new vehicles have the old numbers of the sound systems
        quiet_engines.clear();
        quiet_tyres.clear();
    }
    known = now;
    quiet = sounds;
}
bool is_switched_off(const ppu_context* context, std::uint32_t vehicles, std::uint32_t number) {
    if (number == kNoGhost || !is_ghost(number)) return false;
    const std::uint32_t vehicle = call(context, func_00629048, {vehicles, number});
    return vehicle && !(load(vehicle + kVisibility) << 1);   // 0.0 or -0.0
}
class HiddenGhosts {
public:
    HiddenGhosts(const ppu_context* context, std::uint32_t render) {
        const std::uint32_t system = load(kVehicles), lists = load(render + kDrawnLists);
        if (!system || !lists) return;
        const std::uint32_t vehicles = call(context, func_006266C8, {system});
        for (std::uint32_t i = 0; i < kDrawnCount && hidden_count < kGhostCount; ++i) {
            if (is_switched_off(context, vehicles, load(render + kDrawnVehicles + 4 * i))) hidden[hidden_count++] = load(load(lists) + 4 * (kFirstList + i));
        }
    }
    ~HiddenGhosts() { hidden_count = 0; }
    HiddenGhosts(const HiddenGhosts&) = delete;
    HiddenGhosts& operator=(const HiddenGhosts&) = delete;
};
// While it lives, the places of all ghosts are empty: the game makes no shadow for an empty place.
class NoShadows {
public:
    explicit NoShadows(std::uint32_t render) {
        if (!render) return;
        for (std::uint32_t i = 0; i < kDrawnCount; ++i) {
            const std::uint32_t place = render + kDrawnVehicles + 4 * i, number = load(place);
            if (!is_ghost_of_trial(number)) continue;
            store(place, kNoGhost);
            taken_.push_back({place, number});
        }
    }
    ~NoShadows() { for (const Taken& one : taken_) store(one.place, one.number); }
    NoShadows(const NoShadows&) = delete;
    NoShadows& operator=(const NoShadows&) = delete;

private:
    struct Taken { std::uint32_t place, number; };
    std::vector<Taken> taken_;
};
// The game goes through a vector of vehicles for the flames of the boost, the dust, the debris and the spray. While this
// lives, the ghosts are not in it. Before that, each of them comes once with its boost off: that puts its flames out.
class NoEffects {
public:
    NoEffects(const ppu_context* context, std::uint32_t render) : render_(render), begin_(load(render + kEffectVehicles)), end_(load(render + kEffectVehicles + 4)) {
        const std::uint32_t system = load(kVehicles);
        if (!system || !begin_) return;
        const std::uint32_t vehicles = call(context, func_006266C8, {system});
        static std::vector<std::uint32_t> dark;   // their flames are out
        std::vector<std::uint32_t> now, stay;
        for (std::uint32_t at = begin_; at < end_; at += 4) {
            const std::uint32_t number = load(at);
            all_.push_back(number);
            if (!is_ghost_of_trial(number) || !call(context, func_00629048, {vehicles, number})) {
                stay.push_back(number);
                continue;
            }
            now.push_back(number);
            if (std::find(dark.begin(), dark.end(), number) != dark.end()) continue;
            stay.push_back(number);
            const std::uint32_t boosts = call(context, func_00629048, {vehicles, number}) + kBoosts;
            boosts_.push_back({boosts, vm_base[boosts]});
            vm_base[boosts] = 0;
        }
        dark = now;
        for (std::size_t i = 0; i < stay.size(); ++i) store(begin_ + 4 * static_cast<std::uint32_t>(i), stay[i]);
        store(render_ + kEffectVehicles + 4, begin_ + 4 * static_cast<std::uint32_t>(stay.size()));
    }
    ~NoEffects() {
        for (std::size_t i = 0; i < all_.size(); ++i) store(begin_ + 4 * static_cast<std::uint32_t>(i), all_[i]);
        store(render_ + kEffectVehicles + 4, end_);
        for (const Boost& one : boosts_) vm_base[one.place] = one.value;
    }
    NoEffects(const NoEffects&) = delete;
    NoEffects& operator=(const NoEffects&) = delete;

private:
    struct Boost { std::uint32_t place; std::uint8_t value; };
    std::uint32_t render_, begin_, end_;
    std::vector<std::uint32_t> all_;
    std::vector<Boost> boosts_;
};
bool of_hidden_ghost(std::uint32_t view, std::uint32_t parts) {
    for (int i = 0; i < hidden_count; ++i) {
        const std::uint32_t own = load(load(hidden[i] + kListViews) + 4 * load(view + kViewNumber));
        if (parts == own + kSolidParts || parts == own + kClearParts) return true;
    }
    return false;
}

// The other effects of a vehicle: the dirt of its wheels, the dust and the lumps where it hits something, and the sound
// of that. A rigid body has the number of its vehicle.
bool is_body_of_ghost(std::uint32_t body) {
    if (!body) return false;
    const std::uint32_t properties = load(body + kProperties), count = load(body + kProperties + 4);
    std::uint32_t number = kNoGhost, type = 0;
    for (std::uint32_t i = 0; properties && i < count && i < 16; ++i) {
        const std::uint32_t one = properties + i * kPropertyBytes, key = load(one);
        if (key == kEntityKey) number = load(one + kPropertyValue);
        if (key == kTypeKey) type = load(one + kPropertyValue);
    }
    return type == kVehicleType && is_ghost_of_trial(number);
}

struct Setup {
    Setup() { setting_up = true; }
    ~Setup() { setting_up = false; }
};

}  // namespace

bool wreckreation_start(const ppu_context* context) {
    const wreckreation::Choice w = wreckreation::choice();
    const std::uint32_t organiser = load(kOrganiser), ticket = ready(context, organiser, w);
    if (!ticket || !draw_grid(organiser)) return false;
    trial = false;
    call(context, func_003571F0, {organiser, w.vehicle.c_str()});
    std::memcpy(vm_base + organiser + kOwnRace, vm_base + ticket + kInfo, kInfoBytes);
    store(organiser + kOwnRace + kInfoLaps, static_cast<std::uint32_t>(w.laps));
    {
        const Setup setup;
        call(context, func_00517060, {load(kStates) - kStatesInside + kLoadState});
    }
    const std::uint32_t params = call(context, func_002DF090, {kParamsBytes});
    store(params, kParamsTable);
    store(params + 4, static_cast<std::uint32_t>(kNoPage));
    store(params + 8, kOptionsPage);
    call(context, func_002C63DC, {load(kPageManager), kLoadingPage, params});

    std::string rivals;
    for (const std::uint32_t name : grid) if (wreckreation::class_of(guest::chars(name)) >= 0) rivals += std::string(" ") + guest::chars(name);
    std::fprintf(stderr, "[wreck] race on track %d, %s, %d laps, %s against%s, catch-up %s\n", w.track, w.sky, w.laps, w.vehicle.c_str(),
                 rivals.c_str(), w.catch_up ? "on" : "off");
    return true;
}

// The page of the game for this mode has a row with the tracks. After the choice of a vehicle it starts the race, and it
// takes the page manager, the world and the sky for that out of itself, nothing else. So a few bytes with these three
// stand in for the page. Its own row gives every track the sky of Coyote Rage, and Sidewinder Gulch a world with a
// misspelt name.
bool wreckreation_time_trial(const ppu_context* context) {
    const wreckreation::Choice w = wreckreation::choice();
    const std::uint32_t organiser = load(kOrganiser), pages = load(kPageManager), ticket = ready(context, organiser, w);
    if (!ticket) return false;
    trial = true;
    call(context, func_003571F0, {organiser, w.vehicle.c_str()});
    const std::uint32_t page = guest::room(context);
    store(page + kTrialPages, pages);
    store(page + kTrialWorld, load(kWorldNames + 4 * static_cast<std::uint32_t>(w.track)));
    store(page + kTrialSky, load(ticket + kInfo + kInfoSky));
    // The game fills the empty places of this list and empties it in every other race, also in the one behind its page for
    // the vehicle, which comes first there. With the zeros of a new process no ghost comes, and the player becomes one.
    for (int i = 0; i < kGhostCount; ++i) store(kGhosts + 4 * static_cast<std::uint32_t>(i), kNoGhost);
    ghost = kNoGhost;
    call(context, func_002E17AC, {page, kNothing});
    store(load(pages + kNextParams) + 8, kOptionsPage);   // the page after the race
    std::fprintf(stderr, "[wreck] time trial on track %d, %s, %s\n", w.track, w.sky, w.vehicle.c_str());
    return true;
}

void wreckreation_leave_menu() {
    const std::uint32_t organiser = load(kOrganiser);
    festival = {true, load(organiser + kMode), load(organiser + kTicket), load(organiser + kRace), load(organiser + kPlayerClass),
                guest::chars(organiser + kPlayerVehicle)};
}
// PLAY goes on with the ticket of the festival and does not expect that there is none.
void wreckreation_back_in_menu(const ppu_context* context) {
    if (!festival.held) return;
    festival.held = false;
    const std::uint32_t organiser = load(kOrganiser);
    store(organiser + kMode, festival.mode);
    store(organiser + kTicket, festival.ticket);
    store(organiser + kRace, festival.race);
    store(organiser + kPlayerClass, festival.player_class);
    call(context, func_003571F0, {organiser, festival.vehicle.c_str()});
}

void motorstorm_race_info(ppu_context* context) {
    if (setting_up) context->gpr[3] = load(kOrganiser) + kOwnRace;
    else game_original_race_info(context);
}

void motorstorm_race_grid(ppu_context* context) {
    if (!setting_up) {
        game_original_race_grid(context);
        return;
    }
    const std::uint32_t organiser = static_cast<std::uint32_t>(context->gpr[3]);
    int count = 0;
    for (int i = 0; i < kGridPlaces; ++i) {
        store(organiser + kGrid + 8 * i, grid[i]);
        store(organiser + kGrid + 8 * i + 4, 0);
        if (grid[i] != grid[kGridPlaces - 1]) count = i + 1;
    }
    store(organiser + kGridCount, static_cast<std::uint32_t>(count));
    context->gpr[3] = organiser + kGrid;
}

// data\events\NN.rac: how the rivals drive. A race without a ticket gets file 00, which holds
// each rival a few metres in front of the player. 24 is a race of medium strength.
void motorstorm_event_file(ppu_context* context) {
    const std::uint32_t path = static_cast<std::uint32_t>(context->gpr[3]);
    if (ours() && guest::string(path) == "data\\events\\00.rac") {
        const std::uint32_t number = load(path + 0x4) + 12;   // the text is longer than 15 characters, so it is not inside
        vm_base[number] = '2';
        vm_base[number + 1] = '4';
    }
    game_original_event_file(context);
}

// The scene has one loading picture, and each of the two ways to load remembers by itself
// which one it has put there last. A change of the way would look for the wrong one.
void motorstorm_loading_picture(ppu_context* context) {
    if (!wreckreation::enabled()) {
        game_original_loading_picture(context);
        return;
    }
    call(context, func_00031BA8, {kPictureOfPages, kPictureOfFestival, 0, -1});
    game_original_loading_picture(context);
    guest::complete_calls(context);
    call(context, func_00031BA8, {kPictureOfFestival, kPictureOfPages, 0, -1});
}

// Each vehicle can be chosen on the page of this mode, also one that the festival has not given yet.
void motorstorm_vehicle_liveries(ppu_context* context) {
    const std::uint32_t organiser = static_cast<std::uint32_t>(context->gpr[3]), pages = load(kPageManager);
    if (wreckreation::enabled() && load(organiser + kMode) == kWreckreationMode && pages &&
        load(pages + kPageShown) == static_cast<std::uint32_t>(kVehiclePage)) context->gpr[8] = 1;
    game_original_vehicle_liveries(context);
}

// CATCH-UP OFF: no rival waits for the player, and none is pulled back to the player.
void motorstorm_flocking_response(ppu_context* context) {
    if (wreckreation::catch_up() || !ours()) {
        game_original_flocking_response(context);
        return;
    }
    const std::uint32_t state = load(static_cast<std::uint32_t>(context->gpr[3]) + kDriverState);
    const std::uint32_t speed = load(state + kTopSpeed), boost = static_cast<std::uint32_t>(context->gpr[7]);
    game_original_flocking_response(context);
    guest::complete_calls(context);
    if (!static_cast<std::uint32_t>(context->gpr[3])) return;   // no player yet, or still on the start line
    store(state + kTopSpeed, speed);
    store(state + kAhead, 0);
    store(boost, 0x3F800000);   // 1: a rival boosts whenever its own checks allow it
    if (vm_base[state + kCatchesUp]) call(context, func_00151C60, {state, 0});
    context->gpr[3] = 0;
}

// The game first makes the ghosts of the laps and the one of the player's class. Then it fills each empty place.
void motorstorm_create_player(ppu_context* context) {
    const std::uint32_t name = static_cast<std::uint32_t>(context->gpr[5]), vehicle = static_cast<std::uint32_t>(context->gpr[7]);
    if (!wreckreation::enabled() || !trial || !name || std::strcmp(guest::chars(name), "GHOST")) {
        game_original_create_player(context);
        return;
    }
    if (ghost != kNoGhost && without_lap(vehicle)) {
        context->gpr[3] = ghost;
        return;
    }
    game_original_create_player(context);
    guest::complete_calls(context);
    ghost = static_cast<std::uint32_t>(context->gpr[3]);
}

void motorstorm_trial_execute(ppu_context* context) {
    const std::uint32_t mode = static_cast<std::uint32_t>(context->gpr[3]);
    game_original_trial_execute(context);
    if (!wreckreation::enabled() || !trial) return;
    guest::complete_calls(context);
    hide_ghosts(context, mode);
}

void motorstorm_engine_sound(ppu_context* context) {
    const std::uint32_t system = static_cast<std::uint32_t>(context->gpr[3]), number = load(static_cast<std::uint32_t>(context->gpr[4])) + kFirstVehicle;
    if (!is_quiet(number)) game_original_engine_sound(context);
    else if (first_of(quiet_engines, number)) call(context, func_008B0D44, {system, number});
}
void motorstorm_tyre_sound(ppu_context* context) {
    const std::uint32_t system = static_cast<std::uint32_t>(context->gpr[3]), number = static_cast<std::uint32_t>(context->gpr[4]);
    if (!is_quiet(number)) game_original_tyre_sound(context);
    else if (first_of(quiet_tyres, number)) call(context, func_0088E658, {system, number});
}

// The turn begins in console_rates.cpp, and worldUpdate makes the effects of the wheels later in the same turn.
void motorstorm_wheel_effect(ppu_context* context) {
    if (!ghost_effects::turn_of_ghost || !trial) game_original_wheel_effect(context);
}
void motorstorm_effect(ppu_context* context) {
    if (!ghost_effects::stopped) game_original_effect(context);
}
void motorstorm_hit_event(ppu_context* context) {
    const std::uint32_t hit = static_cast<std::uint32_t>(context->gpr[4]);
    const ghost_effects::Quiet quiet_hit(trial && (is_body_of_ghost(load(hit + kFirstBody)) || is_body_of_ghost(load(hit + kSecondBody))));
    game_original_hit_event(context);
    guest::complete_calls(context);
}
void motorstorm_box_debris(ppu_context* context) {
    if (!is_ghost_of_trial(load(static_cast<std::uint32_t>(context->gpr[3]) + kEntity))) game_original_box_debris(context);
}
void motorstorm_hit_sound(ppu_context* context) {
    const std::uint32_t point = static_cast<std::uint32_t>(context->gpr[5]);
    if (trial && (is_body_of_ghost(load(point + kFirstOfPoint)) || is_body_of_ghost(load(point + kSecondOfPoint)))) return;
    game_original_hit_sound(context);
}

// The table of the occlusion volumes: 120 places of three words, the first is the scene object instance. The count is behind them.
void motorstorm_dark_patches(ppu_context* context) {
    if (wreckreation::enabled() && trial) {
        constexpr std::uint32_t kVolumes = 0x101A9260, kFirst = 4, kEach = 12, kCount = 0x5A4;
        const std::uint32_t count = load(kVolumes + kCount);
        std::uint32_t kept = 0;
        for (std::uint32_t i = 0; i < count; ++i) {
            const std::uint32_t from = kVolumes + kFirst + i * kEach, to = kVolumes + kFirst + kept * kEach;
            if (ghost_volumes::left_out(load(from))) continue;
            if (to != from) std::memcpy(vm_base + to, vm_base + from, kEach);
            ++kept;
        }
        store(kVolumes + kCount, kept);
    }
    game_original_dark_patches(context);
}

// MotorStormRender::Render() updates the world and then draws it.
void motorstorm_world_update(ppu_context* context) {
    if (wreckreation::enabled()) know_ghosts(context);
    game_original_world_update(context);
}
// In a build with the frame time, motorstorm_continual_effects in console_rates.cpp does this beside its own work. This one
// takes its place in a build without it.
void motorstorm_ghost_turn(ppu_context* context) {
    const ghost_effects::Quiet quiet_turn(ghost_effects::begin_turn(load(static_cast<std::uint32_t>(context->gpr[3]) + kEntity)));
    game_original_continual_effects(context);
    guest::complete_calls(context);
}
void motorstorm_render_world(ppu_context* context) {
    if (!wreckreation::enabled() || !trial) {
        game_original_render_world(context);
        return;
    }
    const HiddenGhosts ghosts(context, static_cast<std::uint32_t>(context->gpr[3]));
    game_original_render_world(context);
    guest::complete_calls(context);
}
void motorstorm_shadow_list(ppu_context* context) {
    if (!wreckreation::enabled() || !trial) {
        game_original_shadow_list(context);
        return;
    }
    const NoShadows none(load(static_cast<std::uint32_t>(context->gpr[3]) + kShadowRender));
    game_original_shadow_list(context);
    guest::complete_calls(context);
}

void motorstorm_world_transforms(ppu_context* context) {
    if (!wreckreation::enabled() || !trial) {
        game_original_world_transforms(context);
        return;
    }
    const NoEffects effects(context, static_cast<std::uint32_t>(context->gpr[3]));
    game_original_world_transforms(context);
    guest::complete_calls(context);
}
void motorstorm_view_execute(ppu_context* context) {
    if (hidden_count && of_hidden_ghost(static_cast<std::uint32_t>(context->gpr[3]), static_cast<std::uint32_t>(context->gpr[4]))) return;
    game_original_view_execute(context);
}
