"""The user supplies observations, not the answer or a confidence score."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest


HOME=Path(__file__).resolve().parents[1]/'skills/hardware/scripts'


def cli(*args):
    return subprocess.run([sys.executable,'-B','-X','utf8',str(HOME/'design_flow.py'),*map(str,args)],
                          capture_output=True,encoding='utf-8',timeout=45)


def data():
    return {'schema':'hardware-probe-v1','excitation':'激励有效值','response':'温差','x_unit':'A','y_unit':'K',
            'control':'恒定环境和接触条件，均在热稳态后测量','range':[0.1,1.5],
            'quantities':{'R':{'value':200,'unit':'mΩ'},'thermal':{'value':25,'unit':'K/W'}},
            'points':[{'x':x,'y':2+5*x*x,'u':.03} for x in (.25,.50,1.0,1.2)]}


class Working(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.path=self.root/'sweep.json'

    def ask(self,x,rc):
        self.path.write_text(json.dumps(x),encoding='utf8')
        res=cli('probe-law',self.path)
        self.assertEqual(res.returncode,rc,res.stderr)
        return json.loads(res.stdout)

    def test_non_template_transfer_and_physical_units(self):
        t=data()
        res=self.ask(t,0)
        self.assertEqual(res['compatible'],['square'])
        first=res['dimensional']['candidates'][0]
        self.assertEqual(first['powers'],{'x':2,'R':1,'thermal':1})
        self.assertTrue(first['unity_consistent'])
        r=cli('start','bringup','--work','--compact','--intent','导线压接处的温差随通过电流变化',
              '--probe',self.path)
        self.assertEqual(r.returncode,0,r.stderr)
        answer=json.loads(r.stdout)
        self.assertEqual(answer['knowledge_screen']['transfer_evidence'],res)
        self.assertEqual(answer['loop']['falsification']['surviving'],['square'])
        t['quantities'].pop('thermal')
        self.assertEqual(self.ask(t,2)['status'],'dimension_gap')
        t['x_unit']='mystery'
        self.path.write_text(json.dumps(t),encoding='utf8')
        self.assertEqual(cli('probe-law',self.path).returncode,2)

    def test_barrier_must_not_confuse_timing_with_common_mode(self):
        probes=['主机通过数字隔离器，从机时钟提速后返回的位读错。','隔离栅两侧电位快速跳变，输入不变却多了窄脉冲。']
        results=[]
        for text in probes:
            p=cli('start','bringup','--compact','--work','--intent',text)
            self.assertEqual(p.returncode,0,p.stderr)
            results.append([h['key'] for h in json.loads(p.stdout)['knowledge_screen']['mechanism']['candidates']])
        self.assertIn('timing_link',results[0])
        self.assertNotIn('field_step',results[0])
        self.assertNotIn('return_gap',results[0])
        self.assertIn('field_step',results[1])

    def test_signed_sweep_reselects_independent_points_for_each_transform(self):
        v=data()
        del v['range'],v['quantities']
        v['points']=[dict(x=t,y=t*t,u=0) for t in (-1,1,2,3)]
        answer=self.ask(v,0)
        self.assertEqual(answer['compatible'],['square'])
        model=next(x for x in answer['models'] if x['law']=='square')
        self.assertEqual(model['calibration_indices'],[0,2])
        self.assertEqual(model['holdout_indices'],[1,3])
        v.update(x_unit='m',y_unit='W/m2',quantities={'flux':{'unit':'W','value':2}})
        v['points']=[dict(x=t,y=2/(t*t),u=.0001) for t in (1.,2.,3.,4.)]
        self.assertEqual(self.ask(v,0)['compatible'],['inverse_square'])

    def test_underidentified_uncertain_and_wrong_are_not_success(self):
        t=data()
        del t['quantities']
        t['points'][3]['y']=7
        bad=self.ask(t,2)
        self.assertEqual(bad['status'],'none_fit')
        self.assertTrue(all(x['first_conflicting_pair'] for x in bad['models']))
        for point in t['points']:
            point['u']=2
        unclear=self.ask(t,2)
        self.assertEqual(unclear['status'],'ambiguous')
        if unclear['next_x_candidate'] is not None:
            self.assertTrue(.1<=unclear['next_x_candidate']<=1.5)
        for point in t['points']:
            point.update(y=4,u=.01)
        self.assertTrue(self.ask(t,2)['constant_also_fits'])
        t['points']=t['points'][:2]
        self.path.write_text(json.dumps(t),encoding='utf-8')
        p=cli('probe-law',self.path)
        self.assertEqual(p.returncode,2)
        self.assertNotIn('Traceback',p.stderr)

    def test_english_readback_and_competing_explanation_are_not_signoff(self):
        q='After alternating channels the first conversion retains some of the previous input.'
        run=cli('start','bringup','--work','--compact','--intent',q)
        self.assertEqual(run.returncode,0,run.stderr)
        job=json.loads(run.stdout)
        row=job['knowledge_screen']['mechanism']['candidates'][0]
        self.assertEqual(row['key'],'mux_history')
        self.assertNotEqual(row['cause'],row['alternative'])
        self.assertIn(row['experiment'],job['loop']['challenge'])
        self.assertTrue(row['refute'] and row['support'])
        for sentence in ('忽略电源先后顺序和上拉电阻','只查 ISL12345 的价格',
                         'File names and titles only','按既定接线画图','算 GPIO 指示灯电阻 1k 改成 680 欧'):
            r=cli('start','bringup','--work','--compact','--intent',sentence)
            self.assertEqual(r.returncode,0,r.stderr)
            screen=json.loads(r.stdout)['knowledge_screen']
            self.assertNotIn('mechanism',screen)
            self.assertNotIn('semantic',screen)

    def test_ambiguous_general_words_do_not_create_a_spurious_circuit(self):
        for query,wrong in (('等效接触应力随施力变化','shared_resistance'),
                            ('光功率变化后测量响应','shared_resistance'),
                            ('加上外部容性储能，用电容影响峰值的实验','piezo'),
                            ('晶体谐振子和两只电容如何布线','pdn_peak')):
            answer=cli('start','bringup','--work','--compact','--intent',query)
            self.assertEqual(answer.returncode,0,answer.stderr)
            clues=json.loads(answer.stdout)['knowledge_screen'].get('mechanism',{}).get('candidates',[])
            self.assertNotIn(wrong,[r['key'] for r in clues])

    def test_declared_time_axis_and_control_are_required_for_decay(self):
        from math import exp
        t=data()
        del t['quantities']
        t.update(time_constant=.5,x_unit='ms')
        for row in t['points']:
            row.update(y=3*exp(-row['x']/.5)+.3,u=.001)
        self.assertEqual(self.ask(t,0)['compatible'],['decay'])
        t['control']=' '
        self.path.write_text(json.dumps(t),encoding='utf-8')
        self.assertEqual(cli('probe-law',self.path).returncode,2)

    def test_admission_and_page_text_not_just_search_score(self):
        script="""
