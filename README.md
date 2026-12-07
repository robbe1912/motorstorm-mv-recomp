# MotorStorm Monument Valley native recompilation tooling

Work in progress: Windows runner, translation tools, a modified [ps3recomp](https://github.com/sp00nznet/ps3recomp) runtime and growing handwritten native x86 game operations for MotorStorm 1. This repository distributes source glue and documentation; game binaries, assets, firmware, generated guest code, keys, saves and captures stay local.

![MotorStorm Monument Valley native recompilation in-game race](docs/images/ingame-race.jpg)

## Current status and measured framerate

- **Test host:** AMD Ryzen 5 5600X (6 cores / 12 threads) and NVIDIA GeForce RTX 3080, Windows 11, 1280×720 D3D12.
- **Race speed, replay without throttle:** **40.18 ± 4.16 FPS** (median frame time `24.54 ± 2.88 ms`, p90 `29.42 ms`, p99 `39.36 ms`, worst frame `95.6 ms`, 5.3 % of the frames above 33 ms). Four matched runs, the last 60 s of the race. The vehicle stands at the start line and the AI pack rides away. Build `46de228bbb74`: `main` `875e1363`, the PPU tree with the four timer words for measured game time, the complete SPU tree, `--native-policy-pass`, 6 SPURS lanes.
- **Race speed, replay with full throttle:** **46.50 ± 3.16 FPS** (median frame time `19.03 ± 3.23 ms`, p99 `32.54 ms`). Two matched runs of four, the last 60 s of the race, the same build. The player holds full throttle and never steers, so the vehicle rides, wrecks and respawns. The game slows time during a wreck, and those frames cost less than the riding frames.
- **Riding frames only:** `39.28 ms` per frame, about 25 FPS, over 1044 riding frames in a 59 s window of one dense-sampler run (build `647fb4f92f93`). [The riding frame budget](docs/research/RIDE_FRAME_BUDGET.md) spends one of those frames in host time.
- **Scope:** the automated replays drive the car, but neither one steers. A full multi-lap race with steering at target speed has **not** been demonstrated yet.
- **Game speed:** game time equals wall clock time in the menus, in the vehicle preview and in the race. The measured game clock runs 1.02 to 1.04 game seconds for each wall second at 46 to 49 FPS. The countdown takes 3.01 to 3.03 s at 31, 33 and 49 FPS. Builds of `main` set the step from the measured frame time at run time ([PR #438](https://github.com/robbe1912/motorstorm-mv-recomp/pull/438)). The two builds above run without those frame time natives; four matched pairs showed no measurable cost for them.
- **History:** the earlier **51.6 FPS** (`19.17 ms`) number came from a build that added a fixed 33.3 ms for each frame, so the race ran at about 0.86 times the real speed, and from the replay without throttle.
- **Steam Deck budget:** `--target-profile deck` gives 29.96 ± 0.13 FPS over 2 runs on build `a924743b6cc3` without `--native-policy-pass`. The long tail stays open: p99 183 ms, 6.7 % of the frames above 33 ms. The long tail comes from the stops of the CPU hard cap of the budget (docs/OPERATIONS.md).
- **Performance targets:** at least 30 FPS on Steam Deck and at least 60 FPS on the RTX 3080 / Ryzen 5 5600X host.

**You must supply your own legally obtained game files.** The source license covers this tooling, not the game. Setup and generation run locally; this repository provides no game downloads.

Start with [setup and build](docs/BUILDING.md), then [running and capturing](docs/OPERATIONS.md). Track atomic work in [GitHub issues](https://github.com/robbe1912/motorstorm-mv-recomp/issues). [Documentation index](docs/README.md) groups the research by topic.
Changes to the ps3recomp runtime go through our fork first, on one branch for each change. See [change the ps3recomp runtime](docs/RUNTIME_CHANGES.md).


[Asset extraction and reconstruction](docs/assets/README.md) records reusable texture, mesh and material contracts, with a [MotorStorm worked example](docs/assets/MOTORSTORM.md) and notes for a future Rust implementation.

See [vendor provenance and licenses](docs/VENDOR.md) and [publication audit](docs/REPOSITORY.md). Source licensing does not grant rights to the game or guarantee immunity from legal claims. No affiliation with Sony or the original developers.
