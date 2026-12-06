# Frame rate independence

Status: research, 2026-12-07. The game experiments are in sections 10, 11 and 12. The patch table of DT4 (four timer words, section 12) is in pull request #429. The `main` branch has no change of the frame time step.
All guest addresses are from the debug US ELF `EBOOT_MSMVdbgUS.ELF` (it has a
symbol table) unless the text says "retail". Addresses of the lifted tree are
from `build/generated/ppu5-mainlift-20261204/ppu/`. The line numbers of that
tree are valid for the tree that the lifter produced on 2026-12-04.

## Summary

1. The game logic runs with a fixed step for each frame. `main` builds `TimeMode(60, true, StepMode 0, 1.0, 2, true)` at 0x131B4 to 0x131D0: 33,333 us for each frame. `VehicleMenuState::ExitAction` sets the fixed step count to 1 before the race (section 4.6): 16,667 us for each frame. `Timer::Step` 0x673704 copies that value into the frame delta when the step mode is 0.
2. The game speed is proportional to the frame rate. In the menus the speed is the frame rate / 30. In the race the speed is the frame rate / 60. The recomp race at 41 to 45 FPS runs at 0.68 to 0.75 of the real speed. The menus at 55 to 58 FPS run at 1.8 times the real speed.
3. The RPCS3 patch writes `li r6,1` and `li r8,1` into that constructor call in the retail ELF (0x13030, 0x13034). r6 is the step mode (1 = measured delta time). r8 is the fixed step count. The debug ELF has the same call at 0x131C0 and 0x131C4.
4. The recomp must set the step mode to 1 in the three fixed `TimeMode` constructions that the main timer uses (section 12): `main` 0x131C0 (race), `Config::Config` 0x46E018 (main menu and vehicle preview) and `Config::Config` 0x46E064 (`Config::GoAsync` transition). Then `Timer::Step` takes the delta from `sys_time_get_system_time`. All readers of the main timer get a measured time.
5. Three systems do not follow that delta and need their own change, each after DT4: the countdown (frame counter), render and wheel code with a 1/30 s constant, and menu tickers with a 1/60 s constant. The Havok substep logic of the game stays: `n = ceil(dt * 59)` substeps of `dt / n`, at most 16.95 ms. The camera uses its own time stamps. No camera constant was found.
6. The game has no 30 Hz limiter code. The console cadence comes from one `cellGcmSetWaitFlip` per frame. The recomp releases that wait 16.68 ms after the previous completion. The frame rate is then `1 / max(16.68 ms, frame cost)`.
7. Timers T2 and T3 (`GlobalVars+0x70`, `+0x90`) already use a real-time step mode. They do not change with item 1.
8. Only matched runs count for a frame rate (section 12). A stalled replay run runs the race at 10 to 12 FPS in every exe.

## Sources

| Source | Use |
| --- | --- |
| Debug ELF `F:\MSR-extract\ms1_beta\EBOOT_MSMVdbgUS.ELF` (`.symtab` present) | All guest addresses and names. Capstone listings only. |
| Retail ELF `F:\MSR-extract\MotorStorm (USA) (En,Fr,Es) (FW1.80)\PS3_GAME\USRDIR\EBOOT.elf` (no symbols) | The patch site, for question 2. |
| RPCS3 patch `E:/GitRepos/motorstorm-wave1-ppu/temp/framerate/patch.yml` lines 59093, 59170 to 59181 (retail), 59265 to 59266 (demo), 59323 to 59328 (sequel) | Patch words and notes. |
| `build/generated/ppu5-mainlift-20261204/ppu/ppu_recomp.cpp_000.cpp` to `_003.cpp` | Lifted form of each site. |
| `vendor/ps3recomp/libs/video/cellGcmSys.c`, `vendor/ps3recomp/libs/video/cellVideoOut.c` | Flip wait, vblank, refresh rate. |
| `vendor/ps3recomp/runtime/ppu/ppu_sysprx.cpp` line 64, `vendor/ps3recomp/runtime/syscalls/sys_timer.c`, `vendor/ps3recomp/runtime/syscalls/lv2_syscall_table.h` | Time syscalls. |
| `src/main.cpp` lines 229 to 298, `scripts/run.py` line 374 | Frame clock and flip mode switches. |
| `scripts/native_game_binding.py` (`Contract`, `transform`) | Mechanism for a native replacement of a guest function. |
| SwapForceRecomp `docs/high-framerate.md` and gta-vcs-recomp "Frame rate independence and timing fixes" (links from the task) | Approaches and the `step / baseline` pattern. I did not read the pages. The task text describes them. |

Ghidra did not finish its analysis in the time of this task. No result here comes from Ghidra.

## 1. Main loop

The task names `0x11B5C` as the frame loop. That is not correct for this ELF.
The symbol table names `0x11B5C` `init_one_off_allocations()` (size 5480).
`main` calls it one time at 0x13630. It returns at 0x12154. The code from
0x12154 to 0x130B8 is inlined C++ stream code. The frame loop is in `main`.

State list of the frame loop:

| State | Address | Calls |
| --- | --- | --- |
| S0 `main` init | 0x130C4 | Builds `GlobalVars` on the stack (0x131A4 to 0x1325C, see section 4). Stores the address of its first `TimeMode` in `g_pGlobalVars` 0x10138E40 (0x1336C). 0x13A0C `evo::kernel::GetSysRefreshRate` 0x676E14, trampoline 0x14C30 to `.f_llroundf`, 0x13A38 and 0x13A58 `TimeMode::SetRefreshRate`. |
| S1 loop head | 0x13BA4, 0x13BA8 | `b 0x13BE0` at 0x13BA4. 0x13BA8 `OnlineInterface::WatchDog` 0x3D3D24. 0x13BC4 `PlayerProfile::Update` 0x37E478. |
| S2 one frame | 0x13BD4 | `ApplicationProcessing(Server*, Client*)` 0x11238. A non-zero result goes to S3 (0x13BD8). |
| S2 loop test | 0x13BE0 to 0x13C0C | Loops back to 0x13BA8 while the quit flag pointer (GOT 0xE829F0) reads 0. |
| S3 shutdown | 0x13C34 | `ResourceSystem::QuitPending` 0x824068, `Client::UnInitialise` 0x24EB84, `Server::UnInitialise` 0x4DE6A8. |

Order of the calls inside `ApplicationProcessing` 0x11238:

| Address | Call |
| --- | --- |
| 0x11258 | `evo::kernel::frameStart` 0x673918 |
| 0x1126C | `Server::Update` 0x4DF1F8 |
| 0x11284 to 0x1129C | `GlobalVars+0x58` seconds into `evo::renderer::Technique::s_gameTime` (float 0x101A9948) |
| 0x112A0 | `Client::Update` 0x24F064 |
| 0x112C0 | `Client::Present(const Timer&)` 0x24EF18 with the timer at `GlobalVars+0x50` |
| 0x112DC | `Timer::Step` 0x673704 on the timer at `GlobalVars+0x50` |
| 0x112F0 to 0x11370 | `SysUtilHelpers::CheckCallback` 0x6793CC |
| 0x11308 | `evo::kernel::frameEnd` 0x673A88 (`blr` only) |

`Server::Update` 0x4DF1F8 calls, in this order: `Time::GetSeconds` 0x4DF260,
`ParticleEffects::End` 0x4DF2A0, `ParticleEffects::Update(float)` 0x4DF2BC,
`ResourceSystem::Update` 0x4DF2D8, `InputManager::Update` 0x4DF2E4,
`ClientHandler::Update` 0x4DF2F0, `ConstructManager::Update` 0x4DF30C,
`GuiSystemComponent::Update` 0x4DF318, `GUIAudio::Update` 0x4DF324,
`OnlineInterface::UpdatePadInput` 0x4DF354, `OnlineInterface::Update` 0x4DF360,
`generated::StateMachine::ProcessEvent` 0x4DF38C, `PageManager::Update` 0x4DF398,
`scriptdebug::ThreadPool::ServiceThreads` 0x4DF3A4, `Config::Execute` 0x4DF3F0,
`evo::entityengine::Supervisor::Update` 0x4DF404.

