"""Mesh checks on the check STLs (run `swift run` first): python3 tools/check.py

- Board positions against KiCad's own 3D export, independent of Frame.bx/by (catches a mirrored model).
- No overlap between the parts of two joined modules; header pins fully in the neighbour's sockets.
- The bare board rises out of the shell along its normal without contact.
- Sliding a neighbour on along its board plane touches only where the latch tooth rides the guide pin.
- Solder jig: no overlap with the board, straight lift-out, stops in contact.
- Terminator module: its header side meets the contract, the embedded headers fit their pockets, lie below the
  embed pause and sit in the neighbour's sockets; nothing collides with the neighbour, joined or during slide-on.
- MCU module: its socket side meets the contract; shell, floor, socket board and parts don't overlap; it joins the
  last key module like a key module does; the socket board drops in; screws bite; the nano is held every way; the parts drop into the upturned shell; a USB-C
  plug fits.
- Clamp pads and rear stops, per connector body of the key module and MCU floors: they touch the body without
  overlap, the pad bears when the floor moves toward the board and the stop when the body moves into the module
  along the pin axis; they keep clear of the tails, the solder fillets and the staking glue; the floor's move onto
  the shell clears every body until its last 0.05 mm.
- JointSide contract: within the body, a joint side's cuts and parts stay in its reserved blocks, the shell has no
  features of its own there, and nothing but the joint's own parts sits in its keep-out.
Needs trimesh, manifold3d, lxml (scripts/setup-cloud.sh) and kicad-cli. Exits non-zero on a failure.
"""
import math, pathlib, re, subprocess, sys, tempfile
import numpy as np, trimesh, manifold3d as m3d

ROOT = pathlib.Path(__file__).resolve().parents[3]
CHECK, PCB = ROOT / "build/roamy-v4/check", ROOT / "electronics/KeyModule/KeyModule.kicad_pcb"
PARAMS = (ROOT / "case/roamy-v4/Sources/roamy-v4/Parameters.swift").read_text()
END_WALL = float(re.search(r"static let endWall = ([\d.]+)", PARAMS).group(1))
CLEARANCE, WALL = 0.2, 1.8                            # Parameters.swift
BOARD_X0, BOARD_Y0, BOARD_LENGTH = 70.55, 40.0, 100.0
failures = []

def man(name):
    if (CHECK / f"{name}.stl").stat().st_size <= 84:          # binary STL header and a zero count: nothing
        return m3d.Manifold()
    t = trimesh.load(CHECK / f"{name}.stl", process=True)
    return m3d.Manifold(m3d.Mesh(vert_properties=np.asarray(t.vertices, dtype=np.float32),
                                 tri_verts=np.asarray(t.faces, dtype=np.uint32)))

def overlap(a, b, move=(0, 0, 0)):
    return (a ^ b.translate(list(move))).volume()

def solid_at(m, points, r=0.05):
    return np.array([overlap(m, m3d.Manifold.cube([2 * r] * 3).translate(list(q - r))) > 1e-6 for q in points])

def expect(ok, text):
    print(("ok    " if ok else "FAIL  ") + text)
    if not ok:
        failures.append(text)

P = {n: man(n) for n in ["shell", "floor", "board", "bare-board", "right-shell", "right-floor", "right-board", "jig",
                             "terminator", "terminator-embedded", "terminator-embedded-print"]}

# KiCad cross-check. glTF is right-handed: x = KiCad x, y toward the front, z = KiCad y. Turn it front-up and
# place the board where the case holds it; nothing here goes through Frame.bx/by.
with tempfile.TemporaryDirectory() as tmp:
    glb = pathlib.Path(tmp) / "board.glb"
    subprocess.run(["kicad-cli", "pcb", "export", "glb", "--no-components", "--include-pads", "--output", str(glb), str(PCB)],
                   check=True, capture_output=True)
    scene = trimesh.load(glb)
    pads = []
    for node in scene.graph.nodes_geometry:
        transform, geometry = scene.graph[node]
        if "pad" in geometry:
            pads.append(trimesh.transformations.transform_points(scene.geometry[geometry].vertices, transform).mean(axis=0) * 1000)
