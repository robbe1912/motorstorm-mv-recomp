# Frame Rate Independence

## Timing method of other projects (research of 2026-12-08)

| Project | Kind | Method | What MotorStorm can use |
|---|---|---|---|
| RPCS3 | Emulator | The emulated clocks stay exact: vblank at 59.94 Hz, time from the host clock. Its settings are global (vblank rate, clocks scale) and change the game speed. Games with frame bound physics break with them (reports for LittleBigPlanet, Persona 5). PR 6207 (timers modification settings). | Nothing. A recomp runs the game logic directly and changes the logic, not the emulated clocks. |
| UnleashedRecomp (Sonic Unleashed, made for 30 FPS) | Recomp | Patches of the game logic: a minimum delta time for systems that fail with small steps; smoothing factors in the form `1 - exp(-k * dt)` in place of a constant per frame; own frame limiter; loading screens at 30 FPS. `patches/fps_patches.cpp`, `SWA.toml`. | The exponential smoothing factors for camera and wheel code. A minimum step for systems that fail with small steps. |
| Zelda64Recomp (made for 20 FPS) | Recomp | The game logic stays at its fixed step. The renderer interpolates the transforms between two logic states (transform tagging). | Transform interpolation between two logic states for frame rates above the logic rate. |
| Gaffer On Games, "Fix Your Timestep!" | Standard | Fixed simulation step, an accumulator for the rest of the frame time, interpolation of the render state, a cap on the steps of one frame. | The accumulator with a cap of 4 steps. |

Sources:

- https://github.com/RPCS3/rpcs3/pull/6207
- https://github.com/hedge-dev/UnleashedRecomp (file `UnleashedRecomp/patches/fps_patches.cpp`)
- https://github.com/Zelda64Recomp/Zelda64Recomp (directory `patches/`, transform tagging)
- https://gafferongames.com/post/fix_your_timestep/

### Consequence for MotorStorm

- The game was made for a locked frame rate. `HavokUpdate` (`0x4F0BF0`) runs one Havok step for each frame with the full frame time. The loop with `n = ceil(dt * 59)` substeps of `dt / n` is in the function and is not reached, because the data byte `forceOneIteration` is 1. Each step runs two vehicle half steps of `dt / 2`. A half step runs `ceil(half * 479.2)` iterations of 2.08 ms: 8 iterations at 30 FPS, 6 at 40 FPS and 4 at 60 FPS. See [Vehicle Step Rate and the Frame Time](VEHICLE_STEP_RATE.md).
- Experimental fixed-step accumulator (`MS_FIXED_STEP=1`, default `0`): the main timer T1 steps in a fixed 1/60 s from an accumulator (cap 4 steps per frame), with frame pacing on 1-step frames. Live visual testing at 45 to 50 FPS showed vertical vehicle and camera jitter because the accumulator alternates 1-step (16.7 ms) and 2-step (33.3 ms) frames in a square wave without render-state interpolation. Default `MS_FIXED_STEP=0` keeps the smooth measured step (visually verified jitter-free at 46.6 FPS in Chain D) until render-state interpolation or steady 60 FPS is reached.
- Later steps: exponential smoothing factors, and transform interpolation between two logic states.

## Change set

| Change | Option | Default | Files |
|---|---|---|---|
| Fixed 1/60 s simulation step with accumulator (cap 4 steps, pause reset, frame pacing at the end of a frame with one step) for main timer T1 (`GlobalVars + 0x50`) and the five per-frame ticker words | `MS_FIXED_STEP` (`0` or `1`) | `0` (off; measured step default) | `src/motorstorm/frame_time.cpp`, `scripts/fixtures/frame_time_fixture.cpp`, `scripts/check_frame_time.py` |