`Client::Present` 0x24EF18 calls two virtual methods only: vtable slot `0x10` of `*(this+4)` and vtable slot `0x14` of `*(*(this+4)[0x3A4])` with the argument `&Timer`. The frame wait is in the render system (section 6).

The join points of the task (`0x12D68`, `0x12D7C`, `0x12DC4`, `0x12030`) are labels inside `init_one_off_allocations()`. They are not frame loop states.

The small callees are C++ runtime functions and TOC trampolines. None is a fiber, coroutine, task or yield.

| Address | Symbol |
| --- | --- |
| 0x14A60 | `__cxa_begin_catch` |
| 0x14B00 | `_Unwind_Resume` |
| 0x14B40 | `__cxa_call_unexpected` |
| 0x14DC0 | `std::ios_base::clear` |
| 0x14DF0 | `__cxa_end_catch` |
| 0x1627C | `std::locale::~locale` |
| 0x167D8 | `std::ostream::sentry::~sentry` |
| 0x17D48 | `std::istream::~istream` |
| 0x1546C | `std::basic_ios::~basic_ios` |

State that holds the patch site: none in the debug ELF. The debug ELF has
`mr r3,r29` at 0x13030 and `b 0x12D68` at 0x13034. That is the catch path of
`init_one_off_allocations()`. In the retail ELF the patch site is in retail
`main`, at the construction of the first `TimeMode`. The debug ELF has that
construction at `main` 0x131B4 to 0x131D0.

## 2. Patch effect

Retail ELF at 0x1301C to 0x13040 (capstone, no symbols): the arguments for one
call are `f1 = f31`, `r4 = 60`, `r5 = 1`, `r6 = 0`, `r8 = 2`, `r9 = 1`, `r3 = r30`.
The call at 0x13040 goes to 0x605E08. The first 14 instructions of retail
0x605E08 are the same as the first 14 instructions of debug
`evo::kernel::TimeMode::TimeMode(uint, bool, StepMode, float, uint, bool)` 0x6730BC.

The constructor stores each argument (debug ELF 0x6730BC): r4 to `+0x10` (refresh rate), r5 to `+0x20` (vsync mode), r6 to `+0x1C` at 0x673134 (step mode), f1 to `+0x14` (time rate), r8 to `+0x18` at 0x673144 (fixed step count), r9 to `+0x21`.

So the two patch words change two constructor arguments:

| Patch address | Word of the patch | Retail instruction before | After | Argument |
| --- | --- | --- | --- | --- |
| 0x13030 | `li r6,1` | `li r6,0` | `li r6,1` | step mode: 0 = fixed step, 1 = measured delta |
| 0x13034 | `li r8,1` | `li r8,2` | `li r8,1` | fixed step count 2 to 1 |

Readers of the two fields:

| Field | Reader | Effect |
| --- | --- | --- |
| `+0x1C` step mode | `Timer::Step` 0x673768 | 0: delta = the fixed step value of the mode. Not 0: delta = time rate * (now - last frame), with `now` from `sys_time_get_system_time` (0x67372C). |
| `+0x1C` step mode | `TimeMode::SetTimeStepMode` 0x672CB8 | Store only. `luafunctions::FrameRateMode(lua_State*)` 0x44B19C calls it at 0x44B42C with the value 1. |
| `+0x18` fixed step count | `TimeMode::updateValues` 0x672CDC | Step value in us = fixed step count * 1,000,000 / refresh rate (`divwu` 0x672D08). |
| `+0x18` fixed step count | `GAMEFLOWMANAGER::InitCountdown` 0x38D8C0 and `onMsgUpdate` 0x391DF0 | Countdown ticks = seconds * (refresh rate / fixed step count). |

Meaning of the value 1 for r6 ("deltatime", demo comment at patch line 59265): the main timer measures the real frame time. The simulation then runs at the correct speed at each frame rate.

Meaning of the value 1 for r8 ("flipmode", patch line 59266): the step value of the mode changes from 33,333 us to 16,667 us. With step mode 1 that value is not used for the delta. It is used by `Timer::SleepTilMinStepInterval` 0x673638, and that function has no caller. It changes the countdown from 90 ticks to 180 ticks. [INFERENCE] The patch author set it so that the frame-based countdown has the correct count at 60 FPS.

The real-time path of `Timer::Step` (0x6737C4 to 0x67380C) has no clamp: delta = `(int64)(timeRate * (double)(now_us - lastFrame_us))`.

The debug ELF has the two instructions at `main` 0x131C0 (`li r6,0`) and 0x131C4 (`li r8,2`), with the call at 0x131D0. Lifted form: `ppu_recomp.cpp_000.cpp` lines 3918 and 3919 (`ctx->gpr[6] = 0`, `ctx->gpr[8] = 2`), call at line 3922 (`func_006730BC`).

The default constructor `TimeMode()` 0x672E80 makes step mode 1. The kernel default is the real-time mode. `main` selects the fixed step for the game.
`Config::Config()` 0x46DFE4 selects the fixed step two more times (calls 0x46E044 and 0x46E070). Section 12 has the four words of the DT4 patch.

## 3. Time sources

Method: scan of all 828 `sc` instructions in `.text` for the number in `r11` (the
number is in `r11`, not in `r0`), list of the 207 import stubs in
`.sceStub.text` 0xD29220, scan of all `mftb` instructions.

| Source | Guest sites | Used for |
| --- | --- | --- |
| Import `sys_time_get_system_time` (stub 0xD2AAC0; HLE `runtime/ppu/ppu_sysprx.cpp` line 64) | `Timer::Step` 0x67372C | Frame delta and total of timers T1 (0x112DC), T2 (0x456E20), T3 (0x456E3C). Used only when the step mode is not 0. |
| Same import | `Timer::SetPaused` 0x6735EC, `Timer` constructors 0x6732E0, 0x673358, 0x6734D8, 0x673558, `Timer::SleepTilMinStepInterval` 0x673660 | Start values. The sleep function has no caller. |
| Same import | `evo::kernel::GetHiResTime` 0x6731C0 (function 0x6731AC) | Time stamps. 14 call sites: `main` 0x13A90, 0x13AE8, 0x13B38; `CameraSystem::Update` 0x21BA44; `CameraSystem::DoAutomaticTimeDemo` 0x21E02C; `FPSLabel::RenderUpdate` 0x38B638; `GAMEFLOWMANAGER` constructors 0x390574, 0x390948; `GAMEFLOWMANAGER::onMsgUpdate` 0x391F24; `MEMLabel::Render` 0x39459C; `ClientHandler::updateInput` 0x457064; `ResourceSystem::Update` 0x818844, 0x818C80. |
| Same import | `GetRealTime_Seconds` 0x673290, `get_system_clock_ms` 0x679380, `_initialize` 0x102FC, `clock` 0xC2AD98, `rt_time_platform_*` 0xB2EB4C, 0xB2EDB0, 0xB2EE48, `SceSurMixerEntity::doProcessAsConfigured` 0xC38050, 0xC38144, `GuiSystemComponent::PreloadPart1of3` to `3of3` (6 sites), online code | [INFERENCE] Not game time. I did not trace each site. |
| `sc` 145 `_sys_time_get_current_time` | `spoofSaveFail::getCurrentTime` 0x36BF50, `PlayerProfile::profileSave` 0x378340, `PlayerProfile::createNewProfile` 0x37B774, `setNewSeed_platform` 0xB2B1B4 | Wall clock for save data and random seed. |
| `sc` 147 `_sys_time_get_timebase_frequency` | `GetHiResTickFreq` 0x67318C, `TimingInit` 0x673260, `timeThis` 0x10FC4, static init 0x74D438, profiler constructors 0x74D76C, 0x74DA98, `FpTimer` constructors 0xC8588C, 0xC859A8 | Conversion of time base ticks. |
| `sc` 144 (no name in `lv2_syscall_table.h`) | `gmtime` 0xC1AD3C, `localtime` 0xC1AD94, `mktime` 0xC213DC, `_Ttotm` 0xC2A7F8 | Calendar functions. |
| `mftb` (time base) | 634 sites in 221 functions. Most are Havok: `hkMultiThreadedSimulation::processNextJob` (26), `hkSimulation::integrateInternal` (9), `hkContinuousSimulation::advanceTime` (9). Also `timeThis` 0x10FB4, 0x11070. | [INFERENCE] Statistics. Havok gets its step from the caller (section 4). |
| `sc` 141 `_sys_timer_usleep`, `sc` 142 `_sys_timer_sleep` | 79 and 47 sites. No site in `main`, `ApplicationProcessing`, `Server::Update`, `Client::Present`. | Sleeps in file system, network, audio, and video code. |
| `cellGcmGetLastVBlankTime`, `cellGcmGetVBlankCount`, `sys_timer_*`, `cellSpurs*Tick*` | Not imported. | Nothing. |
| `cellVideoOutGetState` (stub 0xD2A5E0) | `evo::kernel::GetSysRefreshRate` 0x676E14 reads the u16 at 0x1018EF8C+0x16 | Refresh rate. Callers: `main` 0x13A0C, `StartVideo_Intro` 0x50D9C4, `evo::profiler::GetTimingRanges` 0x74E228. |

