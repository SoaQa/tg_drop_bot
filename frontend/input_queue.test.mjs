import test from 'node:test';
import assert from 'node:assert/strict';
import {PulseInputQueue} from './input_queue.mjs';

test('A quick manual second pulse is sent once after cooldown, without inventing more input',()=>{
 const input=new PulseInputQueue(200),sent=[];
 const send=intent=>{sent.push(intent);return sent.length;};
 assert(input.offer('first'));assert.equal(input.flush(0,send),1);
 assert(input.offer('second'));assert(!input.offer('extra'));
 assert.equal(input.flush(70,send),null);assert.equal(input.delay(70),130);
 assert.equal(input.flush(200,send),2);assert.equal(input.flush(400,send),null);
 assert.deepEqual(sent,['first','second']);
});

test('A full send window preserves one manual intent until an ACK frees capacity',()=>{
 const input=new PulseInputQueue(200);input.offer({direction:'up'});
 assert.equal(input.flush(400,()=>null),null);assert(input.queued);
 assert(!input.offer({direction:'up'}));
 const sent=[];
 assert.equal(input.flush(800,intent=>{sent.push(intent);return 2;}),2);
 assert.deepEqual(sent,[{direction:'up'}]);assert(!input.queued);
 input.offer({direction:'up'});input.clear();
 assert.equal(input.flush(1200,()=>assert.fail('stale input must not replay')),null);
});
