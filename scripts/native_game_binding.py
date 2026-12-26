"""Prepare a private generated-input copy and bind a verified native game entry."""
import argparse
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct

IGNORED_CACHES = {'.neuronav', '__pycache__', '.cache', '.git'}


@dataclass(frozen=True)
class Contract:
    elf_sha256: str
    body_sha256: str
    symbol: str = 'func_006BEAE0'
    original: str = 'game_original_scene_list_evaluate'
    native: str = 'motorstorm_scene_evaluate'
    context: str = 'ppu_context'
    directory: str = 'ppu'
    matcher: str = ''
    windows: tuple = ()  # (ELF file offset, local-store offset, byte count)
    byte_observer: str = ''
    companions: tuple = ()  # ((symbol, body_sha256), ...) verified in the same directory
    havok_tick: bool = False
    update_tick: bool = False
    chase_ticks: bool = False
    chase_history: bool = False


# Identities only: original/generated program bytes never belong in Git.
PRODUCTION = Contract(
    '3e68c72f8fbd6a30ef30d4535462cf70f1cc86d111f56574adb7dd2c255e0706',
    '7b23ca3b8caa320386fb2eb0bca6bcacafce4c1941aaecb706f4f55439bf9939')
JOB_WAIT = Contract(PRODUCTION.elf_sha256,
    'ab53a9f3f0d538a07d6333eb2b45d78a2dd40e2a3dcbe317e08109f96fad5fca',
    'func_00C5C424', 'game_original_job_marker_wait', 'motorstorm_job_marker_wait')
QUEUE_RESET = Contract(PRODUCTION.elf_sha256,
    '71b5a619bc898c6c0feca5256696075311122ee31439896da4e4dc395aaf16c9',
    'func_00C5BF38', 'game_original_queue_reset', 'motorstorm_observe_queue_reset')
QUEUE_RESET_MULTI = Contract(PRODUCTION.elf_sha256,
    '8018cd6ea22c22adf260a4eae47a1ed2056a9fabb3cac57fe21e16e93a8f0ce1',
    'func_00C5D4C0', 'game_original_queue_reset_multi', 'motorstorm_observe_queue_reset_multi')
QUEUE_INIT = Contract(PRODUCTION.elf_sha256,
    'fe86f9867d35717633192c4208b308d59f6910d3673572d3f5d8b5f8a1790c63',
    'func_00C5D1C0', 'game_original_queue_init', 'motorstorm_observe_queue_init')
QUEUE_ADD_JOB = Contract(PRODUCTION.elf_sha256,
    'f072ed2dccd0c49c7124e3274ad16be055ce487c965f761e5ec09aeb16b324c2',
    'func_00C5C6A0', 'game_original_add_job', 'motorstorm_observe_add_job')
MENU_VIDEO = Contract(PRODUCTION.elf_sha256,
    '851fe7b89535f0309c489318fc5be5756103557363de0f18c73e2ccb0b735d25',
    'func_0050C9E8', 'game_original_start_video', 'motorstorm_boot_start_video')
MENU_LANGUAGE = Contract(PRODUCTION.elf_sha256,
    'a2ec3a9e721fa5f60a201e579af96d2e4405404b50a7ebf352803f9e38cb5d79',
    'func_00530A88', 'game_original_language_event', 'motorstorm_boot_language_event')
HAVOK_THREADS = Contract(PRODUCTION.elf_sha256,
    '9a263a15562ae116cbd6d9c252383733477e82c9811a7f8b7f27bc74622e443e',
    'func_00A01220', 'game_original_init_multithreading', 'motorstorm_havok_threads')
# Observers of the vehicle step rate (docs/research/VEHICLE_STEP_RATE.md).
# The HavokUpdate wrapper can also schedule complete physics ticks.
# The lifted bodies of the tree build/generated/ppu5-mainlift-20261204.
VEHICLE_STEP_HAVOK_UPDATE = Contract(PRODUCTION.elf_sha256,
    '0568fc562eb761b591ad6dbd6a75bd6a495f8a8c3d0d7d4b71de4ebabd1ef2a5',
    'func_004F0BF0', 'game_original_havok_update', 'motorstorm_observe_havok_update', havok_tick=True)
VEHICLE_STEP_SYSTEM_UPDATE = Contract(PRODUCTION.elf_sha256,
    '65f37d10d31738e52984aab5e4108e9cc43ea04671acb670795f4e06b1419dab',
    'func_004F05D0', 'game_original_havok_system_update', 'motorstorm_observe_havok_system_update')
VEHICLE_STEP_PRE_UPDATE = Contract(PRODUCTION.elf_sha256,
    '2a3cad3dc9b47ffe723d6fa135f0f92b25a4f6af2a507c3360974a1afaa111d8',
    'func_008A34BC', 'game_original_action_pre_update', 'motorstorm_observe_action_pre_update')
VEHICLE_STEP_POST_POST_UPDATE = Contract(PRODUCTION.elf_sha256,
    'f42db138711d9a27ff00d4218949ae9cb9fcfb9f1c6b613cb0c1f83d35d1bd27',
    'func_008A3CEC', 'game_original_action_post_post_update', 'motorstorm_observe_action_post_post_update')
VEHICLE_STEP_CAR_ACTION = Contract(PRODUCTION.elf_sha256,
    '41f2f6cf9c93332e11fffb1f82b90524582ed27b32e93eb22175a0b23eb1f152',
    'func_00655258', 'game_original_apply_car_action', 'motorstorm_observe_apply_car_action')
VEHICLE_STEP_BIKE_ACTION = Contract(PRODUCTION.elf_sha256,
    '8170e84c8028fc4ec03216e4595880dc9d5dc384048560caf36fa090eb875151',
    'func_00655B2C', 'game_original_apply_bike_action', 'motorstorm_observe_apply_bike_action')
CHASE_UPDATE = Contract(PRODUCTION.elf_sha256,
    '3fae582007c0c0b7e3ea67251ce7d3decc74b488bab8f270d19a163d2419fc37',
    'func_0020AD84', 'game_original_chase_update', 'motorstorm_observe_chase_update',
    chase_ticks=True, chase_history=True)
CHASE_INIT = Contract(PRODUCTION.elf_sha256,
    '02ace7b62818c248f6d12e8ff42e00b8ae09048d3d7ed6c4bfc2288c20480003',
    'func_001F3060', 'game_original_chase_init', 'motorstorm_observe_chase_init')
VEHICLE_STEP_OBSERVERS = (VEHICLE_STEP_HAVOK_UPDATE, VEHICLE_STEP_SYSTEM_UPDATE,
    VEHICLE_STEP_PRE_UPDATE, VEHICLE_STEP_POST_POST_UPDATE, VEHICLE_STEP_CAR_ACTION,
    VEHICLE_STEP_BIKE_ACTION, CHASE_UPDATE, CHASE_INIT)
# The lifted bodies of the tree build/generated/ppu5-mainlift-20261204.
MEMCPY = Contract(PRODUCTION.elf_sha256,
    'f103e2525ff0bc09cb7580a02d3e2cd2525610deb81eacca5627a6eb74655f25',
    'func_00C1F8F8', 'game_original_memcpy', 'motorstorm_memcpy')
# Second contract of the same option: the lifted FwMemcpy 0xC7C724.
FW_MEMCPY = Contract(PRODUCTION.elf_sha256,
    '82a55632dbbb03ea053a49c2fca299f31cfa7f332712ff12a5ff568208a1e894',
    'func_00C7C724', 'game_original_fw_memcpy', 'motorstorm_fw_memcpy')
