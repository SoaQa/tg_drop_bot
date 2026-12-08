import {solveChallenge} from 'altcha-lib';
import {argon2id,createSHA256} from 'hash-wasm';
import {assertHashwxParameters,createHashwxDeriver,HASHWX_ALGORITHM} from './hashwx_deriver.mjs';

// Classic worker. Argon2id WASM remains bundled; optional HashWX assets load
// only from this worker's own asset directory. No keys or parallel fan-out.
let started=false;
self.onmessage=async event=>{
 if(started||event.data?.type!=='solve')return;
 started=true;
 let hashwx;
 try{
  const challenge=event.data.challenge,p=challenge?.parameters;
  let deriveKey;
  if(p?.algorithm===HASHWX_ALGORITHM){
   assertHashwxParameters(p);
   const url=new URL('./hashwx.js',self.location.href);
   url.searchParams.set('v',new URL(self.location.href).searchParams.get('v')||'client-games');
   importScripts(url.href);
   hashwx=await createHashwxDeriver(self.HWX_LIB,createSHA256);
   deriveKey=hashwx.deriveKey;
  }else{
   if(!p||p.algorithm!=='ARGON2ID'||p.memoryCost!==16384||p.parallelism!==1||
    p.keyLength!==32||!Number.isInteger(p.cost)||p.cost<1||p.cost>3)throw Error('Unsupported proof parameters');
   deriveKey=async(parameters,salt,password)=>({
    derivedKey:await argon2id({password,salt,iterations:parameters.cost,
     memorySize:16384,parallelism:1,hashLength:32,outputType:'binary'}),
   });
  }
  const solution=await solveChallenge({challenge,timeout:85000,deriveKey});
  if(!solution)throw Error('Proof expired');
  self.postMessage({type:'solution',solution});
 }catch{
  self.postMessage({type:'error'});
 }finally{
  hashwx?.close();
 }
};