The game does not read a vblank count or a vblank time.

## 4. Simulation step

### 4.1 The value

The time step of one frame is the delta of the main timer T1. It is not a float
constant such as 1/30.

`main` builds `GlobalVars` on its stack (lifted lines 3908 to 3922):

| Object | Stack address | `GlobalVars` offset | Content |
| --- | --- | --- | --- |
| `TimeMode` A | r1+0x3C8 | +0x00 | `TimeMode(60, true, StepMode 0, 1.0f, 2, true)`: 0x131B4 `li r4,0x3c`, 0x131BC `li r5,1`, 0x131C0 `li r6,0`, 0x131C4 `li r8,2`, 0x131C8 `li r9,1`, call 0x131D0 |
| `TimeMode` B | r1+0x3F0 | +0x28 | Field copy of `TimeMode::s_realTimeMode` 0x1018EE30 (0x131D4 to 0x13238). The default is step mode 1. |
| Timer T1 | r1+0x418 | +0x50 | `Timer(TimeMode*)` 0x67353C at 0x1323C with mode A |
| Timer T2 | r1+0x438 | +0x70 | Same constructor at 0x1324C with mode B |
| Timer T3 | r1+0x458 | +0x90 | Same constructor at 0x1325C with mode B |

Layout of `TimeMode` (0x28 bytes): +0x00 `Time` step in us, +0x08 `Time` step * time rate, +0x10 u32 refresh rate, +0x14 float time rate, +0x18 u32 fixed step count, +0x1C u32 step mode, +0x20 bool vsync mode, +0x21 bool force minimum interval. `Time` is one signed 64-bit microsecond value (`Time::SetTimeMicroSecondsEx` 0x671654).

Layout of `Timer` (0x20 bytes): +0x00 `Time` last frame, +0x08 `Time` total, +0x10 `Time` delta, +0x18 `TimeMode*`, +0x1C bool paused.

`TimeMode::updateValues` 0x672CC8 computes the step: fixed step count (load 0x672CDC) * 1,000,000 / refresh rate (load 0x672CE0, `divwu` 0x672D08, store 0x672D30). The refresh rate is 60: `GetSysRefreshRate` 0x676E14 returns 59.94 for bit 0 of `refreshRates` (GOT 0xE8E7C4), and `main` rounds it (0x13A0C, 0x14C30). So the step is 2,000,000 / 60 = 33,333 us (integer division).

`Timer::Step` 0x673704 sets the delta one time per frame (call at 0x112DC):

| Path | Address | Operation |
| --- | --- | --- |
| Paused | 0x673744, 0x673818 | Delta = 0, last frame = now |
| Step mode 0 | 0x673768, 0x673778 | Delta = step value of the mode = 33,333 us. Total += delta (0x67378C). Last frame = now (0x67379C). |
| Step mode not 0 | 0x6737C4 to 0x67380C | Delta = `(int64)(timeRate * (double)(now_us - lastFrame_us))`. No clamp. |

So today the simulation step is a constant for each frame: 33,333 us in the
menus and 16,667 us in the race (section 4.6). The recomp produces 41 to 45
frames in one second in the race. The race simulation then advances 0.68 to
0.75 s in each second.

Float form: `Time::GetSeconds` 0x67173C = `(float)(double)us * 1e-6f` gives 0.033333f. `Time::GetMilliSeconds` is 0x671780, `Time::GetMicroSeconds` is 0x671778.

### 4.2 The global that holds it

There is no static global. The timer is on the stack of `main`. The game reaches
it through `g_pGlobalVars` 0x10138E40: T1 at +0x50, total at +0x58, delta at
+0x60. A float copy of the total is `evo::renderer::Technique::s_gameTime`
0x101A9948 (written at 0x1129C, read in `Technique::BindAutoParams` 0x7BC51C).

### 4.3 Systems that read the fixed step (T1 delta or total)

Method: `track.py 10138E40 GV`. It finds each TOC-relative load of
`g_pGlobalVars` and follows the register to the function end.

| System | Sites that read T1 delta (+0x60) or total (+0x58) |
| --- | --- |
| Physics | `HavokUpdate(Construct*)` 0x4F0C50, 0x4F0D28; `HavokSystem::Update` 0x4F065C (total); `ConstructManager::Update` 0x4E7930 |
| Particles | `Server::Update` 0x4DF260, then `ParticleEffects::Update(float)` 0x4DF2BC |
| Vehicle AI | `DRIVER::Update` 0x85F40, `DRIVER::BeginFrame` 0x837A0, `DRIVER::CheckResetToTrack` 0x7FB90, `DRIVER::GetAvoidanceForces` 0x8270C, `AIDriverState::Update` 0x15C0CC, `AIBoostManager::Update` 0x64EB4, `AIRACEMANAGER::UpdatePlayerRating` 0x157724, `AIRaceGod::Update` 0x14EEA8, `PackManager::Update` 0x148FA0, `UpdatePackDrift` 0x143F60 |
| Race logic | `AIGagSystem::Update` 0xF0E2C, `UpdateGags` 0xED510, `GagActionRam` 0x1C3B94, `GagActionDeathCam` 0x19A5DC, `VehicleRecovery::update` 0x177F90, `VehicleRecorder::Update` 0x17509C |
| Camera | `CameraSystem::UpdateBoostFOV` 0x1EECC8 |
| Audio and shaders | `MotorStormRender::audioUpdate` 0x271220; `Technique::s_gameTime` |
| Animation | `IKController::DoHeadLookatIK` 0x23B254 |
| Network | `GenericNetSmoother::update` 0x3D1494 |
| Menu and HUD | `EvoTable::ScrollUpdate` 0x3A2594, `TableCell::UpdateEveryFrame` 0x3991FC, `SprayManager::Update` 0x5059A4 |

All these systems change to a measured time with the step mode 1.

### 4.4 Systems that read a measured time today

| Source | Sites |
| --- | --- |
| Timer T2 (`GlobalVars+0x70`, total +0x78), mode B = real time | Stepped in `ClientHandler::updateInput` 0x456E20. Read in `MiniMenu::Render` 0x394F50 (`Time::GetMilliSeconds`). |
| Timer T3 (`GlobalVars+0x90`, total +0x98, delta +0xA0), mode B = real time | Stepped in `ClientHandler::updateInput` 0x456E3C. Read in `OnlineInterface::UpdatePlayers` 0x3D9728 and `GagActionDeathCam` 0x19A62C. |
| `GetHiResTime` | The 14 sites of section 3. |
| `GAMEFLOWMANAGER` own `TimeMode` and `Timer` | Constructors 0x39042C and 0x390800 use the default `TimeMode()` (step mode 1), `Timer::Timer(TimeMode*)` 0x67353C and `GetHiResTime`. |

