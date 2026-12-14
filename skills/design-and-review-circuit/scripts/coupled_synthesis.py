"""Search and implement a signed multi-input, multi-receiver linear candidate, with an explicit ECO replay."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from itertools import combinations, product
import math

import coupled_network as network
import design_graph as wire
import port_synthesis as linear
from synthesize import Circuit, source, measure


def units(plan):
    return len(plan['buffers'])+len(plan['mix'])+sum(int(row[2]) for f in plan['filters'].values() for row in f['edges'])


def build(channels,gains,buffered,base):
    return {'buffers':list(buffered),'filters':channels,
            'mix':{k:network.weighted(goal,channels[k]['scale'],base) for k,goal in gains.items()},
            'base_ohm':network.preferred_resistance(base),'resistance_basis':'E192 / Vishay Dale 31001, p.1'}


def changed(old,new):
    return [k for k in old['receivers'] if old['receivers'][k]!=new['receivers'][k]]


def explore(target,brief,gains,profile,previous=None):
    b=brief['behavior']
    rec=target['receivers']
    limit=target['max_active_units']
    output=list(rec)
    tested,feasible=0,0
    failures=Counter()
    witnesses={}
    records={'coefficient_matrix':gains,'primitive_budget':limit,'sweeps':{},'combinations':0,
             'scope':'枚举输入隔离子集、正反相电导、0–3 级 RC、插级缓冲及实际负载增益补偿。只在有限阻容范围内选候选。'}
    results=[]
    old=None
    if previous:
        original,old=previous
        permitted={'revision','receivers','intent','max_active_units'}
        if (any(original.get(k)!=target.get(k) for k in set(original)|set(target) if k not in permitted)
                or list(original['receivers'])!=list(rec) or list(original['inputs'])!=list(target['inputs'])
                or original['revision']==target['revision']):
            raise ValueError('旧方案回放只允许同一系统、同一变体、不同版次的接收工况或资源预算更改')
        delta=changed(original,target)
        replay=network.assess(b,gains,profile,rec,old)
        if units(old)>limit:
            replay['inside']=False
            replay['conflicts'].append('active_budget')
        records['replay']={'changed_receivers':delta,'retained_interfaces':[k for k in output if k not in delta],
                'previous_sha256':wire.fingerprint(old),'old_circuit_at_new_boundary':replay,
                'recheck':['共享输入电流与偏置','负载变化的输出和驱动','其他接收端的直流增益、频响与建立']}
        if replay['inside']:
            results.append((-1,old,replay))
    pools={}
    for out,row in gains.items():
        choices,rejected=network.filters(out,row,b,rec[out])
        records['sweeps'][out]={'filters_retained':len(choices),'rejected_by':rejected}
        if old and old['filters'][out] not in choices:
            choices=[old['filters'][out],*choices]
        pools[out]=choices
    if all(pools.values()):
        # Keep the strongest examples of different architectures. Do not fill the beam with identical ratios.
        def diversity(options):
            seen=set()
            for option in options:
                key=(len(option['edges']),sum(r[2] for r in option['edges']),option['scale']!=1.)
                if key not in seen:
                    seen.add(key)
                    yield option
            yield from options
        def shortlist(key):
            out=[]
            for item in diversity(pools[key]):
                if item not in out:
                    out.append(item)
                if len(out)==6:
                    break
            return out
        joint=list(product(*(shortlist(o) for o in output)))
        def priority(group):
            disturbed=sum(old['filters'][o]!=r for o,r in zip(output,group) if o not in delta) if old else 0
            return disturbed,sum(r['rank'] for r in group)
        joint.sort(key=priority)
        records['combinations']=len(joint)
        direct=build(dict(zip(output,joint[0])),gains,(),10000.)
        records['independent_start']={'topology':direct, 'used':units(direct),
               'joint_recheck':network.assess(b,gains,profile,rec,direct)}
        ceiling=1200
        for width in range(len(b['inputs'])+1):
            if width+len(output)>limit:
                failures['active_budget']+=1
                break
            for buffered in combinations(b['inputs'],width):
                for group in joint[:14]:
                    paths=dict(zip(output,group))
                    for base in (10000.,22100.,47000.):
                        choice=build(paths,gains,buffered,base)
                        if units(choice)>limit:
                            failures['active_budget']+=1
                            continue
                        if any(not 100<=r<=2.2e6 for bank in choice['mix'].values()
                               for key in ('plus','minus') for r in bank[key].values()):
                            failures['impedance_range']+=1
                            continue
                        tested+=1
                        m=network.assess(b,gains,profile,rec,choice,check_frequency=False,stop_early=True)
                        if m['inside']:
                            m=network.assess(b,gains,profile,rec,choice)
                        if not m['inside']:
                            failures.update(m['conflicts'])
                            for failure,witness in m.get('witnesses',{}).items():
                                if failure not in witnesses:
                                    witnesses[failure]={'at':witness,'network':choice}
                        else:
                            feasible+=1
                            worst=max(max(point['dc_error_v']/rec[k]['dc_error_v'],
                                          point['pass_error_db']/rec[k]['max_loss_db'],
                                          rec[k]['min_rejection_db']/point['rejection_db'],
                                          point['drive_a']/b['supply']['max_drive_a']) for k,point in m['receivers'].items())
                            cost=sum(x['rank'] for x in group)+.09*units(choice)+.65*worst+base/1e6
                            cost+=sum((0 if r['open_within_window'] else 1.)+1.5*r['load_sensitivity']
                                      for r in m['receivers'].values())
                            if old:
                                cost+=sum(.8 for k in output if k not in delta and (
                                      old['mix'][k]!=choice['mix'][k] or old['filters'][k]!=paths[k]))
                                cost+=.2*(old['buffers']!=choice['buffers'])
                            results.append((cost,choice,m))
                        if tested>=ceiling:
                            break
                    if tested>=ceiling:
                        break
                if tested>=ceiling:
                    break
            if tested>=ceiling or (feasible>16 and (width>=len(b['inputs']) or width>=2)):
                break
        records['budget_exhausted']=tested>=ceiling
    records.update(examined=tested,screened=feasible,excluded=dict(failures),first_violations=witnesses)
    ranked=[]
    for merit,plan,evidence in sorted(results,key=lambda row:row[0]):
        if not any(k['network']==plan for k in ranked):
            ranked.append({'cost':merit,'network':plan,'envelope':evidence,'used':units(plan)})
        if len(ranked)==6:
            break
    return ranked,records


def fixture(b,receivers):
    entries=[source('V',b['supply']['net'],value=b['supply']['v'])]
    for out,r in receivers.items():
        entries.append(source('R',out,value=r['resistance_ohm']))
        if r['capacitance_f']>0:
            entries.append(source('C',out,value=r['capacitance_f']))
    return entries


def tests(b,receivers,goals):
    # Derive every limit from the requested ports, independent of the winning impedance scale.
    centre={k:sum(s['range_v'])/2 for k,s in b['inputs'].items()}
    result=[]
    for j,(out,r) in enumerate(receivers.items()):
        for i,(sig,coef) in enumerate(goals[out].items()):
            base=20*math.log10(abs(coef))
            sample=fixture(b,receivers)
            for k,s in b['inputs'].items():
                sample.append(source('V',k,value=centre[k],series_ohm=s['source_ohm'],ac=float(k==sig)))
            result.append({'id':f'coupled_ac{j}_{i}','mode':'ac','sources':sample,
              'start':r['pass_hz'],'stop':r['stop_hz'],'points':241,
              'condition':{'independent':'conductance_network','excited':sig,'receiver':out},
              'metrics':[measure('passband',out,'db',at=r['pass_hz'],low=base-r['max_loss_db'],high=base+r['max_loss_db']),
                         measure('stopband',out,'db',at=r['stop_hz'],high=base-r['min_rejection_db'])]})
    # Each channel gets its own largest signed step. Other channels stay physically connected and are measured.
    vectors=[]
    for coeff in goals.values():
        pair=[{k:s['range_v'][int((coeff.get(k,0)>0)==high)] for k,s in b['inputs'].items()}
              for high in (False,True)]
        if pair not in vectors and list(reversed(pair)) not in vectors:
            vectors.append(pair)
    slow=max(r['settling_s'] for r in receivers.values())
    fast=min(r['settling_s'] for r in receivers.values())
    if slow/fast>60:
        raise ValueError('建立时间尺度跨度过大，应拆分不同时间基准的联合试验')
    period=1.45*slow
    edge=fast*.002
    for j,(a,z) in enumerate(vectors):
        drive=fixture(b,receivers)
        for k,s in b['inputs'].items():
            drive.append(source('V',k,value=centre[k],series_ohm=s['source_ohm'],
                          pwl=[0,centre[k],period,centre[k],period+edge,a[k],2*period,a[k],2*period+edge,z[k],
                               3*period,z[k],3*period+edge,a[k],4*period,a[k]]))
        metrics=[]
        comparisons=[]
        for n,point in enumerate([centre,a,z,a]):
            for i,(out,r) in enumerate(receivers.items()):
                ideal=linear.evaluate(goals[out],point)
                lo=max(ideal-r['dc_error_v'],b['window_v'][0])
                hi=min(ideal+r['dc_error_v'],b['window_v'][1])
                name=f'dc{n}_{i}'
                metrics.append(measure(name,out,'find',low=lo,high=hi,at=(n+.96)*period))
                if n>0:
                    for op in ('min','max'):
                        label=f'{op}{n}_{i}'
                        window=[period*n+r['settling_s'],period*(n+.97)]
                        metrics.append(measure(label,out,op,low=b['window_v'][0],high=b['window_v'][1],interval=window))
                        comparisons.append([label,name,r['max_residual_v']])
            for i,(k,s) in enumerate(b['inputs'].items()):
                if s['source_ohm']>0:
                    budget=s['budget_a']*s['source_ohm']
                    metrics.append(measure(f'input{n}_{i}',k,'find',at=(n+.96)*period,
                                           low=point[k]-budget,high=point[k]+budget))
        result.append({'id':f'coupled_step{j}','sources':drive,'stop':4*period,'step':fast/160,
                       'metrics':metrics,'condition':{'post_settle':comparisons,'vectors':[centre,a,z,a],
                       'period_s':period,'edge_s':edge,'settle_reference':'measured_late_sample'}})
    return result


def realize(brief,goals,driver,profile,receivers,choice,*,previous_graph=None):
    """Emit physical pins for the selected graph, including all parked channels and local bypasses."""
    b=brief['behavior']
    plan=choice['network']
    circuit=Circuit(brief)
    circuit.block={'id':'coupled','r_tol':b['r_tol'],'c_tol':b['c_tol']}
    rail=b['supply']['net']
    ports=profile['model_units']
    channels=[]

    def op(plus,minus,out,purpose):
        if not len(channels)%len(ports):
            pins={}
            roles={}
            for ip,im,power,gnd,op_pin in ports:
                pins.update({power:rail,gnd:'GND'})
                roles.update({power:'power_in',gnd:'power_in',op_pin:'output',ip:'input',im:'input'})
            comp=circuit.add('U',{'id':driver,'pins':pins,'pin_roles':roles,'purpose':'多端口线性处理'})
            dec=circuit.capacitor(rail,'GND',profile['bypass_f'],bypass=True)
            circuit.parts[dec].update(tolerance=.1,section=comp)
        else:
            comp=channels[-1]['driver']
            dec=channels[-1]['bypass']
        which=len(channels)%len(ports)
        ip,im,_,_,output=ports[which]
        circuit.parts[comp]['pins'].update({ip:plus,im:minus,output:out})
        channels.append({'driver':comp,'unit':which+1,'pin_order':ports[which],'bypass':dec,
                         'positive_net':plus,'negative_net':minus,'raw':out,'purpose':purpose,
                         'active':True,'parked':purpose=='闲置单元偏置','output':out,
                         'positive':[],'negative':[],'feed':None,'isolate':None,'shunt':None,
                         'ladder':[],'coefficients':{plus:1.},'caption':purpose+'  /  '+out})

    taps={'GND':'GND'}
    for i,k in enumerate(b['inputs']):
        taps[k]=k
        if k in plan['buffers']:
            taps[k]=f'HX_S{i}'
            op(k,taps[k],taps[k],'共用源缓冲')
    for i,(out,stage) in enumerate(plan['filters'].items()):
        row=plan['mix'][out]
        prefix=f'HX_O{i}_'
        raw=prefix+'DRV'
        positive=taps.get(row['direct'],prefix+'P')
        negative=prefix+'N' if row['rf'] else raw
        def resistor(a,z,r,purpose):
            ref=circuit.resistor(a,z,r,purpose=purpose)
            circuit.parts[ref]['section']=out
            return ref
        labels={'plus':[],'minus':[]}
        for sign,end,title in (('plus',positive,'同相权重'),('minus',negative,'反相权重')):
            for port,r in row[sign].items():
                labels[sign].append(resistor(taps[port],end,r,title))
        rf=resistor(raw,negative,row['rf'],'负反馈与负载补偿') if row['rf'] else None
        op(positive,negative,raw,'权重与驱动')
        channels[-1].update(positive=labels['plus'],negative=labels['minus'],feed=rf,
                            coefficients=goals[out],caption='加权与驱动  /  '+out)
        last=raw
        for j,(r,c,isolated) in enumerate(stage['edges']):
            if isolated:
                buf=prefix+'BUF'+str(j)
                op(last,buf,buf,'极间缓冲')
                last=buf
            node=out if j+1==len(stage['edges']) else prefix+'L'+str(j)
            series=resistor(last,node,r,'输出隔离与带宽')
            ref=None
            if c:
                ref=circuit.capacitor(node,'GND',c)
                circuit.parts[ref]['section']=out
            current=channels[-1]
            if not current['ladder']:
                current.update(isolate=series,shunt=ref)
            current['ladder'].append({'series':series,'shunt':ref,'node':node})
            current['output']=node
            last=node
    bias=next((taps[k] for k,s in b['inputs'].items() if s.get('role')=='reference'),channels[0]['positive_net'])
    while len(channels)%len(ports):
        raw='HX_SPARE'+str(len(channels))
        op(bias,raw,raw,'闲置单元偏置')
    import coupled_identity
    if previous_graph is not None:
        plan['physical_assignment']=coupled_identity.derive(previous_graph,circuit.parts,channels)
    if 'physical_assignment' in plan:
        circuit.parts=coupled_identity.apply(circuit.parts,channels,plan['physical_assignment'])
    cases=tests(b,receivers,goals)
    handoff=deepcopy(brief)
    del handoff['behavior']
    handoff['parts']={k:v for k,v in circuit.parts.items() if k not in handoff['ports']}
    handoff['tests']=cases
    wire.validate_brief(handoff)
    graph=wire.make_graph(handoff,circuit.parts,cases,[{'function':'coupled','mapping':goals,'settings':plan}])
    graph['channels']=channels
    graph['firmware']=[{'signal':y,'terminals':[f'{ref}.{p}' for ref,p in graph['nets'][y]
                        if graph['parts'][ref]['kind']=='PORT'],'receiver':r,'mapping':goals[y],
                        'boundary':'被动 R/C 负载，不含真实 ADC 开关电容、保护钳位或固件校准。'}
                        for y,r in receivers.items()]
    return graph,handoff


def independent_dc(graph,brief,goals,receivers,assessment):
    """Recompute unit transfer from all physical resistor/pin connections, independent of the search."""
    import ac_crosscheck
    b=brief['behavior']
    result={}
    for x in b['inputs']:
        drive=fixture(b,receivers)
        for k,s in b['inputs'].items():
            drive.append(source('V',k,value=0.,series_ohm=s['source_ohm'],ac=float(k==x)))
        test={'sources':drive,'condition':{'independent':'conductance_network'}}
        solved=ac_crosscheck.solve(graph,test,0.)
        for y in goals:
            result.setdefault(y,{})[x]=solved[y].real
    mismatches=[]
    for y,actual in result.items():
        expected=assessment['receivers'][y]['dc_map']
        if any(not math.isclose(v,expected[k],abs_tol=1e-9,rel_tol=1e-8) for k,v in actual.items()):
            mismatches.append(y)
    return dict(status='mismatch' if mismatches else 'consistent',disagreement=mismatches,dc_map=result,
                scope='独立按实际针脚、反馈、源阻、互载与全部接收器列节点方程。理想闭环，不含宏模型非理想。')
