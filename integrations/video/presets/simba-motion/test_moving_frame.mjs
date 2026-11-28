import {test,beforeEach} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import {fileURLToPath} from 'node:url';
import {spawnSync} from 'node:child_process';
let core;
try { core=await import('./moving-frame-core.mjs'); } catch(e) { if(e.code!=='ERR_MODULE_NOT_FOUND')throw e; }
beforeEach(()=>assert.ok(core,'Reusable moving-frame core is missing'));
const here=path.dirname(fileURLToPath(import.meta.url));
function example(){return {schema_version:1,source:'clean-montage.mp4',duration:346/24,fps:24,windows:[{enter:[.65,1.5],exit:[4.65,5.5],crop_y:500,crop_speed:0},{enter:[8,8.85],exit:[11.7,12.55],crop_y:688.5416666666666,crop_speed:25}]};}
function near(actual,expected){assert.equal(actual.length,expected.length);actual.forEach((x,i)=>assert.ok(Math.abs(x-expected[i])<1e-7,`${x} != ${expected[i]}`));}

test('reference geometry and crop match the demonstrated moving window',()=>{
 const cfg=core.validateConfig(example());const a=core.frameState(3.5,cfg);
 assert.equal(a.amount,1);near(a.rect,[96.6375832674385,850.3439156800612,860,620]);near(a.crop,[0,500,1080,778.6046511627907]);
 const b=core.frameState(9,cfg);near(b.rect,[95.11524603645287,857.2718040869543,860,620]);near(b.crop,[0,713.5416666666666,1080,778.6046511627907]);
});
test('video returns to full frame before, between and after windows',()=>{
 const cfg=core.validateConfig(example());for(const t of [0,.65,5.5,6.5,8,12.55,14]){const state=core.frameState(t,cfg);assert.equal(state.amount,0);near(state.rect,[0,0,1080,1920]);near(state.crop,[0,0,1080,1920]);}
});
test('entrance and exit have intermediate geometry without stretching the source',()=>{
 const cfg=core.validateConfig(example());for(const t of [1,5,8.4,12]){const a=core.frameState(t,cfg);assert.ok(a.amount>0&&a.amount<1);assert.ok(Math.abs(a.rect[2]/a.rect[3]-a.crop[2]/a.crop[3])<1e-9);}
});
test('new source and changed window times use the same style',()=>{
 const cfg=example();cfg.source='other-ship.mp4';cfg.windows=[{enter:[2,3],exit:[8,9],crop_y:300,crop_speed:10}];const normalized=core.validateConfig(cfg);
 assert.equal(normalized.source,'other-ship.mp4');assert.equal(core.frameState(1,normalized).amount,0);assert.equal(core.frameState(4,normalized).amount,1);assert.equal(core.frameState(10,normalized).amount,0);assert.equal(core.frameState(4,normalized).crop[1],320);
});
test('style changes affect rendered geometry and validation does not mutate input',()=>{
 const cfg=example(),before=JSON.stringify(cfg),style=structuredClone(core.DEFAULT_STYLE);style.window.width=800;
 const normalized=core.validateConfig(cfg,style);assert.equal(core.frameState(3.5,normalized,style).rect[2],800);assert.equal(JSON.stringify(cfg),before);
});
test('crop is clamped into the source including a negative crop speed',()=>{
 const cfg=example();cfg.windows[0].crop_speed=-10000;const a=core.frameState(3.5,core.validateConfig(cfg));assert.equal(a.crop[1],0);
 cfg.windows[0].crop_y=10000;cfg.windows[0].crop_speed=0;const b=core.frameState(3.5,core.validateConfig(cfg));assert.ok(b.crop[1]+b.crop[3]<=1920+1e-9);
});
test('remote source URLs and UNC paths are refused',()=>{
 for(const source of ['https://example.com/clip.mp4','ftp://example.com/a.mp4','data:video/mp4;base64,A','file:///tmp/a.mp4','\\\\server\\share\\clip.mp4','//server/share/clip.mp4','']){const cfg=example();cfg.source=source;assert.throws(()=>core.validateConfig(cfg));}
});
test('invalid duration fps and schema values are rejected',()=>{
 for(const [field,value] of [['duration',NaN],['duration',Infinity],['duration',-1],['duration',1/25],['fps',0],['fps',24.5],['fps',true],['schema_version',2]]){const cfg=example();cfg[field]=value;assert.throws(()=>core.validateConfig(cfg));}
});
test('windows must be ordered nonoverlapping and inside the clip',()=>{
 const bad=[{enter:[2,1],exit:[4,5],crop_y:0,crop_speed:0},{enter:[0,1],exit:[.5,3],crop_y:0,crop_speed:0},{enter:[0,1],exit:[4,99],crop_y:0,crop_speed:0},{enter:[0,1],exit:[4,5],crop_y:NaN,crop_speed:0}];
 for(const win of bad){const cfg=example();cfg.windows=[win];assert.throws(()=>core.validateConfig(cfg));}
 const cfg=example();cfg.windows[1].enter=[5,6];assert.throws(()=>core.validateConfig(cfg));
});
test('invalid off-canvas style is rejected',()=>{
 const style=structuredClone(core.DEFAULT_STYLE);style.window.width=2000;assert.throws(()=>core.validateConfig(example(),style));
 style.window.width=860;style.motion.amplitude_y=Infinity;assert.throws(()=>core.validateConfig(example(),style));
});
test('nonfinite frame time is refused',()=>{
 const cfg=core.validateConfig(example());assert.throws(()=>core.frameState(NaN,cfg));
});
async function temporary(action){const root=await fs.mkdtemp(path.join(os.tmpdir(),'simba-frame-test-'));try{return await action(root);}finally{assert.equal(path.dirname(path.resolve(root)),path.resolve(os.tmpdir()));assert.ok(path.basename(root).startsWith('simba-frame-test-'));await fs.rm(root,{recursive:true,force:true});}}
test('CLI dry run writes nothing and reports the complete planned frame count',()=>temporary(async root=>{
 const cfg=example();cfg.source='source.mp4';await fs.writeFile(path.join(root,'source.mp4'),'local fixture');const job=path.join(root,'job.json');await fs.writeFile(job,JSON.stringify(cfg));const out=path.join(root,'frames');
 const run=spawnSync(process.execPath,[path.join(here,'render_moving_frame.mjs'),job,'--out',out,'--dry-run'],{encoding:'utf8'});
 assert.equal(run.status,0,run.stderr);const result=JSON.parse(run.stdout);assert.equal(result.dry_run,true);assert.equal(result.frame_count,346);assert.equal(result.full_video_ready,false);assert.equal(result.generation.paid_calls,0);await assert.rejects(fs.access(out));
}));
test('CLI rejects an output directory containing the input without changing it',()=>temporary(async root=>{
 const cfg=example();cfg.source='source.mp4';await fs.writeFile(path.join(root,'source.mp4'),'local fixture');const job=path.join(root,'job.json'),text=JSON.stringify(cfg);await fs.writeFile(job,text);
 const run=spawnSync(process.execPath,[path.join(here,'render_moving_frame.mjs'),job,'--out',root,'--dry-run'],{encoding:'utf8'});assert.notEqual(run.status,0);assert.equal(await fs.readFile(job,'utf8'),text);
}));
test('CLI refuses an out-of-range preview frame before creating output',()=>temporary(async root=>{
 const cfg=example();cfg.source='source.mp4';await fs.writeFile(path.join(root,'source.mp4'),'local fixture');const job=path.join(root,'job.json');await fs.writeFile(job,JSON.stringify(cfg));const out=path.join(root,'frames');
 const run=spawnSync(process.execPath,[path.join(here,'render_moving_frame.mjs'),job,'--out',out,'--frames','9999','--dry-run'],{encoding:'utf8'});assert.notEqual(run.status,0);await assert.rejects(fs.access(out));
}));
