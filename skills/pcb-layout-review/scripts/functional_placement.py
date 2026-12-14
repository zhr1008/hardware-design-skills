"""Constraint-first placement of high-Z networks, independent of reference or project names.

Uses native pin indices, amplifier model order, the external terminations and net graph.
The library footprint is immutable. Rotations are carried into both physical adapters.
"""
from __future__ import annotations

from collections import defaultdict
from math import dist, hypot, inf

from design_graph import check_fields,number
import board_candidate as pcb


def rotation(x,y,angle):
    if angle not in (0,90,180,270):
        raise ValueError("仅支持正交旋转")
    for _ in range(angle//90):
        x,y=y,-x
    return x,y


def orient_pad(pad,angle):
    x,y=rotation(pad["x"],pad["y"],angle)
    w,h=pad["width"],pad["height"]
    if angle in (90,270):
        w,h=h,w
    return {**pad,"x":x,"y":y,"width":w,"height":h}


def placed_graph(graph,angles):
    forms=dict(graph["land_patterns"])
    for ref,angle in angles.items():
        if graph["parts"][ref]["kind"] not in ("R","C","L"):
            raise ValueError("只为无极性 RLC 自动选择方向")
        old=forms[ref]
        forms[ref]={**old,"pads":{n:orient_pad(p,angle)for n,p in old["pads"].items()}}
    return {**graph,"land_patterns":forms}


def connections(graph):
    """Extract feedback and summing nodes even for an externally supplied pin list."""
    nodes={}
    loops=[]
    members=defaultdict(list)
    for ref,part in graph["parts"].items():
        for i,unit in enumerate(part.get("models",[]),1):
            if (unit.get("type")!="opamp" and not (unit.get("type")=="subckt" and
                    unit.get("ports")==["IN+","IN-","VCC","VEE","OUT"])):
                continue
            ip,im,power,ground,op=unit["order"]
            pins=part["pins"]
            out=pins[op]
            for pin,role in ((im,"feedback"),(ip,"input")):
                net=pins[pin]
                if net in ("GND",out,pins[power]):
                    continue
                if any(graph["parts"][r]["kind"]=="PORT" for r,_ in graph["nets"][net]):
                    continue
                nodes.setdefault(net,[]).append([ref,pin,role])
            if pins[im]==out:
                loops.append(dict(driver=ref,unit=i,output=op,negative=im,net=out,feedback=None))
            for key,p in graph["nets"][out]:
                item=graph["parts"][key]
                if item["kind"]=="R" and pins[im] in item["pins"].values() and pins[im]!=out:
                    q=next(q for q,x in item["pins"].items() if x==pins[im])
                    loops.append(dict(driver=ref,unit=i,output=op,negative=im,net=out,
                                      feedback=key,output_pad=p,negative_pad=q))
                if item["kind"]=="R" and item.get("purpose") in ("容性负载隔离","输出隔离"):
                    members[ref].append(key)
    return {"nodes":nodes,"loops":loops,"members":dict(members)}


def connect_limits(graph,r):
    info=connections(graph)
    kind=graph["board"].get("strategy","signal" if graph.get("channels") or graph.get("logic") else "classic")
    if kind not in ("signal","classic"):
        raise ValueError("未知策略，使用 signal 或 classic")
    if kind!="signal":
        return
    limits=graph["board"].get("layout_limits",{})
    check_fields(limits,{"feedback_mm","sense_mm","sense_vias","bypass_route_mm"},"layout_limits")
    caps={"feedback_mm":6.0,"sense_mm":28.0,"sense_vias":0,"bypass_route_mm":10.0,**limits}
    for key,v in caps.items():
        if key=="sense_vias":
            if type(v) is not int or not 0<=v<=4:
                raise ValueError("高阻节点过孔预算应为 0–4")
        else:
            number(v,key,positive=True)
    r["functional"]={**info,"budget":caps,
      "origin":{k:"project" if k in limits else "trial_default"for k in caps},
      "scope":"RF 与反相脚应贴近来自器件布线指南。距离、过孔与走线预算为项目约束或待确认的试验默认值。"}
    existing=r["near"]
    for loop in info["loops"]:
        if not loop["feedback"]:
            continue
        for a,b in (("output","output_pad"),("negative","negative_pad")):
            pins=[loop["driver"]+"."+loop[a],loop["feedback"]+"."+loop[b]]
            prior=next((p for p in existing if set(p["pins"])==set(pins)),None)
            if prior:
                prior["max_mm"]=min(caps["feedback_mm"],prior["max_mm"])
            else:
                existing.append({"pins":pins,"max_mm":caps["feedback_mm"]})


def place(graph,r,attempt):
    """Place from frozen anchors, driver endpoints and electrical incidence.

    Candidate locations are ranked against component bodies and reference text
    allowance, then physical pin-to-pin distances and the distinct signal regions.
    """
    parts=graph["parts"]
    patterns=graph["land_patterns"]
    fixed=r["anchors"]
    w,h=r["width_mm"],r["height_mm"]
    clearance=max(r["edge_mm"],1.5)
    centers={}
    angles={}
    occupied={}
    pads={}
    plan=r["functional"]
    noise=plan["nodes"]
    feedback={l["feedback"] for l in plan["loops"] if l["feedback"]}
    polarity={}
    for block in plan["loops"]:
        ref=block["driver"]
        a,b=parts[ref]["models"][block["unit"]-1]["order"][:2]
        polarity[ref,a]=polarity[ref,b]=(a,b)
    near=defaultdict(list)
    for constraint in r["near"]:
        a,b=constraint["pins"]
        near[a].append((b,constraint["max_mm"]))
        near[b].append((a,constraint["max_mm"]))
    geometry={}
    for ref,form in patterns.items():
        geometry[ref]={}
        for angle in ([0,180,90,270] if ref not in fixed and parts[ref]["kind"] in ("R","C","L") else [0]):
            ps={k:orient_pad(p,angle)for k,p in form["pads"].items()}
            a,b=pcb.bounds({"pads":ps})
            # Leave a real annotation corridor above each part on the top overlay.
            geometry[ref][angle]=(max(a+.69,1.52),b+1.06,ps)
    def free(x,y,ax,ay):
        if min(x-ax,y-ay,w-x-ax,h-y-ay)<clearance:
            return False
        if any(x+ax>x1 and y+ay>y1 and x-ax<x2 and y-ay<y2 for x1,y1,x2,y2 in r["keepouts"]):
            return False
        return not any(abs(x-u)<ax+aa+.4 and abs(y-v)<ay+bb+.48 for u,v,aa,bb in occupied.values())
    def put(ref,x,y,rot=0):
        a,b,ps=geometry[ref][rot]
        if not free(x,y,a,b):
            raise ValueError("锚点与结构边界或相邻位号冲突 "+ref)
        occupied[ref]=(x,y,a,b)
        centers[ref]=(x,y)
        if rot:
            angles[ref]=rot
        for pin,p in ps.items():
            pads[ref+"."+pin]=(x+p["x"],y+p["y"])
    for ref,p in fixed.items():
        put(ref,*p)
    # Unconstrained headers use the connector rows from the general placer.
    loose=[ref for ref,item in parts.items() if ref not in centers and item["kind"]=="PORT"]
    if loose:
        trial=pcb.placement(graph,r,attempt%3)
        for ref in loose:
            put(ref,*trial[ref])

    def endpoints(net):
        return [pads[k+"."+v] for k,v in graph["nets"][net] if k+"."+v in pads]
    def external(ref):
        seen=[]
        for unit in parts[ref].get("models",[]):
            if len(unit["order"]) not in (4,5):
                continue
            k=unit["order"][4 if len(unit["order"])==5 else 1]
            key=parts[ref]["pins"][k]
            for neighbor,_ in graph["nets"][key]:
                if parts[neighbor]["kind"]=="R":
                    for n in parts[neighbor]["pins"].values():
                        if n!=key and n!="GND":
                            seen.extend(endpoints(n))
            seen.extend(endpoints(key))
        return sum(x for x,_ in seen)/len(seen) if seen else w/2
    ICs=sorted((k for k in parts if parts[k]["kind"]=="IC" and k not in centers),key=lambda k:(external(k),k))
    for i,ref in enumerate(ICs):
        a,b,_=geometry[ref][0]
        tx=.55*(w*(i+.5)/len(ICs))+.45*external(ref)
        ty=h*(.48,.56,.42,.52,.46,.59)[attempt%6]
        x,y=min(((x,y)for x in range(3,int(w)-2,2) for y in range(3,int(h)-2,2)
                 if free(x,y,a,b)),key=lambda xy:dist(xy,(tx,ty)),default=(0,0))
        put(ref,x,y)
    pending=set(parts)-set(centers)
    def priority(ref):
        p=parts[ref]
        if ref in feedback:
            return 0,0,ref
        if p.get("purpose")=="电源去耦":
            return 1,0,ref
        if p.get("purpose") in ("输出隔离","容性负载隔离"):
            return 2,0,ref
        ties=[net for net in p["pins"].values() if net in noise]
        if ties:
            return 3 if any(node[2]=="feedback" for net in ties for node in noise[net]) else 4,0,ref
        return (5,-sum(len(endpoints(n)) for n in p["pins"].values()if n and n!="GND"),ref)
    while pending:
        ref=min(pending,key=priority)
        pending.remove(ref)
        part=parts[ref]
        pulls=[]
        for pin,net in part["pins"].items():
            if net:
                for remote,k in graph["nets"][net]:
                    other=remote+"."+k
                    if other not in pads:
                        continue
                    role=parts[remote]["kind"]
                    weight=1/max(1,len(graph["nets"][net])-1)
                    if net=="GND":
                        weight=.002
                    elif net in noise:
                        weight=22 if role=="IC" else 1.4
                    elif role=="PORT" and part.get("purpose")=="滤波":
                        weight=9
                    elif role=="IC" and ref in feedback:
                        weight=10
                    pulls.append((pin,pads[other],weight,None))
            for other,limit in near[ref+"."+pin]:
                if other in pads:
                    pulls.append((pin,pads[other],44,limit))
        weight=sum(t[2] for t in pulls)
        if weight<.02:
            tx,ty=w/2,h/2
        else:
            tx,ty=(sum(pt[axis]*k for _,pt,k,_ in pulls)/weight for axis in (0,1))
        # First refine the local region, then expand only if occupied.
        row_best=None
        for radius,step in ((11,1),(24,2),(max(w,h),3)):
            span=round(radius)
            for x in range(max(2,round(tx)-span),min(int(w),round(tx)+span+1),step):
                for y in range(max(2,round(ty)-span),min(int(h),round(ty)+span+1),step):
                    for rot,(ax,ay,ps) in geometry[ref].items():
                        if not free(x,y,ax,ay):
                            continue
                        cost=.05*hypot(x-tx,y-ty)
                        for pin,pos,k,limit in pulls:
                            pad=ps[pin]
                            dx=x+pad["x"]-pos[0]
                            dy=y+pad["y"]-pos[1]
                            distance=hypot(dx,dy)
                            cost+=k*(distance+.05*min(abs(dx),abs(dy)))
                            if limit:
                                cost+=1e4*max(0,distance-limit)
                        if ref in feedback and rot in (0,180):
                            cost+=90
                        # Prefer pin banks leading toward the exterior rather than across the IC.
                        for pin,net in part["pins"].items():
                            if net not in noise:
                                continue
                            for driver,t,_ in noise[net]:
                                ux,uy=centers[driver]
                                px,py=pads[driver+"."+t]
                                if (px-ux)*(x-ux)<=0:
                                    cost+=90
                                if ref not in feedback and (ux-px)*ps[pin]["x"]<0:
                                    cost+=25
                                if ref not in feedback:
                                    # Keep the inverting and non-inverting fan-ins in disjoint half
                                    # planes. A feedback loop wrapped around an unrelated pad traps it.
                                    if (driver,t) in polarity:
                                        a,b=polarity[driver,t]
                                        other=pads[driver+"."+(b if t==a else a)]
                                        if (py-other[1])*(y-(py+other[1])/2)<=0:
                                            cost+=420
                                        # Prefer a bank of horizontal resistor bodies with signal
                                        # pads facing outward and summing pads toward the amplifier.
                                        if rot in (90,270):
                                            cost+=48
                                        if t==b and abs(x-px)<6:
                                            cost+=120
                                    if attempt%2:
                                        cost+=.8*abs(x-px)
                        trial=(cost,x,y,rot)
                        if row_best is None or trial<row_best:
                            row_best=trial
            if row_best is not None:
                break
        if row_best is None:
            raise ValueError("当前元件边界内无法放置 "+ref)
        put(ref,*row_best[1:])
    return centers,angles
