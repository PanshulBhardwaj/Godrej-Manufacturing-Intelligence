from human import *
import numpy as np
def scene(w=1100,h=620,spp=32,span=.60,mir=False):
    s=bpy.context.scene; s.render.engine='CYCLES'; s.cycles.samples=spp; s.cycles.use_denoising=True; s.cycles.denoiser='OPENIMAGEDENOISE'; s.render.film_transparent=True; s.render.resolution_x=w; s.render.resolution_y=h; s.cycles.max_bounces=6; s.cycles.use_adaptive_sampling=True; s.cycles.adaptive_threshold=.03; s.render.use_persistent_data=True
    s.view_settings.view_transform='AgX'; s.view_settings.look='AgX - Medium High Contrast'; s.view_settings.exposure=.35; s.render.image_settings.file_format='PNG'; s.render.image_settings.color_mode='RGBA'
    c=bpy.data.cameras.new('c'); c.lens=110; co=bpy.data.objects.new('c',c); bpy.context.collection.objects.link(co); co.location=(0,-span*110/36,0); co.rotation_euler=(math.pi/2,0,0); s.camera=co
    W=bpy.data.worlds.new('w'); s.world=W; W.use_nodes=True; n=W.node_tree; bg=n.nodes['Background']; tc=n.nodes.new('ShaderNodeTexCoord'); gr=n.nodes.new('ShaderNodeSeparateXYZ'); rp=n.nodes.new('ShaderNodeValToRGB'); n.links.new(tc.outputs['Generated'],gr.inputs[0]); mp=n.nodes.new('ShaderNodeMapRange'); mp.inputs[1].default_value=-1; n.links.new(gr.outputs[2],mp.inputs[0]); n.links.new(mp.outputs[0],rp.inputs[0]); e=rp.color_ramp.elements; e[0].color=(.30,.32,.35,1); e[1].color=(.92,.95,1,1); n.links.new(rp.outputs[0],bg.inputs[0]); bg.inputs[1].default_value=.62
    def area(loc,size,power,col=(1,1,1),sy=None):
        l=bpy.data.lights.new('l','AREA'); l.energy=power; l.size=size; l.color=col
        if sy: l.shape='RECTANGLE'; l.size_y=sy
        loc=(-loc[0],*loc[1:]) if mir else loc; o=bpy.data.objects.new('l',l); bpy.context.collection.objects.link(o); o.location=loc; o.rotation_euler=(Vector((0,0,0))-Vector(loc)).to_track_quat('-Z','Y').to_euler()
    area((-.25,-.55,.85),.35,9,(1,.97,.93)); area((.7,.5,.35),.3,6,(.86,.93,1)); area((-.7,.55,.2),.25,4,(.9,.95,1)); area((0,-.9,-.35),.8,1.6,(1,.98,.96))
    return s
class Hand:
    def __init__(s,targets):
        s.o,s.r=build(targets); B=s.r.data.bones; s.rest={b.name:b.matrix_local.copy() for b in B}; h=lambda n:B[n].head_local.copy()
        f=(h('finger3-1.L')-h('wrist.L')).normalized(); L=h('finger2-1.L')-h('finger5-1.L'); L=(L-f*L.dot(f)).normalized(); n=f.cross(L).normalized(); s.f,s.L,s.n=f,L,n      # n: back or palm, sign fixed below
        s.order=[b.name for b in B]
        fa=(B['lowerarm02.L'].tail_local-B['lowerarm01.L'].head_local).normalized(); s.fa=fa
    def pose(s,P):
        """P: bone -> list of (axis letter in the hand's own frame, degrees). Axes: L across the hand (bending), n through the palm (spreading), f along (twist)."""
        A=s.r; M={}
        for n in s.order:
            b=A.data.bones[n]; p=b.parent; base=(M[p.name]@s.rest[p.name].inverted()@s.rest[n]) if p else s.rest[n].copy()
            Rp=(M[p.name]@s.rest[p.name].inverted()).to_3x3() if p else Matrix.Identity(3)
            q=Matrix.Identity(3)
            for ax,d in P.get(n,[]): v=Rp@{'L':s.L,'n':s.n,'f':s.f}[ax] if isinstance(ax,str) else Rp@ax; q=Matrix.Rotation(math.radians(d),3,v)@q
            hd=base.to_translation(); M[n]=Matrix.Translation(hd)@q.to_4x4()@base.to_3x3().to_4x4()
            pb=A.pose.bones[n]; pb.matrix_basis=(( (A.data.bones[n].parent and M[p.name]@s.rest[p.name].inverted()@s.rest[n]) or s.rest[n]).inverted()@M[n])
        s.M=M; bpy.context.view_layer.update()
    def head(s,n): return s.M[n].to_translation()
    def tip(s,n): b=s.r.data.bones[n]; return s.M[n]@Vector((0,b.length,0))
