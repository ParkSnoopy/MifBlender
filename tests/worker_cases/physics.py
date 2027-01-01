"""Disposable, bounded scenarios for the four physics packs.

The parent owns real Blender execution. No global bake, fluid stepping, external
inputs, optional add-on installation, or writes outside ``root`` are requested.
``neckline`` and ``radii`` below intentionally use the structures required by
server/add-on implementations: tools/list incorrectly advertises them as strings.
Those MCP failures must stay visible, not be hidden behind run_python/mif_call.
"""


def run(call, root):
    call('bl_status')
    # Small, original fixtures only. Nothing here invokes a simulation or writes
    # a file. Independent names keep a failed tool from destroying later inputs.
    call('run_python', app='blender', code='''
import bpy, math
from mathutils import Vector
sc = bpy.context.scene
sc.frame_start, sc.frame_end = 1, 8
sc.frame_set(1)
sc.unit_settings.system = 'METRIC'
sc.unit_settings.scale_length = 1.0

def mesh(name, verts, faces, edges=()):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, edges, faces)
    me.update()
    ob = bpy.data.objects.new(name, me)
    sc.collection.objects.link(ob)
    uv = me.uv_layers.new(name='UVMap')
    for poly in me.polygons:
        for li in poly.loop_indices:
            co = me.vertices[me.loops[li].vertex_index].co
            uv.data[li].uv = (co.x, co.y)
    return ob

def grid(name, ox, oy, z, n=5, size=1.0):
    vs = [(ox+size*(i/(n-1)-0.5), oy+size*(j/(n-1)-0.5), z)
          for j in range(n) for i in range(n)]
    fs = [(j*n+i, j*n+i+1, (j+1)*n+i+1, (j+1)*n+i)
          for j in range(n-1) for i in range(n-1)]
    return mesh(name, vs, fs)

def tube(name, profile, n=32, cap=False):
    vs = [(r*math.cos(2*math.pi*i/n), r*math.sin(2*math.pi*i/n), z)
          for z,r in profile for i in range(n)]
    fs = [(j*n+i, j*n+(i+1)%n, (j+1)*n+(i+1)%n, (j+1)*n+i)
          for j in range(len(profile)-1) for i in range(n)]
    if cap:
        fs += [tuple(reversed(range(n))), tuple((len(profile)-1)*n+i for i in range(n))]
    return mesh(name, vs, fs)

def cube(name, loc, scale):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    ob = bpy.context.object
    ob.name = name
    for v in ob.data.vertices:
        v.co.x *= scale[0]; v.co.y *= scale[1]; v.co.z *= scale[2]
    return ob

def curve(name, splines, kind='POLY', cyclic=False):
    cu = bpy.data.curves.new(name, 'CURVE')
    cu.dimensions = '3D'
    cu.resolution_u = 12
    for coords in splines:
        sp = cu.splines.new(kind)
        if kind == 'BEZIER':
            sp.bezier_points.add(len(coords)-1)
            for pt, co in zip(sp.bezier_points, coords):
                pt.co = co
                pt.handle_left_type = pt.handle_right_type = 'AUTO'
        else:
            sp.points.add(len(coords)-1)
            for pt, co in zip(sp.points, coords):
                pt.co = (*co, 1)
        sp.use_cyclic_u = cyclic
    ob = bpy.data.objects.new(name, cu)
    sc.collection.objects.link(ob)
    return ob

curve('PF_Path', [[(0,0,5), (1,0,5), (2,0.5,5), (3,0,5)]], 'BEZIER')
curve('PF_Join', [[(0,0,6), (1,0,6)], [(1.2,0,6), (2,0,6)]])
curve('PF_Split', [[(0,0,7), (1,0,7)], [(0,1,7), (1,1,7)]])
curve('PF_Nurbs', [[(0,0,8), (1,1,8), (2,0,8)]], 'NURBS')
curve('PF_SquareA', [[(0,0,9), (2,0,9), (2,2,9), (0,2,9)]], cyclic=True)
curve('PF_SquareB', [[(1,1,9), (3,1,9), (3,3,9), (1,3,9)]], cyclic=True)
grid('PF_Animated', 5, 0, 3)
a = bpy.data.objects['PF_Animated']
m = a.modifiers.new('PF_Twist', 'SIMPLE_DEFORM')
m.deform_method = 'TWIST'
m.deform_axis = 'X'
m.angle = 0.0; m.keyframe_insert('angle', frame=1)
m.angle = 0.4; m.keyframe_insert('angle', frame=3)
sc.frame_set(1)
grid('PF_Panel', 8, 0, 2)
grid('PF_Settle', 10, 0, 2)
grid('PF_BakeCloth', 12, 0, 2)
grid('PF_Pattern', 14, 0, 2)
grid('PF_Trim', 0, 0, 4, n=9, size=2)
grid('PF_Quilt', 16, 0, 2, n=7)
# Two separate 4x4 panels: edge vertices 3,7,11,15 face 16,20,24,28.
vs, fs = [], []
for ox in (18.0, 18.6):
    start = len(vs)
    vs += [(ox+0.4*i/3, 0.6*j/3, 2) for j in range(4) for i in range(4)]
    fs += [tuple(start+v for v in (j*4+i,j*4+i+1,(j+1)*4+i+1,(j+1)*4+i))
           for j in range(3) for i in range(3)]
mesh('PF_Sew', vs, fs)
for name in ('PF_Panel', 'PF_Settle', 'PF_BakeCloth'):
    ob = bpy.data.objects[name]
    vg = ob.vertex_groups.new(name='Pin')
    vg.add([20,21,22,23,24], 1.0, 'REPLACE')
# Rotational body with actual shoulder/neck transition, not a stock human asset.
tube('PF_Body', [(0,0.45),(0.7,0.45),(1.1,0.45),(1.3,0.2),
                 (1.5,0.2),(1.6,0.3),(1.9,0.3),(2.1,0.2)], cap=True)
for name in ('PF_HoodBase', 'PF_Rib', 'PF_Gather', 'PF_Lining'):
    tube(name, [(0.3,0.5),(0.6,0.5),(0.9,0.5),(1.1,0.5)])
# Dense cylinder garment: a sleeve can cut a disc well away from either rim.
tube('PF_SleeveBase', [(i*0.075,0.52) for i in range(21)], n=48)
bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=0.16, depth=1.8,
                                  location=(0.8,0,0.8), rotation=(0,math.pi/2,0))
bpy.context.object.name = 'PF_ArmBody'
cube('PF_Foot', (3,0,0.15), (0.3,0.8,0.3))
cube('PF_Accessory', (0,-0.6,0.8), (0.12,0.12,0.5))
cube('PF_Fracture', (22,0,1), (1,1,1))
cube('PF_Floor', (10,0,0), (8,4,0.2))
cube('PF_RigidA', (10,0,0.36), (0.5,0.5,0.5))
cube('PF_RigidB', (11,0,0.36), (0.5,0.5,0.5))
cube('PF_Soft', (24,0,2), (0.5,0.5,0.5))
# Soft-body springs need interior edge vertices, not only a cube's eight corners.
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.mesh.subdivide(number_cuts=2)
bpy.ops.object.mode_set(mode='OBJECT')
for name,x in [('PF_Hair',26),('PF_HairCopy',28),('PF_Boids',30),
               ('PF_Canvas',32),('PF_Brush',34),('PF_Domain',36),('PF_Flow',36)]:
    cube(name, (x,0,2), (2,2,2) if name=='PF_Domain' else (0.4,0.4,0.4))
result = {'fixture': 'physics', 'frameRange': [1,8]}
''')

    # Legacy curves: verify edits through measured geometry, preserving distinct
    # inputs for joins, separation, NURBS and planar boolean operations.
    call('bl_curve_measure', object='PF_Path', resolution=64)
    call('bl_curve_subdivide', object='PF_Path', cuts=1)
    call('bl_curve_measure', object='PF_Path', resolution=64)
    call('bl_edit_curve_splines', object='PF_Path', reverse=True,
         handle_type='AUTO', side='BOTH')
    call('bl_curve_extend', object='PF_Path', end='END', length=0.2, count=2)
    call('bl_curve_smooth', object='PF_Path', iterations=2, factor=0.25)
    call('bl_curve_resample', object='PF_Path', count=16, spline_type='POLY')
    call('bl_curve_fit_bezier', object='PF_Path', tolerance=0.02, resolution=32)
    call('bl_curve_bend_check', object='PF_Path', min_radius=0.02, resolution=32)
    call('bl_curve_make_segment', object='PF_Join', splines=[0, 1], ends=['END', 'START'])
    call('bl_curve_measure', object='PF_Join')
    call('bl_separate_curve', object='PF_Split', splines=[1], new_name='PF_Separated')
    call('bl_curve_measure', object='PF_Split')
    call('bl_curve_measure', object='PF_Separated')
    call('bl_edit_nurbs', object='PF_Nurbs', order_u=3, endpoint_u=True,
         weights=[1.0, 2.0, 1.0], resolution_u=16)
    call('bl_curve_measure', object='PF_Nurbs', resolution=32)
    call('bl_curve_offset_2d', object='PF_SquareA', distance=0.1,
         join='MITER', new_name='PF_Offset')
    call('bl_curve_boolean_2d', object='PF_SquareA', other='PF_SquareB',
         operation='UNION', new_name='PF_Union')
    call('bl_curve_measure', object='PF_Union')
    call('bl_create_point_cloud', name='PF_Points')
    call('bl_point_cloud_points', object='PF_Points', mode='REPLACE',
         points=[[0,0,3],[0.2,0,3]], radii=[0.05,0.08])
    call('bl_point_cloud_points', object='PF_Points', mode='APPEND',
         points=[[0.4,0,3]], radius=0.1)
    call('bl_point_cloud_points', object='PF_Points', read_limit=8)
    call('bl_create_curves', name='PF_ModernCurves',
         curves=[[[0,0,3],[0,0,3.2],[0.1,0,3.4]]], radius=0.01)
    call('bl_object_info', object_name='PF_ModernCurves')

    # Cache/typography operations run BEFORE any live simulation exists. Three
    # frames and 25 vertices exercise real serialization without a long job.
    call('bl_create_lattice', name='PF_Lattice', resolution=[2,2,2])
    call('bl_edit_lattice', object='PF_Lattice', resolution=[3,3,3],
         interpolation='KEY_LINEAR', use_outside=True, reset=True)
    call('bl_create_text', name='PF_Text', body='Physics sample')
    call('bl_set_text_format', object='PF_Text',
         characters=[{'start':0, 'length':7, 'underline':True}],
         text_boxes=[{'x':0.0,'y':0.0,'width':4.0,'height':2.0}],
         space_character=1.1, space_word=1.1, space_line=1.0)
    call('bl_object_info', object_name='PF_Text')
    call('bl_edit_curve_mapping', scene='VIEW_TRANSFORM', use=True,
         curve={'component':'C', 'points':[[0.0,0.0],[0.5,0.45],[1.0,1.0]]})
    call('bl_edit_curve_mapping', scene='VIEW_TRANSFORM', use=False)
    call('bl_edit_curve_profile', object='PF_Path', use=True,
         points=[[1.0,0.0],[0.5,0.4],[0.0,1.0]])
    call('bl_export_mesh_cache', object='PF_Animated',
         file=str(root / 'physics_animation.pc2'), frame_start=1, frame_end=3,
         overwrite=True, allow_simulation=False, max_seconds=10)
    call('bl_create_grease_pencil', name='PF_EdgeAnimation', layer='Mesh')
    call('bl_gp_from_mesh_animation', object='PF_Animated', target='PF_EdgeAnimation',
         frame_start=1, frame_end=3, edges='ALL', radius=0.01,
         allow_simulation=False, max_seconds=10)
    call('bl_bake_sim_to_shape_keys', object='PF_Animated', frame_start=1,
         frame_end=3, prefix='PF_Frame_', switch_off=True,
         allow_simulation=False, max_seconds=10)
    call('bl_list_shape_keys', object_name='PF_Animated')
    # A locally authored Alembic supplies the cache reader; never fetch a cache.
    call('bl_export_scene', file=str(root / 'physics_local.abc'), objects=['Cube'],
         frame_start=1, frame_end=2, overwrite=True)
    call('bl_set_cache_file', file=str(root / 'physics_local.abc'),
         name='PF_Alembic', override_frame=True, frame=1.0, scale=1.0)
    call('bl_set_cache_file', cache_file='PF_Alembic', frame_offset=0.0,
         velocity_unit='SECOND')

    # Garment construction on simple rotational/rectangular meshes. These are
    # geometric operations, not character assets and not a garment simulation.
    rings = [{'height':0.25}, {'height':0.65}, {'height':1.0}]
    call('bl_loft_garment', body='PF_Body', rings=rings, axis='Z', center=[0,0,0],
         segments=24, ease=0.1, edge_length=0.12, name='PF_Garment')
    call('bl_measure_garment_ease', body='PF_Body', garment='PF_Garment',
         rings=rings, axis='Z', center=[0,0,0], segments=24)
    neck = {'body':'PF_Body', 'center':[0,0], 'neckZ':1.45,
            'angles':16, 'zStep':0.01, 'searchDown':0.4, 'tolerance':0.01}
    call('bl_measure_neckline', body='PF_Body', center=[0,0], neck_z=1.45,
         angles=16, z_step=0.01, search_down=0.4, tolerance=0.01)
    # Manifest says string, while both server/add-on require dict/list. Preserve
    # the functional payload and the resulting native MCP failure for the parent.
    call('bl_build_collar', neckline=neck, segments=16, stand_rows=1,
         fall_rows=2, name='PF_Collar')
    call('bl_attach_sleeve', object='PF_SleeveBase', body='PF_ArmBody',
         limb={'from':[0,0,0.8], 'to':[1.6,0,0.8]},
         rings=[{'at':0.45},{'at':0.75}], ease=0.1,
         armhole_radius=0.19, edge_length=0.1)
    call('bl_attach_hood', object='PF_HoodBase', body='PF_Body', axis='Z',
         center=[0,0,0], rings=[{'height':1.35},{'height':1.65},{'height':1.85}],
         neck={'near':[0,0,1.1]}, ease=0.3, edge_length=0.1,
         crown_lift=0.12)
    call('bl_build_rib', object='PF_Rib', length=0.12,
         loop={'near':[0.5,0,0.3]}, axis=[0,0,-1], rings=2, radius=0.48)
    call('bl_gather_loop', object='PF_Gather', strength=0.1,
         loop={'near':[0.5,0,0.3]}, reach=0.2, apply=True,
         smooth_iterations=1, set_cloth=False)
    call('bl_add_inner_layer', object='PF_Lining', faces='ALL', offset=0.01,
         join='OBJECT', name='PF_Inner')
    call('bl_trim_to_outline', object='PF_Trim',
         radii={'front':0.75,'side':0.8,'back':0.7},
         center=[0,0,4], axis=[0,0,1], keep='INSIDE', relax=1)
    call('bl_quilt_surface', object='PF_Quilt', cell_height=0.25,
         mode='GRID', axis='X', across='Y', cell_width=0.25,
         pinch=0.01, inflation=0.01)
    call('bl_displace_by_rule', object='PF_Pattern', name='PF_SeamDetail',
         rules=[{'type':'SEAM','edges':'BOUNDARY','width':0.3,'depth':0.01}])
    call('bl_retopo_panels', panels=['PF_Pattern'], edge_length=0.25,
         name='PF_Retopo')
    call('bl_build_band', around='PF_Body', z0=0.4, z1=0.5, center=[0,0],
         segments=16, samples=3, offset=0.02, thickness=0.02, name='PF_Band')
    call('bl_build_sole', body='PF_Foot',
         foot={'heel':[3,-0.3,0.1], 'toe':[3,0.3,0.1]},
         ground=0.0, sample_height=0.1, thickness=0.03,
         segments=16, name='PF_Sole')
    call('bl_build_applique', target='Cube', origin=[0,-3,0], direction=[0,1,0],
         outline=[[-0.2,-0.2],[0.2,-0.2],[0.2,0.2],[-0.2,0.2]],
         resolution=0.1, lift=0.01, thickness=0.02, name='PF_Patch')
    call('bl_build_armor_plate', ridge=[[-0.3,1.0],[0,1.1],[0.3,1.0]],
         edge=[[-0.3,0.7],[0,0.6],[0.3,0.7]], center=[0,-1,0.8],
         depth=0.1, columns=6, rows=3, thickness=0.02, name='PF_Plate')
    call('bl_fracture_mesh', object='PF_Fracture', source='POINTS',
         points=[[21.75,0,1],[22.25,0,1]], margin=0.01,
         recursion=0, hide_original=True, collection='PF_Cells')
    call('bl_object_info', object_name='PF_Garment')

    # Tiny cloth runs, isolated from one another. Disable each completed setup
    # before the next frame-stepping operation so unrelated live sims cannot
    # amplify cost or trigger the intentionally strict other-simulation guard.
    call('bl_add_collision', object='PF_Floor', thickness=0.01,
         friction=0.2, damping=0.2)
    call('bl_add_cloth', object='PF_Panel', quality=2, mass=0.3,
         stiffness=5.0, gravity=1.0, self_collision=False, pin_group='Pin')
    call('bl_cloth_intersection_report', object='PF_Panel',
         colliders=['PF_Floor'], self_intersection=True, list_limit=10)
    call('bl_sim_stability_check', objects=['PF_Panel'], list_limit=10)
    call('bl_physics_info', object='PF_Panel')
    call('bl_step_simulation', object='PF_Panel', start=1, end=3,
         max_speed=20.0, max_memory_gb=2.0, max_seconds=10.0, fastest=3)
    call('bl_bake_physics', object='PF_Panel', to_frame=3)
    call('bl_bake_physics', object='PF_Panel', free=True)
    call('bl_physics_info', object='PF_Panel')
    call('run_python', app='blender', code='''
import bpy
for m in bpy.data.objects['PF_Panel'].modifiers:
    if m.type == 'CLOTH': m.show_viewport = m.show_render = False
bpy.context.scene.frame_set(1)
''')
    call('bl_add_cloth', object='PF_Settle', quality=2, gravity=0.0,
         self_collision=False, pin_group='Pin')
    call('bl_cloth_settle', object='PF_Settle', max_frames=3,
         settle_speed=0.01, settle_frames=2, max_seconds=10.0,
         result='SHAPE_KEY', shape_key='PF_Rest', keep_cloth=False)
    call('bl_list_shape_keys', object_name='PF_Settle')
    call('run_python', app='blender', code='''
import bpy
for m in bpy.data.objects['PF_Settle'].modifiers:
    if m.type == 'CLOTH': m.show_viewport = m.show_render = False
bpy.context.scene.frame_set(1)
''')
    call('bl_add_cloth', object='PF_BakeCloth', quality=2, gravity=1.0,
         self_collision=False, pin_group='Pin')
    call('bl_bake_mesh_cache', object='PF_BakeCloth',
         file=str(root / 'physics_cloth.pc2'), frame_start=1, frame_end=3,
         overwrite=True, max_seconds=10.0, allow_simulation=False)
    call('bl_physics_info', object='PF_BakeCloth')
    call('run_python', app='blender', code='''
import bpy
for m in bpy.data.objects['PF_BakeCloth'].modifiers:
    if m.type == 'CLOTH': m.show_viewport = m.show_render = False
bpy.context.scene.frame_set(1)
''')
    call('bl_add_cloth', object='PF_Sew', quality=2, gravity=0.0, self_collision=False)
    call('bl_cloth_sewing', object='PF_Sew', vertices_a=[3,7,11,15],
         vertices_b=[16,20,24,28], pairing='ORDER',
         max_distance=0.25, force_max=0.5)
    call('bl_physics_info', object='PF_Sew')
    call('bl_cloth_sewing', object='PF_Sew', remove=True)
    call('bl_add_accessory_physics', object='PF_Accessory', body='PF_Body',
         cage_density=0.06, margin=0.03, pin_near=[[0,-0.6,1.05]],
         pin_radius=0.12, name='PF_AccessoryCage',
         cloth={'quality':2,'selfCollision':False,'gravity':0.0})
    call('bl_physics_info', object='PF_Accessory')
    call('run_python', app='blender', code='''
import bpy
for ob in bpy.context.scene.objects:
    for m in ob.modifiers:
        if m.type == 'CLOTH': m.show_viewport = m.show_render = False
bpy.context.scene.frame_set(1)
''')

    # Rigid-body rest test is independent of the later rope/ragdoll assemblies.
    call('bl_add_rigid_body', object='PF_Floor', type='PASSIVE', collision_shape='BOX')
    call('bl_add_rigid_body', objects=['PF_RigidA','PF_RigidB'], type='ACTIVE',
         collision_shape='BOX', mass=1.0, margin=0.005,
         linear_damping=0.5, angular_damping=0.5)
    call('bl_set_physics_world', gravity=[0,0,-9.81], use_gravity=True,
         substeps=2, solver_iterations=10, cache_start=1, cache_end=8)
    call('bl_rigid_body_overlap_report', objects=['PF_Floor','PF_RigidA','PF_RigidB'],
         max_pairs=10, list_limit=10)
    call('bl_rigid_body_settle', objects=['PF_RigidA','PF_RigidB'],
         max_frames=4, settle_speed=0.1, settle_frames=2,
         max_seconds=10, apply=False, allow_simulation=False)
    call('bl_add_rigid_body_constraint', object1='PF_RigidA', object2='PF_RigidB',
         name='PF_Joint', type='FIXED', location=[10.5,0,0.36],
         disable_collisions=True)
    call('bl_rope_chain', points=[[40,0,3],[41,0,3]], links=3,
         radius=0.03, mass=0.1, anchor='BOTH', name='PF_Rope')
    call('bl_create_armature', name='PF_RagdollRig', bones=[
        {'name':'Root','head':[44,0,2],'tail':[44,0,2.5]},
        {'name':'Tip','head':[44,0,2.5],'tail':[44.2,0,3],
         'parent':'Root','connect':True}])
    call('bl_ragdoll_from_armature', armature='PF_RagdollRig',
         bones=['Root','Tip'], total_mass=1.0, name='PF_Ragdoll')
    call('bl_sim_stability_check', objects=['PF_RigidA','PF_RigidB'], list_limit=10)
    call('bl_set_physics_world', enabled=False)

    # Configuration-only families: no subsequent frame stepping, especially
    # after creation of the fluid domain (modular cache, never REPLAY or bake).
    call('bl_add_soft_body', object='PF_Soft', mass=0.5, use_goal=True,
         goal_default=1.0, self_collision=False)
    call('bl_add_particles', object='PF_Hair', type='HAIR', count=4,
         hair_length=0.1, child_count=0, system_name='PF_HairSystem')
    call('bl_list_particles', object='PF_Hair', limit=8)
    call('bl_set_particles', object='PF_Hair', system='PF_HairSystem',
         count=6, hair_length=0.12, seed=7)
    call('bl_list_particles', object='PF_Hair', limit=8)
    call('bl_particle_hair_connect', object='PF_Hair', system='PF_HairSystem', connect=False)
    call('bl_particle_hair_connect', object='PF_Hair', system='PF_HairSystem', connect=True)
    call('bl_copy_particle_systems', object='PF_Hair', targets=['PF_HairCopy'],
         independent_settings=True, replace=False)
    call('bl_list_particles', object='PF_HairCopy', limit=8)
    call('bl_add_particles', object='PF_Boids', type='EMITTER', count=4,
         physics_type='BOIDS', frame_start=1.0, frame_end=2.0,
         lifetime=4.0, system_name='PF_Flock')
    call('bl_set_boids', object='PF_Boids', system='PF_Flock',
         rules=[{'type':'SEPARATE'},{'type':'FLOCK'}],
         ruleset_type='FUZZY', rule_fuzzy=0.5)
    call('bl_create_force_field', name='PF_Wind', type='WIND',
         location=[50,0,0], strength=0.1, max_distance=0.5)
    call('bl_set_force_field', object='PF_Wind', type='WIND',
         strength=0.2, min_distance=0.1, max_distance=1.0)
    call('bl_physics_info', object='PF_Wind')
    call('bl_set_force_field', object='PF_Wind', remove=True)
    call('bl_add_dynamic_paint', object='PF_Canvas', type='CANVAS',
         surface_type='PAINT', surface_format='VERTEX', frame_start=1, frame_end=3)
    call('bl_add_dynamic_paint', object='PF_Brush', type='BRUSH',
         paint_color=[0.2,0.4,0.6], paint_alpha=0.5, paint_source='VOLUME')
    call('bl_add_fluid', object='PF_Domain', type='DOMAIN', domain_type='GAS',
         resolution_max=8, cache_start=1, cache_end=3, cache_type='MODULAR',
         cache_directory=str(root / 'physics_fluid_cache'))
    call('bl_add_fluid', object='PF_Flow', type='FLOW', flow_type='SMOKE',
         flow_behavior='GEOMETRY', use_inflow=False)
    call('bl_fluid_domain_report', object='PF_Domain', min_cells=2.0, list_limit=10)
    call('bl_sim_cache_report', objects=['PF_Panel','PF_BakeCloth','PF_Domain'],
         list_limit=20)
    call('bl_physics_info', limit=30)
