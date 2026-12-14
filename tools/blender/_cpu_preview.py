# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional CPU-only renderer for headless machines with unreliable graphics drivers."""
import os
from contextlib import contextmanager

import bpy


@contextmanager
def preview(scene, *, solid=True):
    if os.environ.get("AVATAR_PIPELINE_CPU_RENDER") != "1":
        yield
        return
    layer = bpy.context.view_layer
    engine, override = scene.render.engine, layer.material_override
    cycles = scene.cycles
    settings = (cycles.device, cycles.samples, cycles.use_denoising)
    material = None
    try:
        scene.render.engine = "CYCLES"
        cycles.device, cycles.samples, cycles.use_denoising = "CPU", 4, False
        if solid:
            # Studio-like facing gradient in object colours. No dependence on
            # lights, external textures or the garment's shader.
            material = bpy.data.materials.new("Fit preview")
            material.use_nodes = True
            nodes, links = material.node_tree.nodes, material.node_tree.links
            info = nodes.new("ShaderNodeObjectInfo")
            geo = nodes.new("ShaderNodeNewGeometry")
            facing = nodes.new("ShaderNodeVectorMath")
            facing.operation = "DOT_PRODUCT"
            links.new(geo.outputs["Normal"], facing.inputs[0])
            links.new(geo.outputs["Incoming"], facing.inputs[1])
            ramp = nodes.new("ShaderNodeMapRange")
            ramp.inputs["To Min"].default_value = .20
            ramp.inputs["To Max"].default_value = 1.15
            links.new(facing.outputs["Value"], ramp.inputs["Value"])
            emit = nodes.new("ShaderNodeEmission")
            links.new(info.outputs["Color"], emit.inputs["Color"])
            links.new(ramp.outputs["Result"], emit.inputs["Strength"])
            links.new(emit.outputs[0], nodes.get("Material Output").inputs["Surface"])
            layer.material_override = material
        yield
    finally:
        layer.material_override = override
        if material:
            bpy.data.materials.remove(material)
        cycles.device, cycles.samples, cycles.use_denoising = settings
        scene.render.engine = engine
