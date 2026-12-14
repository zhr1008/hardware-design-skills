"""Dimensionally possible scaling laws from user-supplied quantities. Not units inferred from text."""
from __future__ import annotations
from itertools import combinations, product
import math
import re


# SI base vectors in kg, m, s, A, K. No offset temperature conversions.
UNITS={
    '1':(0,0,0,0,0),'kg':(1,0,0,0,0),'m':(0,1,0,0,0),'s':(0,0,1,0,0),'A':(0,0,0,1,0),
    'K':(0,0,0,0,1),'V':(1,2,-3,-1,0),'W':(1,2,-3,0,0),'J':(1,2,-2,0,0),'N':(1,1,-2,0,0),
    'Hz':(0,0,-1,0,0),'Pa':(1,-1,-2,0,0),'C':(0,0,1,1,0),'F':(-1,-2,4,2,0),
    'ohm':(1,2,-3,-2,0),'H':(1,2,-2,-2,0),'S':(-1,-2,3,2,0),'T':(1,0,-2,-1,0),
    'W/m2':(1,0,-3,0,0),'A/W':(-1,-2,3,1,0),'Wb':(1,2,-2,-1,0),'K/W':(-1,-2,3,0,1),'m/s':(0,1,-1,0,0),'m2':(0,2,0,0,0),
    'm3/s':(0,3,-1,0,0),'V/s':(1,2,-4,-1,0),'A/s':(0,0,-1,1,0)}
PREFIXES={'p':1e-12,'n':1e-9,'u':1e-6,'m':1e-3,'k':1e3,'M':1e6,'G':1e9}


def unit(symbol):
    if not isinstance(symbol,str):
        raise ValueError('单位应为 SI 符号，区分大小写')
    symbol=symbol.replace('µ','u').replace('μ','u').replace('Ω','ohm')
    if symbol in UNITS:
        return UNITS[symbol],1.
    if (symbol and symbol[0] in PREFIXES and symbol[1:] in UNITS
            and symbol[1:] not in ('kg','1','m2','m3/s','K/W')):
        return UNITS[symbol[1:]],PREFIXES[symbol[0]]
    raise ValueError('量纲组合不支持该单位 '+repr(symbol)+'。请先转换成可追溯的 SI 输入，不推断 dB、绝对温标或单位。')


def hypotheses(case,records):
    """Choose monomials by dimensions before comparing ratios. Unmeasured constants are never filled in."""
    extra=case['quantities']
    if not isinstance(extra,dict) or len(extra)>12:
        raise ValueError('最多输入 12 个本次保持不变的量')
    xd,xu=unit(case['x_unit'])
    yd,yu=unit(case['y_unit'])
    params={}
    for name,r in extra.items():
        if (not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_]{0,31}',name) or name=='x'
                or not isinstance(r,dict) or set(r)!={'unit','value'}
                or type(r['value']) not in (float,int) or not 1e-30<=abs(r['value'])<=1e30):
            raise ValueError('每个保持量须有唯一名、单位和非零有限值，x 为保留名')
        dim,scale=unit(r['unit'])
        params[name]=(dim,r['value']*scale)
    laws={'linear':1,'square':2,'inverse':-1,'inverse_square':-2}
    matched=[]
    for law in records:
        kind=law['law']
        if kind not in laws:
            continue
        n=laws[kind]
        for width in range(min(3,len(params))+1):
            for group in combinations(params,width):
                for exp in product((-1,1,2,-2),repeat=width):
                    if sum(map(abs,exp))>4:
                        continue
                    if any(xd[i]*n+sum(params[k][0][i]*p for k,p in zip(group,exp))!=yd[i] for i in range(5)):
                        continue
                    coeff=(xu**n/yu)*math.prod(params[k][1]**p for k,p in zip(group,exp))
                    if not math.isfinite(coeff) or coeff==0:
                        raise ValueError('输入尺度超出数值范围')
                    outside=not law['compatible']
                    guess=None
                    if not outside:
                        a,b=law['slope_range']
                        guess=sorted((a/coeff,b/coeff))
                        if not all(map(math.isfinite,guess)):
                            raise ValueError('量纲比例无法表示，请重设数值尺度')
                    matched.append({'law':kind,'powers':{'x':n,**dict(zip(group,exp))},
                         'compatible':not outside,'slope_if_unity':coeff,'dimensionless_multiplier':guess,
                         'unity_consistent':bool(guess and guess[0]<=1<=guess[1]),
                         'separate_by':list(group)})
    matched.sort(key=lambda r:(not r['compatible'],not r['unity_consistent'],len(r['powers'])))
    return {'count':len(matched),'candidates':matched[:8],
            'scope':'按给定量和 SI 量纲组合，不读取电路模板。x 是激励，比较 y 的增量。无量纲系数能包含效率、几何或标定系数，量纲相容不等于物理因果。',
            'next':'独立改变一个只出现在部分解释中的量，保持其他控制量不变，按指数预测响应。没有支持时记录缺失的量或非线性区，不拟造隐含参数。'}
