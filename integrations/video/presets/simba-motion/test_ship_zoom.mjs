import {test} from 'node:test';
import assert from 'node:assert/strict';
import {validateConfig,frameState} from './moving-frame-core.mjs';

function legacyConfig(){
  return {schema_version:1,source:'clean-montage.mp4',duration:346/24,fps:24,windows:[
    {enter:[.65,1.5],exit:[4.65,5.5],crop_y:500,crop_speed:0},
    {enter:[8,8.85],exit:[11.7,12.55],crop_y:688.5416666666666,crop_speed:25},
  ]};
}

function zoomConfig(){
  const config=legacyConfig();
  config.windows[0].zoom={enter:[1.6,3.3],exit:[3.95,4.65],scale:1.18,anchor:[.72,.52]};
  config.windows[1].zoom={enter:[8.95,10.65],exit:[11,11.7],scale:1.18,anchor:[.72,.52]};
  return config;
}

function near(actual,expected,tolerance=1e-7){
  assert.equal(actual.length,expected.length);
  actual.forEach((value,index)=>assert.ok(Math.abs(value-expected[index])<tolerance,`${value} != ${expected[index]}`));
}

test('reference ship zoom reaches the demonstrated maximum on both windows',()=>{
  const config=validateConfig(zoomConfig());
  near(frameState(3.5,config).crop,[118.61694915254233,561.7605045329128,915.2542372881356,659.8344501379582]);
  near(frameState(11,config).crop,[118.61694915254233,825.3021711995794,915.2542372881356,659.8344501379582]);
});

test('zoom uses smooth entrance and return with exact unzoomed boundaries',()=>{
  const config=validateConfig(zoomConfig());
  near(frameState(1.6,config).crop,[0,500,1080,778.6046511627907]);
  near(frameState(2.45,config).crop,[64.20550458715601,533.4299978664391,990.8256880733944,714.3161937273309]);
  near(frameState(3.3,config).crop,[118.61694915254233,561.7605045329128,915.2542372881356,659.8344501379582]);
  near(frameState(3.95,config).crop,[118.61694915254233,561.7605045329128,915.2542372881356,659.8344501379582]);
  near(frameState(4.3,config).crop,[64.20550458715601,533.4299978664391,990.8256880733944,714.3161937273309]);
  near(frameState(4.65,config).crop,[0,500,1080,778.6046511627907]);
});

test('zoom supports new local sources timings anchors and remains normalized without mutation',()=>{
  const input={schema_version:1,source:'ships/another-clean-source.mp4',duration:12,fps:24,windows:[{
    enter:[2,3],exit:[8,9],crop_y:300,crop_speed:10,
    zoom:{enter:[3.2,4.2],exit:[6.2,7.2],scale:1.5,anchor:[0,1]},
  }]};
  const before=structuredClone(input),normalized=validateConfig(input),again=validateConfig(normalized);
  assert.deepEqual(input,before);
  assert.deepEqual(again,normalized);
  assert.equal(normalized.source,'ships/another-clean-source.mp4');
  near(frameState(5,normalized).crop,[0,589.5348837209302,720,519.0697674418604]);
});

test('zoom rejects malformed fields nonfinite values bad ordering and times outside the full window hold',()=>{
  const invalidZooms=[
    null,
    {enter:[1.6,3.3],exit:[3.95,4.65],scale:1.18},
    {enter:[1.6,3.3],exit:[3.95,4.65],scale:1.18,anchor:[.72,.52],extra:true},
    {enter:'1.6,3.3',exit:[3.95,4.65],scale:1.18,anchor:[.72,.52]},
    {enter:[1.6,3.3],exit:[3.95,4.65],scale:NaN,anchor:[.72,.52]},
    {enter:[1.6,3.3],exit:[3.95,4.65],scale:Infinity,anchor:[.72,.52]},
    {enter:[1.6,3.3],exit:[3.95,4.65],scale:true,anchor:[.72,.52]},
    {enter:[1.6,3.3],exit:[3.95,4.65],scale:.99,anchor:[.72,.52]},
    {enter:[1.6,3.3],exit:[3.95,4.65],scale:2.01,anchor:[.72,.52]},
    {enter:[1.6,3.3],exit:[3.95,4.65],scale:1.18,anchor:[.72]},
    {enter:[1.6,3.3],exit:[3.95,4.65],scale:1.18,anchor:[-.01,.52]},
    {enter:[1.6,3.3],exit:[3.95,4.65],scale:1.18,anchor:[.72,Infinity]},
    {enter:[1.6,3.3],exit:[3.95,4.65],scale:1.18,anchor:[.72,true]},
    {enter:[3.3,1.6],exit:[3.95,4.65],scale:1.18,anchor:[.72,.52]},
    {enter:[1.6,4],exit:[3.95,4.65],scale:1.18,anchor:[.72,.52]},
    {enter:[1.6,3.3],exit:[4.65,3.95],scale:1.18,anchor:[.72,.52]},
    {enter:[1.49,3.3],exit:[3.95,4.65],scale:1.18,anchor:[.72,.52]},
    {enter:[1.6,3.3],exit:[3.95,4.66],scale:1.18,anchor:[.72,.52]},
  ];
  for(const zoom of invalidZooms){
    const config=legacyConfig();config.windows[0].zoom=zoom;
    assert.throws(()=>validateConfig(config),`accepted ${JSON.stringify(zoom)}`);
  }
});

test('zoom crop preserves the visible aspect ratio and stays inside every sampled source frame',()=>{
  const config=validateConfig(zoomConfig());
  for(let frame=0;frame<=346;frame++){
    const {rect,crop}=frameState(Math.min(frame/24,config.duration),config);
    const [x,y,width,height]=crop;
    assert.ok(x>=0&&y>=0&&width>0&&height>0);
    assert.ok(x+width<=1080+1e-9&&y+height<=1920+1e-9);
    assert.ok(Math.abs(width/height-rect[2]/rect[3])<1e-9);
  }
});

test('legacy jobs without zoom retain exact geometry crop and normalized shape',()=>{
  const input=legacyConfig(),normalized=validateConfig(input);
  assert.deepEqual(normalized,input);
  near(frameState(3.5,normalized).rect,[96.6375832674385,850.3439156800612,860,620]);
  near(frameState(3.5,normalized).crop,[0,500,1080,778.6046511627907]);
  near(frameState(11,normalized).crop,[0,763.5416666666666,1080,778.6046511627907]);
});
