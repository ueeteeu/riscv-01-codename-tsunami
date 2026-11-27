bl_info = {
    "name": "RV64 CPU Visualizer",
    "author": "Tsunami Project",
    "version": (1, 0, 0),
    "blender": (3, 6, 0),
    "category": "System",
    "description": "Build and animate an educational RV64 CPU, driven by assembly programs",
}

import bpy
import math
from mathutils import Vector

MASK64 = (1 << 64) - 1


def signed64(value):
    value &= MASK64
    return value - (1 << 64) if value & (1 << 63) else value


def signed32(value):
    value &= 0xffffffff
    return value - 0x100000000 if value & 0x80000000 else value


class RV64Program:
    def __init__(self, source):
        self.source = source
        self.labels = {}
        self.instructions = []
        self.pc = 0
        self.registers = [0] * 32
        self.memory = {}
        self.steps = 0
        self.last = "reset"
        self.parse()

    def parse(self):
        raw = []
        for line in self.source.splitlines():
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            while ":" in line:
                label, remainder = line.split(":", 1)
                if " " in label:
                    break
                self.labels[label.strip()] = len(raw) * 4
                line = remainder.strip()
                if not line:
                    break
            if line:
                raw.append(line)

        for line in raw:
            parts = line.replace(",", " ").replace("(", " ").replace(")", " ").split()
            if not parts:
                continue
            op = parts[0].lower()
            self.instructions.append((op, parts[1:]))

    def register(self, name):
        name = name.lower()
        if name == "zero": return 0
        if name.startswith("x") and name[1:].isdigit(): return int(name[1:])
        aliases = {"ra": 1, "sp": 2, "gp": 3, "tp": 4,
                   **{"t%d" % i: 5 + i for i in range(3)},
                   "s0": 8, "fp": 8, "s1": 9,
                   **{"a%d" % i: 10 + i for i in range(8)},
                   **{"s%d" % i: 16 + i for i in range(2, 12)},
                   "t3": 28, "t4": 29, "t5": 30, "t6": 31}
        if name in aliases: return aliases[name]
        if name.startswith("r") and name[1:].isdigit(): return int(name[1:])
        raise ValueError("unknown register %s" % name)

    def immediate(self, token):
        token = token.strip()
        if token in self.labels:
            return self.labels[token]
        return int(token, 0)

    def reset(self):
        self.pc = 0
        self.registers = [0] * 32
        self.memory = {}
        self.steps = 0
        self.last = "reset"

    def set_reg(self, name, value):
        index = self.register(self.resolve_reg(name))
        if index:
            self.registers[index] = value & MASK64

    def resolve_reg(self, name):
        return name

    def get(self, name):
        return self.registers[self.register(name)]

    def load(self, address, size):
        address &= MASK64
        value = 0
        for offset in range(size):
            value |= (self.memory.get(address + offset, 0) & 0xff) << (8 * offset)
        return value

    def store(self, address, size, value):
        address &= MASK64
        for offset in range(size):
            self.memory[address + offset] = (value >> (8 * offset)) & 0xff

    def step(self):
        if self.pc < 0 or self.pc // 4 >= len(self.instructions):
            self.last = "program ended"
            return False
        if self.steps >= 100000:
            self.last = "execution limit reached"
            return False

        op, args = self.instructions[self.pc // 4]
        next_pc = self.pc + 4
        try:
            if op == "li":
                self.set_reg(args[0], self.immediate(args[1]))
            elif op in ("mv", "sext.w"):
                self.set_reg(args[0], self.get(args[1]))
            elif op == "addi":
                self.set_reg(args[0], signed64(self.get(args[1]) + self.immediate(args[2])))
            elif op == "addiw":
                value = (self.get(args[1]) + self.immediate(args[2])) & 0xffffffff
                self.set_reg(args[0], value - 0x100000000 if value & 0x80000000 else value)
            elif op in ("add", "sub", "xor", "or", "and"):
                a, b = self.get(args[1]), self.get(args[2])
                value = {"add": a + b, "sub": a - b, "xor": a ^ b, "or": a | b, "and": a & b}[op]
                self.set_reg(args[0], value)
            elif op in ("sll", "srl", "sra"):
                a, shift = self.get(args[1]), self.get(args[2]) & 63
                value = {"sll": a << shift, "srl": a >> shift, "sra": signed64(a) >> shift}[op]
                self.set_reg(args[0], value)
            elif op in ("slli", "srli", "srai"):
                a, shift = self.get(args[1]), self.immediate(args[2]) & 63
                value = {"slli": a << shift, "srli": a >> shift, "srai": signed64(a) >> shift}[op]
                self.set_reg(args[0], value)
            elif op in ("beq", "bne", "blt", "bge"):
                a, b = self.get(args[0]), self.get(args[1])
                taken = {"beq": a == b, "bne": a != b, "blt": signed64(a) < signed64(b), "bge": signed64(a) >= signed64(b)}[op]
                if taken:
                    token = args[2]
                    try:
                        next_pc = self.pc + int(token, 0)
                    except ValueError:
                        next_pc = self.labels[token]
            elif op in ("jal", "j"):
                if op == "j":
                    target = args[0]
                else:
                    self.set_reg(args[0], self.pc + 4)
                    target = args[1]
                next_pc = self.labels.get(target, self.immediate(target))
            elif op == "jalr":
                target = (self.get(args[1]) + self.immediate(args[2])) & MASK64
                self.set_reg(args[0], self.pc + 4)
                next_pc = target & ~1
            elif op == "ret":
                next_pc = self.registers[1]
            elif op in ("lb", "lbu", "lh", "lhu", "lw", "lwu", "ld"):
                size = {"lb": 1, "lbu": 1, "lh": 2, "lhu": 2, "lw": 4, "lwu": 4, "ld": 8}[op]
                offset, base = int(args[1], 0), args[2]
                value = self.load(self.get(base) + offset, size)
                if op in ("lb", "lh", "lw"):
                    bits = size * 8
                    value &= (1 << bits) - 1
                    if value & (1 << (bits - 1)): value -= 1 << bits
                self.set_reg(args[0], value)
            elif op in ("sb", "sh", "sw", "sd"):
                size = {"sb": 1, "sh": 2, "sw": 4, "sd": 8}[op]
                offset, base = int(args[1], 0), args[2]
                self.store(self.get(base) + offset, size, self.get(args[0]))
            elif op == "nop":
                pass
            elif op in ("ecall", "ebreak"):
                self.last = op
            else:
                raise ValueError("unsupported instruction: %s" % op)
        except (IndexError, KeyError, ValueError) as error:
            self.last = str(error)
            return False

        self.pc = next_pc & MASK64
        self.steps += 1
        self.last = "%s  pc=%d" % (op, self.pc)
        return True


def material(name, color, metallic=0.0, roughness=0.35):
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1.0)
    mat.use_nodes = True
    mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (*color, 1.0)
    mat.node_tree.nodes["Principled BSDF"].inputs["Metallic"].default_value = metallic
    mat.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = roughness
    return mat


