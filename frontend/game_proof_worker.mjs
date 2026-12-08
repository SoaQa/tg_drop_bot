import {solveChallenge} from 'altcha-lib';
import {argon2id} from 'hash-wasm';

// Built as a classic, self-contained worker. WASM is bundled by hash-wasm;
// there are no CDN imports, fetches, signing keys, or parallel worker fan-out.
let started=false;
self.onmessage=async event=>{
 if(started||event.data?.type!=='solve')return;
 started=true;
 try{
  const challenge=event.data.challenge,p=challenge?.parameters;
  if(!p||p.algorithm!=='ARGON2ID'||p.memoryCost!==16384||p.parallelism!==1||
   p.keyLength!==32||!Number.isInteger(p.cost)||p.cost<1||p.cost>3)throw Error('Unsupported proof parameters');
  const solution=await solveChallenge({challenge,timeout:85000,
   deriveKey:async(parameters,salt,password)=>({
    derivedKey:await argon2id({password,salt,iterations:parameters.cost,
     memorySize:16384,parallelism:1,hashLength:32,outputType:'binary'}),
   }),
  });
  if(!solution)throw Error('Proof expired');
  self.postMessage({type:'solution',solution});
 }catch{
  self.postMessage({type:'error'});
 }
};
