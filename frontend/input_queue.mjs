// One manually supplied pulse survives a cooldown or a full transport window.
// Continuous controls use the transport's latest-held-state buffer instead.
export class PulseInputQueue {
 constructor(interval){this.interval=interval;this.clear();}
 clear(){this.pending=null;this.lastSent=-Infinity;}
 offer(intent){if(this.pending!==null)return false;this.pending=intent;return true;}
 get queued(){return this.pending!==null;}
 delay(now){return this.queued?Math.max(0,this.interval-(now-this.lastSent)):null;}
 flush(now,send){
  if(!this.queued||this.delay(now)>0)return null;
  const result=send(this.pending);
  if(result===null)return null;
  this.pending=null;this.lastSent=now;
  return result;
 }
}
