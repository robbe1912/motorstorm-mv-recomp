"""Prepare a private generated-input copy and bind a verified native game entry."""
import argparse
from collections import Counter
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import re
import shutil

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
# SETTINGS and QUIT GAME in the main menu (MS_PC_OPTIONS, src/motorstorm/pc_options_menu.cpp and options_pages.cpp).
PC_OPTIONS = tuple(Contract(PRODUCTION.elf_sha256, digest, symbol, 'game_original_' + name, 'motorstorm_' + name)
    for digest, symbol, name in (
        ('9065822ccbe8fe44fc23f72790a21c586a85938cc1297b02216748afd55f94af', 'func_005351DC', 'main_menu_entry'),
        ('b536c45a8a954b0d31986101ac4fcf4299ef4cb028e90562c8afb5661479af2d', 'func_00534C04', 'main_menu_exit'),
        ('a2d3b31311b9ecb8993dcc3f9806e25d15624a9844a2c581f863d7c1ddef5dde', 'func_00534F70', 'main_menu_update'),
        ('40925f4a7a72ab02afbe5a1b74571832c600d8d7105c157e01f732085bb7d1be', 'func_00535884', 'menu_handle_event'),
        ('35ebf61f7e01b127dfae6353b613bb01f89bc2ac0facc9a6a83a2e742f38ddea', 'func_00534ED8', 'main_menu_accept'),
        ('d30fdb4e9bbfa3ba73c0fb3cec50103619566940194d0932c817caa3332ab257', 'func_0054F558', 'setup_page'),
        ('7e8e0e8aebe841587fc747be0678132089da35dab50477cf832d8f48dd341eb4', 'func_00551A58', 'setup_audio'),
        ('4633c195df5ee7fa886178e43d45e0a3c05383df268d810aa531bcf8d66dd741', 'func_00559014', 'setup_controls'),
        ('d963f0aa25a1f7c69806ebe55a4f5f86b5b1bca1aaa0ecb8f333c5a1ca00d948', 'func_005433A0', 'setup_end'),
        ('426e16bc67779af8225a4b939a1e51f2599d83c8d87c325c92101df8e9cfb682', 'func_0054E900', 'setup_render'),
        ('bce19a93f0e46852817649c3188018a8e0d904ee9ff0a1d6e5abe7ae2f2561e1', 'func_00390800', 'race_made'),
        ('5b3e9e135f041a5e772dd1a739017d65880470b53a65fad2192fdb5ee9195b22', 'func_0038E9E4', 'race_gone'),
    ))
# MOTION BLUR and SCREEN SHAKE in SETTINGS (MS_MOTION_BLUR, MS_SCREEN_SHAKE, src/motorstorm/camera_motion.cpp).
CAMERA_MOTION = tuple(Contract(PRODUCTION.elf_sha256, digest, symbol, 'game_original_' + name, 'motorstorm_' + name)
    for digest, symbol, name in (
        ('90de11a66fd2ba372e3ed0835c25d84522f1381e0c6f47111d2bb50196bb7502', 'func_00794744', 'blur_view'),
        ('a0d3734d68e14f3119f60dd0fc19c7cc7ae3dec345cd542e8f5f535d9fd2afe4', 'func_0073FA5C', 'blur_object'),
        ('48f0396d2c78c14213d6f5e67ff46293d1790bfa78afc0931ae5e6c7731b2413', 'func_001DDE3C', 'camera_shaken'),
    ))
# SHADOWS OFF in SETTINGS (RSX_SHADOW_SCALE=off, src/motorstorm/shadow_switch.cpp).
SHADOW_SWITCH = Contract(PRODUCTION.elf_sha256,
    '2a9a98a13191c734db296611d97d957c81fc6508bfa7a5c045060e53585df51d',
    'func_00259880', 'game_original_shadow_map', 'motorstorm_shadow_map')
# SHADOW DISTANCE in SETTINGS (MS_SHADOW_DISTANCE, src/motorstorm/shadow_distance.cpp).
SHADOW_DISTANCE = Contract(PRODUCTION.elf_sha256,
    'cb095d5e078844de9be2b24a9cbd7bfc8658e98502f3095bfc371f80e29b1626',
    'func_006BE7E8', 'game_original_visible_set', 'motorstorm_visible_set')
# SETTINGS in the pause menu of a race (MS_PC_OPTIONS, src/motorstorm/pause_settings.cpp).
RACE_RENDER = Contract(PRODUCTION.elf_sha256,
    'ec888f68c1cde1a563863996f47897e3054f708e62b413150f6b0823a767ac40',
    'func_0038F09C', 'game_original_race_render', 'motorstorm_race_render')
# The buttons of its menu. CONSOLE_FRAMES has the same function, so this is for a build without the frame time.
PAUSE_EVENT = Contract(PRODUCTION.elf_sha256,
    '219244059ccd10d64ecb24473668f82eaa5f4864f84180b96453757277662e08',
    'func_004D32DC', 'game_original_osd_script_event', 'motorstorm_pause_event')
