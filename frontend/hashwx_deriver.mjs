// Versioned HashWX/ALTCHA adapter. No signing key or client success authority.
export const HASHWX_ALGORITHM='HASHWX-SHA256/1';
export const HASHWX_MAX_COUNTER=65535;
export const HASHWX_BUCKET_SIZE=65536;
const encoder=new TextEncoder();
const seedDomain=encoder.encode('hashwx-altcha/v1/seed\0');
const keyDomain=encoder.encode('hashwx-altcha/v1/key\0');
const purposes=new Set(['game-proof','local-phone-performance-only']);
const fromHex=value=>{
 if(typeof value!=='string'||!/^[0-9a-f]{32}$/.test(value))throw Error('Invalid HashWX nonce or salt');
 return Uint8Array.from(value.match(/../g),part=>parseInt(part,16));
};

export function assertHashwxParameters(parameters){
 const p=parameters;
 if(!p||p.algorithm!==HASHWX_ALGORITHM||p.cost!==1||p.keyLength!==32||
    p.memoryCost!==undefined||p.parallelism!==undefined||
    typeof p.keyPrefix!=='string'||!/^[0-9a-f]{32}$/.test(p.keyPrefix)||
    p.data?.adapterVersion!==1||p.data?.maxCounter!==HASHWX_MAX_COUNTER||
    p.data?.bucketSize!==HASHWX_BUCKET_SIZE||!purposes.has(p.data?.purpose))
  throw Error('Unsupported HashWX proof parameters');
}

export async function createHashwxDeriver(library,createSHA256){
 if(!library||typeof library.hashwx_alloc!=='function'||typeof library.hashwx_make!=='function'||
    typeof library.hashwx_exec!=='function'||typeof library.hashwx_free!=='function')
  throw Error('HashWX unavailable');
 const seedHasher=await createSHA256(),keyHasher=await createSHA256();
 const context=library.hashwx_alloc(1);
 if(!Number.isInteger(context)||context<=0)throw Error('Compiled HashWX context unavailable');
 let closed=false,expectedNonceHex='',expectedSaltHex='',bucket=-1,nonce,saltExpected;
 const seedInput=new Uint8Array(seedDomain.length+16+16+4);
 const keyInput=new Uint8Array(keyDomain.length+16+16+4+8);
 seedInput.set(seedDomain);keyInput.set(keyDomain);
 const seedView=new DataView(seedInput.buffer),keyView=new DataView(keyInput.buffer);
 async function deriveKey(parameters,salt,password){
  if(closed)throw Error('HashWX context closed');
  assertHashwxParameters(parameters);
  if(!(salt instanceof Uint8Array)||salt.length!==16||!(password instanceof Uint8Array)||password.length!==20)
   throw Error('Invalid HashWX input length');
  const counter=new DataView(password.buffer,password.byteOffset,password.byteLength).getUint32(16,false);
  if(counter>HASHWX_MAX_COUNTER)throw Error('HashWX counter budget exceeded');
  if(parameters.salt!==expectedSaltHex||parameters.nonce!==expectedNonceHex){
   const nextNonce=fromHex(parameters.nonce),nextSalt=fromHex(parameters.salt);
   nonce=nextNonce;saltExpected=nextSalt;
   seedInput.set(saltExpected,seedDomain.length);seedInput.set(nonce,seedDomain.length+16);
   keyInput.set(saltExpected,keyDomain.length);keyInput.set(nonce,keyDomain.length+16);
   expectedSaltHex=parameters.salt;expectedNonceHex=parameters.nonce;bucket=-1;
  }
  for(let i=0;i<16;i++)if(salt[i]!==saltExpected[i]||password[i]!==nonce[i])throw Error('HashWX input mismatch');
  const nextBucket=Math.floor(counter/HASHWX_BUCKET_SIZE);
  if(nextBucket!==bucket){
   seedView.setUint32(seedDomain.length+32,nextBucket,false);
   library.hashwx_make(context,seedHasher.init().update(seedInput).digest('binary'));
   bucket=nextBucket;
  }
  const output=BigInt.asUintN(64,library.hashwx_exec(context,BigInt(counter)));
  keyView.setUint32(keyDomain.length+32,counter,false);
  keyView.setBigUint64(keyDomain.length+36,output,true);
  return {derivedKey:keyHasher.init().update(keyInput).digest('binary')};
 }
 return {deriveKey,close(){if(!closed){closed=true;library.hashwx_free(context);}}};
}
