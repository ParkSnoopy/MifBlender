"""Disposable material, image, UV and node-graph workflows for the native sweep.

The harness records each MCP failure; subsequent independent workflows still run.
All disk outputs are below root. Bakes are deliberately tiny, in-process, and do
not change Cycles device preferences. Real evaluation belongs to the parent.
"""


def run(call, root):
    def fixture(code):
        return call('run_python', app='blender', code=code)

    call('bl_status')
    # Small deterministic originals; separate fixtures keep destructive edits away
    # from the cube used by the material/image/bake workflows.
    fixture('''import bpy
from mathutils import Vector
cube = bpy.data.objects['Cube']
for name in ('MatCopy', 'BakeLow', 'BakeHigh', 'ModifierProbe', 'ScatterSeed'):
    ob = bpy.data.objects.new(name, cube.data.copy())
    bpy.context.collection.objects.link(ob)
    ob.location = (8, 0, 0) if name == 'ScatterSeed' else (0, 0, 0)
    ob.hide_render = name in ('MatCopy', 'BakeHigh', 'ModifierProbe', 'ScatterSeed')
bpy.data.objects['BakeHigh'].scale = (1.01, 1.01, 1.01)
# Three disconnected UV squares, deliberately unequal positions: align/distribute
# and tile tools have real islands rather than an empty selection.
me = bpy.data.meshes.new('UVPanelsMesh')
verts = [(x + dx, y, 0) for dx in (-2, 0, 2) for x, y in ((-.4, -.4), (.4, -.4), (.4, .4), (-.4, .4))]
me.from_pydata(verts, [], [(i, i+1, i+2, i+3) for i in (0, 4, 8)])
ob = bpy.data.objects.new('UVPanels', me)
bpy.context.collection.objects.link(ob)
uv = me.uv_layers.new(name='CaseUV')
for face in me.polygons:
    for j, li in enumerate(face.loop_indices):
        x, y = ((0,0),(1,0),(1,1),(0,1))[j]
        uv.data[li].uv = (.05 + .3*face.index + .2*x, .1 + .1*face.index + .2*y)
source = bpy.data.objects.new('UVSource', me.copy())
bpy.context.collection.objects.link(source)
for v in source.data.vertices:
    v.co.z = .15
# A 2x2 quad grid is suitable for straighten and pinned relaxation.
me = bpy.data.meshes.new('UVGridMesh')
me.from_pydata([(x/2, y/2, 0) for y in range(3) for x in range(3)], [],
              [(y*3+x, y*3+x+1, y*3+x+4, y*3+x+3) for y in range(2) for x in range(2)])
ob = bpy.data.objects.new('UVGrid', me)
bpy.context.collection.objects.link(ob)
uv = me.uv_layers.new(name='CaseUV')
for loop in me.loops:
    co = me.vertices[loop.vertex_index].co
    uv.data[loop.index].uv = (.1 + .7*co.x + .05*co.y, .1 + .7*co.y)
# Two symmetric, separate faces: mirrored UV copying has an actual counterpart.
me = bpy.data.meshes.new('MirrorPanelsMesh')
me.from_pydata([(-2,0,0),(-1,0,0),(-1,1,0),(-2,1,0),(1,0,0),(2,0,0),(2,1,0),(1,1,0)], [],
              [(0,1,2,3),(4,5,6,7)])
ob = bpy.data.objects.new('MirrorPanels', me)
bpy.context.collection.objects.link(ob)
uv = me.uv_layers.new(name='CaseUV')
for face in me.polygons:
    for j, li in enumerate(face.loop_indices):
        uv.data[li].uv = ((.1,.1),(.4,.1),(.4,.4),(.1,.4))[j]
# A loose profile for spin, and a modest tube for organic seams.
me = bpy.data.meshes.new('SpinProfileMesh')
me.from_pydata([(1,0,0),(1,0,.5)], [(0,1)], [])
ob = bpy.data.objects.new('SpinProfile', me)
bpy.context.collection.objects.link(ob)
bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=.3, depth=2, location=(5,0,0))
bpy.context.object.name = 'OrganicTube'
result = {'fixtures': ['UVPanels', 'UVGrid', 'MirrorPanels', 'SpinProfile', 'OrganicTube']}
''')

    # Material creation, slot assignment and inspection, including a per-face edit
    # followed by nearest-face transfer onto the identical copy.
    call('bl_create_material', name='CaseSurface', base_color=[.18, .35, .55, 1], roughness=.6)
    call('bl_create_material', name='CaseAccent', base_color=[.7, .15, .04, 1], metallic=.1)
    call('bl_set_material_slots', object='Cube', slots=['CaseSurface', 'CaseAccent'], allow_resize=True)
    call('bl_assign_material_to_faces', object='Cube', faces=[0, 1], slot=1)
    call('bl_set_material_properties', material='CaseSurface', roughness=.42, clearcoat=.15,
         viewport_color=[.18, .35, .55, 1])
    call('bl_set_material_settings', material='CaseSurface', surface_render_method='DITHERED',
         backface_culling=True, pass_index=3)
    call('bl_list_materials', name_contains='Case', limit=30)
    call('bl_material_users', material='CaseSurface')
    call('bl_transfer_face_materials', source='Cube', target='MatCopy', max_distance=.1)
    call('bl_describe_material', material='CaseSurface', nodes=True, links=True)
    call('bl_create_material', name='CaseVolume')
    call('bl_set_material_volume', material='CaseVolume', density=.02, density_attribute='density',
         color=[.7, .8, .9], surface='disconnect')
    call('bl_describe_material', material='CaseVolume', nodes=True, links=True)

    call('bl_uv_unwrap', object_name='Cube', method='SMART', uv_layer='CaseUV', island_margin=.04)
    call('bl_set_material_texture', material='CaseSurface', input='base_color', file=str(root / 'sample.png'),
         uv_map='CaseUV', node_name='CasePhoto')
    call('bl_add_procedural_texture', material='CaseSurface', type='noise', node_name='CaseNoise',
         input='roughness', space='Object', settings={'Scale': 1})
    call('bl_add_group_node', group='material:CaseSurface', type='ShaderNodeValToRGB', name='CaseRamp')
    call('bl_set_color_ramp', material='CaseSurface', node='CaseRamp', interpolation='LINEAR',
         stops=[{'position': .3, 'color': [.05, .05, .05, 1]},
                {'position': .7, 'color': [.8, .8, .8, 1]}])
    call('bl_set_vertex_color_by_rule', object='Cube', rule='height', name='CaseHeight', make_active=True)

    # Image editing starts with an original tiny canvas; save/reload/resize are
    # ordered so disk-backed operations never see an unsaved generated image.
    call('bl_create_image', name='CaseCanvas', width=64, height=64, color=[.2, .4, .6, 1], alpha=True)
    call('bl_paint_texture', image='CaseCanvas', object_name='Cube', uv_map='CaseUV', layers=[
        {'fill': {'color': [.15, .25, .4, 1]}},
        {'fill': {'color': [.9, .2, .1, 1]}, 'mask': {'uvBox': [.15, .15, .65, .65]}, 'opacity': .75}])
    call('bl_image_stats', image='CaseCanvas', pixels=[[0, 0], [32, 32]], tiling=True)
    call('bl_save_image', image='CaseCanvas', filepath=str(root / 'case_basecolor.png'), format='PNG',
         overwrite=True, repoint=True)
    call('bl_reload_image', image='CaseCanvas', discard_unsaved=True)
    call('bl_resize_image', image='CaseCanvas', width=32, height=32,
         filepath=str(root / 'case_small.png'), overwrite=True)
    call('bl_set_image_properties', image='CaseCanvas', alpha_mode='STRAIGHT', fake_user=True,
         display_aspect=[1, 1], view_as_render=False)
    call('bl_image_adjust', image='CaseCanvas', image_name='CaseAdjusted',
         levels={'gamma': 1.1}, hsv={'saturation': .8}, blur=.5)
    call('bl_image_transform', image='CaseAdjusted', image_name='CaseTurned', rotate=90, flip_x=True)
    call('bl_image_make_seamless', image='CaseTurned', image_name='CaseSeamless', method='OFFSET_BLEND', blend=.5)
    call('bl_image_palette', image='CaseSeamless', count=3, sample=256, palette='CasePalette')
    call('bl_derive_image_map', image='CaseCanvas', kind='NORMAL', name='CaseNormal', strength=.2,
         filepath=str(root / 'case_normal.png'))
    call('bl_fix_normal_map', image='CaseNormal', output_path=str(root / 'case_normal_fixed.png'))
    call('bl_channel_pack_image', name='CaseORM', width=32, height=32,
         channels={'R': 1.0, 'G': {'image': 'CaseCanvas', 'channel': 'R'}, 'B': 0.0, 'A': 1.0},
         filepath=str(root / 'case_orm.png'), overwrite=True)
    call('bl_import_pbr_texture_set', material='CaseAccent', folder=str(root), include=['baseColor'])
    call('bl_create_udim_image', name='CaseUDIM', tiles={'1001': str(root / 'sample.png')},
         filepath=str(root / 'case_tile.<UDIM>.png'), overwrite=True)
    call('bl_image_set_tiles', image='CaseUDIM',
         add=[{'tile': 1002, 'width': 32, 'height': 32, 'color': [.3, .6, .2, 1], 'label': 'Original green'}])
    call('bl_image_set_tiles', image='CaseUDIM', labels={'1001': 'Original sample'}, remove=[1002])
    call('bl_list_images', limit=40)
    call('bl_project_image_decal', object_name='Cube', image='CaseCanvas', origin=[0, 0, 3],
         direction=[0, 0, -1], size=[2, 2], max_depth=5, uv_map='CaseDecal',
         mask_attribute='CaseDecalMask', material='CaseSurface', wire=True)
    call('bl_regions_from_texture', object='MatCopy', image='CaseCanvas',
         colors=[[.15, .25, .4], [.9, .2, .1]], materials=['CaseSurface', 'CaseAccent'], iterations=2)

    # UV workflows: clone/rename/remove a layer, edit deterministic islands,
    # demonstrate tile movement and wrapping, then audit the final packed layer.
    call('bl_set_uv_layer', object='UVPanels', layer='CaseUV', duplicate='CaseUVBackup')
    call('bl_set_uv_layer', object='UVPanels', layer='CaseUVBackup', rename='CaseUVSpare')
    call('bl_set_uv_layer', object='UVPanels', layer='CaseUV', active=True)
    call('bl_set_uv_layer', object='UVPanels', layer='CaseUVSpare', remove=True)
    call('bl_transfer_by_uv', object='UVPanels', source='UVSource', uv_map='CaseUV', source_uv_map='CaseUV')
    call('bl_uv_align', object='UVPanels', uv_layer='CaseUV', faces=[0, 1, 2],
         align='CENTER_V', distribute='U', gap=.05)
    call('bl_uv_transform_islands', object='UVPanels', uv_layer='CaseUV', faces=[0], translate=[1, 0])
    call('bl_uv_out_of_bounds', object='UVPanels', uv_layer='CaseUV')
    call('bl_uv_out_of_bounds', object='UVPanels', uv_layer='CaseUV', wrap=True)
    call('bl_uv_udim_tiles', object='UVPanels', uv_layer='CaseUV', assign=[{'tile': 1002, 'faces': [1]}])
    call('bl_uv_udim_tiles', object='UVPanels', uv_layer='CaseUV', assign=[{'tile': 1001, 'faces': [1]}])
    call('bl_uv_snap_to_pixels', object='UVPanels', texture_size=[64, 64], whole=True, uv_layer='CaseUV')
    call('bl_uv_mirror_islands', object='MirrorPanels', uv_layer='CaseUV', axis='X', direction='POSITIVE', offset=[1, 0])
    call('bl_uv_overlap_report', object='MirrorPanels', uv_layer='CaseUV')
    call('bl_uv_straighten_islands', object='UVGrid', faces=[0, 1, 2, 3], mode='RECTIFY', uv_layer='CaseUV')
    call('bl_uv_move_vertices', object='UVGrid', uv_layer='CaseUV', select={'vertices': [4]}, translate=[.02, .03])
    call('bl_uv_pin_islands', object='UVGrid', vertices=[0, 2, 6, 8], action='PIN', uv_layer='CaseUV')
    call('bl_uv_relax', object='UVGrid', uv_layer='CaseUV', iterations=5, pin_boundary=True)
    call('bl_uv_pin_islands', object='UVGrid', action='CLEAR', uv_layer='CaseUV')
    call('bl_uv_stretch_attribute', object='UVGrid', measure='ANGLE', attribute='CaseUVStretch', uv_layer='CaseUV')
    # tools/list calls this unannotated parameter a string; the server forwards it
    # unchanged and the real addon requires a number or pair. Use the real API.
    call('bl_uv_set_texel_density', object='UVPanels', texture_size=64, target=16, unit='PX_PER_M', uv_layer='CaseUV')
    # No pack_timeout: that option launches another Blender, forbidden here.
    call('bl_uv_pack', object='UVPanels', uv_layer='CaseUV', margin=.04, equalize_by_area=True)
    call('bl_uv_overlap_report', object='UVPanels', uv_layer='CaseUV')
    call('bl_export_uv_layout', object='UVPanels', layer='CaseUV', file=str(root / 'case_uv.png'), size=64, overwrite=True)
    call('bl_unwrap_organic', object='OrganicTube', preset='tube', axis='Z', rays=False, views=8, compare=False,
         method='ANGLE', uv_layer='CaseOrganicUV')

    # Complete, connected geometry group; API-created names are deterministic in
    # the fresh factory file. No relying on {} stub replies to construct fixtures.
    call('bl_create_node_group', name='CaseGeometry', type='GeometryNodeTree', with_group_io=True)
    call('bl_add_group_interface', group='CaseGeometry', name='UnusedAmount', socket_type='NodeSocketFloat',
         in_out='INPUT', default=.25, min=0, max=1)
    call('bl_add_group_node', group='CaseGeometry', type='GeometryNodeTransform', name='CaseTransform')
    call('bl_link_group_nodes', group='CaseGeometry', from_node='Group Input', from_socket='Geometry',
         to_node='CaseTransform', to_socket='Geometry')
    call('bl_link_group_nodes', group='CaseGeometry', from_node='CaseTransform', from_socket='Geometry',
         to_node='Group Output', to_socket='Geometry')
    call('bl_set_node_property', group='CaseGeometry', node='CaseTransform', inputs={'Translation': [0, 0, .1]})
    call('bl_assign_node_group', object='MatCopy', group='CaseGeometry', modifier_name='CaseGeo', inputs={'UnusedAmount': .5})
    call('bl_list_group_nodes', group='CaseGeometry', values=True, spec=True)
    call('bl_inspect_node_output', object='MatCopy', modifier='CaseGeo', node='CaseTransform', socket='Geometry', sample=8)
    call('bl_node_group_input_usage', groups=['CaseGeometry'])
    call('bl_node_graph_cost', object='MatCopy', modifier='CaseGeo', repeat=1)
    call('bl_group_nodes', group='CaseGeometry', nodes=['CaseTransform'], mode='FRAME', label='Original transform')
    call('bl_add_group_node', group='CaseGeometry', type='ShaderNodeValue', name='CaseUnusedValue')
    call('bl_remove_node', group='CaseGeometry', node='CaseUnusedValue')
    call('bl_arrange_nodes', group='CaseGeometry', gap=[80, 40])
    call('bl_node_tree_cleanup', tree='CaseGeometry', dry_run=True, remove_unreachable=True)
    call('bl_node_tree_cleanup', tree='CaseGeometry', dry_run=False, remove_unreachable=True)
    # The literal minimal graph is also a reproducible export-independent fixture.
    spec = {'treeType': 'GeometryNodeTree',
            'interface': [{'name': 'Geometry', 'inOut': 'INPUT', 'socketType': 'NodeSocketGeometry'},
                          {'name': 'Geometry', 'inOut': 'OUTPUT', 'socketType': 'NodeSocketGeometry'}],
            'nodes': [{'name': 'In', 'type': 'NodeGroupInput'}, {'name': 'Out', 'type': 'NodeGroupOutput'}],
            'links': [['In', 0, 'Out', 0]]}
    call('bl_build_node_graph', group='CaseGraphA', spec=spec)
    call('bl_build_node_graph', group='CaseGraphB', spec=spec)
    call('bl_diff_node_graphs', a='CaseGraphA', b='CaseGraphB', include_layout=False)
    call('bl_create_node_group', name='CaseNodeTool', tool={'modes': ['OBJECT'], 'types': ['MESH']})
    call('bl_link_group_nodes', group='CaseNodeTool', from_node='Group Input', from_socket='Geometry',
         to_node='Group Output', to_socket='Geometry')
    call('bl_run_node_tool', object='ModifierProbe', tool='CaseNodeTool', mode='OBJECT')
    # A real bundle signature mismatch, not an empty sync on a graph with no bundles.
    fixture('''import bpy
ng = bpy.data.node_groups.new('CaseBundle', 'GeometryNodeTree')
a = ng.nodes.new('NodeCombineBundle')
a.name = 'CaseCombine'
a.bundle_items.new('FLOAT', 'Amount')
b = ng.nodes.new('NodeSeparateBundle')
b.name = 'CaseSeparate'
ng.links.new(a.outputs['Bundle'], b.inputs['Bundle'])
result = {'group': ng.name, 'sourceItems': len(a.bundle_items), 'targetItems': len(b.bundle_items)}
''')
    call('bl_sync_node_signature', group='CaseBundle', nodes=['CaseSeparate'], dry_run=True)
    call('bl_sync_node_signature', group='CaseBundle', nodes=['CaseSeparate'])
    fixture('''import bpy
ob = bpy.data.objects['ModifierProbe']
m = ob.modifiers.new('CaseTriangulate', 'TRIANGULATE')
mat = bpy.data.materials.new('CaseLegacyDiffuse')
mat.use_nodes = True
nt = mat.node_tree
nt.nodes.clear()
a = nt.nodes.new('ShaderNodeBsdfDiffuse')
a.inputs['Color'].default_value = (.2,.3,.4,1)
b = nt.nodes.new('ShaderNodeOutputMaterial')
nt.links.new(a.outputs[0], b.inputs['Surface'])
result = {'modifier': m.name, 'material': mat.name}
''')
    call('bl_modifier_to_geometry_nodes', object='ModifierProbe', modifiers=['CaseTriangulate'],
         group_name='CaseConverted', modifier_name='CaseConvertedModifier')
    call('bl_material_to_principled', material='CaseLegacyDiffuse', dry_run=True)
    call('bl_material_to_principled', material='CaseLegacyDiffuse', keep_old=False)
    call('bl_scatter_on_surface', surface='UVGrid', instance='ScatterSeed', density=2, seed=7,
         scale=[.05, .1], keep_surface=True, realize=True, modifier_name='CaseScatter')
    call('bl_list_node_groups', limit=40)

    # Legacy texture/mesh data round-trip, attributes and small geometry builders.
    call('bl_create_texture', name='CaseLegacyNoise', type='CLOUDS', settings={'noise_scale': .25})
    fixture('''import bpy
ob = bpy.data.objects['BakeLow']
m = ob.modifiers.new('CaseDisplace', 'DISPLACE')
m.texture = bpy.data.textures['CaseLegacyNoise']
m.strength = .01
result = {'modifier': m.name}
''')
    call('bl_bake_modifier_texture', object='BakeLow', modifier='CaseDisplace', target='COLOR_ATTRIBUTE', name='CaseDisplaceColor')
    call('bl_set_mesh_attribute', object='UVGrid', action='CREATE', name='CaseWeight', data_type='FLOAT', domain='POINT', value=.5)
    call('bl_set_mesh_attribute', object='UVGrid', action='READ', name='CaseWeight', sample=9)
    call('bl_read_mesh_data', object='UVGrid', file=str(root / 'case_mesh.json'), evaluated=False, uvs=True, overwrite=True)
    call('bl_set_mesh_vertices', object='UVGrid', file=str(root / 'case_mesh.json'))
    call('bl_spin_mesh', object='SpinProfile', edges=[0], axis=[0, 0, 1], center=[0, 0, 0], angle=1.5707963267948966, steps=4)
    call('bl_create_point_cloud', name='CasePoints', location=[6, 0, 0])
    call('bl_mesh_from_outline', name='CaseSlab', outline=[[0, 0], [1, 0], [1, 1], [0, 1]], height=.1, edge_length=.5)
    call('bl_build_stairs', name='CaseStairs', steps=3, rise=1, run=2, width=2, collision=False, hardware=False, location=[10, 0, 0])
    call('bl_build_railing', name='CaseRailing', points=[[0, 0, 0], [1, 0, 0]], post_spacing=50,
         infill='none', collision=False, hardware=False, location=[10, 3, 0])
    call('bl_build_sign', name='CaseSign', width=100, height=50, mount='wall', collision=False, location=[10, 5, 0])
    call('bl_build_road', name='CaseRoad', points=[[0, 0, 0], [0, 5, 0], [1, 10, 0]], width=3,
         closed=False, smoothing=False, shoulder={'type': 'grass', 'width': .5}, curbs=False, barriers=False, markings=False,
         dressing=False, decals=False, collision=False, lods=False, design_speed=10)
    call('bl_road_report', road='CaseRoad')
    call('bl_build_decal', pattern='hazard', name='CaseHazard', location=[0, 0, 1.01],
         normal=[0, 0, 1], size=[.5, .5], resolution=64, stripes=4)
    call('bl_spray_text_art', text='CASE', name='CaseSpray', size=[128, 64], margin=4,
         outline_width=1, highlight_width=1, overspray_spread=2, nozzle_samples=2,
         color_path=str(root / 'case_spray.png'), reveal_path=str(root / 'case_reveal.png'), overwrite=True)
    call('bl_wood_material', object='CaseSlab', name='CaseWood', species='OAK', bump=.001, seed=7)
    call('bl_build_lod_chain', object='OrganicTube', ratios=[.5], min_sides=3)

    # Bake prerequisites are explicit, not inherited from an earlier texture edit.
    call('bl_create_material', name='CaseBakeMaterial', base_color=[.3, .5, .2, 1], metallic=0, roughness=.4)
    call('bl_set_material_slots', object='BakeLow', slots=['CaseBakeMaterial'], allow_resize=True)
    call('bl_uv_unwrap', object_name='BakeLow', method='SMART', uv_layer='CaseBakeUV', island_margin=.05)
    call('bl_bake_texture', object='BakeLow', type='ROUGHNESS', width=32, height=32,
         image_name='CaseRoughBake', uv_layer='CaseBakeUV', filepath=str(root / 'case_roughness.png'),
         samples=1, margin=2, device='CPU')
    call('bl_bake_gradient_mask', object='BakeLow', start=[0, 0, -1], end=[0, 0, 1], space='OBJECT',
         mode='LINEAR', target='IMAGE', image_name='CaseGradient', width=32, height=32, uv_layer='CaseBakeUV')
    call('bl_bake_texture_to_vertex_color', object='BakeLow', image='CaseGradient', color_attribute='CaseGradientColor',
         data_type='FLOAT_COLOR', domain='CORNER', uv_layer='CaseBakeUV')
    call('bl_bake_dilate_margin', image='CaseGradient', object='BakeLow', pixels=2, uv_layer='CaseBakeUV')
    call('bl_bake_denoise_image', image='CaseGradient', image_name='CaseDenoised', prefilter='FAST')
    call('bl_bake_mip_chain', image='CaseGradient', levels=3, image_name='CaseMip_{level}')
    call('bl_bake_hidden_face_map', body='Cube', garments=['BakeHigh'], uv_map='CaseUV', resolution=32,
         max_distance=.1, gray_band=1, margin=1, output_path=str(root / 'case_hidden.png'), overwrite=True)
    call('bl_recipe_detail_bake', object='BakeLow', detail='BakeHigh', types=['NORMAL'],
         folder=str(root / 'detail'), width=32, height=32, samples=1, margin=2, uv_layer='CaseBakeUV',
         cage_distance=.1, max_ray_distance=.2, out_of_process=False,
         checks={'minDetailPercent': 0, 'maxMissPercent': 5,
                                       'maxBlackPercent': 5, 'maxMeanTiltDeg': 20})
    call('bl_bake_worn_metal', object='BakeLow', folder=str(root / 'worn'), size=64, samples=1,
         margin=2, uv_layer='CaseBakeUV', material='CaseWorn', assign=False, overwrite=True)
    call('bl_compose_maps', maps={'baseColor': str(root / 'case_basecolor.png')},
         layers=[{'type': 'noise', 'scale': 4, 'octaves': 1, 'amount': .2, 'color': [.2, .15, .1]}],
         out_folder=str(root / 'composed'), overwrite=True, seed=7)
    call('bl_normal_map_convention', materials=['CaseSurface', 'CaseAccent', 'CaseWorn'])

    # Compositor graph construction requires no scene render. Image operations use
    # only a 32px scratch image, never a heavy render of the generated kit pieces.
    call('bl_set_compositing', enabled=True, use_compositing=True, use_sequencer=False,
         with_default_nodes=True, device='CPU')
    fixture('''import bpy
sc = bpy.context.scene
sc.render.engine = 'CYCLES'
vl = bpy.context.view_layer
vl.use_pass_diffuse_direct = True
vl.use_pass_diffuse_indirect = True
vl.use_pass_diffuse_color = True
result = {'diffusePassesEnabled': True}
''')
    call('bl_build_pass_composite', passes=['DIFFUSE'], denoise='NONE')
    call('bl_compositor_recipe', recipe='glare', measure=False)
    call('bl_compositor_info', limit=40)
    call('bl_create_node_group', name='CaseImagePass', type='CompositorNodeTree', with_group_io=False)
    call('bl_add_group_interface', group='CaseImagePass', name='Image', socket_type='NodeSocketColor', in_out='INPUT')
    call('bl_add_group_interface', group='CaseImagePass', name='Image', socket_type='NodeSocketColor', in_out='OUTPUT')
    call('bl_add_group_node', group='CaseImagePass', type='NodeGroupInput', name='CaseImageIn')
    call('bl_add_group_node', group='CaseImagePass', type='NodeGroupOutput', name='CaseImageOut')
    call('bl_add_group_node', group='CaseImagePass', type='CompositorNodeInvert', name='CaseInvert')
    call('bl_link_group_nodes', group='CaseImagePass', from_node='CaseImageIn', from_socket='Image', to_node='CaseInvert', to_socket='Color')
    call('bl_link_group_nodes', group='CaseImagePass', from_node='CaseInvert', from_socket='Color', to_node='CaseImageOut', to_socket='Image')
    call('bl_comp_apply_to_image', image='CaseCanvas', group='CaseImagePass', image_name='CaseComposited', image_input='Image', output='Image')
    call('bl_image_stats', image='CaseComposited')