# WRECKREATION, a race of the own choice (MS_WRECKREATION, src/motorstorm/wreckreation_page.cpp and wreckreation_race.cpp).
WRECKREATION = tuple(Contract(PRODUCTION.elf_sha256, digest, symbol, 'game_original_' + name, 'motorstorm_' + name)
    for digest, symbol, name in (
        ('cd94ce4b39826ee24dd1f6683ba87bbbb690ef44da2f2a55a61c3eb1032dc30b', 'func_002E3BB4', 'wreck_menu_items'),
        ('a551e49f29af3215819c79cabace88d8b8e5d5d914e8ad93bcf954c472874336', 'func_002E3AAC', 'wreck_item_selected'),
        ('551f9a15fe13103f74d966b4ce45da1694d811dba23e85e47081c3f4a693f225', 'func_002E3B18', 'wreck_cancel_selected'),
        ('aac8e4d9e591f1e5ed3c2bc1032305e36bddfe1ba5ce4c2a2e0b2fd321765e76', 'func_002E3628', 'wreck_page_event'),
        ('18efc5a167932be425b69557f01f5dcfc1403cce3da85dc174138933d7391f38', 'func_002C5890', 'page_render'),
        ('357a5b0725cb268082b23ad85f1a0678e3e27e1fc278928de6c3eecde3d11c1d', 'func_00515B74', 'race_info'),
        ('5bdbd62160bf076a2c67c1b03fd7917ff2a0d6920fe9ac0a827398b0627682b8', 'func_00357C44', 'race_grid'),
        ('514d72b3678fa1f85793556c9d60e85fd4749513030f58f3da49afed89f0a2fa', 'func_0011E4C0', 'event_file'),
        ('8f7920c227293090bcc57fddd7963c6a91ea3e926489c57b16a6439bf112bd75', 'func_002DC3DC', 'loading_picture'),
        ('fe7a757bc048f6835787770ebdcc21dd569d9d564c876fad7901823577e8789f', 'func_0035F0B0', 'vehicle_liveries'),
        ('871a5b5f2995da8e31601e8687b69499dbfb18af6573bda4fc5de124be23c6c2', 'func_00075D48', 'flocking_response'),
        ('81a8ac216168b5abf01a8f9fb21feea7b1a1953ff6a1c71ef2f5e3025809bb66', 'func_00305338', 'trial_pause'),
        ('c62792711d1de181c18ff8cf35ba473f06822a2ba103036c56ab88515c7d5424', 'func_0030B140', 'trial_ghosts'),
        ('5ce2cacd04327c41fbf1d93294cff857c1b9d924f86210332a37e7c9e6709fae', 'func_00479A24', 'create_player'),
        ('d619d6c95d8f3fcc69da225c5469e39b49209640fba82e07ebbefb579c70b2be', 'func_003083FC', 'trial_execute'),
        ('c4204c111812547853f7d90d58f710a3e1d54a05496777a1cb2c0d766c4bf70e', 'func_0026E11C', 'world_update'),
        ('1f1bc32af66df94084174e88bc5be4326b7405bf8bd72a447894943afb54853e', 'func_00281B2C', 'render_world'),
        ('3f4de4e54fcd11094b58e3cebeacc3cd22c3f875a5f46d82c73eee7a143b839c', 'func_0028DAEC', 'shadow_list'),
        ('eb4e21cf055124af887f749246039807db9bbc5b03b6a7a4625ddccb147e092d', 'func_0026D0A8', 'world_transforms'),
        ('3c4bb0baab88bb9a1760508fdc0f06b3dd97620b203a22620758f0abf672528b', 'func_008B0C7C', 'engine_sound'),
        ('1dab79fb538b7c73c2e22dd9e3598a3e505893b53858f8ca7ac924d2bad41e2f', 'func_0088E5F8', 'tyre_sound'),
        ('ee7ced8d2ad53a8ea5ef3fd1c81261dbbfaa9e7d93a54e73d3a2f7224dc2d4fa', 'func_00793604', 'view_execute'),
        ('d1d61df701f44cbdbc77b1a979c535e1ebe7bc69639807f5c67249a76bb2d0a9', 'func_003F6A74', 'wheel_effect'),
        ('04251a21a407cad82b79f752d0f82a894432aaf20af1623bb1d76d229b69800e', 'func_003F6D8C', 'effect'),
        ('c40d398f33da3e196ea17904b6fd948e9d8522dc207be3f3b0b29e54ccb429a6', 'func_004E551C', 'hit_event'),
        ('ce432447b36aeeed5316f59e85202a5e5937e5eb60f219e82a3d7bd3c82b649d', 'func_00322720', 'box_debris'),
        ('e33f218cf859ea0f2b3b7cef9c57232c8683083cc9073d186f74524812b745ca', 'func_00454918', 'hit_sound'),
        ('246bdac387a4762780c2a3e94a9079a1e9cd0320f7e15df2f958d6e529ddabb7', 'func_0074ED74', 'dark_patches'),
        ('5e120c6352db90f23f0abcb151d4cd47cb20269a25812246355d489b7275d115', 'func_008DFA20', 'draw_bitmap'),
    ))
# The turn of a ghost in the update of the world. CONSOLE_RATES has the same function, so this is for a build without the frame time.
GHOST_TURN = Contract(PRODUCTION.elf_sha256,
    '3e541103971e0f4f9d7bfe658222b59f77b35259f4abc3a84ef4b7b7005f093c',
    'func_0032BA58', 'game_original_continual_effects', 'motorstorm_ghost_turn')
# A picture with another shape than 16:9 (RSX_ASPECT, src/motorstorm/picture_shape.cpp).
PICTURE_SHAPE = tuple(Contract(PRODUCTION.elf_sha256, digest, symbol, 'game_original_' + name, 'motorstorm_' + name)
    for digest, symbol, name in (
        ('bf187f8e1b8974b22e3ccfe4f004af29e132da8772204c40a46134fb7faf35a4', 'func_00676E84', 'sys_aspect_ratio'),
        ('3de2268cf6f2147f413f31db6f5e0f842d07e6f78b369dd367c20f01fab04aaf', 'func_00754C84', 'prim2d_point'),
        ('9f8ff943b517f38a98e338ba5b1a835a455fab852a2bed4810ff9cb7365cb74d', 'func_0075C6BC', 'prim2d_rect'),
        ('d13cb8eadbc2afa05cd6c641c39158a7d249517d7da21819436916019155e14a', 'func_0075C220', 'prim2d_scissor'),
        ('ac75110565afa0c03576549e6842b223d3f4ef44a209fc00fea1988f35815e1d', 'func_0075D078', 'prim2d_corners'),
        ('3a630464ddd111a5c6274a61cde503dc88620daa8727d02ce539e41034d4dd3f', 'func_00858BD0', 'scene_object'),
        ('8a61cf0f320ae5e84192b1f0b06e74c284c37fbf1484cddda7442545834d89e5', 'func_008521FC', 'scene_text'),
        ('e2c35e71470aabf52688727f3d3efbae3f5d309f91a1c5a5721beffde4c30828', 'func_004C7520', 'hud_parts'),
        ('fb22c6c83dfe94561790cfdc14c595dde7449f565b5bd2dad680e7b27a9015bd', 'func_00853310', 'hud_text'),
        ('18a0f54793916a81b638d21bdd2b5e91560f48257f3952e35d8fcd3d037018fc', 'func_00852F64', 'hud_lines'),
        ('4b033a54815ceca77adf1078b321b5e436c215c3aa142e347fa73f4422953a69', 'func_00303794', 'trial_lists'),
        ('9760ef1330dae721f96087a319a668cca93679095810ec88d2049b21d0596dcf', 'func_002C3958', 'mode_bar'),
    ))
# Character::UpdateSteerWeights 0x232BDC in unit 001 (MS_RIDER_LEAN_TIME, src/motorstorm/rider_lean.cpp).
STEER_WEIGHTS = Contract(PRODUCTION.elf_sha256,
    'e90de689110bcb7e178e5be6e0ec64f48c93d7b9e67af414699c75b3a457b975',
    'func_00232BDC', 'game_original_steer_weights', 'motorstorm_steer_weights')
