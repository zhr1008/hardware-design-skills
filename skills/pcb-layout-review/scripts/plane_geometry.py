"""Single connected positive ground region with edge notches and rectangular anti-pads.

The region boundary is built from orthogonal cells. A slot that separates
the plane, a point contact, or a trapped island is not a legal candidate.
"""
from collections import defaultdict
import math


def area(poly):
    return sum(x*v-u*y for (x,y),(u,v) in zip(poly,poly[1:]+poly[:1]))/2


def outline(bounds,cuts):
    a,b,c,d=bounds
    if not cuts:
        return [(a,b),(c,b),(c,d),(a,d)]
    if len(cuts)>48:
        raise ValueError("边界开口过多，需分区审查")
    xs=sorted({a,c,*(t for box in cuts for t in (box[0],box[2]) if a<t<c)})
    ys=sorted({b,d,*(t for box in cuts for t in (box[1],box[3]) if b<t<d)})
    edges=set()
    for x,u in zip(xs,xs[1:]):
        for y,v in zip(ys,ys[1:]):
            if any(x1<(x+u)/2<x2 and y1<(y+v)/2<y2 for x1,y1,x2,y2 in cuts):
                continue
            corners=[(x,y),(u,y),(u,v),(x,v)]
            for p,q in zip(corners,corners[1:]+corners[:1]):
                if (q,p) in edges:
                    edges.remove((q,p))
                else:
                    edges.add((p,q))
    next_edge=dict(edges)
    if not edges or len(next_edge)!=len(edges):
        raise ValueError("开窗后地层为空或仅在尖角处相接")
    start=min(next_edge,key=lambda k:(k[1],k[0]))
    path=[start]
    while True:
        end=next_edge.pop(path[-1],None)
        if end is None:
            raise ValueError("地层外轮廓未闭合")
        if end==start:
            break
        path.append(end)
    if next_edge:
        raise ValueError("结构避让将参考面分断或围成孤岛")
    corners=[]
    for i,p in enumerate(path):
        prev=path[i-1]
        n=path[(i+1)%len(path)]
        if prev[0]!=n[0] and prev[1]!=n[1]:
            corners.append(p)
    if len(corners)<4 or area(corners)<=0:
        raise ValueError("参考面外形或方向无效")
    return corners


def separate(bounds,windows):
    a,b,c,d=bounds
    cuts=[]
    holes=[]
    for x,y,u,v in windows:
        if u<=a or x>=c or v<=b or y>=d:
            continue
        if min(x-a,y-b,c-u,d-v)<.15:
            # Remove a sliver instead of claiming a free-standing rectangular void.
            cuts.append((a if x<a+.15 else x,b if y<b+.15 else y,
                         c if u>c-.15 else u,d if v>d-.15 else v))
        else:
            holes.append((x,y,u,v))
    return outline(bounds,cuts),sorted(cuts),sorted(holes)


def walk(plane):
    """Fracture voids along double-back slits for filled polygons. Do not add copper."""
    outer=[tuple(p) for p in plane["outline"]]
    holes=plane["voids"]
    boundary=list(zip(outer,outer[1:]+outer[:1]))
    children=defaultdict(list)
    used={p[1]for p in outer}
    used.update(y for v in holes for y in (v[1],v[3]))
    for i,(x,y,u,v) in enumerate(holes):
        middle=round((y+v)/2,5)
        while middle in used:
            middle=round(middle+.00001,5)
        if middle>=v:
            raise ValueError("反焊盘过窄")
        used.add(middle)
        starts=[(p[0],-j-1) for j,(p,q)in enumerate(boundary)
                if q[0]==p[0]<x and q[1]<middle<p[1]]
        starts.extend((b,j) for j,(_,top,b,bottom)in enumerate(holes) if b<x and top<middle<bottom)
        if not starts:
            raise ValueError("反焊盘外轮廓开口不可达")
        _,k=max(starts)
        children[k].append((middle,i))
    def spikes(k,x):
        for m,i in sorted(children[k],reverse=True):
            left,top,right,bottom=holes[i]
            yield from [(x,m),(left,m),(left,bottom),(right,bottom)]
            yield from spikes(i,right)
            yield from [(right,top),(left,top),(left,m),(x,m)]
    path=[]
    for j,(p,q) in enumerate(boundary):
        path.append(p)
        path.extend(spikes(-j-1,p[0]))
    if not math.isclose(area(path),plane["area_mm2"],abs_tol=.0002):
        raise ValueError("填铜导出的开窗面积与物理层不符")
    return path
