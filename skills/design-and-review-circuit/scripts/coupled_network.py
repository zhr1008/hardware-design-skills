"""Linear multiport design. Derive a loaded network, then screen interacting sources and loads.

SI throughout. This module has no vendor I/O, module selector, topology labels from
the request, optimizer dependency or predetermined number of analog channels.
"""
from __future__ import annotations

from itertools import product
from collections import Counter
from copy import deepcopy
import math

import design_graph as wire
import design_target
import port_synthesis as linear


def prepare(request):
    allowed={'id','revision','variant','intent','input_kind','schema','inputs','receivers','supply',
             'window_v','r_tol','c_tol','max_active_units','calibration','ports','bench_headers'}
    if not isinstance(request,dict) or request.get('schema')!='hardware-coupled-v1':
        raise ValueError('需要 hardware-coupled-v1 端口标定与独立负载目标')
    wire.check_fields(request,allowed,'耦合目标')
    if type(request['max_active_units']) is not int or not 1<=request['max_active_units']<=24:
        raise ValueError('活动运放预算必须为 1 至 24 个使用单元')
    receivers=request['receivers']
    if not isinstance(receivers,dict) or not 1<=len(receivers)<=3:
        raise ValueError('支持 1–3 个同时接入的接收器，更多接收器需分域建模')
    required={'resistance_ohm','capacitance_f','pass_hz','stop_hz','max_loss_db',
              'min_rejection_db','settling_s','max_residual_v','dc_error_v'}
    for key,r in receivers.items():
        optional={'resistance_tolerance','capacitance_tolerance','require_open_window'}
        if not isinstance(r,dict) or not required<=set(r)<=required|optional:
            raise ValueError('每个接收器须明确 R、C、通阻带、建立和直流误差 '+key)
        for field in ('resistance_tolerance','capacitance_tolerance'):
            if not 0<=wire.number(r.get(field,0),field)<1:
                raise ValueError('接收器误差按非负且小于 1 的比例给定')
        if type(r.get('require_open_window',False)) is not bool:
            raise ValueError('必须明确开路窗口布尔条件')
        for k in required:
            wire.number(r[k],key+'.'+k,positive=k!='capacitance_f',nonnegative=True)
        if r['stop_hz']<=r['pass_hz'] or max(r['min_rejection_db'],r['max_loss_db'])>200:
            raise ValueError('核查通阻带频率、正值衰减和单位')
    behavior={k:deepcopy(request[k]) for k in ('inputs','calibration','supply','window_v','r_tol','c_tol')}
    behavior.update(outputs=list(receivers),loads=[{'ohm':r['resistance_ohm'],'f':r['capacitance_f'],
                    'error_v':r['dc_error_v']} for r in receivers.values()],
                    worst_error_v=max(r['dc_error_v'] for r in receivers.values()),
                    resistors_ohm=list(IMPEDANCES),capacitors_f=[])
    goals=linear.matrix(behavior)
    if min(r['settling_s'] for r in receivers.values())<1e-8 or max(r['settling_s'] for r in receivers.values())>10:
        raise ValueError('本机宏模型试验只覆盖 10 ns 至 10 s 的建立窗口，须核时间尺度')
    if max(r['settling_s'] for r in receivers.values())>60*min(r['settling_s'] for r in receivers.values()):
        raise ValueError('接收端时间尺度比大于 60，须先拆分联合工况')
    if any(len(k)>28 for k in [*behavior['inputs'],*receivers]):
        raise ValueError('端口标识限 28 个字符，留出内部网络空间')
    if any(not any(k in row for row in goals.values()) for k in behavior['inputs']):
        raise ValueError('存在无使用方的输入，需明确监控点或剔除未用激励')
    src={k:request[k] for k in ('id','revision','variant','intent','input_kind','ports','bench_headers') if k in request}
    brief=design_target.expand(dict(src,schema='hardware-target-v1',behavior=behavior))
    brief['intent_mode']='coupled'
    drivers=list(linear.devices(brief))
    if len(drivers)!=1:
        raise ValueError('需要唯一已核实的线性单元和模型，当前不能确定')
    driver,profile=drivers[0]
    # An input terminal can reappear, but no new signal or supply may silently enter the network.
    present=set()
    for port in brief['ports'].values():
        present.update(wire.pin_map(port['pins'],'外部接口').values())
    if present!={*behavior['inputs'],*receivers,'GND',behavior['supply']['net']}:
        raise ValueError('外部端口必须与所有独立信号、电源和参考地一致')
    return brief,goals,driver,profile


