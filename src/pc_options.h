// The settings of the PC OPTIONS menu (src/motorstorm/pc_options_menu.cpp).
//
// MS_PC_OPTIONS=<file> turns the menu on and names the file that keeps the
// choices, one "key=value" per line. A switch that the launcher sets wins over
// the file, so a test run never depends on the choices of the player. It is
// never written to the file, so the choices never depend on a test run.
#pragma once

#include <cstddef>

namespace pc_options {

struct Option {
    const char* label;          // in the menu, in front of the value
    const char* key;            // in the file
    const char* variable;       // the switch that holds the value at the start
    const char* const* names;   // the values in the menu
    const char* const* values;  // the same values in the file and in the switch
    int count;
    int preset;                 // the value when neither the switch nor the file has one
    void (*apply)(int value);   // changes the running game; the number of values[]
};

// At the start of the process, before the runtime reads its switches.
void load();
bool enabled();

int count();
// "VSYNC ON": the text of an option for the menu.
void text(int option, char* out, std::size_t size);
// The next value of an option: the game changes at once and the file is written.
void next(int option);

}  // namespace pc_options
