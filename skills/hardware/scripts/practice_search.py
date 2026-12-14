"""Small, bilingual supplemental index. Only explicit maintenance may build it.

Every returned hit reopens both the original file and text. An index score is
only a locator. An arbitrary hit has no right to inherit a different page's rule.
"""
from __future__ import annotations

from collections import Counter
import json
import math
from pathlib import Path
import re
import unicodedata

import knowledge
import evidence_intake as records


INDEX=records.FOLDER/'search-v1.json'
RETRIEVAL={'verify','crag','split','active','e5paper','analogxpert'}
GLOSSARY={
    '高阻':'impedance','源阻':'source resistance','戴维南':'thevenin','等效电路':'equivalent circuit',
    '开路':'open circuit','短路':'short circuit','叠加':'superposition','负载线':'load line',
    '偏置':'bias','非线性':'nonlinear','二极管':'diode','静态点':'operating point',
    '探头':'probe','示波器':'oscilloscope','地线':'ground lead','引线':'lead','寄生':'parasitic',
    '接地':'grounding','回流':'return current','数模':'digital analog','地平面':'ground plane',
    '触发':'trigger','过冲':'overshoot','振铃':'ringing','稳定性':'stability','反馈':'feedback',
    '增益':'gain','驱动':'drive','采集':'acquisition','采样':'sampling','建立':'settling',
    '采保':'sample hold','转换器':'converter','比较器':'comparator','迟滞':'hysteresis','滞回':'hysteresis',
    '阈值':'threshold','上电':'power up','排序':'sequence','时序':'sequencing','使能':'enable',
    '电感':'inductance inductor','温升':'temperature rise','饱和':'saturation','直流电阻':'dcr',
    '负载':'load','直流偏置':'dc bias','频率':'frequency','峰值':'peak','纹波':'ripple',
    '散热':'cooling','机箱':'enclosure','风扇':'fan','风量':'airflow','静压':'pressure',
    '动态范围':'dynamic range','输入噪声':'input noise','双音':'two tone','杂散':'spurious',
    '三阶':'third order','互调':'intermodulation','失真':'distortion','电桥':'bridge',
    '比率':'ratiometric','基准':'reference','激励':'excitation','温度':'temperature','电容':'capacitance capacitor',
    '交叉查证':'verification','拆解':'decomposition','检索':'retrieval','拓扑':'topology',
    '多语言':'multilingual','幻觉':'hallucination','训练':'training','向量':'embedding'}
STOP=set('one this that into from has have can how and the does are which when then very only where with for '
         'all off out over that between through why while what each two use after more under below above was '
         'please without could now should its need via than not good being there also across cause happens will'.split())


def terms(text):
    q=unicodedata.normalize('NFKD',text).casefold()
    q=''.join(c for c in q if not unicodedata.combining(c))
    return [w.rstrip('s') if len(w)>4 and w.endswith('s') and not w.endswith(('ss','is')) else w
            for w in re.findall('[a-z][a-z0-9]{2,26}',q) if w not in STOP]


def encode(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()


def build(root,destination):
    destination=Path(destination)
    if destination.exists() or destination.is_symlink() or destination.suffix!='.json':
        raise ValueError('补充检索需离线生成到新 JSON 文件，不覆盖现有索引')
    rows=records.catalogue()
    entries=[]
    for key,item in sorted(rows.items()):
        if records.reopen(root,key,record=rows)['status']!='page_read':
            raise ValueError('补充索引缺原件或核过的页 '+key)
        raw=records.checked_file(knowledge.library_path(root,records.FOLDER/item['sha256']/'pages.json'),24*1024**2)
        if records.fingerprint(raw)!=item['text_sha256']:
            raise ValueError('维护期间文本已变化')
        for n,page in enumerate(json.loads(raw),1):
            counts=Counter(terms(page))
            if counts:
                entries.append([key,n,records.fingerprint(page.encode()),dict(counts)])
    body={'schema':'hardware-practice-search-v1','catalogue':records.fingerprint(encode(rows)),'entries':entries}
    pack=encode(body)
    with destination.open('xb') as f:
        f.write(pack)
    return {'pages_with_terms':len(entries),'bytes':len(pack),'sha256':records.fingerprint(pack),'ocr':False}


def checked(root):
    path=knowledge.library_path(root,INDEX)
    if not path.is_file():
        return None
    data=records.checked_file(path,16*1024**2)
    policy=json.loads(records.CATALOGUE.read_text('utf-8'))
    if records.fingerprint(data)!=policy.get('search_sha256'):
        raise ValueError('补充检索指纹已改变')
    body=json.loads(data)
    if body['schema']!='hardware-practice-search-v1' or body['catalogue']!=records.fingerprint(encode(policy['sources'])):
        raise ValueError('补充检索版次不同，需在维护窗口重建')
    return body['entries']


def lookup(root,text,limit=3,*,automatic=False):
    if not isinstance(text,str) or not text.strip() or not 1<=limit<=8:
        raise ValueError('补查需要问题和 1–8 条结果')
    text=text[:1024]
    fields=set(terms(text))
    for key,v in GLOSSARY.items():
        if key in text:
            fields.update(terms(v))
    if len(fields)<(2 if automatic else 1):
        return {'status':'insufficient_clues','results':[]}
    try:
        data=checked(root)
    except (ValueError,OSError,KeyError):
        return {'status':'index_changed','results':[]}
    if not data:
        return {'status':'not_installed','results':[]}
    pages=[entry for entry in data if not automatic or entry[0] not in RETRIEVAL]
    freq=Counter(t for *_,counts in pages for t in fields.intersection(counts))
    ranked=[]
    for key,n,digest,counts in pages:
        found=fields.intersection(counts)
        if len(found)<(2 if automatic else 1):
            continue
        size=sum(counts.values())
        score=sum(math.log((len(pages)+1)/(freq[t]+.5))*(counts[t]*2.2)/(counts[t]+.3+.9*size/180)
                  for t in sorted(found))
        ranked.append((score,key,n,digest,sorted(found)))
    result=[]
    seen=set()
    rows=records.catalogue()
    for score,key,n,digest,found in sorted(ranked,reverse=True):
        if key in seen:
            continue
        seen.add(key)
        row=rows[key]
        authorized=records.reopen(root,key,record=rows)
        if authorized['status']!='page_read':
            result.append({'id':key,'status':authorized['status'],'reference_only':True})
        else:
            raw=records.checked_file(knowledge.library_path(root,records.FOLDER/row['sha256']/'pages.json'),24*1024**2)
            if records.fingerprint(raw)!=row['text_sha256']:
                return {'status':'index_changed','results':[]}
            page=json.loads(raw)[n-1]
            if records.fingerprint(page.encode())!=digest:
                return {'status':'index_changed','results':[]}
            result.append({'id':key,'title':row['title'],'edition':row['edition'],'url':row['url'],'page':n,
                       'page_sha256':digest,'matches':found,'status':'page_read','reference_only':True,
                       'document_sha256':row['sha256'],'file':str(records.FOLDER/row['sha256']/'original.pdf')})
        if len(result)>=limit:
            break
    return {'status':'leads' if result else 'no_hit','results':result,
            'scope':'只作定位。核原图、推导前提和版本。关键词或翻译相近都不能代替判据。'}
