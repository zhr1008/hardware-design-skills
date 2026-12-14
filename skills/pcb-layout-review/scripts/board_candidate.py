"""Bounded project-only layout. Layer indices are physical, top first."""
from collections import defaultdict
import heapq
import math

from design_graph import check_fields, number, verify_graph
from graph_kicad import q, uid, footprint_id, expectations, write

LAYERS=("F.Cu","B.Cu")


def bounds(pattern):
    pads=pattern["pads"].values()
    return (max(abs(p["x"])+p["width"]/2 for p in pads),
            max(abs(p["y"])+p["height"]/2 for p in pads))


def pad_text(k,p,assignment="",identity="",rotation=0):
    plated=p["drill"]>0
    kind="thru_hole" if plated else "smd"
    layers='"*.Cu" "*.Mask"' if plated else '"F.Cu" "F.Paste" "F.Mask"'
    hole=f'(drill {p["drill"]})' if plated else ""
    angle=f" {rotation}" if rotation else ""
    return (f'(pad {q(k)} {kind} {p["shape"]} (at {p["x"]} {p["y"]}{angle}) '
            f'(size {p["width"]} {p["height"]}) {hole} (layers {layers}) {assignment} {identity})')


def properties(pattern,ref,value,rotation=0):
    w,h=bounds(pattern)
    text_position=f'0 {-h-1.35:.4f}'
    if rotation:
        from functional_placement import rotation as turn
        x,y=turn(0,-(w if rotation in (90,270) else h)-1.35,(360-rotation)%360)
        text_position=f'{x:.4f} {y:.4f} 0'
    # Keep the visible ref clear of pads and fabrication body.
    output=[f'(property "Reference" {q(ref)} (at {text_position}) (layer "F.SilkS") '
            '(effects (font (size 1 1) (thickness .15))))',
            f'(property "Value" {q(value)} (at 0 {h+1.4:.4f}) (layer "F.Fab") (hide yes) '
            '(effects (font (size 1 1) (thickness .15))))']
    through=any(p["drill"] for p in pattern["pads"].values())
    output.append("(attr through_hole)" if through else "(attr smd)")
    for layer,space,width in [("F.CrtYd",.5,.05),("F.Fab",.16,.1)]:
        a,b=w+space,h+space
        output.append(f'(fp_rect (start {-a:.5f} {-b:.5f}) (end {a:.5f} {b:.5f}) '
                      f'(stroke (width {width}) (type default)) (fill none) (layer "{layer}"))')
    if len(pattern["pads"])>2 and "1" in pattern["pads"]:
        first=pattern["pads"]["1"]
        x=(-1 if first["x"]<=0 else 1)*(w+.54)
        y=first["y"]
        output.append(f'(fp_circle (center {x:.5f} {y:.5f}) (end {x+.13:.5f} {y:.5f}) '
                      '(stroke (width .12) (type default)) (fill yes) (layer "F.SilkS"))')
    return output


def library_footprint(pattern):
    name=pattern["library_key"]
    lines=[f'(footprint {q(name)} (version 20241229) (generator "pcbnew") (layer "F.Cu")']
    lines+=properties(pattern,"REF**",name)
    lines.extend(pad_text(k,p) for k,p in pattern["pads"].items())
    return "\n".join(lines)+")\n"