The race timer of the HUD agrees with the wall clock in the base run (task
text: 11.75 s of race time for 11.95 s of wall time at 27.6 FPS). A timer on
T1 would show 0.92 s per second at that frame rate. So the HUD race timer reads
a measured time: T2, T3, the `GAMEFLOWMANAGER` timer, or `GetHiResTime`.
[INFERENCE] I did not identify the function. No function symbol has a name
with `RaceTime`, `LapTime`, `RaceClock`, `StopWatch` or `TimeDisplay` in game code.

### 4.5 Havok substep

`HavokUpdate(Construct*)` 0x4F0C50 (lifted `func_004F0C50`, `ppu_recomp.cpp_002.cpp`) has two entries.

Entry A (0x4F0C50): dt = T1 delta in seconds. If dt > 0, dt = min(dt, 0.05084746). Then `WorldCollisionListener::PreUpdate(dt)` 0x4E2C3C, `HavokSystem::Update(dt)` 0x4F05D0, `WorldCollisionListener::PostUpdate` 0x4E6218, virtual method 5 of the object with dt.

Entry B (lifted label `loc_004F0D10`, line 223998): dt = T1 delta (0x4F0D28). Lifted statements that compute the substep count `n` and the substep `sub`:

| Lifted line | Statement | Guest address |
| --- | --- | --- |
| 224017 | Label `loc_004F0D54`: start of the substep loop | 0x4F0D54 |
| 224151 | `f0 = *(float*)(r2 + 0x1A20)` (59.0f at GOT 0xE8C0E0) | 0x4F0F4C |
| 224152 | `f1 = fmul(dt, f0)` = dt * 59 | 0x4F0F50 |
| 224156 | `ppu_f2i32(f12, 0)` and the compare with 0x4B7FFFFF: truncate to an integer. The code adds 1 at 0x4F1078, so `n = ceil(dt * 59)` (section 11) | 0x4F0F60 to 0x4F0FB8, 0x4F1078 |
| 224180 | At `loc_004F0FBC` (line 224179): `ppu_f2i64(f12, 0)` = `n` | 0x4F0FBC |
| 224181 | `f31 = fdiv(f13, f1)` = dt / n = substep | 0x4F0FC0 |
| 224185 | `r26 = (u32)n` (line 224184, 0x4F0FCC), `goto loc_004F0D54` | 0x4F0FD0 |
| 224029, 224037, 224039, 224049 | One pass of the loop: `func_004E2C3C` (`PreUpdate`), `func_004F05D0` (`HavokSystem::Update`), `func_004E6218` (`PostUpdate`), `ps3_indirect_call` (virtual method 5), each with the substep in f1 | 0x4F0D84, 0x4F0DA0, 0x4F0DA8, 0x4F0DD0 |
| 224061 to 224142 | Three more copies of the pass. The loop is unrolled. The code supports n = 1, 2 or 3. | 0x4F0E00 to 0x4F0F30 |

If dt > 0.05084746, the code uses n = 3 and a substep of 1/59 s (0x3C8AD8F3 at GOT 0xE8C0D8).

| Frame rate | dt | n = ceil(dt * 59) | Substep = dt / n |
| --- | --- | --- | --- |
| 30 FPS (console) | 33.3 ms | 2 | 16.7 ms |
| 40 FPS | 25.0 ms | 2 | 12.5 ms |
| 45 FPS | 22.2 ms | 2 | 11.1 ms |
| 50 FPS | 20.0 ms | 2 | 10.0 ms |
| 60 FPS | 16.7 ms | 1 | 16.7 ms |

With the measured delta at 40 to 50 FPS, the physics substep is 10 to 12.5 ms (`n` = 2).
The console substep is 16.7 ms. [INFERENCE] This difference causes the change
of the vehicle grip that the patch notes name.

`HavokSystem::Update` 0x4F065C calls `GameVehicleSystem::StepVehicles(dt * 0.5f, bool)` two times (0x4F09B0, 0x4F09D0) around the Havok world step. `StepVehicles` 0x64C21C starts the SPU vehicle jobs (`VehicleSystemBase::ProcessAllVehiclesSPU` 0x8A5F38, `SpuVehicleHandler::Process` 0x8AC6E8, `AddJob` 0x8AC750). [INFERENCE] dt is a part of the job parameters. I did not trace the path of dt into the SPU job.

### 4.6 The fixed step count changes at the vehicle menu

`TimeMode::SetFixedTimeStepFromRefresh(uint)` 0x672E60 stores its argument in
the fixed step count (`+0x18`) and calls `updateValues`. It does not change
the step mode. Two functions call it with `r3 = *(GlobalVars + 0x68)`, which
is the `TimeMode*` of timer T1 (`GlobalVars+0x50` + `Timer+0x18`):

| Caller | Address | Value | Step of T1 after the call |
| --- | --- | --- | --- |
| `VehicleMenuState::EntryAction` 0x561090 | 0x5610D0 `li r4,2`, 0x5610D8 `bl 0x672E60` | 2 | 33,333 us |
| `VehicleMenuState::ExitAction` 0x55C670 | 0x55C6A8 `li r4,1`, 0x55C6B8 `bl 0x672E60` | 1 | 16,667 us |

So the race uses a fixed step of 16,667 us for each frame. The console holds
the real time in the race only at 60 presents in each second. The recomp race
at 41 to 45 FPS runs at 0.68 to 0.75 of the real speed.

`TimeMode::SetTimeStepMode` 0x672CB8 has one direct caller:
`luafunctions::FrameRateMode(lua_State*)` 0x44B19C, call at 0x44B42C with
the value 1 (`li r4,1` at 0x44B428). The scan covers direct `bl` calls
only. I found no call that sets the step mode back to 0.
So the retail patch (step mode 1 in the constructor of T1) stays in effect.
Reproduce: `python callers_of.py "SetTimeStepMode|SetFixedTimeStep"` and
`python ppcdis.py 0x55C670 0x55C6C4`.

Vehicle update completions in the recomp (section 10): about 6 for each race
frame in the base build and in the step mode 1 build. The counter does not
count Havok substeps (section 10). It cannot prove the substep count.

### 4.7 Search for time constants

Method: `consts.py`. It finds each word in the data sections and the TOC-relative
`lfs`/`lfd` loads that read it. The correct float words are: 1/30 = `0x3D088889`
(the task text `0x3E088889` is 0.1333), 1/60 = `0x3C888889`, 30.0 = `0x41F00000`,
60.0 = `0x42700000`, 59.94 = `0x426FC28F`. No code builds one of these constants
with `lis` + `lfs` from the stack. The frame step does not use one of them.

| Constant | Address | Function that loads it |
| --- | --- | --- |
| 1/30 | GOT 0xE87558 | `MotorStormRender::EvaluateWorldTransforms` 0x26DAC0, `match` 0xC0DFF0 |
| 1/30 | GOT 0xE8F2B8 | `evo::motorstorm::WheelCommandListCallback::RenderPreamble` 0x6DCA50, `DefaultCallback` 0x6DD464, `UnblendedCallback` 0x6DDAA4, `BlendedCallback` 0x6DE0E8, `UnblendedRenderCommandListCallback` 0x6DE730 |
| 1/30 | GOT 0xE857C8 | `GagActionRam::OnCollision` 0x1C046C, `RegisterPackets` 0xB567D4 |
| 1/30 | GOT 0xE829EC | `evo::online::cMedius::AddToPlayersMetHistory` 0x90C184 |
| 1/60 | GOT 0xE8A248 | `evo::Ticker::update` 0x3EB098 |
| 1/60 | GOT 0xE8D144, 0xE8D13C | `evo::GuiWidget::updateTime` 0x57C9C8, `evo::GuiBack::process` 0x57C460 |
| 1/60 | GOT 0xE88010, 0xE88348 | `dlc::GuiWidget::updateTime` 0x2CAA70, `dlc::GuiBack::process` 0x2E46C8 |
| 1/60 | GOT 0xE83B54 | `ReadActionFromFile` 0xA9424, `AIGagSystem::LoadGagData` 0xAAEC8 |
| 1/60 | GOT 0xE8D13C group | `SceSurMixerEntity::pushOutputTo8ch256` 0xC37E18 |
| 60.0 | `.rodata` 0x10007180 (vector, four lanes) | No symbol. Users not traced. |
| 0.0166 | `.rodata` 0x10007150 (vector, four lanes) | No symbol. Users not traced. |
| 59.94 | GOT 0xE8E7C4 | `GetSysRefreshRate` 0x676E5C |

