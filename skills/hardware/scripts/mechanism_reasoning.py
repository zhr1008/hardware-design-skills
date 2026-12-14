"""Separate clues, possible mechanisms and controlled falsification. Never a release gate."""
from __future__ import annotations

from itertools import product
import json
import math
from pathlib import Path
import re

import evidence_intake


SOURCE = Path(__file__).resolve().parents[1] / 'assets/mechanisms.json'
ADMIN = re.compile(r"打印清单|只改(?:一下)?(?:注释|文件)|仅(?:列出|整理)(?:清单|文件)|"
                   r"型号、版本和报价|(?:rename|list|name|copy|move)\b.{0,25}\b(?:files?|folders?|titles?)\b", re.I)
NEG = re.compile(r"\b(?:ignore|skip|excluding|do not (?:discuss|consider|use))\b[^,，.;；。\n]*", re.I)


def load():
    body = json.loads(SOURCE.read_text('utf-8'))
    rows = body['mechanisms']
    if (body['schema'] != 'hardware-mechanisms-v1' or not rows
            or len({r['key'] for r in rows}) != len(rows)):
        raise ValueError('机理条目版本或唯一性错误')
    return rows


def audit(material, full):
    import task_sources
    rows = load()
    catalogue = evidence_intake.catalogue()
    guide, _ = task_sources._load(material.root)
    known = {(r.get('id'), r.get('page')) for r in guide if r.get('id')}
    errors = []
    for row in rows:
        if (any(not row[k] for k in ('cause','alternative','experiment','support','refute','needs'))
                or len(row['signals']) != 3 or any(not group for group in row['signals'])
                or row['source'] and row['source'] not in catalogue
                or not row['source'] and not row['pages']):
            errors.append('缺少竞争解释、区分实验或出处 '+row['key'])
        if known and any(tuple(p) not in known for p in row['pages']):
            errors.append('机理指向的导读页已改变 '+row['key'])
    sources = evidence_intake.audit(material.root) if full else {'approved':len(catalogue)}
    if sources.get('damaged'):
        errors.append('补充原件或正文发生变化 '+', '.join(sources['damaged']))
    if full:
        import practice_search
        try:
            entries=practice_search.checked(material.root)
            sources['searchable_pages']=len(entries or [])
            if sources['read'] and not entries:
                errors.append('补充原件存在，但预处理检索缺失')
        except (ValueError,OSError,KeyError,TypeError):
            errors.append('补充检索版本或指纹已变化')
    return {'entries':len(rows),'supplement':sources,'issues':errors}


def locate(text, words):
    # Matching alternate names on the SAME span is only one observation.
    hits = set()
    for word in words:
        w = word.casefold().strip()
        if not w or w not in text:
            continue
        for m in re.finditer(re.escape(w), text):
            i,j=m.span()
            # Keep token boundaries. Accept English plurals and common verb inflections.
            if w.isascii() and w.isalpha() and len(w)>=4:
                tail = re.match(r'(?:s|es|ed|ing|d|ling|er|ers)\b',text[j:])
                j+=len(tail[0]) if tail else 0
            if w.isascii() and ((i and text[i-1].isascii() and text[i-1].isalnum())
                                or (j < len(text) and text[j].isascii() and text[j].isalnum())):
                continue
            hits.add((i,j))
    return sorted(hits, key=lambda z:z[0]-z[1])[:8]


def match(text, row):
    choices = [[None,*locate(text, group)] for group in row['signals']]
    if sum(len(z)>1 for z in choices) < 2:
        return None
    best = None
    for trial in product(*choices):
        positions = sorted(z for z in trial if z)
        if len(positions)<2 or any(a[1]>b[0] for a,b in zip(positions,positions[1:])):
            continue
        if positions[-1][1]-positions[0][0]>220:
            continue
        clues = {k:text[v[0]:v[1]] for k,v in zip(('object','change','observation'),trial) if v}
        if len(set(clues.values())) != len(clues):
            continue
        score = (len(clues), int('observation' in clues),sum(min(10,len(x)) for x in clues.values()))
        if best is None or score>best[0]:
            best=score,clues
    return best


