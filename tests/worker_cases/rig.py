"""Disposable rigging, controls and sculpt workflows for the native worker sweep.

Only the parent executes these calls in Blender. Offline invocation deliberately
works with a call returning {}: no tool is hidden behind a successful reply.
Rigify is session-only (the tools guard preferences); no add-on is installed.
The MetaHuman-only hand tool gets a missing LOCAL normal map to test its explicit
refusal, not a downloaded proprietary body. All other shapes are original.
"""


def run(call, root):
    import json

    call('bl_status')
    call('run_python', app='blender', code='''
import bpy, math
from mathutils import Vector
if bpy.context.object and bpy.context.object.mode != 'OBJECT':
    bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.object.select_all(action='DESELECT')

def mesh(name, verts, edges=(), faces=()):
    data = bpy.data.meshes.new(name + 'Data')
    data.from_pydata(verts, edges, faces)
    data.update()
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    return obj

def armature(name):
    data = bpy.data.armatures.new(name + 'Data')
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    prev = None
    for n, h, t in [('root',(0,0,0),(0,0,0.25)),
                     ('upper.L',(0,0,0.25),(0,0.15,1)),
                     ('lower.L',(0,0.15,1),(0,0,1.75)),
                     ('end.L',(0,0,1.75),(0,0,2))]:
        b = data.edit_bones.new(n)
        b.head, b.tail = h, t
        b.parent = prev
        if prev: b.use_connect = True
        prev = b
    bpy.ops.object.mode_set(mode='OBJECT')
    obj.select_set(False)
    return obj
rig = armature('RigCase')
armature('RigEditCase')
armature('RigMetaCase')
verts = [(x,y,z) for z in (0.25,0.75,1.25,1.75)
         for x,y in ((-0.2,-0.2),(0.2,-0.2),(0.2,0.2),(-0.2,0.2))]
faces = [(3,2,1,0), (12,13,14,15)]
faces += [(4*r+j,4*r+(j+1)%4,4*(r+1)+(j+1)%4,4*(r+1)+j)
          for r in range(3) for j in range(4)]
body = mesh('RigSkinCase', verts, faces=faces)
for name, ids in [('upper.L',list(range(8))),('lower.L',list(range(8,16)))]:
    body.vertex_groups.new(name=name).add(ids,1.0,'REPLACE')
# A genuinely empty vertex for repair, and a diagnostic off-sum vertex.
body.vertex_groups['upper.L'].remove([4])
body.vertex_groups['lower.L'].add([8],0.4,'REPLACE')
mod = body.modifiers.new('SkinArmature','ARMATURE'); mod.object = rig
for name, factor in [('RigGarmentCase',1.12),('RigCageCase',1.05),('RigInnerCase',0.95)]:
    obj = mesh(name, [(x*factor,y*factor,z) for x,y,z in verts], faces=faces)
    for g in body.vertex_groups:
        ng = obj.vertex_groups.new(name=g.name)
        ng.add(list(range(16)),0.5,'REPLACE')
    m = obj.modifiers.new('SkinArmature','ARMATURE'); m.object = rig
    obj.vertex_groups.new(name='Region').add(list(range(16)),1.0,'REPLACE')
# A dedicated dense sleeve/body pair keeps fitting independent of the garment
# reshaping tests below. Interior body rings lie well away from the open cuffs;
# outward winding and shared smooth weights give the pose checker real coverage.
for name, radius, capped in [('RigOutfitBodyCase',0.2,True),
                             ('RigOutfitGarmentCase',0.22,False)]:
    ov=[(radius*math.cos(i*math.tau/16),radius*math.sin(i*math.tau/16),
         0.25+1.5*r/12) for r in range(13) for i in range(16)]
    of=[(16*r+i,16*r+(i+1)%16,16*(r+1)+(i+1)%16,16*(r+1)+i)
        for r in range(12) for i in range(16)]
    if capped:
        of += [tuple(reversed(range(16))),tuple(range(192,208))]
    obj=mesh(name,ov,faces=of)
    groups=[obj.vertex_groups.new(name=n) for n in ('upper.L','lower.L')]
    for v in obj.data.vertices:
        lower=max(0.0,min(1.0,(v.co.z-0.75)/0.5))
        for g,w in zip(groups,(1.0-lower,lower)):
            if w: g.add([v.index],w,'REPLACE')
    m=obj.modifiers.new('SkinArmature','ARMATURE'); m.object=rig
# Pose animation exercises small bounded frame sampling, no simulations.
for frame, angle in ((1,0),(3,0.15),(5,0)):
    pb = rig.pose.bones['upper.L']; pb.rotation_mode='XYZ'
    pb.rotation_euler.x = angle
    pb.keyframe_insert(data_path='rotation_euler',frame=frame)
bpy.context.scene.frame_set(1)
# Independent shape-key mesh, untouched by garment topology edits.
keyobj = mesh('RigKeysCase', verts, faces=faces)
keyobj.shape_key_add(name='Basis')
k = keyobj.shape_key_add(name='Smile')
for p in k.data:
    if p.co.z > 1: p.co.y -= 0.04
k.value = 0.5
mesh('RigKeyTargetCase', verts, faces=faces)
for name in ('CycleA','CycleB','CycleC'):
    obj = mesh(name, [(-0.1,0,0),(0.1,0,0),(0,0,0.2)], faces=[(0,1,2)])
    for fr, z in ((1,0),(3,0.1),(5,0)):
        obj.location.z=z; obj.keyframe_insert(data_path='location',frame=fr)
for name in ('RigSculptCase','RigRemeshCase','RigMultiCase','RigPlateCase','RigCellCase'):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16,ring_count=8,radius=0.5,location=(3,0,1))
    obj=bpy.context.object; obj.name=name
    vg=obj.vertex_groups.new(name='MaskRegion')
    vg.add([v.index for v in obj.data.vertices if v.co.z>0],1.0,'REPLACE')
    obj.select_set(False)
# A regular quad grid has whole interior loops for Set Flow.
gridverts=[(x*0.1,y*0.1,0.02*math.sin(x)) for y in range(5) for x in range(5)]
gridfaces=[(y*5+x,y*5+x+1,(y+1)*5+x+1,(y+1)*5+x) for y in range(4) for x in range(4)]
mesh('RigGridCase',gridverts,faces=gridfaces)
mesh('RigPanelCase',gridverts,faces=gridfaces)
# Skin modifier edge skeleton for the native armature-from-Skin operator.
sk = mesh('RigSkinEdgesCase',[(0,0,0),(0,0,0.5),(0,0.1,1)],edges=[(0,1),(1,2)])
sk.modifiers.new('Skin','SKIN')
bpy.context.view_layer.objects.active=sk; sk.select_set(True)
bpy.context.view_layer.update()
if sk.data.skin_vertices:
    sk.data.skin_vertices[0].data[0].use_root=True
    for v in sk.data.skin_vertices[0].data: v.radius=(0.05,0.05)
sk.select_set(False)
cu=bpy.data.curves.new('RigCurveData','CURVE'); cu.dimensions='3D'
s=cu.splines.new('POLY'); s.points.add(3)
for p,co in zip(s.points,[(0,0,0,1),(0.1,0,0.5,1),(0,0,1,1),(0,0,1.5,1)]): p.co=co
obj=bpy.data.objects.new('RigCurveCase',cu); bpy.context.collection.objects.link(obj)
''')
    # Keep optional datablock families separate so one fixture cannot hide the rest.
    call('run_python', app='blender', code='''
import bpy
body=bpy.data.objects['RigSkinCase']
# Original short hair curves, supported by the assigned Blender 5.3 build.
hair=bpy.data.hair_curves.new('RigHairData'); hair.add_curves([3,3])
for p,co in zip(hair.points,[(-0.1,-0.2,0.5),(-0.1,-0.3,0.6),(-0.1,-0.35,0.7),
                              (0.1,-0.2,0.5),(0.1,-0.3,0.6),(0.1,-0.35,0.7)]): p.position=co
obj=bpy.data.objects.new('RigHairCase',hair); bpy.context.collection.objects.link(obj)
hair.surface=body
''')
    call('run_python', app='blender', code='''
import bpy
# Small Grease Pencil drawing; no UI operator or external resource.
gp=bpy.data.grease_pencils.new('RigGPData')
gpo=bpy.data.objects.new('RigGPCase',gp); bpy.context.collection.objects.link(gpo)
layer=gp.layers.new('Lines',set_active=True); drawing=layer.frames.new(1).drawing
drawing.add_strokes([3])
for p,co in zip(drawing.strokes[0].points,[(0,0,0),(0.1,0,0.1),(0.2,0,0)]):
    p.position=co; p.radius=0.01; p.opacity=1
''')
    call('run_python', app='blender', code='''
import bpy, math
# A synthetic eye socket annulus facing -Y, and an elliptical eye disc.
def mesh(name, verts, faces):
    data=bpy.data.meshes.new(name+'Data'); data.from_pydata(verts,[],faces); data.update()
    obj=bpy.data.objects.new(name,data); bpy.context.collection.objects.link(obj)
    return obj
v=[]
for radius, depth in ((0.2,-0.01),(0.24,0.02),(0.3,0)):
    v.extend([(radius*math.cos(i*math.tau/16),depth,radius*math.sin(i*math.tau/16)) for i in range(16)])
f=[(r*16+i,(r+1)*16+i,(r+1)*16+(i+1)%16,r*16+(i+1)%16) for r in range(2) for i in range(16)]
mesh('RigEyeHeadCase',v,faces=f)
mesh('RigEyeDiscCase',[(0.2*math.cos(i*math.tau/16),-0.02,0.2*math.sin(i*math.tau/16)) for i in range(16)],faces=[tuple(range(16))])
bpy.context.scene.frame_set(1)
result={'fixtures':'rig, weighted shell, shape keys, sculpture, curves, GP, particles, eye ring'}
''')

    # Weight diagnostics -> local repair -> report the resulting skin.
    call('bl_rig_audit', object='RigCase', list_limit=12)
    call('bl_rig_skeleton_profile', object='RigCase', list_limit=12)
    call('bl_rig_weight_report', object='RigSkinCase', armature='RigCase', mirror=True)
    call('bl_rig_weight_repair', object='RigSkinCase', armature='RigCase', method='DIFFUSE', max_influences=2)
    call('bl_paint_weights', object='RigSkinCase', group='upper.L',
         path=[[0.2,-0.2,0.5],[0.2,-0.2,0.75]], radius=0.3,
         weight=0.8, strength=0.3, mode='MIX', auto_normalize=True)
    call('bl_weights_smooth', object='RigSkinCase', armature='RigCase', iterations=1, factor=0.2)
    call('bl_limit_weights', object='RigSkinCase', armature='RigCase', capsules={'upper.L':0.4,'lower.L':0.4})
    call('bl_normalize_weights', object_name='RigSkinCase', max_influences=2, normalize=True)
    call('bl_rig_weight_report', object='RigSkinCase', armature='RigCase', max_influences=2)
    call('bl_deformation_stretch', object='RigSkinCase', frames=[1,3,5], worst=5, area=True)
    call('bl_rig_deform_test', object='RigCase', bones=['lower.L'],
         meshes=['RigSkinCase'], angle_deg=10, axes=['X'], list_limit=8)
    call('bl_create_pose_asset', object='RigCase', asset='RigCasePose', all=True,
         description='Original small test-chain pose; in-file asset only')
    call('bl_apply_pose_asset', object='RigCase', asset='RigCasePose', blend=0.5)
    call('bl_rig_clear_pose', object='RigCase', all=True, channels=['location','rotation','scale'])
    call('bl_copy_animation', source='CycleA', targets=['CycleB'], copy=True, frame_offset=1)
    call('bl_anim_cycle_offset', objects=['CycleA','CycleB','CycleC'], step=1, add_cycles=True)

    # Independent surface fitting, all geometry from the fixture.
    mask = json.dumps({'band': {'zFrom':0.2, 'zTo':1.8}, 'falloff':0.1})
    call('bl_fit_mesh', object='RigCageCase', target='RigSkinCase', mode='RIGID',
         iterations=3, samples=16, dry_run=True)
    call('bl_blend_weights', object='RigGarmentCase', source='RigSkinCase',
         mask=mask, smooth=1, max_influences=2, normalize=True)
    call('bl_garment_reshape', object='RigGarmentCase', body='RigSkinCase',
         mask=mask, mode='pull', target=0.01, keep=0.5, smooth=1, reach=0.3)
    call('bl_wrap_to_target', object='RigCageCase', target='RigSkinCase',
         wrap_method='NEAREST_SURFACEPOINT', offset=0.02, smooth_iterations=1, dry_run=True)
    call('bl_points_inside', object='RigGarmentCase', points=[[0,0,1],[2,2,2]], limit=5)
    call('bl_top_coverage', garment='RigGarmentCase', body='RigSkinCase', reach=0.3, limit=5)
    call('bl_pose_coverage', garment='RigGarmentCase', body='RigSkinCase', frames=[1,3], reach=0.3, limit=5)
    call('bl_push_out_for_poses', garment='RigGarmentCase', body='RigSkinCase',
         frames=[1,3], margin=0.005, max_push=0.03, passes=1, dry_run=True)
    call('bl_clear_envelope', object='RigGarmentCase', envelope='RigSkinCase',
         center=[0,0,1], margin=0.005, max_push=0.03, dry_run=True)
    call('bl_roblox_fit_cage', garment='RigGarmentCase', cage='RigCageCase',
         inner_cage='RigInnerCase', margin=0.005, reach=0.3, smooth_iterations=1, dry_run=True)
    call('mif_help', tool='bl_recipe_fit_outfit')
    call('bl_recipe_fit_outfit', garment='RigOutfitGarmentCase', body='RigOutfitBodyCase',
         armature='RigCase', output='RigFittedCase', method='WRAP', ease=0.02,
         poses=[{'name':'small_bend','frame':3}], smooth=1, passes=1,
         hide_covered=False, keep_on_refusal=False)
    # Original weighted finger tubes: four samples at each measured joint.
    call('run_python', app='blender', code='''
import bpy
bpy.ops.object.armature_add(enter_editmode=True)
arm = bpy.context.object
arm.name = 'TestHandRig'
bones = arm.data.edit_bones
bones[0].name = 'hand_l'
bones[0].tail = (0,.08,0)
verts, faces, weights = [], [], {}
for k, digit in enumerate(('thumb', 'index', 'middle', 'ring', 'pinky')):
    x = (k-2)*.03
    for j in range(2 if k == 0 else 1, 4):
        y = .1 + (j-1)*.03
        bone = bones.new(f'{digit}_0{j}_l')
        bone.head, bone.tail = (x,y,0), (x,y+.03,0)
        start = len(verts)
        weights[bone.name] = list(range(start, start+8))
        for h in (y,y+.03):
            verts.extend((x+dx,h,z) for dx,z in ((.012,0),(0,.01),(-.012,0),(0,-.01)))
        for i in range(4):
            a, b = start+i, start+(i+1)%4
            faces.append((a,b,b+4,a+4))
bpy.ops.object.mode_set(mode='OBJECT')
mesh = bpy.data.meshes.new('Digits')
mesh.from_pydata(verts, [], faces)
hand = bpy.data.objects.new('TestHand', mesh)
bpy.context.collection.objects.link(hand)
hand.modifiers.new('Skin', 'ARMATURE').object = arm
for name, ids in weights.items():
    hand.vertex_groups.new(name=name).add(ids, 1, 'REPLACE')
''')
    call('bl_refine_hands', object='TestHand', armature='TestHandRig',
         sides=['l'], relief=0, dry_run=True)
    call('run_python', app='blender', code='''
import bpy
bpy.ops.object.select_all(action='DESELECT')
bpy.ops.mesh.primitive_plane_add(size=0.2,location=(8,0,0))
obj=bpy.context.object; obj.name='RigEmitterCase'
bpy.ops.object.particle_system_add()
ps=obj.particle_systems[-1].settings
ps.count=4; ps.frame_start=1; ps.frame_end=1; ps.lifetime=10; ps.normal_factor=0
bpy.context.scene.frame_set(2)
''')
    call('bl_particles_to_mesh', object='RigEmitterCase', new_name='RigParticlePointsCase',
         states=['UNBORN','ALIVE','DEAD'], attributes=True)
    call('run_python', app='blender', code='''
import bpy
obj=bpy.data.objects.get('RigEmitterCase')
if obj:
    bpy.context.view_layer.objects.active=obj
    obj.select_set(True)
    for ps in list(obj.particle_systems): bpy.ops.object.particle_system_remove()
    obj.select_set(False)
bpy.context.scene.frame_set(1)
''')
    call('bl_build_body', preset='slim', height=1.6, subdivisions=0,
         create_armature=False, bind=False, name='RigBuiltBodyCase', location=[6,0,0])

    # Shape key splits are tested before baking/removing the original keys.
    call('bl_shape_key_delta_report', object='RigKeysCase')
    call('bl_shape_key_split_sides', object='RigKeysCase', key='Smile',
         axis='X', blend=0.02, remove_original=False)
    call('bl_set_face_sets', object='RigKeysCase', mode='FROM_FACES', faces=[0,2,3], set_id=1)
    call('bl_set_face_sets', object='RigKeysCase', mode='FROM_FACES', faces=[1,4,5], set_id=2)
    call('bl_shape_key_split_face_sets', object='RigKeysCase', key='Smile',
         face_sets=[1,2], remove_original=False)
    call('bl_transfer_shape_keys', source='RigKeysCase', target='RigKeyTargetCase', keys=['Smile'])
    call('bl_rig_face_sliders', object='RigKeysCase', keys=['Smile'], travel=0.1,
         location=[2,0,0], columns=1)
    call('bl_apply_shape_keys', object='RigKeyTargetCase', mix=True)
    call('bl_create_lattice', name='RigLatticeCase', resolution=[2,2,2], fit_to=['RigSkinCase'], margin=0.1)
    call('bl_add_modifier', object_name='RigSkinCase', type='LATTICE',
         modifier='CaseLattice', settings={'object':'RigLatticeCase'})
    call('bl_set_point_positions', object='RigLatticeCase', points=[[7,0.6,0.5,0.5]])
    call('bl_add_hook', object='RigCurveCase', vertices=[0], empty_name='RigHookCase', strength=0.5)

    # Non-destructive rig setup before the deliberately topology-changing edits.
    call('bl_set_armature_properties', object='RigCase', display_type='STICK',
         show_names=True, show_in_front=True, pose_mode='POSE')
    call('bl_set_bone_properties', object='RigCase', bones=['lower.L'], bbone_segments=2, inherit_scale='FULL')
    call('bl_set_bone_collections', object='RigCase', action='CREATE', collection='CaseControls')
    call('bl_set_bone_collections', object='RigCase', action='ASSIGN',
         collection='CaseControls', bones=['upper.L','lower.L'])
    call('bl_add_control_rig', object='RigCase',
         chains=[{'name':'arm_l','bones':['upper.L','lower.L','end.L'],'default':'FK'}])
    call('bl_ik_chain_report', object='RigCase')
    call('bl_ik_pole_angle', object='RigCase', bone='IK_lower.L', apply=True)
    call('bl_apply_visual_pose', object='RigCase', bones=['upper.L','lower.L','end.L'], clear_constraints=True)
    call('bl_sort_vertex_groups', object='RigGarmentCase', order='BONE_HIERARCHY')
    call('bl_merge_vertex_groups', object='RigGarmentCase', groups=['upper.L','lower.L'],
         target='CaseMerged', mode='ADD', remove_sources=False)
    call('bl_subdivide_bones', object='RigEditCase', bones=['upper.L'], cuts=1, weights='KEEP')
    call('bl_switch_bone_direction', object='RigEditCase', bones=['lower.L','end.L'])
    call('bl_separate_armature', object='RigEditCase', bones=['end.L'], name='RigSeparatedCase')
    call('bl_armature_from_skin', object='RigSkinEdgesCase', modifier='Skin', name='RigFromSkinCase')
    call('bl_bones_along_curve', curve='RigCurveCase', bones=3, name='RigCurveBonesCase', spline_ik=True)
    # Rigify uses the installed bundled module only; missing Rigify remains visible.
    call('bl_set_rigify_type', object='RigMetaCase', bones=['root'], type='basic.raw_copy')
    call('bl_set_bone_collections', object='RigMetaCase', action='CREATE',
         collection='CaseRigify', ui_row=1, ui_title='Case')
    call('bl_set_bone_collections', object='RigMetaCase', action='ASSIGN',
         collection='CaseRigify', bones=['root','upper.L','lower.L','end.L'])
    call('bl_generate_rigify_rig', metarig='RigMetaCase', name='RigGeneratedCase', dry_run=True)
    call('bl_generate_rigify_rig', metarig='RigMetaCase', name='RigGeneratedCase')
    # raw_copy has no limb snap buttons: LIST is the meaningful read, not a fake snap.
    call('bl_rigify_snap', object='RigGeneratedCase', direction='LIST')
    call('bl_driver_namespace', action='SET', name='rig_case_double',
         source='def rig_case_double(x):\n    return 2.0*x\n', call_with=[0.25], persist=False)
    call('bl_driver_namespace', action='LIST')
    call('bl_driver_namespace', action='REMOVE', name='rig_case_double')
    call('bl_object_lod_switch', lods=['CycleA','CycleB','CycleC'],
         distances=[3,6], camera='Camera', properties='BOTH')
    call('bl_gp_vertex_paint', object='RigGPCase', mode='ALONG', target='BOTH',
         color=[0.2,0.4,0.8,1], color_end=[0.8,0.4,0.2,1], frames=[1])
    # Two converging pairs give perpendicular vanishing rays about (320,240).
    call('bl_camera_match_vanishing', image_size=[640,480],
         lines={'x':[[320,240,400,240],[320,160,400,180]],
                'y':[[320,240,240,240],[320,160,240,180]]},
         distance=5, apply=True, camera='RigMatchedCameraCase', set_resolution=True)

    # Sculpt paths are world-space; each topology-changing tool has its own mesh.
    call('bl_set_object_mode', object='RigSculptCase', mode='SCULPT')
    call('bl_sculpt_brush_settings', object='RigSculptCase', radius=30, strength=0.2)
    call('bl_set_object_mode', object='RigSculptCase', mode='OBJECT')
    call('bl_sculpt_mask', object='RigSculptCase', mode='FROM_VERTEX_GROUP', group='MaskRegion')
    call('bl_sculpt_mask', object='RigSculptCase', mode='READ')
    call('bl_mask_extract', object='RigSculptCase', name='RigMaskShellCase',
         mode='EXTRACT', threshold=0.5, smooth_iterations=1, thickness=0.01)
    call('bl_set_object_mode', object='RigSculptCase', mode='OBJECT')
    call('bl_sculpt_mask', object='RigSculptCase', mode='CLEAR')
    call('bl_sculpt_stroke', object='RigSculptCase', brush='DRAW', radius=0.25,
         path=[[2.9,-0.48,1],[3,-0.5,1],[3.1,-0.48,1]], strength=0.1)
    call('bl_mesh_filter', object='RigSculptCase', filter='SMOOTH', strength=0.1, iterations=1, use_mask=False)
    call('bl_cloth_filter', object='RigSculptCase', filter_type='INFLATE', strength=0.002, steps=2)
    call('bl_smooth_vertices', object='RigSculptCase', iterations=1, factor=0.1, keep_boundary=True)
    call('bl_symmetrize_mesh', object='RigSculptCase', mode='REPORT', axis='X')
    call('bl_sculpt_line_project', object='RigSculptCase', point=[3,0,1.45], normal=[0,0,1], dry_run=True)
    call('bl_sculpt_detail_flood_fill', object='RigSculptCase', detail_size=0.25,
         max_passes=1, max_vertices=2000, collapse=False)
    call('bl_remesh_mesh', object='RigRemeshCase', mode='VOXEL', voxel_size=0.15)
    call('bl_decimate_mesh', object_name='RigRemeshCase', ratio=0.7, mode='COLLAPSE')
    call('bl_multires_manage', object='RigMultiCase', action='ADD', levels=1)
    call('bl_subdivide_multires', object='RigMultiCase', mode='SIMPLE', levels=1,
         viewport_levels=1, sculpt_levels=1, render_levels=1, memory_budget_gb=0.1)
    call('bl_retopo_ring_report', object='RigGridCase', kind='BOTH', list_limit=10)
    call('bl_retopo_edge_flow', object='RigGridCase', vertices=[10,11,12,13,14],
         mix=0.5, iterations=1)
    call('bl_retopo_density_map', object='RigGridCase', target=0.1,
         attribute='case_density', list_limit=5)
    call('bl_retopo_quad_from_strokes',
         strokes=[[[0,0,0.1],[0.4,0,0.1]],[[0,0.4,0.1],[0.4,0.4,0.1]]],
         segments=[4,4], new_name='RigStrokePatchCase')
    call('bl_conform_sheet', object='RigPanelCase', mode='BEND',
         axis={'point':[.2,0,-1],'direction':[0,1,0]}, radius=1)
    # Groove width must resolve on this low-poly sphere and stay <= spacing/2.
    call('bl_cell_pattern', object='RigCellCase', spacing=0.5, groove_depth=0.005,
         groove_width=0.21, seed=7, attribute='case_cells')
    call('bl_split_plates', object='RigPlateCase', axis='Z', count=2,
         overlap=0.01, name='RigPlatePartCase', keep_source=True)
    call('bl_push_out_of', object='RigGarmentCase', collider='RigSkinCase',
         offset=0.005, side='garment', reach=0.3, smooth=1, dry_run=True)
    call('bl_fill_eye_well', head='RigEyeHeadCase', eye='RigEyeDiscCase',
         front=[0,-1,0], plane=0, dry_run=True)
    call('bl_groom_attach', object='RigHairCase', mode='REPORT', surface='RigSkinCase', limit=5)
    call('bl_groom_stroke', object='RigHairCase', mode='COMB', vector=[0.02,0,0], strength=0.5)
    call('bl_groom_stroke', object='RigHairCase', mode='LENGTH', factor=1.05)
    call('bl_create_metaball', name='RigMetaBallCase', resolution=0.3,
         elements=[{'type':'BALL','co':[0,0,0],'radius':0.5}])
    call('bl_set_metaball', object='RigMetaBallCase', edit=[{'index':0,'radius':0.55}], resolution=0.25)
    call('bl_create_nurbs_surface', name='RigNurbsCase', kind='PATCH', radius=0.5,
         resolution_u=4, resolution_v=4)
    call('bl_sdf_union', spheres=[{'center':[0,0,0],'radius':0.3},
                                {'center':[0.3,0,0],'radius':0.2}],
         voxel_size=0.1, max_voxels=100000, name='RigSDFCase')
    call('bl_warp_to_reference', object='RigGridCase',
         points=[{'vertex':12,'target':[0.2,0.2,0.04]}], radius=0.2, dry_run=True)
    # Real image crop and framed camera; tiny 128x96, one-sample local render.
    call('bl_reference_sheet', action='crop', sheet=str(root / 'sample.png'),
         views=[{'name':'front','box':[0,0,128,96],'centerX':64,'direction':'front'}],
         scale={'metresPerPixel':0.02}, floor_y=96, out_dir=str(root / 'rig_reference'),
         camera_prefix='RigRefCam_', landmark_names=['top','floor'])
    call('bl_clay_gate_sheet',
         views=[{'name':'front','cropImage':str(root / 'rig_reference' / 'front.png'),
                 'camera':'RigRefCam_front'}],
         out=str(root / 'rig_gate.png'), samples=1, tile_size=32)
    call('bl_set_object_mode', object='RigSculptCase', mode='OBJECT')
    call('bl_rig_weight_report', object='RigSkinCase', armature='RigCase', list_limit=10)
    call('bl_shape_key_delta_report', object='RigKeysCase', list_limit=10)
