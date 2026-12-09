export const MAX_PENDING_HOPS = 2;
export const MAX_PENDING_CONTROLS = 8;
export const CONTROL_INTERVAL_MS = 125;

// Reconstruct only server-confirmed snapshots. A gap requires a fresh resume.
export class StateSnapshots {
 constructor(){this.reset();}
 reset(){this.state=null;this.revision=null;}
 read(event){
  if(event.state){
   this.state=event.state;this.revision=event.revision??null;
  }else{
   if(!this.state||!Number.isInteger(event.revision)||event.base!==this.revision||event.revision!==this.revision+1||!event.patch||!Array.isArray(event.removed))throw new Error('Invalid state baseline');
   this.state={...this.state,...event.patch};
   for(const key of event.removed)delete this.state[key];
   this.revision=event.revision;
  }
  return this.state;
 }
}

export class HopBuffer {
 constructor(limit=MAX_PENDING_HOPS){this.limit=limit;this.reset(0);}
 reset(seq){this.next=seq;this.pending=[];this.acknowledgedAt=null;}
 acknowledge(seq,now){
  let rtt=0;
  this.pending=this.pending.filter(hop=>{
   if(hop.seq>=seq)return true;
   rtt=now-hop.sent;
   this.acknowledgedAt=hop.sent;
   return false;
  });
  this.next=Math.max(this.next,seq);
  return rtt;
 }
 take(now){
  if(this.pending.length>=this.limit)return null;
  const hop={seq:this.next++,sent:now};
  this.pending.push(hop);
  return hop.seq;
 }
 get size(){return this.pending.length;}
}

export function liveGame({url,authentication,giveaway,difficulty,gameType,onState,onInterrupted,onError,onFallback}){
 let continuous=gameType==='invaders';
 const buffer=new HopBuffer(continuous?MAX_PENDING_CONTROLS:MAX_PENDING_HOPS);
 const snapshots=new StateSnapshots();
 let socket,handshake,retry,responseTimer,connected=false,ready=false,stopped=false,syncSent=null;
 let controlTimer=null,latestControl=null,controlTokens=2,controlTokenTime=0;
 let failures=0,settleStart;
 const now=()=>performance.now();
 const send=message=>socket.send(JSON.stringify(message));
 const waitForState=()=>{responseTimer??=setTimeout(()=>socket.close(),8000);};
 const clearWait=()=>{clearTimeout(responseTimer);responseTimer=null;};
 const resolveStart=value=>{settleStart?.(value);settleStart=null;};

 function connect(action){
  let candidate;
  try{candidate=new WebSocket(url);}
  catch{
   if(!connected)resolveStart(false);else retryConnection();
   return;
  }
  socket=candidate;ready=false;snapshots.reset();
  handshake=setTimeout(()=>candidate.close(),1800);
  candidate.onopen=()=>{if(candidate===socket&&!stopped)send({action:'hello',...authentication,stateProtocol:'delta-v1'});};
  candidate.onmessage=({data})=>{
   if(candidate!==socket||stopped)return;
   const event=JSON.parse(data);
   if(event.type==='ready'){
    clearTimeout(handshake);connected=true;
    resolveStart(true);
    send({action,giveaway,...(action==='start'&&difficulty!==undefined?{difficulty}:{}),
     ...(action==='start'&&gameType!==undefined?{game:gameType}:{})});
    waitForState();
    return;
   }
   if(event.type==='error'){
    ready=false;
    if(event.status===429||event.status>=500){candidate.close();return;}
    close();onError(event.message);
    return;
   }
   if(event.type!=='state')return;
   clearWait();
   let state;
   try{state=snapshots.read(event);}catch{candidate.close(1002);return;}
   const time=now();
   if(state.inputMode){
    continuous=state.inputMode==='held';
    buffer.limit=continuous?MAX_PENDING_CONTROLS:MAX_PENDING_HOPS;
   }
   if(event.action==='start'&&state.transport==='http'){
    close();onFallback();return;
   }
   let latency=0;
   if(event.action==='move')latency=buffer.acknowledge(state.seq,time);
   const acknowledgedAt=event.action==='move'?buffer.acknowledgedAt:null;
   if(event.action==='sync'){latency=syncSent===null?0:time-syncSent;syncSent=null;}
   if(event.action==='start'||event.action==='resume'||state.status!=='playing'){
    buffer.reset(state.seq);
   }
   if(buffer.size||syncSent!==null)waitForState();
   ready=true;failures=0;
   onState(state,latency,event.action,buffer.size,{sentAt:acknowledgedAt});
   if(continuous&&state.status==='playing')flushControl();
   if(state.status!=='playing'&&state.registration!=='pending')close();
  };
  candidate.onclose=()=>{
   if(candidate!==socket||stopped)return;
   clearTimeout(handshake);clearWait();ready=false;syncSent=null;buffer.reset(0);
   clearTimeout(controlTimer);controlTimer=null;latestControl=null;
   if(!connected){resolveStart(false);return;}
   retryConnection();
  };
 }

 function retryConnection(){
  if(stopped)return;
  onInterrupted();
  retry=setTimeout(()=>connect('resume'),Math.min(2000,250*2**Math.min(failures++,3)));
 }

 function close(){
  if(stopped)return;
  stopped=true;ready=false;
  clearTimeout(handshake);clearTimeout(retry);clearWait();
  clearTimeout(controlTimer);controlTimer=null;latestControl=null;
  resolveStart(false);
  socket?.close();
 }

 function move(intent){
  if(!ready||socket.readyState!==WebSocket.OPEN||socket.bufferedAmount>1024)return null;
  const seq=buffer.take(now());
  if(seq===null)return null;
  send({action:'move',seq,...intent});waitForState();
  return buffer.size;
 }
 function flushControl(){
  if(!latestControl||!ready||stopped||controlTimer!==null)return;
  const time=now();
  controlTokens=Math.min(2,controlTokens+(time-controlTokenTime)/CONTROL_INTERVAL_MS);controlTokenTime=time;
  // A short press and its release may travel immediately, without raising the sustained rate.
  if(controlTokens<1){controlTimer=setTimeout(()=>{controlTimer=null;flushControl();},Math.ceil((1-controlTokens)*CONTROL_INTERVAL_MS));return;}
  if(move(latestControl)!==null){controlTokens--;latestControl=null;}
 }
 return {
  start:()=>new Promise(resolve=>{
   if(stopped){resolve(false);return;}
   settleStart=resolve;connect('start');
  }),
  jump:()=>move({}),
  input(intent){
   if(!continuous)return move(intent);
   latestControl={...intent};flushControl();
  },
  control(axis,fire){
   if(!continuous)return move({axis,fire});
   // Keep the most recent held buttons. A release must survive a full send window.
   latestControl={axis,fire};flushControl();
  },
  sync(){
   if(!ready||buffer.size||syncSent!==null||socket.readyState!==WebSocket.OPEN)return;
   syncSent=now();send({action:'sync'});waitForState();
  },
  close,
 };
}