def cube(name, location, scale, mat, parent=None):
    bpy.ops.mesh.primitive_cube_add(size=1, location=location)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = scale
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.data.materials.append(mat)
    if parent:
        obj.parent = parent
    return obj


def text_object(name, body, location, size=0.18, parent=None, color=None, rotation=90):
    bpy.ops.object.text_add(location=location)
    obj = bpy.context.object
    obj.name, obj.data.body = name, body
    obj.data.align_x = "CENTER"
    obj.data.size = size
    obj.rotation_euler[0] = math.radians(rotation)
    if parent:
        obj.parent = parent
    if color:
        mat = material(name + " Material", color)
        obj.data.materials.append(mat)
    return obj


def trace(name, points, mat, width=0.035):
    curve = bpy.data.curves.new(name + " Path", "CURVE")
    curve.dimensions = "3D"
    curve.bevel_depth = width
    curve.bevel_resolution = 3
    spline = curve.splines.new("POLY")
    spline.points.add(len(points) - 1)
    for point, position in zip(spline.points, points):
        point.co = (*position, 1.0)
    obj = bpy.data.objects.new(name, curve)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(mat)
    return obj


def rounded_edges(obj, width=0.06):
    bevel = obj.modifiers.new("Soft package edges", "BEVEL")
    bevel.width = width
    bevel.segments = 3