def infer(material, text, pages=()):
    """The catalogue suggests experiments, not diagnoses. Preserve raw signal matches for inspection."""
    text = NEG.sub('',text).strip()[:1536]
    if not text or ADMIN.search(text):
        return None
    hits = []
    for row in load():
        if row.get('anchor_any') and not locate(text,row['anchor_any']):
            continue
        if pages:
            # A single soft vector hit is not a cause. Require a physical clue in the user's own words
            # AND the exact, reopened edition/page. Never use a self-suggested page to establish its hypothesis.
            supported=next((p for p in pages if p.get('status')=='page_read' and
                            p.get('retrieval')!='mechanism' and [p.get('id'),p.get('position')] in row['pages']),None)
            if supported is None:
                continue
            tokens=locate(text,sum(row['signals'],[]))
            if not tokens:
                continue
            i,j=tokens[0]
            if j-i<2:
                continue
            hits.append(((1,1,j-i),{'clue':text[i:j],'page':[supported['id'],supported['position']]},row))
        else:
            found = match(text,row)
            if found:
                hits.append((*found,row))
    hits.sort(key=lambda item:item[0], reverse=True)
    if not hits:
        return None
    selected = []
    for score,clues,r in hits[:2]:
        item = {k:r[k] for k in ('key','title','cause','alternative','experiment','support','refute','needs','pages')}
        item.update(clues=clues, strength={3:'three_clues',2:'preliminary',1:'clue_and_verified_page'}[score[0]])
        if r['source']:
            source = evidence_intake.reopen(material.root,r['source'])
            item['reading_role']=r.get('reading_role','auxiliary')
            item['reading'] = {k:v for k,v in source.items()
                               if k in ('id','page','title','status','use','boundary','url','page_sha256')}
        selected.append(item)
    return {'status':'hypotheses','candidates':selected,
            'limit':'相关假说。原文只支持方法，按状态和端口核适用性。用独立改变的量作反证，不能据词命中判定根因。'}


def attach(plan, ranked, items, excluded, text):
    """Reserve focused places for guidance without overriding an exact match or promoting a source to proof."""
    import circuit_methods
    if not plan:
        return ranked, set()
    existing = {(r.get('id'),r.get('page')) for _,r in ranked}
    guide = {(r.get('id'),r.get('page')):r for r in items if r.get('id')}
    lift = []
    for index, h in enumerate(plan['candidates']):
        for priority, position in enumerate(h['pages'][:3]):
            r=guide.get(tuple(position))
            if (not r or tuple(position) in existing or circuit_methods.guide_exclusion(r,excluded)
                or any(t.casefold() in text for t in r.get('exclude_terms',[]))):
                continue
            existing.add(tuple(position))
            lift.append(((1,0,-(2*index+priority)),r))
    lift.sort(key=lambda x:x[0], reverse=True)
    # Keep existing best lexical pages in order, then one page from each useful line of inquiry.
    return ranked+lift, {id(r) for _,r in lift}


def followup(intent, screen, mode):
    """Search-ready, local gap record. It never authorizes collecting or trusting a new document."""
    if mode not in ('design','bringup','review','verify','eco','plan') or len(intent)<6:
        return None
    plan = screen.get('mechanism')
    rows = screen.get('task_sources',[])
    if plan:
        candidate=plan['candidates'][0]
        refs={(i.get('id'),i.get('position')) for i in rows if i.get('status')=='page_read'}
        if (any(tuple(p) in refs for p in candidate['pages'])
                or candidate.get('reading_role')=='method' and candidate.get('reading',{}).get('status')=='page_read'):
            return None
        return {'status':'unverified_source','need':candidate['needs'],
                'local_terms':[candidate['title'],candidate['key'].replace('_',' ')],
                'next':'先查相同工作条件的原页或实测。缺页、版次冲突和只有图的页不代填限值。'}
    if not re.search(r'异常|漂|偏|变|干扰|失效|间歇|奇怪|失真|误差|耦合|啸叫|翻倍|偶发|偏移|跳|降低|重复|'
                     r'fails?|error|shift|drift|sporadic|unstable|offset|degrad|unexpected',intent,re.I):
        return None
    return {'status':'unmapped_physics','need':'明确输入激励、受影响物理量及测点、公共能量或时钟路径、接收端和测量负载。',
            'alternatives':['真实传递或能量耦合','接收算法、采样时钟或测量回路引入的伪影'],
            'missing_evidence':'采集至少三个独立激励点及绝对误差，隔离源、路径、接收端后再判断。',
            'local_terms':['端口等效和返回路径','source impedance','transfer function','measurement loading'],
            'next':'先保持接收工况只换测法，再固定测法只改变一个激励。用 probe-law 交叉否证比例、平方与倒数解释。证据不足保留缺口。'}


