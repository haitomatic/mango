"""Haito fork: build a professional review scene from the exported parts and render views.
blender -b --python mango_review_blender.py -- PARTS_DIR OUT_DIR [--views hero,top,...] [--res 1600] [--samples 64] [--no-render]
Part id prefixes: pr_ printed, fr_ carbon frame, al_ aluminium, mo_ motor, pp_ propeller, bt_ battery, pcb_ board, op_ optics, ref_ reference volume, rb_ black rubber/TPU purchased part."""
import bpy, json, math, os, sys
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
parts_dir, out_dir = argv[0], argv[1]
opt = dict(zip([a for a in argv[2:] if a.startswith("--")], [None] * 99))
def arg(flag, default):
    return argv[argv.index(flag) + 1] if flag in argv else default
views = arg("--views", "hero,rear,top,front,side,belly").split(",")
res_x = int(arg("--res", "1600")); samples = int(arg("--samples", "64"))
engine = arg("--engine", "CYCLES")
render = "--no-render" not in argv
focus = arg("--focus", "")
explode_path = arg("--explode", "")
os.makedirs(out_dir, exist_ok=True)
parts = json.load(open(os.path.join(parts_dir, "parts.json")))

# ---------- classification: prefix first, then keyword fallback for older projects
PRINTED_OLD = {"carrier_plate", "gps_mount", "camera_bracket", "rangefinder_bracket", "ubec_tray"}
def classify(n):
    low = n.lower()
    for p in ("pr_", "fr_", "al_", "mo_", "pp_", "bt_", "pcb_", "op_", "ref_", "rb_"):
        if low.startswith(p): return p[:-1]
    if low in PRINTED_OLD or "bracket" in low or "mount" in low or low.endswith("_tray"): return "pr"
    if "_los" in low or low.startswith("ref"): return "ref"
    if "batt" in low: return "bt"
    if "motor" in low: return "mo"
    if "prop" in low: return "pp"
    if "frame" in low or "plate" in low or "arm" in low: return "fr"
    if "spacer" in low or "standoff" in low: return "al"
    if any(k in low for k in ("camera", "lens", "gps", "range", "antenna")): return "op"
    return "pcb"

# ---------- scene reset
bpy.ops.wm.read_factory_settings(use_empty=True)
scn = bpy.context.scene
scn.unit_settings.system = "METRIC"; scn.unit_settings.scale_length = 1.0

# ---------- materials
def principled(name, color, rough=0.5, metal=0.0, **kw):
    m = bpy.data.materials.new(name); m.use_nodes = True
    b = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    b.inputs["Base Color"].default_value = (*color, 1); b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    for k, v in kw.items():
        if k in b.inputs: b.inputs[k].default_value = v
    return m, b

def carbon():
    m, b = principled("Carbon fibre 3K twill", (0.015, 0.015, 0.017), 0.28, 0.0, **{"Coat Weight": 0.6, "Coat Roughness": 0.08})
    nt = m.node_tree; N = nt.nodes; L = nt.links
    tc = N.new("ShaderNodeTexCoord"); mp = N.new("ShaderNodeMapping"); mp.inputs["Scale"].default_value = (900, 900, 900)
    ck = N.new("ShaderNodeTexChecker"); ck.inputs["Scale"].default_value = 1.0
    ck.inputs["Color1"].default_value = (0.006, 0.006, 0.007, 1); ck.inputs["Color2"].default_value = (0.022, 0.022, 0.025, 1)
    bump = N.new("ShaderNodeBump"); bump.inputs["Strength"].default_value = 0.12; bump.inputs["Distance"].default_value = 0.0005
    L.new(tc.outputs["Object"], mp.inputs["Vector"]); L.new(mp.outputs["Vector"], ck.inputs["Vector"])
    L.new(ck.outputs["Color"], b.inputs["Base Color"]); L.new(ck.outputs["Fac"], bump.inputs["Height"]); L.new(bump.outputs["Normal"], b.inputs["Normal"])
    return m

