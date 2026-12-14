"""Top-side silkscreen: readable references with independent conservative keep-away boxes."""
from __future__ import annotations


def plan(graph,layout,contracts):
    from functional_placement import orient_pad
    r=layout["rules"]
    obstacles=[tuple(p) for p in r["keepouts"]]
    rad=r["via_mm"]/2
    for net,(x,y) in layout["copper"]["vias"]:
        obstacles.append((x-rad,y-rad,x+rad,y+rad))
    sizes={}
    for ref,item in graph["parts"].items():
        c=contracts[ref]
        angle=layout.get("rotations",{}).get(ref,0)
        x,y=layout["positions"][ref]
        w=h=0
        for pad in c["pads"].values():
            p=orient_pad(pad,angle)
            w=max(w,abs(p["x"])+p["width"]/2)
            h=max(h,abs(p["y"])+p["height"]/2)
        if c.get("model"):
            dx,dy,_=c["model"]["size_mm"]
            if angle in (90,270):
                dx,dy=dy,dx
            w,h=max(w,dx/2),max(h,dy/2)
        sizes[ref]=(w,h)
        obstacles.append((x-w,y-h,x+w,y+h))
        if len(c["pads"])>2 and "1" in c["pads"]:
            p=c["pads"]["1"]
            xy=orient_pad({**p,"x":p["x"]+(1 if p["x"]>0 else -1)*(p["width"]/2+.48)},angle)
            u,v=x+xy["x"],y+xy["y"]
            obstacles.append((u-.25,v-.25,u+.25,v+.25))
    # Reserve the complete stroke height and a conservative cell per character.
    labels={}
    for ref in sorted(sizes,key=lambda k:(-len(k),k)):
        x,y=layout["positions"][ref]
        w,h=sizes[ref]
        width=.78*len(ref)
        def acceptable(a,b):
            box=(a-.12,b-.94,a+width+.12,b+.12)
            if min(box[0],box[1],r["width_mm"]-box[2],r["height_mm"]-box[3])<.38:
                return False
            return not any(box[2]+.15>u and box[3]+.15>v and box[0]-.15<s and box[1]-.15<t
                           for u,v,s,t in obstacles)
        candidates=[]
        for k in range(6):
            for j in (0,-1,1,-2,2,-3,3,-4,4):
                step=k*.32
                offset=j*.37
                for rank,(a,b) in enumerate(((x-width/2+offset,y-h-.34-step),
                        (x-width/2+offset,y+h+1.19+step),(x-w-.34-width-step,y+.4+offset),
                        (x+w+.34+step,y+.4+offset))):
                    candidates.append((step+abs(offset)+rank*.18,a,b))
        for _,a,b in sorted(candidates):
            if acceptable(a,b):
                obstacles.append((a-.12,b-.94,a+width+.12,b+.12))
                labels[ref]=(a,b)
                break
        else:
            raise ValueError("丝印位号无可用位置，请放宽局部摆件间距 "+ref)
    return labels


def verify(pcb,refs,r,expected):
    saved={}
    for p in pcb.texts:
        if not p.is_designator:
            continue
        i=p.component_index
        if type(i) is not int or not 0<=i<len(refs):
            raise ValueError("位号没有绑定真实实例")
        ref=refs[i]
        x,y=expected[ref]
        actual=(p.x_mils*.0254,r["height_mm"]-p.y_mils*.0254)
        if (ref in saved or ref!=p.text_content or p.rotation%360 or int(p.layer)!=33 or p.is_mirrored
                or abs(p.height_mils*.0254-.8)>.001 or abs(p.stroke_width_mils*.0254-.14)>.001
                or max(abs(actual[0]-x),abs(actual[1]-y))>.001):
            raise ValueError("丝印位号内容、角度、位置或笔画与布局不符 "+ref)
        saved[ref]=actual
    if set(saved)!=set(expected):
        raise ValueError("丝印位号缺失")
    return {"horizontal":len(saved),"height_mm":.8,"stroke_mm":.14,
            "scope":"顶层位号按保守文字盒避让焊盘、器件、孔与禁区。原生字体实际边界与板厂丝印仍待核。"}
