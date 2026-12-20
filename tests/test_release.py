"""Offline regression tests. Never start Studio, connect to a board or modify an example."""
import ast
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO/'skills/rt-thread-studio'
SCRIPTS = SKILL/'scripts'
MCP = REPO/'MCP'
EXAMPLE = REPO/'examples/morse-beacon'
sys.path.insert(0,str(SCRIPTS))
import studio_mcp as bridge
import verify_trace as timing
import show_scope as viewer

META = json.loads((EXAMPLE/'expected.json').read_bytes())
TRACE = json.loads((EXAMPLE/'trace.json').read_bytes())
RAW = (EXAMPLE/'scope.csv').read_bytes()
PROJECT = META['project']
ELF = META['elf_sha256']
PATTERN_TICKS = META['capture']['pattern_ticks']


class ReplayTests(unittest.TestCase):
    def check(self, pattern=PATTERN_TICKS, trace=TRACE, raw=RAW, project=PROJECT, sha=ELF):
        return timing.analyze(trace,raw,project,sha,pattern,0)

    def test_real_guest_ticks(self):
        r = self.check()
        self.assertEqual((r['samples'],r['edge_count'],r['span_ticks'],r['complete_cycles']),(239,16,9204,2))
        self.assertTrue(all(w['min']<=3200<=w['max'] for w in r['periods']))
        self.assertEqual(r['periods'],META['capture']['periods'])

    def test_morse_decoded_from_levels(self):
        rows=list(csv.DictReader(io.StringIO(RAW.decode('utf-8-sig'))))
        ticks=[(int(r['tick']),int(r['pf9'])) for r in rows]
        edges=[(a[0],b[0],b[1]) for a,b in zip(ticks,ticks[1:]) if a[1]!=b[1]]
        symbols=[]
        for (lo,hi,level),(next_lo,next_hi,_) in zip(edges,edges[1:]):
            low,high=next_lo-hi,next_hi-lo
            if 100<low and high<300: symbols.append('.' if level==0 else '_')
            elif level==0 and 500<low and high<700: symbols.append('-')
            elif level==1 and 1300<low and high<1500: symbols.append('/')
            else:self.fail('Ambiguous Morse duration')
        self.assertEqual(''.join(symbols).split('/')[1:-1],['-_._-','-_._-'])

    def test_wrong_patterns_fail(self):
        for name,p in [('R',[200,200,600,200,200,1400]),('W',[200,200,600,200,600,1400]),
                       ('double',[250,250,250,1250]),('uniform',[200,200])]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.check(pattern=p)

    def test_inconsistent_evidence_fails(self):
        for edits in (dict(project='Another'),dict(sha='1'*64),dict(raw=RAW+b'\n'),
                      dict(trace=dict(TRACE,changes_seen=99)),dict(trace=dict(TRACE,observations_passed=False))):
            with self.assertRaises(ValueError):self.check(**edits)

    def test_viewer_headless(self):
        report,rows=viewer.load_capture(EXAMPLE/'trace.json',EXAMPLE/'scope.csv',PROJECT,ELF)
        self.assertEqual(len(rows),report['samples'])
        self.assertEqual(rows[0][0],TRACE['first']['tick'])

    def test_cli_cycle_minimum(self):
        script=EXAMPLE/'demo.py'
        for cycles,code in [(2,0),(3,1)]:
            p = subprocess.run([sys.executable,'-I','-B',str(script),'--min-cycles',str(cycles)],
                               capture_output=True,timeout=15)
            self.assertEqual(code,p.returncode,p.stderr)
            r=json.loads(p.stdout)
            self.assertEqual(r['ok'],code==0)
            if code: self.assertIn('complete cycles',r['error'])

    def test_wrapper_handling(self):
        for handler in (viewer.unwrap_trace,timing.unwrap_trace):
            for item in (TRACE,dict(ok=True,tool='studio_trace',result=TRACE),
                         dict(ok=True,results={'studio_trace':TRACE})):
                self.assertEqual(handler(item),TRACE)
            with self.assertRaises(ValueError):
                handler(dict(ok=False,tool='studio_trace',result=TRACE))


