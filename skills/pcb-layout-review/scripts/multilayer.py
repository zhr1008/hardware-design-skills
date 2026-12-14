"""Positive reference planes and constrained signal escapes for small rigid boards.

Internal indexing is zero based, including both outside layers. All spans are through.
The keep-clear windows use outward rounded bounding boxes, never negative plane fiction.
"""
from collections import defaultdict
from itertools import combinations
import math
import board_candidate as base
from design_graph import check_fields, number
from graph_kicad import write, uid


def stack(graph, count):
    cfg=graph["board"]
    if "GND" not in graph["nets"]:
        raise ValueError("多层参考需明确 GND，不能猜测分区地之间的连接")
    layers=["F.Cu"]+[f"In{i}.Cu" for i in range(1,count-1)]+["B.Cu"]
    signals=[0,*range(2,count-2),count-1]
    copper=cfg.get("copper_mm",[.035]*count)
    dielectric=cfg.get("dielectric_mm",[.18,1.10,.18] if count==4 else [.14,.18,.75,.18,.14])
    for records,n,low,high in ((copper,count,.009,.14),(dielectric,count-1,.04,3)):
        if (not isinstance(records,list) or len(records)!=n or
                not all(low<=number(x,"叠层厚度",positive=True)<=high for x in records)):
            raise ValueError("铜及介质厚度的数量或取值错误")
    total=round(sum(copper)+sum(dielectric),6)
    if not .4<=total<=4.0:
        raise ValueError("试验叠层过厚或过薄")
    policy=cfg.get("routing",{})
    check_fields(policy,{"critical","trunks","match","return_mm","max_length_mm","via_limit","pairs"},"布线")
    trunks=policy.get("trunks",{})
    limits=policy.get("max_length_mm",{})
    critical=policy.get("critical",[])
    budgets=policy.get("via_limit",{})
    groups=policy.get("match",[])
    if (not all(isinstance(v,dict) for v in (trunks,limits,budgets)) or
            not isinstance(groups,list) or not isinstance(critical,list)):
        raise ValueError("布线约束类型不合法")
    require=set(critical)|set(trunks)|set(limits)|set(budgets)
    for group in groups:
        check_fields(group,{"nets","skew_mm"},"等长组")
        nets=group["nets"]
        if not isinstance(nets,list) or not 2<=len(set(nets))==len(nets):
            raise ValueError("长度差约束需要至少两个不同的点对点网络")
        require.update(nets)
        number(group["skew_mm"],"准许长度差",nonnegative=True)
    pairs=policy.get("pairs",[])
    paired=set()
    if not isinstance(pairs,list):
        raise ValueError("差分约束需要数组")
    for pair in pairs:
        check_fields(pair,{"nets","layer","gap_mm","skew_mm","parallel_min_mm"},"差分对")
        keys=pair["nets"]
        if (not isinstance(keys,list) or len(keys)!=2 or len(set(keys))!=2 or
                set(keys)&(paired|set(trunks)) or pair["layer"] not in {layers[i]for i in signals}):
            raise ValueError("差分对需要独立信号和合法布线层，禁止与普通内层约束重复")
        if number(pair["gap_mm"],"差分边缘间距",positive=True)<cfg.get("clearance_mm",.25):
            raise ValueError("差分铜距小于全局铜距")
        number(pair["skew_mm"],"差分偏差",nonnegative=True)
        number(pair["parallel_min_mm"],"平行段",positive=True)
        require.update(keys)
        paired.update(keys)
    # A trunk may have many receiving pads. Length and skew still refer to
    # point-to-point flight paths; total copper is not a delay bound for a tree.
    point_pairs=paired|set(limits)|{key for group in groups for key in group["nets"]}
    for key in require:
        pins=graph["nets"].get(key)
        if not pins or key=="GND" or len(pins)<2 or (key in point_pairs and len(pins)!=2):
            raise ValueError(f"{key} 关键布线约束必须对应真实网络，等长和长度预算只接受点对点信号")
    for net,layer in trunks.items():
        if layer not in {layers[i] for i in signals if i not in (0,count-1)}:
            raise ValueError(f"{net} 指定的主干必须是六层板的可布线内层，禁止穿过参考面")
    for m in limits.values():
        number(m,"线长预算",positive=True)
    for n in budgets.values():
        if type(n) is not int or not 0<=n<=10:
            raise ValueError("单网通孔数须为 0 至 10")
    radius=number(policy.get("return_mm",2.5),"回流过孔距离",positive=True)
    if radius>10:
        raise ValueError("回流搜索半径超过 10 mm，须复核物理布置")
    return {"stack":layers,"signals":signals,"references":[1,count-2],"copper_mm":copper,
            "dielectric_mm":dielectric,"thickness_mm":total,"critical":sorted(require),
            "trunks":trunks,"match":groups,"pairs":pairs,"return_mm":radius,"max_length_mm":limits,
            "via_limit":budgets,"node_limit":850000,
            "stack_source":"declared" if {"copper_mm","dielectric_mm"}<=set(cfg) else "assumed"}


