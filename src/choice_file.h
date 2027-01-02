// The small text files that keep the choices of the player: one "key=value" per line.
#pragma once

#include <cstdio>
#include <string>
#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace choice_file {

// The next line, whole and without its end. False: there is none.
inline bool next_line(std::FILE* in, std::string& line) {
    line.clear();
    int c;
    while ((c = std::fgetc(in)) != EOF && c != '\n') line += static_cast<char>(c);
    const bool found = c != EOF || !line.empty();
    if (!line.empty() && line.back() == '\r') line.pop_back();
    return found;
}

// A new file takes the place of the old one in one step: after a failure, or a crash at any moment, the old one is still there.
inline bool replace(const char* from, const char* to) {
#ifdef _WIN32
    return MoveFileExA(from, to, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH) != 0;
#else
    return std::rename(from, to) == 0;
#endif
}

}  // namespace choice_file
