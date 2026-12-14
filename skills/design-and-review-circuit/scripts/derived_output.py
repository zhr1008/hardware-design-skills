"""Verify scalar and ratiometric firmware outputs over the actual independent analog input domain.

All limits are conditional on the declared total DC error of each mapped receiver.
No ADC quantization, firmware arithmetic or sensor calibration error is inferred.
"""
from itertools import product
import math
import design_graph as graph
from port_synthesis import evaluate,interval


def evaluate_spec(request,goals,spec):
    if not isinstance(spec,dict) or spec.get('schema')!='hardware-derived-v1':
        raise ValueError('需要 hardware-derived-v1')
    graph.check_fields(spec,{'schema','outputs','euclidean','bound','denominator_floor_v'},'映射')
    outputs=spec['outputs']
    if not isinstance(outputs,dict) or not 1<=len(outputs)<=12:
        raise ValueError('需要 1–12 个独立输出')
    floor=graph.number(spec.get('denominator_floor_v',0.),'最小允许除数',nonnegative=True)
    eps={k:r['dc_error_v'] for k,r in request['receivers'].items()}
    valid={}
    for k,op in outputs.items():
        graph.name(k)
        graph.check_fields(op,{'input','scale','unit','limit','divide_by'},k)
        graph.number(op['limit'],k,positive=True)
        graph.clean(op['unit'],'单位',24)
        if not graph.number(op['scale'],'换算因子') or op['input'] not in goals:
            raise ValueError('无效换算或不在物理图内的信号')
        denom=op.get('divide_by')
        if denom is not None:
            if denom not in goals or denom==op['input']:
                raise ValueError('需使用独立且已映射的信号作分母')
            a,b=interval(goals[denom],request)
            valid[denom]=[a-eps[denom],b+eps[denom]]
            if a-eps[denom]<=floor:
                return {'status':'division_unsafe','signal':denom,'range_v':valid[denom],
                        'floor_v':floor,'next':'分母可能接近零。禁算并输出无效状态，补充有效工作域或改用另一量程。'}
    together=spec.get('euclidean',[])
    if (not isinstance(together,list) or any(k not in outputs for k in together)
            or len(set(together))!=len(together) or len({outputs[k]['unit']for k in together})>1):
        raise ValueError('合成误差必须来自不同的同单位输出')
    if bool(together)!=('bound' in spec):
        raise ValueError('合成指标需要同时声明输出与限值')
    group=graph.number(spec['bound'],'合成误差',positive=True) if together else None
    starting={k:list(v['range_v']) for k,v in request['inputs'].items()}
    queue=[(starting,0)]
    observed={k:0. for k in outputs}
    max_combo=0.
    limited=False
    checked=0
    while queue:
        box,depth=queue.pop()
        checked+=1
        # For a sign-definite denominator, linear fractional extrema on the box occur at vertices.
        maxima={key:0. for key in outputs}
        for v in product(*box.values()):
            entry=dict(zip(box,v))
            for key,op in outputs.items():
                n,d=op['input'],op.get('divide_by')
                if d is None:
                    continue
                ratio=abs(evaluate(goals[n],entry)/evaluate(goals[d],entry))
                maxima[key]=max(maxima[key],ratio)
        errors={}
        for key,op in outputs.items():
            n,d=op['input'],op.get('divide_by')
            mag=abs(op['scale'])
            if d is None:
                errors[key]=mag*eps[n]
                continue
            low=sum(min(coef*z for z in box[k]) for k,coef in goals[d].items())
            errors[key]=mag*(eps[n]+maxima[key]*eps[d])/(low-eps[d])
        combo=math.hypot(*(errors[k] for k in together)) if together else 0.
        outside=(any(errors[k]>outputs[k]['limit'] for k in outputs)
                 or bool(together and combo>group))
        if outside and depth<7 and any(o.get('divide_by') for o in outputs.values()):
            axis=max(box,key=lambda k:box[k][1]-box[k][0])
            a,b=box[axis]
            mid=(a+b)/2
            queue.extend([({**box,axis:[a,mid]},depth+1),({**box,axis:[mid,b]},depth+1)])
            continue
        limited|=outside
        for k,value in errors.items():
            observed[k]=max(observed[k],value)
        max_combo=max(max_combo,combo)
    return {'status':'inconclusive_bound' if limited else 'conditional_bound','checked_boxes':checked,
            'absolute_error_bounds':observed,'euclidean_error_bound':max_combo if together else None,
            'valid_measured_denominators_v':valid,'division_guard':'超出已验证负载域、样本不同步、无效或分母过低时禁止输出坐标或比值。',
            'scope':'只按声明的输入包络和接收端总误差传播，不能据此证明实际 ADC、探头标定、空载、动态、整机或固件已验。保守上界跨界时先做独立反证。'}