def layer_records(r):
    return " ".join(f'({2 if layer=="B.Cu" else 2+2*index} "{layer}" signal)'
                    for index,layer in enumerate(r["stack"]) if index)


def kicad_stack(r):
    lines=['(stackup']
    for i,layer in enumerate(r["stack"]):
        lines.append(f'(layer "{layer}" (type "copper") (thickness {r["copper_mm"][i]}))')
        if i<len(r["dielectric_mm"]):
            kind='prepreg' if i%2==0 else 'core'
            lines.append(f'(layer "dielectric {i+1}" (type "{kind}") (thickness {r["dielectric_mm"][i]}) (material "FR4"))')
    return " ".join(lines)+") "


def rectangle(x0,y0,x1,y1):
    return [(x0,y0),(x1,y0),(x1,y1),(x0,y1)]


def window(x,y,dx,dy,c):
    return tuple(round(v,5) for v in (x-dx-c,y-dy-c,x+dx+c,y+dy+c))


def reference_plane(graph, r, positions, route):
    # A conservative void also keeps the AD solid region independent of repour settings.
    edge=r["edge_mm"]+.05
    outline=(edge,edge,round(r["width_mm"]-edge,5),round(r["height_mm"]-edge,5))
    clear=r["clearance_mm"]+.04
    holes=[tuple(h) for h in r["keepouts"]]
    contacts=[]
    for ref,(x,y) in positions.items():
        for k,pad in graph["land_patterns"][ref]["pads"].items():
            if not pad["drill"]:
                continue
            point=(x+pad["x"],y+pad["y"])
            if graph["parts"][ref]["pins"][k]=="GND":
                contacts.append(point)
            else:
                holes.append(window(*point,pad["width"]/2,pad["height"]/2,clear))
    for net,(x,y) in route["vias"]:
        if net=="GND":
            contacts.append((x,y))
        else:
            holes.append(window(x,y,r["via_mm"]/2,r["via_mm"]/2,clear))
    # Merge overlapping or too-close anti-pads. Keep isolated islands and shorts out.
    merged=[]
    while holes:
        a,b,c,d=holes.pop()
        for j,(x,y,u,v) in enumerate(merged):
            if max(a-u,b-v,x-c,y-d)<.21:
                merged.pop(j)
                holes.append((min(a,x),min(b,y),max(c,u),max(d,v)))
                break
        else:
            merged.append((a,b,c,d))
    import plane_geometry
    polygon,cuts,inner=plane_geometry.separate(outline,merged)
    for x,y,u,v in cuts+inner:
        if any(x-.1<=a<=u+.1 and y-.1<=b<=v+.1 for a,b in contacts):
            raise ValueError("参考面开窗吞掉接地孔，需调整孔位")
    if not contacts:
        raise ValueError("没有连接参考面的接地通孔")
    result={"net":"GND","layers":r["references"],"bounds":outline,"voids":inner,
            "contacts":contacts,"area_mm2":round(plane_geometry.area(polygon)-
                sum((u-x)*(v-y) for x,y,u,v in inner),4)}
    if cuts:
        result.update(outline=polygon,notches=cuts)
    return result