HAVOK_THREADS = Contract(PRODUCTION.elf_sha256,
    '9a263a15562ae116cbd6d9c252383733477e82c9811a7f8b7f27bc74622e443e',
    'func_00A01220', 'game_original_init_multithreading', 'motorstorm_havok_threads')
# The end of a frame in libgcm. It links the command buffer of the frame into
# the ring and stores `put`. The hook wakes the FIFO walker after the store
# (GCM_PUT_KICK, src/motorstorm/frame_submit.cpp).
FRAME_SUBMIT = Contract(PRODUCTION.elf_sha256,
    '0337703cc192897bf309c05bcbb088d878eab117530e23a32df5e4c0411b4b7b',
    'func_00C8F9F0', 'game_original_frame_submit', 'motorstorm_frame_submit')
# The FIFO fault log on the integration branch observes the same submit.
FIFO_PUBLISH = replace(FRAME_SUBMIT, original='game_original_fifo_publish',
                       native='motorstorm_observe_fifo_publish')
OBSERVED_SUBMIT = replace(FRAME_SUBMIT, original=FIFO_PUBLISH.original)


def share_frame_submit(selected):
    if FRAME_SUBMIT in selected and FIFO_PUBLISH in selected:
        selected.remove(FIFO_PUBLISH)
        selected[selected.index(FRAME_SUBMIT)] = OBSERVED_SUBMIT


# hkCamLocator::GetLocationAndOrientation 0x202404 in unit 000 (MS_CAMERA_PATH_TIME, src/motorstorm/camera_path.cpp).
CAMERA_LOCATION = Contract(PRODUCTION.elf_sha256,
    '160e86cc7bf1b887a96e28831d6c6d71541c146d079e4a8bc1a1729b0b6b062a',
    'func_00202404', 'game_original_camera_location', 'motorstorm_camera_location')
# AllocateRegion 0xC909E8 in unit 006 hands out all graphics memory (MS_MEMORY_GIVEN, src/motorstorm/graphics_memory.cpp).
GRAPHICS_MEMORY = Contract(PRODUCTION.elf_sha256,
    'e2e9c33d1bd013373ca987ac1a41025cc185130d37ad13612e480d3e73703be0',
    'func_00C909E8', 'game_original_allocate_region', 'motorstorm_allocate_region')
# Observers of the vehicle step rate (docs/research/VEHICLE_STEP_RATE.md).
# Each wrapper counts one call and then runs the lifted function.
# The lifted bodies of the tree build/generated/ppu5-mainlift-20261204.
VEHICLE_STEP_HAVOK_UPDATE = Contract(PRODUCTION.elf_sha256,
    '0568fc562eb761b591ad6dbd6a75bd6a495f8a8c3d0d7d4b71de4ebabd1ef2a5',
    'func_004F0BF0', 'game_original_havok_update', 'motorstorm_observe_havok_update')
VEHICLE_STEP_SYSTEM_UPDATE = Contract(PRODUCTION.elf_sha256,
    '79b244172eeadd6fe61d29808bad6edc6ddd222adbc9d0173786da7116109729',
    'func_004F05D0', 'game_original_havok_system_update', 'motorstorm_observe_havok_system_update')
VEHICLE_STEP_PRE_UPDATE = Contract(PRODUCTION.elf_sha256,
    'ee3a2ac1b060dba94db9dd531ea8646be9c27edea44769b74ddb95a5151bb95c',
    'func_008A34BC', 'game_original_action_pre_update', 'motorstorm_observe_action_pre_update')
VEHICLE_STEP_POST_POST_UPDATE = Contract(PRODUCTION.elf_sha256,
    '0d8b741b55d1fab4e6d6fd0c4e001aa8009a5ef7de6df05d104000a912c26b33',
    'func_008A3CEC', 'game_original_action_post_post_update', 'motorstorm_observe_action_post_post_update')
VEHICLE_STEP_CAR_ACTION = Contract(PRODUCTION.elf_sha256,
    '41f2f6cf9c93332e11fffb1f82b90524582ed27b32e93eb22175a0b23eb1f152',
    'func_00655258', 'game_original_apply_car_action', 'motorstorm_observe_apply_car_action')
VEHICLE_STEP_BIKE_ACTION = Contract(PRODUCTION.elf_sha256,
    'b26734d5f7a0f30c3896d03219d93df17a1554d72103d3c1414bc7be7594d5c4',
    'func_00655B2C', 'game_original_apply_bike_action', 'motorstorm_observe_apply_bike_action')
VEHICLE_STEP_OBSERVERS = (VEHICLE_STEP_HAVOK_UPDATE, VEHICLE_STEP_SYSTEM_UPDATE,
    VEHICLE_STEP_PRE_UPDATE, VEHICLE_STEP_POST_POST_UPDATE, VEHICLE_STEP_CAR_ACTION,
    VEHICLE_STEP_BIKE_ACTION)
# FuzzyDriver_GetAction 0x72A20, DRIVER::GetAvoidanceForces 0x8265C and DRIVER::Update 0x85EEC in unit 000
# (MS_AI_STEER_TIME, src/motorstorm/ai_steering.cpp).
AI_ACTION = Contract(PRODUCTION.elf_sha256,
    '2d9aba5a5ad18e86a5959d5dcd813ce93f36d596ddd8b922f59d181a5f8dbff6',
    'func_00072A20', 'game_original_ai_action', 'motorstorm_ai_action')
AI_AVOIDANCE = Contract(PRODUCTION.elf_sha256,
    '51b825763c183a2950988988694c0773c1564f9701e38371c8141fd61a500169',
    'func_0008265C', 'game_original_ai_avoidance', 'motorstorm_ai_avoidance')