# Slice S2: renderer::Technique::BindAutoParams 0x7BC040 and its eight lifted
# companion functions in units 003 and 006 (tree build/generated/ppu5-mainlift-20261204).
BIND_AUTO = Contract(PRODUCTION.elf_sha256,
    '203a15257df7bc7443579bc982db81a7ae062158da9554f641ee1e8a3b174590',
    'func_007BC040', 'game_original_bind_auto', 'native_bind_auto',
    companions=(
        ('func_007BBB24', '685e709d92854eb8233556bdd2726ea262facb525805d7b4d351ada1e8ac1aa4'),
        ('func_007BB774', 'c358bd75d86049df459827a7ec4207fa04be0fd3110575ca3f1b13fb70973833'),
        ('func_007BADD4', 'eafd6ab60db8725f010c3bed820e2279fc56af3892d1bf73e42f1d605472f1cc'),
        ('func_00C8DE50', '7ff25e26364776e850dfab1ca68a3592ec58b6ca8794ce65a1aded4d2fb5d64c'),
        ('func_00C8E008', '46c00da085dfc71ae654ab429a6c71989a70b100c36e418f29a4fe3a535cad1e'),
        ('func_00C7E1FC', '45c069f5cc5a91112d0beb49a76fe99d8bd71f945c549eb4c3922186417e5cc4'),
        ('func_007B86AC', '66984d6b98cb24fa4a0d4a3a9dbf8c8fb55a606e614989625e7877bd4bdcf408'),
        ('func_007B869C', 'cb4247a3a8d55cbb9099d94261b467f2b396c99bc211102046e41b2522509b21'),
    ))
# Issue #333: the producer of the native shadow pass. The scope hook is
# ShadowMapModule::GenShadowMap 0x259880 (unit 001). The list hook is
# evo::renderer::RenderList::Render 0x778E08 (unit 003). The producer reads
# the state that the three lifted companions of the list write, so their
# bodies are pinned too.
# The lifted bodies of the tree build/generated/ppu5-mainlift-20261204.
SHADOW_PASS_SCOPE = Contract(PRODUCTION.elf_sha256,
    '2a9a98a13191c734db296611d97d957c81fc6508bfa7a5c045060e53585df51d',
    'func_00259880', 'game_original_shadow_pass_scope', 'native_shadow_pass_scope')
SHADOW_PASS_LIST = Contract(PRODUCTION.elf_sha256,
    'c6a2143fd5ff1c8b14a7b7bba4832e128116b9031ed4218d34a740cd34f00c78',
    'func_00778E08', 'game_original_shadow_pass_list', 'native_shadow_pass_list',
    companions=(
        ('func_007974F0', '7caba658438f8b61ca3b69c46c51fe26e8da844a432833ed0adf9c8adac7b8cb'),
        ('func_00776750', '51277f94f5ebdc51d305c813306f94968fe86f22920e55610c52617987bb45e5'),
        ('func_0079E8A8', '906045f7dd19cc313c86d5ac4f47b9d4f826fcda81e98b8ea17119f3ea6135f3'),
    ))
# DT4 and DT5 of issue #341: the main game timer, the countdown and the 1/60 s UI
# step use measured time.
FRAME_COUNTDOWN = Contract(PRODUCTION.elf_sha256,
    '54378b3d16dbea3295edb165dbd3359f02b592c6645e4109fa6ae9e61de047b2',
    'func_00390BD4', 'game_original_game_flow_update', 'motorstorm_countdown_time')
FRAME_TIME = Contract(PRODUCTION.elf_sha256,
    'f8053fc18bfb9a8a0a86290504c1db792dad89a624878263bde18fd606544470',
    'func_00011238', 'game_original_application_processing', 'motorstorm_frame_time')
# TimeMode::updateValues 0x672CC8 in unit 003 (src/motorstorm/chosen_step.cpp).
TIME_MODE_VALUES = Contract(PRODUCTION.elf_sha256,
    'd1bb45036d059d2426220bd95944590579ac962b52a277c95ecaf25fde45a007',
    'func_00672CC8', 'game_original_time_mode_values', 'motorstorm_time_mode_values')
# Direct lifted callers bypass registry-only observation.
DEPTH_OBSERVER = Contract(PRODUCTION.elf_sha256,
    '310998279275fac817eb1dd146513e5c2c56ec8f941398e32af8a5c6950feec1',
    'func_0029C684', 'game_original_deformation_depth', 'motorstorm_observe_deformation_depth',
    byte_observer='motorstorm_observe_depth_byte')
VISIBILITY = Contract(PRODUCTION.elf_sha256,
    '035be34da5f4b00d47d7c7c0637aeaf93635b53ef209e4033f2ada6f918f7bbf',
    'jobmod_056ac0eea1a6_e12270_spu_func_000083A0',
    'game_original_visibility_box', 'motorstorm_visibility_planes',
    context='spu_context', directory='spu/jobmod_056ac0eea1a6_e12270',
    matcher='game_visibility_code_matches',
    windows=((0xf7b320, 0x83a0, 596), (0xf893f0, 0x16470, 16)))
# Second contract of the same unit: the lifted visibility batch entry 0x88F8.
VISIBILITY_BATCH = Contract(PRODUCTION.elf_sha256,
    'e7f7e87fabf5fbe1b5ee8c48648e4ed4f180d74b39e95007fa7c6dd025b144f1',
    'jobmod_056ac0eea1a6_e12270_spu_func_000088F8', 'game_original_visibility_batch',
    'motorstorm_visibility_batch', context='spu_context',
    directory='spu/jobmod_056ac0eea1a6_e12270', matcher='game_visibility_batch_code_matches',
    windows=((0xf76f80, 0x4000, 0x12580), (0xf89510, 0x16590, 0xb0)))
PCM_CUBIC = Contract(PRODUCTION.elf_sha256,
    'b05fee5d4213b0ff372550313a07ad170788714135bbe979fbecfa86f4999d4f',
    'spu_0000_at_00EDE500_spu_func_00009D5C',
    'game_original_pcm_cubic', 'motorstorm_pcm_cubic',
    context='spu_context', directory='spu/spu_0000_at_00EDE500',
    matcher='game_pcm_cubic_code_matches',
    windows=((0xee535c, 0x9d5c, 1140), (0xeeafc0, 0xf9c0, 368)))
# Particle ports of SPU image 213 (jobmod_556b30b5e654_e12e20).
PARTICLE_RANDOM = Contract(PRODUCTION.elf_sha256,
    '84dc7ff8a5a43c9eafed59de63a9e0a61a96fab485ec6a054b7159d0811e99aa',
    'jobmod_556b30b5e654_e12e20_spu_func_000170D0',
    'game_original_particle_random_run', 'motorstorm_particle_random_run',
    context='spu_context', directory='spu/jobmod_556b30b5e654_e12e20',
    matcher='game_particle_random_code_matches',
    windows=((0xf6f0d0, 0x170d0, 0x18c),))
PARTICLE_RANDOM_INIT = Contract(PRODUCTION.elf_sha256,
    '03e488010c467f00db6fcb7a1915d9fc2ce3c6899a8e70aaed7f41a1e8cd9edf',
    'jobmod_556b30b5e654_e12e20_spu_func_00017248',
    'game_original_particle_random_init', 'motorstorm_particle_random_init',
    context='spu_context', directory='spu/jobmod_556b30b5e654_e12e20',
    matcher='game_particle_random_init_code_matches',
    windows=((0xf6f248, 0x17248, 0x14),))
PARTICLE_COLLISION = Contract(PRODUCTION.elf_sha256,
    '43aa4cfcc5b35189c616de02afa7e761cb329e415057b5c156c5fa2a8a4abe7f',
    'jobmod_556b30b5e654_e12e20_spu_func_0000A87C',
    'game_original_particle_collision_loop', 'motorstorm_particle_collision_batch',
    context='spu_context', directory='spu/jobmod_556b30b5e654_e12e20',
    matcher='game_particle_collision_code_matches',
    windows=((0xf62700, 0xa700, 0x4ec), (0xf6f360, 0x17360, 0x50),))

VEHICLE_UPDATE = Contract(PRODUCTION.elf_sha256,
    '70924550221ba0c8bb06a6a83ad0459f78662c9ccdd541a922613ef4467d17fb',
    'jobmod_8de1770ee613_e1cd40_spu_func_00011FE0',
    'game_original_vehicle_update', 'motorstorm_vehicle_update_entry',
    context='spu_context', directory='spu/jobmod_8de1770ee613_e1cd40',
    matcher='game_vehicle_update_code_matches',
    windows=((0xf98d60, 0x11fe0, 416), (0xf9b234, 0x144b4, 1100), (0xfa7a30, 0x20cb0, 64)))

