// One background worker per party. No input or animation waits on this promise.
const unavailable=()=>new Error('Фоновая проверка недоступна. Начните новую партию.');

export function createGameProof(challenge,{signal,url='assets/proof-worker.js',createWorker,timeoutMs=90000}={}){
 let worker=null,timer=null,status='pending',value=null,error=null,resolve,reject;
 const promise=new Promise((yes,no)=>{resolve=yes;reject=no;});
 // A worker can fail before the game ends. Keep the original promise rejected
 // for finish/prove, while avoiding an unhandled background rejection.
 promise.catch(()=>{});
 const cleanup=()=>{
  if(timer!==null){clearTimeout(timer);timer=null;}
  signal?.removeEventListener('abort',cancel);
  if(worker){worker.onmessage=null;worker.onerror=null;worker.onmessageerror=null;worker.terminate();worker=null;}
 };
 const settle=(next,solution,failure)=>{
  if(status!=='pending')return;
  status=next;value=solution;error=failure;cleanup();
  if(next==='fulfilled')resolve(solution);else reject(failure);
 };
 function cancel(){
  const failure=new Error('Фоновая проверка отменена.');failure.name='AbortError';
  settle('cancelled',null,failure);
 }
 const task={promise,cancel,get status(){return status;},get value(){return value;},get error(){return error;}};
 if(signal?.aborted){cancel();return task;}
 try{
  if(!challenge||typeof challenge!=='object'||!challenge.parameters)throw unavailable();
  const factory=createWorker||(target=>new Worker(target));
  worker=factory(url);
  worker.onmessage=event=>{
   if(status!=='pending')return;
   const data=event.data,solution=data?.solution;
   if(data?.type!=='solution'||!solution||!Number.isInteger(solution.counter)||solution.counter<0||
    typeof solution.derivedKey!=='string'||!/^[0-9a-f]{64}$/i.test(solution.derivedKey)){
    settle('rejected',null,unavailable());return;
   }
   settle('fulfilled',solution,null);
  };
  worker.onerror=event=>{event.preventDefault?.();settle('rejected',null,unavailable());};
  worker.onmessageerror=()=>settle('rejected',null,unavailable());
  signal?.addEventListener('abort',cancel,{once:true});
  if(signal?.aborted){cancel();return task;}
  timer=setTimeout(()=>settle('rejected',null,unavailable()),timeoutMs);
  worker.postMessage({type:'solve',challenge});
 }catch{
  settle('rejected',null,unavailable());
 }
 return task;
}