AI_DRIVER_UPDATE = Contract(PRODUCTION.elf_sha256,
    'dc4ff45c55dd95d91a1d4da3141a9119fec17237b4afb6f13bf3cefa4f2f9957',
    'func_00085EEC', 'game_original_ai_driver_update', 'motorstorm_ai_driver_update')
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
        ('func_007BBB24', '96fe7d856b9f820dc9ce7ea9e4dffd637db6392fc3d99fa7c64bf7c9edecb970'),
        ('func_007BB774', '5ba53e3f9e4bb8206ceb68b8aa6f4e6df7e56592fdbaac4ecc6eeadfda783d35'),
        ('func_007BADD4', 'eafd6ab60db8725f010c3bed820e2279fc56af3892d1bf73e42f1d605472f1cc'),
        ('func_00C8DE50', '7ff25e26364776e850dfab1ca68a3592ec58b6ca8794ce65a1aded4d2fb5d64c'),
        ('func_00C8E008', '46c00da085dfc71ae654ab429a6c71989a70b100c36e418f29a4fe3a535cad1e'),
        ('func_00C7E1FC', '45c069f5cc5a91112d0beb49a76fe99d8bd71f945c549eb4c3922186417e5cc4'),
        ('func_007B86AC', '66984d6b98cb24fa4a0d4a3a9dbf8c8fb55a606e614989625e7877bd4bdcf408'),
        ('func_007B869C', 'cb4247a3a8d55cbb9099d94261b467f2b396c99bc211102046e41b2522509b21'),
    ))
# CameraShake::Update 0x1DDF7C in unit 000 (MS_CAMERA_SHAKE_TIME, src/motorstorm/camera_shake.cpp).
CAMERA_SHAKE = Contract(PRODUCTION.elf_sha256,
    '87d9c191bd012901b3af99fa76a9b7518c84732502d8f6d32f14dcc0b223716a',
    'func_001DDF7C', 'game_original_camera_shake', 'motorstorm_camera_shake')
# DT4 and DT5 of issue #341: the main game timer, the countdown and the 1/60 s UI
# step use measured time.
FRAME_COUNTDOWN = Contract(PRODUCTION.elf_sha256,
    '1bf91774f3eb3a61dfa6f4e89060a61c791d2f0e980069b2e055486be6a8aa31',
    'func_00390BD4', 'game_original_game_flow_update', 'motorstorm_countdown_time')
FRAME_TIME = Contract(PRODUCTION.elf_sha256,
    'f8053fc18bfb9a8a0a86290504c1db792dad89a624878263bde18fd606544470',
    'func_00011238', 'game_original_application_processing', 'motorstorm_frame_time')
# VideoPlayer::Render shows a new picture at every second call: the wrapper holds the videos at 29.97 a second.
VIDEO_PACE = Contract(PRODUCTION.elf_sha256,
    '49d30b4ae342460005d0deba03809b3d1001205b38712776adc4dd2ad48f1416',
    'func_002644D0', 'game_original_video_render', 'motorstorm_video_pace')
# CameraSystem::UpdateCameraVehicle 0x216F1C and UpdateFixedCamera 0x20E808 in unit 000
# (MS_CAMERA_FOLLOW_TIME, src/motorstorm/camera_follow.cpp).
# TimeMode::updateValues 0x672CC8 in unit 003 (src/motorstorm/chosen_step.cpp).
TIME_MODE_VALUES = Contract(PRODUCTION.elf_sha256,
    'd1bb45036d059d2426220bd95944590579ac962b52a277c95ecaf25fde45a007',
    'func_00672CC8', 'game_original_time_mode_values', 'motorstorm_time_mode_values')
# Code that assumes the 1/30 s frame of the console (src/motorstorm/short_steps.cpp):
# Character::UpdateSteerWeights 0x232BDC, Character::ApplyRagdoll 0x237FC4 and
# RagDollController::ShouldRagdollDie 0x240584 in unit 001, CameraShake::Update
# 0x1DDF7C, Steering::setBikeSteering 0x653AA8 and
# Weightshift::CalculateNewCMPos 0x656C00 in unit 003.
RIDER_APPLY_RAGDOLL = Contract(PRODUCTION.elf_sha256,
    '55db6d92668532fa6bc31f9d12e4bb24836425cc932a2725a524f9b797476b63',
    'func_00237FC4', 'game_original_rider_apply_ragdoll', 'motorstorm_rider_apply_ragdoll')
RIDER_FALL = Contract(PRODUCTION.elf_sha256,
    'e4ee58d54f3f5521cf2e1638ed1023c9641524b430aafa6402720140b0c29be5',
    'func_00240584', 'game_original_rider_fall', 'motorstorm_rider_fall')
BIKE_STEERING = Contract(PRODUCTION.elf_sha256,
    '0fa07a21088a11a6531c28bd62a4e46ba3576003bc172efc2a874e4d26b8d74a',
    'func_00653AA8', 'game_original_bike_steering', 'motorstorm_bike_steering')
WEIGHT_SHIFT = Contract(PRODUCTION.elf_sha256,
    '21150cc8e9f53fbde4ec7b868120e65c155b665328560ac00c7fc0a432e504b8',
    'func_00656C00', 'game_original_weight_shift', 'motorstorm_weight_shift')
# AIRACEMANAGER::PreUpdate 0x157C8C and Update 0x15CDDC in unit 000: the AI drivers.
AI_RACE_PRE_UPDATE = Contract(PRODUCTION.elf_sha256,
    '44cb7fee692f962a5001e834adf413525ec566a6d50701b3c9519344a2b1f7d9',
    'func_00157C8C', 'game_original_ai_race_pre_update', 'motorstorm_ai_race_pre_update')
AI_RACE_UPDATE = Contract(PRODUCTION.elf_sha256,
    '60e1e82514713696256e45769f0e74009a01ed3ac9bf9de37a25ba010f88e501',
    'func_0015CDDC', 'game_original_ai_race_update', 'motorstorm_ai_race_update')
# evo::kernel::Time::GetSeconds 0x67173C in unit 003.
TIME_SECONDS = Contract(PRODUCTION.elf_sha256,
    '96fec0bd7545fdb138f2dc5b10e49a36fba2bfb3a145ea98e1a223e041013564',
    'func_0067173C', 'game_original_time_seconds', 'motorstorm_time_seconds')
# CameraSystem::UpdateCameraVehicle 0x216F1C and UpdateFixedCamera 0x20E808 in unit 000.
VEHICLE_CAMERA = Contract(PRODUCTION.elf_sha256,
    '43165da9c04798857b26a3e8b52dc6249413f9437651a2a64730662cbd8afa2a',
    'func_00216F1C', 'game_original_vehicle_camera', 'motorstorm_vehicle_camera')
FIXED_CAMERA = Contract(PRODUCTION.elf_sha256,
    '898a4991ee372fae29e9ceb3524072b623cc5a470d55128079c1574dcda74ce2',
    'func_0020E808', 'game_original_fixed_camera', 'motorstorm_fixed_camera')