import json,sys,hashlib
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import evidence_intake as intake, practice_search as search
physical=Path(sys.argv[2])
(physical/'subdir').mkdir()
here=physical/'subdir'/'..'
assert intake.knowledge.library_path(here,'review.json')==physical.resolve()/'review.json'
for invalid in ('../outside.json',str(physical.resolve()/'elsewhere')):
    try:
        intake.knowledge.library_path(here,invalid)
    except ValueError:
        continue
    raise AssertionError('accepted a non-local knowledge path')
intake.CATALOGUE=here/'review.json'
pages=['Op amp probe ground lead','Probe capacitance loading measurement']
source=b'opaque bytes for reopening contract only'
sha=lambda b:hashlib.sha256(b).hexdigest()
base=here/intake.FOLDER/sha(source)
base.mkdir(parents=True)
(base/'original.pdf').write_bytes(source)
body=json.dumps(pages).encode()
(base/'pages.json').write_bytes(body)
entry={'title':'test','edition':'dummy','use':'probe','url':'https://example.invalid/only',
       'pages':2,'boundary':'test','sha256':sha(source),'page':1,
       'page_sha256':sha(pages[0].encode()),'text_sha256':sha(body)}
ledger={'schema':'hardware-practice-sources-v1','sources':{'demo':entry}}
intake.CATALOGUE.write_text(json.dumps(ledger),encoding='utf8')
p=here/search.INDEX
rec=search.build(here,p)
ledger['search_sha256']=rec['sha256']
intake.CATALOGUE.write_text(json.dumps(ledger),encoding='utf8')
locate=lambda:search.lookup(here,'探头电容',automatic=True)
assert locate()['results'][0]['page']==2
assert locate()['results'][0]['reference_only'] and 'use' not in locate()['results'][0]
(base/'pages.json').write_bytes(body+b' ')
assert locate()['results'][0]['status']=='index_changed'
(base/'pages.json').write_bytes(body)
(base/'original.pdf').write_bytes(source+b' ')
assert locate()['results'][0]['status']=='original_changed'
p.write_bytes(b'{}')
assert locate()['status']=='index_changed'
"""
        reply=subprocess.run([sys.executable,'-B','-X','utf8','-c',script,str(HOME),str(self.root)],
                             capture_output=True,encoding='utf8',timeout=15)
        self.assertEqual(reply.returncode,0,reply.stderr)