class PackageTests(unittest.TestCase):
    def test_beacon_demo_does_not_create_when_qemu_or_workspace_unavailable(self):
        import runpy
        create=runpy.run_path(str(EXAMPLE/'demo.py'))['create']
        name="PreviewBeacon"
        for ready,busy,hint in [(False,False,"QEMU"),(True,True,"workspace")]:
            def invoke(script,args,payload=None,timeout=90):
                if "discover" in args:
                    return dict(results=dict(studio_status=dict(ready=dict(qemu=ready),build_workspace_active=busy),
                                             studio_projects=dict(projects_root=str(REPO/'Projects'),projects=[])))
                self.assertIn("studio_create_project",args)
                self.assertFalse(payload["apply"])
                return dict(result=dict(simulation_only=True,applied=False,project=name,path=str(REPO/'Projects'/name)))
            with patch.dict(create.__globals__,invoke=invoke):
                self.assertEqual(create(name,False,2)["qemu_ready"],ready)
                with self.assertRaisesRegex(ValueError,hint):
                    create(name,True,2)

    def test_template_byte_identity(self):
        idx=MCP/'templates/queue-5.2.1.json'
        folder=idx.with_suffix('')
        project=(MCP/'studio_project.py').read_text(encoding='utf-8')
        self.assertIn('INDEX_HASH="'+hashlib.sha256(idx.read_bytes()).hexdigest()+'"',project)
        expected=json.loads(idx.read_bytes())
        self.assertEqual(len(expected),59)
        self.assertEqual(set(expected),{p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()})
        for name,digest in expected.items():
            self.assertEqual(hashlib.sha256((folder/name).read_bytes()).hexdigest(),digest,name)
        self.assertEqual((folder/'rt-thread/LICENSE').read_bytes(),(REPO/'LICENSE').read_bytes())
        self.assertIn('@STUDIO_PROJECT_DIR@',(folder/'.settings/projcfg.ini').read_text(encoding='utf-8'))

    def test_annotated_tool_inventory(self):
        tree=ast.parse((MCP/'server.py').read_text(encoding='utf-8'))
        funcs=[f for f in tree.body if isinstance(f,ast.FunctionDef) and f.name.startswith('studio_')]
        self.assertEqual(43,len(funcs))
        self.assertTrue({"studio_preflight","studio_sdk_job","studio_snapshot","studio_resources"}
                        <= {f.name for f in funcs})
        self.assertTrue({"studio_environment","studio_bringup","studio_create_board","studio_flash",
                         "studio_serial","studio_evidence"} <= {f.name for f in funcs})
        for fn in funcs:
            optional = fn.args.args[len(fn.args.args)-len(fn.args.defaults):]
            self.assertNotIn("project",[a.arg for a in optional],fn.name)
        for fn in funcs:
            self.assertTrue(ast.get_docstring(fn),fn.name)
            self.assertTrue(fn.decorator_list,fn.name)
            for arg in fn.args.args:
                if arg.arg in ('limit','start','lines','duration_ms','interval_ms'):
                    self.assertIn('Field(',ast.unparse(arg.annotation))

    def test_driver_integrity(self):
        self.assertEqual(hashlib.sha256((EXAMPLE/'led_pf9.c').read_bytes()).hexdigest(),META['driver_sha256'])
        self.assertEqual(hashlib.sha256(RAW).hexdigest(),META['csv_sha256'])
        self.assertEqual(TRACE['csv'],'scope.csv')

    def test_source_parsing(self):
        for folder in [SCRIPTS,EXAMPLE,MCP]:
            for script in folder.glob('*.py'):
                ast.parse(script.read_text(encoding='utf-8-sig'),filename=script.name)


