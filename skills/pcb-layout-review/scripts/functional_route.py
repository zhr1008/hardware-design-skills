"""Local feedback first, multipoint signal trees, ground returns and geometric path evidence."""
from collections import defaultdict,Counter
import heapq
import math

from multilayer import MultilayerGrid
from board_candidate import centers


def split_taps(route,points=()):
    """An electrical tee must be an actual shared track endpoint in both target formats."""
    targets=defaultdict(set)
    for net,layer,p,q in route["segments"]:
        targets[net,layer].update((tuple(p),tuple(q)))
    for net,layer,p in points:
        targets[net,layer].add(tuple(p))
    for net,loc in route["vias"]:
        for key,layer in targets:
            if net==key:
                targets[net,layer].add(tuple(loc))
    lines=[]
    seen=set()
    for net,l,p,q in route["segments"]:
        a,b=p
        c,d=q
        candidates=[z for z in targets[net,l] if min(a,c)<=z[0]<=max(a,c) and min(b,d)<=z[1]<=max(b,d)
                    and abs((z[0]-a)*(d-b)-(z[1]-b)*(c-a))<1e-7]
        candidates.sort(key=lambda z:math.dist(p,z))
        for x,y in zip(candidates,candidates[1:]):
            entry=(net,l,*sorted((x,y)))
            if entry not in seen:
                lines.append([net,l,x,y])
                seen.add(entry)
    route["segments"]=lines
    route["length_mm"]=round(sum(math.dist(a,b)for _,_,a,b in lines),4)
    return route


class FunctionalGrid(MultilayerGrid):
    """Route endpoints onto the nearest part of the tree, not back to the nearest pin."""
    def __init__(self,graph,r,positions):
        self.board_intent=r["functional"]
        self.quiet=set(self.board_intent["nodes"])
        self.loops={x["net"] for x in self.board_intent["loops"]}
        self.focus=self.quiet|self.loops|set(r["critical"])
        self.pair_lanes=set()
        super().__init__(graph,r,positions)

    def obstruct(self,net,x,y,dx,dy,layers,solid):
        super().obstruct(net,x,y,dx,dy,layers,solid)
        # The rectangular reference anti-pad is larger than a round signal via.
        # Respect both its projection and the projection of already routed critical tracks.
        through=solid and len(layers)>1 and net not in ("","GND")
        if not through and not (not solid and net in self.focus):
            return
        margin=self.clearance+.04+self.trace_radius+.11
        if through:
            # Prevent a chain of neighbouring anti-pads from merging into a long
            # bounding rectangle which can cut through a return via or signal.
            halo=self.via_radius+2*(self.clearance+.04)+.22
            for i in range(math.ceil((x-dx-halo)/self.step),math.floor((x+dx+halo)/self.step)+1):
                for j in range(math.ceil((y-dy-halo)/self.step),math.floor((y+dy+halo)/self.step)+1):
                    # A stitching hole contacts the plane and creates no anti-pad.
                    self.via_obstacles[i,j].add("GND")
            span_x=dx+margin
            span_y=dy+margin
        else:
            span_x=span_y=self.via_radius+margin
        for i in range(math.ceil((x-span_x)/self.step),math.floor((x+span_x)/self.step)+1):
            for j in range(math.ceil((y-span_y)/self.step),math.floor((y+span_y)/self.step)+1):
                if through:
                    for layer in self.layers:
                        self.obstacles[i,j,layer].add(net)
                else:
                    self.via_obstacles[i,j].add(net)

    def connect(self,net,attempt,top=False):
        nodes=list(self.by_net[net])
        if len(nodes)<2:
            return
        layer=self.rules["trunks"].get(net)
        target=None
        first_via=len(self.vias)
        if layer:
            k=self.rules["stack"].index(layer)
            # Terminate and allocate each escape before committing any trunk.
            nodes=[self.escape(net,pin,k)for pin in nodes]
            if not all(nodes):
                self.unfinished.append({"net":net,"reason":"主干逃线不可达"})
                return
            target=(k,)
        if top:
            target=(0,)
            nodes=[(x,y,(0,),token)for x,y,_,token in nodes]
        drivers={loop['driver']+'.'+loop['output'] for loop in self.board_intent["loops"]if loop['net']==net}
        drivers.update(ref+"."+pin for ref,pin,_ in self.board_intent['nodes'].get(net,[]))
        def first(p):
            port=self.graph["parts"][p[3].split(".")[0]]["kind"]=="PORT"
            return (p[3] not in drivers,not port,(1 if attempt%2 else -1)*p[0],p[1],p[3])
        nodes.sort(key=first)
        x,y,ls,token=nodes.pop(0)
        tree={(x,y,k)for k in ls}
        while nodes:
            options=[]
            for pin in nodes:
                x,y,ls,token=pin
                # A layer transfer costs more than several additional millimetres of trace.
                rank=lambda p:(abs(p[0]-x)+abs(p[1]-y)+(0 if p[2] in ls else 25),p)
                cost,loc=min(map(rank,tree))
                options.append((cost,token,pin,loc))
            done=False
            for _,token,pin,goal in sorted(options):
                i,j,z=goal
                if pin[0]==i and pin[1]==j and z in pin[2]:
                    nodes.remove(pin)
                    done=True
                    break
                trail=self.path(net,pin,(i,j,(z,),"tree"),allowed_layers=target)
                if not trail:
                    continue
                # If A* met an earlier branch en route, stop at that electrical tee.
                for index,t in enumerate(trail[1:],1):
                    if t in tree:
                        trail=trail[:index+1]
                        break
                if not self.commit(net,trail):
                    continue
                tree.update(trail)
                tree.update((pin[0],pin[1],l)for l in pin[2])
                nodes.remove(pin)
                done=True
                break
            if not done:
                self.unfinished.append({"net":net,"reason":"支路受阻","pins":[node[3]for node in nodes]})
                break
        if not top and net!="GND":
            for key,point in self.vias[first_via:]:
                if key==net:
                    self.stitch(point)

    def route(self,attempt):
        def key(n):
            nodes=self.by_net[n]
            span=max(math.dist(p[:2],q[:2])for p in nodes for q in nodes)
            return ((1 if attempt%2 else -1)*span,n)
        pairs=[self.differential(rule)for rule in self.rules["pairs"]]
        reserved={k for item in pairs for k in item["nets"]}
        all_nets=set(self.by_net)-reserved-{"GND"}
        attention=set(self.rules["critical"])
        focus=((self.loops|self.quiet)&all_nets)-set(self.rules["trunks"])
        # Route feedback before the long-haul buses even when both are declared critical.
        for net in sorted(focus,key=lambda n:(n not in self.loops,key(n))):
            self.connect(net,attempt,top=not self.board_intent["budget"]["sense_vias"])
        rails={self.graph["parts"][ref]["pins"][pin]for ref,pin in (
            item["pins"][0].split(".")for item in self.graph.get("placement_intent",[])
            if item["rule"]=="decoupling-via-pair")}
        for net in sorted(rails-focus):
            self.connect(net,attempt)
        for pin in self.by_net["GND"]:
            if len(pin[2])==1 and not self.escape("GND",pin,self.rules["references"][0]):
                self.unfinished.append({"net":"GND","pin":pin[3],"reason":"接地扇出失败"})
        for net in sorted(all_nets-focus-rails,key=lambda n:(n not in attention,n not in self.rules["trunks"],key(n))):
            self.connect(net,attempt)
        points=[(net,l,(round(x*self.step,4),round(y*self.step,4)))
                for net,group in self.by_net.items()for x,y,ls,_ in group for l in ls]
        result={"segments":self.segments,"vias":self.vias,"stitches":self.stitches,"pairs":pairs,
                "unrouted":self.unfinished,"search_nodes":self.visited}
        return split_taps(result,points)


