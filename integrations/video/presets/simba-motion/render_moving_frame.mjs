import fs from 'node:fs/promises';
import {createReadStream} from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import {createRequire} from 'node:module';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {validateConfig} from './moving-frame-core.mjs';

const here=path.dirname(fileURLToPath(import.meta.url));
const rendererFiles=['moving-frame-core.mjs','moving-frame.html','render_moving_frame.mjs'].map(name=>path.join(here,name));
const MANIFEST='moving-frame-manifest.json';
const IEND=Buffer.from([0,0,0,0,73,69,78,68,174,66,96,130]);

function parseArgs(argv){
  if(argv.length<1)throw new Error('Usage: render_moving_frame.mjs job.json --out DIR [options]');
  const options={job:argv[0],preset:path.join(here,'moving-frame.preset.json'),videoRoot:null,browser:null,frames:null,dryRun:false,resume:false,out:null};
  for(let index=1;index<argv.length;index++){
    const raw=argv[index],equal=raw.indexOf('='),name=equal<0?raw:raw.slice(0,equal),inline=equal<0?null:raw.slice(equal+1);
    if(name==='--dry-run'){options.dryRun=true;continue;}if(name==='--resume'){options.resume=true;continue;}
    const keys={'--out':'out','--preset':'preset','--video-root':'videoRoot','--browser':'browser','--frames':'frames'};
    if(!(name in keys))throw new Error(`Unknown option ${raw}`);
    const value=inline??argv[++index];if(value==null||value==='')throw new Error(`${name} needs a value`);options[keys[name]]=value;
  }
  if(!options.out)throw new Error('--out is required');return options;
}
function stable(value){if(Array.isArray(value))return `[${value.map(stable).join(',')}]`;if(value&&typeof value==='object')return `{${Object.keys(value).sort().map(key=>`${JSON.stringify(key)}:${stable(value[key])}`).join(',')}}`;return JSON.stringify(value);}
function digest(value){return crypto.createHash('sha256').update(value).digest('hex');}
async function hashFile(filename){return await new Promise((resolve,reject)=>{const hash=crypto.createHash('sha256'),stream=createReadStream(filename);stream.on('data',chunk=>hash.update(chunk));stream.on('error',reject);stream.on('end',()=>resolve(hash.digest('hex')));});}
async function statOrNull(filename){try{return await fs.lstat(filename);}catch(error){if(error.code==='ENOENT')return null;throw error;}}
function inside(parent,child){const relative=path.relative(path.resolve(parent),path.resolve(child));return relative===''||(!relative.startsWith(`..${path.sep}`)&&relative!=='..'&&!path.isAbsolute(relative));}
async function refuseSymlink(filename,label){const stat=await statOrNull(filename);if(stat?.isSymbolicLink())throw new Error(`${label} must not be a symlink: ${filename}`);return stat;}
async function refuseSymlinkAncestors(filename,label){
  const absolute=path.resolve(filename),root=path.parse(absolute).root,parts=absolute.slice(root.length).split(path.sep).filter(Boolean);let current=root;
  for(const part of parts){
    current=path.join(current,part);const stat=await statOrNull(current);if(!stat)return;
    if(stat.isSymbolicLink())throw new Error(`${label} has a symlink or junction ancestor: ${current}`);
  }
}
async function atomicWrite(filename,data){
  await refuseSymlinkAncestors(filename,'write destination');
  await refuseSymlink(filename,'write destination');
  const temporary=path.join(path.dirname(filename),`.${path.basename(filename)}.${process.pid}.${crypto.randomBytes(6).toString('hex')}.tmp`);
  if(await statOrNull(temporary))throw new Error(`temporary write path already exists: ${temporary}`);
  await fs.writeFile(temporary,data,{flag:'wx'});
  try{await fs.rename(temporary,filename);}catch(error){await fs.rm(temporary,{force:true});throw error;}
}
async function readJson(filename){return JSON.parse(await fs.readFile(filename,'utf8'));}
function selectedFrames(raw,count){
  if(raw==null)return Array.from({length:count},(_,index)=>index);
  const frames=[...new Set(raw.split(',').map(value=>{if(!/^\d+$/.test(value))throw new Error(`Invalid frame ${value}`);return Number(value);}))].sort((a,b)=>a-b);
  if(!frames.length||frames.some(value=>value<0||value>=count))throw new Error(`Frames must be between 0 and ${count-1}`);return frames;
}
function pngComplete(buffer){return buffer.length>=IEND.length&&buffer.subarray(-IEND.length).equals(IEND);}
function frameName(index){return `frame_${String(index).padStart(4,'0')}.png`;}
async function validFrame(out,index,entry){
  const expected=frameName(index);
  if(!entry||typeof entry!=='object'||entry.file!==expected||!Number.isInteger(entry.size)||entry.size<=0||typeof entry.sha256!=='string'||!/^[0-9a-f]{64}$/i.test(entry.sha256))return false;
  const filename=path.join(out,expected);if(!inside(out,filename))return false;
  await refuseSymlinkAncestors(filename,'frame');const stat=await refuseSymlink(filename,'frame');if(!stat?.isFile())return false;
  const buffer=await fs.readFile(filename);return pngComplete(buffer)&&buffer.length===entry.size&&digest(buffer)===entry.sha256;
}
export async function fullReady(out,manifest,count){
  if(!manifest?.frames||typeof manifest.frames!=='object'||Array.isArray(manifest.frames)||Object.keys(manifest.frames).length!==count)return false;
  for(let index=0;index<count;index++){if(!await validFrame(out,index,manifest.frames[String(index)]))return false;}
  return true;
}

