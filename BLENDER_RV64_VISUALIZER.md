# 3D RV64 CPU Visualizer

This Blender add-on turns assembly programs into an animated, inspectable RV64 CPU scene.
The initial execution engine implements the educational integer subset used by the project, including arithmetic, branches, jumps, loads/stores, and common register aliases.

## Install in Blender

1. Open Blender 3.6 or newer.
2. Choose **Edit > Preferences > Add-ons > Install**.
3. Select `blender_rv64_visualizer.py`.
4. Enable **RV64 CPU Visualizer**.
5. Open **3D Viewport > Sidebar (N) > RV64 CPU**.

## Run a program

1. Press **Build RV64 CPU Scene**.
2. Replace the assembly source in the panel.
3. Press **Compile and Load Assembly**.
4. Use **Step One Instruction** to execute and inspect each instruction.
5. Use **Reset Processor** to restore PC, registers, and memory state.

Labels, decimal/hexadecimal constants, comments beginning with `#`, and common RV64 register names are supported. The execution model currently treats the program counter as a byte address into the assembled instruction list.

## Example

```asm
li sp, 1024
li t0, 40
li t1, 2
loop:
    add t2, t0, t1
    sd t2, 0(sp)
    addi t0, t0, -1
    bne t0, zero, loop
```

The register towers represent `x0` through `x31`; values are displayed above them. The PC text above the board reports the active instruction address and last executed operation.

## Transistor-level view

Enable **Show estimated transistor instances** before pressing **Build RV64 CPU Scene**. This renders one instanced geometric device for every estimated transistor in each major block. The current counts are coarse architectural estimates; exact counts require gate synthesis and a standard-cell library. and does not represent physical transistors. Converting [rv32i_single_cycle.sv](./rv32i_single_cycle.sv) into a true transistor-level Blender model requires first synthesizing the RTL to gates and exporting a standard-cell netlist, then importing that netlist into Blender. A raw `logic [63:0]` register is not enough to recover the exact transistor layout because transistor count and placement depend on the synthesis library, optimization settings, and memory compiler.

A complete transistor rendering can contain hundreds of thousands to millions of individual devices, so Blender should display them as instanced geometry rather than independent mesh objects. The architectural scene should remain the default view; transistor details should be available on focused components or through an imported gate netlist.

## Roadmap

- Add synthesis-to-Blender import for Yosys gate netlists.
- Animate a data packet moving along wires during each instruction.
- Import machine-code `.hex` files generated from RISC-V assembly.
- Run the real SystemVerilog testbench through a Blender subprocess and replay traced state.
- Add camera presets, wave-style register history, and memory-grid inspection.
- Export an MP4 walkthrough of the complete execution.
