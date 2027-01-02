// The settings of the PC version in the menu SETTINGS (src/motorstorm/options_pages.cpp).
//
// MS_PC_OPTIONS=<file> turns the menu on and names the file that keeps the
// choices, one "key=value" per line. A switch that the launcher sets wins over
// the file, so a test run never depends on the choices of the player. It is
// never written to the file, so the choices never depend on a test run.
#pragma once

#include <string>
#include <vector>

namespace pc_options {

enum Page { kPicture, kAudio, kControls };   // where an option stands in the menu

struct Option {
    Page page;
    const char* label;          // in the menu
    const char* key;            // in the file
    const char* variable;       // the switch that holds the value at the start
    const char* const* names;   // the values in the menu
    const char* const* values;  // the same values in the file and in the switch
    int count;
    int preset;                 // the value when neither the switch nor the file has one
    bool (*apply)(const char* value);   // changes the running game; one of values[]. false: this run cannot have it
};

// At the start of the process, before the runtime reads its switches.
void load();
bool enabled();

int count(Page page);
// The word of an option. A choice of two shows its value too ("VSYNC ON") and changes with a press of the button.
std::string word(Page page, int option);
bool two(Page page, int option);
std::string label(Page page, int option);   // the word without the value
// The values of the others stand in a row of their own.
std::vector<std::string> values(Page page, int option);
int current(Page page, int option);
// The game changes at once and the file is written. Nothing changes when this run cannot have the value.
void choose(Page page, int option, int value);
// A race is there, from the end of its load to its end. Without one, FPS LIMIT holds the game at 60 or more: the rows of
// the menus go on by 1/60 s in each frame, so they are half as quick at 30.
void set_race(bool there);
// QUIT GAME: closes the window as its cross does, so the process ends the same way.
void quit();

}  // namespace pc_options