# The ticket page of the festival and the save for MS_REPLAY_TICKET (src/motorstorm/replay_ticket.cpp).
REPLAY_TICKET = tuple(Contract(PRODUCTION.elf_sha256, digest, symbol, 'game_original_' + name, 'motorstorm_' + name)
    for digest, symbol, name in (
        # Organiser::GetFirstUncompleteTicketIndex, FestivalMenuState::TicketChoice and HandleEvent
        ('786658fee4cfc24013bce75f03b4a1b2618c11d60b47ddae045ff59110c19229', 'func_00357DEC', 'first_ticket'),
        ('a520d16d79109df0505cbdbb4d93297504021e9c53f6123beb01c75427ff3e1f', 'func_00523AD0', 'ticket_choice'),
        ('ddee426b48bdb6cbb15235d6a4751fede94304e29ce1aad2bf4f0e8e6a8dff67', 'func_00524C98', 'ticket_event'),
        # FestivalMenuState::UpdateTicketInfo and UpdatePointsStatus
        ('297230c869e201a76778ba9951d2fb08c222fd5409a1ec67e92a7411662a58f7', 'func_0051FB7C', 'ticket_races'),
        ('d243439488bd7b98da5f33a5ab5cb3bb2df424ece96c864695174b5c523a9b1d', 'func_00522A60', 'ticket_points'),
        # Organiser::ApplyRaceResult and PlayerProfile::Save
        ('92e615e752e07b47ae744b0115fff8c32663790a4ce376e8d0cdf782fab81f29', 'func_0035E1B4', 'race_result'),
        ('1e7784114c7ac80146ece83a3ef85f2dda93de4a907b17bf9a01ad6a81631237', 'func_00379450', 'profile_save'),
    ))
# The shader loader hands fragment programs to the renderer before their first draw.
PROGRAM_READ = Contract(PRODUCTION.elf_sha256,
    'a6f0ec36f6f9c9e6b9c12558e8d373d719fffee97651b1d74a25b1ec12302d56',
    'func_007A8B58', 'game_original_program_read', 'motorstorm_program_read')
# GameVehicleAction::applyActionPhase3 0x65495C and applyActionPhase7 0x656ACC in unit 003.
VEHICLE_PHASE3 = Contract(PRODUCTION.elf_sha256,
    '40933b4ad6ad7fc0b49fdccdfb03a9f6b346e184c748f3875c58b3b25412d169',
    'func_0065495C', 'game_original_vehicle_phase3', 'motorstorm_vehicle_phase3')
VEHICLE_PHASE7 = Contract(PRODUCTION.elf_sha256,
    '1078745bb42af2ab889ab8f23c373978f0b4fa81d30ff13044549c6717f94ab3',
    'func_00656ACC', 'game_original_vehicle_phase7', 'motorstorm_vehicle_phase7')
SHORT_STEPS = (RIDER_APPLY_RAGDOLL, RIDER_FALL, BIKE_STEERING, WEIGHT_SHIFT,
               VEHICLE_PHASE3, VEHICLE_PHASE7, AI_RACE_PRE_UPDATE, AI_RACE_UPDATE, TIME_SECONDS,
               VEHICLE_CAMERA, FIXED_CAMERA)
# Each update of the race lets the game's AI take the player's vehicle (MS_AI_DRIVE).
AI_DRIVE = Contract(PRODUCTION.elf_sha256,
    '961567fcd23b7b04c45b97179bbcd28970cca2471a84a7465560e042fb63ff8c',
    'func_0014ECB4', 'game_original_ai_race_god_update', 'motorstorm_ai_race_god_update')
# Held directions and rows without an end in the menus (MS_MENU_TRAVEL, src/motorstorm/menu_travel.cpp).
MENU_TRAVEL = tuple(Contract(PRODUCTION.elf_sha256, digest, symbol, 'game_original_' + name, 'motorstorm_' + name)
    for digest, symbol, name in (
        ('4916c485f43a306d08e08ec6345ce8c0ace6d8b519ae9a07c12935728727a305', 'func_0045BAA0', 'gui_event'),
        ('31d0326ed5750d9bc3cd7884ee749c71558ee41617620859e4a65930964cf2f2', 'func_00596B10', 'row_right'),
        ('3aae1f87e22ef0866f72cd22e2cf11db9d0854d502430a20149b7121aa7f5eb8', 'func_00596FBC', 'row_left'),
        ('2813fa7527e180bc4256657fd01c30c2c09fb417740848c28403c1ca929c9f1a', 'func_002ED28C', 'page_row_input'),
        ('822a94fd4631a49ff0b834e62f7f370166b89bb7b3fbb4db1dbf7ddb2a9fb0c7', 'func_0054ED90', 'setup_event'),
    ))
# The order of the simulation islands in the SPU job queue (docs/research/HAVOK_STEP.md).
HAVOK_ISLANDS = Contract(PRODUCTION.elf_sha256,
    '0b55122b94fccd6feabb04df461d8725aabae52d07d9a97d74a6d2c091b4c370',
    'func_00B13210', 'game_original_job_add', 'motorstorm_job_add')
# Direct lifted callers bypass registry-only observation.
DEPTH_OBSERVER = Contract(PRODUCTION.elf_sha256,
    '310998279275fac817eb1dd146513e5c2c56ec8f941398e32af8a5c6950feec1',
    'func_0029C684', 'game_original_deformation_depth', 'motorstorm_observe_deformation_depth',
    byte_observer='motorstorm_observe_depth_byte')
# The mud on the camera lens takes 30 steps per second, not one per frame (MS_SCREEN_MUD).
SCREEN_MUD = Contract(PRODUCTION.elf_sha256,
    '534d9b43c7fcff5fe80c965b1b1aa3cf89ec3d09fd3ea21c996f6b9030a4f736',
    'func_001E1B28', 'game_original_camera_splats_update', 'motorstorm_camera_splats_update')
