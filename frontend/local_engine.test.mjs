import test from 'node:test';
import assert from 'node:assert/strict';
import {newLocalGame,stepLocal,replay,validActions} from './local_engine.mjs';

const frog={kind:'frog',difficulty:'easy',rows:3,lanes:[]};
const grants={0:123,1:456};

test('A frog must actually jump to the finish, with a cooldown and collision checks',()=>{
 assert.equal(replay(frog,grants,[],30).status,'playing');
 assert.equal(replay(frog,grants,[[1,'up'],[2,'up']],30).status,'playing');
 const legal=replay(frog,grants,[[1,'up'],[10,'up']],30);
 assert.equal(legal.status,'won');assert.equal(legal.tick,10);
 const blocked={...frog,lanes:[{row:1,phase:4,speed:0,kind:'car',count:1}]};
 assert.equal(replay(blocked,grants,[[1,'up'],[10,'up']],30).status,'lost');
});

test('Invaders victory requires a server-reproducible shot and collision',()=>{
 const config={kind:'invaders',difficulty:'easy',direction:1,aliens:[[0,160,318]]};
 assert.equal(replay(config,grants,[],5).status,'playing');
 const result=replay(config,grants,[[1,0,true]],5);
 assert.equal(result.status,'won');assert.equal(result.lives,3);
 const far={...config,aliens:[[0,40,318]]};
 assert.notEqual(replay(far,grants,[[1,0,true]],5).status,'won');
});

test('Terminal state is immutable; absent future grants stop simulation instead of inventing events',()=>{
 const state=newLocalGame(frog);
 for(let i=0;i<60;i++)assert.equal(stepLocal(state,{0:123},null),true);
 const before=JSON.stringify(state);assert.equal(stepLocal(state,{0:123},null),false);
 assert.equal(JSON.stringify(state),before);
 assert.throws(()=>replay(frog,{0:123},[],61),/missing server event/);
 const won=newLocalGame({kind:'frog',difficulty:'easy',rows:2,lanes:[]});
 stepLocal(won,grants,[1,'up']);const terminal=JSON.stringify(won);
 stepLocal(won,grants,null);assert.equal(JSON.stringify(won),terminal);
});

test('No teleports, malformed controls, duplicate timestamps, backward time or unbounded replay',()=>{
 for(const actions of [[[1,99,true]],[[1,0,1]],[[1,0,true],[1,1,false]],[[0,0,false]],[[1.5,0,true]]]){
  assert.throws(()=>validActions('invaders',actions,0,10));
 }
 assert.throws(()=>validActions('frog',[[1,'won']],0,10));
 assert.throws(()=>replay(frog,grants,[],3601));
 assert.throws(()=>replay(frog,grants,[],NaN));
});

test('Fixed input log reconstructs the same complete result independently of frame batching',()=>{
 const config={kind:'invaders',difficulty:'hard',direction:-1,
  aliens:Array.from({length:18},(_,i)=>[i,80+i%6*32,49+Math.floor(i/6)*25])};
 const seeds=Object.fromEntries(Array.from({length:40},(_,i)=>[i,(i*9876543+123)>>>0]));
 const actions=Array.from({length:30},(_,i)=>[1+i*30,i%3-1,i%4!==0]);
 const live=newLocalGame(config);let index=0;
 while(live.tick<900&&live.status==='playing')stepLocal(live,seeds,actions[index]?.[0]===live.tick+1?actions[index++]:null);
 const verified=replay(config,seeds,actions,900);
 assert.equal(verified.status,live.status);assert.equal(verified.tick,live.tick);assert.equal(verified.lives,live.lives);
});
