"""Keep equivalent functional units on the same package pins across a receiver-only ECO."""
from collections import defaultdict
from copy import deepcopy
from itertools import count


def role(row):
    # Connector names and generated node identities are fixed by the previous contract.
    return (row['purpose'],row['raw'])


def passive(part):
    if part.get('kind') not in ('R','C'):
        return None
    pins=part['pins']
    nets=tuple(pins.values()) if isinstance(pins,dict) else tuple(pins)
    return part['kind'],part.get('purpose'),part.get('section'),nets


def derive(previous,parts,channels):
    slots={(ch['driver'],ch['unit']):i for i,ch in enumerate(channels)}
    allocations={}
    for old in previous['channels']:
        slot=slots.get((old['driver'],old['unit']))
        if slot is not None and not old.get('parked'):
            allocations[role(old)]=slot
    occupied={i:allocations[role(ch)] for i,ch in enumerate(channels) if role(ch) in allocations}
    free=iter(sorted(set(range(len(channels)))-set(occupied.values())))
    order=[occupied[i] if i in occupied else next(free) for i in range(len(channels))]
    old_parts=previous['parts']
    prior=defaultdict(list)
    for key,row in old_parts.items():
        if passive(row):
            prior[passive(row)].append(key)
    mapping={}
    for ref,row in parts.items():
        key=passive(row)
        if key and prior[key]:
            mapping[ref]=prior[key].pop(0)
    reserved=set(old_parts)|set(parts)
    for ref,row in parts.items():
        if ref in mapping or not passive(row):
            continue
        if ref not in old_parts:
            mapping[ref]=ref
        else:
            new=next(row['kind']+str(n) for n in count(1) if row['kind']+str(n) not in reserved)
            reserved.add(new)
            mapping[ref]=new
    return {'op_slots':order,'passive_refs':mapping}


def apply(parts,channels,record):
    order=record['op_slots']
    mapping=record['passive_refs']
    if (not all(type(i)is int for i in order) or sorted(order)!=list(range(len(channels)))
            or set(mapping)!={ref for ref,row in parts.items() if passive(row)}
            or len({mapping.get(ref,ref) for ref in parts})!=len(parts)
            or any(not isinstance(ref,str) or not ref.startswith(parts[k]['kind']) for k,ref in mapping.items())):
        raise ValueError('前版物理位置映射不完整或不唯一')
    physical=deepcopy(channels)
    for ch,slot in zip(channels,order):
        pins=physical[slot]
        for k in ('driver','unit','pin_order','bypass'):
            ch[k]=pins[k]
        i,j,_,_,k=ch['pin_order']
        parts[ch['driver']]['pins'].update({i:ch['positive_net'],j:ch['negative_net'],k:ch['raw']})
        for k in ('bypass','feed','shunt','isolate'):
            if ch[k] is not None:
                ch[k]=mapping[ch[k]]
        for k in ('positive','negative'):
            ch[k]=[mapping[r] for r in ch[k]]
        for section in ch['ladder']:
            section['series']=mapping[section['series']]
            if section['shunt']:
                section['shunt']=mapping[section['shunt']]
    return {mapping.get(k,k):v for k,v in parts.items()}


def diff(before,after):
    def slots(graph):
        return {row['raw']:[row['driver'],row['unit']] for row in graph['channels'] if not row.get('parked')}
    a,b=slots(before),slots(after)
    left,right=before['parts'],after['parts']
    return {'previous_graph':before['snapshot'],'current_graph':after['snapshot'],
            'same_pin_units':sorted(k for k in a if k in b and a[k]==b[k]),
            'moved_units':{k:[a[k],b[k]] for k in a if k in b and a[k]!=b[k]},
            'removed':sorted(set(left)-set(right)),'added':sorted(set(right)-set(left)),
            'changed':sorted(k for k in left.keys()&right.keys() if left[k]!=right[k]),
            'identical':sorted(k for k in left.keys()&right.keys() if left[k]==right[k]),
            'scope':'相同针脚或数值不能证明原板铜、供电、干扰及器件工作点不变，仍需分别回读。'}
