import test from 'node:test';
import assert from 'node:assert/strict';
import {newLocalGame,stepLocal,replay,RATE,FROG_HOP_TICKS} from './local_engine.mjs';
import {queueFrogJump,frogHopAnimating} from './local_frog_runtime.mjs';

test('One early tap survives the cooldown without accumulating automatic jumps',()=>{
 const config={kind:'frog',difficulty:'easy',rows:4,lanes:[]},grants={0:123};
 const run={game:newLocalGame(config),inputs:new Map(),events:[]};
 queueFrogJump(run);
 stepLocal(run.game,grants,run.inputs.get(1));run.inputs.delete(1);
 assert.equal(run.game.y,1);
 assert.equal(queueFrogJump(run),true);
 for(let i=0;i<20;i++)assert.equal(queueFrogJump(run),false);
 while(run.game.tick<1+FROG_HOP_TICKS){
  stepLocal(run.game,grants,run.inputs.get(run.game.tick+1));run.inputs.delete(run.game.tick);
 }
 assert.equal(run.game.y,2);
 assert.ok(FROG_HOP_TICKS/RATE<.2);
 assert.equal(replay(config,grants,run.events,run.game.tick).y,2);
 for(let i=0;i<10;i++)stepLocal(run.game,grants,null);
 assert.equal(run.game.y,2);
});

test('The final hop keeps drawing until it reaches its landing even after victory',()=>{
 const hop={from:1,to:2,at:100},game={kind:'frog',status:'won'};
 assert.equal(frogHopAnimating(game,hop,100),true);
 assert.equal(frogHopAnimating(game,hop,239),true);
 assert.equal(frogHopAnimating(game,hop,240),false);
 assert.equal(frogHopAnimating({kind:'invaders',status:'won'},hop,100),false);
});
