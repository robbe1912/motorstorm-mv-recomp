// WRECKREATION: a race of the player's own choice against the AI of the game.
//
// MS_WRECKREATION=<file> puts the word into the main menu and names the file that
// keeps the choices, one "key=value" per line. This part knows the tracks, the
// rules between the options and the draw of the rivals. It touches no memory of the
// game: src/motorstorm/wreckreation_page.cpp shows the options there, and
// src/motorstorm/wreckreation_race.cpp makes the race from them.
#pragma once

#include <string>
#include <vector>

namespace wreckreation {

// The numbers of the game: bike, ATV, buggy, rally car, racing truck, mudplugger, big rig.
constexpr int kClasses = 7;
constexpr int kMostLaps = 5;
// The game has places for 16 vehicles, and no race of the disc has more than 14
// rivals. The files of 12 different bodies always fit into its memory.
constexpr int kMostRivals = 14, kMostBodies = 12;

enum Option { kTrack, kTime, kLaps, kLeast, kMost, kCatchUp, kOptions };

struct Choice {
    int track;              // the world: 0 grizzly to 7 raingodmesa
    const char* sky;        // the environment, as the race description of the game names it
    unsigned track_text, sky_text;   // the numbers of both names in the texts of the game
    int laps;
    unsigned classes;       // one bit for each allowed class, never 0
    int least, most;        // rivals
    bool catch_up;
    std::string vehicle;    // "mudplugger01_LV01"; empty: none so far
};

void load();                // at the start of the process
bool enabled();
// What a race takes: the wishes of the player, cut to what the track knows.
Choice choice();
bool catch_up();            // on, or this mode is off

// The next value (step 1) or the one before (-1). `around`: the first one follows
// the last. False: the list ends here, and nothing changed. kCatchUp has no end.
bool change(Option option, int step, bool around);
// Allows or bans a class. False: the track does not know it, or it is the last one.
bool toggle(int number);
bool known(int number);     // whether the track knows the class
void choose_vehicle(const std::string& vehicle);
bool vehicle_fits();        // there is one, and its class is allowed

int class_of(const std::string& vehicle);   // -1: not a vehicle

// The rivals of the next race, from the vehicles that the game gives its own drivers.
std::vector<std::string> draw(const std::vector<std::string>& pool);

}  // namespace wreckreation