MAT = {}
MAT["fr"] = carbon()
MAT["pr"] = principled("PA12 printed (shown orange)", (0.86, 0.27, 0.03), 0.55, 0.0, **{"Specular IOR Level": 0.35})[0]
MAT["al"] = principled("Aluminium anodised", (0.62, 0.64, 0.68), 0.30, 1.0)[0]
MAT["mo"] = principled("Motor bell", (0.09, 0.09, 0.10), 0.32, 0.9)[0]
MAT["pp"] = principled("Polycarbonate prop", (0.62, 0.64, 0.67), 0.22, 0.0, **{"Transmission Weight": 0.35, "Alpha": 0.9})[0]
MAT["bt"] = principled("LiPo pouch", (0.018, 0.018, 0.02), 0.55, 0.0)[0]
MAT["rb"] = principled("Black TPU rubber", (0.015, 0.015, 0.017), 0.62, 0.0)[0]
MAT["pcb"] = principled("PCB solder mask", (0.015, 0.20, 0.07), 0.32, 0.0, **{"Coat Weight": 0.4})[0]
MAT["op"] = principled("Optics / sensor", (0.012, 0.012, 0.014), 0.12, 0.0, **{"Coat Weight": 0.8, "Coat Roughness": 0.03})[0]
MAT["ref"] = principled("Reference volume", (0.2, 0.6, 1.0), 0.5, 0.0, **{"Alpha": 0.12})[0]
MAT["ref"].blend_method = "BLEND"
for k in ("pp",):
    MAT[k].blend_method = "BLEND"

# ---------- import
objs = {}
for p in parts:
    before = set(bpy.data.objects)
    bpy.ops.import_mesh.stl(filepath=os.path.join(parts_dir, p["file"]))
    new = [o for o in bpy.data.objects if o not in before]
    if not new: continue
    o = new[0]; o.name = p["name"]; o.scale = (0.001, 0.001, 0.001)
    bpy.context.view_layer.objects.active = o; o.select_set(True)
    bpy.ops.object.transform_apply(scale=True); o.select_set(False)
    cls = classify(p["name"]); o["class"] = cls
    me = o.data
    try: me.use_auto_smooth = True; me.auto_smooth_angle = math.radians(35)
    except Exception: pass
    for poly in me.polygons: poly.use_smooth = True
    me.materials.append(MAT.get(cls, MAT["pcb"]))
    if cls == "ref":
        o.display_type = "WIRE"; o.hide_render = True
    elif cls not in ("op",):
        bv = o.modifiers.new("bevel", "BEVEL"); bv.width = 0.0002; bv.segments = 2; bv.limit_method = "ANGLE"; bv.angle_limit = math.radians(40)
    objs[p["name"]] = o

vis = [o for o in objs.values() if o["class"] != "ref"]
if not vis: raise SystemExit("nothing to show")
lo = Vector((1e9,) * 3); hi = Vector((-1e9,) * 3)
for o in vis:
    for c in o.bound_box:
        w = o.matrix_world @ Vector(c)
        lo = Vector(map(min, lo, w)); hi = Vector(map(max, hi, w))
centre = (lo + hi) / 2; size = hi - lo; radius = max(size) * 0.5

# ---------- stage: floor, world, lights
floor_z = lo.z - 0.04
bpy.ops.mesh.primitive_plane_add(size=max(size) * 14, location=(centre.x, centre.y, floor_z)); floor = bpy.context.object; floor.name = "Studio floor"
fm, fb = principled("Studio floor", (0.30, 0.31, 0.33), 0.45, 0.0, **{"Specular IOR Level": 0.4})
floor.data.materials.append(fm)
world = bpy.data.worlds.new("Studio"); scn.world = world; world.use_nodes = True
bg = world.node_tree.nodes["Background"]; bg.inputs["Color"].default_value = (0.34, 0.35, 0.38, 1); bg.inputs["Strength"].default_value = 0.45
LIGHTS = {}
def area(name, loc, energy, size_m, color=(1, 1, 1)):
    d = bpy.data.lights.new(name, "AREA"); d.energy = energy; d.size = size_m; d.color = color
    o = bpy.data.objects.new(name, d); scn.collection.objects.link(o); o.location = loc
    tgt = bpy.data.objects.new(name + " target", None); tgt.location = centre; scn.collection.objects.link(tgt)
    c = o.constraints.new("TRACK_TO"); c.target = tgt; c.track_axis = "TRACK_NEGATIVE_Z"; c.up_axis = "UP_Y"
    LIGHTS[name] = o