# Particle command interpreter of SPU image 213 (jobmod_556b30b5e654_e12e20).
PARTICLE_KERNEL = Contract(PRODUCTION.elf_sha256,
    '13c9fcc7c0ea64bd536e7c5fd63a00691839491bd62488b2a508b3b51bc1f2f8',
    'jobmod_556b30b5e654_e12e20_spu_func_00012030',
    'game_original_particle_commands', 'motorstorm_particle_kernel_entry',
    context='spu_context', directory='spu/jobmod_556b30b5e654_e12e20',
    matcher='game_particle_kernel_code_matches',
    windows=((0xf6a030, 0x12030, 0x438), (0xf6f400, 0x17400, 0x98), (0xf6f0d0, 0x170d0, 0x18c), (0xf62700, 0xa700, 0x4ec), (0xf6f360, 0x17360, 0x50)))
# Job main of SPU image 210: third contract of the unit of VISIBILITY_BATCH.
# The identity windows cover code and constant data only. The job writes LS 0x16640
# (the arg-block pointer) and LS 0x16650 (the status flag), and LS [0x16580, 0x16590)
# is a mutable slot. The split matches the two windows of VISIBILITY_BATCH.
PVS_JOB = Contract(PRODUCTION.elf_sha256,
    'd077a59ac336f159287986ae3e5194795bffe17dad550b8a815db707b451f8d8',
    'jobmod_056ac0eea1a6_e12270_spu_func_00004030',
    'game_original_pvs_4030', 'motorstorm_pvs_entry_00004030',
    context='spu_context', directory='spu/jobmod_056ac0eea1a6_e12270',
    matcher='game_pvs_4030_code_matches',
    windows=((0xf76f80, 0x4000, 0x12580), (0xf89510, 0x16590, 0xb0)))

# PPU vehicle batch submit (ProcessAllVehiclesSPU) and wait (WaitForCompletionSPU).
VEHICLE_BATCH_PROCESS = Contract(PRODUCTION.elf_sha256,
    '27d66d9119a1413bfab4f52c600f7224ccdd2dbfdc4cba43d9a23610e379407a',
    'func_008A5F38', 'game_original_vehicle_batch_process', 'motorstorm_vehicle_batch_process')
VEHICLE_BATCH_WAIT = Contract(PRODUCTION.elf_sha256,
    'dec525c251b963b83de6bef5c31b095adc676759ee136f1ed68e16f908e2667d',
    'func_008A5F78', 'game_original_vehicle_batch_wait', 'motorstorm_vehicle_batch_wait')
# Issue #333 fix A: the render pose between the last two physics ticks. The host
# module is src/motorstorm/pose_interpolation.cpp. It reads the guest layout of
# the companions that it pins. Design: temp/issue333/producer/fixa_design_a2.md.
# The lifted bodies of the tree build/generated/ppu5-mainlift-20261204.
POSE_SYNC = Contract(PRODUCTION.elf_sha256,
    '620fa857448e397697e74e272ebfcf5b0377986403a0833c5daa49ffbeb5f6a5',
    'func_0026C4F8', 'game_original_pose_sync', 'motorstorm_pose_sync',
    companions=(
        ('func_0031D6E0', '9a94ee9d19039bebb4eb2fb43144f4d68f8b391377504e0ea39a08762a1eae75'),
        ('func_002686D8', '8704ae8dd2fafe76e363b9ccf257cc0dc56b679a955526e7a429d9fc2741c851'),
        ('func_0064DFDC', '8d59d30db19c98ef0451eb2b18cffd4bef4d9e778bee2aec752d9b053ee9e5cf'),
        ('func_00652154', 'f6da03998f32d7c2e18a6f10753321c588267e67f71b21db92dcc0688f3b6ed2'),
        ('func_0064EF58', '05755173469b79357c30302a1440ad1761b4ad786f1d34e6cb747ef883ebfc87'),
        ('func_006D73FC', 'acd5742ddc79bd1014fc1941ccc1eed1294e06b5bc5becfc4c30851bd05b9dff'),
    ))
POSE_VEHICLE_SYNC = Contract(PRODUCTION.elf_sha256,
    '20cd0a4f1ac63d3639c208ed814de595668d60a2f36baa2c27dfc330662c67e9',
    'func_003304E8', 'game_original_pose_vehicle_sync', 'motorstorm_pose_vehicle_sync')
POSE_RIDER_SYNC = Contract(PRODUCTION.elf_sha256,
    '284f1628a3d5c26d9ebf68002082843c625e9cb0ec97c61ce7ef70b6a0f3a949',
    'func_002340CC', 'game_original_pose_rider_sync', 'motorstorm_pose_rider_sync')
POSE_SET_LOCAL_TO_WORLD = Contract(PRODUCTION.elf_sha256,
    '409e9d62afa22413a1e8b093ed70f1a0b5ad153a7736b861a61a0f2b946daab0',
    'func_0085CB10', 'game_original_pose_set_local_to_world', 'motorstorm_pose_set_local_to_world',
    companions=(
        ('func_0085BEE0', '5a8a4cbb3f31a711e79ae7d6df9b6ad47b16c19f2e21bdc703157d54bb15a04f'),
        ('func_0085BCE8', 'af532824f8ab863212de181aff9f7a5657a9badc96974767a4ad3fb04a3f043d'),
        ('func_0085BA90', 'c4f852ddfed0279c5998dfe8f94cf900172ec1f0b89b28ee3992fc6d2d092711'),
        ('func_0085BAD4', '1a6411f0acd4d5affa936d09e64e17c4cad1ba69020cf80681e7f001533fb4d9'),
    ))
POSE_SET_LOCAL_TO_PARENT = Contract(PRODUCTION.elf_sha256,
    'd53b4b827541247368b34d410f15417691d6245281e970890a5b268c77c5a9c5',
    'func_0085BCA0', 'game_original_pose_set_local_to_parent', 'motorstorm_pose_set_local_to_parent',
    companions=(
        ('func_0085BEE0', '5a8a4cbb3f31a711e79ae7d6df9b6ad47b16c19f2e21bdc703157d54bb15a04f'),
        ('func_0085BCE8', 'af532824f8ab863212de181aff9f7a5657a9badc96974767a4ad3fb04a3f043d'),
    ))
POSE_CHARACTER = Contract(PRODUCTION.elf_sha256,
    '0d3d1a8cb4f0856bc6bf50ce50ae53b3c95e70fd947151310b62bb95adc21382',
    'func_005BB7A4', 'game_original_pose_character_update', 'motorstorm_pose_character_update',
    companions=(
        ('func_00238814', '09eebc1c1309c6c5f01d17d0feb047229759b95ac4e85c1efc2f8935f179a5ce'),
        ('func_00236920', '6f50aa20e41dbd329a5ea5b0fba82c1116a6c56b54479a26ed7d2a068c7751bf'),
        ('func_00237FC4', 'dec07228dd1db8d44cd29972dcbf8e4f13014c43a254e52765be266b1b2cce3f'),
    ))
POSE_CAMERA = Contract(PRODUCTION.elf_sha256,
    '0c77692877e4965753c2db8da3fcfb2615d1a60f307e8a8a8cf1f8a5c5a42e96',
    'func_00217168', 'game_original_pose_camera_update', 'motorstorm_pose_camera_update')
POSE_EVALUATE = Contract(PRODUCTION.elf_sha256,
    '66e250f06bf56222287ea46d322164005f76ef83feac921eeeac1be37164905b',
    'func_00268724', 'game_original_pose_evaluate', 'motorstorm_pose_evaluate')
POSE_RENDER = Contract(PRODUCTION.elf_sha256,
    '704b5072da2f3af50f987b306ffad7f8e01b5a751eeec5ed42484a7c044b4aa7',
    'func_00284564', 'game_original_pose_render', 'motorstorm_pose_render',
    companions=(
        ('func_0026E11C', 'c4204c111812547853f7d90d58f710a3e1d54a05496777a1cb2c0d766c4bf70e'),
        ('func_00281B2C', '1f1bc32af66df94084174e88bc5be4326b7405bf8bd72a447894943afb54853e'),
        ('func_0026D0A8', '7476ee6c92afde2a3516af34317bc2b64e062b2a0565ec78857fe374f22b3570'),
        ('func_0027096C', '6d7597ac4e9e494a291872fa83e71d55df73f0c56dc58f48dba7a40aeaf5c1e6'),
        ('func_006E3474', '1208ab19350daa521c76b21e0421776a259ea96a7647fdd4004deb466f078b69'),
    ))