def probe(observation):
    """Fit only a controlled difference, then test on unseen settings using interval intersection.

    y = offset + k f(x). A nonempty intersection only means compatible at these points.
    Pairwise slope intervals eliminate the unknown intercept, including for the holdout.
    """
    keys={'schema','excitation','response','x_unit','y_unit','control','points','range','time_constant','quantities'}
    if not isinstance(observation,dict) or set(observation)-keys or observation.get('schema')!='hardware-probe-v1':
        raise ValueError('需要 hardware-probe-v1，不能预填答案')
    def num(x):
        if type(x) not in (int,float) or not math.isfinite(x) or abs(x)>1e40:
            raise ValueError('只接受有限数字')
        return x
    if not all(isinstance(observation.get(k),str) and observation[k].strip()
               for k in ('excitation','response','x_unit','y_unit','control')):
        raise ValueError('必须给激励、响应、各自单位和保持不变的条件')
    pts=observation['points']
    if (not isinstance(pts,list) or not 3<=len(pts)<=64 or
        any(not isinstance(r,dict) or set(r)!={'x','y','u'} or num(r['u'])<0 for r in pts)):
        raise ValueError('给出 3–64 组 x、y 和非负绝对误差界 u，前两组定标，其他组作反证')
    x=[num(r['x']) for r in pts]
    y=[num(r['y']) for r in pts]
    u=[r['u'] for r in pts]
    if x[0]==x[1] or len(set(x))<3:
        raise ValueError('前两组激励须不同，另需独立第三工况')
    transforms={'linear':lambda v:v,'square':lambda v:v*v}
    if min(x)>0:
        transforms['inverse']=lambda v:1/v
        transforms['inverse_square']=lambda v:(1/v)**2
    if 'time_constant' in observation:
        tau=num(observation['time_constant'])
        if not tau>0 or min(x)<0 or observation['x_unit'] not in ('s','ms','us','µs','ns'):
            raise ValueError('衰减模型需要非负时刻，时间常数为正且单位与 x 一致')
        transforms['decay']=lambda v:math.exp(-v/tau)
    outcomes=[]
    cal={}
    flat=max(b-e for b,e in zip(y,u))<=min(b+e for b,e in zip(y,u))
    for kind,fn in transforms.items():
        z=[fn(v) for v in x]
        if not all(map(math.isfinite,z)):
            raise ValueError('变换数值超过范围，需先换单位')
        other=next((i for i in range(1,len(z)) if z[i]!=z[0]),None)
        if other is None:
            continue
        cal[kind]=other
        lo,hi=-math.inf,math.inf
        failed=None
        predictions=[]
        for i in range(1,len(z)):
            if i!=other:
                a=(z[i]-z[0])/(z[other]-z[0])
                nominal=y[0]*(1-a)+y[other]*a
                radius=abs(1-a)*u[0]+abs(a)*u[other]
                predictions.append([nominal-radius,nominal+radius])
            for j in range(i):
                dz=z[i]-z[j]
                dy=y[i]-y[j]
                du=u[i]+u[j]+math.ulp(max(abs(y[i]),abs(y[j]),1e-40))*8
                if dz==0:
                    if abs(dy)>du:
                        failed=[j,i]
                    continue
                bounds=sorted(((dy-du)/dz,(dy+du)/dz))
                lo,hi=max(lo,bounds[0]),min(hi,bounds[1])
                if lo>hi and failed is None:
                    failed=[j,i]
        if not all(math.isfinite(v) for pair in predictions+[[lo,hi]] for v in pair):
            raise ValueError('比例严重病态，换用合适的单位或激励区间')
        outcomes.append({'law':kind,'calibration_indices':[0,other],
                         'holdout_indices':[j for j in range(1,len(z)) if j!=other],
                         'compatible':failed is None,'first_conflicting_pair':failed,
                         'slope_range':None if failed else [lo,hi],'holdout_predictions':predictions})
    keep=[a['law'] for a in outcomes if a['compatible']]
    next_x=None
    if 'range' in observation:
        limits=observation['range']
        if not isinstance(limits,list) or len(limits)!=2 or not num(limits[0])<=min(x)<max(x)<=num(limits[1]):
            raise ValueError('下一实验必须限制在已给允许范围内')
        if len(keep)>1:
            choices=[]
            for i in range(33):
                v=limits[0]+(limits[1]-limits[0])*i/32
                if v in x or (v<=0 and ('inverse' in keep or 'inverse_square' in keep)) or (v<0 and 'decay' in keep):
                    continue
                predictions=[]
                for key in keep:
                    fn=transforms[key]
                    j=cal[key]
                    a=(fn(v)-fn(x[0]))/(fn(x[j])-fn(x[0]))
                    predictions.append((1-a)*y[0]+a*y[j])
                diff=max(predictions)-min(predictions)
                if math.isfinite(diff) and diff>0:
                    choices.append((diff,v))
            if choices:
                delta,next_x=max(choices)
    status='compatible_only' if len(keep)==1 and not flat else 'ambiguous' if keep else 'none_fit'
    extra={}
    if 'quantities' in observation:
        import physical_scaling
        extra['dimensional']=physical_scaling.hypotheses(observation,outcomes)
        if keep and not any(x['compatible'] for x in extra['dimensional']['candidates']):
            status='dimension_gap'
    return {**extra,'status':status,
            'compatible':keep,'constant_also_fits':flat,'models':outcomes,'next_x_candidate':next_x,
            'scope':'一次只变一个激励，假定 x 已知且 y 的界为绝对误差，每种变换取首两个独立点定标。拟合一致不证明因果，须用另一个测点或隔离实验确认。未操作设备。'}
