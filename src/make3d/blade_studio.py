"""Local rotor revision records, isolated from the image/CAD worker."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
from threading import RLock
import time
from uuid import uuid4
from .blade_design import prepare_request,presets

class BladeWorkspace:
    def __init__(self,output_root):
        self.root=Path(output_root).resolve();self.folder=self.root/'rotor-design'
        seeds=Path(__file__).resolve().parents[2]/'examples/rotor-seeds'
        if seeds.is_dir():
            self.folder.mkdir(parents=True,exist_ok=True)
            for seed in seeds.iterdir():
                target=self.folder/seed.name
                if seed.is_dir() and not target.exists():
                    temporary=self.folder/('.seed-'+uuid4().hex)
                    shutil.copytree(seed,temporary);temporary.rename(target)
        reference_source=Path(__file__).resolve().parents[2]/'examples/rotor-references'
        reference_target=self.root/'rotor-references'
        if reference_source.is_dir() and not reference_target.exists():
            temporary=self.root/('.rotor-references-'+uuid4().hex)
            shutil.copytree(reference_source,temporary);temporary.rename(reference_target)
        self.jobs={};self.lock=RLock();self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='rotor-design')
        for file in self.folder.glob('*/job.json'):
            try:
                job=json.loads(file.read_text(encoding='utf-8'))
                if job['status'] in {'running','queued'}:job.update(status='failed',message='上次生成中断；请重新生成。')
                self.jobs[job['id']]=job
            except (OSError,ValueError,KeyError):pass
    def close(self):self.executor.shutdown(wait=False,cancel_futures=True)
    def _save(self,job):
        target=self.folder/job['id']/'job.json';target.parent.mkdir(parents=True,exist_ok=True)
        temp=target.with_suffix('.tmp');temp.write_text(json.dumps(job,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8');temp.replace(target)
    def _public(self,job):
        public={**job}
        if 'result' in public:
            result={**public['result']};files={}
            for key,relative in result.get('relative_files',{}).items():
                path=(self.folder/job['id']/relative).resolve()
                if path.is_relative_to(self.folder/job['id']) and path.is_file():files[key]='/artifacts/'+path.relative_to(self.root).as_posix()
            result['files']=files;public['result']=result
        return public
    def get(self,path):
        if path=='/api/rotors/presets':
            items=presets()
            for item in items:
                if (self.root/'rotor-references/rotor67-page47.png').exists():
                    item['reference']['local_pages']=[{'label':'真实试验叶轮照片：NASA TP-2879 p47','url':'/artifacts/rotor-references/rotor67-page47.png'},
                        {'label':'已核验截面及坐标说明','url':'/artifacts/rotor-references/rotor67-verified-geometry.json'}]
            return 200,{'presets':items,'engineering_verified':False}
        with self.lock:
            if path=='/api/rotors/jobs':return 200,{'jobs':[self._public(j) for j in sorted(self.jobs.values(),key=lambda j:j['created'],reverse=True)]}
            prefix='/api/rotors/jobs/'
            if path.startswith(prefix):
                job=self.jobs.get(path[len(prefix):]);return (200,self._public(job)) if job else (404,{'error':'未找到叶盘版本。'})
        return None
    def post(self,path,payload):
        if path!='/api/rotors/jobs':return None
        prepared=prepare_request(payload)
        with self.lock:
            if any(j['status'] in {'queued','running'} for j in self.jobs.values()):return 409,{'error':'已有叶盘正在构造，请完成后继续。'}
            if prepared['parent_iteration'] is not None and prepared['parent_iteration'] not in self.jobs:raise ValueError('父版本不属于本地叶盘记录。')
            identifier=uuid4().hex;folder=self.folder/identifier;folder.mkdir(parents=True)
            (folder/'request.json').write_text(json.dumps(prepared,ensure_ascii=False,indent=2),encoding='utf-8')
            job={'id':identifier,'created':time.time(),'status':'queued','message':'参数已保存，等待构造',
                 'preset':prepared['preset'],'construction':prepared['construction'],'parameters':prepared['parameters'],
                 'change_note':prepared['change_note'],'parent_iteration':prepared['parent_iteration']}
            self.jobs[identifier]=job;self._save(job);self.executor.submit(self._run,identifier)
        return 202,{'id':identifier,'status':'queued'}
    def _run(self,identifier):
        with self.lock:
            job=self.jobs[identifier];job.update(status='running',message='正在隔离进程构造并核查叶根');self._save(job)
        folder=self.folder/identifier;source=Path(__file__).resolve().parents[1]
        bootstrap="import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('make3d.blade_design',run_name='__main__')"
        env=dict(os.environ)
        for key in ['PYTHONHOME','PYTHONPATH']:env.pop(key,None)
        env.update(OMP_NUM_THREADS='2',OPENBLAS_NUM_THREADS='2',MKL_NUM_THREADS='2')
        try:
            with (folder/'worker.stdout.log').open('wb') as stdout,(folder/'worker.stderr.log').open('wb') as stderr:
                proc=subprocess.run([sys.executable,'-I','-X','utf8','-B','-c',bootstrap,str(source),'--request',str(folder/'request.json'),'--out',str(folder/'result')],
                    cwd=folder,env=env,stdout=stdout,stderr=stderr,timeout=420,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if proc.returncode:
                text=(folder/'worker.stderr.log').read_text(encoding='utf-8',errors='replace')
                reason=next((line for line in reversed(text.splitlines()) if line.strip()),'未通过几何校验')
                if 'STEP round-trip changed assembly volume' in reason:reason='STEP回读体积与原模型不一致，本轮未通过。'
                elif 'not watertight' in reason:reason='导出网格的闭合检查未通过，本轮诊断已保存。'
                raise RuntimeError(reason[:500])
            receipt=json.loads((folder/'result/worker-result.json').read_text(encoding='utf-8'));relative={}
            for key,value in receipt['files'].items():
                if isinstance(value,str):
                    path=Path(value).resolve()
                    if path.is_relative_to(folder) and path.is_file():relative[key]=path.relative_to(folder).as_posix()
            result={'relative_files':relative,'metrics':receipt['metrics'],'reference':receipt['reference'],
                    'spec':receipt['spec'],'concept_only':True,'engineering_verified':False,'weights_updated':False}
            with self.lock:job.update(status='complete',message='已保存本轮几何和指标',result=result);self._save(job)
        except Exception as error:
            with self.lock:job.update(status='failed',message=str(error));self._save(job)