# Mode 3 (issue 561): the bone matrices of the riders, made inside Render. The
# companions pin the guest layout that mode 3 reads: the scene nodes and the bone
# matrices of a Character, the view record of the camera and its cut flag.
POSE_PREPARE = Contract(PRODUCTION.elf_sha256,
    'bd35502c50466c2b9f65d772729ff1c10578ac9be35e368e02888fb5578c8ee6',
    'func_005BB924', 'game_original_pose_prepare_characters', 'motorstorm_pose_prepare_characters',
    companions=(
        ('func_005B319C', '2e21252601f3faa7706af640167c94bcdc01f9b3ede210698a78eb68fed53bf6'),
        ('func_005B3614', '5a383b334fcd48a61d4c1fa0549dbbeb53197f0bac44291567faf2a018fcaba7'),
        ('func_00274BA0', '60df87ad03ed49ffd535072af91ce7eafcfb56fbb414c9689dd6ce232f386a4b'),
        ('func_001ECBF4', 'eed6efec9b1fa0bd21293a6f963cbabeb7b2c5bb7a380374749da2d94cb59f72'),
    ))
POSE_INTERPOLATION = (POSE_SYNC, POSE_VEHICLE_SYNC, POSE_RIDER_SYNC, POSE_SET_LOCAL_TO_WORLD,
    POSE_SET_LOCAL_TO_PARENT, POSE_CHARACTER, POSE_CAMERA, POSE_EVALUATE, POSE_RENDER, POSE_PREPARE)


def digest(path):
    hasher = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024*1024), b''):
            hasher.update(block)
    return hasher.hexdigest()


_SPACE = frozenset(b' \t\n\r\f\v')   # bytes \s


def _word_at(source, start, end):
    """The bytes \\b on both sides of source[start:end]."""
    before = source[start-1:start]
    after = source[end:end+1]
    return not (before.isalnum() or before == b'_') and not (after.isalnum() or after == b'_')


def _has_word(source, word):
    """re.search(rb'\\b' + word + rb'\\b', source) for an identifier, found by a
    literal search: a regex that starts with \\b scans every byte of the source."""
    index = source.find(word)
    while index >= 0:
        if _word_at(source, index, index+len(word)):
            return True
        index = source.find(word, index+1)
    return False


def _definitions(source, symbol, context):
    """re.finditer(pattern, source) for the definition pattern of definition().

    A definition is `void`, whitespace, then the symbol, so each match starts
    at the `void` just before one occurrence of the symbol. A literal search
    for the symbol finds the candidates; the full pattern then matches at
    that start exactly as re.finditer would (\\b sees the real previous byte).
    Matches end at their `{` and cannot overlap."""
    pattern = re.compile(rb'\bvoid\s+(?P<symbol>' + re.escape(symbol.encode()) + rb')\s*\(\s*'
                         + re.escape(context.encode()) + rb'\s*\*\s*ctx\s*\)\s*\{')
    name, matches = symbol.encode(), []
    index = source.find(name)
    while index >= 0:
        start = index
        while start > 0 and source[start-1] in _SPACE:
            start -= 1
        if start < index and source[start-4:start] == b'void':
            match = pattern.match(source, start-4)
            if match and match.start('symbol') == index:
                matches.append(match)
        index = source.find(name, index+1)
    return matches


def definition(source, symbol, context='ppu_context'):
    matches = _definitions(source, symbol, context)
    if len(matches) != 1:
        raise ValueError(f'Expected one definition of {symbol}, found {len(matches)}')
    match = matches[0]
    depth, pos = 1, match.end()
    while pos < len(source):
        if source[pos:pos+2] == b'//':
            end = source.find(b'\n', pos+2)
            pos = len(source) if end < 0 else end+1
        elif source[pos:pos+2] == b'/*':
            end = source.find(b'*/', pos+2)
            if end < 0:
                raise ValueError('Unterminated reference comment')
            pos = end+2
        elif source[pos] in (34, 39):
            quote = source[pos]
            pos += 1
            while pos < len(source) and source[pos] != quote:
                pos += 2 if source[pos] == 92 else 1
            pos += 1
        else:
            depth += (source[pos] == 123) - (source[pos] == 125)
            pos += 1
            if not depth:
                return match, pos
    raise ValueError('Unterminated reference body')


def chase_pass(body):
    """Patch the verified lift before inserting extra lines for the velocity test."""
    # One line per instruction between these labels. Use guest addresses so a
    # changed lift cannot silently select a different vector or store.
    loads = {0x20AE4C: (0, b'velocity'), 0x20AE70: (0, b'position'), 0x20B2CC: (9, b'direction')}
    stores = {0x20AEE4, 0x20AF28, 0x20AF34,  # speed filter
              0x20B1C4, 0x20B1D4, 0x20B290, 0x20B34C,  # first spring and target
              0x20B488, 0x20B494, 0x20B4AC, 0x20B514}  # second spring and projection
    # Boost uses the frame delta. Keep the profile offset calculation, but
    # only update boost and append to the FOV history on the live pass.
    before = {0x20AEDC: b'if (!chase_ticks) ctx->fpr[0] = ctx->fpr[11]; else ',
              0x20BB64: b'if (past) goto chase_profile;\n        ',
              0x20BC3C: b'chase_profile:\n        ',
              0x20BD7C: b'if (past) goto loc_0020AFD4;\n        '}
    pending = stores | loads.keys() | before.keys() | {0x20B3A8, 0x20B398}
    lines = body.splitlines(keepends=True)
    pc = 0
    for i, line in enumerate(lines):
        if line.startswith(b'loc_'):
            pc = int(line[4:12], 16)
            continue
        if pc in pending:
            pending.remove(pc)
            if pc in before:
                lines[i] = b'        ' + before[pc] + line.lstrip()
            elif pc in loads:
                reg, field = loads[pc]
                dst = b'&ctx->vr[%d]' % reg
                if b'memcpy(' + dst not in line:
                    raise ValueError('Expected the verified chase vector load')
                lines[i] = b'        if (past) memcpy(%s, past->%s, 16); else ' % (dst, field) + line.lstrip()
            elif pc == 0x20B3A8:
                if b'ctx->fpr[0]' not in line or b'+ 0x100' not in line:
                    raise ValueError('Expected the verified forward speed')
                lines[i] = b'        if (past) ctx->fpr[0] = past->forward; else ' + line.lstrip()
            else:
                if not (b'vm_write32(' in line or b'memcpy(vm_base' in line or
                        (pc == 0x20B398 and b'goto loc_0020B97C;' in line)):
                    raise ValueError('Expected the verified chase state update')
                lines[i] = b'        if (chase_ticks) { ' + line.strip() + b' }\n'
                if pc == 0x20B514:
                    # Release both references. Only the live pass runs collision, view and FOV.
                    lines[i] += b'        if (past) goto loc_0020B7AC;\n'
        pc += 4
        if not pending:
            break
    if pending or b'loc_0020B7AC:' not in body:
        raise ValueError('Incomplete chase integration region')
    return b'#include "motorstorm/physics_clock.h"\n' + b''.join(lines)


