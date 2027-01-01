"""Disposable, offline-authorable mesh pack sweep (no external assets or services).

Each topology-changing case owns its input, so one refusal cannot invalidate
later indices. Explicit edge lists make grid indices independent of bpy operators.
The harness, not this module, records MCP failures. No success is inferred from
an empty reply. Print fixtures use metres at unit scale 1 (40 mm = 0.04 BU).
"""


def run(call, root):
    call('bl_status')
    serial = 0

    def name(label):
        nonlocal serial
        serial += 1
        return 'WorkerMesh_%03d_%s' % (serial, label)

    def cube(label, size=2.0, location=(0, 0, 0)):
        n = name(label)
        call('bl_create_primitive', kind='cube', name=n, size=size,
             location=list(location))
        return n

    def mesh(label, vertices, faces, edges=None):
        n = name(label)
        call('bl_create_mesh', name=n, vertices=vertices, faces=faces,
             edges=edges or [], recalc_normals=True)
        return n

    def grid(label, nx=4, ny=4, step=0.5):
        vertices = [[x * step, y * step, 0] for y in range(ny + 1)
                    for x in range(nx + 1)]
        edges = [[y * (nx + 1) + x, y * (nx + 1) + x + 1]
                 for y in range(ny + 1) for x in range(nx)]
        edges += [[y * (nx + 1) + x, (y + 1) * (nx + 1) + x]
                  for y in range(ny) for x in range(nx + 1)]
        faces = [[y * (nx + 1) + x, y * (nx + 1) + x + 1,
                  (y + 1) * (nx + 1) + x + 1, (y + 1) * (nx + 1) + x]
                 for y in range(ny) for x in range(nx)]
        return mesh(label, vertices, faces, edges)

    def quad(label):
        return mesh(label, [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]],
                    [[0, 1, 2, 3]], [[0, 1], [1, 2], [2, 3], [3, 0]])

    def quality(n):
        call('bl_mesh_stats', object=n, components=True, attribute_stats=True)
        call('bl_mesh_quality', object=n, game_ready=True)

    # Modeling: an actual modifier lifecycle, including measured evaluated data.
    n = cube('Modifier')
    call('bl_add_modifier', object_name=n, type='BEVEL', modifier='WorkerBevel',
         settings={'width': 0.04, 'segments': 2})
    call('bl_list_modifiers', object_name=n, rna=True)
    call('bl_set_modifier', object_name=n, modifier='WorkerBevel',
         settings={'width': 0.025})
    call('bl_modifier_cost', object=n, repeat=1)
    call('bl_mesh_stats', object=n, evaluated=True)
    call('bl_apply_modifier', object_name=n, modifier='WorkerBevel')
    call('bl_add_modifier', object_name=n, type='TRIANGULATE', modifier='WorkerTemp')
    call('bl_remove_modifier', object_name=n, modifier='WorkerTemp')
    call('bl_transform_objects', objects=[n], translation=[0.25, 0, 0],
         pivot=[0, 0, 0], rotation=[0, 0, 0.1])
    call('bl_apply_transform', object_name=n, location=False, rotation=True, scale=True)
    call('bl_set_origin', object_name=n, mode='GEOMETRY')
    call('bl_set_shading', object=n, smooth=False)
    quality(n)

    a, b = cube('Boolean'), cube('Cutter', size=1.2, location=(0.8, 0, 0))
    call('bl_boolean_op', target=a, cutter=b, operation='difference',
         delete_cutter=False, cleanup=True)
    quality(a)
    call('bl_mesh_distance', object=a, target=b, evaluated=True, limit=16)
    call('bl_objects_overlap', a=a, b=b, max_samples=32)
    call('bl_mesh_crossing_report', a=a, b=b, max_pairs=16, max_samples=32)
    call('bl_closest_point_on_mesh', object=a, point=[3, 0, 0])
    call('bl_ray_cast', origin=[0, 0, 4], direction=[0, 0, -1], object=a, distance=10)
    call('bl_mesh_sections', object=a, heights=[-0.5, 0, 0.5], axis='Z', space='LOCAL')
    call('bl_create_collision_hull', object=a, name=name('Hull'), max_vertices=32)
    call('bl_convex_decompose', object=cube('Decompose'), max_hulls=2, max_vertices=32)

    a, b = cube('JoinA'), cube('JoinB', location=(3, 0, 0))
    call('bl_join_objects', target=a, objects=[b])
    call('bl_separate_mesh', object=a, mode='LOOSE')
    # The original object's name remains usable regardless of the separated names.
    quality(a)

    c = name('Curve')
    call('bl_create_curve', name=c, points=[[0, 0, 0], [0.5, 0, 0.5], [1, 0, 1]],
         spline_type='POLY', bevel_depth=0.02, bevel_resolution=1)
    call('bl_set_curve', object=c, bevel_depth=0.03, resolution_u=4, fill_mode='FULL')
    call('bl_convert_object', object=c, target='MESH', keep_original=False)
    quality(c)
    text = name('Text')
    call('bl_create_text', name=text, body='Mesh test', size=0.25, extrude=0.01)
    call('bl_set_text', object=text, body='Mesh OK', size=0.3, align='CENTER')
    call('bl_create_empty', name=name('Marker'), display_type='PLAIN_AXES', display_size=0.2)

    skin = mesh('Skin', [[0, 0, 0], [0, 0, 0.5], [0.25, 0, 0.8]], [],
                [[0, 1], [1, 2]])
    call('bl_add_modifier', object_name=skin, type='SKIN', modifier='WorkerSkin')
    # radius is exposed as a string by this tools/list; scale is the typed route.
    call('bl_set_skin_vertices', object=skin, all=True, scale=0.2)
    call('bl_set_skin_vertices', object=skin, vertices=[0], root=True)
    call('bl_mesh_stats', object=skin, evaluated=True)

    # Original procedural shapes only; low complexity, no baking or card renders.
    builds = [
        ('bl_build_downspout', {'height': 1.0, 'straps': False}),
        ('bl_build_dumpster', {'ribs': 2, 'fill': 0.0, 'casters': False}),
        ('bl_build_kit_piece', {'kind': 'floor', 'length': 1.0, 'width': 1.0,
                                'collision': False, 'bevel_segments': 1}),
        ('bl_build_lathe', {'profile': [[0.2, 0], [0.3, 0.4], [0.15, 0.7]],
                            'segments': 12, 'caps': True}),
        ('bl_build_plant', {'kind': 'grass', 'seed': 7, 'count': 8,
                            'height': 20.0, 'width': 25.0}),
        ('bl_build_prop', {'kind': 'crate', 'seed': 7, 'wear': 0.0, 'collision': False}),
        ('bl_build_rock', {'seed': 7, 'triangles': 500, 'collision': False, 'output': 'geometry'}),
        ('bl_build_trash_bag', {'seed': 7, 'segments': 16, 'rings': 12, 'pleats': 4}),
        ('bl_build_tree', {'seed': 7, 'levels': 1, 'leaf_count': 12, 'collision': False}),
        ('bl_build_tube', {'radius': 0.03, 'points': [[0, 0, 0], [0.5, 0, 0.3], [1, 0, 0]],
                           'sides': 8, 'caps': True}),
        ('bl_build_vehicle_body', {'bottom': [[-1, 0.2], [1, 0.2]],
                                   'belt': [[-1, 0.7], [1, 0.7]],
                                   'half_width': [[-1, 0.4], [1, 0.4]],
                                   'stations': 8, 'section_points': 11}),
        ('bl_build_wall_fixture', {'kind': 'box', 'conduit_length': 0.0}),
    ]
    for index, (tool, kwargs) in enumerate(builds):
        built = name(tool[3:])
        call(tool, name=built, location=[10 + index * 5, 0, 0], **kwargs)
        quality(built)

    # Read-only selection on a pristine symmetric cube with a real vertex group.
    n = cube('Select')
    call('run_python', app='blender', code=(
        "obj = bpy.data.objects[%r]\n"
        "group = obj.vertex_groups.new(name='WorkerHalf')\n"
        "group.add([v.index for v in obj.data.vertices if v.co.x < 0], 1.0, 'REPLACE')\n"
        "obj.update_tag()\n" % n))
    call('bl_select_by_vertex_group', object=n, group='WorkerHalf', domain='VERT')
    call('bl_select_boundary_loop', object=n, faces=[0])
    call('bl_select_grow_shrink', object=n, indices=[0], domain='FACE', steps=1)
    call('bl_select_linked', object=n, indices=[0], domain='VERT')
    call('bl_select_mirror', object=n, indices=[0], domain='VERT', axis='X', tolerance=0.0001)
    call('bl_select_random', object=n, domain='FACE', ratio=0.5, seed=7)
    call('bl_select_shortest_path', object=n, start=0, end=7, metric='LENGTH')
    call('bl_select_similar', object=n, indices=[0], compare='AREA', domain='FACE', threshold=0.01)
    call('bl_select_edges', object_name=n, selector={'allEdges': True}, max_reported=32)
    call('bl_select_faces', object=n, axis='Z', angle=10.0, limit=16)
    call('bl_face_info', object=n, indices=[0], with_faces=True)
    call('bl_vertex_info', object=n, indices=[0, 1, 2], group='WorkerHalf')
    call('bl_hide_mesh_elements', object=n, indices=[0], domain='FACE', action='HIDE')
    call('bl_hide_mesh_elements', object=n, action='REVEAL')
    call('bl_duplicate_mesh_elements', object=n, indices=[0], domain='FACE', offset=[0, 0, 3])
    call('bl_sort_mesh_elements', object=n, by='AXIS', domain='VERT', axis='X')
    quality(n)

    # Independent edits with known indices, followed by topology/quality reads.
    n = cube('Bevel')
    call('bl_bevel_edges', object_name=n, selector={'allEdges': True}, offset=0.03,
         segments=2, preserve_x=False, finish=True)
    quality(n)
    n = cube('Bisect')
    call('bl_bisect_plane', object=n, plane_co=[0, 0, 0], plane_no=[1, 0, 0],
         clear_inner=True, fill=True)
    quality(n)
    n = cube('Inset')
    call('bl_inset_faces', object=n, faces=[0], thickness=0.1, depth=0.02)
    quality(n)
    n = quad('Extrude')
    call('bl_extrude_mesh', object=n, indices=[0], elements='FACES', offset=[0, 0, 0.25])
    quality(n)
    n = quad('Skirt')
    call('bl_extrude_skirt', object_name=n, selector={'boundaryOnly': True},
         depth_uu=0.2, preserve_x=False, direction='down')
    quality(n)
    n = quad('Fold')
    call('bl_fold_boundary_under', object=n, thickness=0.02, depth=0.05)
    quality(n)
    n = quad('Subdivide')
    call('bl_subdivide_mesh', object=n, all=True, cuts=2)
    call('bl_transform_selection', object_name=n, component_type='VERTEX', indices=[0],
         operation='TRANSLATE', vector=[0, 0, 0.1], space='LOCAL')
    call('bl_clean_mesh', object_name=n, merge_distance=0.00001, remove_loose=True,
         recalc_normals=True, validate=True)
    quality(n)
    n = cube('Delete')
    call('bl_delete_mesh_elements', object=n, elements='FACES', indices=[0])
    quality(n)
    n = grid('Dissolve', nx=2, ny=1)
    # Horizontal edges: 0..3; vertical edges: 4,5,6. Edge 5 is internal.
    call('bl_dissolve_mesh_elements', object=n, elements='EDGES', indices=[5])
    quality(n)
    n = quad('Knife')
    call('bl_knife_cut', object=n, vertex_pairs=[[0, 2]], space='LOCAL')
    quality(n)
    n = grid('Rip', nx=2, ny=1)
    call('bl_rip_edges', object=n, edges=[5], fill=False)
    quality(n)
    n = grid('Slide', nx=2, ny=1)
    call('bl_slide_edges', object=n, edges=[5], factor=0.2, clamp=True)
    quality(n)
    n = grid('LoopCut', nx=2, ny=2)
    call('bl_loop_cut', object=n, edge=0, count=1, slide=0.0)
    quality(n)
    # A closed inner square, each edge shared by the centre and an outer quad.
    # CARVE needs two faces per edge; the single-quad boundary is not suitable.
    n = mesh('Offset', [[-0.5, -0.5, 0], [0.5, -0.5, 0],
                        [0.5, 0.5, 0], [-0.5, 0.5, 0],
                        [-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]],
             [[0, 1, 2, 3], [4, 5, 1, 0], [5, 6, 2, 1],
              [6, 7, 3, 2], [7, 4, 0, 3]],
             [[0, 1], [1, 2], [2, 3], [3, 0]])
    call('bl_offset_edges', object=n, edges=[0, 1, 2, 3], distance=0.1, side_face=0)
    quality(n)
    n = quad('Relax')
    call('bl_relax_loop', object=n, vertices=[0, 1, 2, 3], mode='RELAX', iterations=2)
    call('bl_circularize', object=n, loop=[0, 1, 2, 3], radius=1.0, regularize=True)
    quality(n)
    n = mesh('Fill', [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]], [],
             [[0, 1], [1, 2], [2, 3], [3, 0]])
    call('bl_fill_mesh_loop', object=n, vertices=[0, 1, 2, 3], mode='NGON')
    quality(n)
    n = mesh('Merge', [[0, 0, 0], [0.000001, 0, 0], [1, 0, 0], [0, 1, 0]],
             [[0, 2, 3]], [[0, 1]])
    call('bl_merge_vertices', object=n, vertices=[0, 1], distance=0.0001)
    quality(n)
    n = mesh('Bridge', [[-1, -1, z] for z in (0, 1)] +
             [[1, -1, z] for z in (0, 1)] + [[1, 1, z] for z in (0, 1)] +
             [[-1, 1, z] for z in (0, 1)], [[0, 2, 4, 6], [1, 7, 5, 3]],
             [[0, 2], [2, 4], [4, 6], [6, 0], [1, 3], [3, 5], [5, 7], [7, 1]])
    call('bl_join_boundary_loops', object=n, loop_a={'vertex': 0}, loop_b={'vertex': 1},
         mode='BRIDGE', cuts=0)
    quality(n)

    surface = quad('Surface')
    n = mesh('RetopoPatch', [[-0.5, -0.5, 0.01]], [])
    call('bl_add_quads_on_surface', object=n, target=surface,
         quads=[[[-0.5, -0.5, 0.1], [0.5, -0.5, 0.1],
                 [0.5, 0.5, 0.1], [-0.5, 0.5, 0.1]]], snap='FACE_NEAREST', offset=0.01)
    quality(n)
    n = quad('Snap')
    call('bl_transform_selection', object_name=n, component_type='VERTEX', indices=[0, 1, 2, 3],
         vector=[0, 0, 0.1])
    call('bl_snap_to_surface', object=n, target=surface, mode='NEAREST', offset=0.01)
    quality(n)
    n = grid('Eyelet', nx=16, ny=16, step=0.05)
    call('bl_cut_eyelets', object=n, at=[[0.4, 0.4, 0]], shape='RING',
         inner_radius=0.1, ring_width=0.05, min_boundary=4)
    quality(n)
    n = quad('Project')
    cutter = mesh('ProjectOutline', [[-0.4, -0.4, 1], [0.4, -0.4, 1],
                                    [0.4, 0.4, 1], [-0.4, 0.4, 1]], [],
                  [[0, 1], [1, 2], [2, 3], [3, 0]])
    call('bl_knife_project', object=n, cutter=cutter, direction=[0, 0, -1], cut_through=True)
    quality(n)
    left, right = quad('JoinLeft'), quad('JoinRight')
    call('bl_transform_objects', objects=[left], translation=[-1, 0, 0])
    call('bl_transform_objects', objects=[right], translation=[1, 0, 0])
    call('bl_join_step', object=left, other=right, line=[[0, -0.9, 0], [0, 0.9, 0]],
         samples=5, offset=0.01, tolerance=0.01)

    # UV/color prerequisites deliberately isolated from material/bake scenarios.
    n = grid('UV', nx=2, ny=1)
    call('run_python', app='blender', code=(
        "obj = bpy.data.objects[%r]\n"
        "uv = obj.data.uv_layers.new(name='WorkerUV')\n"
        "for face in obj.data.polygons:\n"
        "    for li in face.loop_indices:\n"
        "        co = obj.data.vertices[obj.data.loops[li].vertex_index].co\n"
        "        uv.data[li].uv = (co.x, co.y)\n"
        "obj.data.update()\n" % n))
    call('bl_mark_seams', object=n, selector={'boundaryOnly': True}, value=True)
    call('bl_uv_info', object_name=n, layer='WorkerUV', islands=True)
    call('bl_uv_stitch', object=n, mode='WELD', uv_layer='WorkerUV')
    call('bl_set_vertex_color', object=n, name='WorkerColor', domain='CORNER',
         data_type='BYTE_COLOR', color=[0.2, 0.6, 0.8, 1.0])
    call('bl_vertex_info', object=n, indices=[0], color='WorkerColor')
    call('bl_island_ids_attribute', object=n, attribute='WorkerIslands', domain='FACE')
    call('bl_mesh_measure_attribute', object=n, metric='FACE_AREA', attribute='WorkerArea')
    call('bl_select_by_attribute', object=n, attribute='WorkerArea', min=0.01, domain='FACE')
    call('bl_remove_mesh_attributes', object=n, names=['WorkerIslands', 'WorkerArea', 'WorkerColor'])
    call('bl_set_texture_space', object=n, auto=False, location=[0.5, 0.25, 0], size=[0.5, 0.25, 1])
    quality(n)

    # Additional edit operators: fresh inputs avoid stale topology numbers.
    n = mesh('Triangles', [[0, 0, 0], [2, 0, 0], [1.5, 1, 0], [0, 1, 0]],
             [[0, 1, 2], [0, 2, 3]], [[0, 2]])
    call('bl_rotate_edges', object=n, edges=[0])
    call('bl_beautify_faces', object=n, faces=[0, 1], method='AREA')
    quality(n)
    n = cube('VertexBevel')
    call('bl_bevel_vertices', object=n, vertices=[0], offset=0.05, segments=1)
    quality(n)
    n = quad('Poke')
    call('bl_poke_faces', object=n, faces=[0], offset=0.05, center_mode='MEAN')
    quality(n)
    n = grid('Planar')
    call('bl_randomize_vertices', object=n, amount=0.01, seed=7, space='LOCAL')
    call('bl_make_faces_planar', object=n, iterations=3, factor=1.0)
    call('bl_flatten_vertices', object=n, normal=[0, 0, 1], factor=1.0)
    call('bl_snap_vertices_to_grid', object=n, step=0.25, space='LOCAL', axes=['X', 'Y', 'Z'])
    quality(n)
    n = quad('VertexSlide')
    call('bl_slide_vertices', object=n, targets=[[0, 1]], factor=0.25)
    quality(n)
    n = cube('Details')
    call('bl_fasteners', object=n, line=[[-0.5, -0.5, 1], [0.5, -0.5, 1]],
         count=3, size=0.04, kind='RIVET', segments=8, join=False)
    call('bl_hard_surface_detail', object=n,
         grooves={'faces': [0], 'width': 0.03, 'depth': 0.02}, finish=True)
    quality(n)
    n = quad('Deck')
    call('bl_collision_cap', surfaces=[n], floor=-0.3, cell=0.25, max_cells=256,
         inset=0.05, drop=0.02, name=name('Cap'))
    n = grid('LoftRegion', nx=4, ny=6, step=0.1)
    call('bl_loft_strip_on_surface', reference=n, faces=list(range(24)), tip=0,
         row_spacing=0.1, columns=3, offset=0.002, name=name('Strip'))
    n = grid('Redirect', nx=3, ny=6)
    # 21 horizontal edges, then four vertical edges per row. Ring at y=1.
    call('bl_retopo_redirect', object=n, mode='REDUCE', edges=[29, 30, 31, 32],
         toward=[0.75, 3, 0], to=1, rows=2)
    quality(n)
    n = name('RegionSphere')
    call('bl_create_primitive', kind='icosphere', name=n, subdivisions=2, radius=1.0)
    # Two hemispherical material regions give retopology a real shared border.
    call('run_python', app='blender', code=(
        "obj = bpy.data.objects[%r]\n"
        "for label in ('WorkerRegionLower', 'WorkerRegionUpper'):\n"
        "    obj.data.materials.append(bpy.data.materials.new(label))\n"
        "for face in obj.data.polygons:\n"
        "    face.material_index = int(face.center.z > 0)\n"
        "obj.data.update()\n" % n))
    call('bl_retopo_regions', object=n, target_faces=80, band_rings=1,
         relax_iterations=1, split=False, name=name('Regions'))
    # Face crossing fixture: two intersecting quads in one mesh (not a no-op).
    n = mesh('Intersect', [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0],
                           [0, -1, -1], [0, 1, -1], [0, 1, 1], [0, -1, 1]],
             [[0, 1, 2, 3], [4, 5, 6, 7]])
    call('bl_mesh_intersect', object=n, mode='SELF', separate='NONE', solver='EXACT')
    quality(n)
    a, b = quad('DiffA'), quad('DiffB')
    call('bl_transform_selection', object_name=b, component_type='VERTEX', indices=[0], vector=[0, 0, 0.1])
    call('bl_mesh_diff', object=a, other=b, space='LOCAL', limit=16)
    # Interior cube fully enclosed by an outer cube, joined without boolean removal.
    a, b = cube('Outer'), cube('Interior', size=0.5)
    call('bl_join_objects', target=a, objects=[b])
    call('bl_remove_interior_faces', object=a, rays=16, samples=3, limit=16)
    quality(a)
    n = name('Hem')
    call('bl_create_primitive', kind='circle', name=n, vertices=32, radius=0.5, fill_type='NGON')
    call('bl_hem_fold_report', object=n, loop={'vertex': 0}, window=0.2,
         kind='STRAIGHT', evaluated=False)

    # Printing: mm-based operations on separate small, closed fixtures.
    call('bl_set_scene_units', system='METRIC', scale_length=1.0, length_unit='MILLIMETERS')
    n = cube('PrintScale', size=0.04)
    call('bl_print_scale', object=n, fit_mm={'x': 30.0}, uniform=True)
    call('bl_print_overhangs', object=n, angle=45.0, build_direction='+Z', list_limit=16)
    call('bl_print_orient', object=n, candidates=8, keep=2, apply=True)
    call('bl_print_wall_thickness', object=n, min_mm=1.2, list_limit=16)
    quality(n)
    n = cube('PrintShell', size=0.04)
    call('bl_print_shell', object=n, wall_mm=2.0)
    call('bl_print_wall_thickness', object=n, min_mm=1.2, list_limit=16)
    quality(n)
    n = cube('PrintMount', size=0.04)
    call('bl_print_shell', object=n, wall_mm=2.0)
    call('bl_print_mounts', object=n, posts=[{'atMm': [0, 0, 0], 'direction': '+Z',
                                            'outerMm': 6.0, 'holeMm': 2.5,
                                            'embedMm': 1.0}])
    quality(n)
    n = cube('PrintOpening', size=0.04)
    call('bl_print_openings', object=n, plane={'pointMm': [0, 0, 8], 'normal': '+Z'},
         fit='slide', part_name=name('Lid'))
    quality(n)
    n = cube('PrintSplit', size=0.04)
    call('bl_print_split', object=n, build_volume_mm=[25.0, 60.0, 60.0], margin_mm=1.0,
         pins=False, keep_original=True)
    moving, fixed = cube('Moving', size=0.01), cube('Fixed', size=0.01, location=(0.03, 0, 0))
    call('bl_print_motion', parts=[{'object': moving, 'range': [0, 30], 'steps': 4,
                                    'slide': {'direction': '+X'}}],
         others=[fixed], fit='slide')
    call('bl_mesh_stats', object=moving)
    # root intentionally unused: this group needs no disk output or input assets.
