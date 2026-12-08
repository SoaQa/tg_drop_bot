import test from 'node:test';
import assert from 'node:assert/strict';
import {createSHA256} from 'hash-wasm';
import {assertHashwxParameters,createHashwxDeriver} from './hashwx_deriver.mjs';

// Independent outputs from the pinned native C library + Python fixture issuer.
const vectors=[
 {counter:1024,nonce:'4f229a3dc0b2dd5d64b3ab53adcc4c61',salt:'8116ae3fd63f50c137326169e0b683fe',
  seed:'33cf813f5514fd0e7814a220cf2ae416975fc2a318a9805f1a7faf26c4b48095',output:0x44d949fc9e776121n,
  key:'8cedd0ae5c653dcc70e123ff8fec8c30398b370e99fca8643195cd2c2a3fb940'},
 {counter:65535,nonce:'40bd785bde2336bc2cf37fbd3552d591',salt:'68022b992af68ee8329f56396494d72b',
  seed:'7d197a29b5894df88df3c134ec0d2ddc91242ac0395cdc7a5c614d0b7b950c1b',output:0x88b36691860c4c4an,
  key:'a305a2649a2893cc68ca8ebbcc19cf4193d97f7d179abab59fa1ad7d3ea5a26d'},
];
const bytes=hex=>Uint8Array.from(Buffer.from(hex,'hex'));
const parameters=v=>({algorithm:'HASHWX-SHA256/1',cost:1,keyLength:32,keyPrefix:v.key.slice(0,32),nonce:v.nonce,salt:v.salt,
 data:{purpose:'game-proof',adapterVersion:1,maxCounter:65535,bucketSize:65536}});
function input(v,counter=v.counter){const buffer=new Uint8Array(20);buffer.set(bytes(v.nonce));new DataView(buffer.buffer).setUint32(16,counter,false);return buffer;}
function fixture(){
 const calls={alloc:[],make:[],exec:[],free:[]};
 const library={hashwx_alloc(mode){calls.alloc.push(mode);return 7;},
  hashwx_make(context,seed){calls.make.push({context,seed:Buffer.from(seed).toString('hex')});},
  hashwx_exec(context,nonce){calls.exec.push({context,nonce});const v=vectors.find(v=>BigInt(v.counter)===nonce);if(!v)throw Error('Unexpected mocked nonce');return BigInt.asIntN(64,v.output);},
  hashwx_free(context){calls.free.push(context);}};
 return {calls,library};
}

test('Native reference vectors bind salt, nonce, counter and signed WASM output into the full 32-byte key',async()=>{
 const {calls,library}=fixture(),deriver=await createHashwxDeriver(library,createSHA256);
 try{
  for(const vector of vectors){
   const result=await deriver.deriveKey(parameters(vector),bytes(vector.salt),input(vector));
   assert.equal(Buffer.from(result.derivedKey).toString('hex'),vector.key);
   assert.equal(result.derivedKey.length,32);
  }
  assert.deepEqual(calls.alloc,[1]);assert.deepEqual(calls.make,vectors.map(v=>({context:7,seed:v.seed})));
  assert.deepEqual(calls.exec,vectors.map(v=>({context:7,nonce:BigInt(v.counter)})));
 }finally{deriver.close();}
 assert.deepEqual(calls.free,[7]);
});

test('The same seed reuses one compiled program and close is idempotent',async()=>{
 const {calls,library}=fixture(),deriver=await createHashwxDeriver(library,createSHA256),v=vectors[0];
 await deriver.deriveKey(parameters(v),bytes(v.salt),input(v));
 await deriver.deriveKey(parameters(v),bytes(v.salt),input(v));
 assert.equal(calls.make.length,1);assert.equal(calls.exec.length,2);
 deriver.close();deriver.close();assert.deepEqual(calls.free,[7]);
 await assert.rejects(deriver.deriveKey(parameters(v),bytes(v.salt),input(v)),/closed/);
});

test('Unsupported parameters and counters fail before a HashWX execution',async()=>{
 const {calls,library}=fixture(),deriver=await createHashwxDeriver(library,createSHA256),v=vectors[0];
 try{
  const invalid=[{algorithm:'SHA-256'},{cost:2},{keyLength:8},{keyPrefix:''},{memoryCost:16384},{parallelism:1},
   {data:{...parameters(v).data,adapterVersion:2}},{data:{...parameters(v).data,maxCounter:65536}},
   {data:{...parameters(v).data,bucketSize:1}},{data:{...parameters(v).data,purpose:'other'}}];
  for(const patch of invalid)await assert.rejects(deriver.deriveKey({...parameters(v),...patch},bytes(v.salt),input(v)),/parameters/);
  await assert.rejects(deriver.deriveKey(parameters(v),bytes(v.salt),input(v,65536)),/budget/);
  assert.equal(calls.exec.length,0);assert.equal(calls.make.length,0);
 }finally{deriver.close();}
});

test('Nonce and salt bytes must match the parameters and both must have their exact size',async()=>{
 const {calls,library}=fixture(),deriver=await createHashwxDeriver(library,createSHA256),v=vectors[0];
 try{
  await assert.rejects(deriver.deriveKey(parameters(v),new Uint8Array(15),input(v)),/length/);
  await assert.rejects(deriver.deriveKey(parameters(v),bytes(v.salt),new Uint8Array(19)),/length/);
  await assert.rejects(deriver.deriveKey({...parameters(v),nonce:'00'},bytes(v.salt),input(v)),/nonce or salt/);
  await assert.rejects(deriver.deriveKey({...parameters(v),salt:'gg'.repeat(16)},bytes(v.salt),input(v)),/nonce or salt/);
  const wrongSalt=bytes(v.salt);wrongSalt[0]^=1;
  await assert.rejects(deriver.deriveKey(parameters(v),wrongSalt,input(v)),/mismatch/);
  const wrongNonce=input(v);wrongNonce[0]^=1;
  await assert.rejects(deriver.deriveKey(parameters(v),bytes(v.salt),wrongNonce),/mismatch/);
  assert.equal(calls.exec.length,0);assert.equal(calls.make.length,0);
  await deriver.deriveKey(parameters(v),bytes(v.salt),input(v));
  await assert.rejects(deriver.deriveKey({...parameters(v),nonce:vectors[1].nonce,salt:'gg'.repeat(16)},bytes(v.salt),input(v)),/nonce or salt/);
  const result=await deriver.deriveKey(parameters(v),bytes(v.salt),input(v));
  assert.equal(Buffer.from(result.derivedKey).toString('hex'),v.key);assert.equal(calls.make.length,1);
 }finally{deriver.close();}
});

test('The diagnostic purpose has no different key derivation and unsupported runtimes fail explicitly',async()=>{
 const v=vectors[0],p=parameters(v);p.data.purpose='local-phone-performance-only';assert.doesNotThrow(()=>assertHashwxParameters(p));
 const ready=fixture(),deriver=await createHashwxDeriver(ready.library,createSHA256);
 try{assert.equal(Buffer.from((await deriver.deriveKey(p,bytes(v.salt),input(v))).derivedKey).toString('hex'),v.key);}
 finally{deriver.close();}
 await assert.rejects(createHashwxDeriver(null,createSHA256),/unavailable/);
 const {library}=fixture();library.hashwx_alloc=()=>0;
 await assert.rejects(createHashwxDeriver(library,createSHA256),/context unavailable/);
});