g = np.array(pads)
p = np.c_[g[:, 0] - BOARD_X0 + WALL + CLEARANCE, -g[:, 2] + BOARD_Y0 + BOARD_LENGTH + END_WALL + CLEARANCE, g[:, 1]]
front = p[p[:, 2] > 0.8] * [1, 1, 0] + [0, 0, 1.6 + 0.3]
over = np.sum(~solid_at(P["jig"], front))
expect(over == len(front), f"jig: {over}/{len(front)} front pad pieces over pockets")
refs = {}
for m in re.finditer(r'\(footprint "[^"]+"(.*?)\n\t\)', PCB.read_text(), re.S):
    ref = re.search(r'\(property "Reference" "([^"]+)"', m.group(1)).group(1)
    refs[ref] = tuple(float(v) for v in re.search(r'\(at ([\d.\-]+) ([\d.\-]+)', m.group(1)).groups())
for prefix, x, z in [("J_LEFT", 0.5, -1.0), ("J_RIGHT", 20.3, -1.2)]:
    ys = [BOARD_Y0 + BOARD_LENGTH + END_WALL + CLEARANCE - refs[f"{prefix}{i}"][1] for i in (1, 2, 3)]
    pins = np.array([[x, y + d, z] for y in ys for d in (-2.54, 0, 2.54)])
    open_ = np.sum(~solid_at(P["shell"], pins))
    expect(open_ == len(pins), f"shell: {open_}/{len(pins)} {prefix} pins at wall openings")

# Two joined modules
pairs = [("shell", "board"), ("floor", "board"), ("shell", "floor"), ("shell", "right-shell"), ("shell", "right-board"),
         ("right-shell", "board"), ("floor", "right-floor"), ("floor", "right-board"), ("right-floor", "board"),
         ("shell", "right-floor"), ("right-shell", "floor")]
worst = max(overlap(P[a], P[b]) for a, b in pairs)
expect(worst < 1e-3, f"joined modules: largest overlap {worst:.4f} mm³")
pins = overlap(P["board"], P["right-board"])
expect(abs(pins - 9 * 0.64 ** 2 * 5.615) < 0.1, f"header pins in the neighbour's sockets: {pins:.2f} mm³ (9 × 0.64² × 5.6)")

worst = max(overlap(P["shell"], P["bare-board"], (0, 0, -d)) for d in np.arange(0, 16, 0.25))
expect(worst < 1e-3, f"board drops into the shell: largest overlap {worst:.4f} mm³")

a = math.radians(8)
along = np.array([math.cos(a), 0, -math.sin(a)])
touch = [d for d in np.arange(0, 9, 0.25) if overlap(P["shell"], P["right-shell"], along * d) > 1e-3]
others = max(overlap(P[x], P[y], along * d) for d in np.arange(0.25, 9, 0.25)
             for x, y in [("shell", "right-board"), ("board", "right-shell"), ("floor", "right-floor")])
expect(others < 1e-3 and touch and max(touch) <= 3.0,
       f"slide-on: shells touch only within {max(touch, default=0):.2f} mm of home (tooth), nothing else touches")

touch = [d for d in np.arange(0, 9, 0.25) if overlap(P["terminator"], P["right-shell"], along * d) > 1e-3]
expect(touch and max(touch) <= 3.0, f"terminator slide-on: touches only within {max(touch, default=0):.2f} mm of home (tooth)")

for move, what in [((0.15, 0, 0), "+x"), ((-0.15, 0, 0), "-x"), ((0, 0.15, 0), "+y"), ((0, -0.15, 0), "-y")]:
    expect(overlap(P["shell"], P["floor"], move) > 1e-3, f"floor: tabs locate it in the shell ({what} 0.15 mm collides)")