d = max(size) * 2.4
area("Key softbox", (centre.x - d, centre.y + d * 0.8, centre.z + d), 170 * (d / 0.8) ** 2 / 3, d * 1.1, (1.0, 0.96, 0.92))
area("Fill", (centre.x + d, centre.y + d * 0.6, centre.z + d * 0.5), 70 * (d / 0.8) ** 2 / 3, d * 1.4, (0.9, 0.95, 1.0))
area("Rim", (centre.x, centre.y - d * 1.2, centre.z + d * 0.7), 120 * (d / 0.8) ** 2 / 3, d * 0.8, (1.0, 1.0, 1.0))
area("Top", (centre.x, centre.y, centre.z + d * 1.6), 90 * (d / 0.8) ** 2 / 3, d * 1.6, (1.0, 1.0, 1.0))
area("Under", (centre.x + d * 0.3, centre.y + d * 0.5, centre.z - d * 1.3), 240 * (d / 0.8) ** 2 / 3, d * 1.8, (1.0, 0.98, 0.95))
area("Under fill", (centre.x - d * 0.9, centre.y - d * 0.4, centre.z - d * 0.9), 120 * (d / 0.8) ** 2 / 3, d * 1.4, (0.9, 0.95, 1.0))

# ---------- camera
cam_d = bpy.data.cameras.new("Review camera"); cam_d.lens = 70; cam_d.sensor_width = 36
cam = bpy.data.objects.new("Review camera", cam_d); scn.collection.objects.link(cam); scn.camera = cam
tgt = bpy.data.objects.new("Camera target", None); tgt.location = centre; scn.collection.objects.link(tgt)
tc = cam.constraints.new("TRACK_TO"); tc.target = tgt; tc.track_axis = "TRACK_NEGATIVE_Z"; tc.up_axis = "UP_Y"
VIEW = {  # direction from the target to the camera (+Y is the front of the robot), distance factor, show floor
    "hero": ((-0.62, 0.78, 0.50), 1.0, True), "rear": ((0.65, -0.78, 0.45), 1.0, True),
    "top": ((0.0, 0.001, 1.0), 0.8, True), "front": ((0.0, 1.0, 0.10), 1.0, True),
    "side": ((1.0, 0.0, 0.10), 1.0, True), "belly": ((-0.55, 0.62, -0.55), 1.0, False),
}
def _bounds_now():
    lo_ = Vector((1e9,) * 3); hi_ = Vector((-1e9,) * 3)
    for o in vis:
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c); lo_ = Vector(map(min, lo_, w)); hi_ = Vector(map(max, hi_, w))
    return lo_, hi_


def place(view):
    exploded = view.startswith("e_")
    if exploded: view = view[2:]
    scn.frame_set(EX_END if exploded else 1); bpy.context.view_layer.update()
    global centre, size
    if exploded:
        lo_, hi_ = _bounds_now(); centre = (lo_ + hi_) / 2; size = hi_ - lo_
    else:
        centre = (lo + hi) / 2; size = hi - lo
    v, f, fl = VIEW[view]; v = Vector(v).normalized()
    sph = size.length / 2.0   # bounding sphere radius
    tgt_c = centre
    if view.startswith("f_") and FOCUS:
        sph = FOCUS[1]; tgt_c = FOCUS[0]
    tgt.location = tgt_c
    vfov = 2 * math.atan((cam_d.sensor_width * 0.625 / 2) / cam_d.lens)
    cam.location = tgt_c + v * (sph / math.sin(vfov / 2) * (0.52 + 0.14 * f))
    floor.hide_render = not fl; floor.hide_viewport = not fl
    for n, lo_ in LIGHTS.items():
        lo_.hide_render = (n.startswith("Under") and view != "belly") or (not n.startswith("Under") and view == "belly" and n in ("Top", "Rim"))
    bpy.context.view_layer.update()

# ---------- exploded view: explode.json = {"frame_end": 40, "explode": {regex: [dx, dy, dz] mm}, "attach": [{id, a, pa, b, pb, pol, n}]}
EX = None
if explode_path and os.path.exists(explode_path):
    EX = json.load(open(explode_path))