# Deliberately bounded design space, not orderable component values.
IMPEDANCES=(100.,220.,470.,680.,1000.,1500.,2200.,3300.,4700.,6800.,10000.,15000.,22000.)
DECADE=(10,11,12,13,15,16,18,20,22,24,27,30,33,36,39,43,47,51,56,62,68,75,82,91)


# Rounded geometric progression, independently checked against Vishay Dale 31001 p.1.
# Its index 185 is 92.0 rather than the directly rounded 91.9.
E192=tuple(920 if i==185 else round(100*10**(i/192)) for i in range(192))


def preferred_resistance(x):
    if x<=0 or not math.isfinite(x):
        raise ValueError('无法将选择的阻值落到正数系列')
    power=10**(math.floor(math.log10(x))-2)
    i=round(math.log10(x/power/100)*192)
    candidates=[v*power for v in (*E192,1000)[max(0,i-1):i+2]]
    return float('%.9g'%min(candidates,key=lambda v:abs(v-x)))


def preferred(x):
    if not 1e-12<=x<=2.2e-5:
        return None
    base=10**(math.floor(math.log10(x))-1)
    return float('%.8g'%min((d*base for d in (*DECADE,100)),key=lambda v:abs(v-x)))


def response(stages,receiver,hz,signs=None,rt=0.,ct=0.):
    """Exact loaded complex divider seen right to left. A follower separates two admittances."""
    s=complex(0,math.tau*hz)
    y=1/receiver['resistance_ohm']+s*receiver['capacitance_f']
    gain=1+0j
    for i in reversed(range(len(stages))):
        r,c,isolated=stages[i]
        if signs:
            r*=1+rt*signs[2*i]
            c*=1+ct*signs[2*i+1]
        y+=s*c
        k=1/(1+r*y)
        gain*=k
        y=0j if isolated else y*k
    return gain


def dc_range(stages,rec,rt):
    series=0.
    for r,_,isolated in stages:
        series=r if isolated else series+r
    delta=rec.get('resistance_tolerance',0.)
    return tuple(1/(1+(1+s*rt)*series/(rec['resistance_ohm']*(1-s*delta))) for s in (1,0,-1))


def tail(stages,rec,rt,ct):
    # The ideal buffered RC subsections have interlacing real passive poles and no feed-forward zero.
    # The sum of open-circuit Elmore times upper bounds the time sum with a finite shunt load.
    delay=prior=0
    for i,(r,c,isolated) in enumerate(stages):
        prior=(0 if isolated else prior)+r*(1+rt)
        delay+=prior*(c*(1+ct)+(rec['capacitance_f']*(1+rec.get('capacitance_tolerance',0)) if i==len(stages)-1 else 0))
    # For t > T, Chernoff with a=1/T-1/t and product(1-a*tau_i)>=1-a*T.
    if not delay:
        return 0.
    ratio=rec['settling_s']/delay
    return 1. if ratio<=1 else ratio*math.exp(1-ratio)


def span_value(weights,b):
    a,z=linear.interval(weights,b)
    return z-a


def paths(rec):
    """Explore depth, impedance taper and inserted voltage followers. Never multiply unloaded pole estimates."""
    yield [(IMPEDANCES[0],0.,False)]
    for r in IMPEDANCES[1:]:
        yield [(preferred_resistance(r),0.,False)]
    seen=set()
    for order in range(1,4):
        for r in IMPEDANCES:
            for taper in ((1,) if order==1 else (1,2,4)):
                rs=[preferred_resistance(min(33000.,r*taper**i)) for i in range(order)]
                for mask in range(1<<(order-1)):
                    for factor in (1.9,2.25,2.55,2.9,3.25,3.65,4.1,4.7,5.4,6.4,8.,10.,13.,16.,22.,32.):
                        lag=1/(math.tau*rec['pass_hz']*factor)
                        edges=tuple((x,preferred(lag/x),bool(i and mask & (1<<(i-1)))) for i,x in enumerate(rs))
                        if edges not in seen and all(c is not None for _,c,_ in edges):
                            seen.add(edges)
                            yield list(edges)


