import {useEffect,useRef} from 'react';

// Every game fits its actual remaining arena, after controls and native insets.
export function useGameLayout(){
 const arena=useRef(null);
 useEffect(()=>{
  const tg=window.Telegram?.WebApp,element=arena.current;
  let frame=null;
  const fit=()=>{
   frame=null;
   const height=Math.min(window.innerHeight,tg?.viewportStableHeight||window.innerHeight);
   document.documentElement.style.setProperty('--app-height',`${height}px`);
   if(element)element.style.setProperty('--arena-height',`${element.clientHeight}px`);
  };
  const schedule=()=>{if(frame===null)frame=requestAnimationFrame(fit);};
  fit();
  const observer=typeof ResizeObserver==='undefined'?null:new ResizeObserver(schedule);
  if(element)observer?.observe(element);
  window.addEventListener('resize',schedule);tg?.onEvent?.('viewportChanged',schedule);
  return()=>{observer?.disconnect();cancelAnimationFrame(frame);window.removeEventListener('resize',schedule);tg?.offEvent?.('viewportChanged',schedule);};
 },[]);
 return arena;
}
