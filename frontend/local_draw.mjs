import {drawWind} from './wind.mjs';
import {drawBeacon} from './beacon.mjs';
import {drawLaser} from './lasers.mjs';
import {vehiclePosition,vehicleStyle} from './game_runtime.mjs';

export function drawLocalFrog(canvas,g,visualRow){
 const H=g.rows*60,W=420;
 if(canvas.height!==H)canvas.height=H;
 const ctx=canvas.getContext('2d');
 for(let row=0;row<g.rows;row++){
  const road=g.lanes.some(l=>l.row===row&&l.kind!=='mower'),top=H-(row+1)*60;
  ctx.fillStyle=road?'#283344':row===g.rows-1?'#b4f0b2':'#77ba87';ctx.fillRect(0,top,W,60);
  if(road){ctx.setLineDash([13,15]);ctx.strokeStyle='#8795a6';ctx.beginPath();ctx.moveTo(0,top+60);ctx.lineTo(W,top+60);ctx.stroke();ctx.setLineDash([]);}
 }
 ctx.fillStyle='#264e3b';ctx.font='bold 14px system-ui';ctx.textAlign='center';ctx.fillText('ИНТЕРНЕТ',W/2,26);
 const elapsed=g.tick/30;
 g.lanes.forEach((lane,i)=>{
  for(let n=0;n<(lane.count||1);n++){
   const x=vehiclePosition(lane,n,0)*60+30-39,y=H-(lane.row+1)*60+12;
   if(lane.kind==='mower'){
    ctx.fillStyle='#244533';ctx.fillRect(x+18,y-3,9,42);ctx.fillRect(x+52,y-3,9,42);
    ctx.fillStyle='#e8a446';ctx.beginPath();ctx.roundRect(x+14,y,52,36,7);ctx.fill();
    ctx.fillStyle='#2c6650';ctx.fillRect(x+28,y+7,23,22);continue;
   }
   const style=vehicleStyle(g.difficulty,i);
   ctx.fillStyle=style.body;ctx.beginPath();ctx.roundRect(x,y,78,36,9);ctx.fill();
   if(style.stripe){ctx.fillStyle=style.stripe;ctx.fillRect(x+8,y+3,62,4);ctx.fillRect(x+8,y+29,62,4);}
   ctx.fillStyle='#344a60';ctx.fillRect(x+13,y+9,9,18);ctx.fillRect(x+57,y+9,9,18);
   if(style.beacon){drawBeacon(ctx,x+26,y-2,elapsed+i*.13+n*.17,false);drawLaser(ctx,lane,n,elapsed,x+39,y+18);}
   if(style.marking){ctx.fillStyle=style.stripe;ctx.font='bold 10px system-ui';ctx.textAlign='center';ctx.fillText(style.marking,x+39,y+21);}
  }
 });
 const x=210,y=H-(visualRow+.5)*60;
 ctx.fillStyle=g.status==='lost'?'#ef8595':'#bbe955';ctx.beginPath();ctx.ellipse(x,y+4,19,15,0,0,Math.PI*2);ctx.fill();
 for(const d of [-11,11]){ctx.beginPath();ctx.arc(x+d,y-10,8,0,Math.PI*2);ctx.fill();}
 ctx.fillStyle='#20382d';for(const d of [-11,11]){ctx.beginPath();ctx.arc(x+d,y-12,3,0,Math.PI*2);ctx.fill();}
 ctx.font='bold 10px system-ui';ctx.textAlign='center';ctx.fillText('VPN',x,y+9);
 if(!matchMedia('(prefers-reduced-motion: reduce)').matches)drawWind(ctx,elapsed,H,.37,g.difficulty==='hard'?1:.4);
}
