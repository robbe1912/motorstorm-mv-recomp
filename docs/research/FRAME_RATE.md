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

- The game was made for a locked frame rate. Havok gets `n = ceil(dt * 59)` substeps of `dt / n`. On the console one substep is 16.7 ms. With the measured step at 40 to 50 FPS one substep is 10 to 12.5 ms, so the vehicle behavior changes with the frame rate.
- The recomp method for this game: the main timer T1 steps in a fixed 1/60 s from an accumulator (cap 4 steps per frame). Each Havok substep is then 16.7 ms at each frame rate. A frame with one step lasts one step of wall time (frame pacing at the end of the frame): the game shows at most 60 frames per second, and the game time keeps the wall clock above 60 FPS. A frame with two or more steps keeps a rest of less than half a step for the next frame. A frame of 25 ms shows 2 steps and the next frame shows 1 step, without a jump to the next step boundary.
- Later steps: exponential smoothing factors, and transform interpolation between two logic states.

## Change set

| Change | Option | Default | Files |
|---|---|---|---|
| Fixed 1/60 s simulation step with accumulator (cap 4 steps, pause reset, frame pacing at the end of a frame with one step) for main timer T1 (`GlobalVars + 0x50`) and the five per-frame ticker words | `MS_FIXED_STEP` (`0` or `1`) | `1` (on) | `src/motorstorm/frame_time.cpp`, `scripts/fixtures/frame_time_fixture.cpp`, `scripts/check_frame_time.py` |
