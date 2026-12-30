from scene import *
def mats():
    out={}
    def mk(n,col,met,ro,**k):
        m=bpy.data.materials.new(n); m.use_nodes=True; t=m.node_tree; p=t.nodes['Principled BSDF']; p.inputs['Base Color'].default_value=(*col,1); p.inputs['Metallic'].default_value=met; p.inputs['Roughness'].default_value=ro
        for a,b in k.items(): p.inputs[a.replace('_',' ')].default_value=b
        out[n]=m; return m,t,p
    m,t,p=mk('shell',(.80,.82,.845),0,.27,Coat_Weight=.6,Coat_Roughness=.08)
    x=t.nodes.new('ShaderNodeTexNoise'); x.inputs['Scale'].default_value=60; x.inputs['Detail'].default_value=6; r=t.nodes.new('ShaderNodeMapRange'); r.inputs[3].default_value=.2; r.inputs[4].default_value=.38; t.links.new(x.outputs[0],r.inputs[0]); t.links.new(r.outputs[0],p.inputs['Roughness'])
    m,t,p=mk('steel',(.56,.58,.61),1,.26); x=t.nodes.new('ShaderNodeTexNoise'); x.inputs['Scale'].default_value=500; b=t.nodes.new('ShaderNodeBump'); b.inputs['Strength'].default_value=.12; b.inputs['Distance'].default_value=.0002; t.links.new(x.outputs[0],b.inputs['Height']); t.links.new(b.outputs[0],p.inputs['Normal'])
    mk('dark',(.035,.040,.048),.35,.42); mk('rubber',(.03,.032,.036),0,.72); mk('chrome',(.80,.82,.85),1,.10); mk('navy',(.018,.055,.13),.3,.3,Coat_Weight=.5)
    m,t,p=mk('light',(.3,.6,1),0,.3); p.inputs['Emission Color'].default_value=(.35,.65,1,1); p.inputs['Emission Strength'].default_value=5
    return out
