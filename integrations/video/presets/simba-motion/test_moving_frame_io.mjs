import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import crypto from 'node:crypto';
import {fileURLToPath} from 'node:url';
import * as renderer from './render_moving_frame.mjs';

const here=path.dirname(fileURLToPath(import.meta.url));
const IEND=Buffer.from([0,0,0,0,73,69,78,68,174,66,96,130]);
const sha=buffer=>crypto.createHash('sha256').update(buffer).digest('hex');

async function temporary(action){
  const root=await fs.mkdtemp(path.join(os.tmpdir(),'simba-frame-io-'));
  try{return await action(root);}
  finally{
    assert.equal(path.dirname(path.resolve(root)),path.resolve(os.tmpdir()));
    assert.ok(path.basename(root).startsWith('simba-frame-io-'));
    await fs.rm(root,{recursive:true,force:true});
  }
}

test('fresh nested output creates missing parents without changing inputs',()=>temporary(async root=>{
  const job=path.join(root,'inputs','job.json'),source=path.join(root,'inputs','source.mp4'),preset=path.join(root,'inputs','style.json');
  await fs.mkdir(path.dirname(job),{recursive:true});
  await Promise.all([fs.writeFile(job,'job'),fs.writeFile(source,'source'),fs.writeFile(preset,'preset')]);
  const before=await Promise.all([job,source,preset].map(file=>fs.readFile(file,'utf8'))),out=path.join(root,'renders','frames','window');
  await renderer.prepareOutputPaths({out,inputs:[job,source,preset],dryRun:false});
  assert.equal((await fs.stat(out)).isDirectory(),true);
  assert.deepEqual(await Promise.all([job,source,preset].map(file=>fs.readFile(file,'utf8'))),before);
}));

test('default video root is anchored to the renderer, not an external preset',()=>temporary(async root=>{
  const externalPreset=path.join(root,'elsewhere','style.json');
  assert.equal(renderer.defaultVideoRoot(externalPreset),path.resolve(here,'..','..'));
}));

test('output below a symlink or junction ancestor is rejected even in dry run',async t=>temporary(async root=>{
  const actual=path.join(root,'actual'),alias=path.join(root,'alias');await fs.mkdir(actual);
  try{await fs.symlink(actual,alias,process.platform==='win32'?'junction':'dir');}
  catch(error){if(error.code==='EPERM'||error.code==='EACCES'){t.skip('symlink creation unavailable');return;}throw error;}
  const input=path.join(root,'input.json');await fs.writeFile(input,'input');
  await assert.rejects(renderer.prepareOutputPaths({out:path.join(alias,'nested','frames'),inputs:[input],dryRun:true}),/symlink|junction|alias/i);
  await assert.rejects(fs.access(path.join(actual,'nested')));
}));

test('full readiness binds every index to its own expected PNG path',()=>temporary(async root=>{
  const first=Buffer.concat([Buffer.from('first-frame'),IEND]),second=Buffer.concat([Buffer.from('second-frame'),IEND]);
  await fs.writeFile(path.join(root,'frame_0000.png'),first);await fs.writeFile(path.join(root,'frame_0001.png'),second);
  const manifest={frames:{
    '0':{file:'frame_0000.png',size:first.length,sha256:sha(first)},
    '1':{file:'frame_0001.png',size:second.length,sha256:sha(second)},
  }};
  assert.equal(await renderer.fullReady(root,manifest,2),true);
  manifest.frames['1']={...manifest.frames['1'],file:'frame_0000.png',size:first.length,sha256:sha(first)};
  assert.equal(await renderer.fullReady(root,manifest,2),false);
  manifest.frames['1']={...manifest.frames['1'],file:'../frame_0001.png'};
  assert.equal(await renderer.fullReady(root,manifest,2),false);
}));