The SPU job images (`spuvehicle` 0x100FAD80 and seven others) contain no little-endian
float equal to 1/30, 1/60, 1/50, 30, 60 or 50. SPU code builds constants with
`ilhu`/`iohl` immediates, so this search cannot prove absence.

## 5. Fixed-step code

| Address | System | Constant today | Required change |
| --- | --- | --- | --- |
| `main` 0x131C0; `Config::Config` 0x46E018, 0x46E064; `Timer::Step` 0x673778 | Frame delta T1 and all systems of section 4.3 | 33,333 us in the menus and in the vehicle preview, 16,667 us in the race (section 4.6), for each frame | Step mode 1 in three `TimeMode` constructions: measured delta (change 1, DT4 in section 12) |
| `HavokUpdate` 0x4F0F4C to 0x4F0FBC | Physics substep | `n = ceil(dt * 59)`, substep `dt / n`: 16,667 us at 60 FPS and at 30 FPS; 10 to 12.5 ms at 40 to 50 FPS with the measured delta | No change. The logic of the game stays (section 7 item 3) |
| `GAMEFLOWMANAGER::HasCountdownElapsed` 0x38CAD0 to 0x38CAF8; inline copy in `onMsgUpdate` 0x392EB0 to 0x392EC0; tick count at 0x38D8C0 to 0x38D8D4 and 0x391DE0 to 0x391E00 | Countdown | Frames. Ticks = seconds * (refresh rate / fixed step count): 180 in the race (count 1, section 4.6). Counter +0x70 grows by 1 at 0x390D7C to 0x390D80 for each `onMsgUpdate`. Start value in +0x8C (0x391DB4 to 0x391DD4). | Compare a measured time with seconds * 1,000,000 us (change 4) |
| `MotorStormRender::EvaluateWorldTransforms` 0x26DAC0 | Render: world transforms | 1/30 s for each frame | Multiply by `delta / (1/30)` (change 5) |
| `WheelCommandListCallback::RenderPreamble` 0x6DCA50, `DefaultCallback` 0x6DD464, `UnblendedCallback` 0x6DDAA4, `BlendedCallback` 0x6DE0E8, `UnblendedRenderCommandListCallback` 0x6DE730 | Render: wheel command lists | 1/30 s for each frame | Multiply by `delta / (1/30)` (change 5) |
| `evo::Ticker::update` 0x3EB098, `evo::GuiWidget::updateTime` 0x57C9C8, `evo::GuiBack::process` 0x57C460, `dlc::GuiWidget::updateTime` 0x2CAA70, `dlc::GuiBack::process` 0x2E46C8 | Menus and HUD tickers | 1/60 s for each frame | Multiply by `delta / (1/60)` (change 6) |
| `CameraSystem::Update` 0x217168 | Camera | Own time stamps (`GetHiResTime` 0x21BA44, ring of stamps 0x21BA5C to 0x21BA90). Sets `SetVSyncMode(true)` 0x21BB10 and `ForceMinTimeStepInterval(true)` 0x21BB2C on `GlobalVars+0x00`. T1 delta in `UpdateBoostFOV` 0x1EECC8. | Not found: no per-frame constant identified. Open. |
| `GagActionRam::OnCollision` 0x1C046C, `RegisterPackets` 0xB567D4, `cMedius::AddToPlayersMetHistory` 0x90C184 | Gag action, online | 1/30 s | Not traced. Open. |
| `evo::vehicle::Wheel::setFriction` 0x8A9880, `SurfaceProperties::GetSurfaceFriction` 0x6CDE38 | Tire grip | No 1/30 or 1/60 s load in these functions. | [INFERENCE] Grip follows the physics substep. DT4 keeps the substep logic of the game (section 7 item 3). |
| not found | Water drag | No function symbol has "water" in game code. | None for this game. The water defect belongs to the sequel. |

Details of the countdown (for change 4):

| Address | Operation |
| --- | --- |
| 0x390D7C to 0x390D80 | `this+0x70 = this+0x70 + 1` (frame counter) |
| 0x3918CC, 0x391AF4 | Counter = 0 |
| 0x391DB4 to 0x391DD4 | `this+0x8C = this+0x70` (countdown start) |
| 0x38D89C to 0x38D8A4 | `InitCountdown`: same copy |
| 0x38D8C0 to 0x38D8D4, 0x391DE0 to 0x391E00 | `GameFlow_Countdown321Ticks` 0x1013A634 = `GameFlow_CountDown321Secs` 0x10064124 * (refresh rate / fixed step count) |
| 0x38CAD0 to 0x38CAF8, 0x392EB0 to 0x392EC0 | True when `(+0x70) - (+0x8C) >= n` |
| 0x38FC6C | `GAMEFLOWMANAGER::Render` reads the tick count for the display |

Countdown time today in the recomp race: 180 frames = 4.4 s at 41 FPS, 4.0 s at
45 FPS. The console at 60 FPS: 3.0 s.

## 6. Frame limiter

Guest code: `Client::Present` 0x24EF18 reaches `GcKernel::Present(uint, bool)` (call at 0xC7F84C) and `Ice::Render::KickAndDisplayRenderTarget` 0xC8F9F0:

| Address | Call |
| --- | --- |
| 0xC8FAA8 | `cellGcmSetFlip` |
| 0xC8FAB4 | `cellGcmSetWaitFlip` |
| 0xC8FBF8 | `cellGcmSetFlipImmediate` (path when `Ice::Render::g_gpuHardwareConfig` 0x10277080 +0x1C is 2, test at 0xC8FA90 to 0xC8FA9C) |

`cellGcmSetFlipMode` is called by `Ice::Render::Initialize` 0xC8FE2C and
`Ice::Render::SetDisplaySwapMode` 0xC90490. The game does not read the vblank
count and does not sleep in the frame path (section 3). [INFERENCE] The
console cadence of 30 FPS is the result of one flip wait for each frame and a
frame cost above one vblank period of 16.68 ms.

Recomp:

| Code | Behaviour |
| --- | --- |
| `cellGcmSetWaitFlip`, `vendor/ps3recomp/libs/video/cellGcmSys.c` line 789 | Waits on the flip-done event (33 ms timeout) while the flip has the status WAITING. |
| `cellGcmTickFlip`, `cellGcmSys.c` line 1040 | Called by the vblank beat. Publishes the flip when it does not wait for a take. |
| `frame_clock`, `src/main.cpp` line 229 | Beat period at line 248: 60000/1001 Hz. |
| `gcm_flip_complete_taken_locked`, `cellGcmSys.c` line 1057 | With `GCM_FLIP_AT_TAKE=1`: completes the flip when the frame clock takes the frame, if 16,683,333 ns (`GCM_VBLANK_PERIOD_NS`, line 1056) passed from the last completion (line 1063). Called at line 1579. |
| `scripts/run.py` line 374 | Sets `GCM_FLIP_PROMPT=1` and `GCM_FLIP_AT_TAKE=1` for game runs. |

The HLE functions that behave differently from the console are
`cellGcmSetWaitFlip` and `cellGcmTickFlip`. They release the game 16.68 ms after
the previous completion. They do not align the completion to a vblank beat, and
they do not wait for a second beat. So the minimum frame interval is one vblank
period, and the frame rate is `1 / max(16.68 ms, frame cost)`. The recomp runs
at 45 to 50 FPS because its frame costs 20 to 22 ms. No HLE function returns a
wrong value: `cellVideoOutGetState` (`libs/video/cellVideoOut.c` line 102)
returns the 59.94 Hz flag, the same as an NTSC console.

With the measured delta, the frame limiter needs no change for the game speed.

## 7. Proposed change set

The order is the order of work. Each item names the guest function, the change,
the proof without a game run, and the risk. "Fixture" means a `ppu_context`
with a small block of guest memory and a controlled `sys_time_get_system_time`.

