import React,{useEffect,useRef,useState} from 'react';
import {liveGame} from './live_game.mjs';
import {ShipPrediction,fleetOffset,MAX_PREDICTION_MS} from './invaders_runtime.mjs';
import {useGameLayout} from './game_layout.mjs';

const W=320,H=368;
const sprites=[
 ['001000100','000101000','001111100','011010110','111111111','101111101','101000101'],
 ['000111000','011111110','111111111','110111011','111111111','001101100','010000010'],
];
const pixels=sprites.map(sprite=>sprite.flatMap((row,dy)=>[...row].flatMap((cell,dx)=>cell==='1'?[[dx*2-9,dy*2-7]]:[])));
const stars=Array.from({length:64},(_,i)=>[(i*137+17)%W,(i*i*43+53)%H,i%9===0]);
const preview={ship:160,shipY:342,shipSpeed:182,lives:3,aliens:Array.from({length:10},(_,i)=>[i,96+(i%5)*32,49+Math.floor(i/5)*25]),shots:[]};
const statusText={lost:'Корабль сбит. Попробуйте ещё раз.',expired:'Время вышло. Можно начать заново.'};

function drawArena(canvas,state,ship,age,muzzle){
 const ctx=canvas.getContext('2d');
 ctx.fillStyle='#0a111d';ctx.fillRect(0,0,W,H);
 for(const [x,y,bright] of stars){ctx.fillStyle=bright?'#8fa4ba':'#304057';ctx.fillRect(x,y,bright?2:1,bright?2:1);}
 ctx.fillStyle='#21364a';ctx.fillRect(12,H-13,W-24,1);
 const offset=fleetOffset(state,age);
 for(const [id,x,y] of state.aliens){
  ctx.fillStyle=id<6?'#f6b577':'#c4a5f4';
  const ax=Math.round(x+offset),ay=Math.round(y);
  for(const [dx,dy] of pixels[id%2])ctx.fillRect(ax+dx,ay+dy,2,2);
 }
 for(const [x,y,d] of state.shots){
  const py=y+d*(d<0?330:state.difficulty==='hard'?202:132)*age;
  ctx.fillStyle=d<0?'#e8f993':'#ff887f';ctx.fillRect(x-1,py-3,2,6);
 }
 const y=state.shipY;
 ctx.fillStyle=state.protected?'#b5e2fc':'#87ecc9';
 ctx.fillRect(ship-10,y,20,6);ctx.fillRect(ship-6,y-4,12,5);ctx.fillRect(ship-2,y-9,4,6);
 ctx.fillStyle='#f6ca72';ctx.fillRect(ship-3,y+6,6,3);
 if(muzzle){ctx.fillStyle='#e8f993';ctx.fillRect(ship-1,y-17,2,8);}
}

