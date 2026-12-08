import test from 'node:test';
import assert from 'node:assert/strict';
import {createGameProof} from './game_proof_client.mjs';

const challenge={parameters:{algorithm:'ARGON2ID',memoryCost:16384},signature:'synthetic'};
const solution={counter:2,derivedKey:'ab'.repeat(32),time:25};
class WorkerFixture{
 terminated=0;messages=[];
 postMessage(value){this.messages.push(value);}
 terminate(){this.terminated++;}
 complete(){this.onmessage?.({data:{type:'solution',solution}});}
}
function prepare(options={}){
 const worker=new WorkerFixture(),controller=new AbortController();
 const task=createGameProof(challenge,{signal:controller.signal,url:'proof-worker.js',createWorker:()=>worker,...options});
 return {worker,controller,task};
}

test('A successful background proof releases its worker and retains the solution for finish',async()=>{
 const {worker,task}=prepare();
 assert.deepEqual(worker.messages,[{type:'solve',challenge}]);
 assert.equal(task.value,null);assert.equal(task.status,'pending');
 worker.complete();
 assert.deepEqual(await task.promise,solution);assert.equal(task.status,'fulfilled');
 assert.deepEqual(task.value,solution);assert.equal(task.error,null);
 assert.equal(worker.terminated,1);assert.equal(worker.onmessage,null);
 task.cancel();assert.equal(worker.terminated,1);assert.equal(task.status,'fulfilled');
});

test('Replacing or closing a party cancels work and ignores a late worker result',async()=>{
 const {worker,controller,task}=prepare(),late=worker.onmessage;
 controller.abort();
 await assert.rejects(task.promise,{name:'AbortError'});
 late({data:{type:'solution',solution}});
 assert.equal(task.status,'cancelled');assert.equal(task.value,null);
 assert.equal(worker.terminated,1);
});

test('An already aborted party never allocates a worker',async()=>{
 const controller=new AbortController();controller.abort();let allocations=0;
 const task=createGameProof(challenge,{signal:controller.signal,createWorker:()=>{allocations++;return new WorkerFixture();}});
 await assert.rejects(task.promise,{name:'AbortError'});assert.equal(allocations,0);
});

test('Cancellation during worker construction cannot leave background work behind',async()=>{
 const controller=new AbortController(),worker=new WorkerFixture();
 const task=createGameProof(challenge,{signal:controller.signal,createWorker:()=>{
  controller.abort();return worker;
 }});
 await assert.rejects(task.promise,{name:'AbortError'});
 assert.equal(worker.terminated,1);assert.deepEqual(worker.messages,[]);
});

test('A worker error produces an explicit failure, never an empty successful proof',async()=>{
 const {worker,task}=prepare();let prevented=false;
 worker.onerror({preventDefault(){prevented=true;}});
 await assert.rejects(task.promise,/Фоновая проверка недоступна/);
 assert.equal(prevented,true);assert.equal(task.value,null);assert.equal(task.status,'rejected');
 assert.equal(worker.terminated,1);
});

test('A worker message error or malformed success releases resources and fails explicitly',async()=>{
 for(const type of ['message-error','bad-success']){
  const {worker,task}=prepare();
  if(type==='message-error')worker.onmessageerror({});
  else worker.onmessage({data:{type:'solution',solution:{counter:2,derivedKey:''}}});
  await assert.rejects(task.promise,/недоступна/);assert.equal(task.value,null);assert.equal(worker.terminated,1);
 }
});

test('An unavailable Worker implementation is handled as a functional error',async()=>{
 const task=createGameProof(challenge,{createWorker:()=>{throw Error('Unsupported runtime');}});
 await assert.rejects(task.promise,/Фоновая проверка недоступна/);
 assert.equal(task.status,'rejected');
});

test('A bounded timeout terminates an unfinished worker',async()=>{
 const {worker,task}=prepare({timeoutMs:5});
 await assert.rejects(task.promise,/недоступна/);
 assert.equal(task.status,'rejected');assert.equal(worker.terminated,1);
});

test('Two parties have independent worker lifetimes',async()=>{
 const first=prepare(),second=prepare();
 first.task.cancel();second.worker.complete();
 await assert.rejects(first.task.promise,{name:'AbortError'});
 assert.deepEqual(await second.task.promise,solution);
 assert.equal(first.task.value,null);assert.equal(second.task.status,'fulfilled');
});