def filled_outline(plane):
    """Fracture each rectangular void to the nearest boundary on its left.

    Keep both sides of each zero-width slit. KiCad's filled_polygon is a simple walk
    through outer and inverse inner boundaries. AD receives separate hole contours.
    """
    if plane.get("outline"):
        import plane_geometry
        return plane_geometry.walk(plane)
    a,b,c,d=plane["bounds"]
    rects=plane["voids"]
    children=defaultdict(list)
    used=set()
    for i,(x,y,u,v) in enumerate(rects):
        mid=round((y+v)/2,5)
        while mid in used or any(mid in (r[1],r[3]) for r in rects):
            mid=round(mid+.00001,5)
        used.add(mid)
        _,parent=max([(a,-1)]+[(e,j) for j,(_,f,e,g) in enumerate(rects) if e<x and f<mid<g])
        children[parent].append((mid,i))
    def bridge(parent,x):
        for height,i in sorted(children[parent],reverse=True):
            left,top,right,bottom=rects[i]
            yield from [(x,height),(left,height),(left,bottom),(right,bottom)]
            yield from bridge(i,right)
            yield from [(right,top),(left,top),(left,height),(x,height)]
    return rectangle(a,b,c,d)+list(bridge(-1,a))


def zone_records(r,route,net):
    plane=route["planes"][0]
    border=plane.get("outline") or rectangle(*plane["bounds"])
    def pts(data):
        return " ".join(f"(xy {x} {y})" for x,y in data)
    for index in r["references"]:
        layer=r["stack"][index]
        yield (f'(zone (net {net}) (net_name "/GND") (layer "{layer}") (uuid "{uid("reference-"+layer)}") '
               f'(hatch edge .5) (connect_pads yes (clearance {r["clearance_mm"]})) (min_thickness .15) (filled_areas_thickness no) '
               '(fill yes (thermal_gap .3) (thermal_bridge_width .3)) '
               f'(polygon (pts {pts(border)})) '
               f'(filled_polygon (layer "{layer}") (pts {pts(filled_outline(plane))})))')


def hits_window(p,q,rect,margin):
    lo,hi=0.,1.
    for axis in (0,1):
        x=p[axis]
        dx=q[axis]-x
        a=rect[axis]-margin
        b=rect[axis+2]+margin
        if abs(dx)<1e-10:
            if not a<=x<=b:
                return False
        else:
            enter,leave=sorted(((a-x)/dx,(b-x)/dx))
            lo,hi=max(lo,enter),min(hi,leave)
            if lo>hi:
                return False
    return True


def return_coverage(r,route):
    """Screen every transition. Only the named critical set has a contractual radius."""
    if not route.get("planes"):
        return {"scope":"no_plane","items":[]}
    ground=route["planes"][0]["contacts"]
    result=[]
    for net,p in route["vias"]:
        if net=="GND":
            continue
        near=min((math.dist(p,q)for q in ground),default=math.inf)
        layers=sorted({i for name,i,a,b in route["segments"] if name==net
                       and min(math.dist(p,a),math.dist(p,b))<.0002})
        refs=sorted({min(r["references"],key=lambda ref:abs(ref-i)) for i in layers})
        focus=net in r["critical"]
        changed=len(refs)>1
        state=("review" if len(layers)<2 else "same_reference" if not changed and not focus
               else "near" if near<=r["return_mm"] else "outside" if focus else "review")
        result.append({"net":net,"xy":p,"layers":[i+1 for i in layers],"references":[i+1 for i in refs],
            "critical":focus,"nearest_ground_mm":round(near,5) if math.isfinite(near) else None,"status":state})
    return {"items":result,"review_count":sum(v["status"] in ("review","outside")for v in result),
            "screen_mm":r["return_mm"],"scope":"所有非地过孔。按相邻参考层筛查，非关键网超距转复审，不能推断实测回流。"}