def receiver_samples(rec):
    """Independent terminal tolerances; never silently invent a tolerance for the host."""
    for_r=rec.get('resistance_tolerance',0.)
    for_c=rec.get('capacitance_tolerance',0.)
    for delta,epsilon in product((-for_r,for_r) if for_r else (0,),(-for_c,for_c) if for_c else (0,)):
        yield dict(rec,resistance_ohm=rec['resistance_ohm']*(1+delta),capacitance_f=rec['capacitance_f']*(1+epsilon))


def path_stats(path,rec,rt,ct,*,corners=True):
    edges=path['edges']
    scale=path['scale']
    signs=product((-1,1),repeat=2*len(edges)) if corners else [None]
    best=0.
    reject=1e9
    visited=0
    loads=list(receiver_samples(rec)) if corners else [rec]
    for t in signs:
        for load in loads:
            def gain(f):
                return 20*math.log10(abs(response(edges,load,f,t,rt,ct))*scale)
            best=max(best,abs(gain(rec['pass_hz'])))
            reject=min(reject,-gain(rec['stop_hz']))
            visited+=1
    return {'pass_error_db':best,'rejection_db':reject,'sampled_corners':visited}


def filters(out,target,b,rec,limit=12):
    rt,ct=b['r_tol'],b['c_tol']
    span=span_value(target,b)
    peak=max(map(abs,linear.interval(target,b)))
    groups={}
    reject=Counter()
    for edges in paths(rec):
        lo,dc,hi=dc_range(edges,rec,rt)
        if dc<.52:
            reject['headroom_or_excess_loading']+=1
            continue
        loss=peak*(1-dc)
        # Keep the no-correction case as a real alternative. Recompute gain with the actual receiver if required.
        scales=(1.,1/dc) if loss<rec['dc_error_v']*.55 else (1/dc,)
        for factor in scales:
            if span*factor/((1-rt)*min(r for r,_,_ in edges))>b['supply']['max_drive_a']:
                reject['step_current']+=1
                continue
            if peak*factor>b['supply']['v']-b['supply']['headroom_v']:
                reject['swing']+=1
                continue
            path=dict(edges=edges,scale=factor)
            m=path_stats(path,rec,rt,ct,corners=False)
            residual=span*factor*tail(edges,rec,rt,ct)
            if residual>rec['max_residual_v']:
                reject['settling']+=1
                continue
            worst=max((m['pass_error_db']+.025)/rec['max_loss_db'],
                      (rec['min_rejection_db']+.25)/max(m['rejection_db'],1e-5))
            if worst>1:
                reject['band']+=1
                continue
            counters=sum(int(k) for _,_,k in edges)
            key=(len(edges),counters,factor!=1.)
            # Use the fewest poles and stages that carry real margin. Avoid hidden drive and DC costs.
            # A tiny nominal error can conceal an enormous dependency on the connector load.
            # d ln(V)/d ln(Rload) is exactly 1-Hdc at this output. Rank without assuming a tolerance.
            penalty=worst+1.65*(1-dc)+.22*max(abs(1-factor*lo),abs(1-factor*hi))*peak/rec['dc_error_v']
            groups.setdefault(key,[]).append((penalty,path))
    candidates=[]
    for k in sorted(groups):
        accepted=0
        for ranking,path in sorted(groups[k],key=lambda pair:pair[0])[:25]:
            m=path_stats(path,rec,rt,ct)
            if m['pass_error_db']>rec['max_loss_db'] or m['rejection_db']<rec['min_rejection_db']:
                reject['rc_endpoints']+=1
                continue
            path['rank']=ranking+.17*k[0]+.3*k[1]+.045*k[2]
            candidates.append(path)
            accepted+=1
            if accepted==2:
                break
    return sorted(candidates,key=lambda p:p['rank'])[:limit],dict(reject)


