"""Audit saved pad, barrel and segment coordinates independently of the route search.

This is a conservative check for the generated, orthogonal pad families only.
It is not a replacement for a native DRC or a current/field solver.
"""
from collections import defaultdict
import math


def point_segment(p,a,b):
    dx,dy=b[0]-a[0],b[1]-a[1]
    length=dx*dx+dy*dy
    t=0 if not length else min(1,max(0,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/length))
    return math.hypot(p[0]-a[0]-t*dx,p[1]-a[1]-t*dy)


def between(a,b,c,d):
    def cross(p,q,r):
        return (q[0]-p[0])*(r[1]-p[1])-(q[1]-p[1])*(r[0]-p[0])
    if (cross(a,b,c)*cross(a,b,d)<0 and cross(c,d,a)*cross(c,d,b)<0):
        return 0.
    return min(point_segment(a,c,d),point_segment(b,c,d),point_segment(c,a,b),point_segment(d,a,b))


def edges(a,b,c,d):
    return [((a,b),(c,b)),((c,b),(c,d)),((c,d),(a,d)),((a,d),(a,b))]


def audit(r,pads,segments,vias,planes):
    count=len(r.get("stack",("F","B")))
    all_layers=set(range(count))
    shapes=[]
    issues=[]
    parents=[]
    by_net=defaultdict(list)
    def add(tag,net,layers,path,bounds,radius):
        i=len(shapes)
        by_net[net].append(i)
        shapes.append((tag,net,layers,path,bounds,radius))
        parents.append(i)
        return i
    def root(i):
        while parents[i]!=i:
            parents[i]=parents[parents[i]]
            i=parents[i]
        return i
    def join(a,b):
        parents[root(b)]=root(a)
    for key,pad in pads.items():
        net=pad["net"] or "!"+key
        x,y=pad["xy"]
        w,h=pad["width"]/2,pad["height"]/2
        layers=all_layers if pad["drill"] else {0}
        box=(x-w,y-h,x+w,y+h)
        circle=pad["shape"]=="circle" and abs(w-h)<.0001
        add(key,net,layers,[((x,y),(x,y))] if circle else edges(*box),box,w if circle else 0.)
    for i,(net,layer,a,b) in enumerate(segments):
        radius=r["trace_mm"]/2
        box=(min(a[0],b[0])-radius,min(a[1],b[1])-radius,
             max(a[0],b[0])+radius,max(a[1],b[1])+radius)
        if layer not in r.get("signals",[0,1]):
            issues.append(f"非信号层走线 {net} L{layer+1}")
        add(f"trace{i}",net,{layer},[(a,b)],box,radius)
    for i,(net,(x,y)) in enumerate(vias):
        radius=r["via_mm"]/2
        add(f"via{i}",net,all_layers,[((x,y),(x,y))],(x-radius,y-radius,x+radius,y+radius),radius)
    closest=None
    def apart(p,q):
        return max(q[0]-p[2],p[0]-q[2],q[1]-p[3],p[1]-q[3])
    for i,(key,net,ls,path,box,rad) in enumerate(shapes):
        if min(box[0],box[1],r["width_mm"]-box[2],r["height_mm"]-box[3])<r["edge_mm"]-.001:
            issues.append(f"铜距板边不足 {key}")
        for hole in r["keepouts"]:
            if apart(box,hole)<=0:
                from multilayer import hits_window
                if any(hits_window(a,b,hole,rad) for a,b in path) or len(path)>1:
                    issues.append(f"铜进入禁布区 {key}")
        for j in range(i):
            other,remote,layers,paths,bounds,radius=shapes[j]
            if not ls & layers or apart(box,bounds)>r["clearance_mm"]+.05:
                continue
            dist=min(between(a,b,c,d) for a,b in path for c,d in paths)-rad-radius
            for rectangle,lines in ((box,paths),(bounds,path)):
                if ((rectangle==box and len(path)>1) or (rectangle==bounds and len(paths)>1)):
                    if any(rectangle[0]<=p[0]<=rectangle[2] and rectangle[1]<=p[1]<=rectangle[3]
                           for line in lines for p in line):
                        dist=0.
            if net==remote:
                if dist<=.0002:
                    join(i,j)
            else:
                closest=dist if closest is None else min(closest,dist)
                if dist<r["clearance_mm"]-.0002:
                    issues.append(f"间距 {key}/{other} {net}/{remote} {dist:.4f} mm")
    if count>2 and (len(planes)!=1 or planes[0]["net"]!="GND" or planes[0]["layers"]!=r["references"]):
        issues.append("参考面数、网络或层错误")
    for plane in planes:
        contact=None
        left,top,right,bottom=plane["bounds"]
        voids=[*plane["voids"],*plane.get("notches",[])]
        if plane.get("outline") or plane.get("notches"):
            import plane_geometry
            border=plane_geometry.outline(plane["bounds"],plane.get("notches",[]))
            if border!=[tuple(pt) for pt in plane.get("outline",[])]:
                issues.append("地参考面与开口约束不一致")
        for i,(key,net,layers,path,box,rad) in enumerate(shapes):
            if layers!=all_layers:
                continue
            x,y=(box[0]+box[2])/2,(box[1]+box[3])/2
            if net==plane["net"]:
                if not left<x<right or not top<y<bottom or any(a<=x<=c and b<=y<=d for a,b,c,d in voids):
                    issues.append(f"接地孔处于参考面以外 {key}")
                    continue
                if contact is not None:
                    join(contact,i)
                contact=i
            elif not any(min(box[0]-a,box[1]-b,c-box[2],d-box[3])>=r["clearance_mm"]-.0002
                         for a,b,c,d in voids):
                issues.append(f"非地通孔缺反焊盘 {key}")
        if contact is None:
            issues.append("参考面无接地点")
    for net,members in by_net.items():
        groups={root(i) for i in members}
        if len(groups)>1:
            issues.append(f"{net} 分成 {len(groups)} 个未连接铜组")
    return {"status":"fail" if issues else "pass","issues":issues,
            "pads":len(pads),"segments":len(segments),"vias":len(vias),
            "nets":sum(not n.startswith("!")for n in by_net),
            "near_clearance_mm":None if closest is None else round(closest,5),
            "scope":"同层走线、顶面正交焊盘和贯通孔的几何连通与保守铜距，正片地层按已核矩形开窗检查。"}