EX_END = int(EX.get("frame_end", 40)) if EX else 1
if EX:
    import re as _re2
    from mathutils import Vector as _V
    scn.frame_start, scn.frame_end = 1, EX_END
    moved = set()
    for pat, off in EX["explode"].items():
        for n, o in objs.items():
            if _re2.search(pat, n):
                o.location = (0.0, 0.0, 0.0); o.keyframe_insert("location", frame=1)
                o.location = (off[0] / 1000.0, off[1] / 1000.0, off[2] / 1000.0); o.keyframe_insert("location", frame=EX_END)
                moved.add(n)
    # dotted attach lines (geometry nodes: resample the straight segment between two parented empties and instance small spheres; hidden when the parts are close)
    ng = bpy.data.node_groups.new("AttachDots", "GeometryNodeTree")
    I, O = ng.interface, ng.interface
    I.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    I.new_socket("Start", in_out="INPUT", socket_type="NodeSocketObject")
    I.new_socket("End", in_out="INPUT", socket_type="NodeSocketObject")
    sp_ = I.new_socket("Spacing", in_out="INPUT", socket_type="NodeSocketFloat"); sp_.default_value = 0.0032
    rd_ = I.new_socket("Radius", in_out="INPUT", socket_type="NodeSocketFloat"); rd_.default_value = 0.00075
    I.new_socket("Material", in_out="INPUT", socket_type="NodeSocketMaterial")
    N = ng.nodes; L = ng.links
    gin = N.new("NodeGroupInput"); gout = N.new("NodeGroupOutput")
    oa = N.new("GeometryNodeObjectInfo"); ob = N.new("GeometryNodeObjectInfo")
    for o_ in (oa, ob): o_.transform_space = "RELATIVE"
    L.new(gin.outputs["Start"], oa.inputs["Object"]); L.new(gin.outputs["End"], ob.inputs["Object"])
    line = N.new("GeometryNodeCurvePrimitiveLine")
    L.new(oa.outputs["Location"], line.inputs["Start"]); L.new(ob.outputs["Location"], line.inputs["End"])
    res = N.new("GeometryNodeResampleCurve"); res.mode = "LENGTH"
    L.new(line.outputs["Curve"], res.inputs["Curve"]); L.new(gin.outputs["Spacing"], res.inputs["Length"])
    ico = N.new("GeometryNodeMeshIcoSphere"); ico.inputs["Subdivisions"].default_value = 2
    L.new(gin.outputs["Radius"], ico.inputs["Radius"])
    dist = N.new("ShaderNodeVectorMath"); dist.operation = "DISTANCE"
    L.new(oa.outputs["Location"], dist.inputs[0]); L.new(ob.outputs["Location"], dist.inputs[1])
    mr = N.new("ShaderNodeMapRange"); mr.clamp = True
    mr.inputs["From Min"].default_value = 0.003; mr.inputs["From Max"].default_value = 0.012; mr.inputs["To Min"].default_value = 0.0; mr.inputs["To Max"].default_value = 1.0
    L.new(dist.outputs["Value"], mr.inputs["Value"])
    cxyz = N.new("ShaderNodeCombineXYZ")
    for k in ("X", "Y", "Z"): L.new(mr.outputs["Result"], cxyz.inputs[k])
    iop = N.new("GeometryNodeInstanceOnPoints")
    L.new(res.outputs["Curve"], iop.inputs["Points"]); L.new(ico.outputs["Mesh"], iop.inputs["Instance"]); L.new(cxyz.outputs["Vector"], iop.inputs["Scale"])
    sm = N.new("GeometryNodeSetMaterial")
    L.new(iop.outputs["Instances"], sm.inputs["Geometry"]); L.new(gin.outputs["Material"], sm.inputs["Material"])
    L.new(sm.outputs["Geometry"], gout.inputs["Geometry"])
    mat_dot = principled("Attach dots", (1.0, 0.85, 0.1), 0.4, 0.0, **{"Emission Strength": 1.2})[0]
    nd = mat_dot.node_tree.nodes; bsdf_ = next(n for n in nd if n.type == "BSDF_PRINCIPLED")
    try: bsdf_.inputs["Emission Color"].default_value = (1.0, 0.8, 0.05, 1)
    except Exception: pass
    mat_pos = principled("Magnet N", (0.9, 0.08, 0.08), 0.3, 0.6)[0]; mat_neg = principled("Magnet S", (0.1, 0.25, 0.95), 0.3, 0.6)[0]
    for a in EX["attach"]:
        if a["a"] not in objs or a["b"] not in objs: continue
        ends = []
        for key, pkey, pol in (("a", "pa", a["pol"]), ("b", "pb", -a["pol"])):
            e = bpy.data.objects.new(f"att_{a['id']}_{key}", None); e.empty_display_size = 0.0015
            scn.collection.objects.link(e); e.parent = objs[a[key]]
            e.location = _V(a[pkey]) / 1000.0
            ends.append(e)
            n = _V(a.get("n", (0, 0, 1))); n = n if key == "a" else -n
            bpy.ops.mesh.primitive_cylinder_add(radius=0.0023, depth=0.0009, vertices=24)
            d = bpy.context.object; d.name = f"mag_{a['id']}_{key}"; d.parent = objs[a[key]]
            d.location = _V(a[pkey]) / 1000.0; d.rotation_mode = "QUATERNION"; d.rotation_quaternion = n.to_track_quat("Z", "Y")
            d.data.materials.append(mat_pos if pol > 0 else mat_neg)
            for poly in d.data.polygons: poly.use_smooth = True
        lo_ = bpy.data.objects.new(f"attach_{a['id']}", bpy.data.meshes.new(f"attach_{a['id']}")); scn.collection.objects.link(lo_)
        mod = lo_.modifiers.new("Dots", "NODES"); mod.node_group = ng
        ids = {it.name: it.identifier for it in ng.interface.items_tree if getattr(it, "in_out", "") == "INPUT"}
        mod[ids["Start"]] = ends[0]; mod[ids["End"]] = ends[1]; mod[ids["Material"]] = mat_dot
        lo_["class"] = "attach"

