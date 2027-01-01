"""Disposable animation, motion, channel, Grease Pencil and subtitle scenarios.

Only the parent harness executes Blender. Audio fixtures are non-musical seeded
noise (no speech, tune or external media). All generated files stay under root.
Tool failures deliberately remain visible to the harness; readbacks follow edits.
"""


def run(call, root):
    def fixture(code):
        return call('run_python', app='blender', code=code)

    call('bl_set_frame_range', start=1, end=24, fps=24, current=1,
         preview_start=1, preview_end=12, use_preview_range=False)
    # Independent, uniquely named holders keep destructive channel edits local.
    fixture('''import bpy
for name in ['AnimMover', 'AnimCopy', 'AnimDriver', 'AnimDrivenCopy', 'AnimNLA', 'AnimBake']:
    obj = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(obj)
obj = bpy.data.objects['AnimDriver']
obj['gain'] = 0.25
obj.update_tag()
for name in ['AnimSkin', 'AnimWeightCopy', 'AnimShapeSource']:
    obj = bpy.data.objects['Cube'].copy()
    obj.data = bpy.data.objects['Cube'].data.copy()
    obj.name = name
    bpy.context.scene.collection.objects.link(obj)
source = bpy.data.objects['AnimShapeSource']
for v in source.data.vertices:
    if v.co.x > 0:
        v.co.z += 0.2
mod = bpy.data.objects['AnimWeightCopy'].modifiers.new('AnimBind', 'CORRECTIVE_SMOOTH')
mod.rest_source = 'BIND'
''')

    # Key/channel editing on a five-key original motion.
    call('bl_create_action', name='AnimTake', object='AnimMover', fake_user=True)
    call('bl_assign_action', object='AnimMover', action='AnimTake')
    for frame, x, z in [(1, 0, 0), (4, 0.4, 0.2), (7, 0.8, 0.7),
                        (10, 1.2, 0.3), (13, 1.6, 0)]:
        call('bl_set_keyframe', object='AnimMover', frame=frame,
             location=[x, 0, z], rotation=[0, 0, x * 0.25],
             interpolation='LINEAR')
    call('bl_set_action', action='AnimTake', fake_user=True,
         frame_range=[1, 13], use_frame_range=True, cyclic=False)
    call('bl_list_actions', name_contains='Anim')
    call('bl_list_animation_data', object='AnimMover', target='both')
    call('bl_list_keyframes', object='AnimMover', max_keyframes=100)
    call('bl_evaluate_at_frame', object='AnimMover', frames=[1, 4, 7, 13],
         data_paths=['location', 'rotation_euler'])
    call('bl_edit_fcurve', object='AnimMover', data_path='location', index=2,
         frame=7, interpolation='BEZIER', handle_type='AUTO_CLAMPED')
    call('bl_move_keyframes', object='AnimMover', data_path='location', index=2,
         offset=1, frame_start=7, frame_end=7)
    call('bl_copy_keyframes', object='AnimMover', data_paths=['location'],
         to_object='AnimCopy', from_range={'frameStart': 1, 'frameEnd': 13},
         to={'frame': 1}, merge='MIX')
    call('bl_list_keyframes', object='AnimCopy')
    call('bl_set_keyframe', object='AnimMover', frame=24, location=[0, 0, 0])
    call('bl_delete_keyframe', object='AnimMover', data_path='location', frame=24)
    call('bl_add_fcurve_modifier', object='AnimMover', data_path='location',
         index=0, type='NOISE', strength=0.02, scale=4)
    call('bl_edit_fcurve_modifier', object='AnimMover', data_path='location',
         index=0, modifier=0, influence=0.5, frame_range=[1, 13],
         blend_in=1, blend_out=1)
    call('bl_anim_sample', object='AnimMover', data_paths=['location'],
         frame_start=1, frame_end=13, step=1, remove_modifiers=True)
    call('bl_filter_keys', object='AnimMover', filter='SMOOTH',
         data_paths=['location'], frame_start=1, frame_end=13)
    call('bl_clean_keyframes', object='AnimMover', data_paths=['location'],
         threshold=0.00001)
    call('bl_set_keyframe_type', object='AnimMover', all=True,
         key_type='BREAKDOWN', frames=[4])
    # Deliberately move off-grid first: snapping whole-frame keys is a refusal.
    call('bl_move_keyframes', object='AnimMover', data_path='location', index=0,
         offset=0.25, frame_start=1, frame_end=13)
    call('bl_snap_keyframes', object='AnimMover', all=True, mode='FRAME', merge=True)
    call('bl_list_keyframes', object='AnimMover')
    call('bl_group_fcurves', object='AnimMover', mode='ASSIGN',
         group='Travel', data_paths=['location'])
    call('bl_group_fcurves', object='AnimMover', mode='LIST')
    call('bl_reverse_action', object='AnimMover')
    call('bl_convert_rotation_mode', object='AnimMover', mode='QUATERNION')
    call('bl_convert_rotation_mode', object='AnimMover', mode='XYZ')
    call('bl_motion_paths', object='AnimMover', action='CALCULATE', range='MANUAL',
         frame_start=1, frame_end=13, max_points=20)
    call('bl_motion_path_to_curve', object='AnimMover', frame_start=1,
         frame_end=13, step=3, curve_name='AnimTravelCurve')
    call('bl_match_world_transform', object='AnimCopy', target='AnimMover',
         frames=[1, 7, 13], channels=['LOC', 'ROT'], key=True)
    call('bl_set_marker', name='AnimStart', frame=1)
    call('bl_set_marker', name='AnimMiddle', frame=7)
    call('bl_list_markers')
    call('bl_anim_clips_by_markers', action='AnimTake',
         markers=['AnimStart', 'AnimMiddle'], last_end=13,
         name_pattern='AnimClip_{marker}', shift_to=1)
    call('bl_markers_from_keyframes', source='KEYS', objects=['AnimMover'],
         frame_start=1, frame_end=13, prefix='AnimKey_')
    call('bl_scene_keyframe_summary', objects=['AnimMover', 'AnimCopy'],
         frame_start=1, frame_end=24)
    call('bl_anim_action_trim', action='AnimTake', frame_start=2,
         frame_end=12, keep_boundary=True, set_range=True)
    call('bl_anim_loop_cycle', object='AnimMover', frame_start=2, frame_end=12,
         match='START', cycles=True, smooth_seam=True)
    call('bl_anim_style_report', object='AnimMover', frame_start=2, frame_end=12,
         max_points=32, max_channels=12)
    call('bl_anim_audit', object='AnimMover')
    call('bl_edit_action_slots', action='AnimTake', op='LIST')
    call('bl_set_keying_set', action='CREATE', name='AnimKeySet', active=True,
         paths=[{'object': 'AnimCopy', 'dataPath': 'location'}])
    call('bl_set_keying_set', action='KEY', name='AnimKeySet', frame=14)
    call('bl_set_keying_set', action='LIST')

    # Independent source action to merge, rename and remove without harming NLA.
    call('bl_create_action', name='AnimMergeSource', object='AnimCopy', fake_user=True)
    call('bl_anim_insert_keys_bulk', keys=[{
        'object': 'AnimCopy', 'dataPath': 'scale', 'frames': [1, 7, 13],
        'values': [[1, 1, 1], [1.1, 1.1, 1.1], [1, 1, 1]],
    }], interpolation='LINEAR')
    call('bl_anim_action_merge', action='AnimTake', from_actions=['AnimMergeSource'],
         conflict='REPLACE')
    call('bl_edit_action_slots', action='AnimTake', op='NEW', name='AnimSpare', id_type='OBJECT')
    call('bl_anim_rename_channels', action='AnimMergeSource',
         paths={'scale': 'delta_scale'}, check_on='AnimCopy')
    call('bl_remove_fcurves', action='AnimMergeSource', data_paths=['delta_scale'], dry_run=True)
    call('bl_remove_fcurves', action='AnimMergeSource', data_paths=['delta_scale'], dry_run=False)
    call('bl_list_keyframes', object='AnimCopy')

    # Driver creation -> diagnosis -> edit -> copy -> bake -> removal/readback.
    variables = [{'name': 'gain', 'type': 'SINGLE_PROP',
                  'object': 'AnimDriver', 'dataPath': '["gain"]'}]
    call('bl_add_driver', object='AnimDriver', data_path='location', index=2,
         expression='gain * 2', variables=variables)
    call('bl_driver_diagnose', object='AnimDriver', only_problems=False)
    call('bl_driver_edit', object='AnimDriver', data_path='location', index=2,
         expression='gain * 3', recheck=True)
    call('bl_driver_copy', object='AnimDriver', data_path='location', index=2,
         to_object='AnimDrivenCopy', replace=True)
    call('bl_evaluate_at_frame', object='AnimDrivenCopy', frames=[1, 4])
    call('bl_driver_bake', object='AnimDrivenCopy', data_path='location', index=2,
         frame_start=1, frame_end=4)
    call('bl_remove_driver', object='AnimDriver', data_path='location', index=2)
    call('bl_list_animation_data', object='AnimDriver')
    call('bl_list_keyframes', object='AnimDrivenCopy')

    # NLA strips on a separate holder, with a real gap for the transition.
    call('bl_create_action', name='AnimNLAAction', object='AnimNLA', fake_user=True)
    call('bl_set_keyframe', object='AnimNLA', frame=1, location=[0, 0, 0])
    call('bl_set_keyframe', object='AnimNLA', frame=5, location=[1, 0, 0])
    call('bl_assign_action', object='AnimNLA', clear=True)
    call('bl_add_nla_strip', object='AnimNLA', action='AnimNLAAction',
         track='AnimTrack', strip_name='AnimStripA', start=1)
    call('bl_add_nla_strip', object='AnimNLA', action='AnimNLAAction',
         track='AnimTrack', strip_name='AnimStripB', start=10)
    call('bl_set_nla_strip', object='AnimNLA', track='AnimTrack', strip='AnimStripB',
         blend_in=1, blend_out=1, repeat=1, reverse=True)
    call('bl_set_nla_track', object='AnimNLA', track='AnimTrack', mute=False, lock=False)
    call('bl_nla_transition', object='AnimNLA', track='AnimTrack',
         from_strip='AnimStripA', to_strip='AnimStripB')
    call('bl_nla_tweak_mode', object='AnimNLA', mode='ENTER',
         track='AnimTrack', strip='AnimStripA')
    call('bl_nla_tweak_mode', object='AnimNLA', mode='EXIT')
    call('bl_list_animation_data', object='AnimNLA')
    call('bl_evaluate_at_frame', object='AnimNLA', frames=[1, 5, 7, 10, 14])

    # Small original skeleton: root, child hinge and offset control.
    bones = [
        {'name': 'Root', 'head': [0, 0, 0], 'tail': [0, 0, 1]},
        {'name': 'Tip', 'head': [0, 0, 1], 'tail': [0, 0, 2],
         'parent': 'Root', 'connect': True},
    ]
    call('bl_create_armature', name='AnimRig', bones=bones, show_in_front=True)
    call('bl_add_bones', object='AnimRig', bones=[{
        'name': 'Control', 'head': [1, 0, 1], 'tail': [1, 0, 1.5],
        'parent': 'Root', 'connect': False,
    }])
    call('bl_set_bone_rest', object='AnimRig', bones=[{
        'name': 'Control', 'head': [1.1, 0, 1], 'tail': [1.1, 0, 1.5],
    }])
    call('bl_fit_armature', object='AnimRig', landmarks={'Control': [1.2, 0, 1]})
    call('bl_rename_bones', object='AnimRig', renames={'Control': 'Guide'})
    call('bl_list_bones', object_name='AnimRig', posed=True)
    # Synthetic engine-format reference transforms, not a connected engine call.
    call('bl_create_armature_from_skeleton', name='AnimEngineRig', bones=[
        {'name': 'Root', 'parent': None, 'refPose': {
            'location': {'x': 0, 'y': 0, 'z': 0},
            'rotation': {'x': 0, 'y': 0, 'z': 0}}},
        {'name': 'Tip', 'parent': 'Root', 'refPose': {
            'location': {'x': 0, 'y': 0, 'z': 100},
            'rotation': {'x': 0, 'y': 0, 'z': 0}}},
    ], unit_scale=0.01, leaf_length=0.5)
    call('bl_create_action', name='AnimRigTake', object='AnimRig', fake_user=True)
    for frame, angle in [(1, 0), (4, 0.15), (7, 0.3)]:
        call('bl_set_bone_pose', object='AnimRig', bone='Tip', rotation_mode='XYZ',
             rotation=[angle, 0, 0], location=[angle, 0, 0])
        call('bl_key_pose', object='AnimRig', frame=frame, all=True,
             channels=['location', 'rotation', 'scale'], interpolation='LINEAR')
    call('bl_copy_pose', object='AnimRig', from_frame=4, to_frame=10,
         bones=['Tip'], key=True)
    call('bl_set_frame_range', current=4)
    call('bl_set_bone_pose', object='AnimRig', bone='Tip', rotation=[0.25, 0, 0])
    call('bl_spread_pose', object='AnimRig', frame=4, bones=['Tip'],
         before=2, after=2, channels=['rotation'], falloff='SMOOTH')
    call('bl_anim_pose_diff', object='AnimRig', frame=1, other_frame=7, space='WORLD')
    call('bl_anim_foot_slide_report', object='AnimRig', feet=['Root'],
         frame_start=1, frame_end=7, contact_height=0.1)
    call('bl_pose_seams', object='AnimRig', action='AnimRigTake',
         frame_range=[1, 7], all=True, fix=False)
    call('bl_retarget_action', source='AnimRig', target='AnimEngineRig',
         action='AnimRigTake', map={'Root': 'Root', 'Tip': 'Tip'},
         frame_range=[1, 7], new_action='AnimRetargeted', assign=True)
    call('bl_extract_deform_skeleton', rig='AnimRig', name='AnimDeformRig',
         actions=['AnimRigTake'], clear_constraints=True)

    # Constraint lifecycle, copied between bones then removed; tiny visual bake.
    call('bl_add_constraint', object='AnimRig', bone='Tip', type='COPY_LOCATION',
         target='AnimCopy', constraint_name='AnimFollow', influence=0.1)
    call('bl_set_constraint', object='AnimRig', bone='Tip', constraint='AnimFollow',
         settings={'use_offset': True, 'use_z': False})
    call('bl_list_constraints', object='AnimRig', bone='Tip', rna=True)
    call('bl_copy_constraints', object='AnimRig', from_bone='Tip', to=['Guide'],
         constraints=['AnimFollow'])
    call('bl_list_constraints', object='AnimRig', bone='Guide', rna=True)
    call('bl_remove_constraint', object='AnimRig', bone='Tip', constraint_name='AnimFollow')
    call('bl_remove_constraint', object='AnimRig', bone='Guide', constraint_name='AnimFollow')
    call('bl_add_constraint', object='AnimBake', type='COPY_LOCATION',
         target='AnimMover', constraint_name='AnimBakeFollow')
    call('bl_bake_to_keyframes', object='AnimBake', frame_start=1, frame_end=4,
         step=1, visual_keying=True, clear_constraints=True)
    call('bl_list_keyframes', object='AnimBake')
    call('bl_list_constraints', object='AnimBake')

    # Weights, modifier bind and genuinely deformed/mirrored shape keys.
    call('bl_set_vertex_weights', object='AnimSkin', group='Root',
         vertices=[0, 1, 2, 3], weight=1, create=True)
    call('bl_set_vertex_weights', object='AnimSkin', group='Tip',
         vertices=[4, 5, 6, 7], weight=1, create=True)
    fixture('''import bpy
obj = bpy.data.objects['AnimSkin']
mod = obj.modifiers.new('AnimArmature', 'ARMATURE')
mod.object = bpy.data.objects['AnimRig']
''')
    call('bl_list_vertex_groups', object_name='AnimSkin', all=True)
    call('bl_vertex_groups_from_bones', object='AnimSkin',
         groups={'AnimCombined': {'bones': ['Root', 'Tip'], 'threshold': 0.5, 'value': 'sum'}})
    call('bl_transfer_weights', source='AnimSkin', destination='AnimWeightCopy',
         only_groups=['Root', 'Tip'])
    call('bl_list_vertex_groups', object_name='AnimWeightCopy', all=True)
    call('bl_bind_modifier', object='AnimWeightCopy', modifier='AnimBind')
    call('bl_bind_modifier', object='AnimWeightCopy', modifier='AnimBind', unbind=True)
    call('bl_add_shape_key', object='Cube', name='Basis')
    call('bl_add_shape_key', object='Cube', name='AnimLift',
         from_object='AnimShapeSource', value=0)
    call('bl_set_shape_key', object='Cube', key='AnimLift', value=0.5)
    call('bl_mirror_shape_key', object='Cube', key='AnimLift',
         axis='X', new_name='AnimLiftMirror', tolerance=0.001)
    call('bl_list_shape_keys', object_name='Cube')
    call('bl_self_clipping', object='AnimSkin', armature='AnimRig',
         limb_bones=['Tip'], body_bones=['Root'], action='AnimRigTake',
         frame_range=[1, 3], frame_step=1, grid_resolution=12, max_rows=3)
    call('bl_extract_root_motion', armature='AnimRig', action='AnimRigTake',
         hips='Tip', root='Root', create_root=False, mode='ROOT_MOTION',
         axes='XY', yaw=False, feet=['Tip'], frame_range=[1, 7])
    call('bl_anim_audit', object='AnimRig')

    # GP v3 drawing, actual point edit, timing edit, curve conversion and bake.
    call('bl_create_grease_pencil', name='AnimDrawing', layer='Ink',
         material='AnimInk', color=[0.1, 0.2, 0.4, 1])
    call('bl_set_grease_pencil_layers', object='AnimDrawing', action='SET',
         layer='Ink', settings={'opacity': 0.9})
    call('bl_set_grease_pencil_material', material='AnimInk', object='AnimDrawing',
         stroke={'show': True, 'color': [0.1, 0.2, 0.4, 1]},
         fill={'show': False})
    call('bl_draw_grease_pencil_strokes', object='AnimDrawing', layer='Ink', frame=1,
         strokes=[{'points': [[0, 0, 0], [0.5, 0, 0.5], [1, 0, 0]],
                   'radius': 0.02, 'cyclic': False}])
    call('bl_edit_grease_pencil_strokes', object='AnimDrawing', layer='Ink', frame=1,
         action='SUBDIVIDE', strokes=[0], settings={'cuts': 1})
    call('bl_transform_grease_pencil_points', object='AnimDrawing', layer='Ink', frame=1,
         translate=[0, 0, 0.1])
    call('bl_set_grease_pencil_frames', object='AnimDrawing', layer='Ink',
         action='DUPLICATE', frames=[1], to=4)
    call('bl_transform_grease_pencil_points', object='AnimDrawing', layer='Ink', frame=4,
         translate=[0.2, 0, 0])
    call('bl_set_grease_pencil_frames', object='AnimDrawing', layer='Ink',
         action='LIST', detail=True, limit=30)
    call('bl_set_grease_pencil_effects', object='AnimDrawing', action='ADD',
         effect='AnimFlip', type='FX_FLIP', settings={'use_flip_x': True})
    call('bl_set_grease_pencil_effects', object='AnimDrawing', action='LIST')
    call('bl_gp_to_curve', object='AnimDrawing', layers=['Ink'], frame=1,
         name='AnimInkCurve', spline_type='POLY', bevel_depth=0.01)
    call('bl_bake_grease_pencil', objects=['AnimDrawing'], frame_start=1,
         frame_end=4, step=3, name='AnimDrawingBaked')
    call('bl_trace_image_to_strokes', file=str(root / 'sample.png'),
         name='AnimTrace', frame=1, threshold=0.5)
    call('bl_set_lineart', object='Cube', settings={'usage': 'INCLUDE'})
    fixture('''import bpy
scene = bpy.context.scene
scene.render.use_freestyle = True
linesets = bpy.context.view_layer.freestyle_settings.linesets
ls = linesets.new('AnimLines')
ls.linestyle = bpy.data.linestyles.new('AnimLineStyle')
''')
    call('bl_set_linestyle_modifiers', line_style='AnimLineStyle',
         settings={'caps': 'ROUND'}, add=[{
             'kind': 'THICKNESS', 'type': 'ALONG_STROKE', 'name': 'AnimThickness',
             'settings': {'value_min': 1.0, 'value_max': 2.0},
         }])

    # Non-musical audio fixture: deterministic broadband noise, never playback.
    # The ducking endpoint calls its bed "music", but ours is only test noise.
    noise = str(root / 'animation_noise.wav')
    fixture(f'''import random, struct, wave
rng = random.Random(7)
with wave.open({noise!r}, 'wb') as out:
    out.setnchannels(1)
    out.setsampwidth(2)
    out.setframerate(24000)
    out.writeframes(b''.join(struct.pack('<h', rng.randint(-1500, 1500)) for _ in range(24000)))
''')
    for tool in ['bl_set_scene_audio', 'bl_add_sound', 'bl_bake_sound_keys',
                 'bl_extract_audio', 'bl_mixdown_audio', 'bl_normalize_audio']:
        call('mif_help', tool=tool)
    call('bl_set_scene_audio', distance_model='INVERSE_CLAMPED',
         doppler_speed=343.3, doppler_factor=1, volume=0.5)
    call('bl_add_sound', file=noise, mode='strip', name='AnimNoiseBed',
         frame=1, channel=1, volume=0.25)
    call('bl_add_sound', file=noise, mode='strip', name='AnimNoiseVoice',
         frame=9, channel=2, volume=0.5)
    call('bl_bake_sound_keys', file=noise, object='AnimDriver',
         data_path='scale', index=0, frame_start=1, min_value=1, max_value=1.1)
    call('bl_extract_audio', filepath=noise,
         out_path=str(root / 'animation_extracted.wav'), gain_db=-3, bit_format='S16')
    # Parent isolates BOTH MCP client's TMPDIR and worker TMPDIR inside the repo.
    # normalize.run uses the client's temporary directory even for an input WAV.
    call('bl_normalize_audio', filepath=noise,
         out_path=str(root / 'animation_normalized.wav'),
         target='ebu_r128', set_scene_volume=False)
    fixture(f'''import wave
with wave.open({str(root / 'animation_normalized.wav')!r}, 'rb') as audio:
    result = {{'frames': audio.getnframes(), 'channels': audio.getnchannels(),
               'sample_rate': audio.getframerate()}}
''')
    call('bl_vse_audio_ducking', music='AnimNoiseBed', voice=['AnimNoiseVoice'],
         duck_db=-6, attack=2, release=2, replace=True)
    call('bl_mixdown_audio', filepath=str(root / 'animation_mix.wav'),
         container='WAV', sample_rate=24000, bit_format='S16',
         frame_start=1, frame_end=24, channels='MONO')

    # Text fixture -> SRT/VTT export -> re-import on independent channels.
    fixture('''import bpy
seq = bpy.context.scene.sequence_editor_create()
strips = seq.strips
for name, start, end, text in [
    ('AnimCaptionA', 1, 9, 'A cube moves.'),
    ('AnimCaptionB', 10, 18, 'A line bends.\\nThe scene stays small.'),
]:
    strip = strips.new_effect(name=name, type='TEXT', channel=5,
                               frame_start=start, length=end-start)
    strip.text = text
''')
    call('bl_vse_export_subtitles', file=str(root / 'animation.srt'),
         channels=[5], overwrite=True)
    call('bl_vse_export_subtitles', file=str(root / 'animation.vtt'),
         channels=[5], overwrite=True)
    call('bl_vse_import_subtitles', file=str(root / 'animation.srt'),
         channel=6, frame_offset=1, name_prefix='AnimImported_', font_size=24)
    call('bl_vse_import_subtitles', file=str(root / 'animation.vtt'),
         channel=7, frame_offset=1, name_prefix='AnimVTT_', cue_settings=True)
    call('bl_vse_export_subtitles', file=str(root / 'animation_roundtrip.srt'),
         channels=[6], overwrite=True)
    call('bl_set_frame_range', current=1)