export function Invaders({auth,giveaway,registered,onParty,desktop,free=false}){
 const arena=useGameLayout();
 const [state,setState]=useState(null),[busy,setBusy]=useState(false),[message,setMessage]=useState('');
 const [difficulty,setDifficulty]=useState(registered?'hard':'easy');
 const canvas=useRef(null),transport=useRef(null),last=useRef(null);
 const received=useRef(0),held=useRef(new Map()),connected=useRef(false);
 const prediction=useRef(new ShipPrediction()),networkDelay=useRef(0),muzzle=useRef(0);
 const onPartyRef=useRef(onParty);onPartyRef.current=onParty;
 const playing=state?.status==='playing',waiting=state?.registration==='pending';
 const eligible=registered||state?.registration==='registered';
 const axis=()=>Number([...held.current.values()].includes('ArrowRight'))-Number([...held.current.values()].includes('ArrowLeft'));
 const firing=()=>[...held.current.values()].includes('Space');
 function inputChanged(){
  const now=performance.now();prediction.current.input(axis(),now);
  if(connected.current&&last.current?.status==='playing')transport.current?.control(axis(),firing());
  if(firing()&&!muzzle.current)muzzle.current=now;
  if(!firing())muzzle.current=0;
 }
 function clear(send=true){held.current.clear();muzzle.current=0;if(send)inputChanged();}
 function report(result){onPartyRef.current(result);}
 async function start(){
  if(busy||playing||waiting)return;
  transport.current?.close();clear();setBusy(true);setMessage('');report({status:'starting'});
  const url=new URL('live',location.href);url.protocol=url.protocol==='https:'?'wss:':'ws:';
  const fail=error=>{
   if(transport.current!==client)return;
   connected.current=false;clear();setBusy(false);setMessage(error);
   if(last.current){last.current={...last.current,status:'error'};setState(last.current);}
   report({status:'error'});
  };
  const client=liveGame({url,authentication:auth,giveaway,difficulty,gameType:'invaders',
   onState(next,latency,action,_pending,ack){
    if(transport.current!==client)return;
    const now=performance.now();
    if(action==='start'||action==='resume'){
     clear(false);prediction.current.reset(next.ship,now);
    }else if(next.status==='playing')prediction.current.reconcile(next.ship,ack?.sentAt,now);
    else prediction.current.reset(next.ship,now);
    if(latency)networkDelay.current=Math.min(.3,latency/2000);
    received.current=now;last.current=next;connected.current=true;
    setState(old=>old&&old.status===next.status&&old.lives===next.lives&&
     Math.ceil(old.secondsLeft)===Math.ceil(next.secondsLeft)&&old.registration===next.registration&&
     old.started===next.started&&old.difficulty===next.difficulty?old:next);
    setBusy(false);setMessage('');report(next);
   },
   onInterrupted(){connected.current=false;clear();setMessage('Связь прервалась. Переподключаемся…');},
   onError:fail,onFallback:()=>fail('Соединение недоступно. Попробуйте ещё раз.'),
  });
  transport.current=client;
  if(!await client.start()&&transport.current===client){
   client.close();fail('Не удалось подключиться. Попробуйте ещё раз.');
  }
 }
 useEffect(()=>{
  let lastSync=0;
  const timer=setInterval(()=>{
   if(document.hidden||!connected.current)return;
   if(last.current?.status==='playing')transport.current?.control(axis(),firing());
   else if(last.current?.registration==='pending'&&performance.now()-lastSync>=800){
    lastSync=performance.now();transport.current?.sync();
   }
  },200);
  const key=event=>{
   if(!connected.current||last.current?.status!=='playing'||!['ArrowLeft','ArrowRight','Space'].includes(event.code))return;
   event.preventDefault();
   if(event.repeat)return;
   if(event.type==='keydown')held.current.set(event.code,event.code);else held.current.delete(event.code);
   inputChanged();
  };
  window.addEventListener('keydown',key);window.addEventListener('keyup',key);
  const release=()=>clear();
  window.addEventListener('blur',release);document.addEventListener('visibilitychange',release);
  return()=>{clearInterval(timer);const active=transport.current;transport.current=null;active?.close();
   window.removeEventListener('keydown',key);window.removeEventListener('keyup',key);
   window.removeEventListener('blur',release);document.removeEventListener('visibilitychange',release);};
 },[]);
 useEffect(()=>{
  let frame=null;
  const render=time=>{
   frame=null;if(document.hidden)return;
   const g=last.current??preview,elapsed=Math.max(0,time-received.current);
   const active=g.status==='playing'&&connected.current;
   const ship=active?prediction.current.position(time):g.ship;
   const pulse=active&&firing()&&elapsed<MAX_PREDICTION_MS;
   if(pulse&&time-muzzle.current>=(g.difficulty==='hard'?300:233))muzzle.current=time;
   drawArena(canvas.current,g,ship,active?Math.min(.3,elapsed/1000+networkDelay.current):0,
    pulse&&time-muzzle.current<80);
   if(g.status==='playing')frame=requestAnimationFrame(render);
  };
  const visibility=()=>{if(document.hidden){cancelAnimationFrame(frame);frame=null;}else if(frame===null)frame=requestAnimationFrame(render);};
  document.addEventListener('visibilitychange',visibility);
  frame=requestAnimationFrame(render);return()=>{cancelAnimationFrame(frame);document.removeEventListener('visibilitychange',visibility);};
 },[playing,state?.started]);
 function control(name,code,symbol){
  const release=e=>{if(held.current.delete(e.pointerId))inputChanged();};
  return <button type="button" disabled={!playing} aria-label={name} className={code==='Space'?'fire':''}
   onPointerDown={e=>{if(!connected.current)return;e.preventDefault();e.currentTarget.setPointerCapture(e.pointerId);held.current.set(e.pointerId,code);inputChanged();}}
   onPointerUp={release} onPointerCancel={release} onLostPointerCapture={release}>{symbol}</button>;
 }
 const visibleMessage=message||(waiting?'Финиш принят. Проверяем подписку.':state?.registration==='rejected'?
  'Участие не засчитано. Проверьте условия и откройте игру из бота.':state?.status==='won'?
  (free?'Победа! Можно сыграть ещё.':state.difficulty==='hard'?'Сложный режим пройден.':'Участие засчитано.'):statusText[state?.status]||'');
 const playable=!busy&&!playing&&!waiting&&(free||(difficulty==='hard'?eligible:!eligible&&state?.status!=='won'));
 return <main className={`game-screen invaders ${desktop?'desktop':''}`}>
  <div className="game-toolbar">
  <h1 className="game-title">Space Invaders</h1>
  <div className="mode mode-buttons" role="group" aria-label="Сложность">
   <button aria-pressed={difficulty==='easy'} disabled={(!free&&eligible)||playing||busy||waiting} onClick={()=>setDifficulty('easy')}>{free?'Лёгкий':'Лёгкий: участие'}</button>
   <button aria-pressed={difficulty==='hard'} disabled={(!free&&!eligible)||playing||busy} onClick={()=>setDifficulty('hard')}>{free?'Сложный':'Сложный: вызов'}</button>
  </div>
  </div>
  <div className="game-arena invaders-arena" ref={arena}><div className="invaders-board" style={{'--board-ratio':W/H}}>
   <div className="invaders-hud"><span>Жизни: {state?.lives??3}</span><span>{state?`${Math.ceil(state.secondsLeft)} с`:'80 с'}</span></div>
   <canvas ref={canvas} width={W} height={H} aria-label="Поле космического боя"/>
  </div></div>
  <div className="game-controls invaders-controls">{control('Влево','ArrowLeft','←')}{control('Стрелять','Space','Огонь')}{control('Вправо','ArrowRight','→')}</div>
  <div className="game-footer">
  <p className="status" role="status">{visibleMessage}</p>
  {!playing&&(!free&&eligible&&difficulty==='easy'?<button className="start" onClick={()=>setDifficulty('hard')}>Выбрать сложный режим</button>:
   <button className="start" disabled={!playable} onClick={start}>{busy?'Загрузка…':waiting?'Проверяем участие':difficulty==='hard'?'Начать сложную партию':'Начать игру'}</button>)}
  </div>
 </main>;
}