def setup_render_camera():
    scene = bpy.context.scene
    target = Vector((1.2, 0, 0.45))
    bpy.ops.object.camera_add(location=(21, -26, 29))
    camera = bpy.context.object
    camera.name = "CPU Render Camera"
    camera.data.lens = 45
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = camera

    for name, location, energy, size in (
        ("Key Softbox", (0, -13, 22), 2600, 13),
        ("Rim Softbox", (5, 12, 18), 2100, 11),
        ("Fill Softbox", (-16, -2, 12), 1500, 10),
    ):
        bpy.ops.object.light_add(type="AREA", location=location)
        light = bpy.context.object
        light.name = name
        light.data.energy = energy
        light.data.shape = "DISK"
        light.data.size = size
        light.rotation_euler = (Vector((1, 0, 0.4)) - light.location).to_track_quat("-Z", "Y").to_euler()

    world = scene.world or bpy.data.worlds.new("CPU Render World")
    scene.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.018, 0.025, 0.045, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.35
    scene.render.resolution_x = 1920
    scene.render.resolution_y = 1080
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"


TRANSISTOR_ESTIMATES = {
    "ALU": 12000,
    "Register File": 65536,
    "Instruction Memory": 262144,
    "Data Memory": 524288,
    "Control Unit": 8000,
}