def path_length(r,route,net,origin,finish):
    """Shortest drawn copper path between actual pad centres, adding through-barrel span."""
    adjacent=defaultdict(list)
    def edge(x,y,cost):
        adjacent[x].append((cost,y))
        adjacent[y].append((cost,x))
    def node(p,l):
        return (round(p[0],4),round(p[1],4),l)
    for key,k,a,b in route["segments"]:
        if key==net:
            edge(node(a,k),node(b,k),math.dist(a,b))
    for n,p in route["vias"]:
        if n==net:
            for layer in r["signals"][1:]:
                edge(node(p,0),node(p,layer),r["thickness_mm"])
    queue=[(math.dist(origin,a[:2]),a)for a in adjacent if a[2]==0 and math.dist(origin,a[:2])<=.19]
    heapq.heapify(queue)
    seen=set()
    while queue:
        distance,u=heapq.heappop(queue)
        if u in seen:
            continue
        seen.add(u)
        tail=math.dist(finish,u[:2])
        if u[2]==0 and tail<=.19:
            return round(distance+tail,5)
        for gap,v in adjacent[u]:
            if v not in seen:
                heapq.heappush(queue,(distance+gap,v))
    return None


def sensitive_checks(graph,r,positions,route):
    if "functional" not in r:
        return []
    spec=r["functional"]
    pins=centers(graph,positions)
    checks=[]
    caps=spec["budget"]
    counts=Counter(n for n,p in route["vias"])
    lengths=defaultdict(float)
    for n,layer,a,b in route["segments"]:
        lengths[n]+=math.dist(a,b)
    for n,objects in spec["nodes"].items():
        total=lengths[n]+counts[n]*r["thickness_mm"]
        checks.append({"what":"sense_tree","net":n,"sinks":objects,"mm":round(total,5),"vias":counts[n],
                       "budget_mm":caps["sense_mm"],"via_limit":caps["sense_vias"],
                       "ok":0<total<=caps["sense_mm"] and counts[n]<=caps["sense_vias"]})
    for l in spec["loops"]:
        a,b=l["driver"]+"."+l["output"],l["driver"]+"."+l["negative"]
        if l["feedback"]:
            # Only the two copper arms are included, not the resistor body.
            requests=[(a,l["feedback"]+"."+l["output_pad"]),(b,l["feedback"]+"."+l["negative_pad"])]
        else:
            requests=[(a,b)]
        for start,end in requests:
            ref,p=start.split(".")
            net=graph["parts"][ref]["pins"][p]
            d=path_length(r,route,net,pins[start],pins[end])
            checks.append({"what":"feedback_arm","net":net,"pins":[start,end],"actual_mm":d,
                           "max_mm":caps["feedback_mm"],"ok":d is not None and d<=caps["feedback_mm"]})
    for entry in graph.get("placement_intent",[]):
        if entry["rule"]!="decoupling-via-pair":
            continue
        a,b=entry["pins"]
        ref,p=a.split(".")
        n=graph["parts"][ref]["pins"][p]
        length=path_length(r,route,n,pins[a],pins[b])
        checks.append({"what":"bypass_path","net":n,"pins":[a,b],"actual_mm":length,
                       "max_mm":caps["bypass_route_mm"],"ok":length is not None and length<=caps["bypass_route_mm"]})
    return checks
