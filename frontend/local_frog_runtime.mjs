import {FROG_HOP_TICKS} from './local_engine.mjs';

export const HOP_ANIMATION_MS=140;

// Keep one early tap, without accumulating a route after repeated clicks.
export function queueFrogJump(run){
 const tick=Math.max(run.game.tick+1,run.game.lastHop+FROG_HOP_TICKS);
 if(run.inputs.has(tick))return false;
 const value=[tick,'up'];
 run.events.push(value);run.inputs.set(tick,value);
 return true;
}

export function frogHopAnimating(game,hop,now){
 return game?.kind==='frog'&&hop.from!==hop.to&&now-hop.at<HOP_ANIMATION_MS;
}
