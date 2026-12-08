import test from 'node:test';
import assert from 'node:assert/strict';
import {encodeFrame,validateWire} from './local_wire.mjs';

const first={nonce:'first-session_nonce_1234567890',codes:[91,24,85,16,42]};
const second={nonce:'second_session_nonce_1234567890',codes:[16,42,91,24,85]};
const decode=frame=>JSON.parse(atob(frame));

test('Frog encoding changes with each issued mapping without changing action times',()=>{
 const actions=[[1,'up'],[13,'up']];
 const before=JSON.stringify(actions);
 assert.deepEqual(decode(encodeFrame('frog',actions,first)),[[1,91],[13,91]]);
 assert.deepEqual(decode(encodeFrame('frog',actions,second)),[[1,16],[13,16]]);
 assert.equal(JSON.stringify(actions),before);
});

test('Invaders encodes all three axes and the two firing states using the server mapping',()=>{
 const actions=[[2,-1,false],[7,0,true],[11,1,false]];
 assert.deepEqual(decode(encodeFrame('invaders',actions,first)),[[2,24,91],[7,85,42],[11,16,91]]);
 assert.deepEqual(decode(encodeFrame('invaders',actions,second)),[[2,42,16],[7,91,85],[11,24,16]]);
 assert.deepEqual(decode(encodeFrame('frog',[],first)),[]);
});

test('A sealed frame is deterministic for retries and does not mutate the issued wire',()=>{
 const wire=Object.freeze({...first,codes:Object.freeze([...first.codes])});
 const actions=Object.freeze([Object.freeze([7,0,true])]);
 const frame=encodeFrame('invaders',actions,wire);
 assert.equal(encodeFrame('invaders',actions,wire),frame);
 assert.equal(validateWire(wire),wire);
 assert.notEqual(encodeFrame('invaders',actions,second),frame);
});

test('Malformed or ambiguous mappings are refused before posting a command',()=>{
 for(const wire of [null,{}, {...first,nonce:''},{...first,nonce:'x'.repeat(129)},
  {...first,codes:[1,2,3,4,4]},{...first,codes:[1,2,3,4,65536]},
  {...first,codes:[0,2,3,4,5]},{...first,codes:[1,2,3,4,5.5]},
  {...first,codes:[1,2,3,4]}, {...first,codes:['1',2,3,4,5]}]){
  assert.throws(()=>encodeFrame('frog',[],wire));
 }
});

test('Invalid controls and action times cannot be silently transformed into valid commands',()=>{
 for(const actions of [[[1,2,true]],[[1,0,1]],[[1,0,'true']],[[1,0,true,9]],
  [[0,0,false]],[[1.5,0,true]],[[2,0,true],[2,1,false]],[[2,0,true],[1,1,false]]]){
  assert.throws(()=>encodeFrame('invaders',actions,first));
 }
 for(const actions of [[[1,'won']],[[1,'up',1]],[[0,'up']],[[true,'up']]]){
  assert.throws(()=>encodeFrame('frog',actions,first));
 }
 assert.throws(()=>encodeFrame('other',[],first));
 assert.throws(()=>encodeFrame('frog',null,first));
 assert.throws(()=>encodeFrame('frog',Array.from({length:129},(_,i)=>[i+1,'up']),first));
});
