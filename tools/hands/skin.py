from scene import *
NAIL=set(range(238,248))|set(range(424,434))|set(range(610,620))|set(range(796,806))|set(range(912,922))
def detail(H,level=4,tone=((.40,.205,.125),(.52,.285,.18)),dbg=False):
    o=H.o; me=o.data; B=H.r.data.bones
    # NAIL is the rim of each nail; what it encloses belongs to it too
    ed={}
    for p in me.polygons:
        for e in p.edge_keys: ed.setdefault(e,[]).append(p.index)
    nb={}
    for v in ed.values():
        for a in v: nb.setdefault(a,set()).update(x for x in v if x!=a)
    allv=set(NAIL); seen=set(NAIL)
    for a in list(NAIL):
        for c in nb[a]:
            if c in seen: continue
            q=[c]; comp={c}
            while q and len(comp)<30:
                x=q.pop()
                for y in nb[x]:
                    if y not in NAIL and y not in comp: comp.add(y); q.append(y)
            if len(comp)<30: allv|=comp
            seen|=comp
    for p in me.polygons: p.material_index=1 if p.index in allv else 0
    ar=o.modifiers['a']; o.modifiers.remove(ar); sd=o.modifiers.new('s','SUBSURF'); sd.levels=level; bpy.context.view_layer.objects.active=o; o.select_set(True); bpy.ops.object.modifier_apply(modifier='s'); me=o.data
    n=len(me.vertices); V=np.empty(n*3,'f'); me.vertices.foreach_get('co',V); V=V.reshape(-1,3).astype('d'); N=np.empty(n*3,'f'); me.vertices.foreach_get('normal',N); N=N.reshape(-1,3).astype('d')
    np3=lambda v:np.array(v[:]); up=np3(-H.n); D=np.zeros(n); red=np.zeros(n); dark=np.zeros(n); G=lambda x,s:np.exp(-(x/s)**2); rng=np.random.default_rng(4)
    ss=lambda x,a,b:np.clip((x-a)/(b-a),0,1)**2*(3-2*np.clip((x-a)/(b-a),0,1))
    def region(names):
        ids=[o.vertex_groups[k].index for k in names]; return ids
    # weights as array
    W={}
    gi={g.index:g.name for g in o.vertex_groups}; w=np.zeros((n,len(gi)),'f')
    for v in me.vertices:
        for g in v.groups: w[v.index,g.group]=g.weight
    wt=lambda *k:sum(w[:,o.vertex_groups[x].index] for x in k)
    for a in range(1,6):
        fam=[f'finger{a}-{k}.L' for k in(1,2,3)]; infinger=np.clip(wt(*fam)*1.4,0,1); r=.0085*(1.12 if a==1 else .86 if a==5 else 1)
        th=B[fam[2]]; tdir=np3((th.tail_local-th.head_local).normalized())
        nailv=np.array(sorted({i for p in me.polygons if p.material_index==1 for i in p.vertices}))
        near=nailv[np.linalg.norm(V[nailv]-np3(th.tail_local),axis=1)<.02]; dn=N[near].mean(0); dn/=np.linalg.norm(dn)
        for k in (1,2):       # middle and end joint
            b=B[fam[k]]; pb=B[fam[k-1]]; j=np3(b.head_local); d=np3((b.tail_local-b.head_local).normalized()+(pb.tail_local-pb.head_local).normalized()); d/=np.linalg.norm(d); du=dn-d*dn.dot(d); du/=np.linalg.norm(du); la=np.cross(d,du)
            q=V-j; A=q@d; U=q@du; S=q@la; dors=ss(N@du,.05,.55)*infinger*(np.linalg.norm(q,axis=1)<.02)
            pal=ss(-(N@du),.1,.6)*infinger*(np.linalg.norm(q,axis=1)<.02)
            for off,dep,wd in ([(-.0042,.5,.00055),(-.0027,.9,.0006),(-.0011,1.15,.0007),(.0006,1.2,.00075),(.0022,.95,.0006),(.0037,.55,.00055)] if k==1 else [(-.0014,.6,.0005),(-.0001,.95,.0006),(.0013,.65,.0005)]):
                bow=(.0009+rng.normal()*.0003)*np.cos(S/r*1.4)*np.sign(off+.0001)+.00035*np.sin(S/.0016+rng.random()*6); c=G(A-off-bow,wd)*G(S,r*.78)*dors; D-=c*.00030*dep; dark+=c*.5*dep
            for off,dep in ((-.0008,1),(.0012,.8)): c=G(A-off-.0003*np.sin(S/.002),.0006)*pal; D-=c*.00032*dep; dark+=c*.6*dep
            red+=G(np.linalg.norm(q,axis=1),.0085)*dors*.75
        tip=np3(th.tail_local); red+=G(np.linalg.norm(V-tip,axis=1),.012)*.55*infinger
        b=B[fam[0]]; q=V-np3(b.head_local); kn=ss(N@up,.2,.8)
        if a>1:
            red+=G(np.linalg.norm(q,axis=1),.012)*kn*.6; D+=G(np.linalg.norm(q-up*.004,axis=1),.0085)*kn*.0009       # knuckle
            # tendon from the wrist to the knuckle
            p0=np3(B['wrist.L'].tail_local)+up*.012; p1=np3(b.head_local)+up*.006; e=p1-p0; L=np.linalg.norm(e); e/=L; t=np.clip((V-p0)@e/L,0,1); dist=(V-p0)-np.outer(t*L,e); dist-=np.outer(dist@up,up); dist=np.linalg.norm(dist,axis=1); D+=G(dist,.0021)*kn*np.sin(np.pi*np.clip(t*.92+.1,0,1))*.00085
    # veins on the back of the hand and the forearm
    f=np3(H.fa); la=np.cross(up,f); la/=np.linalg.norm(la); wr=np3(B['wrist.L'].head_local); X=(V-wr)@f; Y=(V-wr)@la; top=ss(N@up,.15,.7)*(1-np.clip(wt(*[f'finger{a}-{k}.L' for a in range(1,6) for k in(1,2,3)])*2,0,1)); vein=np.zeros(n)
    for pts in ([(-.10,.012),(-.05,.006),(-.01,.010),(.02,.004),(.045,.010),(.066,.006)],[(.02,.004),(.038,-.006),(.062,-.012)],[(-.09,-.010),(-.045,-.004),(-.01,-.012),(.015,-.010),(.038,-.006)],[(-.05,.006),(-.03,-.002),(-.012,-.012)],[(.0,.018),(.022,.022),(.04,.019),(.045,.010)]):
        P=np.array(pts); tt=np.linspace(0,1,120); from_=np.linspace(0,1,len(P)); from scipy.interpolate import CubicSpline; cs=CubicSpline(from_,P)(tt); dd=np.full(n,9.)
        for u,v in cs: dd=np.minimum(dd,(X-u)**2+(Y-v)**2)
        vein=np.maximum(vein,np.exp(-dd/.0019**2))
    D+=vein*top*.00050
    # wrist creases on the inner side and at the bend
    for off in(-.004,.001,.0055): c=G(X-off-.0012*np.sin(Y/.006),.0009)*ss(-(N@up),-.2,.4); D-=c*.0004; dark+=c*.5
    nail=np.zeros(n); nail[[i for p in me.polygons if p.material_index==1 for i in p.vertices]]=1; D*=1-nail
    V+=N*D[:,None]; me.vertices.foreach_set('co',V.astype('f').ravel()); me.update()
    for k,v in dict(red=red,dark=dark,vein=vein*top).items(): at=me.attributes.new(k,'FLOAT','POINT'); at.data.foreach_set('value',np.clip(v,0,1).astype('f'))
    md=o.modifiers.new('a','ARMATURE'); md.object=H.r; md.use_deform_preserve_volume=True
    for p in me.polygons: p.use_smooth=True
    # ---- skin
    def mat(name):
        m=bpy.data.materials.new(name); m.use_nodes=True; return m,m.node_tree,m.node_tree.nodes['Principled BSDF']
    m,t,p=mat('skin'); nw=t.nodes.new; ln=t.links.new; tc=nw('ShaderNodeTexCoord')
    def noise(sc,det=4,ro=.55): x=nw('ShaderNodeTexNoise'); x.inputs['Scale'].default_value=sc; x.inputs['Detail'].default_value=det; x.inputs['Roughness'].default_value=ro; ln(tc.outputs['Object'],x.inputs['Vector']); return x.outputs[0]
    def mix(fac,a,b,mode='MIX',k=1):
        x=nw('ShaderNodeMix'); x.data_type='RGBA'; x.blend_type=mode; 
        if isinstance(fac,(int,float)): x.inputs[0].default_value=fac
        else:
            mu=nw('ShaderNodeMath'); mu.operation='MULTIPLY'; mu.inputs[1].default_value=k; ln(fac,mu.inputs[0]); ln(mu.outputs[0],x.inputs[0])
        for i,c in((6,a),(7,b)):
            if isinstance(c,tuple): x.inputs[i].default_value=(*c,1)
            else: ln(c,x.inputs[i])
        return x.outputs[2]
    def attr(k): a=nw('ShaderNodeAttribute'); a.attribute_name=k; return a.outputs['Fac']
    rr=nw('ShaderNodeValToRGB'); ln(noise(38,5,.6),rr.inputs[0]); rr.color_ramp.elements[0].position=.33; rr.color_ramp.elements[1].position=.68
    c=mix(rr.outputs[0],tone[0],tone[1]); fr=nw('ShaderNodeValToRGB'); ln(noise(420,3,.7),fr.inputs[0]); fr.color_ramp.elements[0].position=.42; fr.color_ramp.elements[1].position=.62; c=mix(fr.outputs[0],mix(1.,c,(.88,.84,.82),'MULTIPLY'),c)
    c=mix(attr('red'),c,(.52,.19,.13),k=.42); c=mix(attr('vein'),c,(.33,.22,.18),k=.26); c=mix(attr('dark'),c,(.22,.095,.06),k=.45)
    ln(c,p.inputs['Base Color']); p.inputs['Subsurface Weight'].default_value=.22; p.inputs['Subsurface Radius'].default_value=(1,.35,.18); p.inputs['Subsurface Scale'].default_value=.0045; p.inputs['IOR'].default_value=1.4
    mr=nw('ShaderNodeMapRange'); ln(noise(160,4),mr.inputs[0]); mr.inputs[3].default_value=.42; mr.inputs[4].default_value=.60; ln(mr.outputs[0],p.inputs['Roughness']); p.inputs['Specular IOR Level'].default_value=.45
    vo=nw('ShaderNodeTexVoronoi'); vo.inputs['Scale'].default_value=1150; vo.feature='DISTANCE_TO_EDGE'; ln(tc.outputs['Object'],vo.inputs['Vector']); b1=nw('ShaderNodeBump'); b1.inputs['Distance'].default_value=.00016; b1.inputs['Strength'].default_value=.55; ln(vo.outputs[0],b1.inputs['Height']); b2=nw('ShaderNodeBump'); b2.inputs['Distance'].default_value=.0006; b2.inputs['Strength'].default_value=.35; ln(noise(330,5,.65),b2.inputs['Height']); ln(b1.outputs[0],b2.inputs['Normal']); ln(b2.outputs[0],p.inputs['Normal'])
    k,t2,q=mat('nail'); q.inputs['Base Color'].default_value=(.57,.315,.235,1) if not dbg else (1,0,0,1); q.inputs['Roughness'].default_value=.24; q.inputs['Subsurface Weight'].default_value=.2; q.inputs['Subsurface Scale'].default_value=.003; q.inputs['Coat Weight'].default_value=.25
    ix=np.zeros(len(me.polygons),'i'); me.polygons.foreach_get('material_index',ix); me.materials.clear(); me.materials.append(m); me.materials.append(k); me.polygons.foreach_set('material_index',ix); me.update()
    return o
TARGETS=[('macrodetails/universal-male-young-averagemuscle-averageweight.target.gz',1),('macrodetails/caucasian-male-young.target.gz',.5),('macrodetails/asian-male-young.target.gz',.5)]