export function defaultVideoRoot(_presetPath){return path.resolve(here,'..','..');}

export async function prepareOutputPaths({out,inputs,dryRun}){
  const output=path.resolve(out),resolvedInputs=inputs.map(item=>path.resolve(item));
  for(const input of resolvedInputs)await refuseSymlinkAncestors(input,'input');
  await refuseSymlinkAncestors(output,'output directory');
  for(const input of resolvedInputs)if(inside(output,input))throw new Error('input must not be inside output directory');
  const before=await refuseSymlink(output,'output directory');if(before&&!before.isDirectory())throw new Error('output path must be a directory');
  if(!dryRun){await fs.mkdir(output,{recursive:true});await refuseSymlinkAncestors(output,'output directory');}
  return output;
}

async function main(){
  const options=parseArgs(process.argv.slice(2));
  const jobPath=path.resolve(options.job),presetPath=path.resolve(options.preset),out=path.resolve(options.out);
  await refuseSymlinkAncestors(jobPath,'job');await refuseSymlinkAncestors(presetPath,'preset');
  const jobStat=await refuseSymlink(jobPath,'job');const presetStat=await refuseSymlink(presetPath,'preset');if(!jobStat?.isFile()||!presetStat?.isFile())throw new Error('job and preset must be files');
  const job=await readJson(jobPath),style=await readJson(presetPath),config=validateConfig(job,style);
  const sourcePath=path.resolve(path.dirname(jobPath),config.source),sourceStat=await refuseSymlink(sourcePath,'source');if(!sourceStat?.isFile())throw new Error(`source is not a local file: ${sourcePath}`);
  await prepareOutputPaths({out,inputs:[jobPath,sourcePath,presetPath],dryRun:options.dryRun});
  const frameCount=Math.round(config.duration*config.fps),indices=selectedFrames(options.frames,frameCount);
  const planned={status:'planned',verified:false,dry_run:true,frame_count:frameCount,requested_frames:indices,full_video_ready:false,generation:{paid_calls:0,network_calls:0,renders:0}};
  if(options.dryRun){process.stdout.write(`${JSON.stringify(planned)}\n`);return;}

  const manifestPath=path.join(out,MANIFEST);await refuseSymlink(manifestPath,'manifest');
  const entries=await fs.readdir(out);
  if(!options.resume&&entries.length)throw new Error('output directory must be new or empty');
  if(options.resume&&!entries.includes(MANIFEST))throw new Error('resume requires this renderer manifest');

  const videoRoot=path.resolve(options.videoRoot??defaultVideoRoot(presetPath));
  const require=createRequire(path.join(videoRoot,'package.json'));
  const {chromium}=require('playwright-core');
  let browser;
  try{
    const launch={headless:true,args:['--allow-file-access-from-files','--force-color-profile=srgb','--mute-audio']};if(options.browser)launch.executablePath=path.resolve(options.browser);
    browser=await chromium.launch(launch);const browserVersion=browser.version();
    const rendererSha={};for(const filename of rendererFiles)rendererSha[path.basename(filename)]=await hashFile(filename);
    const sourceSha=await hashFile(sourcePath);
    const fingerprint=digest(stable({source_sha256:sourceSha,job:config,style,renderer:rendererSha,browser_version:browserVersion}));
    let manifest;
    if(options.resume){manifest=await readJson(manifestPath);if(manifest.kind!=='simba-moving-frame-progress'||manifest.fingerprint!==fingerprint)throw new Error('resume refused: job, source, style, renderer or browser changed');}
    else manifest={kind:'simba-moving-frame-progress',version:1,fingerprint,source_sha256:sourceSha,job:config,style,renderer_sha256:rendererSha,browser_version:browserVersion,frame_count:frameCount,fps:config.fps,duration:config.duration,frames:{},full_video_ready:false};
    await atomicWrite(manifestPath,`${JSON.stringify(manifest,null,2)}\n`);

    const page=await browser.newPage({viewport:{width:style.frame.width,height:style.frame.height},deviceScaleFactor:1});
    const templatePath=path.join(here,'moving-frame.html'),corePath=path.join(here,'moving-frame-core.mjs');
    const allowed=new Set([templatePath,corePath,sourcePath].map(filename=>pathToFileURL(filename).href));
    await page.route('**/*',async route=>{const requestURL=new URL(route.request().url()).href;if(allowed.has(requestURL))await route.continue();else await route.abort('blockedbyclient');});
    await page.goto(pathToFileURL(templatePath).href,{waitUntil:'load'});
    await page.evaluate(async ({job:localJob,style:localStyle,mediaURL})=>window.initialize(localJob,localStyle,mediaURL),{job:config,style,mediaURL:pathToFileURL(sourcePath).href});

    let renderedCount=0,reusedCount=0;
    for(const index of indices){
      const filename=frameName(index),destination=path.join(out,filename),entry=manifest.frames[String(index)];
      if(await validFrame(out,index,entry)){reusedCount++;}
      else{
        const state=await page.evaluate(async time=>{await window.prepare(time);return window.render(time);},index/config.fps);
        const encoded=await page.evaluate(()=>document.querySelector('#film').toDataURL('image/png').split(',',2)[1]);
        const png=Buffer.from(encoded,'base64');if(!pngComplete(png))throw new Error(`browser returned incomplete PNG for frame ${index}`);
        await atomicWrite(destination,png);manifest.frames[String(index)]={file:filename,sha256:digest(png),size:png.length,time:index/config.fps,state};renderedCount++;
      }
      manifest.full_video_ready=await fullReady(out,manifest,frameCount);
      await atomicWrite(manifestPath,`${JSON.stringify(manifest,null,2)}\n`);
      console.error(`FRAME ${index+1}/${frameCount}`);
    }
    manifest.full_video_ready=await fullReady(out,manifest,frameCount);await atomicWrite(manifestPath,`${JSON.stringify(manifest,null,2)}\n`);
    process.stdout.write(`${JSON.stringify({status:'completed',verified:true,dry_run:false,frame_count:frameCount,requested_frames:indices,rendered_count:renderedCount,reused_count:reusedCount,full_video_ready:manifest.full_video_ready,manifest:manifestPath,generation:{paid_calls:0,network_calls:0,renders:renderedCount}})}\n`);
  }finally{if(browser)await browser.close();}
}

if(process.argv[1]&&path.resolve(process.argv[1])===fileURLToPath(import.meta.url))main().catch(error=>{console.error(error?.stack??String(error));process.exitCode=1;});