def decode_frames(request,goals,spec,frames,manifest):
    """Compute only for complete, time-aligned samples from the referenced transfer.

    A validity flag cannot qualify a board. It only makes a frame eligible for arithmetic.
    """
    if (not isinstance(frames,dict) or frames.get('schema')!='hardware-port-samples-v1'
            or frames.get('manifest_sha256')!=manifest or frames.get('input_kind') not in ('example','simulation','provided')):
        raise ValueError('采样表须标明来源类别并绑定当前设计的外部摘要')
    graph.check_fields(frames,{'schema','manifest_sha256','input_kind','frames'},'采样表')
    rows=frames.get('frames')
    if not isinstance(rows,list) or not 1<=len(rows)<=2048:
        raise ValueError('只接受 1 到 2048 行独立工况记录')
    allowed={}
    for sig,coef in goals.items():
        a,b=interval(coef,request)
        err=request['receivers'][sig]['dc_error_v']
        allowed[sig]=[max(a-err,request['window_v'][0]),min(b+err,request['window_v'][1])]
    seen=set()
    answer=[]
    for frame in rows:
        graph.check_fields(frame,{'id','valid','coherent','values_v'},'采样行')
        tag=graph.clean(frame.get('id'),'记录编号',80)
        if tag in seen:
            raise ValueError('采样记录编号重复')
        seen.add(tag)
        row=frame.get('values_v')
        why=[]
        if frame.get('valid') is not True:
            why.append('invalid_or_unknown')
        if frame.get('coherent') is not True:
            why.append('asynchronous_or_unknown')
        if not isinstance(row,dict) or set(row)!=set(goals):
            why.append('missing_or_unknown_port')
        else:
            for k,v in row.items():
                lo,hi=allowed[k]
                if not lo-1e-12<=graph.number(v,k)<=hi+1e-12:
                    why.append(k+':outside_transfer')
            for op in spec['outputs'].values():
                den=op.get('divide_by')
                if den and row[den]<=spec.get('denominator_floor_v',0):
                    why.append(den+':division_guard')
        if why:
            answer.append({'id':tag,'status':'withheld','reasons':sorted(set(why))})
            continue
        result={}
        for k,op in spec['outputs'].items():
            denom=row[op['divide_by']] if op.get('divide_by') else 1.
            value=op['scale']*row[op['input']]/denom
            result[k]={'value':graph.number(value,k),'unit':op['unit']}
        answer.append({'id':tag,'status':'calculated','outputs':result})
    return {'input_kind':frames['input_kind'],'samples_sha256':graph.fingerprint(frames),
            'withheld':sum(r['status']=='withheld' for r in answer),'rows':answer,
            'scope':'标志由上游提供。逐端口包络为必要条件，不能独立证明同步、联合可达性、ADC 校准及传感器完好。'}


def dispatch(args,flow):
    import coupled_work, coupled_network
    raw,_,physical=coupled_work.replay(args)
    _,goals,_,_=coupled_network.prepare(raw)
    spec=flow.read(flow.file(args.spec))
    result=evaluate_spec(raw,goals,spec)
    result['spec_sha256']=graph.fingerprint(spec)
    if args.samples and result['status']=='conditional_bound':
        result['decoded']=decode_frames(raw,goals,spec,flow.read(flow.file(args.samples)),args.expect)
    result.update(physical_snapshot=physical['snapshot'],source_manifest=args.expect,release=False)
    # A denominator crossing the guard is a hard conflict for division over the requested domain.
    return result,{'division_unsafe':1,'inconclusive_bound':2}.get(result['status'],0)