# M2 screws: shank through the floor's clearance, biting into the shell's pilot hole
screw_x = [float(v) for v in re.search(r"static let screwXs = \[([^\]]+)\]", PARAMS).group(1).split(",")]
screw_y = float(re.search(r"static let screwY = ([\d.]+)", PARAMS).group(1))
length = END_WALL * 2 + BOARD_LENGTH + 2 * CLEARANCE
shanks = [m3d.Manifold.cylinder(8, 1.0, 1.0, 32).translate([x, y, -8]) for x in screw_x for y in (screw_y, length - screw_y)]
expect(max(overlap(P["floor"], s_) for s_ in shanks) < 1e-3, f"screws: {len(shanks)} M2 shanks clear the floor")
expect(min(overlap(P["shell"], s_) for s_ in shanks) > 0.5, "screws: every shank bites into the shell")
# Tunnel floor: the key module floor thickened under the strap tunnels, in place of the plain one
T = {n: man(n) for n in ["tunnel-floor", "right-tunnel-floor", "tunnel-straps"]}
worst = max([overlap(T["tunnel-floor"], P[n]) for n in ["shell", "board", "right-shell", "right-floor", "right-board"]] +
            [overlap(T["right-tunnel-floor"], P[n]) for n in ["shell", "floor", "board", "terminator"]])
expect(worst < 1e-3, f"tunnel floor: no overlap with its own or either neighbour's parts (largest {worst:.4f} mm³)")
expect(max(overlap(T["tunnel-floor"], s_) for s_ in shanks) < 1e-3, f"tunnel floor: {len(shanks)} M2 shanks clear it")
heads = [m3d.Manifold.cylinder(7.3, 1.6, 1.6, 32).translate([x, y, -12]) for x in screw_x for y in (screw_y, length - screw_y)]
expect(max(overlap(T["tunnel-floor"], h, (0, 0, -0.05)) for h in heads) < 1e-3, "tunnel floor: a 3.2 mm screwdriver reaches every head (counterbores lean with the floor)")
expect(overlap(T["tunnel-floor"], T["tunnel-straps"]) < 1e-3, "tunnel floor: a strap 0.5 mm smaller than the tunnel passes through")
expect(overlap(P["jig"], P["bare-board"]) < 1e-3, "jig: no overlap with the board")
worst = max(overlap(P["jig"], P["bare-board"], (0, 0, -d)) for d in np.arange(0, 12, 0.25))
expect(worst < 1e-3, f"jig: board lifts straight out (largest overlap {worst:.4f} mm³)")
for move, what in [((-0.05, 0, 0), "socket mouth stops"), ((0.05, 0, 0), "header stops"), ((0, 0, 0.05), "floors")]:
    expect(overlap(P["jig"], P["bare-board"], move) > 1e-3, f"jig: {what} in contact")

# JointSide contract. Inside reserved, the shell is the outline minus the joint's cuts plus its parts; outside the body,
# the keep-out holds nothing but the joint's parts.
def contract(host, outline, sides):
    for side in sides:
        j = {k: man(f"{side}-joint-{k}") for k in ("reserved", "removed", "added", "keep-out")}
        region = outline ^ j["reserved"]
        expected = (region - j["removed"]) + (j["added"] ^ j["reserved"])
        got = P[host] ^ j["reserved"]
        stray = (got - expected).volume() + (expected - got).volume()
        expect(stray < 1e-3, f"{host}, {side} joint side: matches the joint inside reserved ({stray:.4f} mm³ differ)")
        spill = (((j["removed"] + j["added"]) ^ outline) - j["reserved"]).volume()
        expect(spill < 1e-3, f"{host}, {side} joint side: its cuts and parts stay in reserved within the body ({spill:.4f} mm³ outside)")
        intrusion = ((P[host] - j["added"]) ^ j["keep-out"]).volume()
        expect(intrusion < 1e-3, f"{host}, {side} joint side: keep-out clear of the {host} ({intrusion:.4f} mm³)")

