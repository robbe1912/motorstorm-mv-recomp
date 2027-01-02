// The pages of SETTINGS (options_pages.cpp) take the events of the rows that they add to SETUP.
#pragma once

struct ppu_context;

// ToolboxState::HandleEvent: true if the event is done, with its answer in the context. The original moves a row.
bool options_pages_event(ppu_context* context, void (*original)(ppu_context*));
