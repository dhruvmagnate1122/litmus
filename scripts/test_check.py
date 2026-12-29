import json,tempfile,unittest
from pathlib import Path
from check import scan_source,load_packs,derive,validate_evidence,release_summary,MAX_BYTES
from lighthouse_import import import_report

LH_FIXTURE=Path(__file__).parents[1]/'examples'/'lighthouse'/'lighthouse-report.json'

def ev(t,r,kind="tool"):
    return {"type":t,"result":r,"details":"synthetic","observed_at":"2026-09-30T12:00:00Z","environment":"test","producer":{"kind":kind,"name":"test"},"artifact":"fixture"}

class Tests(unittest.TestCase):
 def setUp(self): self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
 def tearDown(self): self.tmp.cleanup()
 def put(self,n,t): p=self.root/n;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(t);return p
 def test_secret_candidate_redacted(self):
  s='sk_live_'+'SYNTHETIC'*4;self.put('.env','KEY='+s);f,_=scan_source(self.root);self.assertEqual(f[0]['rule_id'],'SEC-SECRETS');self.assertEqual(f[0]['status'],'REVIEW');self.assertNotIn(s,json.dumps(f))
 def test_static_candidate_never_fail(self):
  self.put('settings.py','DEBUG = True');f,_=scan_source(self.root);self.assertEqual(f[0]['status'],'REVIEW')
 def test_noindex_candidate(self):
  self.put('index.html','<meta name="robots" content="noindex">');f,_=scan_source(self.root);self.assertIn('SEO-INDEX',{x['rule_id'] for x in f})
 def test_vendor_skipped(self):
  self.put('node_modules/x.js','DEBUG = True');f,_=scan_source(self.root);self.assertEqual(f,[])
 def test_oversize_omitted(self):
  self.put('big.js','x'*(MAX_BYTES+1));_,s=scan_source(self.root);self.assertEqual(len(s['omissions']),1)
 def test_packs_have_severity_nextstep(self):
  packs=load_packs(Path(__file__).parents[1]);self.assertEqual(set(packs),{'security','seo','performance','conversion-copy'})
  for p in packs.values():
   for r in p['checks']:
    self.assertIn(r['severity'],{'critical','high','medium','low','info'});self.assertTrue(r.get('next_step'))
 def test_evidence_requires_provenance(self):
  with self.assertRaises(ValueError): validate_evidence({'X':[{'type':'runtime','result':'PASS'}]})
 def test_evidence_accepts_either_pointer_and_ignores_extra_fields(self):
  for key in ('artifact','reference'):
   with self.subTest(key=key):
    item=ev('runtime','PASS')
    item[key]=item.pop('artifact')
    item['extra']='metadata'
    self.assertEqual(validate_evidence({'X':[item]})['X'][0][key],'fixture')
  item=ev('runtime','PASS')
  item.update(artifact=' ',reference=' ')
  with self.assertRaisesRegex(ValueError,'artifact or reference'):
   validate_evidence({'X':[item]})
 def test_evidence_rejects_blank_or_malformed_fields(self):
  for field in ('details','environment','producer.name'):
   for value in ('   ',None,[]):
    with self.subTest(field=field,value=value):
     item=ev('runtime','PASS')
     if field=='producer.name': item['producer']['name']=value
     else: item[field]=value
     with self.assertRaises(ValueError) as caught:
      validate_evidence({'SEC-SESSION':[ev('config','PASS'),item]})
     self.assertIn('SEC-SESSION[1]',str(caught.exception))
     self.assertIn(field,str(caught.exception))
 def test_bad_timestamp_does_not_disclose_input(self):
  item=ev('runtime','PASS')
  item['observed_at']='private-timestamp'
  with self.assertRaises(ValueError) as caught:
   validate_evidence({'private-key':[item]})
  message=str(caught.exception)
  self.assertIn('observed_at',message)
  self.assertNotIn('private',message)
 def test_unhashable_kind_and_type_produce_validation_errors(self):
  for patch in ({'producer':{'name':'fixture','kind':[]}}, {'type':{}}):
   with self.assertRaises(ValueError):
    validate_evidence({'X':[{**ev('runtime','PASS'),**patch}]})
 def test_evidence_requires_artifact_or_reference(self):
  item=ev('runtime','PASS'); item.pop('artifact')
  with self.assertRaises(ValueError): validate_evidence({'X':[item]})
 def test_pass_needs_all_types(self):
  rule={'id':'X','evidence':['source','runtime']}
  self.assertEqual(derive(rule,[ev('source','PASS')])[0],'UNKNOWN')
  self.assertEqual(derive(rule,[ev('source','PASS'),ev('runtime','PASS')])[0],'PASS')
 def test_fail_wins(self):
  rule={'id':'X','evidence':['runtime']}
  self.assertEqual(derive(rule,[ev('runtime','PASS'),ev('runtime','FAIL')])[0],'FAIL')
 def test_conflicting_na_is_review(self):
  rule={'id':'X','evidence':['runtime']}
  self.assertEqual(derive(rule,[ev('runtime','NOT_APPLICABLE'),ev('runtime','PASS')])[0],'REVIEW')
 def test_static_resolved_only_complete(self):
  rule={'id':'X','evidence':['config','runtime']}
  self.assertEqual(derive(rule,[ev('config','PASS')],True)[0],'REVIEW')
  st,msg=derive(rule,[ev('config','PASS'),ev('runtime','PASS')],True);self.assertEqual(st,'PASS');self.assertIn('resolved',msg)
 def test_release_blocker_by_severity(self):
  checks=[{'rule_id':'A','status':'FAIL','severity':'critical'},{'rule_id':'B','status':'FAIL','severity':'low'}]
  r=release_summary(checks);self.assertEqual(r['decision'],'BLOCKED');self.assertEqual(r['release_blockers'],['A']);self.assertIn('B',r['lower_severity_open_items'])
 def test_unknown_requires_review_decision(self):
  r=release_summary([{'rule_id':'A','status':'UNKNOWN','severity':'medium'}]);self.assertEqual(r['decision'],'NEEDS_REVIEW')
 def test_perf_measurement_first(self):
  p=load_packs(Path(__file__).parents[1])['performance'];ids={x['id'] for x in p['checks']}
  self.assertIn('PERF-CWV',ids);self.assertIn('PERF-REGRESSION',ids);self.assertNotIn('PERF-LOAD-BALANCER',ids)
 def test_copy_style_suggestion_only(self):
  p=load_packs(Path(__file__).parents[1])['conversion-copy'];r=next(x for x in p['checks'] if x['id']=='COPY-EMDASH')
  self.assertEqual(r['automation'],'suggestion-only')
