import test from 'node:test';
import assert from 'node:assert/strict';
import {executionProfile,validateExecution,selectedWorker} from '../src/project-execution.mjs';
import {createProject} from '../src/project-session.mjs';
import {validateRouting} from '../src/project-routing.mjs';
import {readFile} from 'node:fs/promises';

test('new defaults select Astra high while legacy Sol medium execution stays readable',()=>{
 assert.deepEqual(executionProfile('codex'),{backend:'codex',model:'gpt-6-astra',version:'0.167.0-alpha.3.2',effort:'high'});
 const legacy={backend:'codex',model:'gpt-6.1-sol',version:'0.166.0-alpha.6',effort:'medium'};
 assert.equal(validateExecution(legacy),legacy);
 assert.deepEqual(executionProfile(),executionProfile('codex'));
});
test('agy is a manual handoff even when an old caller passes an executable',async()=>{
 assert.throws(()=>executionProfile('agy'),/AGY_MANUAL_HANDOFF/);
 await assert.rejects(selectedWorker('agy',{executable:'never-launch-agy'}),/AGY_MANUAL_HANDOFF/);
 await assert.rejects(createProject({}),/AGY_MANUAL_HANDOFF/);
 const routing=JSON.parse(await readFile(new URL('../profiles/routing-quality-first.json',import.meta.url),'utf8'));
 assert.ok(validateRouting(routing).profiles.every(p=>p.execution.backend==='codex'));
 routing.profiles[0].execution={backend:'agy',model:'gemini-4-argon-high',version:'1.5.3',effort:'high'};
 assert.throws(()=>validateRouting(routing),/AGY_MANUAL_HANDOFF/);
 await assert.rejects(createProject({routing}),/AGY_MANUAL_HANDOFF/);
});
test('verified models select explicit effort independently of model ID tier',()=>{
 for(const [backend,models] of [['codex',['gpt-6-astra','gpt-6.1-sol','gpt-6.1-terra','gpt-6-luna']]])
  for(const model of models)for(const effort of ['low','medium','high','xhigh','max']){
   const profile=executionProfile(backend,{model,effort});
   assert.equal(profile.model,model);assert.equal(profile.effort,effort);assert.equal(validateExecution(profile),profile);
  }
});
test('profiles reject unknown registry entries, keys, effort and version before dispatch',()=>{
 for(const backend of ['unknown','toString','constructor','__proto__',null])assert.throws(()=>executionProfile(backend),/PROJECT_BACKEND_UNSUPPORTED/);
 for(const options of [{model:'gpt-unknown'},{model:'gemini-4-argon-high'},{effort:'ultra'},{effort:null},{extra:true},null,[]])assert.throws(()=>executionProfile('codex',options),/PROJECT_EXECUTION_INVALID/);
 const good={backend:'codex',model:'gpt-6.1-sol',version:'0.166.0-alpha.6',effort:'medium'};
 for(const profile of [null,[],{...good,version:'0.0.0'},{...good,backend:'constructor'},{...good,model:'gpt-unknown'},{...good,effort:'ultra'},{...good,extra:true},{backend:good.backend,model:good.model,version:good.version}])assert.throws(()=>validateExecution(profile),/PROJECT_EXECUTION_INVALID/);
});