# Parts of the game that count their calls as time (MS_CONSOLE_FRAMES, src/motorstorm/console_frames.cpp).
CONSOLE_FRAMES = tuple(Contract(PRODUCTION.elf_sha256, digest, symbol, 'game_original_' + name, 'motorstorm_' + name)
    for digest, symbol, name in (
        ('1a64039f242f199c4761b0780aa11b70417cac761600a6d3add42e46cfacc222', 'func_00320780', 'ambient_splat'),
        ('1208ab19350daa521c76b21e0421776a259ea96a7647fdd4004deb466f078b69', 'func_006E3474', 'vehicle_mud_render'),
        ('702230b5c0a7c9c84ccfda9f9ba7bb0a52fe71f750c43881eaf89883705c2048', 'func_003373CC', 'vehicle_update'),
        ('99401ac4b4096b1c5f85f0d2fc41d01e403280104e51b34d34d2137e9b91e8a6', 'func_00198A90', 'gag_damage_update'),
        ('193d67269a9f9d0b6a722f9bdd7a26a97756a37bf004cffb5bbbcb6abeb13984', 'func_00651E04', 'vehicle_logic_update'),
        ('6eaad4ff20fc686353cc0788d795aa34b2793c9f7245414419ffb971ae769ffc', 'func_00321438', 'ghosted_flash'),
        ('0b27ea31d3899d56b794047de1a0a3d25c435383945dbfd8ea923d05b130727a', 'func_004BFA60', 'temperature_gauge'),
        ('50dcbfcbcc9ff31747c14ca279f47ee25229d4557d7d03110ac19d983d4ef865', 'func_004BFCB8', 'bloom_flash'),
        ('659871abc8fa795b7ef8cceb14d44f64d581acd0d4523e80ce5aeb1a364b4496', 'func_001AF474', 'gag_rev_engine'),
        ('ab1804b542abe77349143742f513f90332800bff9117c29997c87d5b9d40a7a0', 'func_001AF7CC', 'gag_start_line_update'),
        ('8438c436c26bb28d81d028b8008379de3156db25fa4056032ca78cd1ec2009c7', 'func_001A83F0', 'gag_lock_wheels_update'),
        ('ad4febf9300d066265596654e8222bb586afab8170a0007515cdb8a8ecf74dcb', 'func_001A6B50', 'gag_indecision_time'),
        ('737403a989bf2a3209ebf6e6fc19a1503a97d6aab4c89f6ab93d9e5c5eb7ec25', 'func_001D13C8', 'gag_stay_inverted_update'),
        ('ef1ab7fca325b7bde14267c6a729cf7e2dc260d923a962fe8365cbd659a48b0d', 'func_004C5790', 'race_position'),
        ('1984debf04f9f6e99c7fd1f92ffd9c5faa61ac42049511ebf7e57dea8a1f85be', 'func_004C5F54', 'race_position_of'),
        ('219244059ccd10d64ecb24473668f82eaa5f4864f84180b96453757277662e08', 'func_004D32DC', 'osd_script_event'),
        ('b2ba9cc46fd381b4530d90488574cdd2fbbe692645e2e87f7410aeae94151764', 'func_00325358', 'bulb_state'),
        ('40c3c9cc014dcbceb8ce9ab642d65d386ae5383fbae46d656cd68a838116afdb', 'func_0014DAE8', 'boost_sound_fade'),
        ('3c0d5ca7f5a419584a6186fa47fc871a6d30b824c8c43bbe53764e2327f5c812', 'func_00317BCC', 'exhaust_flame'),
    ))
# Functions that use a number once per frame: they get it for the time of the frame
# (MS_CONSOLE_FRAMES, src/motorstorm/console_rates.cpp).
CONSOLE_RATES = tuple(Contract(PRODUCTION.elf_sha256, digest, symbol, 'game_original_' + name, 'motorstorm_' + name)
    for digest, symbol, name in (
        ('72f18ba7de403d3e79cdaf056bc3a64e14cb01c8d05831c148e2895439378098', 'func_004C1D50', 'osd_entity_update'),
        ('3fc62699a2ac7947195a04561f4da1b0d8011b3266922c51ae15f645d09f4428', 'func_004875F0', 'gui_anims_update'),
        ('37506da9f7cf81b6e5a133b77bb95d072b3a0ebf59dd9a7afdaddaf15e88b06f', 'func_001F1A30', 'pivot_camera'),
        ('487d521b03a6665da2c1bb1aa4e4a669b7546475993bc1179d586a52cdd53b62', 'func_0020447C', 'vehicle_viewer_camera'),
        ('7cf808de2b1f5a5aa1bdf5662defe740df0159f290fa7661263f5e4d8858348c', 'func_007400B0', 'tone_map_setup'),
        ('a95decaf4e75ecd8bc6ce044ead8b9b2c68accb3b50fd24ce8938b0dbefc763e', 'func_002328EC', 'driving_state'),
        ('3e541103971e0f4f9d7bfe658222b59f77b35259f4abc3a84ef4b7b7005f093c', 'func_0032BA58', 'continual_effects'),
        ('d5fb6adc7b25e426aece574fbfa10172d85e36ac221a18bce1c9e1ea7ccd2933', 'func_00271168', 'audio_update'),
        ('12204c13caf74ebe7641b259631a255e5bbcedb862219722a5f1e8bcac231442', 'func_008B4318', 'vehicle_sound'),
        ('f912fe1583b3e08d7ae08ccfc512e2a65746d4b01b42e41cb6ededb2435c24bf', 'func_003EE708', 'particle_generate'),
        ('b1e18c58055bbd553f86243e23aa5c28edc46493cdf3e7a65bff79284255d3b7', 'func_0070EB78', 'particle_source'),
    ))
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
# The occluder stage of the same job, 0x4C80 to 0x5957, with its three shuffle patterns.
VISIBILITY_OCCLUDERS = Contract(PRODUCTION.elf_sha256,
    'd0bd70f3a9c33c152cbc91a6dc772badb2319903171f6cb77440693b0fdf3d6f',
    'jobmod_056ac0eea1a6_e12270_spu_func_00004C80', 'game_original_visibility_occluders',
    'motorstorm_visibility_occluders', context='spu_context',
    directory='spu/jobmod_056ac0eea1a6_e12270', matcher='game_visibility_occluders_code_matches',
    windows=((0xf77c00, 0x4c80, 0xcd8), (0xf89330, 0x163b0, 0x30)))
# The test of each occluder behind each other one, 0xF084 to 0xF337. It stores nothing.
VISIBILITY_HIDDEN = Contract(PRODUCTION.elf_sha256,
    '15b4e4335693f3706e4afc3346edf9c7b6294209bc709dacac92b6b9eded331d',
    'jobmod_056ac0eea1a6_e12270_spu_func_0000F084', 'game_original_visibility_hidden',
    'motorstorm_visibility_hidden', context='spu_context',
    directory='spu/jobmod_056ac0eea1a6_e12270', matcher='game_visibility_hidden_code_matches',
    windows=((0xf81fe0, 0xf060, 0x540),))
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


