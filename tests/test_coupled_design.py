"""All fixtures are analytic requirements. No CAD application or vendor part library is installed by these tests."""
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

HW=Path(__file__).resolve().parents[1]/'skills/hardware'
FLOW=HW/'scripts/design_flow.py'


def load(file):
    return file.read_text(encoding='utf-8-sig')


def write(file,body):
    file.write_text(json.dumps(body,ensure_ascii=False),encoding='utf-8')


def run(*args):
    return subprocess.run([sys.executable,'-B','-X','utf8',str(FLOW),*map(str,args)],
                          capture_output=True,encoding='utf-8',timeout=90)


def target():
    inputs={'REMOTE1':{'source_ohm':5600.,'range_v':[.5,1.5],'budget_a':8e-6},
            'REMOTE2':{'source_ohm':4700.,'range_v':[.5,1.5],'budget_a':12e-6},
            'FIX':{'source_ohm':100.,'range_v':[1.35,1.45],'budget_a':.00015,'role':'reference'}}
    samples=[dict(REMOTE1=a,REMOTE2=b,FIX=c,FAST=round(c+.5*(a-b),9),SLOW=.25*a+.75*b)
             for a,b,c in product(*(p['range_v'] for p in inputs.values()))]
    r={'resistance_ohm':330000.,'capacitance_f':180e-12,'pass_hz':250,'max_loss_db':1.,
        'stop_hz':18000,'min_rejection_db':35.,'settling_s':.005,'max_residual_v':.01,'dc_error_v':.025}
    return {'schema':'hardware-coupled-v1','id':'MIXED','revision':'00','variant':'bench','intent':'两路电位输入，共有参考与两个不同接收器',
        'inputs':inputs,'receivers':{'FAST':r,'SLOW':dict(r,pass_hz=60,stop_hz=4500,min_rejection_db=29,settling_s=.018)},
        'calibration':samples,'window_v':[.1,3.],
        'supply':{'net':'VCC','v':5.,'headroom_v':.15,'max_drive_a':.0025},'r_tol':.001,'c_tol':.03,
        'max_active_units':8,'bench_headers':True,'input_kind':'example'}


