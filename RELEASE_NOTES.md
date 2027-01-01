MifBlender 1.5.9.

**Tested on Linux:** 625 test suites passed on each of Blender 3.6.23, 4.2.23, 5.0.1, 5.2.1 and 5.3.0, none failed and three were
skipped: they need a window on a screen or a 3D-printing program. Each ran
once on this version's code; the 131 that later repairs could reach ran again. After the very last
repair, the 45 suites it could reach ran again on the Blenders it is for, 4.4.3 among them, and 13 on 5.2.1 and 5.3.0: all passed. `bl_recipe_game_ready` with
`generated` was also run for all five targets on 3.6.23, 4.2.23, 4.4.3 and 5.2.1. A generated mesh went into Unreal Engine 5.9 on Linux.

**The finished download** was installed into empty profiles on the same five Blenders on Linux: setup, a call from each main group
of tools, the update from 1.5.8 and the uninstall.

**On Windows** one check ran on this version's code: a call to every tool but seven on Blender 3.6.23, 4.2.17, 4.4.0, 5.0.1, 5.2.1
and 5.3.0. About 350 tools did their work in it, the others only answered what they were missing, and nothing crashed. The test
suites and the install of the finished download did not run on Windows.

**Not tested for this version:** macOS, and generated meshes in Unity, Roblox Studio and UEFN. Blender 5.3.0 has crashed in one of our tests on Windows; that is still open.

**Known on Blender 5.0.1 on Linux:** a visible point cloud without points ends that Blender at the next render, with or without
MifBlender, and in 1.5.8 too. It did not happen in our check on Windows. `bl_create_point_cloud` makes one that is empty, so give it points through a node group, or hide it, before you
take a picture. None of the other five versions we tried does this.

**Two results differ from 1.5.8.** The same seed of `bl_build_rock` gives a slightly different rock, because notches bend now
instead of looking sawn. `bl_uv_unwrap` and `bl_uv_pack` leave less space between islands when you name no margin; a margin you
give works as before. No tool was removed or renamed.

New:

- **See the scene at any moment.** `bl_look` shows what is there now from up to four sides, framed and lit, and touches nothing.
  Name an object or a spot to go close, ask for `frames` to see an animation as one sheet, or `viewer` to see the colors as a
  file viewer shows them.
- **Paint on the surface.** `bl_paint_texture` sets strokes on the mesh in centimeters, across UV seams, and writes color,
  roughness, metallic and height in one go. It has brush tips, layers kept in one file, masks from edges, cavities and height,
  and six ready looks: painted steel, chrome, worn wood, rubber, concrete and cloth.
- **Boards and iron straps.** `bl_build_staves` lays boards along a curve with their joints cut to fit, and `bl_build_strap` runs a
  strap over them with rivets at a spacing: a chest's lid, a tub, a crate.
- **Copies along a path.** `bl_object_array` with pattern `PATH` sets copies along points or a curve, each turned with it.
- **Feet that stay put.** `bl_anim_foot_lock` puts sliding feet back where they stood, hip and knee solved for it.
- **Garments.** `bl_loft_garment` makes trousers in one piece and a sweater for a body whose arms hang, and a settled garment says
  where it is stretched.
- **Python scripts that finish the job.** In `run_python` every Blender tool is a call (`mif('uv_pack', object='Chair')`), a picture
  the script renders comes back with its reply, `texels()` paints worn edges, chips, scratches and wood grain, `photo()` takes the
  finished picture within a time limit, and `rerun()` runs the last long script again from its change alone. A running script can be
  stopped with `bl_request_status(request_id, cancel=True)`.
- **Smaller files.** `bl_export_scene` with `textures` small writes a GLB's pictures as JPEG where nothing one sees is lost: four
  finished props came to 20 MB instead of 44.
- **LODs and collision in a glTF.** `bl_export_scene` with `profile` unreal names them the way Unreal's import looks for them.
  Seen on Unreal Engine 5.9: the LODs arrive as one mesh. The collision was not proven there.
- **One work folder.** `setup` asks once where your AI may save files. A save it has to refuse names the place that is allowed.

Fixed:

- **`bl_recipe_detail_bake` with `sculpt`** failed on every call in 1.5.8.
- **Cleaner textures on generated meshes.** When `bl_recipe_game_ready` with `generated` missed a few texels, it baked the whole set
  again from farther out and brought colors of other parts home. It keeps the first bake now and takes only what was missing. On
  a recorded creature mesh the clearly wrong texels fell from 0.94 to 0.75 percent for mobile and from 0.65 to 0.48 for Roblox. On
  Blender 3.6 no black texels stay beside sharp edges.
- **An LOD chain keeps its size**, and squashed parts no longer vanish on import.
- **Collision hulls of big meshes are faster**, most of all on Blender 5.0: our test with a 32,000-point ball takes 66 seconds there
  instead of 224.
- **`bl_modifier_cost`** stops at a time budget and names what it left out. It could hold Blender for minutes.
- **`bl_mesh_quality` with `game_ready`** finds more: a missing face in a closed part, split vertices, parts facing inward, textures
  without a file. Of 46 faults planted in 60 props it named 23 before and 46 now.
- **More texture in the same picture.** With the new default margins, unwrapping filled 55 percent of the tile instead of 36, and
  packing after it 82 instead of 54 (the middle of eight test meshes).
- **Missing textures are named** when a file is opened or rendered, instead of rendering magenta without a word.
- **Unkeyed poses survive a render.** A still, a batch or a viewport picture put a moved object back on its keys.
- **glTF:** a sheen below 1 is written as it looks, and the export says when it cuts skin weights.
- **A color ramp** given as `elements` is read, and a key it does not know is refused. It used to stay black to white and say it matched.
- **Small jobs no longer wait** for a render or bake running beside them.
- **Blender 3.6 to 5.0 closing without a word.** These Blenders have a fault of their own: they can end when a second Python thread
  wakes while an operator runs, and they do it without MifBlender too. MifBlender 1.5.8 can set it off, most of all while you go on
  working beside a running render or bake, because a helper of ours looks at that job's memory twice a second. In 1.5.9 the helpers
  stand still while a call runs. In a test that provokes the fault, 1.5.8 died in every run, and 1.5.9 lived through all of
  them on 3.6.23, 4.2.23, 4.4.3 and 5.0.1. A small risk stays in calls longer than a few seconds, and other add-ons can still set it
  off. Blender 5.2 and newer do not have the fault. **If you use 1.5.8 with one of these Blenders, save before a render.**
- **"Open my file" as the first request** in a freshly opened Blender is no longer refused for unsaved changes. They were only
  MifBlender's own undo step.
- **On Linux,** setup no longer stops because another user has Blender open.
- **On Blender 3.6,** a script that starts with a factory reset keeps the names it made.

The full list is in CHANGELOG.md.
