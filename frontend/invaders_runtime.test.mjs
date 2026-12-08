import test from 'node:test';
import assert from 'node:assert/strict';
import {ShipPrediction,fleetOffset,MAX_PREDICTION_MS} from './invaders_runtime.mjs';
import {HopBuffer,MAX_PENDING_CONTROLS,liveGame} from './live_game.mjs';

test('Ship reacts before a delayed response and does not get pulled to a stale snapshot each frame',()=>{
 const ship=new ShipPrediction();ship.reset(160,0);ship.input(1,0);
 for(let now=16;now<=496;now+=16)ship.position(now);
 assert.ok(ship.x>248&&ship.x<252);
 ship.input(0,500);const stopped=ship.position(800);
 assert.ok(Math.abs(stopped-251)<.01);
 // The first acknowledgement contains the position before the accepted press.
 ship.reconcile(160,0,800);
 assert.ok(Math.abs(ship.position(1000)-251)<.01);
});

test('Prediction replays turns, smooths corrections only from new ACKs and bounds memory and disconnect drift',()=>{
 const ship=new ShipPrediction();ship.reset(160,0);ship.input(1,0);ship.input(-1,200);ship.input(0,400);
 ship.reconcile(160,0,800);assert.ok(Math.abs(ship.position(900)-160)<.01);
 ship.reconcile(150,0,900);assert.ok(ship.position(920)>150&&ship.x<160);
 for(let i=1;i<200;i++)ship.input(i%2?1:-1,1000+i);
 assert.ok(ship.history.length<=64);
 ship.reset(160,0);ship.input(1,0);
 const limit=ship.position(MAX_PREDICTION_MS),later=ship.position(10_000);
 assert.equal(later,limit);assert.ok(limit<=308);
});

test('Continuous controls have their own bounded window; Frogger keeps its two-command limit',()=>{
 const frog=new HopBuffer(),invaders=new HopBuffer(MAX_PENDING_CONTROLS);
 for(let i=0;i<8;i++)assert.equal(invaders.take(i*125),i);
 assert.equal(invaders.take(1100),null);
 invaders.acknowledge(1,900);assert.equal(invaders.acknowledgedAt,0);
 assert.equal(invaders.take(1101),8);
 frog.take(0);frog.take(10);assert.equal(frog.take(20),null);
});

test('Fleet extrapolation remains inside arena and does not reveal future enemy shots',()=>{
 assert.ok(Math.abs(fleetOffset({fleetVx:29,aliens:[[0,100,50]]},.1)-2.9)<1e-10);
 assert.equal(fleetOffset({fleetVx:50,aliens:[[0,300,50]]},10),3);
 assert.equal(fleetOffset({fleetVx:-50,aliens:[[0,20,50]]},10),-3);
});

test('A release survives a full control window, is rate bounded, and is not replayed after reconnect',async(t)=>{
 let clock=0;const sockets=[];
 t.mock.method(performance,'now',()=>clock);
 t.mock.timers.enable({apis:['setTimeout']});
 const tick=ms=>{clock+=ms;t.mock.timers.tick(ms);};
 class Socket{
  static OPEN=1;readyState=1;bufferedAmount=0;sent=[];
  constructor(){sockets.push(this);}
  send(raw){this.sent.push(JSON.parse(raw));}
  receive(value){this.onmessage({data:JSON.stringify(value)});}
  close(){this.readyState=3;this.onclose?.();}
 }
 const previous=globalThis.WebSocket;globalThis.WebSocket=Socket;
 const live=liveGame({url:'ws://fixture',authentication:{},giveaway:0,gameType:'invaders',
  onState(){},onInterrupted(){},onError:assert.fail});
 t.after(()=>{live.close();globalThis.WebSocket=previous;});
 const started=live.start(),first=sockets[0];first.onopen();first.receive({type:'ready'});await started;
 first.receive({type:'state',action:'start',state:{seq:0,status:'playing'}});
 live.control(1,true);tick(40);live.control(0,false);
 assert.deepEqual(first.sent.slice(-2).map(frame=>frame.axis),[1,0]);
 first.receive({type:'state',action:'move',state:{seq:2,status:'playing'}});tick(250);
 for(let i=0;i<8;i++){live.control(i%2?-1:1,true);tick(125);}
 assert.equal(first.sent.filter(frame=>frame.action==='move').length,10);
 live.control(0,false);
 first.receive({type:'state',action:'move',state:{seq:3,status:'playing'}});
 assert.deepEqual(first.sent.at(-1),{action:'move',seq:10,axis:0,fire:false});
 live.control(1,true);live.control(0,false);tick(124);
 assert.equal(first.sent.at(-1).seq,10);
 first.close();tick(250);
 const second=sockets[1];second.onopen();second.receive({type:'ready'});
 second.receive({type:'state',action:'resume',state:{seq:11,status:'playing'}});
 tick(250);
 assert.deepEqual(second.sent.map(frame=>frame.action),['hello','resume']);
});
