# MotorStorm Monument Valley native recompilation tooling

Work in progress: Windows runner, translation tools, a modified [ps3recomp](https://github.com/sp00nznet/ps3recomp) runtime and growing handwritten native x86 game operations for MotorStorm 1. This repository distributes source glue and documentation; game binaries, assets, firmware, generated guest code, keys, saves and captures stay local.

![MotorStorm Monument Valley native recompilation in-game race](docs/images/ingame-race.jpg)

## Current status and measured framerate

- **Test host:** AMD Ryzen 5 5600X (6 cores / 12 threads) and NVIDIA GeForce RTX 3080, Windows 11, 1280×720 D3D12.
- **Measured in-race speed:** **48.9 FPS** at the race start (`20.19 ms` median frame time, `48.94 ± 0.21` FPS over 4 runs on build `647fb4f92f93`, 6 SPURS lanes, zero unresolved indirect calls). The PPU tree lifted with the current lifter gives this against 45.6 FPS (`21.78 ms`) for the tree before it, in one alternating chain.
- **Scope note:** Automated menu replay enters the race with idle race input. A full multi-lap player-driven race at target speed has **not** been demonstrated yet.
- **Performance targets:** at least 30 FPS on Steam Deck and at least 60 FPS on the RTX 3080 / Ryzen 5 5600X host.

**You must supply your own legally obtained game files.** The source license covers this tooling, not the game. Setup and generation run locally; this repository provides no game downloads.

Start with [setup and build](docs/BUILDING.md), then [running and capturing](docs/OPERATIONS.md). Track atomic work in [GitHub issues](https://github.com/robbe1912/motorstorm-mv-recomp/issues). [Documentation index](docs/README.md) groups the research by topic.
Changes to the ps3recomp runtime go through our fork first, on one branch for each change. See [change the ps3recomp runtime](docs/RUNTIME_CHANGES.md).


[Asset extraction and reconstruction](docs/assets/README.md) records reusable texture, mesh and material contracts, with a [MotorStorm worked example](docs/assets/MOTORSTORM.md) and notes for a future Rust implementation.

See [vendor provenance and licenses](docs/VENDOR.md) and [publication audit](docs/REPOSITORY.md). Source licensing does not grant rights to the game or guarantee immunity from legal claims. No affiliation with Sony or the original developers.