def rules(graph):
    config=graph["board"]
    check_fields(config,{"width_mm","height_mm","trace_mm","clearance_mm","anchors","near","keepouts","via_mm",
                         "hole_mm","layers","max_vias","edge_mm","routing","dielectric_mm","copper_mm","placement_budget","strategy","layout_limits"},"board")
    defaults={"width_mm":60,"height_mm":40,"trace_mm":.25,"clearance_mm":.25,
              "via_mm":.65,"hole_mm":.30,"edge_mm":1.1}
    spec={k:number(config.get(k,v),k,positive=True) for k,v in defaults.items()}
    count=config.get("layers",2)
    if (type(count) is not int or count not in (2,4,6) or not 15<=spec["width_mm"]<=180 or not 15<=spec["height_mm"]<=160
            or not .15<=spec["trace_mm"]<=1.25 or not .15<=spec["clearance_mm"]<=2
            or spec["hole_mm"]<.25 or not spec["hole_mm"]+.25<=spec["via_mm"]<=1.6 or spec["edge_mm"]<.8):
        raise ValueError("超出 2、4、6 层候选的布局或线宽/铜距/过孔/板边范围")
    spec["max_vias"]=config.get("max_vias",24 if count==2 else 72)
    if count>2:
        import multilayer
        spec.update(multilayer.stack(graph,count))
    elif {"routing","dielectric_mm","copper_mm","placement_budget"} & set(config):
        raise ValueError("多层约束不能在双层后端静默忽略")
    if type(spec["max_vias"]) is not int or not 0<=spec["max_vias"]<=80:
        raise ValueError("通孔预算应在 0 至 80 之间")
    anchors=config.get("anchors",{})
    if not isinstance(anchors,dict) or set(anchors)-set(graph["parts"]):
        raise ValueError("锚点含不存在的器件")
    for ref,p in anchors.items():
        if not isinstance(p,list) or len(p)!=2:
            raise ValueError("锚点为板左上原点 [x_mm,y_mm]")
        for k in p:
            number(k,"锚点",positive=True)
    for ref,part in graph["parts"].items():
        if part.get("side","top")!="top" or "position" in part:
            raise ValueError(f"{ref} 仅支持顶面放置，固定坐标请使用 board.anchors")
    if len({tuple(pt) for pt in anchors.values()})!=len(anchors):
        raise ValueError("多个固定器件锚点重合，存在放置冲突")
    spec["anchors"]=anchors
    spec["keepouts"]=config.get("keepouts",[])
    for rect in spec["keepouts"]:
        if (not isinstance(rect,list) or len(rect)!=4 or not all(number(v,"禁布框",nonnegative=True)>=0 for v in rect)
                or rect[0]>=rect[2] or rect[1]>=rect[3]):
            raise ValueError("禁布区为 [x1,y1,x2,y2]，须与板坐标一致")
    spec["near"]=[dict(p)for p in config.get("near",[])]
    if count>2:
        from functional_placement import connect_limits
        connect_limits(graph,spec)
    elif "strategy" in config or "layout_limits" in config:
        raise ValueError("功能布局预算需要多层候选")
    if "layout_limits" in config and "functional" not in spec:
        raise ValueError("layout_limits 需明确使用 signal 布局")
    for constraint in spec["near"]:
        check_fields(constraint,{"pins","max_mm"},"局部贴近要求")
        if not isinstance(constraint["pins"],list) or len(constraint["pins"])!=2:
            raise ValueError("局部贴近要求给一对实际脚号")
        for token in constraint["pins"]:
            ref,pin=token.split(".")
            if not graph["parts"][ref]["pins"][pin]:
                raise ValueError("贴近要求引用了 NC")
        number(constraint["max_mm"],"局部距离",positive=True)
    return spec


def centers(graph,place):
    return {ref+"."+k:(x+p["x"],y+p["y"]) for ref,(x,y) in place.items()
            for k,p in graph["land_patterns"][ref]["pads"].items()}