class Combined(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.infile=self.root/'numbers.json'

    def solve(self,request,folder='result',*extra):
        write(self.infile,request)
        return run('compose', self.infile,'--output-dir',self.root/folder,*extra)

    def test_bounded_search_does_not_claim_simulation_on_a_bare_install(self):
        data=target()
        r=self.solve(data)
        self.assertEqual(r.returncode,2,r.stderr)
        result=json.loads(r.stdout)
        self.assertFalse(result['production_release'])
        self.assertEqual(result['trial']['status'],'needs_evidence')
        self.assertEqual(result['dc'],'consistent')
        self.assertEqual(result['mapping']['SLOW'],{'REMOTE1':.25,'REMOTE2':.75})
        self.assertEqual(result['mapping']['FAST']['REMOTE2'],-.5)
        folder=self.root/'result'
        selected=json.loads(load(folder/'selected.json'))
        self.assertTrue(selected['envelope']['inside'])
        self.assertGreaterEqual(len(selected['network']['buffers']),1)
        probe=json.loads(load(folder/'graph.json'))
        self.assertTrue((folder/'project/Design.kicad_sch').is_file())
        self.assertEqual(len(probe['nets']),result['nets'])
        self.assertFalse(result['live_stock_checked'])
        self.assertEqual(result['unqualified_refs'],len(probe['parts']))
        self.assertGreater(len(probe['tests']),2)
        for test in probe['tests']:
            self.assertEqual({s['pos'] for s in test['sources'] if s['kind']=='R'},{'FAST','SLOW'})
        summary=json.loads(load(folder/'search.json'))
        self.assertFalse(summary['independent_start']['joint_recheck']['inside'])
        self.assertGreater(len(summary['excluded']),0)
        # Independently check a transfer at a non-calibration point.
        direct=json.loads(load(folder/'trial-01/readback.json'))['dc_map']
        for out,demand in [('FAST',1.42+.5*(.78-1.15)),('SLOW',.25*.78+.75*1.15)]:
            vec={'REMOTE1':.78,'REMOTE2':1.15,'FIX':1.42}
            self.assertLess(abs(sum(v*vec[k] for k,v in direct[out].items())-demand),.025)
        mapping=self.root/'domain.json'
        request={'schema':'hardware-derived-v1','outputs':{
                 'ratio':{'input':'FAST','divide_by':'SLOW','unit':'ratio','limit':1,'scale':1}}}
        write(mapping,request)
        def issue():
            return run('derive',folder,mapping,'--expect',result['manifest_sha256'])
        self.assertEqual(json.loads(issue().stdout)['status'],'conditional_bound')
        sample=self.root/'test-samples.json'
        good={'id':'ok','valid':True,'coherent':True,'values_v':{'FAST':1.3,'SLOW':1.}}
        frames={'schema':'hardware-port-samples-v1','manifest_sha256':result['manifest_sha256'],'input_kind':'example',
                'frames':[good,dict(good,id='zero',values_v={'FAST':1.2,'SLOW':0.}),dict(good,id='late',coherent=False)]}
        write(sample,frames)
        decoded=run('derive',folder,mapping,'--expect',result['manifest_sha256'],'--samples',sample)
        points=json.loads(decoded.stdout)['decoded']
        self.assertEqual(points['withheld'],2)
        self.assertAlmostEqual(points['rows'][0]['outputs']['ratio']['value'],1.3)
        self.assertNotIn('outputs',points['rows'][1])
        self.assertNotIn('outputs',points['rows'][2])
        request['outputs']['ratio']['limit']=.00001
        write(mapping,request)
        self.assertEqual(json.loads(issue().stdout)['status'],'inconclusive_bound')
        request['denominator_floor_v']=.7
        write(mapping,request)
        self.assertEqual(json.loads(issue().stdout)['status'],'division_unsafe')
        edited=deepcopy(data)
        edited['revision']='01'
        edited['receivers']['FAST'].update(resistance_ohm=30000.,capacitance_f=2.7e-9)
        args=('--previous',folder,'--expect',result['manifest_sha256'])
        outcome=self.solve(edited,'edited',*args)
        self.assertEqual(outcome.returncode,2,outcome.stderr)
        evidence=json.loads(load(self.root/'edited/search.json'))['replay']
        self.assertEqual(evidence['retained_interfaces'],['SLOW'])
        self.assertFalse(evidence['old_circuit_at_new_boundary']['inside'])
        self.assertTrue(json.loads(load(self.root/'edited/selected.json'))['envelope']['inside'])
        delta=json.loads(load(self.root/'edited/physical-changes.json'))
        self.assertIn("HX_O1_DRV",delta["same_pin_units"])
        revised=self.root/'edited'
        edited['revision']='02'
        again=self.solve(edited,'third','--previous',revised,'--expect',json.loads(outcome.stdout)['manifest_sha256'])
        self.assertEqual(again.returncode,2,again.stderr)
        self.assertFalse(json.loads(load(self.root/'third/physical-changes.json'))['moved_units'])
        (folder/'graph.json').write_text('{}',encoding='utf8')
        bad=self.solve(edited,'bad',*args)
        self.assertEqual(bad.returncode,1,bad.stderr)
        self.assertFalse((self.root/'bad').exists())

    def test_conflict_is_distinct_from_missing_budget_or_incompatible_class(self):
        row=target()
        row['window_v']=[0,1.1]
        bad=self.solve(row)
        self.assertEqual(bad.returncode,1,bad.stderr)
        receipt=json.loads(bad.stdout)
        self.assertEqual(receipt['witness']['reason'],'target_outside_receiver')
        self.assertFalse((self.root/'result/project').exists())
        row=target()
        row['calibration'][4]['SLOW']+=0.02
        inconsistent=self.solve(row,'nonlinear')
        self.assertEqual(inconsistent.returncode,2,inconsistent.stderr)
        self.assertEqual(json.loads(inconsistent.stdout)['witness']['basis'],'row_reduction')
        row=target()
        row['max_active_units']=1
        unknown=self.solve(row,'budget')
        self.assertEqual(unknown.returncode,2,unknown.stderr)
        self.assertFalse((self.root/'budget/graph.json').exists())
        row=target()
        row['receivers']['SLOW']['min_rejection_db']=float('nan')
        self.assertEqual(self.solve(row,'wrong').returncode,2)
        self.assertFalse((self.root/'wrong/decision.json').exists())

    def test_malformed_source_and_prior_identity_do_not_run(self):
        data=target()
        models=self.root/'models'
        models.mkdir()
        (models/'tlv9002.lib').write_text('opaque',encoding='ascii')
        changed=self.solve(data,'wrong','--models',models)
        self.assertEqual(changed.returncode,1,changed.stderr)
        self.assertIn('model',json.loads(changed.stdout)['conflicts'])
        self.assertFalse((self.root/'wrong/graph.json').exists())
        data['inputs']['REMOTE1']['source_ohm']=-1
        response=self.solve(data,'negative')
        self.assertEqual(response.returncode,2)
        self.assertNotIn('Traceback',response.stderr)
        self.assertFalse((self.root/'negative').exists())

    def test_load_window_reveals_a_fragile_nominal_correction(self):
        script="""
import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1])))
import design_realization,coupled_network as m,coupled_synthesis as synth
data=json.load(open(sys.argv[2],encoding='utf8'))
brief,goals,key,profile=m.prepare(data)
b=brief['behavior']
r=data['receivers']['FAST']
r.update(resistance_ohm=22000.,capacitance_f=2e-9)
edges=[[10000,1e-8,False],[10000,1e-8,False]]
path={'edges':edges,'scale':1/m.dc_range(edges,r,0)[1]}
plan=synth.build({'FAST':path,'SLOW':{'edges':[[1000,1e-7,False]],'scale':1.}},goals,list(b['inputs']),10000.)
fixed=m.assess(b,goals,profile,data['receivers'],plan)
node=fixed['receivers']['FAST']
assert node['load_sensitivity']>.45 and not node['open_within_window']
assert 'FAST:open_terminal' not in fixed['conflicts']
r.update(require_open_window=True,resistance_tolerance=.05,capacitance_tolerance=.15)
hard=m.assess(b,goals,profile,data['receivers'],plan)
assert 'FAST:open_terminal' in hard['conflicts']
assert 'FAST:dc_envelope' in hard['conflicts']
assert hard['receivers']['FAST']['sampled_corners']==64
assert hard['witnesses']['FAST:open_terminal']['open_v'][1]>b['window_v'][1]
"""
        write(self.infile,target())
        trial=subprocess.run([sys.executable,'-B','-X','utf8','-c',script,str(FLOW.parent),str(self.infile)],
                              capture_output=True,encoding='utf8',timeout=15)
        self.assertEqual(trial.returncode,0,trial.stderr)

    def test_missing_device_boundary_and_invalid_receiver_decline(self):
        row=target()
        row['supply']['v']=3.3
        out=self.solve(row)
        self.assertEqual(out.returncode,2)
        self.assertEqual(json.loads(out.stdout)['missing'],'device_operating_point')
        self.assertFalse((self.root/'result/graph.json').exists())
        row=target()
        row['receivers']['FAST']['resistance_tolerance']=1.0
        out=self.solve(row,'invalid')
        self.assertEqual(out.returncode,2)
        self.assertFalse((self.root/'invalid').exists())

    def test_independent_kcl_detects_a_changed_physical_resistor(self):
        script="""
import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1])))
import design_realization, coupled_network as net, coupled_synthesis as synth
data=json.load(open(sys.argv[2],encoding='utf-8'))
brief,goals,name,driver=net.prepare(data)
choices,_=synth.explore(data,brief,goals,driver)
choice=choices[0]
graph,_=synth.realize(brief,goals,name,driver,data['receivers'],choice)
check=lambda:synth.independent_dc(graph,brief,goals,data['receivers'],choice['envelope'])['status']
assert check()=='consistent'
item=next(v for v in graph['parts'].values() if v.get('purpose')=='反相权重')
item['value']*=1.2
assert check()=='mismatch'
r={'resistance_ohm':1e12,'capacitance_f':0}
f=1e3/(2*3.141592653589793)
direct=abs(net.response([(1e3,1e-6,False)]*2,r,f))
separated=abs(net.response([(1e3,1e-6,False),(1e3,1e-6,True)],r,f))
assert abs(direct-1/3)<1e-7 and abs(separated-.5)<1e-7
assert len(set(net.E192))==192 and net.preferred_resistance(9190)==9200
"""
        write(self.infile,target())
        r=subprocess.run([sys.executable,'-X','utf8','-B','-c',script,str(FLOW.parent),str(self.infile)],
                         capture_output=True,encoding='utf8',timeout=45)
        self.assertEqual(r.returncode,0,r.stderr)

    def test_old_part_name_does_not_authorize_multiport_search(self):
        hit=run('start','design','--work','--compact','--intent','同时接入两只传感器和两个带宽不同的接收端')
        self.assertEqual(hit.returncode,0,hit.stderr)
        self.assertIn('coupled',json.loads(hit.stdout)['realization']['functions'])
        miss=run('start','design','--work','--compact','--intent','只查 TLV9002IDR 价格')
        self.assertNotIn('coupled',json.loads(miss.stdout)['realization']['functions'])
