// MOTION BLUR and SCREEN SHAKE: what the switches of camera_motion.h do in the game.
//
// A view keeps the matrix of its camera for this frame and for the last one. From the two the shaders of the world get how
// far each pixel moved, and the last pass smears the picture along these distances. When a camera jumps, the game tells
// CameraMatrixSet so, and both matrices become the new one. With MOTION BLUR OFF every camera jumps in every frame. The
// objects that move on their own write their distance in a pass of their own; they stay out. The last pass itself has to
// run: the same filter also makes the small copy of the picture that the screens beside the track show.
//
// The shake of the hits, the crashes and the boost reaches the camera in one function, ShakeCam: it tilts the matrix of the
// camera. With SCREEN SHAKE OFF it does not run. The state of the shake goes on (camera_shake.cpp), because the effects of
// a crash read it too.
#include "camera_motion.h"
#include "ppu_recomp.h"

void game_original_blur_view(ppu_context*);       // View::CameraMatrixSet(const float4x4&, bool jumps)
void game_original_blur_object(ppu_context*);     // MotionBlurVelocityRCX::Execute(const Renderable&)
void game_original_camera_shaken(ppu_context*);   // CameraShake::ShakeCam(float4x4&, const CameraShakeParameters&) const

void motorstorm_blur_view(ppu_context* context) {
    if (!camera_motion::blur.on()) context->gpr[5] = 1;
    game_original_blur_view(context);
}

void motorstorm_blur_object(ppu_context* context) {
    if (camera_motion::blur.on()) game_original_blur_object(context);
}

void motorstorm_camera_shaken(ppu_context* context) {
    if (camera_motion::shake.on()) game_original_camera_shaken(context);
}
