// Visual prediction only. The server owns movement, collisions, lives and victory.
export const SHIP_SPEED=182;
export const MAX_PREDICTION_MS=1500;
const clamp=x=>Math.max(12,Math.min(308,x));

export class ShipPrediction{
 constructor(){this.reset(160,0);}
 reset(x,now){
  this.x=x;this.at=now;this.confirmed=now;this.axis=0;this.correction=0;
  this.history=[{at:now,axis:0}];
 }
 position(now){
  const until=Math.min(now,this.confirmed+MAX_PREDICTION_MS);
  const dt=Math.max(0,until-this.at)/1000;
  if(dt){
   const part=this.correction*(1-Math.exp(-dt/.1));
   this.x=clamp(this.x+this.axis*SHIP_SPEED*dt+part);this.correction-=part;
  }
  this.at=now;return this.x;
 }
 input(axis,now){
  this.position(now);
  if(axis===this.axis)return;
  this.axis=axis;this.history.push({at:now,axis});
  if(this.history.length>64)this.history.splice(0,this.history.length-64);
 }
 reconcile(x,sentAt,now){
  this.position(now);this.confirmed=now;
  if(!Number.isFinite(sentAt))return;
  let axis=0,at=Math.max(sentAt,now-MAX_PREDICTION_MS),target=x;
  for(const entry of this.history){
   if(entry.at<=at){axis=entry.axis;continue;}
   if(entry.at>now)break;
   target=clamp(target+axis*SHIP_SPEED*(entry.at-at)/1000);
   at=entry.at;axis=entry.axis;
  }
  target=clamp(target+axis*SHIP_SPEED*(now-at)/1000);
  this.correction=target-this.x;
  // Retain one predecessor so replay knows which key was held at the ACK.
  const first=this.history.findIndex(entry=>entry.at>sentAt);
  if(first>1)this.history.splice(0,first-1);
 }
}

export function fleetOffset(state,age){
 const offset=(state.fleetVx||0)*Math.min(.3,Math.max(0,age));
 if(!state.aliens.length)return 0;
 const left=Math.min(...state.aliens.map(a=>a[1])),right=Math.max(...state.aliens.map(a=>a[1]));
 return Math.max(17-left,Math.min(303-right,offset));
}