def transform(source, contract, windows=()):
    for symbol in (contract.symbol, contract.original, contract.native, contract.context):
        if not re.fullmatch(r'[A-Za-z_]\w*', symbol):
            raise ValueError('Invalid binding symbol')
    if bool(contract.matcher) != bool(contract.windows) or len(windows) != len(contract.windows):
        raise ValueError('Expected all verified code/data windows')
    match, end = definition(source, contract.symbol, contract.context)
    body = source[match.start():end].replace(b'\r\n', b'\n')
    if hashlib.sha256(body).hexdigest() != contract.body_sha256:
        raise ValueError('Reference body identity changed; verify it before binding')
    if _has_word(source, contract.original.encode()):
        raise ValueError('Reference symbol already present')
    renamed_body = source[match.start():match.start('symbol')] + contract.original.encode() + source[match.end('symbol'):end]
    if contract.havok_tick:
        # Keep the original timer call and its register effects. Only the verified
        # single-step branch consumes the private delta. Never change T1 itself.
        signature = b'game_original_havok_update(ppu_context* ctx)'
        timer = b'ctx->lr = 0x004F0C54; func_0067173C(ctx); DRAIN_TRAMPOLINE(ctx);'
        if renamed_body.count(signature) != 1 or renamed_body.count(timer) != 1:
            raise ValueError('Expected the verified HavokUpdate timer read')
        renamed_body = renamed_body.replace(signature, signature[:-1] + b', float tick_seconds)')
        renamed_body = renamed_body.replace(timer, timer + b'\n        if (tick_seconds > 0) ctx->fpr[1] = tick_seconds;')
    if contract.chase_ticks:
        # The reset test and spring damping share the target velocity in v11.
        signature = b'game_original_chase_update(ppu_context* ctx)'
        velocity = b'ppu_vx_madd(&ctx->vr[11], &ctx->vr[11], &ctx->vr[31], &ctx->vr[7]);'
        if renamed_body.count(signature) != 1 or renamed_body.count(velocity) != 1:
            raise ValueError('Expected the verified chase target velocity')
        extra = b', unsigned chase_ticks'
        if contract.chase_history:
            renamed_body = chase_pass(renamed_body)
            extra += b', const physics_clock::ChaseInput* past'
        renamed_body = renamed_body.replace(signature, signature[:-1] + extra + b')')
        renamed_body = renamed_body.replace(velocity, velocity + b'''
        if (chase_ticks > 1) {
            float velocity[4];
            ppu_vldf4(&ctx->vr[11], velocity);
            for (float& component : velocity) component /= static_cast<float>(chase_ticks);
            ppu_vstf4(&ctx->vr[11], velocity);
        }''')
    if contract.byte_observer:
        if contract.context != 'ppu_context' or not re.fullmatch(r'[A-Za-z_]\w*', contract.byte_observer):
            raise ValueError('Invalid PPU byte observer')
        # Preserve this TU's actual fast/slow memory policy before temporarily
        # observing calls inside the exact verified function body only.
        reader = contract.original + '_read8'
        prefix = (f'\nuint8_t {contract.byte_observer}(uint64_t, uint8_t (*)(uint64_t));\n'
                  f'static uint8_t {reader}(uint64_t address) {{ return vm_read8(address); }}\n'
                  '#pragma push_macro("vm_read8")\n#undef vm_read8\n'
                  f'#define vm_read8(address) {contract.byte_observer}((address), {reader})\n').encode()
        renamed_body = prefix + renamed_body + b'\n#pragma pop_macro("vm_read8")\n'
    renamed = source[:match.start()] + renamed_body + source[end:]
    # A row with update_tick wraps a lifted body that reads a float argument
    # in f1. The wrapper takes that argument as a float.
    argument = ', float dt' if contract.update_tick else ''
    call = ', static_cast<float>(ctx->fpr[1])' if contract.update_tick else ''
    wrapper = (f'\n// Handwritten game entry; preserve direct and registered callers.\n'
               f'void {contract.native}({contract.context}* ctx{argument});\n'
               f'void {contract.symbol}({contract.context}* ctx) {{ {contract.native}(ctx{call}); }}\n').encode()
    if contract.matcher:
        if not re.fullmatch(r'[A-Za-z_]\w*', contract.matcher) or contract.context != 'spu_context':
            raise ValueError('Invalid local-store matcher')
        if _has_word(source, contract.matcher.encode()):
            raise ValueError('Matcher symbol already present')
        guard = ['\n#include <string.h>\n', f'int {contract.matcher}(const spu_context* ctx) {{\n']
        conditions = ['ctx', 'ctx->ls']
        for i, ((_, address, count), data) in enumerate(zip(contract.windows, windows)):
            if len(data) != count:
                raise ValueError('Truncated verified window')
            guard.append(f'    static const unsigned char window_{i}[] = {{' + ','.join(f'0x{b:02x}' for b in data) + '};\n')
            conditions.extend([f'{address}u + sizeof(window_{i}) <= sizeof(ctx->ls_store)',
                f'memcmp(ctx->ls + {address}u, window_{i}, sizeof(window_{i})) == 0'])
        guard.append('    return ' + ' &&\n        '.join(conditions) + ';\n}\n')
        wrapper += ''.join(guard).encode()
    return renamed + wrapper


def read_windows(elf, contract):
    result = []
    with Path(elf).open('rb') as source:
        for offset, address, count in contract.windows:
            if offset < 0 or address < 0 or count <= 0 or address + count > 0x40000:
                raise ValueError('Invalid verified window bounds')
            source.seek(offset)
            data = source.read(count)
            if len(data) != count:
                raise ValueError('Truncated original ELF window')
            result.append(data)
    return result


def source_root(roots, relative):
    """The generated tree that owns one relative path.

    With two trees, the second holds the lifted SPU images: a path below spu is theirs.
    """
    holders = [root for root in roots if (root/relative).is_file()]
    if len(roots) == 2 and relative.parts[:1] == ('spu',):
        holders.sort(key=lambda root: root != roots[1])
    return holders[0]


# GCM sync wait (issue 333). GcKernel::SyncPreviousFrameInternal polls the RSX
# reference with sys_timer_usleep(30) from 0x00C7EFDC and returns to 0x00C7F7C0.
# The runtime waits on the reference publish only while the loaded guest code
# still holds the three words at the call site. It reads them from the matcher
# header that preparation writes from the verified original ELF. The words
# never enter the repository.
SYNC_WAIT_SITE = 0x00C7EFDC
SYNC_WAIT_LR = 0x00C7F7C0
SYNC_WAIT_HEADER = 'ms_sync_wait_site.h'


def sync_wait_words(data):
    """The three words of the sync wait call site in a big-endian ELF64 image, or None."""
    if len(data) < 64 or data[:6] != b'\x7fELF\x02\x02':
        return None
    phoff, = struct.unpack_from('>Q', data, 32)
    size, count = struct.unpack_from('>HH', data, 54)
    for index in range(count):
        at = phoff + index * size
        if at + 56 > len(data):
            return None
        kind, _flags, offset, address, _physical, filesz, _memsz, _align = struct.unpack_from(
            '>IIQQQQQQ', data, at)
        if kind == 1 and address <= SYNC_WAIT_SITE and SYNC_WAIT_SITE + 12 <= address + filesz:
            words = data[offset + SYNC_WAIT_SITE - address:][:12]
            return struct.unpack('>III', words) if len(words) == 12 else None
    return None


def write_sync_wait_site(output, elf, elf_sha):
    """Write the runtime matcher of the sync wait call site, for the production ELF only."""
    target = Path(output)/SYNC_WAIT_HEADER
    words = sync_wait_words(Path(elf).read_bytes()) if elf_sha == PRODUCTION.elf_sha256 else None
    if words is None:
        target.unlink(missing_ok=True)
        return
    lines = [f'#define MS_SYNC_WAIT_LR 0x{SYNC_WAIT_LR:08X}u', f'#define MS_SYNC_WAIT_EA 0x{SYNC_WAIT_SITE:08X}u']
    lines += [f'#define MS_SYNC_WAIT_W{index} 0x{word:08X}u' for index, word in enumerate(words)]
    text = ('/* Generated by scripts/native_game_binding.py from the verified original ELF. */\n'
            + '\n'.join(lines) + '\n')
    if not target.exists() or target.read_text() != text:
        target.write_text(text)