# ---------- close-up framing on a focus group (regex on part names)
import re as _re
FOCUS = None
if focus:
    fobjs = [o for n, o in objs.items() if _re.search(focus, n) and o["class"] != "ref"]
    if fobjs:
        flo = Vector((1e9,) * 3); fhi = Vector((-1e9,) * 3)
        for o in fobjs:
            for c in o.bound_box:
                w = o.matrix_world @ Vector(c); flo = Vector(map(min, flo, w)); fhi = Vector(map(max, fhi, w))
        FOCUS = ((flo + fhi) / 2, (fhi - flo).length / 2)
VIEW.update({"f_iso": ((-0.7, 0.75, 0.45), 1.0, True), "f_front": ((0.0, 1.0, 0.05), 1.0, True), "f_side": ((1.0, 0.05, 0.1), 1.0, True),
             "f_under": ((-0.55, 0.65, -0.5), 1.0, False), "f_top": ((0.0, 0.001, 1.0), 1.0, True), "f_chin": ((0.35, 0.9, -0.35), 1.0, False)})

# ---------- render settings
r = scn.render; r.resolution_x = res_x; r.resolution_y = int(res_x * 0.625); r.resolution_percentage = 100; r.film_transparent = False
try:
    scn.view_settings.view_transform = "AgX"; scn.view_settings.look = "AgX - Medium High Contrast"
except Exception:
    scn.view_settings.view_transform = "Filmic"
if engine == "CYCLES":
    r.engine = "CYCLES"; scn.cycles.samples = samples
    scn.cycles.use_denoising = False  # this Blender build has no OpenImageDenoise: use samples and clamping instead
    scn.cycles.sample_clamp_indirect = 4.0; scn.cycles.sample_clamp_direct = 12.0; scn.cycles.caustics_reflective = False; scn.cycles.caustics_refractive = False
    scn.cycles.device = "CPU"; scn.cycles.use_adaptive_sampling = True; scn.cycles.adaptive_threshold = 0.01
    r.threads_mode = "AUTO"
else:
    r.engine = "BLENDER_EEVEE"; scn.eevee.taa_render_samples = samples; scn.eevee.use_gtao = True; scn.eevee.use_ssr = True
    scn.eevee.use_soft_shadows = True
r.image_settings.file_format = "PNG"
index = {"parts": {n: o["class"] for n, o in objs.items()}, "views": []}
if render:
    for i, v in enumerate(views, 1):
        if v.replace('e_', '', 1) not in VIEW: continue
        place(v); path = os.path.join(out_dir, f"{i:02d}_{v}.png"); r.filepath = path
        bpy.ops.render.render(write_still=True); index["views"].append(path); print("rendered", path, flush=True)
place("hero"); floor.hide_viewport = False; floor.hide_render = False
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out_dir, "drone_review.blend"))
json.dump(index, open(os.path.join(out_dir, "index.json"), "w"), indent=1)
