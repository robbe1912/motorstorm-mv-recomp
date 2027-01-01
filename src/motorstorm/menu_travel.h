// Quicker ways through the menus (MS_MENU_TRAVEL, menu_travel.cpp).
#pragma once

namespace menu_travel {

bool enabled();
bool held();    // the event of this frame comes from a direction that stays pressed
bool turns();   // a new press at the end of a row goes on at its other end

}  // namespace menu_travel
