import test from 'node:test';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {mkdtemp, writeFile, readdir} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

const cli=fileURLToPath(new URL('../src/live-cli.mjs',import.meta.url));
test('retired run returns a manual handoff before reading config and inspect can open an old report',async()=>{
 const root=await mkdtemp(join(tmpdir(),'wisp-handoff-'));
 const config=join(root,'task.json');
 const run=spawnSync(process.execPath,[cli,'run','--config',config],{encoding:'utf8'});
 assert.equal(run.status,1);
 const error=JSON.parse(run.stderr);
 assert.equal(error.code,'AGY_MANUAL_HANDOFF');assert.match(error.message,/親自交給官方 agy/);
 assert.deepEqual(await readdir(root),[]);
 const report={status:'completed',modelRequested:'gemini-4-argon-medium',taskExecutions:1};
 await writeFile(config,JSON.stringify({stateDir:root}));await writeFile(join(root,'report.json'),JSON.stringify(report));
 const inspect=spawnSync(process.execPath,[cli,'inspect','--config',config],{encoding:'utf8'});
 assert.equal(inspect.status,0);assert.deepEqual(JSON.parse(inspect.stdout),report);
});
