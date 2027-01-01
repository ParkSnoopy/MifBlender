"""Disposable-scene functional sweep: core, blender_core, scene_tools, utility.

The harness records replies/errors; do not swallow errors or assert on them here.
Use a bundled importer only inside the disposable profile. The harness closes
the review child after checking its parent PID and fixture command line.
"""


def run(call, root):
    call('bl_status', echo='worker-core', list_ops=True)
    call('find_tools', keyword='collection', limit=5)
    call('mif_list_packs')
    call('mif_enable_pack', pack='blender_core')
    call('mif_help', tool='bl_transform_object', brief=True)
    call('mif_call', tool='bl_scene_info', args={'detail': False})
    call('mif_project_mode', project='blender')
    call('mif_view_image', path=str(root / 'sample.png'), max_px=128)
    call('bl_book', query='collections', limit=2, max_chars=3000)
    call('bl_describe_op', op='transform_object')
    call('bl_file_info')
    call('bl_scene_info', detail=True, limit=10)
    call('bl_list_objects', object_type='MESH', detail=True, limit=10)
    call('bl_object_info', object_name='Cube')
    call('bl_list_scenes', limit=10)
    call('bl_undo_settings')
    call('bl_set_preferences', section='view', get=['show_tooltips'])
    call('bl_list_addons', enabled=True, available=False, limit=10)
    call('bl_addon_conflict_check', keymaps=True, menus=True, list_limit=10)

    # Small bpy fixtures only: a floor, parent, assigned/unused data, and 2D files.
    # No render is needed for the review-mark or EXR-header readers.
    call('run_python', app='blender', code=(
        "import bpy\n"
        "mesh = bpy.data.meshes.new('CoreFloorMesh')\n"
        "mesh.from_pydata([(-10,-10,0),(10,-10,0),(10,10,0),(-10,10,0)], [], [(0,1,2,3)])\n"
        "mesh.update()\n"
        "floor = bpy.data.objects.new('CoreFloor', mesh)\n"
        "bpy.context.scene.collection.objects.link(floor)\n"
        "parent = bpy.data.objects.new('CoreParent', None)\n"
        "bpy.context.scene.collection.objects.link(parent)\n"
        "a = bpy.data.materials.new('CoreMaterialA')\n"
        "b = bpy.data.materials.new('CoreMaterialB')\n"
        "b.use_fake_user = True\n"
        "bpy.data.objects['Cube'].data.materials.append(a)\n"
        "bpy.data.materials.new('CoreOrphan')\n"
        "bpy.data.masks.new('CoreMask')\n"
        "sc = bpy.context.scene\n"
        "sc.render.resolution_x = 128\n"
        "sc.render.resolution_y = 96\n"
        "sc.render.resolution_percentage = 100\n"
        "sc.render.pixel_aspect_x = sc.render.pixel_aspect_y = 1\n"
        "im = bpy.data.images.new('CoreMarksFixture', width=128, height=96, alpha=True)\n"
        "pixels = [0.0, 0.0, 0.0, 1.0] * (128 * 96)\n"
        "for y in range(44,52):\n"
        "    for x in range(60,68):\n"
        "        pixels[4*(y*128+x):4*(y*128+x)+4] = [1.0,0.0,0.0,1.0]\n"
        "im.pixels[:] = pixels\n"
        f"im.filepath_raw = {str(root / 'core-marks.png')!r}\n"
        "im.file_format = 'PNG'\n"
        "im.save()\n"
        "exr = bpy.data.images.new('CoreEXRFixture', width=4, height=4, float_buffer=True)\n"
        "exr.pixels[:] = [0.2,0.4,0.6,1.0] * 16\n"
        f"exr.filepath_raw = {str(root / 'core-header.exr')!r}\n"
        "exr.file_format = 'OPEN_EXR'\n"
        "exr.save()\n"
        "result = {'floor': floor.name, 'parent': parent.name, 'mask': 'CoreMask'}"
    ))
    call('bl_run_python', code="o = bpy.data.objects['Cube']; o.asset_mark(); result = {'cubeVertices': len(o.data.vertices), 'asset': o.name}")
    # Unknown is a valid status outcome and requires no long-running job.
    call('bl_request_status', request_id='mcpbl-worker-core-status-probe', include_result=True, wait_seconds=0)
    call('bl_rename_object', object='Cube', to='CoreBox', rename_data=True)
    call('bl_transform_object', object='CoreBox', location=[0, 0, 1], rotation=[0, 0, 0.2], scale=[1, 1, 1])
    call('bl_undo_history')
    call('bl_undo', steps=1)
    call('bl_redo', steps=1)
    call('bl_object_info', object_name='CoreBox')
    call('bl_set_custom_property', object='CoreBox', key='worker_weight', value=0.5, type='FLOAT', min=0, max=1)
    call('bl_list_custom_properties', object='CoreBox')
    call('bl_set_parent', object='CoreBox', parent='CoreParent', keep_transform=True)
    call('bl_object_info', object_name='CoreBox')
    call('bl_set_parent', object='CoreBox', clear=True, keep_transform=True)
    call('bl_set_object_visibility', object='CoreBox', show_wire=True, visible_shadow=False)
    call('bl_object_info', object_name='CoreBox')
    call('bl_set_object_visibility', object='CoreBox', show_wire=False, visible_shadow=True)
    call('bl_set_object_properties', object='CoreBox', settings={'show_name': True, 'pass_index': 7})
    call('bl_object_info', object_name='CoreBox')
    call('bl_set_scene_units', system='METRIC', scale_length=1.0, length_unit='METERS')

    call('bl_create_collection', name='CoreKit', objects=['CoreBox'], color_tag='COLOR_04')
    call('bl_create_collection', name='CoreOther')
    call('bl_link_objects', collection='CoreOther', objects=['CoreBox'], move=False)
    call('bl_list_collections', with_objects=True, limit=20)
    call('bl_unlink_objects', collection='CoreOther', objects=['CoreBox'], allow_orphans=False)
    call('bl_set_collection_visibility', collection='CoreOther', hide_render=True)
    call('bl_list_collections', with_objects=True)
    call('bl_set_collection_visibility', collection='CoreOther', hide_render=False)
    call('bl_link_collection', mode='MOVE', collection='CoreOther', parent='CoreKit')
    call('bl_list_collections', with_objects=True)
    call('bl_duplicate_collection', collection='CoreKit', new_name='CoreKitCopy', linked=False)
    call('bl_add_collection_instance', collection='CoreKit', mode='ADD', name='CoreInstance', points=[[6, 0, 0]])
    call('bl_add_collection_instance', collection='CoreKit', mode='LIST')
    call('bl_duplicate_object', objects=['CoreBox'], names=['CoreCopy'], offset=[3, 0, 0], linked=True)
    call('bl_object_relations', action='MAKE_SINGLE_USER', objects=['CoreCopy'], what=['DATA'])
    call('bl_batch_rename', kind='objects', names=['CoreCopy'], suffix='_Renamed')
    call('bl_list_objects', pattern='CoreCopy*', detail=True)
    call('bl_remap_datablock', kind='materials', source='CoreMaterialA', target='CoreMaterialB', remove=False)
    call('bl_object_info', object_name='CoreBox')
    call('bl_batch', ops=[{'op': 'transform_object', 'object': 'CoreCopy_Renamed', 'location': [3, 0, 1]},
                          {'op': 'object_info', 'object_name': 'CoreCopy_Renamed'}], dry_run=True)
    call('bl_list_previews', limit=10)
    call('bl_batch', ops=[{'op': 'transform_object', 'object': 'CoreCopy_Renamed', 'location': [3, 0, 1]},
                          {'op': 'object_info', 'object_name': 'CoreCopy_Renamed'}])
    call('bl_object_info', object_name='CoreCopy_Renamed')
    call('bl_call_operator', id='object.select_all', properties={'action': 'DESELECT'})
    call('bl_list_recent_operators', limit=10)

    # Alignment, distribution, placement and deterministic small-copy workflows.
    call('bl_object_array', object='CoreCopy_Renamed', pattern='LINE', count=3, offset=[0, 3, 0], name='CoreArray')
    call('bl_object_select_by_rule', type='MESH', pattern='Core*', mode='SET', active='CoreBox', limit=20)
    call('bl_object_align', objects=['CoreBox', 'CoreCopy_Renamed'], axes=['Z'], align='MIN', value=0)
    call('bl_object_drop_to_floor', objects=['CoreBox', 'CoreCopy_Renamed'], floor=0, offset=0)
    call('bl_snap_objects_to_grid', object='CoreCopy_Renamed', step=0.5, by='BOUNDS_MIN', axes=['X', 'Y'])
    call('bl_orient_to_surface', target='CoreFloor', object='CoreCopy_Renamed', axis='Z',
         direction=[0, 0, -1], place=False, max_distance=20)
    call('bl_apply_visual_transform', object='CoreCopy_Renamed', remove_constraints=True)
    call('bl_mirror_object', object='CoreCopy_Renamed', axis='X', origin=[0, 0, 0], copy=True, new_names=['CoreMirror'])
    # Source's origin must sit at its base for scatter placements to rest on floor.
    call('run_python', app='blender', code=(
        "from mathutils import Vector\n"
        "o = bpy.data.objects['CoreCopy_Renamed']\n"
        "o.data = o.data.copy()\n"
        "dz = min(v.co.z for v in o.data.vertices)\n"
        "for v in o.data.vertices: v.co.z -= dz\n"
        "o.location += o.matrix_world.to_3x3() @ Vector((0,0,dz))\n"
        "o.data.update()\n"
        "o.update_tag()\n"
        "result = {'source': o.name, 'originAtBase': True}"
    ))
    call('bl_object_scatter', objects=['CoreCopy_Renamed'], target='CoreFloor', count=3,
         seed=17, min_distance=2, rotation_random=0, scale_range=[1, 1], max_attempts=30)
    call('bl_objects_in_box', min=[-10, -10, -1], max=[10, 10, 5], mode='overlaps', object_type='MESH', limit=30)
    call('bl_audit_placement', prefix='Core', bounds={'min': [-12, -12, -1], 'max': [12, 12, 8]},
         floor=0, floor_tolerance=0.05, check_overlaps=True, max_report=10)
    call('bl_create_primitive', kind='cube', name='DoorLeaf', size=1, location=[7, 0, 1.05])
    call('bl_transform_object', object='DoorLeaf', scale=[1, .045, 2.1])
    call('bl_building_rules_check', table='ada_2010', doors=['DoorLeaf'], measurements=True, limit=10)
    call('bl_set_cursor', location=[1, 2, 0], rotation=[0, 0, 0], pivot_point='CURSOR')
    call('bl_set_cursor')
    call('bl_set_tool_settings', snap=True, snap_elements=['VERTEX'], snap_target='CLOSEST', auto_key=False)
    call('bl_set_tool_settings')
    call('bl_rescale_scene', factor=0.5, pivot=[0, 0, 0], dry_run=True)
    call('bl_rescale_scene', factor=0.5, pivot=[0, 0, 0])
    call('bl_scene_dependency_report', collection='CoreKit', recursive=True, limit=20)
    call('bl_scene_name_collision_report', kinds=['OBJECT', 'MATERIAL', 'MESH'], limit=20)
    call('bl_scene_scale_audit', tolerance=0.0001, size_range_m=[0.01, 100], limit=20)
    call('bl_scene_transform_audit', far_distance=100, pivot_margin=0.1, limit=20)
    call('bl_scene_unused_report', limit=20)
    call('bl_scene_stats', by_collection=True, top=5)

    call('bl_create_scene', name='CoreEmptyScene')
    call('bl_set_current_scene', name='CoreEmptyScene')
    call('bl_scene_info')
    call('bl_set_current_scene', name='Scene')
    call('bl_delete_scene', name='CoreEmptyScene')
    call('bl_list_scenes')
    call('bl_load_image', filepath=str(root / 'sample.png'), name='CoreSample', fake_user=True)
    call('bl_set_image_path', image='CoreSample', filepath=str(root / 'sample.png'), reload=True, allow_missing=False)
    call('bl_set_fake_user', kind='materials', names=['CoreMaterialB'], fake_user=True)
    call('bl_palette_edit', action='CREATE', palette='CorePalette', colors=[[0.2, 0.4, 0.6], [0.8, 0.3, 0.1]])
    call('bl_palette_edit', action='ADD', palette='CorePalette', colors=[[0.1, 0.7, 0.2]])
    call('bl_palette_edit', action='LIST', palette='CorePalette')
    call('bl_edit_mask', mask='CoreMask', action='ADD_LAYER', layer='CoreLayer')
    call('bl_edit_mask', mask='CoreMask', action='ADD_SPLINE', layer='CoreLayer', primitive='SQUARE',
         center=[0.5, 0.5], size=0.2, cyclic=True, feather=0.05)
    call('bl_edit_mask', mask='CoreMask', action='LIST')
    call('bl_list_exr_layers', file=str(root / 'core-header.exr'), list_limit=10)
    call('bl_map_review_marks', image=str(root / 'core-marks.png'), camera='Camera', color=[1, 0, 0],
         stride=2, crop=str(root / 'core-mark-crop.png'), limit=10)
    call('bl_capture_views', folder=str(root / 'core-views'), objects=['CoreBox'], views=['FRONT'],
         prefix='core', resolution=64, margin=0.1)
    call('bl_text_block', action='WRITE', name='CoreNotes', text='Disposable core tool scenario.\n', mode='REPLACE')
    call('bl_text_block', action='READ', name='CoreNotes', max_chars=1000)
    call('bl_memory_report', top=5)
    call('bl_performance_profile', objects=['CoreBox'], repeats=1, frames={'start': 1, 'end': 2}, top=5)

    # Scope every generated artifact to root. Never replace the supplied base.blend.
    call('bl_save_file', filepath=str(root / 'core-scene.blend'), overwrite=True, repoint_session=True)
    call('bl_file_info')
    call('bl_manage_external_data', action='REPORT', list_all=True, limit=20)
    call('bl_manage_external_data', action='PACK', names=['IMAGE:CoreSample'])
    call('bl_manage_external_data', action='REPORT', list_all=True, limit=20)
    call('bl_append_from_file', filepath=str(root / 'base.blend'), objects=['Cube'], active_collection='CoreKit')
    call('bl_save_file', filepath=str(root / 'library.blend'), copy=True)
    call('bl_list_library_assets', file=str(root / 'library.blend'), kinds=['OBJECT'], limit=10, max_files=1)
    call('bl_open_for_review', filepath=str(root / 'base.blend'), factory_startup=True,
         capture=str(root / 'review.png'), timeout=30, settle=.5)
    call('bl_enable_addon', module='io_scene_gltf2', enable=True, persistent=False)
    call('bl_call_log', summary=True)
    call('bl_error_report', file=str(root / 'core-errors.json'), days=1, include_args=False, overwrite=True)
    call('bl_artifact_inventory', roots=[str(root)], limit=30, max_files=100, hash=False)

    # Cleanup/readback happens before file resets so every dependency above stays usable.
    call('bl_delete_object', object_name='CoreCopy_Renamed', purge_orphans=False)
    call('bl_list_objects', pattern='CoreCopy_Renamed')
    call('bl_delete_collection', collection='CoreKitCopy', delete_objects=True)
    call('bl_list_collections', with_objects=True)
    call('bl_purge_orphans', confirm=True, only=['materials:CoreOrphan'])
    call('bl_file_info')
    call('bl_open_file', filepath=str(root / 'base.blend'), discard_unsaved=True, run_scripts=False)
    call('bl_scene_info')
    call('bl_new_file', discard_unsaved=True, empty=False)
    call('bl_scene_info')
    call('bl_clear_scene', object_type='MESH', purge_orphans=False)
    call('bl_scene_info', detail=True)
