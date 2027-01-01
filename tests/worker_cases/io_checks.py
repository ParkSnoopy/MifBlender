"""Disposable, local IO/check scenarios; the parent owns live Blender execution.

Expected refusals stay visible in the harness, not converted to passes.
The generator's host policy rejects .invalid before any connection attempt.
Small bakes/previews are deliberately CPU-only, 32/64 px and one sample.
"""




def run(call, root):
    """Exercise the five io_checks packs without depending on successful replies."""
    def py(code):
        return call("run_python", app="blender", code=code)

    def path(name):
        return str(root / name)

    # Keep all generated files inside the disposable root. Factory Cube is left
    # intact; independent named copies keep later tests useful after a failure.
    py("import bpy\nfrom pathlib import Path\n"
       f"root = Path({str(root)!r})\n"
       "for name in ('library', 'bundle', 'maps', 'textures', 'bakes', 'roblox', "
       "'actions', 'vat', 'pivot', 'preview', 'farm'):\n"
       "    (root / name).mkdir(parents=True, exist_ok=True)\n"
       "sc = bpy.context.scene\nsc.frame_start = 1\nsc.frame_end = 3\nsc.frame_set(1)\n"
       "sc.render.engine = 'CYCLES'\nsc.cycles.device = 'CPU'\nsc.cycles.samples = 1\n"
       "sc.render.resolution_x = 64\nsc.render.resolution_y = 64\n"
       "sc.render.resolution_percentage = 100\n"
       f"sc.render.filepath = {path('preview/scene.png')!r}\n"
       "src = bpy.data.objects['Cube'].copy()\nsrc.data = src.data.copy()\n"
       "src.name = 'IO_Source'\nsc.collection.objects.link(src)\n"
       "target = src.copy()\ntarget.data = src.data.copy()\n"
       "target.name = 'IO_Target'\nsc.collection.objects.link(target)\n"
       "for uv in list(target.data.uv_layers):\n    target.data.uv_layers.remove(uv)\n"
       "mat = bpy.data.materials.new('IO_Material')\nmat.use_nodes = True\n"
       "bs = mat.node_tree.nodes.get('Principled BSDF')\n"
       "bs.inputs['Base Color'].default_value = (0.3, 0.2, 0.1, 1)\n"
       "bs.inputs['Roughness'].default_value = 0.6\n"
       "src.data.materials.clear()\nsrc.data.materials.append(mat)\n"
       "target.data.materials.clear()\ntarget.data.materials.append(mat)\n"
       "col = bpy.data.collections.new('IO_Export')\nsc.collection.children.link(col)\n"
       "col.objects.link(src)\n"
       "importcol = bpy.data.collections.new('IO_Imported')\nsc.collection.children.link(importcol)\n"
       "libcol = bpy.data.collections.new('IO_LinkCollection')\n"
       "libob = src.copy()\nlibob.data = src.data.copy()\nlibob.name = 'IO_LinkObject'\n"
       "libcol.objects.link(libob)\n"
       "bpy.data.libraries.write(str(root / 'library/source.blend'), {libcol}, fake_user=True)\n"
       "bpy.data.collections.remove(libcol)\nbpy.data.objects.remove(libob,do_unlink=True)\n"
       "print('IO mesh, material, folders and linked-library fixture ready')")

    # A tiny original rig/action and skinned cube support pose, clips, VAT and
    # humanoid checks. All fifteen Unity required bones have explicit parents.
    py("import bpy\nsc = bpy.context.scene\n"
       "data = bpy.data.armatures.new('IO_RigData')\n"
       "rig = bpy.data.objects.new('IO_Rig', data)\nsc.collection.objects.link(rig)\n"
       "bpy.ops.object.select_all(action='DESELECT')\nrig.select_set(True)\n"
       "bpy.context.view_layer.objects.active = rig\nbpy.ops.object.mode_set(mode='EDIT')\n"
       "rows = [('Hips',None,(0,0,0),(0,0,0.4)), "
       "('Spine','Hips',(0,0,0.4),(0,0,0.8)), "
       "('Head','Spine',(0,0,0.8),(0,0,1.2))]\n"
       "for side, x in [('Left',1),('Right',-1)]:\n"
       "    rows += [(side+'UpperArm','Spine',(0,0,0.8),(x*0.5,0,0.8)), "
       "(side+'LowerArm',side+'UpperArm',(x*0.5,0,0.8),(x,0,0.8)), "
       "(side+'Hand',side+'LowerArm',(x,0,0.8),(x*1.2,0,0.8)), "
       "(side+'UpperLeg','Hips',(x*0.2,0,0),(x*0.2,0,-0.5)), "
       "(side+'LowerLeg',side+'UpperLeg',(x*0.2,0,-0.5),(x*0.2,0,-1)), "
       "(side+'Foot',side+'LowerLeg',(x*0.2,0,-1),(x*0.2,-0.3,-1))]\n"
       "for name,parent,head,tail in rows:\n"
       "    b = data.edit_bones.new(name)\n    b.head = head\n    b.tail = tail\n"
       "    if parent:\n        b.parent = data.edit_bones[parent]\n"
       "bpy.ops.object.mode_set(mode='OBJECT')\n"
       "hip = rig.pose.bones['Hips']\nhip.rotation_mode = 'XYZ'\n"
       "for frame, x in [(1,0.0),(2,0.05),(3,0.1)]:\n"
       "    hip.location.x = x\n    hip.keyframe_insert(data_path='location', frame=frame)\n"
       "rig.animation_data.action.name = 'IO_Move'\n"
       "skin = bpy.data.objects['IO_Source'].copy()\n"
       "skin.data = skin.data.copy()\nskin.name = 'IO_Skin'\nsc.collection.objects.link(skin)\n"
       "vg = skin.vertex_groups.new(name='Hips')\n"
       "vg.add(list(range(len(skin.data.vertices))),1.0,'REPLACE')\n"
       "mod = skin.modifiers.new('IO_Armature','ARMATURE')\nmod.object = rig\n"
       "skin.shape_key_add(name='Basis')\nkey = skin.shape_key_add(name='IO_Lift')\n"
       "for v in key.data:\n    if v.co.z > 0:\n        v.co.z += 0.05\n"
       "for frame,value in [(1,0.0),(2,0.5),(3,1.0)]:\n"
       "    key.value = value\n    key.keyframe_insert(data_path='value', frame=frame)\n"
       "sc.frame_set(1)\nprint('IO original rig, action and deform fixture ready')")

    # Curves, rather than legacy hair particles, need no simulation. Three
    # spatial, non-flat strands satisfy the groom export's crash guards.
    py("import bpy\nsc = bpy.context.scene\n"
       "cu = bpy.data.hair_curves.new('IO_HairData')\ncu.add_curves([3,3,3])\n"
       "hair = bpy.data.objects.new('IO_Hair',cu)\nsc.collection.objects.link(hair)\n"
       "points = [(0,0,0),(0.05,0.02,0.2),(0.1,0.03,0.4), "
       "(0.15,0.04,0),(0.18,0.08,0.2),(0.2,0.12,0.45), "
       "(-0.1,-0.05,0),(-0.13,-0.03,0.2),(-0.18,0.02,0.42)]\n"
       "for p,co in zip(cu.points,points):\n    p.position = co\n"
       "rad = cu.attributes.get('radius') or cu.attributes.new('radius','FLOAT','POINT')\n"
       "for p in rad.data:\n    p.value = 0.005\n"
       "print('IO three-strand hair fixture ready')")

    # IO: transfer data, export/reimport original geometry, and local libraries.
    call("bl_set_custom_normals", object="IO_Source", source="FROM_FACES", mix=1.0)
    call("bl_transfer_mesh_data", source="IO_Source", targets=["IO_Target"],
         data=["UV", "CUSTOM_NORMAL"], mapping="TOPOLOGY", mix=1.0)
    call("bl_export_mesh", object_name="IO_Source", file=path("source.fbx"),
         object_types=["MESH"], bake_anim=False, overwrite=True)
    call("bl_export_mesh", object_name="IO_Source", file=path("roblox/cube.fbx"),
         profile="roblox", object_types=["MESH"], bake_anim=False, overwrite=True)
    call("bl_import_mesh", file=path("source.fbx"), clear_scene=False,
         import_animation=False, use_custom_normals=True, brief=True, limit=10)
    call("bl_export_scene", file=path("source.glb"), objects=["IO_Source"],
         animation=False, apply_modifiers=True, overwrite=True)
    call("bl_import_mesh", file=path("source.glb"), clear_scene=False,
         brief=True, limit=10)
    call("bl_gltf_validate", file=path("source.glb"), check_data=True, list_limit=20)
    # import_scene owns USD, not glTF (which import_mesh owns above).
    call("bl_export_scene", file=path("source.usda"), objects=["IO_Source"],
         overwrite=True)
    call("bl_import_scene", file=path("source.usda"), collection="IO_Imported")
    call("bl_usd_stage_report", file=path("source.usda"), list_limit=20)
    call("bl_io_roundtrip_check", object="IO_Source", format="glb",
         file=path("roundtrip.glb"), tolerance=0.001)

    py("import bpy\n"
       f"with bpy.data.libraries.load({path('library/source.blend')!r}, link=True) as (src,dst):\n"
       "    dst.collections = ['IO_LinkCollection']\n"
       "for col in dst.collections:\n    bpy.context.scene.collection.children.link(col)\n"
       "print([lib.name for lib in bpy.data.libraries])")
    call("bl_list_libraries", limit=20)
    # Resolve a local Blender datablock name in the fixture, not from a possibly
    # failed tool reply. The source filename is unique in this disposable file.
    py("import bpy\n"
       "lib = next((x for x in bpy.data.libraries if x.filepath.endswith('source.blend')), None)\n"
       "if lib is not None:\n    lib.name = 'IO_Library'\n"
       "print('IO_Library resolved')")
    call("bl_set_library", library="IO_Library", filepath=path("library/source.blend"), reload=True)
    call("bl_library_override", target="IO_LinkCollection", kind="COLLECTION",
         action="MAKE", fully_editable=True, rows="all")
    call("bl_list_libraries", library="IO_Library", limit=20)
    call("bl_list_asset_libraries")
    # The parent isolates the profile. Register/read/remove only this fixture;
    # never save preferences or touch a pre-existing library entry.
    call("bl_set_asset_library", name="IO_FixtureLibrary", action="ADD",
         path=path("library"), save=False)
    call("bl_list_asset_libraries")
    call("bl_set_asset_library", name="IO_FixtureLibrary", action="REMOVE", save=False)
    call("bl_list_asset_libraries")
    call("bl_asset_catalog", action="ADD", folder=path("bundle"), path="IO/Original")
    call("bl_mark_asset", datablock="IO_Source", kind="OBJECT", preview=False,
         description="Original disposable cube for local IO sweep", tags=["worker", "original"])
    call("bl_asset_bundle", file=path("bundle/assets.blend"),
         datablocks=[{"kind": "OBJECT", "name": "IO_Source"}],
         overwrite=True, relative_paths=True, catalogs=False, compress=False)
    call("bl_asset_catalog", action="RENAME", folder=path("bundle"),
         path="IO/Original", new_path="IO/Renamed")
    call("bl_asset_catalog", action="LIST", folder=path("bundle"))
    call("bl_asset_catalog", action="REMOVE", folder=path("bundle"), path="IO/Renamed")
    # The one permitted subprocess path: this tool reads our disposable blend
    # in background Blender, with autoexec disabled, and compares to the session.
    call("bl_file_diff", file=path("base.blend"), list_limit=10, timeout=120.0)
    call("bl_file_recover", file=path("base.blend"), folders=[str(root)], limit=10)
    # Gen's missing-reference checks precede any network call. No image_path:
    # merely naming a nonexistent image would still probe ComfyUI first.
    for tool in ('bl_gen_status', 'bl_gen_image', 'bl_gen_asset'):
        call(tool, host='unconfigured.invalid:8188', timeout=2,
             **({} if tool == 'bl_gen_status' else {'prompt': 'A plain red cube'}))
    call("bl_gen_mesh", import_result=False)
    call("bl_gen_texture", mesh_path=path("missing/mesh.glb"), import_result=False)

    # Use the provided image as original local texture input, with explicit roles.
    call("bl_material_from_maps", material="IO_Material", folder=path("maps"),
         maps=[{"file": path("sample.png"), "role": "baseColor", "channel": "RGB"}], overwrite=True)
    call("bl_export_material_textures", folder=path("textures"),
         materials=["IO_Material"], format="PNG", overwrite=True, pack_orm=False)
    call("bl_bake_texture_set", object="IO_Target", types=["ROUGHNESS"],
         folder=path("bakes"), width=32, height=32, samples=1, margin=1,
         out_of_process=False, pack_orm=False)
    call("bl_roblox_pbr_bake", object="IO_Target", folder=path("roblox"),
         size=64, samples=1, margin=1, unwrap=True, emissive=False, ao=False)
    call("bl_bake_vertex_animation", object="IO_Skin", folder=path("vat"),
         frame_range=[1, 3], max_frames=3, format="OPEN_EXR", name="IO_VAT", normals=True)
    call("bl_bake_pivot_painter", object="IO_Source", folder=path("pivot"),
         name="IO_Pivot", format="OPEN_EXR", parent_index_encoding="FLOAT")
    call("bl_hair_to_cards", object="IO_Hair", cards=2, segments=2,
         width=0.04, taper=0.3, atlas=[2, 1], name="IO_HairCards", iterations=2)
    call("bl_export_groom", objects=["IO_Hair"], file=path("groom.abc"),
         frame_range=[1, 1], scale=100.0, overwrite=True)
    call("bl_export_camera", camera="Camera", file=path("camera.fbx"),
         frame_range=[1, 3], samples=3, overwrite=True)
    call("bl_export_vertex_positions", object="IO_Source", file=path("vertices.json"), overwrite=True)
    call("bl_export_mirrored_side", object="IO_Source", file=path("side.fbx"),
         mirrored_file=path("side_mirrored.fbx"), name="IO_Mirrored", local_space=True)
    call("bl_game_ready_on_build")  # Read only: do not change process-wide defaults.
    call("bl_recipe_game_ready", object="IO_Target", apply_transform=True,
         unwrap=True, force_unwrap=False, full=False)
    call("bl_set_collection_exporter", action="ADD", collection="IO_Export",
         format="GLTF", filepath=path("collection.glb"))
    call("bl_set_collection_exporter", action="LIST", collection="IO_Export")
    call("bl_set_collection_exporter", action="EXPORT", collection="IO_Export", index=0)
    call("bl_set_collection_exporter", action="REMOVE", collection="IO_Export", index=0)
    call("bl_uefn_check", objects=["IO_Source"], file=path("uefn.glb"),
         strict=False, overwrite=True, animations=False, pack_orm=False)
    call("bl_roblox_preflight", object="IO_Source")
    # Offline rule-store refusal only: never connect Studio or invent its rules.
    call("bl_roblox_ugc_check", object="IO_Source", asset_type="Hat", layered=False)
    call("bl_uv_to_cell", object="IO_Target", cell=[1, 1], fill=0.6, jitter=0.2, seed=7)
    call("bl_bone_hit_targets", armature="IO_Rig",
         rows=[{"bone": "Hips", "along": 0.5, "direction": [0, 0, -1], "name": "front"}],
         chunks=["IO_Skin"], distance=4.0, studs_per_unit=1.0)

    # Files carry poses/actions/layout without any engine connection.
    call("bl_unity_humanoid_check", object="IO_Rig", t_pose_tolerance=15.0)
    call("bl_pose_json", object="IO_Rig", file=path("pose.json"), action="EXPORT", overwrite=True)
    call("bl_pose_json", object="IO_Rig", file=path("pose.json"), action="IMPORT")
    call("bl_action_json", object="IO_Rig", file=path("action.json"), action="EXPORT", overwrite=True)
    call("bl_anim_clip_split", action="IO_Move",
         clips=[{"name": "IO_ClipA", "frameStart": 1, "frameEnd": 2},
                {"name": "IO_ClipB", "frameStart": 2, "frameEnd": 3}])
    call("bl_export_actions", armature="IO_Rig", folder=path("actions"),
         actions=["IO_ClipA", "IO_ClipB"], include_mesh=True, simplify=0.0, overwrite=True)
    call("bl_action_json", object="IO_Rig", file=path("action.json"),
         action="IMPORT", new_action="IO_ImportedAction")
    call("bl_layout_json", file=path("layout.json"), action="EXPORT",
         objects=["IO_Source"], overwrite=True)
    call("bl_layout_json", file=path("layout.json"), action="IMPORT", into="IO_Imported")
    py("import bpy\nmarker = bpy.data.objects.new('IO_Marker',None)\n"
       "bpy.context.scene.collection.objects.link(marker)\nmarker.location = (1,2,3)\n"
       "marker['device'] = 'OriginalTestMarker'\nmarker.rotation_euler.z = 0.25\n"
       "print('IO placement marker ready')")
    call("bl_uefn_marker_manifest", file=path("markers.json"), objects=["IO_Marker"],
         device_property="device", overwrite=True)

    # A bounded 3x3 terrain roundtrip in the tool's own raw heightmap format.
    call("bl_heightmap_from_mesh", object="IO_Source", file=path("height.r16"),
         width=3, height=3, cell_size=0.5, height_scale=0.01,
         origin=[-0.5, 0.5, 0], samples=[[0, 0], [1, 1], [2, 2]], overwrite=True)
    call("bl_mesh_from_heightmap", file=path("height.r16"), width=3, height=3,
         cell_size=0.5, height_scale=0.01, origin=[-0.5, 0.5, 0], name="IO_Terrain")

    # Offline Roblox manifests consume only the locally exported FBX. No Studio.
    kit = {"meshes": {"cube": {"file": path("roblox/cube.fbx"), "size": [2, 2, 2],
                              "offset": [0, 0, 0]}},
           "rules": [{"pattern": "^IO_Block$", "mesh": "cube"}]}
    call("bl_kit_preview", parts=[{"name": "IO_Block", "size": [2, 2, 2],
                                  "cframe": [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1]}],
         manifest=kit, output=path("preview"), resolution=[64, 64],
         cameras=[{"name": "front", "position": [4, 3, -6], "lookAt": [0, 0, 0]}], keep_scene=False)
    call("bl_roblox_fit_check", manifest={"pieces": [{"name": "IO_CubeAccessory",
         "file": path("roblox/cube.fbx"), "attachment": "HatAttachment", "center": [0, 0, 0]}]})
    call("bl_roblox_kit_check", manifest={"parts": {"cube": {"slot": "body",
         "file": path("roblox/cube.fbx"), "size": [2, 2, 2], "center": [0, 0, 0], "sockets": {}}},
         "assembly": {"body": {"root": True}}, "budgets": {"body": 100}, "assemblyCap": 100})
    call("bl_roblox_action_samples", armature="", rig="Workspace.MissingIOFixture", frames=[1, 3], send=False)
    call("bl_roblox_bone_clip", armature="IO_Rig", rig="", frame_start=1, frame_end=3)
    call("mif_preview_in_roblox", object="IO_MissingLocalMesh")

    # Audits receive actual fixtures, including deliberately detectable defects.
    py("import bpy\nsc = bpy.context.scene\nsrc = bpy.data.objects['IO_Source']\n"
       "for name in ('IO_Lod_LOD0','IO_Lod_LOD1','UCX_IO_Source_00','IO_OverlapA','IO_OverlapB'):\n"
       "    ob = src.copy()\n    ob.data = src.data.copy()\n    ob.name = name\n"
       "    sc.collection.objects.link(ob)\n"
       "lod = bpy.data.objects['IO_Lod_LOD1']\n"
       "mod = lod.modifiers.new('IO_Reduce','DECIMATE')\nmod.ratio = 0.4\n"
       "bad = bpy.data.objects['IO_OverlapA']\n"
       "bad.modifiers.new('IO_TriangulateEarly','TRIANGULATE')\n"
       "sub = bad.modifiers.new('IO_SubdivisionAfter','SUBSURF')\nsub.levels = 1\n"
       "badmat = bpy.data.materials.new('IO_BadMaterial')\nbadmat.use_nodes = True\n"
       "bs = badmat.node_tree.nodes.get('Principled BSDF')\n"
       "bs.inputs['Base Color'].default_value = (0.001,0.001,0.001,1)\n"
       "node = badmat.node_tree.nodes.new('ShaderNodeTexImage')\n"
       f"node.image = bpy.data.images.load({path('sample.png')!r},check_existing=True)\n"
       "badmat.node_tree.links.new(node.outputs['Color'],bs.inputs['Normal'])\n"
       "uv = badmat.node_tree.nodes.new('ShaderNodeUVMap')\nuv.uv_map = 'IO_MissingUV'\n"
       "badmat.node_tree.links.new(uv.outputs['UV'],node.inputs['Vector'])\n"
       "bad.data.materials.clear()\nbad.data.materials.append(badmat)\n"
       "sc.frame_set(1)\nprint('IO LOD, hull, coplanar and bad-material fixtures ready')")
    call("bl_material_complexity_report", materials=["IO_Material", "IO_BadMaterial"],
         max_nodes=32, max_textures=4, max_texture_mb=1.0)
    call("bl_material_pbr_check", materials=["IO_Material", "IO_BadMaterial"], sample_textures=True)
    call("bl_material_texture_audit", materials=["IO_Material", "IO_BadMaterial"], max_size=256, unread=True)
    call("bl_material_uv_usage", objects=["IO_Source", "IO_OverlapA"])
    call("bl_material_preview_render", material="IO_Material", shape="CUBE", size=32,
         samples=1, world=[0.5, 0.5, 0.5], filepath=path("preview/material.png"))
    call("bl_render_noise_report", file=path("preview/material.png"), tiles=2, threshold=0.1, list_limit=4)
    call("bl_render_preflight", estimate_time=False)
    call("bl_collision_hull_check", objects=["UCX_IO_Source_00"], max_vertices=64, list_limit=10)
    call("bl_lod_chain_report", objects=["IO_Lod_LOD0", "IO_Lod_LOD1"], max_ratio=0.75, list_limit=10)
    call("bl_modifier_order_audit", objects=["IO_OverlapA"], list_limit=10)
    call("bl_coplanar_overlaps", objects=["IO_OverlapA", "IO_OverlapB"], evaluated=False, limit=10)
    call("bl_kit_audit", objects=["IO_OverlapA", "IO_OverlapB"],
         tags={"IO_OverlapA": "part_a", "IO_OverlapB": "part_b"},
         coplanar=True, report=path("kit_audit.json"))
    # Keep the intentional defect above, then exercise a genuinely clean pair
    # without allowances that could disguise a geometry failure.
    py("import bpy\nbpy.data.objects['IO_OverlapB'].location.x = 4\n"
       "bpy.context.view_layer.update()\nprint('IO audit pair separated')")
    call("bl_kit_audit", objects=["IO_OverlapA", "IO_OverlapB"],
         tags={"IO_OverlapA": "part_a", "IO_OverlapB": "part_b"},
         coplanar=True, report=path("kit_audit_clean.json"))

    # A picture-only sequencer cut: no sound, movies, fonts or external programs.
    py("import bpy\nsc = bpy.context.scene\nsc.frame_start = 1\nsc.frame_end = 3\ned = sc.sequence_editor_create()\n"
       f"strip = ed.strips.new_image('IO_Still', {path('sample.png')!r}, channel=1, frame_start=1)\n"
       "strip.frame_final_duration = 3\nprint('IO silent still-image cut ready')")
    call("bl_vse_export_edl", file=path("cut.edl"), channel=1,
         title="Original silent IO test", overwrite=True, list_limit=10)
    # Save via a fixture because the farm job describes an on-disk file; no farm
    # is contacted and no command in the generated JSON is ever executed.
    py("import bpy\n" + f"bpy.ops.wm.save_as_mainfile(filepath={path('io_checks.blend')!r})\n"
       "print('IO disposable farm input saved')")
    call("bl_render_farm_job", file=path("farm/job.json"), frame_start=1,
         frame_end=3, frame_step=1, chunk_size=2,
         output_path=path("farm/frame_####"), overwrite=True)
    # TMPDIR points at this worker’s isolated project-local scratch directory.
    call("bl_render_time_estimate", probe_scale=0.25, frames=1,
         resolution_x=32, resolution_y=32, percentage=100, samples=1)
    call("bl_render_preflight", estimate_time=False)
