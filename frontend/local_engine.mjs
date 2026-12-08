// Canonical deterministic simulation, used by the browser and the server verifier.
export const RATE=30,CHUNK=60,HORIZON=240,MAX_TICKS=3600;
export const FROG_HOP_TICKS=5;
export const clone=value=>JSON.parse(JSON.stringify(value));
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
const mod=(x,n)=>(x%n+n)%n;
function random(seed,salt){let x=(seed^Math.imul(salt,0x9e3779b1))>>>0;x^=x<<13;x^=x>>>17;x^=x<<5;return x>>>0;}
export function newLocalGame(config){
 const g={kind:config.kind,difficulty:config.difficulty,status:'playing',tick:0};
 if(g.kind==='frog')return Object.assign(g,{x:3,y:config.y||0,rows:config.rows,
  lanes:clone(config.lanes),lastHop:-1000,checkpointReached:false,checkpointRow:config.checkpointRow});
 if(g.kind!=='invaders')throw Error('unknown game');
 return Object.assign(g,{ship:160,shipY:342,shipSpeed:182,lives:3,aliens:clone(config.aliens),
  initial:config.aliens.length,direction:config.direction,shots:[],axis:0,fire:false,
  nextFire:0,nextEnemy:g.difficulty==='hard'?55:105,protectedUntil:0});
}
function frogCollision(g,row){
 for(const lane of g.lanes){
  if(lane.row!==row)continue;
  const length=lane.trackLength||9,spacing=length/(lane.count||1),margin=lane.kind==='mower'?.65:.88;
  let distance=Math.abs(mod(lane.phase,spacing)-mod(g.x+1,spacing));distance=Math.min(distance,spacing-distance);
  if(distance<margin)return true;
  if(!lane.laser)continue;
  const l=lane.laser,sign=Math.sign(lane.speed);
  for(let car=0;car<(lane.count||1);car++){
   const phase=mod(g.tick/RATE+l.offset+car*.4,l.period);
   if(phase<l.warning||phase>=l.warning+l.duration)continue;
   const x=mod(lane.phase+spacing*car,length)-1,a=x+sign*.65,b=x+sign*(.65+l.length);
   if(g.x>Math.min(a,b)-.25&&g.x<Math.max(a,b)+.25)return true;
  }
 }
 return false;
}
function stepFrog(g,seed,action){
 // The next two-second speed variation is supplied by the server, not preloaded for the whole run.
 const factor=.94+(random(seed,1)%13)/100;
 for(const lane of g.lanes)lane.phase=mod(lane.phase+lane.speed*factor/RATE,lane.trackLength||9);
 if(frogCollision(g,g.y)){g.status='lost';return;}
 if(action&&g.tick-g.lastHop>=FROG_HOP_TICKS){
  g.lastHop=g.tick;g.y=Math.min(g.rows-1,g.y+1);
  if(frogCollision(g,g.y))g.status='lost';
  else if(g.y===g.rows-1)g.status='won';
  else if(g.y===g.checkpointRow)g.checkpointReached=true;
 }
}
const overlap=(ax,ay,aw,ah,bx,by,bw,bh)=>Math.abs(ax-bx)<=aw+bw&&Math.abs(ay-by)<=ah+bh;
function stepInvaders(g,seed,action){
 const hard=g.difficulty==='hard';
 if(action){g.axis=action[1];g.fire=action[2];}
 g.ship=clamp(g.ship+g.axis*182/RATE,12,308);
 if(g.fire&&g.tick>=g.nextFire){g.shots.push([g.ship,332,-1]);g.nextFire=g.tick+(hard?9:7);}
 const speed=(hard?48:29)+(g.initial-g.aliens.length)*(hard?2.6:1.8),dx=g.direction*speed/RATE;
 if(Math.min(...g.aliens.map(a=>a[1]))+dx<17||Math.max(...g.aliens.map(a=>a[1]))+dx>303){
  g.direction*=-1;for(const alien of g.aliens)alien[2]+=hard?22:16;
 }else for(const alien of g.aliens)alien[1]+=dx;
 if(g.tick>=g.nextEnemy){
  const front=new Map();for(const a of g.aliens)front.set(a[0]%(hard?6:5),a);
  const choices=[...front.values()],alien=choices[random(seed,g.tick)%choices.length];
  g.shots.push([alien[1],alien[2]+7,1]);g.nextEnemy=g.tick+(hard?17:32)+random(seed,g.tick+17)%14;
 }
 const shots=[];
 for(const [x,y,d] of g.shots){
  const next=y+d*(d<0?330:hard?202:132)/RATE,mid=(y+next)/2,half=Math.abs(next-y)/2+2;
  if(d<0){const target=[...g.aliens].reverse().find(a=>overlap(x,mid,2,half,a[1],a[2],9,7));
   if(target){g.aliens.splice(g.aliens.indexOf(target),1);continue;}
  }else if(overlap(x,mid,2,half,g.ship,342,10,5)){
   if(g.tick>=g.protectedUntil){g.lives--;g.protectedUntil=g.tick+RATE;}continue;
  }
  if(next>-8&&next<376)shots.push([x,next,d]);
 }
 g.shots=shots;g.protected=g.tick<g.protectedUntil;
 if(g.lives<=0||g.aliens.some(a=>a[2]>=320))g.status='lost';
 else if(!g.aliens.length)g.status='won';
}
export function stepLocal(g,grants,action){
 if(g.status!=='playing')return true;
 const next=g.tick+1,seed=grants[Math.floor((next-1)/CHUNK)];
 if(!Number.isInteger(seed))return false;
 g.tick=next;
 if(g.kind==='frog')stepFrog(g,seed,action);else stepInvaders(g,seed,action);
 if(g.status==='playing'&&g.tick>=(g.kind==='invaders'?2400:MAX_TICKS))g.status='expired';
 return true;
}
export function validActions(kind,actions,after,until){
 if(!Array.isArray(actions)||actions.length>2048)throw Error('invalid actions');
 let previous=after;
 for(const action of actions){
  if(!Array.isArray(action)||!Number.isInteger(action[0])||action[0]<=previous||action[0]>until)throw Error('invalid action time');
  if(kind==='frog'?(action.length!==2||action[1]!=='up'):
   (action.length!==3||!Number.isInteger(action[1])||Math.abs(action[1])>1||typeof action[2]!=='boolean'))throw Error('invalid action');
  previous=action[0];
 }
}
export function replay(config,grants,actions,until){
 if(!Number.isInteger(until)||until<0||until>MAX_TICKS)throw Error('invalid tick');
 validActions(config.kind,actions,0,until);
 const g=newLocalGame(config);let index=0;
 while(g.tick<until&&g.status==='playing'){
  const action=actions[index]?.[0]===g.tick+1?actions[index++]:null;
  if(!stepLocal(g,grants,action))throw Error('missing server event');
 }
 return {status:g.status,tick:g.tick,lives:g.lives,y:g.y,checkpointReached:g.checkpointReached};
}
