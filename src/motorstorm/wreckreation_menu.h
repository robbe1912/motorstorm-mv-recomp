// What the main menu (pc_options_menu.cpp) and the pages of WRECKREATION need from each other.
#pragma once

struct ppu_context;

// The word was chosen: the mode of the game that comes next writes over the choices of the festival.
void wreckreation_leave_menu();
// The main menu is back, and so are the choices of the festival.
void wreckreation_back_in_menu(const ppu_context* context);

// START RACE. False: the player has no vehicle for it yet.
bool wreckreation_start(const ppu_context* context);
// TIME TRIAL on the same track, under the same sky and with the same vehicle: against the clock and the ghosts of the game.
bool wreckreation_time_trial(const ppu_context* context);