def constraints(graph,r,positions,route):
    plane=route["planes"][0]
    plane_nets=set(r["critical"])
    if "functional" in r:
        plane_nets.update(r["functional"]["nodes"])
        plane_nets.update(l["net"] for l in r["functional"]["loops"])
    checks=[]
    lengths=defaultdict(float)
    counts=defaultdict(int)
    used=defaultdict(set)
    # Length is drawn centreline plus a conservative full barrel per signal via.
    for net,pos in route["vias"]:
        if net=="GND":
            continue
        counts[net]+=1
        lengths[net]+=r["thickness_mm"]
        clearance=min(math.dist(pos,p) for p in plane["contacts"])
        if net in plane_nets:
            checks.append({"what":"return_via","net":net,"via":pos,"nearest_mm":round(clearance,5),
                           "max_mm":r["return_mm"],"ok":clearance<=r["return_mm"]})
    windows=[]
    pins=base.centers(graph,positions)
    for net,i,p,q in route["segments"]:
        lengths[net]+=math.dist(p,q)
        used[net].add(r["stack"][i])
        if i not in r["signals"]:
            raise ValueError("信号线段进入参考层")
        if net in plane_nets:
            launches=[pins[ref+"."+k]for ref,k in graph["nets"][net]
                      if graph["land_patterns"][ref]["pads"][k]["drill"]]
            launches.extend(x for key,x in route["vias"] if key==net)
            for rect in [*plane["voids"],*plane.get("notches",[])]:
                if not hits_window(p,q,rect,r["trace_mm"]/2):
                    continue
                if any(rect[0]<=x<=rect[2] and rect[1]<=y<=rect[3] for x,y in launches):
                    continue
                windows.append({"net":net,"layer":r["stack"][i],"from":p,"to":q,"void":rect})
    if plane_nets:
        checks.append({"what":"reference_projection","crossings":windows,"ok":not windows})
    for net,layer in r["trunks"].items():
        checks.append({"what":"inner_route","net":net,"layer":layer,"ok":layer in used[net]})
    for net,limit in r["max_length_mm"].items():
        checks.append({"what":"length","net":net,"actual_mm":round(lengths[net],5),
                       "max_mm":limit,"ok":0<lengths[net]<=limit})
    for net,limit in r["via_limit"].items():
        checks.append({"what":"via_budget","net":net,"actual":counts[net],"max":limit,"ok":counts[net]<=limit})
    for spec,row in zip(r.get("pairs",[]),route.get("pairs",[]),strict=True):
        first,second=spec["nets"]
        skew=abs(lengths[first]-lengths[second])
        checks.append({"what":"coupled_run",**row,"skew_mm":spec["skew_mm"],"actual_mm":round(skew,5),
                       "ok":skew<=spec["skew_mm"]+1e-6 and row["parallel_mm"]>=spec["parallel_min_mm"]
                       and not counts[first] and not counts[second]})
    for group in r["match"]:
        values=[lengths[k] for k in group["nets"]]
        diff=max(values)-min(values)
        checks.append({"what":"skew","actual_mm":round(diff,5),**group,"ok":min(values)>0 and diff<=group["skew_mm"]})
    if "functional" in r:
        import functional_route
        checks.extend(functional_route.sensitive_checks(graph,r,positions,route))
    return {"return_coverage":return_coverage(r,route),"limits":checks,"lengths_mm":{k:round(v,5) for k,v in sorted(lengths.items())},
            "signal_layers":{k:sorted(v) for k,v in used.items()},"ok":all(t["ok"] for t in checks),
            "scope":"线长为线段中心线加每个信号通孔的整板厚度上界。未覆盖封装、电气延迟、孔残桩和场分布。"}

