export const DEFAULT_STYLE = Object.freeze({
  frame: Object.freeze({width:1080,height:1920}),
  window: Object.freeze({x:110,y:848,width:860,height:620,radius:30,border_width:4,border_color:'#FFD747',border_opacity:.94}),
  motion: Object.freeze({amplitude_x:16,frequency_x:1.18,amplitude_y:10,frequency_y:.83}),
  background: Object.freeze({color:'#071b2b',blur:10,overscan:16,opacity:.76}),
  shadow: Object.freeze({opacity:.6,blur:32,offset_y:18}),
});

const CONFIG_KEYS=new Set(['schema_version','source','duration','fps','windows']);
const STYLE_KEYS={
  root:new Set(['frame','window','motion','background','shadow']),
  frame:new Set(['width','height']),
  window:new Set(['x','y','width','height','radius','border_width','border_color','border_opacity']),
  motion:new Set(['amplitude_x','frequency_x','amplitude_y','frequency_y']),
  background:new Set(['color','blur','overscan','opacity']),
  shadow:new Set(['opacity','blur','offset_y']),
};

function object(value,name){
  if(!value||typeof value!=='object'||Array.isArray(value))throw new TypeError(`${name} must be an object`);
  return value;
}
function exactKeys(value,allowed,name){
  const keys=Object.keys(value),missing=[...allowed].filter(key=>!keys.includes(key)),unknown=keys.filter(key=>!allowed.has(key));
  if(missing.length||unknown.length)throw new TypeError(`${name} fields differ: missing=${missing.join(',')} unknown=${unknown.join(',')}`);
}
function exactKeysWithOptional(value,required,optional,name){
  const keys=Object.keys(value),allowed=new Set([...required,...optional]),missing=[...required].filter(key=>!keys.includes(key)),unknown=keys.filter(key=>!allowed.has(key));
  if(missing.length||unknown.length)throw new TypeError(`${name} fields differ: missing=${missing.join(',')} unknown=${unknown.join(',')}`);
}
function number(value,name,{min=-Infinity,max=Infinity,integer=false}={}){
  if(typeof value!=='number'||!Number.isFinite(value)||value<min||value>max||(integer&&!Number.isInteger(value)))throw new TypeError(`${name} is invalid`);
  return value;
}
function opacity(value,name){return number(value,name,{min:0,max:1});}
function colour(value,name){
  if(typeof value!=='string'||!/^#[0-9a-f]{6}$/i.test(value))throw new TypeError(`${name} must be #RRGGBB`);
  return value;
}
function localSource(value){
  if(typeof value!=='string'||!value||value.includes('\0')||/^[a-z][a-z0-9+.-]*:/i.test(value)||value.startsWith('/')||value.startsWith('\\')||/^[a-z]:[\\/]/i.test(value)||value.startsWith('//'))throw new TypeError('source must be a relative local path');
  return value;
}
function pair(value,name){
  if(!Array.isArray(value)||value.length!==2)throw new TypeError(`${name} must contain two times`);
  return value.map((item,index)=>number(item,`${name}[${index}]`,{min:0}));
}
function anchor(value,name){
  if(!Array.isArray(value)||value.length!==2)throw new TypeError(`${name} must contain two coordinates`);
  return value.map((item,index)=>number(item,`${name}[${index}]`,{min:0,max:1}));
}
function validateStyle(input){
  const style=structuredClone(object(input,'style'));exactKeys(style,STYLE_KEYS.root,'style');
  for(const key of STYLE_KEYS.root){object(style[key],`style.${key}`);exactKeys(style[key],STYLE_KEYS[key],`style.${key}`);}
  const frame=style.frame,win=style.window,motion=style.motion,bg=style.background,shadow=style.shadow;
  number(frame.width,'style.frame.width',{min:1,integer:true});number(frame.height,'style.frame.height',{min:1,integer:true});
  for(const key of ['x','y','width','height','radius','border_width'])number(win[key],`style.window.${key}`,{min:0});
  colour(win.border_color,'style.window.border_color');opacity(win.border_opacity,'style.window.border_opacity');
  for(const key of ['amplitude_x','frequency_x','amplitude_y','frequency_y'])number(motion[key],`style.motion.${key}`);
  colour(bg.color,'style.background.color');number(bg.blur,'style.background.blur',{min:0});number(bg.overscan,'style.background.overscan',{min:0});opacity(bg.opacity,'style.background.opacity');
  opacity(shadow.opacity,'style.shadow.opacity');number(shadow.blur,'style.shadow.blur',{min:0});number(shadow.offset_y,'style.shadow.offset_y');
  if(win.width<=0||win.height<=0||win.radius>Math.min(win.width,win.height)/2||win.border_width>Math.min(win.width,win.height)/2)throw new RangeError('window dimensions, radius or border are invalid');
  if(win.x-Math.abs(motion.amplitude_x)<0||win.y-Math.abs(motion.amplitude_y)<0||win.x+win.width+Math.abs(motion.amplitude_x)>frame.width||win.y+win.height+Math.abs(motion.amplitude_y)>frame.height)throw new RangeError('moving window leaves the frame');
  return style;
}

export function validateConfig(input,style=DEFAULT_STYLE){
  validateStyle(style);
  const config=structuredClone(object(input,'config'));exactKeys(config,CONFIG_KEYS,'config');
  if(config.schema_version!==1||typeof config.schema_version==='boolean')throw new TypeError('schema_version must be 1');
  config.source=localSource(config.source);
  config.fps=number(config.fps,'fps',{min:1,max:60,integer:true});
  config.duration=number(config.duration,'duration',{min:1/config.fps,max:60});
  const frames=config.duration*config.fps;
  if(Math.abs(frames-Math.round(frames))>1e-7)throw new RangeError('duration must be an integer number of frames');
  if(!Array.isArray(config.windows)||config.windows.length===0)throw new TypeError('windows must be a non-empty array');
  let previousEnd=0;
  config.windows=config.windows.map((raw,index)=>{
    const item=structuredClone(object(raw,`windows[${index}]`));exactKeysWithOptional(item,new Set(['enter','exit','crop_y','crop_speed']),new Set(['zoom']),`windows[${index}]`);
    item.enter=pair(item.enter,`windows[${index}].enter`);item.exit=pair(item.exit,`windows[${index}].exit`);
    item.crop_y=number(item.crop_y,`windows[${index}].crop_y`,{min:0});item.crop_speed=number(item.crop_speed,`windows[${index}].crop_speed`);
    const [a,b]=item.enter,[c,d]=item.exit;
    if(!(a<b&&b<=c&&c<d&&d<=config.duration))throw new RangeError(`windows[${index}] times are invalid`);
    if('zoom' in item){
      item.zoom=structuredClone(object(item.zoom,`windows[${index}].zoom`));exactKeys(item.zoom,new Set(['enter','exit','scale','anchor']),`windows[${index}].zoom`);
      item.zoom.enter=pair(item.zoom.enter,`windows[${index}].zoom.enter`);item.zoom.exit=pair(item.zoom.exit,`windows[${index}].zoom.exit`);
      item.zoom.scale=number(item.zoom.scale,`windows[${index}].zoom.scale`,{min:1,max:2});item.zoom.anchor=anchor(item.zoom.anchor,`windows[${index}].zoom.anchor`);
      const [za,zb]=item.zoom.enter,[zc,zd]=item.zoom.exit;
      if(!(b<=za&&za<zb&&zb<=zc&&zc<zd&&zd<=c))throw new RangeError(`windows[${index}].zoom times are invalid`);
    }
    if(index>0&&a<previousEnd)throw new RangeError('windows must be ordered and nonoverlapping');
    previousEnd=d;return item;
  });
  return config;
}

function smooth(value){const x=Math.max(0,Math.min(1,value));return x*x*(3-2*x);}
function envelope(time,window){const [a,b]=window.enter,[c,d]=window.exit;return smooth((time-a)/(b-a))*(1-smooth((time-c)/(d-c)));}

export function frameState(time,config,style=DEFAULT_STYLE){
  if(typeof time!=='number'||!Number.isFinite(time))throw new TypeError('frame time must be finite');
  const checkedStyle=validateStyle(style),frame=checkedStyle.frame,win=checkedStyle.window,motion=checkedStyle.motion;
  let active=config.windows[0],amount=0;
  for(const candidate of config.windows){const value=envelope(time,candidate);if(value>amount){amount=value;active=candidate;}}
  const targetX=win.x+motion.amplitude_x*Math.sin(time*motion.frequency_x);
  const targetY=win.y+motion.amplitude_y*Math.sin(time*motion.frequency_y);
  const x=targetX*amount,y=targetY*amount;
  const width=frame.width+(win.width-frame.width)*amount,height=frame.height+(win.height-frame.height)*amount;
  const cropHeight=Math.min(frame.height,frame.width*height/width);
  const cropTarget=active.crop_y+active.crop_speed*(time-active.enter[0]);
  const cropY=Math.max(0,Math.min(frame.height-cropHeight,cropTarget*amount));
  if(!active.zoom)return {amount,rect:[x,y,width,height],crop:[0,cropY,frame.width,cropHeight]};
  const zoom=1+(active.zoom.scale-1)*envelope(time,active.zoom);
  const cropWidth=frame.width/zoom,zoomedHeight=cropHeight/zoom;
  const cropX=(frame.width-cropWidth)*active.zoom.anchor[0],zoomedY=cropY+(cropHeight-zoomedHeight)*active.zoom.anchor[1];
  return {amount,rect:[x,y,width,height],crop:[cropX,zoomedY,cropWidth,zoomedHeight]};
}
