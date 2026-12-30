import sys,os; from PIL import Image
O=os.path.join(os.path.dirname(os.path.abspath(__file__)),'../../frontend/public/home/')
for n,w,q in(('small',800,72),('large',1400,76)):
    os.makedirs(O+n,exist_ok=True)
    for k in 'hr':
        for i in range(36):
            f=f'frames/{k}{i:02}.png'
            if not os.path.exists(f): continue
            a=Image.open(f); a=a.transpose(0) if k=='r' else a
            if a.width!=w: a=a.resize((w,round(w*.6)),Image.LANCZOS)
            a.save(f'{O}{n}/{k}{i:02}.webp',quality=q,alpha_quality=88,method=5 if len(sys.argv)<2 else 2)