class MultilayerGrid(base.Grid):
    """Route through vias on every copper layer, with signal escapes and ground stitching."""
    def __init__(self,graph,r,positions):
        super().__init__(graph,r,positions)
        self.graph=graph
        self.positions=positions
        self.stitches=[]
        self.nearby=sorted((math.hypot(i,j),i,j) for i in range(-16,17) for j in range(-16,17)
                           if 0<i*i+j*j<=256)
        self.grounds=[(i,j) for i,j,ls,_ in self.by_net["GND"] if len(ls)>1]

    def valid_via(self,net,i,j):
        return (self.edge+1<=i<=self.width-self.edge-1 and self.edge+1<=j<=self.height-self.edge-1
                and (i,j) not in self.no_via and self.via_obstacles.get((i,j),set())<={net})

    def drill(self,net,grid):
        if len(self.vias)>=self.rules["max_vias"]:
            return False
        i,j=grid
        if not self.valid_via(net,i,j):
            return False
        pos=(round(i*self.step,4),round(j*self.step,4))
        self.vias.append((net,pos))
        self.obstruct(net,*pos,self.via_radius,self.via_radius,self.layers,True)
        if net=="GND":
            self.grounds.append(grid)
        return True

    def escape(self,net,pin,layer):
        x,y,layers,ref=pin
        if layer in layers:
            return x,y,(layer,),ref
        # The tail is intentionally short. Search nearby axial and diagonal exits,
        # then routable offset exits for dense SMD pin rows.
        for _,dx,dy in self.nearby:
            a,b=x+dx,y+dy
            if not self.valid_via(net,a,b):
                continue
            trail=self.path(net,pin,(a,b,(0,),ref),allowed_layers=(0,))
            if not trail or len(trail)>20:
                continue
            if self.drill(net,(a,b)):
                if len(trail)>1 and not self.commit(net,trail):
                    raise ValueError("未接通换层支线 "+ref)
                return a,b,(layer,),ref
        return None

    def stitch(self,pos):
        i,j=(round(x/self.step) for x in pos)
        maximum=self.rules["return_mm"]/self.step
        if any(math.dist(a,(i,j))<=maximum-.25 for a in self.grounds):
            return
        for distance,x,y in self.nearby:
            if distance>maximum:
                break
            if max(abs(x),abs(y))*self.step<self.rules["via_mm"]+self.clearance+.08:
                continue
            if self.drill("GND",(i+x,j+y)):
                self.stitches.append(self.vias[-1][1])
                return

    def route_net(self,net,attempt):
        points=sorted(self.by_net[net],key=lambda p:p[:2],reverse=bool(attempt%2))
        target=self.rules["trunks"].get(net)
        restriction=None
        before=len(self.vias)
        if target:
            layer=self.rules["stack"].index(target)
            ends=[self.escape(net,p,layer) for p in points]
            if not all(ends):
                self.unfinished.append({"net":net,"reason":"内层逃线失败"})
                return
            points=ends
            restriction=(layer,)
        done=points[:1]
        pending=points[1:]
        while pending:
            _,a,b=min((math.hypot(a[0]-b[0],a[1]-b[1]),a,b) for a in done for b in pending)
            trail=self.path(net,a,b,allowed_layers=restriction)
            if not self.commit(net,trail):
                self.unfinished.append(dict(net=net,pins=[a[3],b[3]]))
            done.append(b)
            pending.remove(b)
        if net in self.rules["critical"]:
            for key,point in self.vias[before:]:
                if key==net:
                    self.stitch(point)

    def differential(self,rule):
        # Two aligned headers, symmetric 45 degree breakouts and parallel centre.
        # Refuse an apparent length match obtained by swapping polarity.
        pins=base.centers(self.graph,self.positions)
        k=self.rules["stack"].index(rule["layer"])
        first,second=rule["nets"]
        by_part={}
        for net in rule["nets"]:
            for ref,pin in self.graph["nets"][net]:
                pad=self.graph["land_patterns"][ref]["pads"][pin]
                if k and not pad["drill"]:
                    raise ValueError("非顶层差分主干需要两端均为镀通孔")
                by_part.setdefault(ref,{})[net]=pins[ref+"."+pin]
        if len(by_part)!=2 or any(len(a)!=2 for a in by_part.values()):
            raise ValueError("自动差分通道要求两只互相对应的连接器")
        start,end=by_part.values()
        delta=[end[first][i]-start[first][i] for i in range(2)]
        axis=0 if abs(delta[0])>abs(delta[1]) else 1
        shift=1-axis
        if start[first][axis]>end[first][axis]:
            start,end=end,start
        middle=(start[first][shift]+start[second][shift])/2
        pitch=start[second][shift]-start[first][shift]
        sep=rule["gap_mm"]+self.rules["trace_mm"]
        if (abs(pitch)<sep or any(abs(start[key][shift]-end[key][shift])>.0001 for key in rule["nets"])
                or any(abs(t[first][axis]-t[second][axis])>.0001 for t in (start,end))):
            raise ValueError("差分端点不对齐、极性反接或间距不足，禁止偷换两线")
        offset=(abs(pitch)-sep)/2
        a,b=start[first][axis],end[first][axis]
        fan=2.0
        low,high=a+fan+offset,b-fan-offset
        if high<=low:
            raise ValueError("连接器之间没有足够的差分逃线距离")
        for net in rule["nets"]:
            base_line=start[net][shift]
            inner=middle+math.copysign(sep/2,base_line-middle)
            def point(u,v):
                return (round(u,5),round(v,5)) if axis==0 else (round(v,5),round(u,5))
            line=[start[net],point(a+fan,base_line),point(low,inner),point(high,inner),
                  point(b-fan,base_line),end[net]]
            for p,q in zip(line,line[1:]):
                if math.dist(p,q)<.0001:
                    continue
                steps=math.ceil(math.dist(p,q)/self.step)
                for j in range(steps+1):
                    x,y=[p[m]+(q[m]-p[m])*j/steps for m in (0,1)]
                    self.obstruct(net,x,y,self.trace_radius,self.trace_radius,(k,),False)
                self.segments.append([net,k,p,q])
        return {"nets":rule["nets"],"parallel_mm":round(high-low,5),"gap_mm":rule["gap_mm"],
                "layer":rule["layer"],"impedance":"not_solved"}

    def route(self,attempt):
        def order(net):
            nodes=self.by_net[net]
            length=max(math.dist(a[:2],b[:2]) for a,b in combinations(nodes,2))
            return (net not in self.rules["critical"],net not in self.rules["trunks"],
                    length if attempt%2==0 else -length,net)
        pairs=[self.differential(rule) for rule in self.rules["pairs"]]
        reserved={key for q in pairs for key in q["nets"]}
        signal=sorted((n for n in self.by_net if n!="GND" and n not in reserved),key=order)
        for net in signal:
            if net in self.rules["critical"]:
                self.route_net(net,attempt)
        # Each SMD ground gets a real, connected fan-out. A plated pin reaches both planes directly.
        for pin in self.by_net["GND"]:
            if len(pin[2])==1 and not self.escape("GND",pin,self.rules["references"][0]):
                self.unfinished.append({"net":"GND","pin":pin[-1],"reason":"接地扇出未完成"})
        for net in signal:
            if net not in self.rules["critical"]:
                self.route_net(net,attempt)
        return {"segments":self.segments,"vias":self.vias,"stitches":self.stitches,"pairs":pairs,
                "unrouted":self.unfinished,"search_nodes":self.visited,
                "length_mm":round(sum(math.dist(a,b) for _,_,a,b in self.segments),4)}