DT4 (section 12) is the patch to ship: item 1 at three sites, four words. Items 4 to 7
are later changes after DT4. Item 3 is not planned.

1. Step mode (the retail patch).
   - Guest function: `main` 0x130C4 (`func_000130C4`, `ppu_recomp.cpp_000.cpp` line 3835). Change 0x131C0 `li r6,0` to `li r6,1` (lifted line 3918: `ctx->gpr[6] = 0` to `1`). Also 0x131C4 `li r8,2` to `li r8,1` (lifted line 3919) to match the retail patch. A native binding replaces a complete function. For one instruction, use a guest patch table with the original instruction word as the anchor. Apply it when the tree is prepared (`prepare` and `transform` in `scripts/native_game_binding.py`). Do not edit the lifted file: the lifter produces it again.
   - Alternative: a `Contract` on `func_006730BC` that forces r6 to 1. It changes all six constructor calls, also the static one at 0x111A8. Less exact.
   - Proof: fixture test on `func_00673704` with step mode 1 and a time sequence of 16,667, 22,222 and 33,333 us. Assert that each delta is equal to the step and that the total is the sum. Control with step mode 0: 33,333 each time. A check script asserts the four patched words in the prepared tree.
   - Risk: low. It is the retail patch. The T1 total follows the wall clock after a stall.
   - DT4 adds two words in `Config::Config()` 0x46DFE4: 0x46E018 `li r6,0` to `li r6,1` (`Config + 0x08`: main menu and vehicle preview) and 0x46E064 `li r6,0` to `li r6,1` (`Config + 0x30`: `Config::GoAsync` transition). The retail patch alone does not change the main menu and the vehicle preview. Section 12 has the table.
2. Clamp of the delta.
   - Guest function: `Timer::Step` 0x673704 (`func_00673704`, `ppu_recomp.cpp_003.cpp` line 68887), path 0x6737C4 to 0x67380C. Change: delta = min(delta, 50,847 us) in a native replacement of the function. The Havok code has the same limit at 0x4F0C50 (0x3D50456C at GOT 0xE8C0D0).
   - Proof: fixture with one step of 500,000 us. Assert a total increase of 50,847 us.
   - Risk: the lap time falls behind the wall clock after a stall. Without the clamp, a long step gives one large physics step.
3. Physics substep: no change planned. The logic of the game stays.
   - The game computes `n = ceil(dt * 59)` substeps for each frame and `substep = dt / n`. One substep is at most 16.95 ms. At 30 FPS this is 2 substeps of 16.7 ms, the console step. At 40 FPS this is 2 substeps of 12.5 ms.
   - Reason: the first design of this item was a fixed substep of 1/60 s with an accumulator. It came from a collapse of DT2. That collapse was a stall of the replay, not the patch (section 11). In the matched pair, DT2 with `n` = 2 costs 0.81 ms more p50 than the base with `n` = 1.
   - An accumulator is a fallback only. Use it if the A/B of DT4 or the user shows glitches at 30 FPS. Fallback design: replace lifted lines 224151 to 224185 (the computation of `n` and `substep`) with one call to a host helper. The helper keeps a static accumulator and computes: `acc += dt; n = floor(acc * 60)`, minimum 1 and at most 3; `acc -= n / 60`; substep = 1/60 s. The helper writes `n` to r26 and the substep to f31. The code then goes to `loc_004F0D54` as before. Proof: test of the helper with the dt sequences 1/30, 1/45, 1/50, 1/60 and one mixed sequence. Assert: each substep is 1/59 s; 59 steps, plus or minus 1, in each window of 1 s; the accumulator is below 1/59 s.
   - Risk of DT4: none in `HavokUpdate`. DT4 changes no instruction of it. [INFERENCE] The substep is 10 to 12.5 ms at 40 to 50 FPS and 16.7 ms on the console. The user evaluates glitches at 30 FPS.
4. Countdown with a measured time.
   - Guest functions: `GAMEFLOWMANAGER::HasCountdownElapsed(int)` 0x38CA50 (`func_00038CA50`) and `GAMEFLOWMANAGER::onMsgUpdate` 0x390BD4 (`func_00390BD4`, `ppu_recomp.cpp_001.cpp` line 421803), inline compare at 0x392EB0 to 0x392EC0. Change: at the start of the countdown (0x391DB4 to 0x391DD4), store the T1 total in us (`g_pGlobalVars` -> +0x58) in a new static. Each compare computes `total - start >= GameFlow_CountDown321Secs * 1,000,000`. A native binding of `func_00038CA50` alone is not sufficient: the inline copy stays frame based.
   - Proof: fixture with a delta of 33,333 us, 22,222 us and 16,667 us. Assert that the countdown ends after 3.000 s, plus or minus one frame, in the three sequences. Game scenario: wall time from "3" to "GO" is 3.0 s, plus or minus 0.1 s, at 30, 45 and 60 FPS.
   - Risk: medium. Two compare sites. The display of the numbers (0x38FC6C) also reads the tick count. It needs a check.
   - Order: a later change after DT4.
5. Render sites with the 1/30 s constant.
   - Guest functions: 0x26DAC0, 0x6DCA50, 0x6DD464, 0x6DDAA4, 0x6DE0E8, 0x6DE730. Change: load the T1 delta in seconds and multiply by `delta / (1/30)`. One helper gives the scale (the `step / baseline` pattern of the gta-vcs-recomp project).
   - Proof: decompile each site before the change. Then a replay with a fixed throttle: the wheel rotation and the world transform after N seconds are equal to the 30 FPS baseline within 5 percent.
   - Risk: medium. [INFERENCE] The role of the constant at each site is not traced. A wrong scale gives a visible jump of the wheels.
   - Order: a later change after DT4.
6. Menu tickers with the 1/60 s constant.
   - Guest functions: 0x3EB098, 0x57C9C8, 0x57C460, 0x2CAA70, 0x2E46C8. Change: multiply by `delta / (1/60)`.
   - Proof: fixture test of `evo::Ticker::update` with a delta of 16,667 us and of 22,222 us. Assert the same scroll position after 1 simulated second.
   - Risk: low. Menus only.
   - Order: a later change after DT4.
7. Audit script.
   - New `tools/framerate_audit.py` (pattern of gta-vcs-recomp): forced deltas 33,333 us, 22,222 us, 16,667 us. It compares these metrics with the 30 FPS baseline: timer total against the wall clock, physics steps per simulated second, countdown time, ticker position. Tolerance 5 percent.
   - Risk: none. It is a test.
   - Order: a later change after DT4.

## 8. Open items

| Open item | Method used | Result |
| --- | --- | --- |
| Function that feeds the HUD race timer | Symbol search for `RaceTime`, `LapTime`, `RaceClock`, `StopWatch`, `TimeDisplay`, `FormatTime` | Not found in game code. The timer reads a measured time (section 4.4). |
| Camera per-frame constants | Tracker on `g_pGlobalVars` (reads in `CameraSystem::UpdateBoostFOV` only) | Not found. `CameraSystem::Update` 0x217168 has 25,544 bytes. Needs a decompile. |
| Role of the 1/30 s constant at 0x1C046C, 0xB567D4, 0x90C184 | Constant search | Not traced. |
| Users of the vector constants at `.rodata` 0x10007150 and 0x10007180 | Constant search | Not traced. No symbol. |
| Path of dt into the SPU vehicle job | Call chain to `SpuVehicleHandler::Process` 0x8AC6E8 | Not traced. |
| Display of the countdown numbers | Call list of `GAMEFLOWMANAGER::Render` | Reads the tick count at 0x38FC6C. Logic not traced. |
| Frame interval distribution in the recomp (menus reach 51 to 78 FPS) | None | Not measured. |
| Ghidra decompile of `HavokUpdate`, `CameraSystem::Update`, `GAMEFLOWMANAGER::onMsgUpdate` | `dsm.open` | The analysis did not finish in the time of this task. All results are from capstone and the symbol table. |
| Cause of the stall of the replay at the race confirmation | Last replay label of each run (section 12) | Open. A stalled run runs the race at 10 to 12 FPS in every exe. |
| Measured A/B of DT4 (four timer words) | None | Open (section 12). |

