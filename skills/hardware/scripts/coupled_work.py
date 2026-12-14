"""Working-state handoff between independent evidence, synthesis, SPICE, and saved design checks."""
from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path

import design_realization as flow
import evidence_intake as intake

import coupled_network as net
import coupled_synthesis as synthesis
import design_graph as wire
import port_synthesis as linear
import knowledge_use


def replay(args):
    if not args.previous:
        if args.expect:
            raise ValueError('只有重放旧设计时才指定外部回执摘要')
        return None
    base=flow.checked_dir(args.previous)
    receipt=flow.file(base/'manifest.json')
    if not args.expect or wire.digest(receipt)!=args.expect:
        raise flow.decision.system_contract.ContractConflict('前版清单与外部保存的 SHA-256 不符')
    data=flow.read(receipt)
    if data['schema']!='hardware-coupled-receipt-v1' or flow.file_list(base)!=data['files']:
        raise flow.decision.system_contract.ContractConflict('前版工件已改变，不允许继续沿用')
    request=flow.read(base/'request.json')
    graph=wire.verify_graph(flow.read(base/'graph.json'))
    network=flow.read(base/'selected.json')['network']
    if graph['choices'][0]['settings']!=network or data['request_sha256']!=wire.fingerprint(request):
        raise flow.decision.system_contract.ContractConflict('旧版需求网络未与物理连接绑定')
    brief,goals,driver,profile=net.prepare(request)
    rebuilt,_=synthesis.realize(brief,goals,driver,profile,request['receivers'],{'network':network})
    if any(rebuilt[k]!=graph[k] for k in ('parts','nets','tests','channels')):
        raise flow.decision.system_contract.ContractConflict('旧版针脚、模型、负载或激励不再能从网络重现')
    return request,network,graph


def ledger(root,profile,models):
    evidence={}
    checks={'lec03':'所有源保留源阻，全部负载接入，缓冲前后比较。见 independent_start 和 input_or_buffer_peak_a。',
            'lec06':'先核每个输入顶点的静态工作区和接收器，再比较小信号端点。非线性接收器不能套用。',
            'sbaa531':'在接收点按指定时间看整段残差。真实 ADC 采样开关不在静态 RC 负载内。',
            'williams':'记录独立测量手段，额外探头负载需要作为新版本重算。'}
    for k,reason in checks.items():
        evidence[k]={**intake.reopen(root,k),'intended_use':reason,
                     'role':'method' if k in ('lec03','lec06') else 'scope_warning'}
    # A verified table is executable evidence. An index or an approximate geometric
    # progression must not silently overrule a published exception.
    series=intake.reopen(root,'dale31001')
    if series['status']=='page_read':
        row=intake.catalogue()['dale31001']
        path=intake.knowledge.library_path(root,intake.FOLDER/row['sha256']/'pages.json')
        body=intake.checked_file(path,24*1024**2)
        if intake.fingerprint(body)!=row['text_sha256']:
            series['status']='index_changed'
        else:
            page=json.loads(body)[row['page']-1]
            table=[re.findall(r'\d{2}\.\d',line) for line in page.splitlines()]
            table=[line for line in table if len(line)>=6]
            if len(table)==32 and all(len(line)==(6 if i%2 else 12) for i,line in enumerate(table)):
                numbers=tuple(round(float(line[(1 if i%2 else 2)*col])*10)
                              for col in range(6) for i,line in enumerate(table))
                if numbers!=net.E192:
                    series['status']='standard_mismatch'
                else:
                    series['verified_resistance_values']=len(numbers)
            else:
                series['status']='unreadable_table'
    evidence['dale31001']={**series,'role':'numerical_table'}
    base=root/'assets/engineering-library/reference-projects/design-evidence'
    for key,path,doc in (('device',base,profile),('model',models,profile['primitive'])):
        source=path/doc['file']
        status='unavailable'
        if source.exists():
            if source.is_symlink() or not source.is_file() or source.resolve().parent!=path.resolve():
                status='unsafe_path'
            elif source.stat().st_size>intake.MAX_ORIGINAL or wire.digest(source)!=doc['sha256']:
                status='original_changed'
            else:
                status='identity_checked'
        evidence[key]={'file':doc['file'],'status':status,'expected_sha256':doc['sha256'],
                       'source':doc.get('origin',doc.get('evidence'))}
    return evidence


