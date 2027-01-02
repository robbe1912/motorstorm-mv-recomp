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
void func_00031BA8(ppu_context*);   // std::string::assign(const std::string&, unsigned, unsigned)
void func_00151C60(ppu_context*);   // AIDriverState::SetCatchup(bool)
void func_002C63DC(ppu_context*);   // PageManager::Show(DLCPage, const PageParams*)
void func_002DF090(ppu_context*);   // operator new(size)
void func_003571F0(ppu_context*);   // Organiser::SetPlayerVehicleFilename(const char*)
void func_00357B60(ppu_context*);   // Organiser::GetCharacterRecord(const char*, const CharacterRecord**)
void func_00517060(ppu_context*);   // LoadGameState::SetupGame()

namespace {

using guest::call;
using guest::load;
using guest::store;

constexpr std::uint32_t kPageManager = 0x10138CD0, kOrganiser = 0x10138D18;
constexpr std::uint32_t kStates = 0x10139F14, kStatesInside = 0x29B0, kLoadState = 0xD0;   // the state machine; its LoadGameState
constexpr std::uint32_t kPictureOfFestival = 0x1013BB8C, kPictureOfPages = 0x10139EF4;     // std::string: the picture that is in the scene
constexpr std::uint32_t kParamsTable = 0x10063168, kParamsBytes = 0xC;                      // PageParams: its virtual functions
constexpr std::uint32_t kPageShown = 0x28;                                                  // PageManager
constexpr int kLoadingPage = 2, kVehiclePage = 3, kOptionsPage = 4, kNoPage = -1;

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
std::vector<std::uint32_t> grid;   // names of the rivals, the player, and "none"
struct {
    bool held;
    std::uint32_t mode, ticket, race, player_class;
    std::string vehicle;
} festival;

bool ours() {
    const std::uint32_t organiser = load(kOrganiser), pages = load(kPageManager);
    return wreckreation::enabled() && organiser && pages && load(organiser + kMode) == kWreckreationMode &&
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

struct Setup {
    Setup() { setting_up = true; }
    ~Setup() { setting_up = false; }
};

}  // namespace

bool wreckreation_start(const ppu_context* context) {
    const wreckreation::Choice w = wreckreation::choice();
    const std::uint32_t organiser = load(kOrganiser);
    if (!wreckreation::vehicle_fits() ||
        !call(context, func_00357B60, {organiser, w.vehicle.c_str(), guest::room(context)})) return false;
    std::uint32_t ticket = load(organiser + kTickets);
    const std::uint32_t end = load(organiser + kTickets + 4);
    while (ticket < end && std::strcmp(guest::chars(load(ticket + kInfo + kInfoSky)), w.sky)) ticket += kTicketBytes;
    if (ticket >= end || !draw_grid(organiser)) {
        std::fprintf(stderr, "[wreck] no race with %s\n", w.sky);
        return false;
    }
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