def _observer_prefix(contract):
    reader = contract.original + '_read8'
    return (f'\nuint8_t {contract.byte_observer}(uint64_t, uint8_t (*)(uint64_t));\n'
            f'static uint8_t {reader}(uint64_t address) {{ return vm_read8(address); }}\n'
            '#pragma push_macro("vm_read8")\n#undef vm_read8\n'
            f'#define vm_read8(address) {contract.byte_observer}((address), {reader})\n').encode()


def _entry_wrapper(contract):
    wrapper = (f'\n// Handwritten game entry; preserve direct and registered callers.\n'
               f'void {contract.native}({contract.context}*);\n'
               f'void {contract.symbol}({contract.context}* ctx) {{ {contract.native}(ctx); }}\n').encode()
    if contract == OBSERVED_SUBMIT:
        # The submit hook calls the observer. Only the observer calls the game.
        wrapper += (f'void {FIFO_PUBLISH.native}(ppu_context*);\n'
                    f'void {FRAME_SUBMIT.original}(ppu_context* ctx) {{ {FIFO_PUBLISH.native}(ctx); }}\n').encode()
    return wrapper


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
    if contract.byte_observer:
        if contract.context != 'ppu_context' or not re.fullmatch(r'[A-Za-z_]\w*', contract.byte_observer):
            raise ValueError('Invalid PPU byte observer')
        # Preserve this TU's actual fast/slow memory policy before temporarily
        # observing calls inside the exact verified function body only.
        renamed_body = _observer_prefix(contract) + renamed_body + b'\n#pragma pop_macro("vm_read8")\n'
    renamed = source[:match.start()] + renamed_body + source[end:]
    wrapper = _entry_wrapper(contract)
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


def known_copy(source, copied, symbols, elf):
    """Rebuild only the selection in the old copy. Never trust its contents."""
    def specificity(recipe):
        # The combined submit starts with the plain submit wrapper.
        # A byte observer uses the same wrapper as its older form.
        # A plain SPU wrapper is also a prefix of the guarded wrapper.
        return bool(recipe.byte_observer), recipe == OBSERVED_SUBMIT, bool(recipe.matcher)

    def added(block):
        # Ignore copies of the emitted text already present in comments.
        count = copied.count(block)
        return count > 0 and count > source.count(block)

    for recipes in symbols.values():
        for entry in sorted(recipes, key=specificity, reverse=True):
            wrapper = _entry_wrapper(entry)
            if not added(wrapper) or (entry.byte_observer and not added(_observer_prefix(entry))):
                continue
            # Two names for the saved body can share the same wrapper.
            if len(recipes) > 1 and not _definitions(copied, entry.original, entry.context):
                continue
            try:
                candidate = transform(source, entry, read_windows(elf, entry))
            except ValueError:
                # A different recipe can still match this wrapper.
                continue
            if entry.matcher and len(recipes) > 1:
                # The SPU wrapper ends with the guard for the selected windows.
                if not added(candidate[candidate.rindex(wrapper):]):
                    continue
            source = candidate
            break
    return source == copied