def weighted(target,scale,base):
    """R_f/R_i sets negative gain. Positive fractions sum to one, including any reference to ground."""
    weights={k:v*scale for k,v in target.items()}
    pos={k:v for k,v in weights.items() if v>0}
    neg={k:-v for k,v in weights.items() if v<0}
    gain=max(1+sum(neg.values()),sum(pos.values()))
    if not pos:
        raise ValueError('目前只处理在单电源内具有正权重或独立偏置输入的线性组合')
    if gain-sum(pos.values())>1e-10:
        pos['GND']=gain-sum(pos.values())
    if gain-1-sum(neg.values())>1e-10:
        neg['GND']=gain-1-sum(neg.values())
    base=preferred_resistance(base)
    def bank(table):
        return {k:preferred_resistance(base/v) for k,v in table.items()}
    return dict(plus=bank(pos) if len(pos)>1 else {},direct=next(iter(pos)) if len(pos)==1 else None,
                minus=bank(neg),rf=base if neg else None)


def nominal(nodes,plan):
    """Return input currents, ideal virtual nodes and raw outputs at simultaneous voltages."""
    currents={k:0. for k in nodes}
    row={}
    for out,branch in plan['mix'].items():
        ip=branch['plus']
        im=branch['minus']
        v=nodes[branch['direct']] if not ip else sum(nodes.get(k,0)/r for k,r in ip.items())/sum(1/r for r in ip.values())
        value=v
        for bank in (ip,im):
            for key,r in bank.items():
                load=(nodes.get(key,0)-v)/r
                if key!='GND':
                    currents[key]+=load
                if bank is im:
                    value-=load*branch['rf']
        row[out]=(v,value)
    return currents,row


def solve(a):
    """Small dense real systems only, with all right-hand sides retained."""
    n=len(a)
    for i in range(n):
        p=max(range(i,n),key=lambda k:abs(a[k][i]))
        if abs(a[p][i])<1e-13:
            raise ValueError('共享输入矩阵病态，需重分配源阻和参考')
        a[i],a[p]=a[p],a[i]
        d=a[i][i]
        a[i]=[v/d for v in a[i]]
        for j in range(n):
            if j!=i:
                z=a[j][i]
                a[j]=[v-z*w for v,w in zip(a[j],a[i])]
    return [row[n:] for row in a]


def eliminate(b,plan):
    """KCL for all shared, finite Thevenin sources. An inserted buffer breaks the external burden only."""
    keys=list(b['inputs'])
    unit=[{k:float(k==p) for k in keys} for p in keys]
    grads=[nominal(row,plan)[0] for row in unit]
    residual=[]
    for i,k in enumerate(keys):
        r=0. if k in plan['buffers'] else b['inputs'][k]['source_ohm']
        residual.append([r*g[k]+float(i==j) for j,g in enumerate(grads)]+list(unit[i].values()))
    inverse=solve(residual)
    return {name:dict(zip(keys,row)) for name,row in zip(keys,inverse)}


def envelope(ports,errors,voltages,plan,rt,vos):
    """Absolute perturbation bounds with independent resistor tolerances and each amplifier's offset."""
    amp={}
    current={k:0. for k in ports}
    for y,row in plan['mix'].items():
        plus,minus=row['plus'],row['minus']
        vp,vo=voltages[y]
        if row['direct']:
            dv=errors[row['direct']]
        else:
            # Perturb the numerator relative to the NOMINAL weighted mean, retaining denominator motion.
            dv=sum((errors.get(k,0)+rt*abs(ports.get(k,0)-vp))/r for k,r in plus.items())
            dv*= (1+rt)/(1-rt)/sum(1/r for r in plus.values())
        dn=dv+vos
        do=dn
        for bank,d in ((plus,dv),(minus,dn)):
            for k,r in bank.items():
                delta=abs(ports.get(k,0)-vp)
                err=(errors.get(k,0)+d+rt*delta)/(r*(1-rt))
                if k!='GND':
                    current[k]+=err
                if bank is minus:
                    do+=row['rf']*(err*(1+rt)+delta*rt/r)
        amp[y]=(dn,do)
    return current,amp


def corner(b,plan,inverse,point,vos):
    nodes={k:linear.evaluate(v,point) for k,v in inverse.items()}
    currents,values=nominal(nodes,plan)
    errors={k:vos if k in plan['buffers'] else 0. for k in nodes}
    for _ in range(30):
        di,amps=envelope(nodes,errors,values,plan,b['r_tol'],vos)
        required={k:(vos if k in plan['buffers'] else di[k]*b['inputs'][k]['source_ohm']) for k in nodes}
        if all(required[k]<=errors[k] for k in nodes):
            return nodes,values,amps,{k:abs(currents[k])+di[k] for k in currents}
        errors={k:max(errors[k],v*1.002+1e-14) for k,v in required.items()}
    raise ValueError('无法证明共享输入误差收敛，需提高输入阻抗或插入缓冲')