contract("shell", man("shell-outline"), ("header", "socket"))

# Terminator module: key module frame, neighbour at the joint pose (right-*)
contract("terminator", man("terminator-outline"), ("header",))
expect(overlap(P["terminator"], P["terminator-embedded"]) < 1e-3, "terminator: headers and wire fit their pockets")
pause = float((CHECK / "terminator-pause.txt").read_text())
top = P["terminator-embedded-print"].bounding_box()[5]
expect(top <= pause, f"terminator: embedded parts below the pause ({top:.2f} ≤ {pause:.2f} mm)")
worst = max(overlap(P["terminator"], P[n]) for n in ["right-shell", "right-board", "right-floor"])
worst = max(worst, overlap(P["terminator-embedded"], P["right-shell"]))
expect(worst < 1e-3, f"terminator: no overlap with its neighbour ({worst:.4f} mm³)")
pins = overlap(P["terminator-embedded"], P["right-board"])
expect(abs(pins - 6 * 0.64 ** 2 * 5.615) < 0.1, f"terminator: header pins in the neighbour's sockets: {pins:.2f} mm³ (6 × 0.64² × 5.6)")

# MCU module: key module frame; right-* places it as the neighbour of the key module at the origin
for n in ["mcu-shell", "mcu-floor", "mcu-parts", "socket-board", "right-mcu-shell", "right-mcu-floor", "right-socket-board", "mcu-usb-plug"]:
    P[n] = man(n)
contract("mcu-shell", man("mcu-outline"), ("socket",))
pairs = [("mcu-shell", "mcu-floor"), ("mcu-shell", "socket-board"), ("mcu-floor", "socket-board"),
         ("mcu-parts", "mcu-shell"), ("mcu-parts", "mcu-floor"), ("mcu-parts", "socket-board")]
worst = max((overlap(P[a], P[b]), a, b) for a, b in pairs)
expect(worst[0] < 1e-3, f"MCU module: largest overlap {worst[0]:.4f} mm³ ({worst[1]} × {worst[2]})")
pairs = [(a, b) for a in ("shell", "floor", "board") for b in ("right-mcu-shell", "right-mcu-floor", "right-socket-board") if (a, b) != ("board", "right-socket-board")]
worst = max((overlap(P[a], P[b]), a, b) for a, b in pairs)
expect(worst[0] < 1e-3, f"MCU module joined to a key module: largest overlap {worst[0]:.4f} mm³ ({worst[1]} × {worst[2]})")
pins = overlap(P["board"], P["right-socket-board"])
expect(abs(pins - 9 * 0.64 ** 2 * 5.615) < 0.1, f"MCU module: header pins in its sockets: {pins:.2f} mm³ (9 × 0.64² × 5.6)")
touch = [d for d in np.arange(0, 9, 0.25) if overlap(P["shell"], P["right-mcu-shell"], along * d) > 1e-3]
expect(touch and max(touch) <= 3.0, f"MCU module slide-on: touches only within {max(touch, default=0):.2f} mm of home (tooth)")
worst = max(overlap(P["mcu-shell"], P["socket-board"], (0, 0, -d)) for d in np.arange(0, 16, 0.25))
expect(worst < 1e-3, f"MCU module: socket board drops into the shell (largest overlap {worst:.4f} mm³)")
shanks = [man(f"mcu-shank-{i}") for i in range(6)]
expect(max(overlap(P["mcu-floor"], s_) for s_ in shanks) < 1e-3, "MCU module: 6 M2 shanks clear the floor")
expect(min(overlap(P["mcu-shell"], s_) for s_ in shanks) > 0.5, "MCU module: every shank bites into the shell")
nano, up = man("mcu-nano"), np.array([math.sin(math.radians(2.94)), 0, math.cos(math.radians(2.94))])
held = [(P["mcu-shell"], up * 0.15, "up (port post)"), (P["mcu-floor"], -up * 0.05, "down (rib)"),
        (P["mcu-shell"], (0.2, 0, 0), "+x (guides)"), (P["mcu-shell"], (-0.2, 0, 0), "-x (guides)"),
        (P["mcu-shell"], (0, -0.15, 0), "back (stop)"), (P["mcu-shell"], (0, 0.15, 0), "forward (end wall)")]