def placement(graph,r,attempt):
    """Place fixed components first. Score local signal loops and constrained pin pairs."""
    parts=graph["parts"]
    patterns=graph["land_patterns"]
    w,h=r["width_mm"],r["height_mm"]
    dims={ref:bounds(p) for ref,p in patterns.items()}
    limits={ref:(max(a+.95,1.8),b+1.35) for ref,(a,b) in dims.items()}
    occupied={}
    at={}
    def free(ref,x,y):
        a,b=limits[ref]
        if min(x-a,y-b,w-x-a,h-y-b)<max(r["edge_mm"],1.4):
            return False
        if any(x+a>x1 and y+b>y1 and x-a<x2 and y-b<y2 for x1,y1,x2,y2 in r["keepouts"]):
            return False
        return not any(abs(x-xx)<a+aa+.32 and abs(y-yy)<b+bb+.52 for xx,yy,aa,bb in occupied.values())
    def put(ref,x,y):
        if not free(ref,x,y):
            raise ValueError(f"{ref} 固定位置超出边界或与其他器件/禁布区冲突")
        at[ref]=(x,y)
        occupied[ref]=(x,y,*limits[ref])
    for ref,p in r["anchors"].items():
        put(ref,*p)
    headers=[ref for ref in parts if ref not in at and parts[ref]["kind"]=="PORT"]
    for j,ref in enumerate(headers):
        x=(1+((j//2)+attempt%2)/(1+len(headers)))*w*.45
        y=4.75 if (j+attempt//2)%2==0 else h-4.75
        if free(ref,x,y):
            put(ref,round(x,4),y)
    if r.get("stack") and attempt>=3:
        # Independent channel lanes. Fixed endpoints and connector pins determine
        # their ordering, not the order in which a library happened to be read.
        ICs=[k for k in parts if parts[k]["kind"]=="IC" and k not in at]
        known=centers(graph,at)
        def terminal_x(key):
            end_x=[]
            for pin,net in parts[key]["pins"].items():
                if not net or net=="GND" or len(graph["nets"][net])>3:
                    continue
                for remote,k in graph["nets"][net]:
                    token=remote+"."+k
                    if token in known:
                        end_x.append(known[token][0])
                    elif parts[remote]["kind"]=="R":
                        for v in parts[remote]["pins"].values():
                            if v and v not in ("GND",net):
                                end_x.extend(known[n+"."+j][0] for n,j in graph["nets"][v] if n+"."+j in known)
            return (sum(end_x)/len(end_x) if end_x else w/2,key)
        if ICs:
            lane=max(2*max(limits[ref][0]for ref in ICs)+5,10)
            pitch=min(lane+(attempt%3),w/(len(ICs)+.4))
            for n,ref in enumerate(sorted(ICs,key=terminal_x)):
                x=round(w/2+pitch*(n-(len(ICs)-1)/2)-(3 if attempt%3<2 else 0))
                y=round(h*(.42,.50,.57)[attempt%3])
                if free(ref,x,y):
                    put(ref,x,y)
    pending=set(parts)-set(at)
    near={token:other for pair in r["near"] for s in (pair["pins"],pair["pins"][::-1]) for token,other in [s]}
    while pending:
        def priority(ref):
            pins=parts[ref]["pins"]
            links=sum(other in at for net in set(pins.values()) if net and net!="GND" for other,_ in graph["nets"][net])
            # The first trial prioritizes the IC. Subsequent trials place the constrained
            # neighbour of an existing anchor first, before remaining space is consumed.
            anchored=any(near.get(ref+"."+p,"").split(".")[0] in at for p in pins)
            return (attempt>0 and not anchored,parts[ref]["kind"]!="IC",-sum(ref+"."+p in near for p in pins),-links,
                    -len(pins),ref if attempt%2==0 else tuple(-ord(c) for c in ref))
        ref=min(pending,key=priority)
        pending.remove(ref)
        known=centers(graph,at)
        component=patterns[ref]["pads"]
        targets=[]
        for pin,net in parts[ref]["pins"].items():
            p=component[pin]
            if ref+"."+pin in near and near[ref+"."+pin] in known:
                loc=known[near[ref+"."+pin]]
                targets.append((loc[0]-p["x"],loc[1]-p["y"],18))
            if not net:
                continue
            for other,k in graph["nets"][net]:
                token=other+"."+k
                if token in known:
                    mult=1.5 if parts[other]["kind"]=="IC" else 1
                    weight=.06 if net=="GND" else mult/max(1,len(graph["nets"][net])-1)
                    loc=known[token]
                    targets.append((loc[0]-p["x"],loc[1]-p["y"],weight))
        enforced=[]
        for pair in r["near"]:
            for a,b in (pair["pins"],pair["pins"][::-1]):
                if a.split(".")[0]==ref and b in known:
                    p=component[a.split(".")[1]]
                    enforced.append((known[b][0]-p["x"],known[b][1]-p["y"],pair["max_mm"]))
        def score(x,y):
            center=abs(x-w*.5)+abs(y-h*.45)
            cost=sum(math.hypot(x-a,y-b)*bias for a,b,bias in targets)
            penalty=sum(max(0,math.hypot(x-a,y-b)-limit) for a,b,limit in enforced)
            return cost+center*(.11 if targets and parts[ref]["kind"]!="IC" else 1.45)+1000*penalty
        step=1 if len(parts)<=15 or (enforced and r.get("stack")) else 2
        options=((score(x,y),x,y) for x in range(2,math.floor(w),step)
                 for y in range(3,math.floor(h),step) if free(ref,x,y))
        best=min(options,default=None)
        if not best:
            raise ValueError(f"板界或锚点约束内放不下 {ref}，请调整板框和禁布区")
        put(ref,*best[1:])
    return at


def proximity(graph,place,r):
    locations=centers(graph,place)
    out=[]
    for item in r["near"]:
        a,b=(locations[k] for k in item["pins"])
        gap=math.dist(a,b)
        out.append({**item,"actual_mm":round(gap,5),"within":gap<=item["max_mm"]})
    return out


class Grid:
    """A* with layer changes. Keepout rectangles, both sides of holes and the board edge are obstacles."""
    def __init__(self,graph,r,positions):
        self.rules=r
        self.layers=tuple(r.get("signals",(0,1)))
        self.step=.20 if r["width_mm"]*r["height_mm"]<9000 else .25
        self.width=math.floor(r["width_mm"]/self.step)
        self.height=math.floor(r["height_mm"]/self.step)
        self.by_net=defaultdict(list)
        self.obstacles=defaultdict(set)
        self.no_via=set()
        self.via_obstacles=defaultdict(set)
        self.segments=[]
        self.vias=[]
        self.unfinished=[]
        self.visited=0
        self.via_radius=r["via_mm"]/2
        self.trace_radius=r["trace_mm"]/2
        self.clearance=r["clearance_mm"]
        self.edge=math.ceil((r["edge_mm"]+max(self.trace_radius,self.via_radius))/self.step)
        for x1,y1,x2,y2 in r["keepouts"]:
            self.obstruct("",(x1+x2)/2,(y1+y2)/2,(x2-x1)/2,(y2-y1)/2,self.layers,True)
        for ref,(x,y) in positions.items():
            for k,p in graph["land_patterns"][ref]["pads"].items():
                net=graph["parts"][ref]["pins"][k]
                xx,yy=x+p["x"],y+p["y"]
                layers=self.layers if p["drill"] else (0,)
                self.obstruct(net or "!",xx,yy,p["width"]/2,p["height"]/2,layers,True)
                if net:
                    self.by_net[net].append((round(xx/self.step),round(yy/self.step),layers,ref+"."+k))

    def obstruct(self,net,x,y,dx,dy,layers,solid):
        # 45-degree traces may pass between two vertices. Reserve extra space for half the diagonal step.
        track=self.trace_radius+self.clearance+self.step*.30
        via=self.via_radius+self.clearance+self.step*.25
        ext=max(track,via)
        for i in range(math.floor((x-dx-ext)/self.step),math.ceil((x+dx+ext)/self.step)+1):
            for j in range(math.floor((y-dy-ext)/self.step),math.ceil((y+dy+ext)/self.step)+1):
                delta=math.hypot(max(0,abs(x-i*self.step)-dx),max(0,abs(y-j*self.step)-dy))
                if delta<track:
                    for layer in layers:
                        self.obstacles[i,j,layer].add(net)
                if delta<via:
                    self.via_obstacles[i,j].add(net)
                    if solid:
                        self.no_via.add((i,j))

    def path(self,net,start,stop,*,allowed_layers=None):
        ax,ay,al,_=start
        bx,by,bl,_=stop
        allowed={net}
        route_layers=allowed_layers or self.layers
        todo=[]
        prev={}
        dist={}
        def queue(pt,cost,parent,delta):
            x,y,l=pt
            if cost>=dist.get(pt,1e15):
                return
            dx,dy=abs(bx-x),abs(by-y)
            future=max(dx,dy)+.4142*min(dx,dy)+(0 if l in bl else 23)
            dist[pt]=cost
            prev[pt]=parent
            heapq.heappush(todo,(cost+future,cost,pt,delta))
        for layer in al:
            if self.obstacles.get((ax,ay,layer),set())<=allowed:
                queue((ax,ay,layer),0,None,(0,0))
        while todo:
            _,cost,pt,last=heapq.heappop(todo)
            if cost>dist[pt]:
                continue
            x,y,l=pt
            if (x,y)==(bx,by) and l in bl:
                trail=[]
                while pt is not None:
                    trail.append(pt)
                    pt=prev[pt]
                return trail[::-1]
            self.visited+=1
            if self.visited>self.rules.get("node_limit",450000):
                return []
            for dx,dy in [(1,0),(-1,0),(0,1),(0,-1),(1,1),(-1,-1),(-1,1),(1,-1)]:
                a,b=x+dx,y+dy
                if not (self.edge<=a<=self.width-self.edge and self.edge<=b<=self.height-self.edge):
                    continue
                if self.obstacles.get((a,b,l),set())<=allowed:
                    bend=1.6 if last not in ((dx,dy),(0,0)) else 0
                    queue((a,b,l),cost+(1.41422 if dx and dy else 1)+bend,pt,(dx,dy))
            if (len(self.vias)<self.rules["max_vias"] and (x,y) not in self.no_via
                    and self.via_obstacles.get((x,y),set())<=allowed):
                for target in route_layers:
                    if l!=target and self.obstacles.get((x,y,target),set())<=allowed:
                        queue((x,y,target),cost+23,pt,(0,0))
        return []

    def commit(self,net,path):
        if len(path)<2 or sum(a[2]!=b[2] for a,b in zip(path,path[1:]))+len(self.vias)>self.rules["max_vias"]:
            return False
        active=None
        def mm(x,y):
            return (round(x*self.step,4),round(y*self.step,4))
        for (x,y,l),(a,b,k) in zip(path,path[1:]):
            source,dest=mm(x,y),mm(a,b)
            if k!=l:
                self.vias.append((net,source))
                self.obstruct(net,*source,self.via_radius,self.via_radius,self.layers,True)
                active=None
            else:
                self.obstruct(net,*source,self.trace_radius,self.trace_radius,(l,),False)
                vector=(a-x,b-y)
                if active==vector:
                    self.segments[-1][3]=dest
                else:
                    self.segments.append([net,l,source,dest])
                    active=vector
        return True

    def route(self,order):
        def priority(net):
            nodes=self.by_net[net]
            span=max(math.hypot(a[0]-b[0],a[1]-b[1]) for a in nodes for b in nodes)
            return (net=="GND" if order!=2 else net!="GND",span if order%2==0 else -span,net)
        for net in sorted(self.by_net,key=priority):
            points=sorted(self.by_net[net],key=lambda p:(p[0],p[1]),reverse=bool(order%2))
            done=points[:1]
            pending=points[1:]
            while pending:
                _,a,b=min((math.hypot(a[0]-b[0],a[1]-b[1]),a,b) for a in done for b in pending)
                trace=self.path(net,a,b)
                if not self.commit(net,trace):
                    self.unfinished.append(dict(net=net,pins=[a[3],b[3]]))
                done.append(b)
                pending.remove(b)
        return {"segments":self.segments,"vias":self.vias,"unrouted":self.unfinished,
                "length_mm":round(sum(math.dist(a,b) for _,_,a,b in self.segments),3),
                "search_nodes":self.visited}


def render(graph,meta,r,placement,route):
    _,_,intent=expectations(graph,meta["keys"])
    names=sorted({value for row in intent.values() for value in row["pads"].values()})
    nets={key:index+1 for index,key in enumerate(names)}
    parts=graph["parts"]
    lines=['(kicad_pcb (version 20241229) (generator "pcbnew") (general (thickness 1.6)) (paper "A4")',
           '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (13 "F.Paste" user) (1 "F.Mask" user) '
           '(3 "B.Mask" user) (5 "F.SilkS" user) (7 "B.SilkS" user) (25 "Edge.Cuts" user) '
           '(35 "F.Fab" user) (31 "F.CrtYd" user))',
           '(setup (pad_to_mask_clearance 0)) (net 0 "")']
    lines+=[f'(net {i} {q(n)})' for n,i in nets.items()]
    lines.append(f'(gr_rect (start 0 0) (end {r["width_mm"]} {r["height_mm"]}) '
                 f'(stroke (width .05) (type default)) (fill none) (layer "Edge.Cuts") (uuid "{uid("outline")}"))')
    copper=LAYERS
    if r.get("stack"):
        import multilayer
        copper=tuple(r["stack"])
        lines[0]=lines[0].replace("(thickness 1.6)",f'(thickness {r["thickness_mm"]})')
        lines[1]=lines[1].replace('(2 "B.Cu" signal)', multilayer.layer_records(r))
        lines[2]=lines[2].replace("(setup ", "(setup "+multilayer.kicad_stack(r))
        lines.extend(multilayer.zone_records(r,route,nets["/GND"]))
    for index,(x1,y1,x2,y2) in enumerate(r["keepouts"]):
        lines.append(f'(zone (net 0) (net_name "") (layers {" ".join(map(q,copper))}) (uuid "{uid("ko"+str(index))}") '
                     '(hatch edge .5) (connect_pads (clearance 0)) (min_thickness .2) '
                     '(keepout (tracks not_allowed) (vias not_allowed) (pads not_allowed) '
                     '(copperpour not_allowed) (footprints not_allowed)) '
                     f'(polygon (pts (xy {x1} {y1})(xy {x2} {y1})(xy {x2} {y2})(xy {x1} {y2}))))')
    for ref,item in parts.items():
        x,y=placement[ref]
        pattern=graph["land_patterns"][ref]
        rotation=route.get("rotations",{}).get(ref,0)
        angle=f" {rotation}" if rotation else ""
        lines.append(f'(footprint {q(footprint_id(pattern))} (layer "F.Cu") (at {x} {y}{angle}) '
                     f'(uuid "{uid("fp"+ref)}") (path "/{uid(ref+".1")}") (sheetname "") (sheetfile "Design.kicad_sch")')
        lines+=properties(pattern,ref,item["display"],rotation)
        for num,p in pattern["pads"].items():
            actual=intent[ref]["pads"][num]
            lines.append(pad_text(num,p,f'(net {nets[actual]} {q(actual)})',f'(uuid "{uid("pad"+ref+"."+num)}")',rotation))
        lines.append(')')
    for i,(net,layer,(x,y),(a,b)) in enumerate(route["segments"]):
        lines.append(f'(segment (start {x} {y}) (end {a} {b}) (width {r["trace_mm"]}) '
                     f'(layer "{copper[layer]}") (net {nets["/"+net]}) (uuid "{uid("track"+str(i))}"))')
    for i,(net,(x,y)) in enumerate(route["vias"]):
        lines.append(f'(via (at {x} {y}) (size {r["via_mm"]}) (drill {r["hole_mm"]}) (layers "F.Cu" "B.Cu") '
                     f'(net {nets["/"+net]}) (uuid "{uid("via"+str(i))}"))')
    return "\n".join(lines)+")\n"


def build(directory,graph,meta,attempts=3):
    verify_graph(graph)
    if meta["missing"]:
        raise ValueError("缺少物理封装 "+", ".join(meta["missing"]))
    if graph["board"].get("layers",2) in (4,6):
        import multilayer
        return multilayer.build(directory,graph,meta,attempts)
    if len(graph["parts"])>40 or meta["library_readback"]["pad_count"]>120:
        raise ValueError("双层实验板后端上限为 40 个位号、120 个焊盘，请按功能区拆分")
    r=rules(graph)
    options=[]
    summary=[]
    for i in range(attempts):
        try:
            positions=placement(graph,r,i)
        except ValueError as error:
            summary.append({"candidate":i,"error":str(error)})
            continue
        local=proximity(graph,positions,r)
        route=Grid(graph,r,positions).route(i)
        score=(sum(not x["within"] for x in local),len(route["unrouted"]),
               round(route["length_mm"]+8*len(route["vias"]),3))
        summary.append({"candidate":i,"length_mm":route["length_mm"],"vias":len(route["vias"]),
                        "unfinished":route["unrouted"],"local":local,"score":score})
        options.append((score,i,positions,route))
    if not options:
        raise ValueError(summary[0]["error"])
    score,i,positions,route=min(options,key=lambda trial:trial[:2])
    write(directory/"Design.kicad_pcb",render(graph,meta,r,positions,route))
    return {"schema":"experimental-board-v1","candidates":summary,"selected":i,"rules":r,
            "positions":positions,"segments":len(route["segments"]),"via_count":len(route["vias"]),
            "copper":{"segments":route["segments"],"vias":route["vias"],"planes":[]},
            "length_mm":route["length_mm"],"unrouted":route["unrouted"],"bounded":score[:2]==(0,0),
            "native_checks":"required","excluded":["阻抗与回流","载流和温升","安规","焊盘和板厂工艺","三维装配"]}