def evidence_plan(brief,root):
    """Load only applicable books at the engineering boundary. User-supplied pass flags are never read."""
    import engineering_work as work
    import design_flow
    stage=design_flow.start(root,'design',['analog','filtering'],[],intent=brief['intent'],compact=True)
    schedule={'rules':[r['id'] for r in stage['candidate_rules']],'route':[]}
    material=work.Library(root)
    return knowledge_use.receipt(brief,schedule,material,work.playbook())


def challenge(basis,graph,brief,candidate,trial):
    events=knowledge_use.evaluate(graph,brief,basis,[])
    enforce=knowledge_use.protection
    for y,row in candidate['envelope']['receivers'].items():
        events.extend([
            enforce('filter-source-loading',y,'calculated','全部源阻、负载和缓冲后的静态传递 '+str(row['dc_map'])),
            enforce('opamp-output-drive',y,'screened',f'采用给定的电流预算，保守需求 {row["drive_a"]:.6g} A。限流与温区待验证。'),
            enforce('opamp-offset-error',y,'screened',f'25 °C 失调和独立电阻端点包络 {row["dc_error_v"]:.6g} V。'),
            enforce('filter-high-frequency-stopband',y,'screened',f'逐路径核 {row["sampled_corners"]} 个阻容端点，最差筛查衰减 {row["rejection_db"]:.4g} dB。须另核寄生直通。'),
            enforce('analog-capacitive-load',y,'needs_evidence','实测容性负载、环路裕量和探头扰动。通过离散频点不能关闭。')])
    return {'trial':trial,'rules_sha256':basis['rules_sha256'],'events':events,
            'check_scope':{'lec03':'共用源与负载联立，另见 readback.json 的针脚复算。','lec06':'仅检查线性工作边界，没有求任意非线性工作点。',
                           'sbaa531':'未实测接收 ADC，静态电容不包含开关采样。','williams':'未连接探头，无台架结论。'},
            'scope':'通过、需要改版和需要补证分别记录。任何未证实物项不得转为产品签核。'}


def save(out,data,request):
    flow.write(out/'decision.json',data)
    record={'schema':'hardware-coupled-receipt-v1','files':flow.file_list(out),
            'request_sha256':wire.fingerprint(request)}
    flow.write(out/'manifest.json',record)
    return dict(data,directory=str(out),manifest_sha256=wire.digest(out/'manifest.json'))