for part, move, what in held:
    expect(overlap(part, nano, move) > 1e-3, f"MCU module: the nano is held {what}")
worst = max(overlap(P["mcu-shell"], P["mcu-parts"], -up * d) for d in np.arange(0, 12, 0.25))
expect(worst < 1e-3, f"MCU module: every part drops into the upturned shell (largest overlap {worst:.4f} mm³)")
expect(overlap(P["mcu-shell"], nano, up * 0.15) > 5, "MCU module: the prop holds the nano level, not only its port")
view = man("mcu-view")
for move, what in [((0, 0.5, 0), "+y"), ((0, -0.5, 0), "-y")]:
    expect(overlap(P["mcu-shell"], view, move) > 1, f"MCU module: the view is held at its {what} end")
for move, what in [((0.3, 0, 0), "into the bay"), ((-0.3, 0, 0), "into the socket wall")]:
    expect(overlap(P["mcu-shell"], P["socket-board"], move) > 1e-3, f"MCU module: the socket board is held {what}")
# MCU tunnel floor: the MCU floor thickened under the strap tunnels, in place of the plain one
U = {n: man(n) for n in ["mcu-tunnel-floor", "right-mcu-tunnel-floor", "mcu-tunnel-drivers"]}
worst = max([(overlap(U["mcu-tunnel-floor"], P[n]), n) for n in ["mcu-shell", "mcu-parts", "socket-board"]] +
            [(overlap(U["right-mcu-tunnel-floor"], P[n]), n) for n in ["shell", "floor", "board"]])
expect(worst[0] < 1e-3, f"MCU tunnel floor: no overlap with its own module's or its neighbour's parts (largest {worst[0]:.4f} mm³, {worst[1]})")
expect(max(overlap(U["mcu-tunnel-floor"], s_) for s_ in shanks) < 1e-3, "MCU tunnel floor: 6 M2 shanks clear it")
expect(overlap(U["mcu-tunnel-floor"], U["mcu-tunnel-drivers"]) < 1e-3, "MCU tunnel floor: a 3.2 mm screwdriver reaches every head")
expect(overlap(U["mcu-tunnel-floor"], T["tunnel-straps"]) < 1e-3, "MCU tunnel floor: a strap 0.5 mm smaller than the tunnel passes through")
inward = -np.array([math.cos(math.radians(2.94)), 0, -math.sin(math.radians(2.94))])
for part in ("switch", "reset"):
    m = man(f"mcu-{part}")
    for move, what in [(inward * 0.2, "when pressed"), ((0, 0.4, 0), "along +y"), ((0, -0.4, 0), "along -y")]:
        expect(overlap(P["mcu-shell"], m, move) > 1e-3, f"MCU module: the {part} is held {what}")
paths = man("mcu-wire-paths")
worst = max(overlap(P[n], paths) for n in ("mcu-shell", "mcu-floor", "socket-board", "mcu-parts"))
expect(worst < 1e-3, f"MCU module: wires can cross the board's bay-side edge ({worst:.4f} mm³ in the way)")
tongue = man("mcu-tongue")
expect(overlap(tongue, nano, -up * 0.15) > 1e-3 and overlap(tongue, P["mcu-floor"]) > 0.9 * tongue.volume(),
       "MCU module: the floor's tongue holds the port from below")
expect(overlap(P["mcu-shell"] + P["mcu-floor"], P["mcu-usb-plug"]) < 1e-3, "MCU module: a USB-C plug's overmould clears the end wall")