def extra_offsets(stages,vos):
    return sum(bool(k) for _,_,k in stages)*vos


def assess(b,goals,profile,receivers,plan,*,check_frequency=True,stop_early=False):
    """Bound DC error at every vertex; screen frequency at RC endpoints, never claim full PVT."""
    rt,ct=b['r_tol'],b['c_tol']
    vos=profile['offset_v_25c']
    rail=b['supply']
    drive=rail['max_drive_a']
    cut=rail['headroom_v']
    failures=[]
    witnesses={}
    results={y:dict(dc_error_v=0,nominal_error_v=0,drive_a=0,load_factor=dc_range(p['edges'],receivers[y],rt)[1],
                    receiver_gain_setting=p['scale']) for y,p in plan['filters'].items()}
    for y,record in results.items():
        record.update(open_range_v=[None,None],dc_load_window_ohm=[0.,None],
                      load_sensitivity=1-record['load_factor'],tolerance_declared='resistance_tolerance' in receivers[y])
    sources={k:0. for k in b['inputs']}
    try:
        inverse=eliminate(b,plan)
    except ValueError as e:
        return {'inside':False,'conflicts':[str(e)]}
    # Independent DC transfer of each input into each receiver, with ALL other sources still terminated.
    transfer={y:{} for y in goals}
    for x in b['inputs']:
        _,baseline=nominal({k:v[x] for k,v in inverse.items()},plan)
        for y,(_,signal) in baseline.items():
            transfer[y][x]=signal
    def fail(key,**criterion):
        if key not in failures:
            failures.append(key)
            if criterion:
                witnesses[key]=criterion
    vertices=product(*(d['range_v'] for d in b['inputs'].values()))
    for point in vertices:
        raw=dict(zip(b['inputs'],point))
        try:
            ports,values,amps,currents=corner(b,plan,inverse,raw,vos)
        except ValueError as e:
            fail(str(e))
            break
        for k,amp in currents.items():
            sources[k]=max(sources[k],amp)
            if k in plan['buffers']:
                if amp>drive or not cut+vos<=ports[k]<=rail['v']-cut-vos:
                    fail(k+':buffer_limit',inputs_v=raw,voltage_v=ports[k],current_upper_a=amp,drive_limit_a=drive,permitted_v=[cut+vos,rail['v']-cut-vos])
            elif amp>b['inputs'][k]['budget_a']:
                fail(k+':shared_source_current',inputs_v=raw,upper_a=amp,limit_a=b['inputs'][k]['budget_a'])
        for y,cell in results.items():
            rec=receivers[y]
            row=plan['mix'][y]
            stages=plan['filters'][y]['edges']
            vp,vo=values[y]
            dp,do=amps[y]
            lo,dc,hi=dc_range(stages,rec,rt)
            target=linear.evaluate(goals[y],raw)
            expected=vo*dc
            delta=do*hi+abs(vo)*max(dc-lo,hi-dc)+extra_offsets(stages,vos)
            total=abs(expected-target)+delta
            if total>cell['dc_error_v']:
                cell.update(dc_error_v=total,witness_v=raw)
            cell['nominal_error_v']=max(cell['nominal_error_v'],abs(expected-target))
            if total>rec['dc_error_v']:
                fail(y+':dc_envelope',inputs_v=raw,nominal_v=expected,requested_v=target,upper_error_v=total,limit_v=rec['dc_error_v'])
            if not b['window_v'][0]+delta<=expected<=b['window_v'][1]-delta:
                fail(y+':receiver',inputs_v=raw,bounds_v=[expected-delta,expected+delta],window_v=b['window_v'])
            park=extra_offsets(stages,vos)
            # Last follower, if any, breaks the DC load path. Invert the final divider
            # at each vertex to expose the permitted load instead of guessing its tolerance.
            worst_low,worst_high=vo-do-park,vo+do+park
            extents=cell['open_range_v']
            extents[0]=min(worst_low,extents[0]) if extents[0] is not None else worst_low
            extents[1]=max(worst_high,extents[1]) if extents[1] is not None else worst_high
            if rec.get('require_open_window') and (worst_low<b['window_v'][0] or worst_high>b['window_v'][1]):
                fail(y+':open_terminal',inputs_v=raw,open_v=[worst_low,worst_high],window_v=b['window_v'])
            total_r=0.
            for ohm,_,split in stages:
                total_r=ohm if split else total_r+ohm
            lower=max(b['window_v'][0],target-rec['dc_error_v'])
            upper=min(b['window_v'][1],target+rec['dc_error_v'])
            span_ohm=cell['dc_load_window_ohm']
            if 0<lower<worst_low:
                span_ohm[0]=max(span_ohm[0],lower*total_r*(1+rt)/(worst_low-lower))
            elif lower>0:
                cell['empty_load_window']=True
            if worst_high>upper:
                cap=upper*total_r*(1-rt)/(worst_high-upper)
                span_ohm[1]=min(cap,span_ohm[1]) if span_ohm[1] is not None else cap
            if not (cut+do+park<=vo<=rail['v']-cut-do-park and dp<=vp<=rail['v']-dp):
                fail(y+':swing',inputs_v=raw,virtual_input_v=[vp-dp,vp+dp],drive_v=[vo-do-park,vo+do+park],
                     permitted_v=[cut,rail['v']-cut],target_v=target)
            # Terminal step at the first series resistor; include feedback burden conservatively.
            i_feed=(abs(vo-vp)+dp+do)/(row['rf']*(1-rt)) if row['rf'] else 0.
            span=span_value(transfer[y],b)
            demanded=((span+2*(do+park))/(min(r for r,c,k in stages)*(1-rt))+
                      (abs(vo)+do+park)/(rec['resistance_ohm']*(1-rec.get('resistance_tolerance',0.)))+i_feed)
            cell['drive_a']=max(cell['drive_a'],demanded)
            if demanded>drive:
                fail(y+':drive',inputs_v=raw,upper_a=demanded,limit_a=drive)
        if failures and stop_early:
            return {'inside':False,'conflicts':failures,'witnesses':witnesses}
    for y,rec in receivers.items():
        stage=plan['filters'][y]
        report=results[y]
        if report['open_range_v'][0] is not None:
            lo,hi=report['open_range_v']
            report['open_within_window']=b['window_v'][0]<=lo and hi<=b['window_v'][1]
            rmin,rmax=report['dc_load_window_ohm']
            if report.get('empty_load_window') or (rmax is not None and rmax<rmin):
                report['dc_load_window_ohm']=None
                fail(y+':dc_window_empty')
        report['settling_tail_v']=(span_value(transfer[y],b)+2*report['dc_error_v'])*tail(stage['edges'],rec,rt,ct)
        if report['settling_tail_v']>rec['max_residual_v']:
            fail(y+':settling',predicted_tail_v=report['settling_tail_v'],limit_v=rec['max_residual_v'])
        if check_frequency:
            m=path_stats(stage,rec,rt,ct)
            db=[20*math.log10(max(1e-30,abs(transfer[y][x]/(v*stage['scale'])))) for x,v in goals[y].items()]
            m['pass_error_db']+=max(map(abs,db))
            m['rejection_db']-=max(db)
            report.update(m)
            if m['pass_error_db']>rec['max_loss_db'] or m['rejection_db']<rec['min_rejection_db']:
                fail(y+':loaded_band',predicted=m,pass_loss_limit_db=rec['max_loss_db'],stop_min_db=rec['min_rejection_db'])
        report['dc_map']={k:v*report['load_factor'] for k,v in transfer[y].items()}
        report['unwanted_coupling']={k:v for k,v in report['dc_map'].items() if k not in goals[y]}
    return {'inside':not failures,'conflicts':failures,'witnesses':witnesses,'receivers':results,'input_or_buffer_peak_a':sources,
            'scope':'源端与共用负载联立。直流输入顶点、独立电阻容差、25 °C 失调和理想反馈。频率只扫 RC 端点。'
                    '源缓冲的输入偏流与输入电容、真实负载变化、环路稳定性、温漂、器件噪声和动态限流仍需核验。'}