class LighthouseImportTests(unittest.TestCase):
 def setUp(self): self.report=json.loads(LH_FIXTURE.read_text())
 def perf_rule(self,rid): return next(x for x in load_packs(Path(__file__).parents[1])['performance']['checks'] if x['id']==rid)
 def test_records_provenance_and_reference(self):
  item=import_report(self.report,'lh-run-7')['PERF-CWV'][0]
  self.assertEqual(item['producer'],{'kind':'external','name':'Lighthouse 12.2.0'})
  self.assertEqual(item['observed_at'],'2026-09-30T12:20:00.000Z');self.assertEqual(item['reference'],'lh-run-7')
  self.assertTrue(item['environment'].startswith('lab: mobile'))
 def test_lab_is_review_never_pass(self):
  ev=import_report(self.report,'r')
  for items in ev.values(): self.assertTrue(all(x['result']=='REVIEW' for x in items))
  self.assertEqual(derive(self.perf_rule('PERF-CWV'),ev['PERF-CWV'])[0],'REVIEW')
 def test_lab_within_budget_still_review(self):
  self.report['audits']['largest-contentful-paint']['numericValue']=1200
  self.assertEqual(import_report(self.report,'r')['PERF-CWV'][0]['result'],'REVIEW')
 def test_lab_does_not_claim_inp_or_production(self):
  d=import_report(self.report,'r')['PERF-CWV'][0]['details']
  self.assertIn('INP cannot be measured in a lab run',d);self.assertIn('not proof of production',d)
 def test_maps_related_runtime_checks(self):
  self.assertEqual(set(import_report(self.report,'r')),{'PERF-CWV','PERF-LONGTASKS','PERF-JS-BUDGET','PERF-REQUESTS','PERF-THIRD-PARTY'})
 def test_missing_audits_are_skipped(self):
  self.report['audits']={'largest-contentful-paint':{'numericValue':2000}}
  self.assertEqual(set(import_report(self.report,'r')),{'PERF-CWV'})
 def test_field_data_labelled_separately(self):
  psi={'lighthouseResult':self.report,'loadingExperience':{'metrics':{
   'LARGEST_CONTENTFUL_PAINT_MS':{'percentile':2100},'INTERACTION_TO_NEXT_PAINT':{'percentile':150},'CUMULATIVE_LAYOUT_SHIFT_SCORE':{'percentile':5}}}}
  lab,field=import_report(psi,'r')['PERF-CWV']
  self.assertTrue(lab['environment'].startswith('lab:'));self.assertTrue(field['environment'].startswith('field:'))
  self.assertEqual(field['result'],'PASS');self.assertIn('INP 150 ms',field['details'])
  self.assertEqual(derive(self.perf_rule('PERF-CWV'),[lab,field])[0],'REVIEW')
 def test_incomplete_field_data_is_review(self):
  psi={'lighthouseResult':self.report,'loadingExperience':{'metrics':{'LARGEST_CONTENTFUL_PAINT_MS':{'percentile':2100}}}}
  self.assertEqual(import_report(psi,'r')['PERF-CWV'][1]['result'],'REVIEW')
 def test_rejects_non_lighthouse_input(self):
  with self.assertRaises(ValueError): import_report({'foo':1},'r')
 def test_fixture_is_sanitized(self):
  self.assertEqual(self.report['requestedUrl'],'https://example.com/')
 def test_invalid_field_metrics_rejected(self):
  for value in [-1, False, True, float('nan'), float('inf'), '100']:
   for key in ['LARGEST_CONTENTFUL_PAINT_MS','INTERACTION_TO_NEXT_PAINT','CUMULATIVE_LAYOUT_SHIFT_SCORE']:
    with self.subTest(value=value,key=key):
     field={'metrics':{key:{'percentile':value}}}
     with self.assertRaises(ValueError): import_report({'lighthouseResult':self.report,'loadingExperience':field},'r')
 def test_invalid_lab_metrics_rejected(self):
  for value in [-1, False, float('nan'), float('inf'), '100']:
   self.report['audits']['largest-contentful-paint']['numericValue']=value
   with self.assertRaises(ValueError): import_report(self.report,'r')
 def test_field_scope_not_inferred_from_lab_device(self):
  field={'id':'https://example.com/','metrics':{'LARGEST_CONTENTFUL_PAINT_MS':{'percentile':2000}}}
  item=import_report({'lighthouseResult':self.report,'loadingExperience':field},'r')['PERF-CWV'][1]
  self.assertIn('scope=https://example.com/',item['environment'])
  self.assertIn('device not supplied',item['environment'])
  self.assertNotIn('mobile',item['environment'])
if __name__=='__main__': unittest.main()