# Pointing module: key module frame; right-* is its header-side neighbour, and pointing-nb-* places it as the neighbour of
# the key module at the origin, which is then its socket-side neighbour.
for n in ["pointing-shell", "pointing-floor", "pointing-board", "pointing-sockets", "pointing-socket-tails", "pointing-pad",
          "pointing-switch", "pointing-switch-room", "pointing-front-room", "pointing-nb-shell", "pointing-nb-floor",
          "pointing-nb-sockets", "pointing-nb-pad"]:
    P[n] = man(n)
contract("pointing-shell", man("pointing-outline"), ("header", "pointing-socket"))
own = ["pointing-shell", "pointing-floor", "pointing-board", "pointing-sockets", "pointing-pad", "pointing-switch"]
worst = max((overlap(P[a], P[b]), a, b) for i, a in enumerate(own) for b in own[i + 1:])
expect(worst[0] < 1e-3, f"pointing module: largest overlap {worst[0]:.4f} mm³ ({worst[1]} × {worst[2]})")
for room, what in [("pointing-switch-room", "V's switch pins and their wires"), ("pointing-front-room", "the board's front parts under the pad"),
                   ("pointing-socket-tails", "the loose sockets' tails and feet")]:
    worst = max((overlap(P[room], P[n]), n) for n in own if n not in ("pointing-switch", "pointing-sockets"))
    expect(worst[0] < 1e-3, f"pointing module: room kept for {what} ({worst[0]:.4f} mm³, {worst[1]})")
pairs = [(a, b) for a in own for b in ("right-shell", "right-floor", "right-board") if (a, b) != ("pointing-board", "right-board")]
pairs += [(a, b) for a in ("shell", "floor", "board") for b in ("pointing-nb-shell", "pointing-nb-floor", "pointing-nb-sockets", "pointing-nb-pad")
          if (a, b) != ("board", "pointing-nb-sockets")]
worst = max((overlap(P[a], P[b]), a, b) for a, b in pairs)
expect(worst[0] < 1e-3, f"pointing module joined to a key module on each side: largest overlap {worst[0]:.4f} mm³ ({worst[1]} × {worst[2]})")
pins = overlap(P["pointing-board"], P["right-board"])
expect(abs(pins - 9 * 0.64 ** 2 * 5.615) < 0.1, f"pointing module: its header pins in the header-side neighbour's sockets: {pins:.2f} mm³ (9 × 0.64² × 5.6)")
pins = overlap(P["board"], P["pointing-nb-sockets"])
expect(abs(pins - 9 * 0.64 ** 2 * 5.615) < 0.1, f"pointing module: a key module's header pins in its loose sockets: {pins:.2f} mm³ (9 × 0.64² × 5.6)")
touch = [d for d in np.arange(0, 9, 0.25) if overlap(P["pointing-shell"], P["right-shell"], along * d) > 1e-3]
others = max(overlap(P[x], P[y], along * d) for d in np.arange(0.25, 9, 0.25)
             for x, y in [("pointing-shell", "right-board"), ("pointing-board", "right-shell"), ("pointing-floor", "right-floor")])
expect(others < 1e-3 and touch and max(touch) <= 3.0,
       f"pointing module, header side: slide-on touches only within {max(touch, default=0):.2f} mm of home (tooth)")
touch = [d for d in np.arange(0, 9, 0.25) if overlap(P["shell"], P["pointing-nb-shell"], along * d) > 1e-3]
others = max(overlap(P[x], P[y], along * d) for d in np.arange(0.25, 9, 0.25)
             for x, y in [("shell", "pointing-nb-sockets"), ("board", "pointing-nb-shell"), ("floor", "pointing-nb-floor")])
expect(others < 1e-3 and touch and max(touch) <= 3.0,
       f"pointing module, socket side: slide-on touches only within {max(touch, default=0):.2f} mm of home (tooth)")
