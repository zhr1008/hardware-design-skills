"""Draw a physical branch incidence graph. All adapters consume the same numbered hot spots.

Coordinates are positive down; one unit is a schematic grid step. Routes are
Manhattan segments with explicit T connections. No symbol positions come from a project.
"""
from collections import Counter
from math import ceil


def formula(mapping):
    groups=[]
    for source,gain in mapping.items():
        part=("" if abs(abs(gain)-1)<1e-10 else f"{abs(gain):.4g} ")+source
        groups.append(("- " if gain<0 else "+ ")+part)
    return " ".join(groups).removeprefix("+ ")


def units_for(graph,units):
    # Ground weights join the negative/positive summing bus horizontally.
    for ch in graph["channels"]:
        for ref in ch["positive"]+ch["negative"]:
            units[ref]=[{"shape":"R","pins":{"1":(-3,0,0),"2":(3,0,180)},
                         "flow":("1","2"),"vertical":False}]
    return units


def layout(graph,units):
    parts=graph["parts"]
    logic=graph.get("logic")
    channels=graph.get("channels",[])
    if not logic:
        units=units_for(graph,units)
    opened=[]
    placed=[]
    wires=[]
    labels=[]
    junctions=set()
    heads=[]
    ground=[]
    tags=[]
    sections=[]
    pins={}
    def point(key,x,y,field):
        ref,unit=key
        placed.append({"key":key,"at":(x,y),"field":field})
        result={}
        for pin,(dx,dy,_) in units[ref][unit-1]["pins"].items():
            loc=x+dx,y+dy
            if loc in pins:
                raise ValueError("图上两个不同热点重合 "+ref+"."+pin)
            pins[loc]=(ref,pin)
            result[pin]=loc
        return result

    def wire(net,*path):
        for a,z in zip(path,path[1:]):
            if a==z:
                continue
            if not net or (a[0]!=z[0] and a[1]!=z[1]):
                raise ValueError("通道图存在斜接或悬空网络")
            wires.append((net,a,z))

    def end(net,here,side="left",is_ground=False):
        labels.append((net,here,side))
        if is_ground and net=="GND":
            ground.append(here)

    def weight_group(refs,net,cx,cy,sign,terminal,feedback=None):
        post=cx-10
        base=cy if terminal is None else terminal[1]
        if not refs:
            if terminal is None:
                raise ValueError("输入汇集点未连接")
            origin=(cx-24,base)
            wire(net,origin,terminal)
            end(net,origin,"right")
            return
        bus=[]
        for i,ref in enumerate(refs):
            p=base+sign*i*5
            sym=point((ref,1),cx-21,p,(0,-2.6))
            sig=parts[ref]["pins"]["1"]
            if parts[ref]["pins"]["2"]!=net:
                raise ValueError("电导支路接到错误节点 "+ref)
            start=(cx-28,p)
            wire(sig,start,sym["1"])
            end(sig,start,"right")
            elbow=(post,p)
            wire(net,sym["2"],elbow)
            bus.append(elbow)
        if terminal is not None:
            wire(net,bus[0],terminal)
        if feedback:
            bus.append((post,feedback))
        for a,z in zip(bus,bus[1:]):
            wire(net,a,z)
        if terminal is not None:
            # Keep the local net identifier inside its own horizontal segment.
            end(net,(cx-17,base),"left")
        return bus[0]

    def result(ch,cx,y,node):
        output=ch["output"]
        if ch.get("ladder"):
            prior=ch["raw"]
            for index,branch in enumerate(ch["ladder"]):
                x=cx+16+16*index
                after=branch["node"]
                series=point((branch["series"],1),x,y,(0,-2.6))
                wire(prior,node,series["1"])
                tap=(x+6,y)
                wire(after,series["2"],tap)
                if branch["shunt"]:
                    capacitor=point((branch["shunt"],1),tap[0],y+5,(4,-.7))
                    wire(after,tap,capacitor["1"])
                    anchor=(tap[0],y+10)
                    wire("GND",capacitor["2"],anchor)
                    end("GND",anchor,is_ground=True)
                end_label=(tap[0]+2,y)
                wire(after,tap,end_label)
                end(after,end_label)
                prior,node=after,end_label
            return
        tap=(cx+23,y)
        if ch["isolate"]:
            body=point((ch["isolate"],1),cx+16,y,(0,-2.6))
            wire(ch["raw"],node,body["1"])
            wire(output,body["2"],tap)
        else:
            wire(output,node,tap)
        arrow=(cx+26,y)
        wire(output,tap,arrow)
        end(output,arrow)
        if ch["shunt"]:
            cap=point((ch["shunt"],1),tap[0],y+5,(4,-.7))
            wire(output,tap,cap["1"])
            anchor=(tap[0],y+10)
            wire("GND",cap["2"],anchor)
            end("GND",anchor,is_ground=True)

    longest=max(4,max(len(k)for k in graph["nets"]))
    # Fixed unit pitch; a longer external name expands margins, never the font.
    extra=max(0,ceil(.72*longest)-7)
    if logic:
        from logic_drawing import arrange
        width,cursor=arrange(graph,point,wire,end,heads,sections,opened,extra)
        channels=[{"active":True,"driver":g["ref"],"bypass":g["bypass"],
                   "pin_order":[*g["order"][:2],*g["supply"],g["order"][2]]} for g in logic["gates"]]
    else:
        columns=2 if len(channels)>1 else 1
        ladder=max((len(ch.get("ladder",[])) for ch in channels),default=0)
        pitch=71+2*extra+32*max(0,ladder-1)
        width=max(115,columns*pitch+14)
        cursor=12
        for index in range(0,len(channels),columns):
            row=channels[index:index+columns]
            above=max(11,*(7+5*max(0,len(t["positive"])-1) for t in row))
            below=max(15,*(8+5*max(0,len(t["negative"])-1)for t in row))
            cy=cursor+above
            for col,ch in enumerate(row):
                cx=(width//2 if columns==1 else 7+col*pitch+pitch//2)
                out=ch["output"]
                parked=ch.get("parked")
                caption=ch.get("caption") or ("Unused amplifier / bias" if parked else out+"   =   "+formula(ch["coefficients"]))
                heads.append((cx-pitch//2+2,cursor,caption))
                sections.append({"x":cx-pitch//2+1,"y":cursor+1.5,"w":pitch-3,"h":above+below-2,"net":out})
                if not ch["active"]:
                    tap=weight_group(ch["positive"],out,cx,cy,-1,None)
                    result(ch,cx,cy,tap)
                    continue
                unit=point((ch["driver"],ch["unit"]),cx,cy-2,(.7,-2.7))
                plus,minus,_,_,output=ch["pin_order"]
                if unit[output]!=(cx+5,cy):
                    raise ValueError("运放符号输入输出与实脚不对应")
                positive,negative,raw=ch["positive_net"],ch["negative_net"],ch["raw"]
                weight_group(ch["positive"],positive,cx,cy,-1,unit[plus])
                joint=(cx+8,cy)
                wire(raw,unit[output],joint)
                if ch["feed"]:
                    bend=cy+max(10,5*len(ch["negative"])+1)
                    weight_group(ch["negative"],negative,cx,cy,1,unit[minus],bend)
                    # Rf.1 is output and Rf.2 is summing node. Reverse its horizontal symbol.
                    units[ch["feed"]][0].update(pins={"2":(-3,0,0),"1":(3,0,180)},flow=("2","1"))
                    feed=point((ch["feed"],1),cx,bend,(0,-2.6))
                    wire(negative,(cx-10,bend),feed["2"])
                    wire(raw,feed["1"],(joint[0],bend),joint)
                else:
                    wire(raw,unit[minus],(cx-7,cy+2),(cx-7,cy+8),(joint[0],cy+8),joint)
                if ch["isolate"] or parked:
                    end(raw,(joint[0],cy+8 if not ch["feed"] else bend),"left")
                if not parked:
                    result(ch,cx,cy,joint)
            cursor+=above+below+4

    heads.append((9,cursor,"I/O  /  Supply and local bypass"))
    y=cursor+12
    x=13
    interfaces=[k for k,v in parts.items()if v["kind"]=="PORT"]
    for ref in interfaces:
        sym=units[ref][0]
        if sym["shape"]!="header" or sym["extent"]>14:
            raise ValueError("接口超过单排表达边界")
        if x+13+extra>=width-3:
            x=13
            y+=23
        instance=point((ref,1),x,y,(0,-sym["extent"]-4.5))
        for key,pos in instance.items():
            net=parts[ref]["pins"][key]
            dest=(pos[0]+3,pos[1])
            if not net:
                raise ValueError("端口中存在未声明的空脚")
            wire(net,pos,dest)
            end(net,dest)
        x+=18+extra
    for ref in dict.fromkeys(t["driver"] for t in channels if t["active"]):
        ch=next(t for t in channels if t.get("driver")==ref)
        c=ch["bypass"]
        if x+22>width-5:
            x=13
            y+=23
        supply=point((ref,len(units[ref])),x+3,y,(-4,-.5))
        cap=point((c,1),x+13,y,(4,-.5))
        power,ret=ch["pin_order"][2:4]
        for pin,cpin,d in ((power,"1",-1),(ret,"2",1)):
            net=parts[ref]["pins"][pin]
            top=(x+3,y+5*d)
            tap=(x+8,y+5*d)
            anchor=(x+8,y+7*d)
            wire(net,supply[pin],top,tap,(x+13,y+5*d),cap[cpin])
            wire(net,tap,anchor)
            end(net,anchor,is_ground=d==1)
        x+=25
    expected=Counter((ref,part) for ref,v in units.items() for part in range(1,len(v)+1))
    if Counter(r["key"]for r in placed)!=expected:
        raise ValueError("原理图有重复、缺失或未分配的单元")
    # Infer junctions only from segment endpoints; reject contacts across nets.
    hits=Counter()
    owner={}
    for net,a,z in wires:
        for loc in (a,z):
            if owner.setdefault(loc,net)!=net:
                raise ValueError("两网误接 "+net)
            hits[loc]+=1
    for pos,(ref,pin) in pins.items():
        if parts[ref]["pins"][pin]!=owner.get(pos):
            raise ValueError(f"图上热点未正确接入 {ref}.{pin}")
    for loc,count in hits.items():
        if count>=3:
            junctions.add(loc)
    for i,(net,a,z) in enumerate(wires):
        for other,p,q in wires[i+1:]:
            if other==net:
                continue
            if all(max(min(a[j],z[j]),min(p[j],q[j]))<=min(max(a[j],z[j]),max(p[j],q[j]))for j in (0,1)):
                raise ValueError(f"图面存在未经许可的跨网交叉 {net} / {other}")
    return {"placements":placed,"units":units,"wires":wires,"labels":labels,
            "opened":opened,"junctions":sorted(junctions),"headings":heads,"ground":ground,
            "sections":sections,"width":width,"height":y+20}
