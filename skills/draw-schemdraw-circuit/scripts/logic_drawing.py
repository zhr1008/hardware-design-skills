"""Draw combinational DAGs by depth. Keep local fan-outs wired and exact pin IDs visible."""
from collections import defaultdict


def arrange(graph,point,wire,end,headings,sections,opened,extra):
    spec=graph["logic"]
    levels=defaultdict(list)
    rank={k:0 for k in spec["inputs"]}
    parked=[]
    for gate in spec["gates"]:
        if gate["parked"]:
            parked.append(gate)
            continue
        level=1+max(rank[k] for k in gate["inputs"])
        rank[gate["output"]]=level
        levels[level].append(gate)
    n=max(levels)
    if parked:
        levels[n+1]=parked
    spacing=36+2*extra
    width=max(112,spacing*len(levels)+14)
    pitch=16
    bottom=17+pitch*max(map(len,levels.values()))
    center=(bottom+16)//2
    starts={}
    sinks=defaultdict(list)
    for level,gates in levels.items():
        x=(width-spacing*len(levels))//2+spacing*(level-1)+spacing//2
        title=f"Logic stage {level}" if level<=n else "Unused   /   input bias"
        headings.append((x-spacing//2+2,13,title))
        sections.append({"x":x-spacing//2+1,"y":14.5,"w":spacing-2,"h":bottom-14})
        # Align consecutive levels by net order when the truth-vector enumeration differs.
        next_level=levels.get(level+1,[])
        preferred=[k for g in next_level for k in g["inputs"]]
        def order(g):
            return preferred.index(g["output"]) if g["output"] in preferred else len(preferred)
        for i,g in enumerate(sorted(gates,key=order)):
            y=center+(2*i+1-len(gates))*pitch//2
            pins=point((g["ref"],g["unit"]),x,y,(0,-4.3))
            a,b,t=(pins[k]for k in g["order"])
            if g["parked"]:
                opened.append(t)
            else:
                starts[g["output"]]=t
            left,right=g["inputs"]
            if left==right:
                branch=(a[0]-3,y)
                wire(left,a,(branch[0],a[1]),branch,(branch[0],b[1]),b)
                sinks[left].append(branch)
            else:
                sinks[left].append(a)
                sinks[right].append(b)
    # Each local trunk occupies a disjoint vertical range. Wider jumps use named stubs.
    taken=defaultdict(list)
    driven=set()
    for net,src in starts.items():
        x,y=src
        dest=[p for p in sinks[net] if spacing-13<=p[0]-x<=spacing-10]
        spine=x+(spacing-10)//2
        if dest:
            rows=sorted({y,*(p[1]for p in dest)})
            if not any(lo<=rows[-1] and rows[0]<=hi for lo,hi in taken[spine]):
                taken[spine].append((rows[0],rows[-1]))
                wire(net,src,(spine,y))
                for lo,hi in zip(rows,rows[1:]):
                    wire(net,(spine,lo),(spine,hi))
                for p in dest:
                    wire(net,(spine,p[1]),p)
                    driven.add(p)
                end(net,(x+1,y))
                continue
        wire(net,src,(x+4,y))
        end(net,(x+4,y))
    for net,loads in sinks.items():
        for p in loads:
            if p not in driven:
                stop=(p[0]-4,p[1])
                wire(net,stop,p)
                end(net,stop,"right")
    return width,bottom+5