worst = max(overlap(P["pointing-shell"], P["bare-board"], (0, 0, -d)) for d in np.arange(0, 16, 0.25))
expect(worst < 1e-3, f"pointing module: the board drops into the shell (largest overlap {worst:.4f} mm³)")
pu = np.array([float(v) for v in (CHECK / "pointing-up.txt").read_text().split()])
pup, palong = np.array([pu[0], 0, pu[1]]), np.array([pu[1], 0, -pu[0]])
worst = max(overlap(P["pointing-shell"], P["pointing-pad"], -pup * d) for d in np.arange(0, 16, 0.25))
expect(worst < 1e-3, f"pointing module: the pad drops into the upturned shell (largest overlap {worst:.4f} mm³)")
pad_mesh = trimesh.load(CHECK / "pointing-pad.stl")
skin, pad_clearance, gw, gd, gg = (float(re.search(rf"static let {n} = ([\d.]+)", PARAMS).group(1))
                                   for n in ("padSkin", "padClearance", "padGrooveWidth", "padGrooveDepth", "padGrooveGap"))
pad_c = pad_mesh.bounds.mean(axis=0)
plateau_point = pad_c + pup * ((pad_mesh.vertices @ pup).max() - pad_c @ pup + skin)
at = lambda y, depth: plateau_point + np.array([0, y - plateau_point[1], 0]) - pup * depth
groove_y = pad_mesh.bounds[0][1] - pad_clearance - gg - gw / 2
in_groove, past_groove, over_pad = solid_at(P["pointing-shell"], [at(groove_y, gd / 2), at(groove_y - gw, gd / 2),
                                                                   at(pad_mesh.bounds[0][1] + 5, skin / 2)])
expect(not in_groove and past_groove and over_pad,
       f"pointing module: groove {gw} wide, {gd} deep across the plateau at y {groove_y:.1f}, {gg} past the pad's pocket; "
       f"skin over the pad whole (groove empty {not in_groove}, plateau past it {past_groove}, skin {over_pad})")
for part, move, what in [("pointing-shell", pup * 0.05, "against the skin"), ("pointing-floor", -pup * 0.05, "down by the ribs"),
                         ("pointing-shell", palong * 0.4, "across (+)"), ("pointing-shell", -palong * 0.4, "across (-)"),
                         ("pointing-shell", (0, 0.4, 0), "along +y"), ("pointing-shell", (0, -0.4, 0), "along -y")]:
    expect(overlap(P[part], P["pointing-pad"], move) > 1e-3, f"pointing module: the pad is held {what}")
vup, vx = np.array([-math.sin(a), 0, math.cos(a)]), np.array([math.cos(a), 0, math.sin(a)])
for part, move, what in [("pointing-shell", vup * 0.05, "up by the socket wall"), ("pointing-floor", -vup * 0.05, "down by the clamp pads"),
                         ("pointing-floor", vx * 0.05, "into the module by the rear stops"), ("pointing-shell", (0, 0.15, 0), "along +y by the mouth slots"),
                         ("pointing-shell", (0, -0.15, 0), "along -y by the mouth slots"), ("pointing-floor", (0, 0.15, 0), "along +y by the cheeks"),
                         ("pointing-floor", (0, -0.15, 0), "along -y by the cheeks")]:
    expect(overlap(P[part], P["pointing-sockets"], move) > 1e-3, f"pointing module: the loose sockets are held {what}")
static = P["pointing-shell"] + P["pointing-board"] + P["pointing-pad"] + P["pointing-switch"]
moving = P["pointing-floor"] + P["pointing-sockets"]
worst = max((overlap(static, moving, (0, 0, -d)), d) for d in np.arange(0.05, 8, 0.05))
expect(worst[0] < 1e-3, f"pointing module: the floor with the sockets goes on along the board normal "
                        f"(largest overlap {worst[0]:.4f} mm³, {worst[1]:.2f} mm out)")