## 9. Commands that reproduce the tables

Helpers are in `E:/GitRepos/motorstorm-wave1-ppu/temp/framerate/`. Use the TOC
0xE8A6C0 for game code. `fr.py dis` stops at an unconditional branch. Use
`ppcdis.py` for code after a jump table.

Sections 1, 2, 4:

```
cd E:/GitRepos/motorstorm-wave1-ppu/temp/framerate
python fr.py dis 131A4 131D4 E8A6C0
python fr.py dis 13200 13260 E8A6C0
python fr.py dis 13BA4 13C0C E8A6C0
python fr.py dis 11238 11450 E8A6C0
python fr.py dis 673704 673818 E8A6C0
python fr.py dis 672CC8 672E58 E8A6C0
python fr.py dis 6730BC 673180 E8A6C0
python fr.py dis 676E14 676E6C E8A6C0
python fr.py dis 4F0C50 4F1148 E8A6C0
python fr.py dis 38CA50 38CB58 E8A6C0
python fr.py dis 38D880 38D944 E8A6C0
python ppcdis.py 390BD4 390C9C
python ppcdis.py 390CF4 394308
python track.py 10138E40 GV > out_track_gv.txt
python consts.py > out_consts.txt
python retdis.py "F:/MSR-extract/MotorStorm (USA) (En,Fr,Es) (FW1.80)/PS3_GAME/USRDIR/EBOOT.elf" 13018 130D4
python retdis.py "F:/MSR-extract/MotorStorm (USA) (En,Fr,Es) (FW1.80)/PS3_GAME/USRDIR/EBOOT.elf" 605E08 605E40
```

Section 3:

```
python fr.py sc > out_sc.txt
python fr.py stubs > out_stubs.txt
python fr.py callers D2AAC0
python fr.py callers 673638
python fr.py callers 6731AC
```

Section 6:

```
python fr.py dis C8F9F0 C8FC04 E9A128
python fr.py callers D2A7C0
python fr.py callers D2A800
```

Lifted form (run in `E:/GitRepos/motorstorm-mv-recomp`):

```
grep -n "^void func_00011238(" build/generated/ppu5-mainlift-20261204/ppu/ppu_recomp.cpp_000.cpp
grep -n "^void func_000130C4(" build/generated/ppu5-mainlift-20261204/ppu/ppu_recomp.cpp_000.cpp
grep -n "^void func_00390BD4(" build/generated/ppu5-mainlift-20261204/ppu/ppu_recomp.cpp_001.cpp
grep -n "^ *loc_004F0D10:\|^ *loc_004F0D54:\|^ *loc_004F0F4C:\|^ *loc_004F0FBC:" build/generated/ppu5-mainlift-20261204/ppu/ppu_recomp.cpp_002.cpp
grep -n "^void func_0044B19C(" build/generated/ppu5-mainlift-20261204/ppu/ppu_recomp.cpp_002.cpp
grep -n "^void func_00672CC8(\|^void func_006730BC(\|^void func_00673704(" build/generated/ppu5-mainlift-20261204/ppu/ppu_recomp.cpp_003.cpp
```

Do not use `rg` without `--no-ignore` there: `build/` is in `.gitignore`.

Ghidra (eval, JavaScript). The analysis must be complete before the second line:

```js
const db = await dsm.open("F:/MSR-extract/ms1_beta/EBOOT_MSMVdbgUS.ELF");
await db.view("0x11238");   // ApplicationProcessing
await db.view("0x673704");  // Timer::Step
await db.view("0x4f0c50");  // HavokUpdate
await db.view("0x38ca50");  // HasCountdownElapsed
await db.exec("[(hex(ea), name) for ea, name in callers('0x673638')]");
await db.close({ save: false });
```

## 10. Measured results in the recomp

Build: commit `0eedba0c24` plus two words of change 1 in the lifted tree
(`li r6,1` at 0x131C0, `li r8,1` at 0x131C4; exe `dac15bc6ab20`). Base exe
`d8c93f60ac4b`. Same host, alternating runs, replay of the normal-play
profile with no player input.

| Arm | Runs | Frames per second | Frame time p50 | Vehicle update completions |
| --- | --- | --- | --- | --- |
| base, fixed step | 2 | 42.01 +- 0.06 | 23.65 +- 0.05 ms | 221,951 and 225,534 |
| step mode 1 | 2 | 40.72 +- 0.49 | 24.32 +- 0.33 ms | 222,973 and 226,816 |

The frame time difference is +0.67 ms, Welch t = +1.52 (not significant).
The vehicle update completions are equal: about 6 for each race frame in
both arms. `HavokUpdate` computes `n = ceil(dt * 59)` (section 11), so the
base arm has `n` = 1 (fixed step of 16,667 us) and the step mode 1 arm has
`n` = 2 (measured delta of about 24 ms). The equal counts show that the
counter does not count Havok substeps. The counter cannot show the
simulation speed. A speed proof needs a time-based measure (change 7).

## 11. Ground truth from the write-watch runs (2026-12-06)

Source: `PS3RECOMP_VM_WRITE_WATCH=1` on the timer addresses 0x0FEFFC28 to 0x0FEFFC9C. Runs
`20261206T212817.562704Z` (base) and `20261206T213225.459953Z` (DT2). Run 213225 is a stalled
replay run (section 12). Its T1 deltas show the measured path. Its frame rate is not a result.
Analysis scripts are in `E:/GitRepos/motorstorm-wave1-ppu/temp/framerate/` (`phase_fps.py`,
`got_floats.py`). The write-watch collapse is `ww_fields2.py` in
`E:/GitRepos/motorstorm-wave1-ppu/temp/`. Design brief: `dt3_design.md` in the directory of the
analysis scripts.

- The game switches the `TimeMode*` of T1 (0x0FEFFC90) at run time. The race start
  (`Config::Execute` +0x5A8) selects the TimeMode that `main` builds (A, 0x0FEFFC28).
  `Config::ExecuteAsync` +0x180 and `Config::Execute` +0x2FC select a fixed TimeMode at run
  address 0x440F3A08 (fixed step 16,667 us; 33,333 us after the vehicle menu entry).
  `Config::GoAsync` +0xD08 selects a fixed TimeMode at run address 0x440F3A30. `ProgressUpdate`
  0x11450 sets a static real-time mode (0x10138F20) around `ApplicationProcessing` and restores
  the saved mode. The names of the two fixed modes come from the static analysis of 2026-12-07
  (section 12): 0x440F3A08 is `Config + 0x08`, the mode of the main menu and the vehicle preview.
  0x440F3A30 is `Config + 0x30`, a transition of `Config::GoAsync` only.
- Thus a patch of the `main` constructor alone (the retail patch, DT2) does not change the
  main menu and the vehicle preview. The base run stays in the vehicle preview at 52 FPS with
  a T1 delta of 33,333 us: game time runs at 1.73x.
- `HavokUpdate` entry B computes `n = ceil(dt * 59)` (0x4F0F60 truncate, 0x4F1078 add 1), not
  the nearest integer. A frame of 17 ms or more gives n = 2. A frame over 50.847 ms gives
  n = 3 with a substep of 1/59 s.
- DT2 result in run 213225: this is a stalled replay run. Its last label is
  `MOHAWK-observed-normal-race-confirmation-stalled`. The replay sends the race-confirmation
  press a second time while the bike menu is still on screen. The race then runs at 10 to 13 FPS
  with 75 to 110 ms frames from t=100 s. Each frame has 3 substeps. Game time is 0.66x: a frame
  over 50.8 ms gets 3 substeps of 1/59 s (the clamp of the game).
- The stall causes the low frame rate of that run. The DT2 patch does not cause it. Stalled runs
  run the race at 10 to 12 FPS in every exe (section 12). The matched pair is DT2 run 192610 at
  38.7 FPS, p50 24.75 ms, against base run 191807 at 39.7 FPS, p50 23.94 ms. So DT2 has no
  collapse.