def compose(args):
    original=flow.read(flow.file(args.target))
    origin=replay(args)
    previous=origin[:2] if origin else None
    previous_graph=origin[2] if origin else None
    base={'hardware_tested':False,'production_release':False,'native_ad':'not_run','operating_authority':False}
    if not 1<=args.max_trials<=4:
        raise ValueError('仿真预算为 1 到 4 个不同候选')
    try:
        brief,goals,driver,profile=net.prepare(original)
    except linear.Infeasible as exc:
        # An inconsistent row rejects the linear assumption, not the requested product.
        hard=exc.witness.get('reason')=='target_outside_receiver'
        verdict={**base,'status':'rejected' if hard else 'needs_evidence','message':str(exc),
                 'witness':exc.witness,'scope':'仅限标定所声明的独立输入域和线性模型，不推断全部电路无解。'}
        out=flow.new_folder(args.output_dir)
        flow.write(out/'request.json',original)
        return save(out,verdict,original),1 if hard else 2
    except ValueError as exc:
        if '技术库缺' not in str(exc) and '唯一已核实' not in str(exc):
            raise
        out=flow.new_folder(args.output_dir)
        flow.write(out/'request.json',original)
        return save(out,{**base,'status':'needs_evidence','missing':'device_operating_point',
                    'message':str(exc),'requested_v':original['supply']['v'],
                    'next':'查正式订购号、供电工况、失调/摆幅、实脚与原厂模型。不要把其他电源点的数据挪用过来。'},original),2
    exe=flow.engine(args.kicad_cli,'eda')
    ng=flow.engine(args.ngspice_cli,'spice')
    root=(flow.checked_dir(args.library) if args.library else Path(__file__).resolve().parents[1])
    if root.name=='engineering-library' and root.parent.name=='assets':
        root=root.parents[1]
    models=flow.checked_dir(args.models) or root/'assets/engineering-library/reference-projects/design-evidence'
    catalog=flow.read(flow.file(args.catalog)) if args.catalog else []
    evidence=ledger(root,profile,models)
    conflicts=[key for key,value in evidence.items() if value['status'] not in ('page_read','identity_checked','unavailable')]
    missing=[key for key,value in evidence.items() if value['status']=='unavailable' and value.get('role')!='scope_warning']
    base['advisory_missing']=[key for key,value in evidence.items() if value['status']=='unavailable' and value.get('role')=='scope_warning']
    out=flow.new_folder(args.output_dir)
    flow.write(out/'request.json',original)
    flow.write(out/'knowledge.json',evidence)
    if conflicts:
        return save(out,{**base,'status':'rejected','conflicts':conflicts,
                    'message':'原件、页文本或模型发生变化，已拦截实际仿真及旧回执复用。'},original),1
    basis=evidence_plan(brief,root)
    flow.write(out/'basis.json',basis)
    used={k:r['evidence'] for k,r in basis['applicable'].items()}
    changed=[k for k,refs in used.items() if any(e['status'] in ('edition_mismatch','source_changed_or_missing',
             'index_page_mismatch') for e in refs)]
    if basis['source_warnings'] or changed:
        return save(out,{**base,'status':'rejected','conflicts':[*changed,*basis['source_warnings']],
                    'message':'本次设计实际使用的原页无法与现有版本对应。'},original),1
    required={'filter-source-loading','opamp-offset-error','opamp-output-drive','filter-high-frequency-stopband'}
    missing.extend(sorted(k for k in required if not any(e['status']=='page_read' for e in used.get(k,[]))))
    base.update(rules_screened=basis['screened'],applicable_rules=basis['eligible'],
                verified_pages=sum(r['status']=='page_read' for r in basis['page_checks']))
    if previous:
        base['previous_sha256']=args.expect
    candidates,search=synthesis.explore(original,brief,goals,profile,previous)
    flow.write(out/'search.json',search)
    if not candidates:
        return save(out,{**base,'status':'needs_evidence','examined':search['examined'],'frequent_causes':sorted(search['excluded'],key=search['excluded'].get,reverse=True)[:5],
                         'next':'按 search.json 中的 first_violations 先找充分反例。保守上界越限只排除本候选，缩小不确定度或更换架构后复核。',
                         'message':'当前原语、参数和资源上限内没有已核候选。查被排除项，不能据此判全局无解。'},original),2
    trials=[]
    best=None
    for index,candidate in enumerate(candidates[:args.max_trials],1):
        folder=out/f'trial-{index:02d}'
        folder.mkdir()
        graph,doc=synthesis.realize(brief,goals,driver,profile,original['receivers'],candidate,previous_graph=previous_graph)
        graph['land_patterns']=flow.land_patterns.resolve(graph,None)
        graph['snapshot']=wire.freeze(graph)
        flow.write(folder/'graph.json',graph)
        flow.write(folder/'candidate.json',candidate)
        check=synthesis.independent_dc(graph,brief,goals,original['receivers'],candidate['envelope'])
        flow.write(folder/'readback.json',check)
        step={'trial':index,'graph_sha256':graph['snapshot'],'used':candidate['used'],'physical_dc':check['status']}
        trials.append(step)
        trace=challenge(basis,graph,brief,candidate,index)
        flow.write(folder/'rule-actions.json',trace)
        disallowed=[r['rule'] for r in trace['events'] if r['action']=='revise']
        if check['status']!='consistent' or disallowed:
            step.update(status='conflict',failed=check['disagreement']+disallowed)
            continue
        reports=flow.graph_spice.experiments(graph,folder,ng,models) if 'model' not in missing else []
        flow.write(folder/'measurements.json',reports)
        ok=bool(ng and reports and len(reports)==len(graph['tests']) and all(r['status']=='pass' for r in reports))
        failed=[r['id'] for r in reports if r['status']=='fail']
        step.update(status='simulated' if ok else 'conflict' if failed else 'needs_evidence',
                    experiments=len(reports),failed=failed,passed=sum(r['status']=='pass' for r in reports))
        if failed:
            continue
        best=graph,doc,candidate,step,check
        if ok or not ng or not reports or any(r.get('error') for r in reports):
            break
    flow.write(out/'trials.json',trials)
    if best is None:
        return save(out,{**base,'status':'rejected','failed_trials':trials,
                    'message':'本次候选出现反例。未输出可继续使用的工程，不能推广为全部架构无解。'},original),1
    graph,doc,candidate,step,check=best
    if previous_graph is not None:
        import coupled_identity
        base['physical_changes']=coupled_identity.diff(previous_graph,graph)
        flow.write(out/'physical-changes.json',base['physical_changes'])
    flow.write(out/'graph.json',graph)
    flow.write(out/'brief.json',doc)
    flow.write(out/'selected.json',candidate)
    flow.write(out/'knowledge-ledger.json',flow.read(out/f"trial-{step['trial']:02d}"/'rule-actions.json'))
    flow.write(out/'firmware-interface.json',graph['firmware'])
    selection=flow.fit_parts.fit(deepcopy(graph),catalog,{})
    selection['graph_sha256']=graph['snapshot']
    selection['scope']='物理件分组与同一库存池初筛，不改设计身份。按实物容差、有效容值、额定值、封装和准确商品重新验证。'
    selection['catalog_sha256']=wire.fingerprint(catalog) if args.catalog else None
    for group in selection['groups']:
        part=graph['parts'][group['refs'][0]]
        group['required']={k:part[k] for k in ('kind','value','package','mpn','tolerance','purpose','min_rating') if k in part}
    flow.write(out/'sourcing.json',selection)
    base['live_stock_checked']=False
    base['sourcing_groups']=len(selection['groups'])
    base['unqualified_refs']=sum(len(g['refs']) for g in selection['groups'] if g['state']!='observed')
    flow.save_bom(out/'engineering-bom.csv',graph)
    project=out/'project'
    project.mkdir()
    meta=flow.graph_kicad.generate(project,graph)
    flow.write(out/'library.json',meta)
    review=flow.ecad.evidence(project,graph,meta,out/'ecad',exe,False)
    flow.write(out/'ecad.json',review)
    passed=bool(exe and review['status']=='graph_checked' and step['status']=='simulated' and not missing)
    status='rejected' if review['status']=='fail' else 'bounded_candidate' if passed else 'needs_evidence'
    pending=['信号源与运放偏流、噪声、输入共模、全温和最坏带宽','真实负载、保护钳位、采样切换和容性稳定性',
             '阻容实际标称值、容差、偏压、品牌、资格和当下供应。等技术条件优先国产，按实料反算后重验。',
             '引脚与样板的端接、公差、回流及独立台架对照。试验接头不替代正式线束。']
    sensitivities={name:{k:row.get(k) for k in ('open_range_v','open_within_window','dc_load_window_ohm',
                    'load_sensitivity','tolerance_declared')} for name,row in candidate['envelope']['receivers'].items()}
    for name,values in sensitivities.items():
        if not values['open_within_window']:
            pending.append(name+' 断开负载时端口可能超窗。先核能否断开，要求开路限幅时用 require_open_window 重算。')
        if not values['tolerance_declared']:
            pending.append(name+' 未给接收端电阻容差，按直流允许区间核对，不能将标称通过延伸到整批。')
    if review.get('native') not in ('no_reported_findings', 'pass'):
        pending.append('原生 ERC 的检查覆盖仍待复核，跨工具连通性一致不能代替完整规则覆盖。')
    summary={**base,'receiver_sensitivity':sensitivities,'native_erc':review.get('native') or 'not_run',
             'erc_findings':review.get('findings',{}).get('erc'),
             'stage':'restricted_linear_experiment','status':status,'trial':step,'mapping':goals,'sources_pending':missing,
             'saved_readback':review['status'],'part_count':len(graph['parts']),'nets':len(graph['nets']),
             'active_units':candidate['used'],'buffered_sources':candidate['network']['buffers'],
             'previous_replayed':bool(previous),'dc':check['status'],'pending':pending,
             'scope':'工作态线性候选。没有商品锁定、布板、量产或实测结论。图、计算、仿真和回读按各自工况记录。'}
    return save(out,summary,original),{'bounded_candidate':0,'rejected':1}.get(status,2)


def dispatch(args):
    try:
        return compose(args)
    except (AttributeError,IndexError) as exc:
        raise ValueError('结构或端口输入不完整 '+str(exc)) from exc