class Robot(Hand):
    def __init__(s,targets,mir=True):
        s.mir=mir; s.txt=None; super().__init__(targets); bpy.data.objects.remove(s.o); s.o=None; s.X=mats(); s.parts=[]; s.up=-s.n; s.make()
    def add(s,bone,verts,faces,mat,bevel=0,solid=0,smooth=True,seg=3):
        m=bpy.data.meshes.new('p'); m.from_pydata([Vector(v) for v in verts],[],faces); m.update(); bm=bmesh.new(); bm.from_mesh(m); bmesh.ops.recalc_face_normals(bm,faces=bm.faces); bm.to_mesh(m); o=bpy.data.objects.new('p',m); bpy.context.collection.objects.link(o); m.materials.append(s.X[mat])
        if smooth:
            for p in m.polygons: p.use_smooth=True
        if solid: q=o.modifiers.new('so','SOLIDIFY'); q.thickness=solid; q.offset=-1
        if bevel: q=o.modifiers.new('b','BEVEL'); q.width=bevel; q.segments=seg; q.limit_method='ANGLE'; q.angle_limit=math.radians(38); q.harden_normals=True
        s.parts.append((o,bone)); return o
    def loft(s,bone,p0,p1,la,up,secs,mat,n=2.6,a0=0,a1=360,K=40,**kw):
        """secs: (t, half width, half height, shift up). a0..a1: part of the circle, 90 = back of the hand."""
        if len(secs)>2:      # a smooth line through the given sections
            from scipy.interpolate import PchipInterpolator as PI; z=np.array(secs,float); t=np.unique(np.concatenate([z[:,0],np.linspace(z[0,0],z[-1,0],22)])); g=[PI(z[:,0],z[:,q])(t) for q in(1,2,3)]; secs=[(t[q],g[0][q],g[1][q],g[2][q]) for q in range(len(t))]
        full=a1-a0>=360; cnt=K if full else K+1; V=[];F=[]
        for t,w,h,d in secs:
            c=p0.lerp(p1,t)+up*d
            for i in range(cnt):
                a=math.radians(a0+(a1-a0)*i/K); x,y=math.cos(a),math.sin(a); V.append(c+la*(w*math.copysign(abs(x)**(2/n),x))+up*(h*math.copysign(abs(y)**(2/n),y)))
        for j in range(len(secs)-1):
            for i in range(cnt if full else cnt-1): a=j*cnt+i; b=j*cnt+(i+1)%cnt; F.append((a,b,b+cnt,a+cnt))
        if full: F+=[tuple(range(cnt))[::-1],tuple((len(secs)-1)*cnt+i for i in range(cnt))]
        return s.add(bone,V,F,mat,**kw)
    def cyl(s,bone,p0,p1,r,mat,r1=None,bevel=.00035,K=40):
        d=(p1-p0).normalized(); a=d.orthogonal().normalized(); b=d.cross(a); return s.loft(bone,p0,p1,a,b,[(0,r,r,0),(1,r1 or r,r1 or r,0)],mat,n=2,K=K,bevel=bevel)
    def ring(s,bone,c,ax,r,w,th,mat): return s.cyl(bone,c-ax*w/2,c+ax*w/2,r+th,mat,bevel=min(.0004,w*.3))
    def make(s):
        B=s.r.data.bones; up0=s.up; h=lambda n:B[n].head_local.copy(); tl=lambda n:B[n].tail_local.copy()
        for a in range(1,6):
            R=.0083*(1.12 if a==1 else .9 if a==5 else 1); names=[f'finger{a}-{k}.L' for k in(1,2,3)]
            for k,n in enumerate(names):
                p0,p1=h(n),tl(n); d=(p1-p0).normalized(); L=(p1-p0).length
                if a==1: la=B[n].x_axis.copy() if False else d.cross(s.L).normalized(); up=la.cross(d).normalized(); up=-up if up.dot(s.L)<0 else up; la=d.cross(up).normalized()
                else: up=(up0-d*up0.dot(d)).normalized(); la=d.cross(up).normalized()
                r=R*(1-.07*k); jr=r*.80; g0=jr*1.02; g1=(R*(1-.07*(k+1))*.80)*1.02 if k<2 else 0
                # joint: steel hub with a dark ring and a bolt on each side
                s.cyl(n,p0-la*r*.86,p0+la*r*.86,jr,'steel',bevel=.0006); s.cyl(n,p0-la*r*.99,p0+la*r*.99,jr*.66,'dark',bevel=.0004); s.cyl(n,p0-la*r*1.05,p0+la*r*1.05,jr*.36,'chrome',bevel=.0004)
                t0,t1=g0/L,1-g1/L; core=[(t0*.4,r*.5,r*.56,-r*.05),(min(1,t1+g1/L*.5) if k<2 else .86,r*.48,r*.54,-r*.05)]; s.loft(n,p0,p1,la,up,core,'dark',n=3,bevel=.0005)
                if k<2:
                    for sd in(-1,1): s.cyl(n,p0+la*sd*r*.52-up*r*.66+d*g0*.5,p1+la*sd*r*.48-up*r*.62-d*g1*.4,r*.12,'chrome',bevel=0,K=14)      # tendon rods
                    m=(t0+t1)/2; w=r*1.0; s.loft(n,p0,p1,la,up,[(t0+.02,w*.90,r*.93,0),(t0+.10,w*.99,r*1.03,0),(m,w*.94,r*.99,0),(t1-.10,w*.96,r*.99,0),(t1-.02,w*.86,r*.89,0)],'shell',n=2.9,a0=-22,a1=202,solid=.0013,bevel=.0004)
                    s.loft(n,p0,p1,la,up,[(m-.13,w*.955,r*1.005,.00012),(m+.13,w*.955,r*1.005,.00012)],'dark',n=2.9,a0=62,a1=118,K=14,solid=.0006,bevel=.0002)       # inlay
                    s.loft(n,p0,p1,la,up,[(t0+.12,r*.80,r*.84,-r*.10),(t1-.12,r*.76,r*.80,-r*.10)],'rubber',n=3,a0=205,a1=335,solid=.001,bevel=.0004)
                else:
                    E=1.06; sec=[(t0+.02,r*.90,r*.93,0)]+[(t0+.10,r*.99,r*1.02,0),(.55,r*.95,r*.96,0),(.80,r*.86,r*.84,-r*.06),(.95,r*.68,r*.64,-r*.14),(1.03,r*.42,r*.38,-r*.2)]
                    s.loft(n,p0,p1,la,up,sec,'shell',n=2.7,a0=-14,a1=194,solid=.0012,bevel=.0004)
                    s.loft(n,p0,p1,la,up,[(t0+.12,r*.84,r*.86,-r*.05),(.55,r*.80,r*.84,-r*.09),(.80,r*.70,r*.74,-r*.14),(.95,r*.55,r*.58,-r*.20),(1.03,r*.40,r*.38,-r*.23),(E+.005,r*.26,r*.24,-r*.24),(E+.022,r*.08,r*.08,-r*.25)],'rubber',n=2.4)
        # palm: a dark core, four back plates that follow the fingers, steel frame
        W=h('wrist.L'); kn=[h(f'finger{a}-1.L') for a in range(2,6)]
        for i,a in enumerate(range(2,6)):
            b=f'metacarpal{a-1}.L'; k=kn[i]; st=W+(k-W)*.20+s.L*(.013-.0085*i); d=(k-st).normalized(); up=(up0-d*up0.dot(d)).normalized(); la=d.cross(up).normalized(); L=(k-st).length; r=.0092 if a<5 else .0082; e=1-.0078/L
            s.loft(b,st,k,la,up,[(0,r*.78,.0098,-.001),(.5,r*.9,.0112,-.0008),(e,r*.86,.0088,0)],'dark',n=3.2,bevel=.0008)
            s.loft(b,st,k,la,up,[(.03,r*.82,.0125,-.001),(.12,r*.93,.0136,-.001),(.55,r*.99,.0136,-.0008),(e-.05,r*.97,.0104,0),(e,r*.88,.0092,0)],'shell',n=3.1,a0=8,a1=172,solid=.0015,bevel=.0005)
            s.cyl(b,st+la*0+d*L*.80+up*.0098,st+d*L*.80+up*.0131,.0017,'chrome',K=20,bevel=.0002)
            s.cyl(b,k-la*r*.95,k+la*r*.95,.0046,'chrome',bevel=.0004)
        s.r2=None
        c0=W+(kn[1]-W)*.10; c1=W+(kn[1]-W)*.86; d=(c1-c0).normalized(); up=(up0-d*up0.dot(d)).normalized(); la=d.cross(up).normalized()
        s.loft('wrist.L',c0,c1,la,up,[(0,.016,.0125,-.002),(.15,.0215,.0145,-.004),(.6,.0275,.0150,-.005),(1,.028,.0110,-.004)],'dark',n=3.4,bevel=.0015)
        s.loft('wrist.L',c0,c1,la,up,[(.05,.0195,.0155,-.005),(.2,.0232,.0172,-.0055),(.62,.0285,.0172,-.0062),(.96,.0288,.0130,-.0052)],'shell',n=3.4,a0=196,a1=344,solid=.0016,bevel=.0006)
        # thumb: motor drum and a plate
        t0=h('finger1-1.L'); t1=tl('finger1-1.L'); d=(t1-t0).normalized(); s.cyl('wrist.L',t0-d*.016,t0-d*.002,.0098,'steel',bevel=.0009); s.cyl('wrist.L',t0-d*.012,t0-d*.0075,.0103,'navy',bevel=.0005); s.cyl('wrist.L',W+(t0-W)*.15,t0-d*.010,.0085,'dark',bevel=.0008)
        # wrist and forearm
        f0=h('lowerarm01.L'); d=s.fa.copy(); up=(up0-d*up0.dot(d)).normalized(); la=d.cross(up).normalized(); b='lowerarm02.L'; w=W-d*.004
        s.loft('wrist.L',W-d*.020,W+d*.016,la,up,[(0,.0140,.0122,0),(.5,.0150,.0126,0),(1,.0175,.0128,-.001)],'dark',n=2.6,bevel=.001)
        for q,rr,m,wd in((-.012,.0168,'chrome',.0030),(-.017,.0182,'dark',.0040),(-.0225,.0195,'steel',.0050),(-.0275,.0186,'dark',.0030)): s.loft(b,w+d*(q-wd/2),w+d*(q+wd/2),la,up,[(0,rr,rr*.86,0),(1,rr,rr*.86,0)],m,n=2.3,bevel=.0006)
        s.loft(b,w+d*-.0305,w+d*-.0292,la,up,[(0,.0200,.0172,0),(1,.0200,.0172,0)],'light',n=2.3)
        e0=w-d*.0315; e1=w-d*.36
        s.loft(b,e0,e1,la,up,[(0,.0142,.0128,0),(.3,.0195,.0190,0),(1,.0245,.024,0)],'dark',n=2.4,bevel=.001)
        prof=[(0,.0196,.0170,0),(.012,.0212,.0184,0),(.10,.0232,.0204,0),(.24,.0272,.0250,0),(.42,.0318,.0300,0),(.62,.0335,.0322,0),(1,.0340,.0330,0)]
        s.loft(b,e0,e1,la,up,prof,'shell',n=2.45,a0=18,a1=208,K=56,solid=.0019,bevel=.0007)
        s.loft(b,e0,e1,la,up,[(max(.02,t),a*.985,c*.985,z) for t,a,c,z in prof[1:]],'shell',n=2.45,a0=232,a1=334,K=40,solid=.0019,bevel=.0007)
        # through the open side: two pistons and a cable
        for off,(y,x) in enumerate(((-.0036,.0),(.0042,.0))):
            q0=e0+(la*.0172+up*(y-.0035)); q1=e1+(la*.0300+up*(y*1.7-.006)); L=(q1-q0); s.cyl(b,q0+L*.02,q0+L*.34,.0017,'chrome',K=20); s.cyl(b,q0+L*.17,q1,.0030,'steel',K=26); s.cyl(b,q0+L*.165,q0+L*.185,.0037,'navy',K=26)
        for t in(.20,.46): 
            wv=.0262 if t<.3 else .0322; hv=.0240 if t<.3 else .0304; s.loft(b,e0,e1,la,up,[(t,wv,hv,0),(t+.004,wv,hv,0)],'dark',n=2.45,K=56,bevel=.0002)
        for t,ang in((.05,60),(.05,120),(.22,40),(.22,140),(.44,60),(.44,120)):
            wv,hv=(.0221,.0194) if t<.1 else (.0268,.0246) if t<.3 else (.0320,.0302); a=math.radians(ang); nn=(la*math.cos(a)/wv+up*math.sin(a)/hv).normalized(); x,y=math.cos(a),math.sin(a); c=e0.lerp(e1,t)+la*(wv*math.copysign(abs(x)**(2/2.45),x))+up*(hv*math.copysign(abs(y)**(2/2.45),y)); s.cyl(b,c-nn*.002,c+nn*.0005,.0013,'steel',K=18,bevel=.0002)
        # ribs in the open side, a strip and two bolts on the index plate, and the name
        for q in range(9): t=.05+q*.028; ww=float(np.interp(t,[0,.3,1],[.0142,.0195,.0245])); hh=float(np.interp(t,[0,.3,1],[.0128,.019,.024])); s.loft(b,e0,e1,la,up,[(t,ww+.0008,hh+.0008,0),(t+.007,ww+.0008,hh+.0008,0)],'steel' if q%4==0 else 'rubber',n=2.4,K=48)
        k=kn[0]; g=(k-W).normalized(); u2=(up0-g*up0.dot(g)).normalized(); l2=g.cross(u2).normalized(); st=W+(k-W)*.2+s.L*.013; g=(k-st).normalized()
        for t,rr in((.30,.0016),(.80,.0016)): c=st.lerp(k,t)+l2*.0074+u2*-.0010; s.cyl('metacarpal1.L',c,c+l2*.0024,rr,'chrome',K=20,bevel=.0002)
        s.cyl('metacarpal1.L',st.lerp(k,.38)+l2*.0084-u2*.0010,st.lerp(k,.72)+l2*.0088-u2*.0008,.0011,'steel',K=18)
        cu=bpy.data.curves.new('t','FONT'); cu.body='GMI'; cu.size=.0115; cu.extrude=.00025; cu.align_x='CENTER'; cu.align_y='CENTER'
        try: cu.font=bpy.data.fonts.load('montserrat.ttf')
        except Exception: pass
        to=bpy.data.objects.new('t',cu); bpy.context.collection.objects.link(to); cu.materials.append(s.X['navy']); a=math.radians(38); t=.30; wv,hv=.0288,.0266; x,y=math.cos(a),math.sin(a); c=e0.lerp(e1,t)+la*(wv*x**(2/2.45))+up*(hv*y**(2/2.45)); nn=(la*x/wv+up*y/hv).normalized(); tx=d; ty=nn.cross(tx).normalized(); 
        to.matrix_world=Matrix.Translation(c+nn*.0016)@Matrix((-tx if s.mir else tx,ty,nn)).transposed().to_4x4(); s.txt=to.matrix_world.copy(); s.parts.append((to,b)); s.W=W
    def put(s,world):
        for o,b in s.parts: o.matrix_world=world@s.M[b]@s.rest[b].inverted()@(s.txt if o.type=='FONT' else Matrix.Identity(4))
