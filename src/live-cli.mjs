#!/usr/bin/env node
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { AGY_HANDOFF_GUIDANCE } from './project-execution.mjs';

const [action,flag,file,...rest]=process.argv.slice(2);
if(!['run','inspect'].includes(action)||flag!=='--config'||!file||rest.length){
  console.error('Usage: node src/live-cli.mjs run|inspect --config /absolute/task.json');process.exitCode=2;
}else if(action==='run'){
  console.error(JSON.stringify({status:'manual_handoff',code:'AGY_MANUAL_HANDOFF',message:AGY_HANDOFF_GUIDANCE}));
  process.exitCode=1;
}else{
  try{
    const config=JSON.parse(await readFile(resolve(file),'utf8'));
    console.log(await readFile(`${config.stateDir}/report.json`,'utf8'));
  }catch(error){console.error(JSON.stringify({status:'failed',code:/^[A-Z_0-9]+$/.test(error.message)?error.message:'LIVE_CLI_FAILED'}));process.exitCode=1;}
}
