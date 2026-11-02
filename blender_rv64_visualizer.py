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


def text_object(name, body, location, size=0.18, parent=None, color=None):
    bpy.ops.object.text_add(location=location)
    obj = bpy.context.object
    obj.name, obj.data.body = name, body
    obj.data.align_x = "CENTER"
    obj.data.size = size
    obj.rotation_euler[0] = math.radians(90)
    if parent:
        obj.parent = parent
    if color:
        mat = material(name + " Material", color)
        obj.data.materials.append(mat)
    return obj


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
        "ALU": (-4, -1.8, 2, 3.2, 2.8),
        "Register File": (1.0, -1.7, 2, 5.5, 3.0),
        "Instruction Memory": (-1.0, 3.0, 2, 8.0, 1.4),
        "Data Memory": (4.8, 1.0, 2, 2.8, 4.0),
        "Control Unit": (-4.8, 1.1, 2, 2.0, 2.0),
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
    bpy.ops.mesh.primitive_plane_add(size=30, location=(0, 0, -0.25))
    bpy.context.object.name = "Work Bench"
    bpy.context.object.data.materials.append(material("Bench", (0.025, 0.03, 0.05), 0.15))

    substrate = material("Green Board", (0.025, 0.25, 0.09), 0.05, 0.5)
    dark = material("CPU Dark", (0.018, 0.025, 0.035), 0.5, 0.25)
    gold = material("Signal Gold", (1.0, 0.55, 0.05), 0.8, 0.2)
    blue = material("ALU Blue", (0.03, 0.25, 0.8), 0.4)
    board = cube("RV64 CPU Board", (0, 0, 0), (13, 8, 0.4), substrate)

    alu = cube("ALU", (-4, -1.8, 1), (3.2, 2.8, 1.0), blue)
    cube("Register File", (1.0, -1.7, 1), (5.5, 3.0, 1.0), dark)
    cube("Instruction Memory", (-1.0, 3.0, 1), (8.0, 1.4, 1.0), dark)
    cube("Data Memory", (4.8, 1.0, 1), (2.8, 4.0, 1.0), dark)
    cube("Control Unit", (-4.8, 1.1, 1), (2.0, 2.0, 1.0), dark)
    text_object("ALU Label", "RV64 ALU", (-4, -1.75, 1.55), 0.32, color=(0.8, 0.9, 1.0))
    text_object("RF Label", "32 × 64-bit registers", (1.0, -1.65, 1.55), 0.25, color=(0.9, 0.95, 1.0))
    text_object("IMEM Label", "PROGRAM / INSTRUCTION MEMORY", (-1.0, 3.0, 1.55), 0.22, color=(0.9, 0.95, 1.0))
    text_object("DMEM Label", "DATA MEMORY", (4.8, 1.0, 1.55), 0.22, color=(0.9, 0.95, 1.0))
    text_object("CU Label", "CONTROL", (-4.8, 1.15, 1.55), 0.22, color=(0.9, 0.95, 1.0))

    for index in range(32):
        row, column = divmod(index, 4)
        x = -0.8 + column * 1.05
        y = -0.9 - row * 0.30
        register = cube("x%d" % index, (x, y, 1.52), (0.85, 0.20, 0.12), gold if index else dark)
        register["register_index"] = index
        text_object("x%d value" % index, "0", (x, y, 1.62), 0.09, color=(1, 1, 1))

    pc = cube("Program Counter", (-4.6, 3.0, 1.55), (2.0, 0.55, 0.25), gold)
    text_object("PC Value", "PC: 0", (-4.6, 3.0, 1.75), 0.18, color=(1, 1, 1), parent=board)
    scene = bpy.context.scene
    scene["rv64_objects_created"] = True
    scene["rv64_board"] = board.name
    return alu, pc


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
        label = bpy.data.objects.get("x%d value" % index)
        if label:
            label.data.body = "0x%x" % (value & MASK64)
        register = bpy.data.objects.get("x%d" % index)
        if register:
            register.scale.z = 0.12 + (index and 0.16 * (abs(signed64(value)) % 8) / 8.0)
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
