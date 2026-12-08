import {replay} from './local_engine.mjs';
let raw='';
for await(const chunk of process.stdin){raw+=chunk;if(raw.length>256_000)throw Error('too large');}
try{
 const {config,grants,actions,until}=JSON.parse(raw);
 process.stdout.write(JSON.stringify(replay(config,grants,actions,until)));
}catch{process.stderr.write('invalid replay');process.exitCode=2;}