def build_estimated_transistor_view():
    """Create instanced placeholders for the estimated physical transistor count.

    These are intentionally labelled estimates: exact transistor geometry requires
    a synthesized gate netlist and standard-cell library.
    """
    areas = {
        "ALU": (-6.7, 0, 1.8, 3.2, 1.8),
        "Register File": (-2.25, 0, 1.8, 3.2, 1.8),
        "Instruction Memory": (12.25, 0, 1.8, 3.2, 2.8),
        "Data Memory": (12.25, 0, 1.8, 3.2, 2.8),
        "Control Unit": (6.7, 4, 1.8, 3.2, 1.8),
    }
    transistor_n = material("Transistor N", (0.04, 0.12, 0.8), 0.7)
    transistor_p = material("Transistor P", (0.75, 0.12, 0.04), 0.7)
    collection = bpy.data.collections.new("Estimated Transistors")
    bpy.context.scene.collection.children.link(collection)

    prototype_n = cube("NMOS prototype", (0, 0, -20), (0.035, 0.035, 0.035), transistor_n)
    prototype_p = cube("PMOS prototype", (0, 0, -20), (0.035, 0.035, 0.035), transistor_p)
    prototype_n.hide_render = prototype_n.hide_set = True
    prototype_p.hide_render = prototype_p.hide_set = True
    for prototype in (prototype_n, prototype_p):
        for collection_ in list(prototype.users_collection):
            collection_.objects.unlink(prototype)
        collection.objects.link(prototype)

    for name, (cx, cy, cz, width, depth) in areas.items():
        count = TRANSISTOR_ESTIMATES[name]
        import bpy as _bpy
        points_mesh = _bpy.data.meshes.new(name + " transistor points")
        points_object = _bpy.data.objects.new(name + " transistor instances", points_mesh)
        collection.objects.link(points_object)
        points_object.location = (cx, cy, cz)
        positions = []
        for index in range(count):
            column = index % 260
            row = index // 260
            positions.append((
                (column / 259.0 - 0.5) * width,
                (row % 220 - 109.5) * 0.012,
                (row // 220) * 0.012,
            ))
        points_mesh.from_pydata(positions, [], [])
        points_mesh.update()
        modifier = points_object.modifiers.new("Instanced transistor symbols", "NODES")
        nodes = modifier.node_group = _bpy.data.node_groups.new(name + " transistor geometry", "GeometryNodeTree")
        nodes.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        nodes.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        input_node = nodes.nodes.new("NodeGroupInput")
        output_node = nodes.nodes.new("NodeGroupOutput")
        points_node = nodes.nodes.new("GeometryNodeMeshToPoints")
        points_node.mode = "VERTICES"
        instance_node = nodes.nodes.new("GeometryNodeInstanceOnPoints")
        object_node = nodes.nodes.new("GeometryNodeObjectInfo")
        object_node.inputs["Object"].default_value = prototype_n if (index % 2 == 0 or name == "Instruction Memory") else prototype_p
        nodes.links.new(input_node.outputs["Geometry"], points_node.inputs["Mesh"])
        nodes.links.new(points_node.outputs["Points"], instance_node.inputs["Points"])
        nodes.links.new(object_node.outputs["Instance"], instance_node.inputs["Instance"])
        nodes.links.new(instance_node.outputs["Instances"], output_node.inputs["Geometry"])
        points_object["transistor_estimate"] = count
        text_object(name + " Transistor Count", "ESTIMATED %d TRANSISTORS" % count,
                    (cx, cy - depth * 0.65, cz + 0.25), 0.10,
                    color=(0.8, 1.0, 1.0))


DEFAULT_PROGRAM = """li sp, 1024
li t0, 40
li t1, 2
loop:
    add t2, t0, t1
    sd t2, 0(sp)
    addi t0, t0, -1
    bne t0, zero, loop
# t2 contains the final value
"""


def ensure_scene():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    bpy.ops.mesh.primitive_plane_add(size=44, location=(1.2, 0, -0.31))
    bpy.context.object.name = "Work Bench"
    bpy.context.object.data.materials.append(material("Bench", (0.025, 0.03, 0.05), 0.15))

    substrate = material("Green Board", (0.025, 0.25, 0.09), 0.05, 0.5)
    package = material("CPU Package", (0.018, 0.025, 0.035), 0.5, 0.25)
    gold = material("Signal Gold", (1.0, 0.55, 0.05), 0.8, 0.2)
    blue = material("ALU Blue", (0.03, 0.25, 0.8), 0.4)
    teal = material("Control Teal", (0.025, 0.38, 0.34), 0.35)
    violet = material("System Violet", (0.28, 0.12, 0.52), 0.35)
    silver = material("Memory Silver", (0.35, 0.42, 0.5), 0.65, 0.24)
    board = cube("RV64 CPU Carrier Board", (1.2, 0, 0), (31, 17, 0.5), substrate)
    rounded_edges(board, 0.18)
    die = cube("rv32i_single_cycle Core Package", (0, 0, 0.37), (19.5, 14.5, 0.26), package)
    rounded_edges(die, 0.14)
    text_object("Core Package Marking", "RV64 SINGLE-CYCLE CORE  |  ARCHITECTURAL VIEW",
                (0, -6.94, 0.55), 0.22, color=(0.85, 0.92, 1.0))

    x_positions = (-6.7, -2.25, 2.25, 6.7)
    y_positions = (4.0, 0.0, -4.0)
    blocks = (
        ("Program Counter", "PC / SEQUENCER", "Next PC, branch and trap flow", 0, 0, teal),
        ("Instruction Fetch", "FETCH / FAULTS", "Instruction address and access checks", 1, 0, teal),
        ("Compressed Decoder", "RV32C EXPANSION", "16-bit instruction decompression", 2, 0, teal),
        ("Instruction Decoder", "DECODE / CONTROL", "Opcode decode and control signals", 3, 0, teal),
        ("Integer Datapath", "INTEGER ALU / DATA", "RV64I arithmetic, shifts, addresses", 0, 1, blue),
        ("Register File", "INTEGER REGISTER FILE", "32 x 64-bit architectural registers", 1, 1, blue),
        ("Bit Manipulation Unit", "BITMANIP UNIT", "Zba / Zbb / Zbs / Zicond subset", 2, 1, blue),
        ("Atomic Unit", "ATOMIC RESERVATION", "LR / SC and AMO decision state", 3, 1, blue),
        ("Floating Point Units", "FP REGISTER FILE + RV32F/D", "Simulation-oriented FP execution", 0, 2, violet),
        ("Machine CSRs", "CSR / TRAPS / PMP", "M/S state, interrupts, counters, FCSR", 1, 2, violet),
        ("Address Translation", "Sv32 MMU / TLB", "Fetch, data, PTE translation path", 2, 2, violet),
        ("Writeback", "WRITEBACK / NEXT PC", "Result selection and state updates", 3, 2, teal),
    )
    block_locations = {}
    for object_name, label, detail, column, row, accent in blocks:
        x, y = x_positions[column], y_positions[row]
        block_locations[object_name] = (x, y)
        body = cube(object_name, (x, y, 0.97), (3.9, 2.65, 0.94), package)
        body["rtl_block"] = object_name
        rounded_edges(body)
        cube(object_name + " Inset", (x, y + 0.55, 1.47), (3.25, 1.05, 0.12), accent)
        for slot in range(4):
            cube("%s Detail %d" % (object_name, slot + 1),
                 (x - 1.25 + slot * 0.83, y + 0.56, 1.56),
                 (0.48, 0.45, 0.08), package)
        text_object(object_name + " Label", label, (x, y - 1.335, 1.0),
                    0.20, color=(0.9, 0.96, 1.0))
        text_object(object_name + " Detail Label", detail, (x, y - 1.337, 0.76),
                    0.105, color=(0.55, 0.78, 0.88))

    register_x, register_y = block_locations["Register File"]
    for index in range(32):
        row, column = divmod(index, 8)
        x = register_x - 1.52 + column * 0.435
        y = register_y + 0.76 - row * 0.36
        register = cube("x%d" % index, (x, y, 1.56), (0.34, 0.25, 0.07),
                        gold if index else silver)
        register["register_index"] = index
        text_object("x%d value" % index, "0", (x, y, 1.602), 0.052,
                    color=(1, 1, 1), rotation=0)

    wire = material("Data Bus Gold", (1.0, 0.48, 0.06), 0.72, 0.22)
    control_wire = material("Control Bus Cyan", (0.1, 0.78, 0.92), 0.55, 0.22)
    for row in range(3):
        y = y_positions[row]
        for column in range(3):
            left = x_positions[column] + 1.96
            right = x_positions[column + 1] - 1.96
            trace("Pipeline Bus R%d C%d" % (row, column),
                  ((left, y, 1.49), (right, y, 1.49)), wire)
    for column in range(4):
        x = x_positions[column]
        for row in range(2):
            top = y_positions[row] - 1.34
            bottom = y_positions[row + 1] + 1.34
            trace("Control Interconnect C%d R%d" % (column, row),
                  ((x, top, 1.49), (x, bottom, 1.49)), control_wire, 0.025)

    memory = cube("rv32i_memory Simulation Memory", (12.25, 0, 0.92), (4.1, 6.3, 0.86), package)
    memory["integration_boundary"] = "Simulation wrapper, external to rv32i_single_cycle"
    rounded_edges(memory, 0.12)
    cube("Memory Inset", (12.25, 0.55, 1.4), (3.4, 3.8, 0.12), silver)
    for row, label in enumerate(("INSTRUCTION", "DATA", "PTE SIDEBAND")):
        y = 1.45 - row * 1.15
        cube("Memory Bank %d" % row, (12.25, y, 1.51), (2.8, 0.72, 0.08), teal)
        text_object("Memory Bank Label %d" % row, label,
                    (12.25, y - 0.02, 1.56), 0.12, color=(1, 1, 1), rotation=0)
    text_object("Simulation Memory Marking", "rv32i_memory\nSIMULATION WRAPPER",
                (12.25, -3.18, 0.98), 0.20, color=(0.9, 0.96, 1.0))

    bus_y = (2.0, 0.0, -2.0)
    for index, (label, y) in enumerate(zip(("INSTRUCTION", "DATA", "PTE"), bus_y)):
        trace(label + " Memory Bus",
              ((9.76, y, 1.35), (10.18, y, 1.35)), wire if index == 1 else control_wire, 0.04)
        text_object(label + " Bus Label", label, (9.97, y + 0.27, 1.38),
                    0.085, color=(0.9, 0.96, 1.0))

    io_header = cube("Clock Reset Interrupt Time Header", (-11.55, 0, 0.78),
                     (1.2, 6.2, 0.85), package)
    rounded_edges(io_header, 0.1)
    for index in range(12):
        y = -2.65 + index * 0.48
        cube("I/O Contact %02d" % index, (-11.55, y, 1.27), (0.38, 0.24, 0.12), gold)
    text_object("External Inputs Label", "PLATFORM I/O\nCLK  RESET\nIRQ  TIME",
                (-11.55, -3.16, 0.82), 0.16, color=(0.9, 0.96, 1.0))

    pc_x, pc_y = block_locations["Program Counter"]
    pc = bpy.data.objects["Program Counter"]
    text_object("PC Value", "PC: 0", (pc_x, pc_y - 1.34, 0.56),
                0.12, color=(1, 1, 1))
    scene = bpy.context.scene
    scene["rv64_objects_created"] = True
    scene["rv64_board"] = die.name
    setup_render_camera()
    return bpy.data.objects["Integer Datapath"], pc


class RV64BuildScene(bpy.types.Operator):
    bl_idname = "rv64.build_scene"
    bl_label = "Build RV64 CPU Scene"
    def execute(self, context):
        ensure_scene()
        if context.scene.rv64_show_transistors:
            build_estimated_transistor_view()
        self.report({"INFO"}, "RV64 CPU scene created")
        return {"FINISHED"}


class RV64LoadProgram(bpy.types.Operator):
    bl_idname = "rv64.load_program"
    bl_label = "Compile and Load Assembly"
    def execute(self, context):
        try:
            vm = RV64Program(context.scene.rv64_source)
            context.scene["rv64_vm"] = 0
            context.window_manager.rv64_vm = vm
            vm.reset()
            context.scene.rv64_status = "%d instructions loaded" % len(vm.instructions)
            ensure_register_display(context)
            return {"FINISHED"}
        except Exception as error:
            self.report({"ERROR"}, str(error))
            context.scene.rv64_status = str(error)
            return {"CANCELLED"}


class RV64Step(bpy.types.Operator):
    bl_idname = "rv64.step"
    bl_label = "Step One Instruction"
    def execute(self, context):
        vm = getattr(context.window_manager, "rv64_vm", None)
        if vm is None:
            bpy.ops.rv64.load_program()
            vm = getattr(context.window_manager, "rv64_vm", None)
        if vm and vm.step():
            update_visuals(context, vm)
        else:
            context.scene.rv64_status = vm.last if vm else "load a program first"
        return {"FINISHED"}


class RV64Reset(bpy.types.Operator):
    bl_idname = "rv64.reset"
    bl_label = "Reset Processor"
    def execute(self, context):
        vm = getattr(context.window_manager, "rv64_vm", None)
        if vm:
            vm.reset()
            update_visuals(context, vm)
        return {"FINISHED"}


def ensure_register_display(context):
    vm = getattr(context.window_manager, "rv64_vm", None)
    if vm:
        update_visuals(context, vm)


def update_visuals(context, vm):
    for index, value in enumerate(vm.registers):
        value_label = bpy.data.objects.get("x%d value" % index)
        if value_label:
            value_label.data.body = "0x%x" % (value & MASK64)
            value_label.data.size = min(0.052, 0.5 / len(value_label.data.body))
        register = bpy.data.objects.get("x%d" % index)
        if register:
            register.dimensions.z = 0.07 + (index and 0.14 * (abs(signed64(value)) % 8) / 8.0)
            if value_label:
                value_label.location.z = register.location.z + register.dimensions.z / 2 + 0.008
    pc = bpy.data.objects.get("PC Value")
    if pc:
        pc.data.body = "PC: %d   %s" % (vm.pc, vm.last)
    context.scene.rv64_status = vm.last
    context.scene.rv64_steps = vm.steps


class RV64Panel(bpy.types.Panel):
    bl_label = "RV64 Interactive CPU"
    bl_idname = "RV64_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "RV64 CPU"
    def draw(self, context):
        layout = self.layout
        layout.operator("rv64.build_scene", icon="MESH_CUBE")
        layout.prop(context.scene, "rv64_show_transistors", text="Show estimated transistor instances")
        layout.separator()
        layout.label(text="Assembly source:")
        layout.prop(context.scene, "rv64_source", text="")
        layout.operator("rv64.load_program", icon="FILE_NEW")
        row = layout.row()
        row.operator("rv64.step", icon="PLAY_REVERSE")
        row.operator("rv64.reset", icon="LOOP_BACK")
        layout.label(text=context.scene.rv64_status)
        layout.label(text="Steps: %d" % context.scene.rv64_steps)


classes = (RV64BuildScene, RV64LoadProgram, RV64Step, RV64Reset, RV64Panel)


def register():
    bpy.types.Scene.rv64_source = bpy.props.StringProperty(name="Assembly", default=DEFAULT_PROGRAM)
    bpy.types.Scene.rv64_show_transistors = bpy.props.BoolProperty(name="Transistors", default=False)
    bpy.types.Scene.rv64_status = bpy.props.StringProperty(default="Build scene, then load a program")
    bpy.types.Scene.rv64_steps = bpy.props.IntProperty(default=0)
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    for name in ("rv64_source", "rv64_show_transistors", "rv64_status", "rv64_steps"):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)


if __name__ == "__main__":
    register()