def build(directory,graph,meta,attempts):
    if len(graph["parts"])>80 or meta["library_readback"]["pad_count"]>240:
        raise ValueError("多层候选规模上限为 80 个顶面位号与 240 个焊盘")
    r=base.rules(graph)
    options=[]
    log=[]
    lanes=any(p["kind"]=="IC" for p in graph["parts"].values())
    search=[3,4,5,0,1,2] if lanes else list(range(attempts))
    if "functional" in r:
        import functional_route
        import functional_placement
        search=list(range(6))
    for i in search:
        if len(log)>=attempts and any(candidate[0][:3]==(0,0,0) for candidate in options):
            break
        try:
            current=graph
            if "functional" in r:
                pos,angles=functional_placement.place(graph,r,i)
                current=functional_placement.placed_graph(graph,angles)
                route=functional_route.FunctionalGrid(current,r,pos).route(i)
                route["rotations"]=angles
            else:
                pos=base.placement(graph,r,i)
                route=MultilayerGrid(graph,r,pos).route(i)
            near=base.proximity(current,pos,r)
            plane=reference_plane(current,r,pos,route)
            route["planes"]=[plane]
            audit=constraints(current,r,pos,route)
            score=(len(route["unrouted"]),sum(not t["within"] for t in near),
                   sum(not t["ok"] for t in audit["limits"]),
                   round(route["length_mm"]+6*len(route["vias"]),4))
            if "functional" in r:
                lengths=sum(q["mm"] for q in audit["limits"] if q["what"]=="sense_tree")
                score=(*score[:3],audit["return_coverage"]["review_count"],round(3*lengths+score[-1],4))
            log.append({"candidate":i,"score":score,"local":near,"limits":audit["limits"],
                        "unfinished":route["unrouted"],"vias":len(route["vias"]),"length_mm":route["length_mm"]})
            options.append((score,i,pos,route,audit))
        except ValueError as err:
            log.append({"candidate":i,"error":str(err)})
    if not options:
        raise ValueError("未找到合规参考面或布局。"+log[0]["error"])
    score,i,positions,route,audit=min(options,key=lambda v:v[:2])
    write(directory/"Design.kicad_pcb",base.render(graph,meta,r,positions,route))
    return {"schema":"experimental-board-v1","graph_sha256":graph["snapshot"],"candidates":log,
            "selected":i,"rules":r,"positions":positions,"rotations":route.get("rotations",{}),
            "segments":len(route["segments"]),
            "via_count":len(route["vias"]),"length_mm":route["length_mm"],"unrouted":route["unrouted"],
            "copper":{k:route[k] for k in ("segments","vias","planes","stitches","pairs")},
            "integrity":audit,"bounded":score[:3]==(0,0,0),"native_checks":"required",
            "excluded":["阻抗与全波回流","温升和载流","传播延迟与串扰","板厂叠层及工艺","装配和安规"]}