def source_root(roots, relative):
    """The generated tree that owns one relative path.

    With two trees, the second holds the lifted SPU images: a path below spu is theirs.
    """
    holders = [root for root in roots if (root/relative).is_file()]
    if len(roots) == 2 and relative.parts[:1] == ('spu',):
        holders.sort(key=lambda root: root != roots[1])
    return holders[0]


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
        (*VEHICLE_STEP_OBSERVERS, PRODUCTION, JOB_WAIT, VISIBILITY, VISIBILITY_BATCH, VISIBILITY_OCCLUDERS, VISIBILITY_HIDDEN, PCM_CUBIC, PARTICLE_RANDOM, PARTICLE_RANDOM_INIT, PARTICLE_COLLISION, VEHICLE_UPDATE,
         VEHICLE_CAMERA, FIXED_CAMERA, CAMERA_LOCATION, TIME_MODE_VALUES, *SHORT_STEPS,
         PARTICLE_KERNEL, PVS_JOB, DEPTH_OBSERVER, QUEUE_RESET, QUEUE_RESET_MULTI, QUEUE_INIT, QUEUE_ADD_JOB, AI_DRIVE, SCREEN_MUD, VIDEO_PACE, FRAME_COUNTDOWN, FRAME_TIME, BIND_AUTO, MENU_VIDEO, MEMCPY, FW_MEMCPY, MENU_LANGUAGE, HAVOK_THREADS)
        + MENU_TRAVEL
        + (VEHICLE_BATCH_PROCESS, VEHICLE_BATCH_WAIT, FRAME_SUBMIT, FIFO_PUBLISH, OBSERVED_SUBMIT)
        + (PROGRAM_READ,)
        + (*WRECKREATION, GHOST_TURN)
        + PC_OPTIONS
        + CAMERA_MOTION
        + (RACE_RENDER, PAUSE_EVENT)
        + PICTURE_SHAPE
        + (GRAPHICS_MEMORY,)
        if elf_sha == PRODUCTION.elf_sha256 else selected)
    known = tuple(entry for entry in known if entry.elf_sha256 == elf_sha)
    # Older observer copies used the same verified body without byte tracing.
    # Admit only that exact legacy recipe when enabling/disabling this feature.
    known = tuple(dict.fromkeys((*known, *selected,
        *(replace(c, byte_observer='') for c in (*known, *selected) if c.byte_observer))))
    if elf_sha == PRODUCTION.elf_sha256 and known_contracts is None and STEER_WEIGHTS not in known:
        known = (*known, STEER_WEIGHTS)
    # The console frame pace is known for the production ELF with and without its option.
    # It is added here and not in the tuple, so that the tuple line does not change.
    if elf_sha == PRODUCTION.elf_sha256 and known_contracts is None and CONSOLE_FRAMES[0] not in known:
        known = (*known, *CONSOLE_FRAMES)
    # The same holds for the numbers per frame.
    if elf_sha == PRODUCTION.elf_sha256 and known_contracts is None and CONSOLE_RATES[0] not in known:
        known = (*known, *CONSOLE_RATES)
    directories = {Path(entry.directory) for entry in known}
    # The camera shake is known for the production ELF with and without its option. Its
    # directory is the one of the frame time contracts, so the check above covers it.
    if elf_sha == PRODUCTION.elf_sha256 and known_contracts is None and CAMERA_SHAKE not in known:
        known = (*known, CAMERA_SHAKE)
    if any(path.is_absolute() or '..' in path.parts for path in directories):
        raise ValueError('Binding directories must stay inside generated inputs')
    # The island order is known for the production ELF with and without its option. Its
    # directory is the one of the AI drive contract, so the check above covers it.
    if elf_sha == PRODUCTION.elf_sha256 and known_contracts is None and HAVOK_ISLANDS not in known:
        known = (*known, HAVOK_ISLANDS)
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
    # The steering of the AI is known for the production ELF with and without its option.
    if elf_sha == PRODUCTION.elf_sha256 and known_contracts is None:
        known = tuple(dict.fromkeys((*known, AI_ACTION, AI_AVOIDANCE, AI_DRIVER_UPDATE)))
    if not files or not (generated/'ppu/ppu_recomp.h').is_file():
        raise ValueError('Expected the selected generated tree with ppu/ppu_recomp.h')
    companion_targets = {(Path(entry.directory), entry.context, symbol)
                         for entry in known for symbol, _ in entry.companions}
    for _, _, symbol in companion_targets:
        if not re.fullmatch(r'[A-Za-z_]\w*', symbol):
            raise ValueError('Invalid companion symbol')
    # The ticket page is known for the production ELF with and without the menu boot.
    if elf_sha == PRODUCTION.elf_sha256 and known_contracts is None:
        known = tuple(dict.fromkeys((*known, *REPLAY_TICKET)))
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
    recipe_count = Counter(entry.symbol for entry in known)
    originals, grouped = {}, {}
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
        # The first valid recipe sets the wrapper order in older copies.
        # Check an unused alias now only if it can set that order.
        if (recipe_count[entry.symbol] > 1 and entry.symbol not in grouped.get(relative, ())
                and entry not in selected):
            try:
                transform(source, entry, read_windows(elf, entry))
            except ValueError:
                continue
        originals[relative] = source
        grouped.setdefault(relative, {}).setdefault(entry.symbol, []).append(entry)
    changes, bindings = {}, []
    for relative, symbols in grouped.items():
        # Apply the requested functions in catalog order. Do not generate every
        # possible switch combination to recognize one previous selection.
        wanted = [entry for recipes in symbols.values() for entry in recipes if entry in selected]
        if not wanted:
            continue
        original = source_root(roots, relative)/relative
        changed = originals[relative]
        for entry in wanted:
            changed = transform(changed, entry, read_windows(elf, entry))
        sha = hashlib.sha256(changed).hexdigest()
        changes[relative] = (sha, changed)
        for entry in wanted:
            binding = dict(symbol=entry.symbol,
                original_tu=original.as_posix(),
                copied_tu=(output/relative).as_posix(),
                reference_body_sha256=entry.body_sha256,
                copied_tu_sha256=sha, context=entry.context)
            if entry.byte_observer:
                binding['byte_observer'] = entry.byte_observer
            if entry.companions:
                binding['companions'] = [
                    {'symbol': symbol, 'body_sha256': body_sha}
                    for symbol, body_sha in entry.companions]
            bindings.append(binding)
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
    updates = {}
    for entry, sha in files.items():
        destination = output/entry
        expected = changes[entry][0] if entry in changes else sha
        actual = digest(destination)
        if actual == expected:
            continue
        if actual != sha and not (entry in grouped and known_copy(
                originals[entry], destination.read_bytes(), grouped[entry], elf)):
            raise ValueError(f'Prepared input copy changed or stale: {entry}. '
                             'The generated tree changed, or an edit touched the copy. '
                             f'Move {output} away and configure again.')
        updates[destination] = changes[entry][1] if entry in changes else originals[entry]
    # Check all copies before replacing any of them.
    for destination, content in updates.items():
        destination.write_bytes(content)
    if any(digest(source_root(roots, entry)/entry) != sha for entry, sha in files.items()):
        raise ValueError('Original inputs changed during preparation')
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
    parser.add_argument('--spu-generated', type=Path,
                        help='Second generated tree that holds the lifted SPU images')
    args = parser.parse_args()
    selected = ([] if args.without_world_transforms else [PRODUCTION]) + ([JOB_WAIT] if args.job_wait else []) + ([VISIBILITY] if args.visibility else []) + ([PCM_CUBIC] if args.pcm_cubic else []) + ([VISIBILITY_BATCH, VISIBILITY_OCCLUDERS, VISIBILITY_HIDDEN] if args.visibility_batch else [])
    if args.menu_boot:
        selected.extend((MENU_VIDEO, MENU_LANGUAGE, *WRECKREATION, *PC_OPTIONS, *CAMERA_MOTION, SHADOW_SWITCH, SHADOW_DISTANCE, RACE_RENDER, *PICTURE_SHAPE))
        if not args.frame_time:
            selected.extend((GHOST_TURN, PAUSE_EVENT))
    if args.frame_time:
        selected.extend((FRAME_COUNTDOWN, FRAME_TIME, AI_DRIVE, FRAME_SUBMIT, TIME_MODE_VALUES, *SHORT_STEPS))
        selected.extend((SCREEN_MUD,))
        selected.append(VIDEO_PACE)
    if args.havok_threads:
        selected.append(HAVOK_THREADS)
    if args.frame_time:
        selected.extend((*CONSOLE_FRAMES, *CONSOLE_RATES))
    if args.frame_time:
        selected.append(PROGRAM_READ)
    if args.vehicle_step_log:
        selected.extend(VEHICLE_STEP_OBSERVERS)
    if args.frame_time:
        selected.append(CAMERA_SHAKE)
    if args.menu_boot:
        selected.extend((*MENU_TRAVEL,))
    if args.native_memory_copy:
        selected.extend((MEMCPY, FW_MEMCPY))
    if args.frame_time:
        selected.append(GRAPHICS_MEMORY)
    if args.frame_time:
        selected.append(STEER_WEIGHTS)
    if args.native_bind_auto:
        selected.append(BIND_AUTO)
    if args.frame_time:
        selected.extend((CAMERA_LOCATION, HAVOK_ISLANDS))
    if args.menu_boot:
        selected.extend(REPLAY_TICKET)
    if args.depth_observer:
        selected.append(DEPTH_OBSERVER)
    if args.frame_time:
        selected.extend((AI_ACTION, AI_AVOIDANCE, AI_DRIVER_UPDATE))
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
        selected.append(PVS_JOB)
    share_frame_submit(selected)
    result = prepare(args.generated, args.output, args.elf, args.manifest, contracts=selected,
                     spu_generated=args.spu_generated)
    print('Verified native game bindings:', ', '.join(b['symbol'] for b in result['bindings']))


if __name__ == '__main__':
    main()
