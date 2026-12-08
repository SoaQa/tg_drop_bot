// Session-specific command encoding is protocol hardening, not a client secret.
const invalid=()=>new Error('Протокол игры устарел. Откройте игру заново.');

export function validateWire(wire){
 if(!wire||typeof wire.nonce!=='string'||!/^[A-Za-z0-9_-]{16,128}$/.test(wire.nonce)||
  !Array.isArray(wire.codes)||wire.codes.length!==5||new Set(wire.codes).size!==5||
  wire.codes.some(code=>!Number.isInteger(code)||code<1||code>65535))throw invalid();
 return wire;
}

export function encodeFrame(kind,actions,wire){
 const {codes}=validateWire(wire);
 if(!['frog','invaders'].includes(kind)||!Array.isArray(actions)||actions.length>128)throw invalid();
 let previous=0;
 const encoded=actions.map(action=>{
  if(!Array.isArray(action)||!Number.isInteger(action[0])||action[0]<=previous)throw invalid();
  previous=action[0];
  if(kind==='frog'){
   if(action.length!==2||action[1]!=='up')throw invalid();
   return [action[0],codes[0]];
  }
  if(action.length!==3||!Number.isInteger(action[1])||Math.abs(action[1])>1||typeof action[2]!=='boolean')throw invalid();
  return [action[0],codes[action[1]+2],codes[action[2]?4:0]];
 });
 // JSON contains numbers only, so btoa is safe without a UTF-8 conversion.
 return btoa(JSON.stringify(encoded));
}