class BridgeTests(unittest.TestCase):
    def test_project_required_and_strict_types(self):
        schema={'properties':{'project':{'type':'string'},'apply':{'type':'boolean'},
                              'lines':{'type':'integer','minimum':1,'maximum':300}}}
        for arg in ({},{'project':'../X'},{'project':'A','apply':1},{'project':'A','lines':True},
                    {'project':'A','lines':0},{'project':'A','lines':320},{'project':'A','aply':False}):
            with self.assertRaises(bridge.InputError):bridge.validate(schema,arg)
        bridge.validate(schema,dict(project='RTT_Beacon',lines=300,apply=False))

    def test_explicit_open_and_nested_board_settings(self):
        spec={"properties":{"project":{"type":"string"}},"title":"studio_openArguments","required":["project"]}
        bridge.validate(spec,{"project":""})
        with self.assertRaises(bridge.InputError):
            bridge.validate(spec,{})
        nested={"type":"object","additionalProperties":False,"required":["blink_ms"],
                "properties":{"blink_ms":{"type":"integer"},"led_active_low":{"type":"boolean"}}}
        schema={"properties":{"settings":{"anyOf":[nested,{"type":"null"}]}}}
        for good in (None,{"blink_ms":350,"led_active_low":True}):
            bridge.validate(schema,{"settings":good})
        for bad in ([],{},{"blink_ms":True},{"blink_ms":350,"unknown":0},"{}"):
            with self.assertRaises(bridge.InputError):
                bridge.validate(schema,{"settings":bad})

    def test_duplicate_and_conflicting_json(self):
        for raw in ('{"a":1,"a":2}','{"project":"B"}','{"apply":NaN}','[]'):
            with self.assertRaises(bridge.InputError):
                bridge.arguments(bridge.options(['call','studio_read_source','--project','A','--json',raw]))

    def test_discover_describes_without_executing_writes(self):
        called=[]
        class Client(bridge.Connection):
            def send(self,msg):pass
            def rpc(self,method,params):
                if method=='initialize':
                    return dict(serverInfo=dict(name='rt-thread-studio'),protocolVersion=bridge.VERSION)
                if method=='tools/list':
                    names=['studio_status','studio_projects','studio_edit_source']
                    return {'tools':[dict(name=name,inputSchema={'properties':{}}) for name in names]}
                if method=='tools/call':
                    called.append(params['name'])
                    return {'structuredContent':{'ok':True}}
                raise AssertionError(method)
        result=Client(None).run(bridge.options(['discover','studio_edit_source','studio_missing']),{})
        self.assertEqual(called,['studio_status','studio_projects'])
        self.assertEqual(result['missing'],['studio_missing'])
        self.assertIn('studio_edit_source',result['schemas'])
        self.assertFalse(result['ok'])

    def test_adaptive_pages(self):
        opts=bridge.options(['read','--project','A','--path','applications/x.c','--page-lines','2'])
        class Client(bridge.Connection):
            def invoke(self,output,tool,args):
                if args['lines']>1:return dict(ok=False,error='Use a smaller line range.')
                i=args['start']
                return dict(ok=True,result=dict(project='A',path=opts.path,start=i,end=i,line_count=2,
                                                sha256='1'*64,text='a\n' if i==1 else 'b'))
        result=Client(None).read_complete(opts,{},dict(name=opts.tool))
        self.assertEqual((result['result']['text'],result['pages'],result['attempts']),('a\nb',2,3))

    def test_changed_or_invalid_page_rejected(self):
        opts=bridge.options(['read','--project','A','--path','board/x.c','--page-lines','1'])
        for edit in (dict(sha256='f'*64),dict(project='B'),dict(line_count=4),dict(start=1),dict(text='')):
            class Client(bridge.Connection):
                def invoke(self,output,tool,args):
                    i=args['start']
                    row=dict(sha256='1'*64,project='A',path=opts.path,line_count=2,start=i,end=i,text='x\n')
                    if i==2:row.update(edit)
                    return dict(ok=True,result=row)
            with self.assertRaises(RuntimeError):
                Client(None).read_complete(opts,{},dict(name=opts.tool))


if __name__=='__main__':
    unittest.main()