for move, what in [((0.15, 0, 0), "+x"), ((-0.15, 0, 0), "-x"), ((0, 0.15, 0), "+y"), ((0, -0.15, 0), "-y")]:
    expect(overlap(P["pointing-shell"], P["pointing-floor"], move) > 1e-3, f"pointing module: tabs locate the floor ({what} 0.15 mm collides)")
shanks = [man(f"pointing-shank-{i}") for i in range(6)]
expect(max(overlap(P["pointing-floor"], s_) for s_ in shanks) < 1e-3, "pointing module: 6 M2 shanks clear the floor")
expect(min(overlap(P["pointing-shell"], s_) for s_ in shanks) > 0.5, "pointing module: every shank bites into the shell")

# Clamp pads and rear stops. The floor goes on along the board normal (+z): its locating tabs and the shell's opening
# are parallel to z. The top's normal, 2.94° off, is checked too. Each body is checked on its own, in a box around its
# row and side. overlap() moves its second argument, so a floor d mm short of home is the board moved d mm away.
for n in ["connector-bodies", "connector-keep-out", "connector-staking"]:
    P[n] = man(n)
rows = [float(v) for v in re.search(r"static let rowYs = \[([^\]]+)\]", PARAMS).group(1).split(",")]
up = np.array([math.sin(math.radians(2.94)), 0, math.cos(math.radians(2.94))])
into = {"socket": np.array([1.0, 0, 0]), "header": np.array([-math.cos(a), 0, math.sin(a)])}   # away from the seam
approach = [((0, 0, 1), "the board normal"), (tuple(up), "the top's normal")]
for module, floor, board, sides in [("key module", "floor", "board", ("socket", "header")),
                                    ("MCU module", "mcu-floor", "socket-board", ("socket",)),
                                    ("pointing module", "pointing-floor", "pointing-board", ("header",))]:
    for side in sides:
        for i, r in enumerate(rows):
            y = END_WALL + CLEARANCE + BOARD_Y0 + BOARD_LENGTH - r
            x0, x1 = (-2, 12.4) if side == "socket" else (12.4, 24)
            box = m3d.Manifold.cube([x1 - x0, 12, 12]).translate([x0, y - 6, -9])
            f, body = P[floor] ^ box, P["connector-bodies"] ^ box
            name = f"{module}, {side} side, row {i + 1} (board y {r})"
            worst = overlap(f, body)
            expect(worst < 1e-3, f"{name}: pad and stop clear the body ({worst:.4f} mm³)")
            touch = overlap(f, body, (0, 0, -0.05))
            expect(touch > 1e-3, f"{name}: pad touches the body (floor 0.05 mm toward the board overlaps {touch:.4f} mm³)")
            touch = overlap(f, body, into[side] * 0.05)
            expect(touch > 1e-3, f"{name}: rear stop touches the body (body 0.05 mm along the pin axis overlaps {touch:.4f} mm³)")
            worst = overlap(f, P["connector-keep-out"] ^ box)
            expect(worst < 1e-3, f"{name}: clear of the tails by 0.3 mm and the feet by 0.6 mm ({worst:.4f} mm³)")
            worst = overlap(f, P["connector-staking"] ^ box)
            expect(worst < 1e-3, f"{name}: 0.5 mm free beside the body's long sides for staking ({worst:.4f} mm³)")
            for direction, what in approach:
                worst = max((overlap(f, body, np.array(direction) * d), d) for d in np.arange(0.05, 6, 0.05))
                expect(worst[0] < 1e-3, f"{name}: floor clears the body going on along {what} "
                                        f"(largest overlap {worst[0]:.4f} mm³, {worst[1]:.2f} mm out)")
    for direction, what in approach:
        worst = max((overlap(P[floor], P[board], np.array(direction) * d), d) for d in np.arange(0.05, 8, 0.05))
        expect(worst[0] < 1e-3, f"{module}: floor clears the board, its parts and tails going on along {what} "
                                f"(largest overlap {worst[0]:.4f} mm³, {worst[1]:.2f} mm out)")

sys.exit(1 if failures else 0)
