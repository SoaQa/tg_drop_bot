import test from 'node:test';
import assert from 'node:assert/strict';
import {StateSnapshots,liveGame} from './live_game.mjs';

test('Both game snapshots reconstruct from confirmed patches without changing previous frames',()=>{
 for(const game of ['frog','invaders']){
  const snapshots=new StateSnapshots();
  const first=snapshots.read({revision:1,state:{game,seq:0,status:'playing',lanes:[[1,2]],optional:true}});
  const second=snapshots.read({revision:2,base:1,patch:{seq:1},removed:['optional']});
  assert.equal(first.seq,0);assert(first.optional);
  assert.deepEqual(second,{game,seq:1,status:'playing',lanes:[[1,2]]});
  assert.throws(()=>snapshots.read({revision:4,base:3,patch:{seq:4},removed:[]}));
  snapshots.reset();
  assert.throws(()=>snapshots.read({revision:3,base:2,patch:{seq:2},removed:[]}));
  assert.deepEqual(snapshots.read({state:{seq:5,status:'won'}}),{seq:5,status:'won'});
 }
});

test('Future games inherit held-control buffering from the server input profile',async(t)=>{
 const sockets=[];
 class Socket{
  static OPEN=1;readyState=1;bufferedAmount=0;sent=[];
  constructor(){sockets.push(this);}
  send(raw){this.sent.push(JSON.parse(raw));}
  receive(value){this.onmessage({data:JSON.stringify(value)});}
  close(){this.readyState=3;this.onclose?.();}
 }
 const previous=globalThis.WebSocket;globalThis.WebSocket=Socket;
 const seen=[];
 const live=liveGame({url:'ws://fixture',authentication:{},giveaway:0,gameType:'future-game',
  onState:s=>seen.push(s),onInterrupted(){},onError:assert.fail});
 t.after(()=>{live.close();globalThis.WebSocket=previous;});
 const started=live.start(),socket=sockets[0];socket.onopen();socket.receive({type:'ready'});await started;
 assert.equal(socket.sent[0].stateProtocol,'delta-v1');
 socket.receive({type:'state',action:'start',revision:1,state:{seq:0,status:'playing',inputMode:'held'}});
 live.control(1,true);live.control(0,false);
 assert.deepEqual(socket.sent.slice(-2).map(s=>s.axis),[1,0]);
 socket.receive({type:'state',action:'move',revision:2,base:1,patch:{seq:1},removed:[]});
 assert.deepEqual(seen.at(-1),{seq:1,status:'playing',inputMode:'held'});
});