def prepare(generated, output, elf, manifest, contract=PRODUCTION, *, contracts=None, known_contracts=None,
            spu_generated=None):
    generated, output, elf, manifest = map(lambda p: Path(p).resolve(), (generated, output, elf, manifest))
    spu_root = generated if spu_generated is None else Path(spu_generated).resolve()
    # The lifted SPU images of one build come from one tree: the second, where it is given.
    # Its copy goes last, so it replaces the spu directory of the first tree in the prepared copy.
    roots = (generated,) if spu_root == generated else (generated, spu_root)
    if any(output.is_relative_to(root) or root.is_relative_to(output) or manifest.is_relative_to(root)
           for root in roots):
        raise ValueError('Binding outputs must be separate from original inputs')
    selected = tuple(contracts) if contracts is not None else (contract,)
    if not selected or len({c.symbol for c in selected}) != len(selected):
        raise ValueError('Expected nonempty unique native bindings')
    elf_sha = digest(elf)
    if any(elf_sha != c.elf_sha256 for c in selected):
        raise ValueError('Unsupported original ELF identity for native game binding')
    known = tuple(known_contracts) if known_contracts is not None else (
        (*VEHICLE_STEP_OBSERVERS, PRODUCTION, JOB_WAIT, VISIBILITY, VISIBILITY_BATCH, PCM_CUBIC, PARTICLE_RANDOM, PARTICLE_RANDOM_INIT, PARTICLE_COLLISION, VEHICLE_UPDATE,
         PARTICLE_KERNEL, PVS_JOB, PVS_BODY, DEPTH_OBSERVER, QUEUE_RESET, QUEUE_RESET_MULTI, QUEUE_INIT, QUEUE_ADD_JOB, TIME_MODE_VALUES, FRAME_COUNTDOWN, FRAME_TIME, BIND_AUTO, SHADOW_PASS_SCOPE, SHADOW_PASS_LIST, MENU_VIDEO, MEMCPY, FW_MEMCPY, MENU_LANGUAGE, HAVOK_THREADS)
        + (VEHICLE_BATCH_PROCESS, VEHICLE_BATCH_WAIT, *POSE_INTERPOLATION)
        if elf_sha == PRODUCTION.elf_sha256 else selected)
    # Older observer copies lack the private tick parameters or byte tracing.
    # Admit only that exact legacy recipe when enabling/disabling this feature.
    known = tuple(dict.fromkeys((*known, *selected,
        *(replace(c, byte_observer='') for c in (*known, *selected) if c.byte_observer),
        *(replace(c, havok_tick=False) for c in (*known, *selected) if c.havok_tick),
        *(replace(c, chase_history=False) for c in (*known, *selected) if c.chase_history),
        *(replace(c, chase_ticks=False, chase_history=False) for c in (*known, *selected) if c.chase_ticks))))
    directories = {Path(entry.directory) for entry in known}
    if any(path.is_absolute() or '..' in path.parts for path in directories):
        raise ValueError('Binding directories must stay inside generated inputs')
    files = {}
    for root in roots:
        for path in sorted(root.rglob('*')):
            if IGNORED_CACHES.intersection(path.relative_to(root).parts):
                continue
            if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & 0x400:
                raise ValueError('Generated input contains a reparse point')
            if path.is_file():
                relative = path.relative_to(root)
                if source_root(roots, relative) is root:
                    files[relative] = digest(path)
    if not files or not (generated/'ppu/ppu_recomp.h').is_file():
        raise ValueError('Expected the selected generated tree with ppu/ppu_recomp.h')
    companion_targets = {(Path(entry.directory), entry.context, symbol)
                         for entry in known for symbol, _ in entry.companions}
    for _, _, symbol in companion_targets:
        if not re.fullmatch(r'[A-Za-z_]\w*', symbol):
            raise ValueError('Invalid companion symbol')
    definitions = {}
    companion_hashes = {}
    for relative in files:
        if relative.parent in directories and relative.suffix in {'.c', '.cpp'}:
            source = (source_root(roots, relative)/relative).read_bytes()
            for entry in known:
                if relative.parent == Path(entry.directory) and _definitions(source, entry.symbol, entry.context):
                    definitions.setdefault(entry, []).append((relative, source))
            for directory, context, symbol in companion_targets:
                if relative.parent == directory and re.search(rb'\bvoid\s+' + symbol.encode() + rb'\s*\(\s*' + re.escape(context.encode()) + rb'\s*\*\s*ctx\s*\)\s*\{', source):
                    try:
                        match, end = definition(source, symbol, context)
                        body_sha = hashlib.sha256(source[match.start():end].replace(b'\r\n', b'\n')).hexdigest()
                    except ValueError as error:
                        body_sha = error
                    companion_hashes.setdefault((directory, context, symbol), []).append((relative, body_sha))
    changes, allowed, bindings, grouped = {}, {}, [], {}
    for entry in known:
        candidates = definitions.get(entry, [])
        if len(candidates) != 1:
            if entry in selected:
                raise ValueError('Expected exactly one defining generated translation unit')
            continue
        companion_error = None
        for symbol, expected_sha in entry.companions:
            found = companion_hashes.get((Path(entry.directory), entry.context, symbol), [])
            if len(found) != 1:
                companion_error = ValueError(f'Expected exactly one defining generated translation unit for companion {symbol}')
                break
            _, actual_sha = found[0]
            if isinstance(actual_sha, ValueError):
                companion_error = actual_sha
                break
            if actual_sha != expected_sha:
                companion_error = ValueError(f'Companion body identity changed for {symbol}; verify it before binding')
                break
        if companion_error is not None:
            if entry in selected:
                raise companion_error
            continue
        relative, source = candidates[0]
        try:
            changed = transform(source, entry, read_windows(elf, entry))
        except ValueError:
            if entry in selected:
                raise
            continue
        grouped.setdefault(relative, {}).setdefault(entry.symbol, []).append(entry)
    selected_symbols = {entry.symbol: entry for entry in selected}
    # The copy of a unit may hold three texts: the wanted text, the original,
    # or the text that the manifest of the run before recorded for the unit
    # (`copied_tu_sha256`). So a feature switch builds on the same copy, and
    # the walk is one transform per selected binding, in the order of the
    # contract list. It does not enumerate the combinations of the recipes
    # (2^(n+1) - 2 texts for n functions).
    previous = {}
    if manifest.exists():
        try:
            recorded = json.loads(manifest.read_text())
            items = recorded['bindings']
            for item in items:
                previous.setdefault(Path(item['original_tu']), set()).add(item['copied_tu_sha256'])
        except (json.JSONDecodeError, KeyError, TypeError, AttributeError) as error:
            raise ValueError(f'Binding manifest is not valid: {manifest}. '
                             'Remove it and configure again.') from error
    for relative, symbols in grouped.items():
        if len(symbols) > 64:
            raise ValueError('Too many bindings in one translation unit')
        original = source_root(roots, relative)/relative
        source = original.read_bytes()
        # Legacy and current recipes for the same symbol are alternatives; the
        # selected contract of a function is the one recipe that is applied.
        text = source
        applied = []
        for symbol in symbols:
            entry = selected_symbols.get(symbol)
            if entry is None:
                continue
            text = transform(text, entry, read_windows(elf, entry))
            binding = dict(symbol=entry.symbol,
                original_tu=original.as_posix(),
                copied_tu=(output/relative).as_posix(),
                reference_body_sha256=entry.body_sha256,
                copied_tu_sha256=None, context=entry.context)
            if entry.byte_observer:
                binding['byte_observer'] = entry.byte_observer
            if entry.companions:
                binding['companions'] = [
                    {'symbol': symbol, 'body_sha256': body_sha}
                    for symbol, body_sha in entry.companions]
            applied.append(binding)
        sha = hashlib.sha256(text).hexdigest()
        for binding in applied:
            binding['copied_tu_sha256'] = sha
            bindings.append(binding)
        if applied:
            changes[relative] = text
        allowed[relative] = {sha, *previous.get(original, ())}
    order = {entry.symbol: index for index, entry in enumerate(selected)}
    bindings.sort(key=lambda binding: order[binding['symbol']])
    if not output.exists():
        for root in roots:
            shutil.copytree(root, output, ignore=shutil.ignore_patterns(*IGNORED_CACHES),
                            dirs_exist_ok=root is not roots[0])
    for path in output.rglob('*'):
        if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & 0x400:
            raise ValueError('Prepared input copy contains a reparse point')
    # A copy made before a second root was read holds no file of that root.
    # Copy each missing file from its root; the loop below then checks its identity.
    for entry in files:
        if not (output/entry).exists():
            (output/entry).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_root(roots, entry)/entry, output/entry)
    for entry, sha in files.items():
        destination = output/entry
        expected = hashlib.sha256(changes[entry]).hexdigest() if entry in changes else sha
        actual = digest(destination)
        if actual not in {expected, sha, *allowed.get(entry, ())}:
            raise ValueError(f'Prepared input copy changed or stale: {entry}. '
                             'The generated tree changed, or an edit touched the copy. '
                             f'Move {output} away and configure again.')
    # Feature changes may restore only a known, identity-verified transform.
    # Unknown edits still fail before any copy is written.
    for entry in allowed:
        destination = output/entry
        expected = changes.get(entry)
        if expected is None:
            expected = (source_root(roots, entry)/entry).read_bytes()
        if destination.read_bytes() != expected:
            destination.write_bytes(expected)
    if any(digest(source_root(roots, entry)/entry) != sha for entry, sha in files.items()):
        raise ValueError('Original inputs changed during preparation')
    write_sync_wait_site(output, elf, elf_sha)
    result = dict(bindings[0], elf_sha256=elf_sha, bindings=bindings,
                  input_files={str(p): sha for p, sha in files.items()})
    encoded = json.dumps(result, indent=2)+'\n'
    manifest.parent.mkdir(parents=True, exist_ok=True)
    if not manifest.exists() or manifest.read_text() != encoded:
        manifest.write_text(encoded)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('generated', 'output', 'elf', 'manifest'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--without-world-transforms', action='store_true')
    parser.add_argument('--job-wait', action='store_true')
    parser.add_argument('--visibility', action='store_true')
    parser.add_argument('--visibility-batch', action='store_true')
    parser.add_argument('--pcm-cubic', action='store_true')
    parser.add_argument('--depth-observer', action='store_true')
    parser.add_argument('--menu-boot', action='store_true')
    parser.add_argument('--frame-time', action='store_true',
                        help='Bind the measured game step, race countdown and UI step')
    parser.add_argument('--havok-threads', action='store_true')
    parser.add_argument('--native-memory-copy', action='store_true')
    parser.add_argument('--native-bind-auto', action='store_true',
                        help='Bind the native renderer::Technique::BindAutoParams')
    parser.add_argument('--native-shadow-pass', action='store_true',
                        help='Bind the native shadow pass producer hooks of issue 333')
    parser.add_argument('--queue-call-observation', action='store_true',
                        help='Observe verified queue reset/init/publication calls')
    parser.add_argument('--particle-random', action='store_true',
                        help='Bind the verified particle random generator of SPU image 213')
    parser.add_argument('--particle-collisions', action='store_true',
                        help='Bind the verified particle-box collision loop of SPU image 213')
    parser.add_argument('--native-vehicle-update', action='store_true',
                        help='Bind the verified vehicle update of SPU image 219')
    parser.add_argument('--native-vehicle-batch', action='store_true',
                        help='Bind the PPU vehicle batch process/wait hooks and SPU vehicle template capture')
    parser.add_argument('--native-particle-kernel', action='store_true',
                        help='Bind the verified native particle command kernel of SPU image 213')
    parser.add_argument('--native-pvs', action='store_true',
                        help='Bind the native kernel of the PVS job main of SPU image 210')
    parser.add_argument('--vehicle-step-log', action='store_true',
                        help='Bind the vehicle step rate observers of the [vstep] log')
    parser.add_argument('--pose-interpolation', action='store_true',
                        help='Bind the nine pose interpolation hooks of issue 333')
    parser.add_argument('--spu-generated', type=Path,
                        help='Second generated tree that holds the lifted SPU images')
    args = parser.parse_args()
    selected = ([] if args.without_world_transforms else [PRODUCTION]) + ([JOB_WAIT] if args.job_wait else []) + ([VISIBILITY] if args.visibility else []) + ([PCM_CUBIC] if args.pcm_cubic else []) + ([VISIBILITY_BATCH] if args.visibility_batch else [])
    if args.menu_boot:
        selected.extend((MENU_VIDEO, MENU_LANGUAGE))
    if args.frame_time:
        selected.extend((FRAME_COUNTDOWN, FRAME_TIME, TIME_MODE_VALUES))
    if args.havok_threads:
        selected.append(HAVOK_THREADS)
    if args.vehicle_step_log:
        selected.extend(VEHICLE_STEP_OBSERVERS)

    if args.native_memory_copy:
        selected.extend((MEMCPY, FW_MEMCPY))
    if args.native_bind_auto:
        selected.append(BIND_AUTO)
    if args.native_shadow_pass:
        selected.extend((SHADOW_PASS_SCOPE, SHADOW_PASS_LIST))
    if args.depth_observer:
        selected.append(DEPTH_OBSERVER)
    if args.queue_call_observation:
        selected.extend((QUEUE_RESET, QUEUE_RESET_MULTI, QUEUE_INIT, QUEUE_ADD_JOB))
    if args.particle_random:
        selected.extend((PARTICLE_RANDOM, PARTICLE_RANDOM_INIT))
    if args.particle_collisions:
        selected.append(PARTICLE_COLLISION)
    if args.native_vehicle_update:
        selected.append(VEHICLE_UPDATE)
    if args.native_vehicle_batch:
        selected.extend((VEHICLE_BATCH_PROCESS, VEHICLE_BATCH_WAIT))
        if VEHICLE_UPDATE not in selected:
            selected.append(VEHICLE_UPDATE)
    if args.native_particle_kernel:
        selected.append(PARTICLE_KERNEL)
    if args.native_pvs:
        selected.extend((PVS_JOB, PVS_BODY))
    if args.pose_interpolation:
        selected.extend(POSE_INTERPOLATION)
    result = prepare(args.generated, args.output, args.elf, args.manifest, contracts=selected,
                     spu_generated=args.spu_generated)
    print('Verified native game bindings:', ', '.join(b['symbol'] for b in result['bindings']))


# Observers of the rider release (issue 333: the dismount of the player bike).
# VehicleComponent::ApplyDamage 0x338474, VehicleComponent::DoLevelDamage
# 0x335058 and AIRACEMANAGER::KillDriver 0x152DB0. They print the inputs of the
# decision under MS_VEHICLE_TRAJECTORY=1 and bind with the vehicle step log.
# The lifted bodies of the tree build/generated/ppu5-mainlift-20261204.
# The block stands after main(): docs/reference/SWITCHES.md pins the line
# numbers of the options in main().
DISMOUNT_APPLY_DAMAGE = Contract(PRODUCTION.elf_sha256,
    '500837983f74b218e12fcceb101a2cb7fcf733d7f7656c4f584530ece37b42f0',
    'func_00338474', 'game_original_apply_damage', 'motorstorm_observe_apply_damage')
DISMOUNT_LEVEL_DAMAGE = Contract(PRODUCTION.elf_sha256,
    'ad5c9d0a1f601e6f3aaaa1869e312f7b03cf543f4d1bdd92a4eaf97ae84fae92',
    'func_00335058', 'game_original_level_damage', 'motorstorm_observe_level_damage')
DISMOUNT_KILL_DRIVER = Contract(PRODUCTION.elf_sha256,
    '3f883c3c16cc49da8c75bf4cac736e175c8e6968bf248ab84174a59af5c42fa7',
    'func_00152DB0', 'game_original_kill_driver', 'motorstorm_observe_kill_driver')
VEHICLE_STEP_OBSERVERS += (DISMOUNT_APPLY_DAMAGE, DISMOUNT_LEVEL_DAMAGE, DISMOUNT_KILL_DRIVER)

# Native kernel of the PVS job, entry 1 (issue 333): the job main 0x43C0 of SPU image 210.
# Lifted 0x4238 calls it after its tag wait. The kernel does not hold 0x4218 and 0x4238 (channel
# operations), so a run of entry 0 stops at 0x4238 and lifted 0x4238 calls entry 1. The entry has
# no matcher: a run starts through the admission of entry 0, whose two windows cover 0x43C0.
# --native-pvs selects PVS_JOB and PVS_BODY together. The block stands after main() so that the
# line numbers of the options in main() do not move (docs/reference/SWITCHES.md).
PVS_BODY = Contract(PRODUCTION.elf_sha256,
    '3f6e05be35bababe3d62f73c32ffc369c752c5442157a2d916daaf8f7fdb4630',
    'jobmod_056ac0eea1a6_e12270_spu_func_000043C0', 'game_original_pvs_43C0',
    'motorstorm_pvs_entry_000043C0', context='spu_context', directory='spu/jobmod_056ac0eea1a6_e12270')

# Observers of the arm trace (issue 333: the arms of the rider move in
# pulses). Character::IKFixUp 0x236920, IKController::DoArmIK 0x23D638,
# IKController::DoFootIK 0x23D070, Vehicle::HierarchyGet 0x6D73FC and
# Hierarchy::Evaluate 0x85BEE0 read guest memory and write none.
# Character::ApplyRagdoll 0x237FC4 writes the blend weight of the ragdoll
# only with MS_ARM_RAGDOLL_BLEND_ZERO=1. They print under MS_ARM_TRACE=1 and
# bind with the vehicle step log.
# The lifted bodies of the tree build/generated/ppu5-mainlift-20261204.
# The block stands after main(): docs/reference/SWITCHES.md pins the line
# numbers of the options in main().
ARM_IK_FIXUP = Contract(PRODUCTION.elf_sha256,
    '6f50aa20e41dbd329a5ea5b0fba82c1116a6c56b54479a26ed7d2a068c7751bf',
    'func_00236920', 'game_original_ik_fixup', 'motorstorm_observe_ik_fixup')
ARM_DO_ARM_IK = Contract(PRODUCTION.elf_sha256,
    'f5e2bd4d092751dace4aba9147f8f814550b0c5109572137fb93d6459f2d552c',
    'func_0023D638', 'game_original_do_arm_ik', 'motorstorm_observe_do_arm_ik')
ARM_DO_FOOT_IK = Contract(PRODUCTION.elf_sha256,
    'ed2f636e765837c2924970ed8b34d59b8f5ec4f575f48d473063a76fb8bb9a4b',
    'func_0023D070', 'game_original_do_foot_ik', 'motorstorm_observe_do_foot_ik')
ARM_HIERARCHY_GET = Contract(PRODUCTION.elf_sha256,
    'acd5742ddc79bd1014fc1941ccc1eed1294e06b5bc5becfc4c30851bd05b9dff',
    'func_006D73FC', 'game_original_hierarchy_get', 'motorstorm_observe_hierarchy_get')
ARM_EVALUATE = Contract(PRODUCTION.elf_sha256,
    '5a8a4cbb3f31a711e79ae7d6df9b6ad47b16c19f2e21bdc703157d54bb15a04f',
    'func_0085BEE0', 'game_original_evaluate_hierarchy', 'motorstorm_observe_evaluate_hierarchy')
ARM_APPLY_RAGDOLL = Contract(PRODUCTION.elf_sha256,
    'dec07228dd1db8d44cd29972dcbf8e4f13014c43a254e52765be266b1b2cce3f',
    'func_00237FC4', 'game_original_apply_ragdoll', 'motorstorm_observe_apply_ragdoll')
# The arm limit (issue 333, candidate 3): hkSkeletonUtils::transformLocalPoseToWorldPose
# 0x9C140C. The observer changes the blended local pose of the player rider at
# the call of DoRagdollFeedback (0x2438EC) with MS_ARM_RAGDOLL_POS_LIMIT or
# MS_ARM_RAGDOLL_ROT_LIMIT above 0. The body is in unit 004.
ARM_TRANSFORM_LOCAL_TO_WORLD = Contract(PRODUCTION.elf_sha256,
    'f57b870f1bb4487c24ed8335ea07a83b7b335bad6683acb0ae8b7b561a68e075',
    'func_009C140C', 'game_original_transform_local_to_world', 'motorstorm_observe_transform_local_to_world')
VEHICLE_STEP_OBSERVERS += (ARM_IK_FIXUP, ARM_DO_ARM_IK, ARM_DO_FOOT_IK, ARM_HIERARCHY_GET, ARM_EVALUATE,
                          ARM_APPLY_RAGDOLL, ARM_TRANSFORM_LOCAL_TO_WORLD)
# Update per tick (issue 333, docs/NATIVE_GAME.md "Update per tick"): the
# wrapper runs MotorStorm::Update 0x004EBD10 once per tick of the plan of the
# frame. It binds with the vehicle step observers. The wrapper and the lifted
# body stand in src/motorstorm/update_per_tick.cpp. The lifted body is in unit
# 002 of the tree build/vdirect/native-world-input/ppu. The block stands after
# main() (docs/reference/SWITCHES.md pins the line numbers of the options in
# main()) and before the two ragdoll contracts: check_vehicle_step_log.py
# pins the last two entries of the vehicle step observers.
UPDATE_PER_TICK = Contract(PRODUCTION.elf_sha256,
    'ff6e78763c641c9b930b49a9d151a324378547a380704d494f944735f685228c',
    'func_004EBD10', 'game_original_motorstorm_update', 'motorstorm_update_per_tick', update_tick=True)
VEHICLE_STEP_OBSERVERS += (UPDATE_PER_TICK,)
# The ragdoll drive with the tick as dt (issue 333, candidate E):
# RagDollController::DoRagdollFeedback 0x2432B0. The observer gives the tick
# seconds of the Havok wrapper as dt to the call of the player rider with
# MS_ARM_RAGDOLL_DT_TICK=1. The body is in unit 001.
ARM_RAGDOLL_FEEDBACK = Contract(PRODUCTION.elf_sha256,
    '6720cc79f54d953d47b08afb63c23d159cfc29b13d344773f6409007305d9f86',
    'func_002432B0', 'game_original_ragdoll_feedback', 'motorstorm_observe_ragdoll_feedback')
VEHICLE_STEP_OBSERVERS += (ARM_RAGDOLL_FEEDBACK,)
# The ragdoll drive refreshed at each further tick (issue 333, candidate D
# form 1): hkRagdollRigidBodyController::driveToPose 0x9A02E4. The observer
# saves the arguments of the call of DoRagdollFeedback (0x243AD8) of the
# player rider with MS_ARM_RAGDOLL_TICK_DRIVE=1; the Havok entry calls the
# original again at each further tick of the frame. The body is in unit 004.
ARM_DRIVE_TO_POSE = Contract(PRODUCTION.elf_sha256,
    '38680b3d246cffe55b02fe93953033fceeb7d23ead5310b740fb9ec0ba32d7f4',
    'func_009A02E4', 'game_original_drive_to_pose', 'motorstorm_observe_drive_to_pose')
VEHICLE_STEP_OBSERVERS += (ARM_DRIVE_TO_POSE,)
# The ragdoll base of the player rider (issue 333, chain L). MS_ARM_TRACE=2
# keeps the two poses and the two base matrices of the call of
# DoRagdollFeedback on the [arm] line; three diagnostic switches change the
# base at tick 1 and more of a frame. hkPose::getPoseModelSpace 0x9BF690 (the
# call of DoRagdollFeedback returns to 0x002434E0) and
# hkRagdollInstance::getPoseModelSpace 0x9A1F40 (that call returns to
# 0x00243778) are in unit 004. AnimatedObject::Update 0x5A6890 (the call of
# Character::Update returns to 0x00238978) is in unit 002.
RAGDOLL_POSE_MODEL_SPACE = Contract(PRODUCTION.elf_sha256,
    'dc1af5cf35d8922b6ae5fae5d3c32f0552ca456c8f9e7688325fa3d6e0320c6a',
    'func_009BF690', 'game_original_pose_model_space', 'motorstorm_observe_pose_model_space')
RAGDOLL_INSTANCE_POSE_MODEL_SPACE = Contract(PRODUCTION.elf_sha256,
    '33227ca0438f0a45ffb7b0f63a21a219ab15fe367b0b9df90d580c522b15a37a',
    'func_009A1F40', 'game_original_ragdoll_pose_model_space', 'motorstorm_observe_ragdoll_pose_model_space')
ANIMATED_UPDATE = Contract(PRODUCTION.elf_sha256,
    '083271465a8daf13722311594da3623bec05436b12ee23ff65af51d45b35d86f',
    'func_005A6890', 'game_original_animated_update', 'motorstorm_observe_animated_update')
VEHICLE_STEP_OBSERVERS += (RAGDOLL_POSE_MODEL_SPACE, RAGDOLL_INSTANCE_POSE_MODEL_SPACE, ANIMATED_UPDATE)

# The program entry stands after the last contract: the configure runs this
# file as a program, and a contract that stands after the entry is not bound.
if __name__ == '__main__':
    main()