- The first design inferred from the stalled run that one physics substep costs about 25 ms of
  main thread time, and that item 3 needs a substep cost below about 12 ms. That inference is
  wrong. In the matched pair, DT2 with `n` = 2 costs 0.81 ms more p50 than the base with `n` = 1.
  Part of that is the correct game speed (the base runs the race at 0.70x). [INFERENCE] The
  substep cost on the main thread is small.
- DT3, first step (6 words; section 12 supersedes it): step mode 1 for A and for
  `Config + 0x30` (0x131C0, 0x131C4, 0x46E064), and one physics substep for each frame with a
  substep equal to the frame time (0x4F0F50 `lfs f1,0xEFC(r2)` = 1.0f; 0x4F0D4C `li r26,1`;
  0x4F0D50 `lfs f31,0x1A10(r2)` = 50.8 ms for a long frame). The vehicle preview uses
  `Config + 0x08`, not `Config + 0x30`. Run `20261206T225715.730848Z` failed acceptance 2 in the
  vehicle preview. Game time is the wall clock time down to about 20 FPS. The frame cost does not
  grow with dt. The 7-word build (DT3B) is the reference arm. Items 4 to 7 stay open.
- TOC constants: 0xE8C0D0 = 0.05084746, 0xE8C0D8 = 1/59, 0xE8C0E0 = 59.0, 0xE8B5BC = 1.0f
  (TOC + 0xEFC). The TOC is 0xE8A6C0.

## 12. DT4: four timer words (2026-12-07)

Source: `dt3_design.md`, second revision of 2026-12-07. DT4 is the patch to ship.
DT3 (7 words) is the reference arm. The repository patch table of DT4 is in PR #429
(`scripts/analysis/patches/EBOOT_MSMVdbgUS.json`, 4 entries).

### 12.1 Timer mode map of the game

The main timer T1 (`GlobalVars + 0x50`, guest address 0x0FEFFC78) holds a `TimeMode*`
(guest address 0x0FEFFC90). The game changes that pointer at run time.

| Time mode | Built by | Selected by | Use |
| --- | --- | --- | --- |
| A (0x0FEFFC28) | `main` 0x130C4, call 0x131D0: `TimeMode(60, vsync 1, step mode 0, time rate 1.0, fixed step 2, force min 1)` | `Config::Execute` +0x5A8 at the race start | The race |
| `Config + 0x08` | `Config::Config()` 0x46DFE4 (`Config::C1`), call 0x46E044: `TimeMode(60, vsync 1, step mode 0, 1.0, 1, 0)` | `Config::Config` (lr 0x46E138), `Config::ExecuteAsync` (store 0x4627F8), `Config::Execute` 0x466354 | The main menu and the vehicle preview, from the boot to the race start. The fixed step count is 2 in the vehicle preview (33,333 us): `VehicleMenuState::EntryAction` passes 2 and `ExitAction` passes 1 to `SetFixedTimeStepFromRefresh` |
| `Config + 0x30` | `Config::Config()` 0x46DFE4, call 0x46E070: `TimeMode(60, vsync 0, step mode 0, 1.0, 1, 0)` | `Config::GoAsync` only (store after 0x46F690) | A transition |
| Static 0x10138F20 | `__static_initialization_and_destruction_0`, call 0x111A4: refresh 30, step mode 1 | `ProgressUpdate` 0x11450 around `ApplicationProcessing`; it restores the saved mode | Already step mode 1. No patch |
| Two fixed modes of `Config::C2` 0x46E4B4 | `Config::C2` (`li r6,0` at 0x46E4E8 and 0x46E534) | No caller in the ELF | No patch |

`Config::C1` has one caller: `Server::Initialise` (call 0x4DEC18). `Config + 0x08` is
the mode of the main menu and the vehicle preview. `Config + 0x30` is not that mode.

### 12.2 The four words

The row numbers are the rows of the design table.

| Row | Address | Expect | Word | Guest change | Purpose |
| --- | --- | --- | --- | --- | --- |
| 1 | 0x131C0 | 0x38C00000 | 0x38C00001 | `li r6,0` to `li r6,1` | A: step mode 1 (race) |
| 2 | 0x131C4 | 0x39000002 | 0x39000001 | `li r8,2` to `li r8,1` | A: fixed step 1 (retail patch) |
| 3 | 0x46E064 | 0x38C00000 | 0x38C00001 | `li r6,0` to `li r6,1` | `Config + 0x30`: step mode 1 (`GoAsync` transition) |
| 7 | 0x46E018 | 0x38C00000 | 0x38C00001 | `li r6,0` to `li r6,1` | `Config + 0x08`: step mode 1 (main menu, vehicle preview) |

Result of DT4: game time is the wall clock time in the main menu, the vehicle
preview and the race. The substep logic of the game stays: `n = ceil(dt * 59)`
substeps of `dt / n` each, at most 16.95 ms. At 30 FPS this is the console step:
2 substeps of 16.7 ms. Below 19.6 FPS (a frame over 50.8 ms) the physics time
slows: 3 substeps of 1/59 s for each frame.

### 12.3 The three Havok words are dropped

Rows 4, 5 and 6 of the design are three words in `HavokUpdate`: 0x4F0F50 (`n` = 1),
0x4F0D4C (one substep for a frame over 50.8 ms) and 0x4F0D50 (a substep of 50.8 ms
for a long frame). DT4 drops them from the table. Reason: they set one substep equal
to the frame time. That is not the console step. The collapse that justified them
was a replay stall (section 11). The 7-word build (DT3B) runs as the reference arm
with `n` = 1: the same game time, with exactly one physics substep for each frame,
equal to the frame time (16.7 to 50.8 ms). The frame cost does not grow with dt.

### 12.4 Only matched runs count for FPS

Rule for all FPS numbers: only matched runs count. The last replay label of a matched
run is `MOHAWK-observed-normal-race-confirmation`. A stalled replay run has the last
label `MOHAWK-observed-normal-race-confirmation-stalled`: the replay sends the
race-confirmation press a second time while the bike menu is still on screen. The
race then runs at 10 to 12 FPS in every exe, with 0 `[native-particle-kernel]` lines
for the first 40 to 70 s. A stalled run counts for T1 delta sums on the measured
path only. The cause of the stall is open.

Report of the experiment agent (2026-12-07). The tables name a run by the six digits
of its time (213225 is `20261206T213225.459953Z`).

| Stalled run | Arm | Race FPS | Frame time p50 |
| --- | --- | --- | --- |
| 210401 | base, flip cap exe | 11.6 | 79.6 ms |
| 210729 | base, flip cap exe | 11.4 | 84.6 ms |
| 213225 | DT2 | 11.9 | - |
| 230711 | DT3, 6 words | 10.3 | - |
| 231120 | DT3, 6 words | 9.7 | - |

| Matched run | Arm | Race FPS | Frame time p50 |
| --- | --- | --- | --- |
| 224704 | base | 43.5 | - |
| 225209 | base | 42.9 | - |
| 224936 | DT3, 6 words | 40.9 | - |
| 225439 | DT3, 6 words | 39.9 | - |
| 191807 | base | 39.7 | 23.94 ms |
| 192610 | DT2 | 38.7 | 24.75 ms |

The matched pair is DT2 run 192610 against base run 191807. DT2 with `n` = 2 costs
0.81 ms more p50 than the base with `n` = 1. Part of that is the correct game speed
(the base runs the race at 0.70x). [INFERENCE] The substep cost on the main thread
is small.

### 12.5 Known limits of the design

The design documents these limits and does not fix them in DT4.

- The Havok substep is `dt / n` with `n = ceil(dt * 59)`: 16.7 ms at 30 and 60 FPS,
  11 to 12.5 ms at 40 to 45 FPS. It is not a fixed 60 Hz step. The user evaluates
  glitches at 30 FPS.
- The countdown is frame based (section 7 item 4): 180 frames, thus 4.5 s at 40 FPS.
- The 1/30 s and 1/60 s constants (section 7 items 5 and 6) stay for each frame.
- `Config::C2` (0x46E4B4) stays fixed. It has no caller in the ELF.

Measured A/B of DT4: open.
