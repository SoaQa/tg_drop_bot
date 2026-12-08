import React,{useEffect,useRef,useState} from 'react';
import {newLocalGame,stepLocal,RATE} from './local_engine.mjs';
import {drawLocalFrog} from './local_draw.mjs';
import {drawArena} from './invaders.jsx';
import {encodeFrame,validateWire} from './local_wire.mjs';
import {createGameProof} from './game_proof_client.mjs';
import {queueFrogJump,frogHopAnimating,HOP_ANIMATION_MS} from './local_frog_runtime.mjs';

export function LocalGames(){
 const tg=window.Telegram?.WebApp,free=location.pathname.endsWith('/play/');
 const version=document.querySelector('meta[name="game-client-version"]')?.content||'';
 const giveaway=free?0:Number(new URLSearchParams(location.search).get('giveaway'));
 const auth={initData:tg?.initData||'',clientVersion:version};
 const [kind,setKind]=useState('frog'),[difficulty,setDifficulty]=useState('easy');
 const [busy,setBusy]=useState(false),[view,setView]=useState(null),[message,setMessage]=useState('');
 const [registered,setRegistered]=useState(false);
 const canvas=useRef(null),run=useRef(null),held=useRef(new Map()),generation=useRef(0);
 const lifetime=useRef(new AbortController()),requests=useRef(new Set()),mounted=useRef(true);
 const pendingStart=useRef(null);
 const viewKey=useRef(''),wake=useRef(()=>{}),hop=useRef({from:0,to:0,at:0});
 const playing=view?.status==='playing',locked=busy||playing;
 const axis=()=>Number([...held.current.values()].includes('right'))-Number([...held.current.values()].includes('left'));
 const fire=()=>[...held.current.values()].includes('fire');

 function refresh(){
  const g=run.current?.game;if(!g)return;
  const left=Math.min((g.kind==='invaders'?80:120)-g.tick/RATE,(run.current.deadline-performance.now())/1000);
  const next={status:g.status,lives:g.lives,seconds:Math.max(0,Math.ceil(left)),rows:g.rows};
  const key=JSON.stringify(next);if(key!==viewKey.current){viewKey.current=key;setView(next);}
 }
 async function post(action,data,signal){
  // Retries use the exact same sealed chunk, sequence and finish request.
  const body=JSON.stringify({...auth,...data});let retries=0;
  const deadline=performance.now()+(action==='start'?60_000:125_000);
  while(!signal.aborted&&performance.now()<deadline){
   const controller=new AbortController();requests.current.add(controller);
   const abort=()=>controller.abort();signal.addEventListener('abort',abort,{once:true});
   const timeout=setTimeout(()=>controller.abort(),5000);
   try{
    const response=await fetch(new URL(`replay/${action}`,location.href),{
     method:'POST',headers:{'Content-Type':'application/json'},body,signal:controller.signal,
    });
    if(!response.ok){
     const error=new Error(await response.text());error.retryable=response.status>=500||response.status===429;
     if(action==='start'&&response.status===429){
      error.retryAfter=Math.max(0,Math.min(3000,Number(response.headers.get('Retry-After'))*1000||0));
      if(mounted.current&&!signal.aborted)setMessage('Сейчас много запусков. Жду свободного места...');
     }
     throw error;
    }
    return await response.json();
   }catch(error){
    if(signal.aborted)throw error;
    if(!error.retryable&&error.name!=='AbortError'&&!(error instanceof TypeError))throw error;
    const backoff=Math.min(2000,250*2**Math.min(retries++,3));
    const delay=action==='start'?Math.min(3000,Math.max(backoff,error.retryAfter||0)+100+Math.random()*250):backoff;
    await new Promise(resolve=>{const timer=setTimeout(done,delay);
     function done(){clearTimeout(timer);signal.removeEventListener('abort',done);resolve();}signal.addEventListener('abort',done,{once:true});});
   }finally{clearTimeout(timeout);signal.removeEventListener('abort',abort);requests.current.delete(controller);}
  }
  throw Error('Время ожидания истекло. Начните новую партию.');
 }
 async function offer(signal){
  if(free)return;
  const response=await fetch(new URL('api/options',location.href),{
   method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...auth,giveaway}),signal,
  });
  if(!response.ok)throw Error(await response.text());
  const value=await response.json();if(mounted.current){setRegistered(value.registered);if(value.registered)setDifficulty('hard');}
 }
 useEffect(()=>{
  mounted.current=true;
  if(!free)offer(lifetime.current.signal).catch(error=>{if(mounted.current&&!lifetime.current.signal.aborted)setMessage(error.message);});
  return()=>{mounted.current=false;generation.current++;lifetime.current.abort();pendingStart.current?.abort();run.current?.abort.abort();for(const controller of requests.current)controller.abort();};
 },[]);
 function reset(){
  generation.current++;pendingStart.current?.abort();pendingStart.current=null;run.current?.abort.abort();run.current=null;held.current.clear();
  viewKey.current='';setView(null);setBusy(false);setMessage('');wake.current();
 }
 async function start(){
  reset();const id=generation.current,abort=new AbortController();pendingStart.current=abort;setBusy(true);
  try{
   const bytes=crypto.getRandomValues(new Uint8Array(24));
   const requestId=Array.from(bytes,value=>value.toString(16).padStart(2,'0')).join('');
   const reply=await post('start',{game:kind,difficulty,giveaway,requestId},abort.signal);
   if(!mounted.current||generation.current!==id)return;
   const game=newLocalGame(reply.config);
   const r={game,grants:reply.grants,ticket:reply.ticket,wire:validateWire(reply.wire),seq:0,events:[],inputs:new Map(),
    inFlight:false,finished:false,rendered:false,abort,id,deadline:performance.now()+reply.seconds*1000};
   run.current=r;
   if(reply.proof){
    const url=new URL(`assets/proof-worker.js?v=${encodeURIComponent(version)}`,location.href);
    r.proofTask=createGameProof(reply.proof,{signal:abort.signal,url});
    r.proofPromise=r.proofTask.promise;
    r.proofPromise.then(solution=>{r.proofSolution=solution;},error=>{
     r.proofError=error;
     if(run.current===r&&!r.finished&&!r.abort.signal.aborted&&error.name!=='AbortError')setMessage(error.message);
    });
   }
   pendingStart.current=null;
   hop.current={from:game.y||0,to:game.y||0,at:performance.now()};
   setMessage('');setBusy(false);refresh();wake.current();
  }catch(error){if(mounted.current&&generation.current===id){setBusy(false);setMessage(error.message);}}
 }
 function input(jump=false){
  const r=run.current;if(!r||r.game.status!=='playing')return;
  if(r.game.kind==='frog'){if(jump)queueFrogJump(r);return;}
  const tick=r.game.tick+1,value=[tick,axis(),fire()];
  const last=r.events.at(-1);
  if(last?.[0]===tick)r.events[r.events.length-1]=value;else r.events.push(value);
  r.inputs.set(tick,value);
 }
 function finishResult(r,reply){
  r.finished=true;r.proofTask?.cancel();
  if(reply.verified&&r.game.status==='won'){
   setMessage(free?'Победа подтверждена сервером!':reply.registration==='registered'?'Ваше участие засчитано.':'Победа подтверждена. Бот сообщит результат проверки подписки.');
   if(!free)offer(r.abort.signal).catch(()=>{});
  }else if(reply.status==='lost')setMessage(r.game.kind==='frog'?'Попадание! Попробуйте ещё.':'Корабль сбит. Попробуйте ещё раз.');
  else if(reply.status==='expired')setMessage('Время вышло. Начните новую партию.');
  else setMessage('Сервер не подтвердил прохождение. Начните новую партию.');
 }
 async function sync(){
  const r=run.current;if(!r||r.inFlight||r.finished)return;
  r.inFlight=true;
  const action=r.game.status==='playing'?'checkpoint':'finish',until=r.game.tick;
  if(action==='finish')setBusy(true);
  const events=r.events.filter(a=>a[0]<=until);
  try{
   let reply=await post(action,{ticket:r.ticket,seq:r.seq,until,
    nonce:r.wire.nonce,frame:encodeFrame(r.game.kind,events,r.wire),opened:r.rendered===true,
    ...(r.proofSolution&&!r.proofAccepted?{proof:r.proofSolution}:{})},r.abort.signal);
   if(run.current!==r)return;
   r.seq=reply.seq;r.events=r.events.filter(a=>a[0]>until);
   if(reply.proofAccepted===true)r.proofAccepted=true;
   if(reply.grants){r.wire=validateWire(reply.wire);Object.assign(r.grants,reply.grants);setMessage(r.proofError?.message||'');}
   if(action==='finish'){
    if(reply.status==='proof-pending'){
     if(!r.proofPromise)throw Error('Фоновая проверка недоступна. Начните новую партию.');
     r.wire=validateWire(reply.wire);setMessage('Игра пройдена. Завершаю фоновую проверку...');
     const solution=await r.proofPromise;
     if(run.current!==r||r.abort.signal.aborted)return;
     reply=await post('prove',{ticket:r.ticket,seq:r.seq,until,nonce:r.wire.nonce,proof:solution},r.abort.signal);
     if(run.current!==r)return;
     r.seq=reply.seq;
    }
    finishResult(r,reply);
   }
  }catch(error){if(run.current===r&&!r.abort.signal.aborted){r.game.status='error';r.finished=true;r.proofTask?.cancel();setMessage(error.message);refresh();wake.current();}}
  finally{r.inFlight=false;if(run.current===r){if(action==='finish')setBusy(false);if(!r.finished&&r.game.status!=='playing')sync();}}
 }
 useEffect(()=>{
  const interval=setInterval(()=>{
   const r=run.current;
   if(r&&!r.finished&&performance.now()>=r.deadline){
    r.abort.abort();r.game.status='expired';r.finished=true;setMessage('Время партии истекло. Начните заново.');refresh();wake.current();
   }else if(!document.hidden)sync();
  },2000);
  function key(event){
   const r=run.current;if(!r||r.game.status!=='playing'||event.repeat)return;
   const name={ArrowLeft:'left',ArrowRight:'right',Space:'fire'}[event.code];
   if(r.game.kind==='frog'){
    if(event.type==='keydown'&&['Space','Enter','ArrowUp'].includes(event.code)){event.preventDefault();input(true);}return;
   }
   if(!name)return;event.preventDefault();
   if(event.type==='keydown')held.current.set(event.code,name);else held.current.delete(event.code);input();
  }
  const release=()=>{held.current.clear();input();};
  window.addEventListener('keydown',key);window.addEventListener('keyup',key);window.addEventListener('blur',release);
  document.addEventListener('visibilitychange',release);
  return()=>{clearInterval(interval);window.removeEventListener('keydown',key);window.removeEventListener('keyup',key);
   window.removeEventListener('blur',release);document.removeEventListener('visibilitychange',release);};
 },[]);
 useEffect(()=>{
  let frame=null,previous=performance.now(),accumulator=0;
  function draw(now){
   frame=null;if(document.hidden)return;
   const r=run.current,game=r?.game;
   accumulator+=Math.min(.25,(now-previous)/1000);previous=now;
   if(game?.status==='playing'){
    while(accumulator>=1/RATE){
     const old=game.y,action=r.inputs.get(game.tick+1);
     if(!stepLocal(game,r.grants,action)){accumulator=0;setMessage('Восстанавливаю связь...');break;}
     r.inputs.delete(game.tick);
     accumulator-=1/RATE;
     if(game.kind==='frog'&&game.y!==old)hop.current={from:old,to:game.y,at:now};
     if(game.status!=='playing'){held.current.clear();setMessage(game.status==='won'?'Победа! Проверяем результат...':'Проверяем результат...');sync();break;}
    }
    refresh();
   }
   const g=game||newLocalGame(kind==='frog'?{kind,difficulty,rows:7,lanes:[]}:
    {kind,difficulty,aliens:Array.from({length:10},(_,i)=>[i,96+i%5*32,49+Math.floor(i/5)*25]),direction:1});
   if(canvas.current){
    if(g.kind==='frog'){
     const h=hop.current,progress=Math.min(1,Math.max(0,(now-h.at)/HOP_ANIMATION_MS));
     drawLocalFrog(canvas.current,g,game?h.from+(h.to-h.from)*progress:g.y);
    }else{
     const active=g.status==='playing',speed=(g.difficulty==='hard'?48:29)+(g.initial-g.aliens.length)*(g.difficulty==='hard'?2.6:1.8);
     const ship=active?Math.max(12,Math.min(308,g.ship+axis()*182*accumulator)):g.ship;
     drawArena(canvas.current,{...g,fleetVx:g.direction*speed},ship,active?accumulator:0,g.fire&&g.tick%7<2);
    }
    // Observable client telemetry only; a modified client can forge this flag.
    if(game&&run.current===r)r.rendered=true;
   }
   if(game?.status==='playing'||frogHopAnimating(game,hop.current,now))frame=requestAnimationFrame(draw);
  }
  const kick=()=>{previous=performance.now();accumulator=0;if(frame===null&&!document.hidden)frame=requestAnimationFrame(draw);};
  wake.current=kick;
  const visibility=()=>{if(document.hidden){cancelAnimationFrame(frame);frame=null;}else kick();};
  document.addEventListener('visibilitychange',visibility);kick();
  return()=>{cancelAnimationFrame(frame);document.removeEventListener('visibilitychange',visibility);wake.current=()=>{};};
 },[kind,difficulty]);
 function control(name,label,symbol){
  const release=event=>{if(held.current.delete(event.pointerId))input();};
  return <button aria-label={label} disabled={!playing} className={name==='fire'?'fire':''}
   onPointerDown={event=>{event.preventDefault();event.currentTarget.setPointerCapture(event.pointerId);held.current.set(event.pointerId,name);input();}}
   onPointerUp={release} onPointerCancel={release} onLostPointerCapture={release}>{symbol}</button>;
 }
 const invaders=kind==='invaders';
 return <div className="captcha-picker">
  <div className="captcha-game-tabs" role="group" aria-label="Игра">
   <button disabled={locked} aria-pressed={!invaders} onClick={()=>{reset();setKind('frog');}}>Лягушка</button>
   <button disabled={locked} aria-pressed={invaders} onClick={()=>{reset();setKind('invaders');}}>Space Invaders</button>
  </div>
  <main className={invaders?'invaders':undefined} onPointerDown={event=>{
   if(!invaders&&!event.target.closest('button,a,input'))input(true);
  }}>
   <h1>{invaders?'Space Invaders':'Лягушка на дороге'}</h1>
   <div className="mode mode-buttons" role="group" aria-label="Сложность">
    <button disabled={locked||(!free&&registered)} aria-pressed={difficulty==='easy'} onClick={()=>{reset();setDifficulty('easy');}}>Лёгкий</button>
    <button disabled={locked||(!free&&!registered)} aria-pressed={difficulty==='hard'} onClick={()=>{reset();setDifficulty('hard');}}>Сложный</button>
   </div>
   {invaders?<div className="invaders-hud"><span>Жизни: {view?.lives??3}</span><span>{view?.seconds??80} с</span></div>:<p className="intro">Тап или пробел: один прыжок вперёд.</p>}
   <div className={invaders?'invaders-arena':'board'} style={!invaders?{aspectRatio:`7/${view?.rows||7}`}:{}}>
    <div className={invaders?'invaders-board':undefined} style={!invaders?{height:'100%'}:{}}>
     <canvas ref={canvas} width={invaders?320:420} height={invaders?368:420} aria-label={invaders?'Поле космического боя':'Прыгнуть вперёд'}/>
    </div>
   </div>
   {invaders&&<div className="invaders-controls">{control('left','Влево','←')}{control('fire','Стрелять','Огонь')}{control('right','Вправо','→')}</div>}
   <p className="status" role="status">{message}</p>
   {playing?<button className="start" onClick={reset}>Начать заново</button>:
    <button className="start" disabled={busy||!auth.initData||(!free&&registered&&difficulty==='easy')} onClick={start}>{busy?'Загрузка...':'Начать игру'}</button>}
  </main>
 </div>;
}
