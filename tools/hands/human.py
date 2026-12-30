import bpy,json,math,sys,bmesh; from mathutils import Vector,Matrix,Euler,Quaternion
import os
D=os.environ.get('MPFB_DATA','mpfb2/src/mpfb/data/')      # github.com/makehumancommunity/mpfb2, assets under CC0
def load(targets=()):
    V=[];F=[];g=''
    for l in open(D+'3dobjs/base.obj'):
        if l.startswith('v '): x,y,z=map(float,l.split()[1:4]); V.append([x,y,z])
        elif l.startswith('g '): g=l.split()[1]
        elif l.startswith('f ') and g=='body': F.append([int(a.split('/')[0])-1 for a in l.split()[1:]])
    import gzip
    for f,w in targets:
        for l in gzip.open(D+'targets/'+f,'rt'):
            p=l.split()
            if len(p)==4 and p[0].isdigit(): i=int(p[0]); [V[i].__setitem__(k,V[i][k]+w*float(p[k+1])) for k in range(3)]
    return [Vector((x*.1,-z*.1,y*.1)) for x,y,z in V],F
def joints():
    J={};g=''; O=[]
    for l in open(D+'3dobjs/base.obj'):
        if l.startswith('g '): g=l.split()[1]
        elif l.startswith('f ') and g.startswith('joint-'): J.setdefault(g,set()).update(int(a.split('/')[0])-1 for a in l.split()[1:])
    return J
def build(targets=()):
    V,F=load(targets); J=joints(); R=json.load(open(D+'rigs/standard/rig.default.json')); W=json.load(open(D+'rigs/standard/weights.default.json'))['weights']
    pos=lambda e:sum((V[i] for i in J[e['cube_name']]),Vector())/len(J[e['cube_name']]) if e.get('cube_name') in J else Vector(e['default_position'])
    N=['upperarm02.L','lowerarm01.L','lowerarm02.L','wrist.L']+[f'metacarpal{i}.L' for i in range(1,5)]+[f'finger{a}-{b}.L' for a in range(1,6) for b in range(1,4)]
    keep={i for n in N if n!='upperarm02.L' for i,w in W[n] if w>.02}|{i for i,w in W['upperarm02.L'] if w>.5}
    F=[f for f in F if all(i in keep for i in f)]; used=sorted({i for f in F for i in f}); ix={o:k for k,o in enumerate(used)}
    m=bpy.data.meshes.new('arm'); m.from_pydata([V[i] for i in used],[],[[ix[i] for i in f] for f in F]); m.update(); o=bpy.data.objects.new('arm',m); bpy.context.collection.objects.link(o)
    a=bpy.data.armatures.new('rig'); r=bpy.data.objects.new('rig',a); bpy.context.collection.objects.link(r); bpy.context.view_layer.objects.active=r; bpy.ops.object.mode_set(mode='EDIT')
    for n in N:
        b=a.edit_bones.new(n); b.head=pos(R[n]['head']); b.tail=pos(R[n]['tail']); b.roll=R[n]['roll']
    for n in N:
        p=R[n]['parent']
        if p in N: a.edit_bones[n].parent=a.edit_bones[p]
    bpy.ops.object.mode_set(mode='OBJECT')
    for n in N:
        vg=o.vertex_groups.new(name=n)
        for i,w in W[n]:
            if i in ix: vg.add([ix[i]],w,'REPLACE')
    md=o.modifiers.new('a','ARMATURE'); md.object=r; md.use_deform_preserve_volume=True
    for p in m.polygons: p.use_smooth=True
    return o,r
