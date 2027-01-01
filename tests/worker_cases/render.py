"""Disposable lighting/output scenarios using only original local fixtures.

One explicitly authorized 32x24, one-sample animation frame runs in the worker's
own Blender child. Parent isolates worker/client temporary directories in-repo.
Tracking uses projected original 3D landmarks, not an invented reconstruction.
VDB input uses Blender's bundled OpenVDB writer when available; failures stay visible.
"""


def run(call, root):
    """Exercise blender_lighting and blender_render in prerequisite order."""
    import math
    import random
    import time

    sample = str(root / "sample.png")
    still = str(root / "render_still.png")
    silhouette = str(root / "render_silhouette.png")
    # Calibrated pinhole camera (50 mm, 36 mm horizontal sensor, square pixels).
    # Non-coplanar landmarks and translational parallax give the real solver a
    # determinate problem; images and marker positions share this projection.
    rng = random.Random(31)
    landmarks = [(rng.uniform(-1.3, 1.3), rng.uniform(-0.9, 0.9),
                  rng.uniform(-1.0, 1.0)) for _ in range(24)]
    markers = []
    for frame in range(1, 13):
        t = (frame - 1) / 11
        cx, cy, cz = -0.8 + 1.6 * t, 0.15 * math.sin(t * math.pi), 8 + 0.2 * t
        for i, (x, y, z) in enumerate(landmarks):
            markers.append({"track": "RenderTrack%02d" % i, "frame": frame,
                            "co": [0.5 + (50 / 36) * (x - cx) / (cz - z),
                                   0.5 + (50 / 36) * (128 / 96) * (y - cy) / (cz - z)]})
    call("bl_status")
    call("run_python", app="blender", code=f'''
from pathlib import Path
root = Path({str(root)!r})
for name in ('render_batch', 'garment', 'clip_frames', 'vdb_input', 'vdb_collected'):
    (root / name).mkdir(exist_ok=True)
markers = {markers!r}
image = bpy.data.images.new('RenderTrackingFixture', width=128, height=96)
for frame in range(1, 13):
    pixels = [0.02, 0.02, 0.02, 1.0] * (128 * 96)
    for row in markers:
        if row['frame'] != frame:
            continue
        x, y = (int(row['co'][0] * 128), int(row['co'][1] * 96))
        for dy in range(-1, 2):
            for dx in range(-1, 2):
                at = ((y + dy) * 128 + x + dx) * 4
                pixels[at:at+4] = [1.0, 1.0, 1.0, 1.0]
    image.pixels.foreach_set(pixels)
    image.file_format = 'PNG'
    image.filepath_raw = str(root / 'clip_frames' / ('frame_%04d.png' % frame))
    image.save()
bpy.data.images.remove(image)
scene = bpy.context.scene
scene.frame_start = 1
scene.frame_end = 12
scene.frame_set(1)
speaker = bpy.data.objects.new('RenderSilentSpeaker', bpy.data.speakers.new('RenderSilentSpeaker'))
scene.collection.objects.link(speaker)
speaker.data.muted = True
result = {{'speaker': speaker.name, 'sound': None}}
''')

    # Pin output size, CPU device and colour before any tiny render/probe.
    call("bl_set_render_settings", engine="CYCLES", device="CPU", samples=1,
         resolution_x=64, resolution_y=48, percentage=100,
         file_path=str(root / "render_frame_"), file_format="PNG",
         color_mode="RGBA", film_transparent=False, use_denoising=False)
    call("bl_set_color_management", view_transform="Standard", exposure=0.0, gamma=1.0)
    call("bl_render_info", rna=False)
    call("bl_create_world", name="RenderWorld", use_as_scene_world=True,
         color=[0.12, 0.15, 0.2], strength=0.3)
    call("bl_set_world", name="RenderWorld", hdri=sample, strength=0.3,
         rotation=0.2, mist_use=True, mist_start=2.0, mist_depth=15.0)
    call("bl_world_hdri_adjust", world="RenderWorld", exposure=-0.5,
         saturation=0.7, gamma=1.0, tint=[1.0, 0.95, 0.9])
    call("bl_world_info", name="RenderWorld")
    call("bl_world_ambient_probe", world="RenderWorld", normal=[0.0, 0.0, 1.0],
         resolution=32, sun=False)
    call("bl_world_hdri_adjust", world="RenderWorld", clear=True)
    call("bl_world_gradient", world="RenderWorld", zenith=[0.1, 0.2, 0.4],
         horizon=[0.4, 0.4, 0.4], ground=[0.05, 0.04, 0.03], strength=0.3)
    call("bl_world_fog_volume", world="RenderWorld", density=0.001,
         color=[0.7, 0.8, 1.0], anisotropy=0.1)
    call("bl_world_info", name="RenderWorld")
    call("bl_world_fog_volume", world="RenderWorld", clear=True)
    call("bl_create_light", name="RenderSun", type="SUN", energy=0.5)
    call("bl_world_sky_texture", world="RenderWorld", type="SINGLE_SCATTERING",
         sun_elevation=35.0, sun_rotation=120.0, strength=0.1)
    call("bl_set_sun_position", object="RenderSun", latitude=37.5, longitude=127.0,
         date="2026-06-21", time="12:00", utc_offset=9.0, strength=0.5)
    call("bl_set_world", name="RenderWorld", color=[0.12, 0.15, 0.2], strength=0.3)
    call("bl_list_worlds", limit=10)

    # Original, small light fixtures; read linking before clearing it.
    call("bl_create_light", name="RenderKey", type="AREA", location=[3.0, -4.0, 5.0],
         look_at=[0.0, 0.0, 0.0], energy=200.0, size=3.0, color=[1.0, 1.0, 1.0])
    call("bl_set_light", object="RenderKey", energy=150.0, size=2.0,
         color=[1.0, 0.95, 0.9], look_at=[0.0, 0.0, 0.0])
    call("bl_set_light_shadow", object="RenderKey", enabled=True)
    call("bl_set_light_influence", object="RenderKey", volume_factor=0.5,
         use_custom_distance=True, cutoff_distance=20.0)
    call("bl_create_collection", name="RenderReceivers", objects=["Cube"])
    call("bl_create_collection", name="RenderBlockers", objects=["Cube"])
    call("bl_set_light_linking", object="RenderKey",
         receiver_collection="RenderReceivers", blocker_collection="RenderBlockers",
         receiver_members={"Cube": "INCLUDE"},
         blocker_members={"Cube": "INCLUDE"})
    call("bl_light_linking_report", lights=["RenderKey"], objects=["Cube"], list_limit=10)
    call("bl_set_light_linking", object="RenderKey", clear_receivers=True, clear_blockers=True)
    call("bl_create_light", name="RenderSpot", type="SPOT", location=[-3.0, -4.0, 4.0],
         look_at=[0.0, 0.0, 0.0], energy=50.0, radius=0.1, spot_angle=0.9, spot_blend=0.2)
    # An original uniform photometric test profile, not manufacturer data.
    call("bl_set_light_ies", object="RenderSpot", strength=1.0, text=(
        "IESNA:LM-63-1995\n[TEST] Original uniform fixture\nTILT=NONE\n"
        "1 1000 1 3 1 1 2 0 0 0\n1 1 10\n0 90 180\n0\n100 100 100\n"))
    call("bl_list_lights", name_contains="Render", limit=10)
    call("bl_set_light_ies", object="RenderSpot", clear=True)
    call("bl_light_gobo", light="RenderSpot", filepath=sample, coverage=45.0, rotation=0.1)
    call("bl_light_gobo", light="RenderSpot", clear=True)
    call("bl_light_power_budget", lights=["RenderKey", "RenderSpot"],
         at=[0.0, 0.0, 1.01], normal=[0.0, 0.0, 1.0], occlusion=True, emissive=True)
    call("bl_light_exposure_meter", point=[0.0, 0.0, 1.01], normal=[0.0, 0.0, 1.0],
         lights=["RenderKey"], world_samples=0, area_samples=4, occlusion=True)
    call("bl_light_emissive_mesh", light="RenderSpot", name="RenderEmitter",
         keep_light=True, one_sided=True)
    call("bl_list_lights", limit=10)

    # EEVEE-only probe: eight samples, one cube, no simulation.
    call("bl_set_render_settings", engine="EEVEE", samples=1)
    call("bl_create_light_probe", name="RenderProbe", type="VOLUME",
         location=[0.0, 0.0, 0.0], influence_distance=3.0)
    call("bl_set_light_probe", object="RenderProbe", grid_resolution=[2, 2, 2],
         settings={"surfel_density": 1})
    call("bl_bake_light_probe", object="RenderProbe")
    call("bl_set_render_settings", engine="CYCLES", samples=1, device="CPU")

    call("bl_create_camera", name="RenderCamera", location=[5.0, -7.0, 4.0],
         look_at=[0.0, 0.0, 0.0], lens=45.0, make_active=True)
    call("bl_set_camera", object="RenderCamera", lens=50.0,
         clip_start=0.1, clip_end=100.0, focus_object="Cube")
    call("bl_set_camera_display", object="RenderCamera", passepartout=True,
         passepartout_alpha=0.6, guides={"thirds": True}, show_limits=True)
    call("bl_set_camera", object="RenderCamera", type="PANO")
    call("bl_set_camera_panorama", object="RenderCamera", panorama_type="EQUIRECTANGULAR")
    call("bl_set_camera", object="RenderCamera", type="PERSP", make_active=True)
    call("bl_aim_object", object="RenderCamera", target="Cube")
    call("bl_camera_frame_object", camera="RenderCamera", objects=["Cube"],
         margin=0.15, fit_clip=True)
    call("bl_camera_subject_framing", camera="RenderCamera", subject=["Cube"], rule="center")
    call("bl_camera_frustum_check", camera="RenderCamera", objects=["Cube"])
    call("bl_camera_project_points", camera="RenderCamera",
         points=[[0.0, 0.0, 0.0], [0.0, 0.0, 1.0]], line_of_sight=True)
    call("bl_camera_occlusion_report", camera="RenderCamera", subject=["Cube"], samples=16)
    call("bl_pick_pixel", camera="RenderCamera", pixels=[[32.0, 24.0]],
         resolution_x=64, resolution_y=48)
    call("bl_render_pixel_probe", camera="RenderCamera", x=32, y=24, ao_rays=4)
    call("bl_highlight_point", object="Cube", light="RenderKey", camera="RenderCamera",
         surface_point=[0.0, 0.0, 1.0], distance=4.0, apply=False)
    call("bl_silhouette_stats", groups={"subject": ["Cube"]}, camera="RenderCamera", resolution=32)
    call("bl_create_camera", name="RenderOrbitCamera", location=[5.0, -7.0, 4.0],
         look_at=[0.0, 0.0, 0.0], make_active=False)
    call("bl_camera_rig_orbit", camera="RenderOrbitCamera", target="Cube", radius=7.0,
         height=3.0, frame_start=1, frame_end=12, turns=1.0, pivot_name="RenderOrbitPivot")
    call("bl_camera_shake", camera="RenderOrbitCamera", rotation_deg=0.2,
         location=0.01, scale=5.0, seed=7)
    call("bl_camera_clearance", object="RenderOrbitCamera", objects=["Cube"],
         frames=[1, 12], min_distance=0.1)
    call("bl_camera_shake", camera="RenderOrbitCamera", clear=True)
    call("bl_list_cameras", limit=10)

    call("bl_set_viewport_shading", shading="SOLID", show_overlays=False, show_gizmos=False)
    call("bl_set_viewport_view", focus=[0.0, 0.0, 0.0], distance=8.0,
         azimuth=45.0, elevation=25.0, perspective="PERSP")
    call("bl_frame_viewport", object="Cube")
    call("bl_frame_viewport", camera="RenderCamera", fit=True)
    call("bl_set_stereo", enabled=True, camera="RenderCamera", views_format="STEREO_3D",
         interocular_distance=0.065, convergence_distance=8.0)
    call("bl_set_stereo", enabled=False, camera="RenderCamera")
    call("bl_create_view_layer", name="RenderExtra", use=False)
    call("bl_set_view_layer", name="RenderExtra", use=False,
         enable_passes=["z", "normal"])
    call("bl_list_view_layers", with_passes=True, limit=10)
    call("bl_delete_view_layer", name="RenderExtra")
    call("bl_set_freestyle", enabled=True, line_thickness=1.0)
    call("bl_render_info")
    call("bl_set_freestyle", enabled=False)
    call("bl_solve_exposure", resolution=16, samples=1, target=0.18, apply=False)
    call("bl_render_still", file_path=still, camera="RenderCamera", frame=1,
         resolution_x=64, resolution_y=48, samples=1, write_still=True,
         return_image=False, background=False)
    call("bl_render_still", file_path=silhouette, camera="RenderCamera", frame=1,
         resolution_x=64, resolution_y=48, samples=1, silhouette=True,
         write_still=True, return_image=False, background=False)
    call("bl_compare_to_reference", image=still, reference=still, compare_px=32,
         overlay=str(root / "render_compare.png"), difference_image=str(root / "render_difference.png"))
    call("bl_solve_camera_from_reference", object="Cube", reference=silhouette,
         camera="RenderCamera", direction="three_quarter", lens=50.0,
         search_degrees=[0.0, 0.0], compare_px=32, apply=False)
    call("bl_render_batch", output_dir=str(root / "render_batch"), frames=[1],
         cameras=["RenderCamera"], prefix="tiny", resolution_x=32, resolution_y=24,
         samples=1, columns=1, max_seconds=20.0)
    call("mif_help", tool="bl_compose_atlas")
    call("bl_compose_atlas", frames=[sample, sample], columns=2, rows=1,
         output=str(root / "render_atlas.png"))
    call("bl_render_viewport", file_path=str(root / "render_viewport.png"),
         camera="RenderCamera", shading="SOLID", resolution_x=64, resolution_y=48,
         percentage=100, overlays=False, no_gpu="refuse")
    call("bl_preview_garment", object="Cube", output_dir=str(root / "garment"),
         hdri=sample, views=["FRONT", "BACK"], resolution=64, samples=1, prefix="cube")
    call("bl_look_studio", subject="Cube", hdri=sample, lights=True, floor=False, camera=False)
    call("bl_world_info")
    call("bl_look_studio", remove=True)
    # This is the sole authorized child render. Save immediately before launching:
    # the tool renders the file on disk, not the live worker scene.
    call("bl_set_render_settings", engine="CYCLES", device="CPU", samples=1,
         resolution_x=32, resolution_y=24, percentage=100, file_format="PNG",
         file_path=str(root / "animation_frame_"), use_denoising=False)
    call("bl_save_file", filepath=str(root / "render_animation.blend"),
         overwrite=True, repoint_session=True)
    job = call("bl_render_animation", scene="Scene", frame_start=1, frame_end=1,
               frame_step=1, gpu=False, memory_limit_gb=2.0)
    job_id = job.get("jobId")
    for _ in range(60):
        status = call("bl_render_status", **({"job_id": job_id} if job_id else {}), log_lines=5)
        if not status.get("running"):
            break
        time.sleep(0.5)
    # A stuck child must not outlive this disposable scenario. Cancellation stays
    # in the call log, so the parent cannot mistake it for a completed frame.
    if job_id and status.get("running"):
        call("bl_render_status", job_id=job_id, cancel=True, log_lines=20)
    call("run_python", app="blender", code='''
from pathlib import Path
path = bpy.context.scene.render.frame_path(frame=1)
image = bpy.data.images.load(path, check_existing=False)
if tuple(image.size) != (32, 24):
    raise RuntimeError('child render did not write a 32x24 frame')
result = {'child_frame': path, 'bytes': Path(path).stat().st_size,
          'resolution': list(image.size)}
bpy.data.images.remove(image)
''')

    # Silent local sequencer: two image strips with a deliberate gap.
    call("bl_set_speaker", object="RenderSilentSpeaker", muted=True, volume=0.0, pitch=1.0)
    call("bl_add_strip", type="IMAGE", name="RenderImageA", channel=1, frame=1,
         file=sample, files=["sample.png"] * 4)
    call("bl_add_strip", type="IMAGE", name="RenderImageB", channel=1, frame=8,
         file=sample, files=["sample.png"] * 4)
    call("mif_help", tool="bl_edit_strip")
    call("bl_edit_strip", strip="RenderImageA", opacity=0.8, saturation=0.9)
    call("bl_set_sequencer", channels={"1": {"name": "Original stills", "mute": False, "lock": False}},
         cache={"raw": False, "final": False})
    call("bl_create_mask", name="RenderMask", strip="RenderImageA", layers=[{
        "name": "Window", "splines": [{"primitive": "SQUARE", "center": [0.5, 0.5],
                                        "size": 0.75, "feather": 0.05}]}])
    call("bl_vse_gap_report", channels=[1], min_gap=1)
    call("bl_vse_ripple", action="CLOSE_GAPS", scope="CHANNEL", channels=[1], from_frame=1)
    call("bl_add_strip", type="IMAGE", name="RenderSequence", channel=2, frame=1,
         file=str(root / "clip_frames" / "frame_0001.png"),
         files=["frame_%04d.png" % f for f in range(1, 13)])
    call("bl_vse_retime", strip="RenderSequence", speed=0.5)
    call("bl_vse_sync_check", tolerance=1, list_limit=10)
    call("bl_list_strips", limit=20)

    # Solve genuine original projected motion, then orient and build its scene.
    call("bl_load_clip", filepath=str(root / "clip_frames" / "frame_0001.png"),
         name="RenderClip", active=True, set_scene_range=False)
    call("mif_help", tool="bl_set_clip")
    call("bl_set_clip", clip="RenderClip",
         camera={"focal_length": 50.0, "sensor_width": 36.0, "pixel_aspect": 1.0},
         settings={"default_correlation_min": 0.8})
    call("mif_help", tool="bl_track_clip")
    call("bl_track_clip", clip="RenderClip", markers=markers)
    call("bl_edit_clip_tracks", clip="RenderClip", action="LOCK", tracks=["RenderTrack00"])
    call("bl_list_clip", clip="RenderClip", limit=10)
    call("mif_help", tool="bl_solve_clip")
    call("bl_solve_clip", clip="RenderClip", keyframes=[1, 12],
         tripod=False, refine=[], rounds={"maxRounds": 0})
    # solve_clip may answer ok with a warning when reconstruction is invalid.
    # Read the actual solution so that case cannot masquerade as functional coverage.
    call("run_python", app="blender", code='''
tracking = bpy.data.movieclips['RenderClip'].tracking.objects['Camera']
if not tracking.reconstruction.is_valid:
    raise RuntimeError('original landmark fixture did not reconstruct')
result = {'valid': tracking.reconstruction.is_valid,
          'average_error': tracking.reconstruction.average_error,
          'solved_tracks': sum(track.has_bundle for track in tracking.tracks)}
''')
    call("bl_orient_clip", clip="RenderClip", origin="RenderTrack00")
    call("bl_build_tracking_scene", clip="RenderClip", background=False)
    call("bl_list_clip", clip="RenderClip", limit=10)
    call("bl_create_volume", name="RenderEmptyVolume", location=[4.0, 0.0, 0.0])
    call("bl_set_volume", object="RenderEmptyVolume", display={"density": 0.25},
         render={"step_size": 0.5})
    # A real tiny grid, not a renamed/empty file. No fluid bake or simulation.
    # If this Blender lacks the bundled writer, the fixture and collection error
    # remain visible; parent must report that environmental limitation.
    call("run_python", app="blender", code=f'''
import importlib, importlib.util
module = next(name for name in ('openvdb', 'pyopenvdb') if importlib.util.find_spec(name))
vdb = importlib.import_module(module)
grid = vdb.FloatGrid()
grid.name = 'density'
accessor = grid.getAccessor()
for x in range(3):
    for y in range(3):
        for z in range(3):
            accessor.setValueOn((x, y, z), 0.25)
vdb.write({str(root / 'vdb_input' / 'density_0001.vdb')!r}, grids=[grid])
''')
    call("bl_collect_vdb_frames", folder=str(root / "vdb_input"),
         destination=str(root / "vdb_collected"), start=1, end=1,
         base_name="original", sample_ranges=False)
    call("bl_render_info")
