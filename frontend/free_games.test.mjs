import test from 'node:test';
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
import {runInNewContext} from 'node:vm';
import {buildSync} from 'esbuild';

const code=buildSync({entryPoints:[fileURLToPath(new URL('./src.jsx',import.meta.url))],
 bundle:true,write:false,format:'cjs',external:['react','react-dom/client']}).outputFiles[0].text;

function fixture(){
 let root,scope,index;
 const hooks=new Map(),sockets=[],requests=[];
 const react={
  createElement:(type,props,...children)=>({type,props:{...props,children}}),
  useState(initial){const values=hooks.get(scope),id=index++;
   if(!(id in values))values[id]=initial;
   return [values[id],value=>{values[id]=typeof value==='function'?value(values[id]):value;}];},
  useRef(initial){const values=hooks.get(scope);return values[index++]??={current:initial};},
  useEffect(){},
 };
 class Socket{
  static OPEN=1;
  sent=[];readyState=1;bufferedAmount=0;
  constructor(){sockets.push(this);}
  send(raw){this.sent.push(JSON.parse(raw));}
  receive(value){this.onmessage({data:JSON.stringify(value)});}
  close(){this.readyState=3;this.onclose?.();}
 }
 const meta={'game-client-version':'fixture','free-game-selection':'enabled'};
 runInNewContext(code,{
  require:name=>name==='react'?react:{createRoot:()=>({render:value=>{root=value;}})},
  window:{Telegram:{WebApp:{initData:'fixture-auth',ready(){},expand(){}}},matchMedia:()=>({matches:false})},
  document:{querySelector:selector=>({content:meta[selector.split('"')[1]]}),getElementById:()=>({})},
  location:new URL('https://fixture.invalid/test/play/'),URL,URLSearchParams,performance,AbortController,
  WebSocket:Socket,setTimeout,clearTimeout,
  async fetch(url,{body}){const data=JSON.parse(body);requests.push({url,data});
   return Response.json({status:'won',difficulty:data.difficulty,rows:6,lanes:[],y:5,started:1,now:1});},
 });
 function* walk(node){
  if(!node||typeof node!=='object')return;
  if(typeof node.type==='function'){
   scope=node.type;index=0;if(!hooks.has(scope))hooks.set(scope,[]);
   yield* walk(node.type(node.props));return;
  }
  yield node;for(const child of node.props.children.flat())yield* walk(child);
 }
 const label=node=>node&&typeof node==='object'?node.props.children.flat().map(label).join(''):node??'';
 const button=name=>[...walk(root)].find(n=>n.type==='button'&&label(n)===name);
 return {button,sockets,requests,
  connect(){const socket=sockets.at(-1);socket.onopen();socket.receive({type:'ready'});return socket;},
 };
}

test('Free /game shows both games without giveaway options or registration requests',()=>{
 const app=fixture();
 assert.ok(app.button('Лягушка'));
 assert.ok(app.button('Space Invaders'));
 assert.equal(app.button('Лёгкий').props.disabled,false);
 assert.equal(app.button('Сложный').props.disabled,false);
 assert.equal(app.requests.length,0);
});

test('Free Frogger can repeat wins and switch difficulty without an attempt budget',async()=>{
 const app=fixture();
 for(let i=0;i<5;i++){
  const start=app.button(i?'Сыграть ещё':'Начать игру');
  assert.equal(start.props.disabled,false);await start.props.onClick();
 }
 assert.equal(app.requests.length,5);
 app.button('Сложный').props.onClick();
 assert.equal(app.button('Сложный').props['aria-pressed'],true);
 await app.button('Начать игру').props.onClick();
 assert.equal(app.requests.at(-1).data.difficulty,'hard');
});

test('Free Invaders can repeat easy and hard wins, with no registration or giveaway',async()=>{
 const app=fixture();app.button('Space Invaders').props.onClick();
 for(let i=0;i<5;i++){
  const hard=i%2===1;app.button(hard?'Сложный':'Лёгкий').props.onClick();
  const start=app.button(hard?'Начать сложную партию':'Начать игру');
  assert.equal(start.props.disabled,false);
  const pending=start.props.onClick(),socket=app.connect();await pending;
  const sent=socket.sent.at(-1);
  assert.equal(sent.action,'start');assert.equal(sent.game,'invaders');
  assert.equal(sent.giveaway,0);assert.equal(sent.difficulty,hard?'hard':'easy');
  socket.receive({type:'state',action:'start',state:{game:'invaders',status:'won',
   difficulty:sent.difficulty,ship:160,shipY:342,aliens:[],shots:[],lives:3,secondsLeft:60}});
  assert.equal(app.button('Лёгкий').props.disabled,false);
  assert.equal(app.button('Сложный').props.disabled,false);
 }
 assert.equal(app.sockets.length,5);assert.equal(app.requests.length,0);
});
