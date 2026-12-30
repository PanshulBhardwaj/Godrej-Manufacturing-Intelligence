import sys,os; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__))); from robot import *; from skin import TARGETS,detail
who,frames,spp,W=sys.argv[1],[int(x) for x in sys.argv[2].split(',')],int(sys.argv[3]),int(sys.argv[4]); N=36; span=.46
bpy.ops.wm.read_factory_settings(use_empty=True); s=scene(W,round(W*.60),spp,span,who=='r'); s.render.threads_mode='FIXED'; s.render.threads=int(os.environ.get('T','2'))
if who=='h': H=Hand(TARGETS); o=detail(H); s.view_settings.exposure=.28; s.world.node_tree.nodes['Background'].inputs[1].default_value=.5
else: H=Robot(TARGETS); s.view_settings.exposure=.30
f=H.fa; n=H.n; n=(n-f*n.dot(f)).normalized(); up=-n; side=up.cross(f); A0=Matrix((f,side,up)).to_4x4()
# degrees: + opens, - bends. relaxed -> reaching
G={'wrist.L':(-8,3),'finger2-1.L':(12,25),'finger2-2.L':(-11,3),'finger2-3.L':(-7,1),'finger3-1.L':(4,1),'finger3-2.L':(-17,-15),'finger3-3.L':(-9,-9),'finger4-1.L':(-2,-8),'finger4-2.L':(-21,-22),'finger4-3.L':(-10,-9),'finger5-1.L':(-2,-9),'finger5-2.L':(-20,-22),'finger5-3.L':(-10,-8),'finger1-1.L':(0,4),'finger1-2.L':(-2,8),'finger1-3.L':(-5,2)}
if who=='r': G.update({'wrist.L':(-7,2),'finger3-1.L':(2,-1),'finger3-2.L':(-20,-18),'finger1-2.L':(-4,5)})
lag={'finger2':(.0,.86),'finger3':(.10,.92),'finger4':(.18,.96),'finger5':(.24,1.),'finger1':(.05,.9),'wrist':(.0,.95)}
io=lambda x:(lambda q:q*q*(3-2*q))(max(0,min(1,x)))
def pose(t):
    P={}
    for b,(a,c) in G.items(): u,v=lag[b.split('.')[0].split('-')[0]]; P[b]=[('L',a+(c-a)*io((t-u)/(v-u)))]
    H.pose(P)
def world(t,tip=None):
    q=io(t); pitch=(9-7*q) if who=='h' else (7-5*q); tw=(20-10*q) if who=='h' else (24-10*q)
    return Matrix.Rotation(math.radians(-pitch),4,'Y')@Matrix.Rotation(math.radians(tw),4,'X')@A0
b=H.r.data.bones['finger2-3.L']; pose(1); R1=world(1); el=R1@H.head('lowerarm01.L'); tipw=R1@H.tip('finger2-3.L'); at=Vector((span/2-.030,0,.012)); E0=el-tipw+at      # where the elbow stays
for i in frames:
    t=i/(N-1); pose(t); R=world(t); w=Matrix.Translation(E0-R@H.head('lowerarm01.L'))@R
    if who=='h': H.r.matrix_world=w; o.matrix_world=w
    else: H.put(w)
    s.render.filepath=f'frames/{who}{i:02}.png'; bpy.ops.render.render(write_still=True)
