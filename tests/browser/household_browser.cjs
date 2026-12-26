/* Actual authenticated route HTML, three synthetic accounts. GET-only local render proof. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),http=require('node:http'),assert=require('node:assert/strict');
const {chromium}=require(process.argv[4]||'playwright');
const {qaBrowser}=require('../../scripts/qa-environment.cjs');
const fixtures=process.argv[2],out=process.argv[3],staticRoot=path.resolve(__dirname,'../../src/omakase/plus/static');
const states=['empty','create','join','join-preview','owner','owner-requests','member','error'];
const selectedStates=process.argv[5]?process.argv[5].split(','):states;const widths=process.argv[6]?process.argv[6].split(',').map(Number):[1440,2560,390,320];assert(selectedStates.every(state=>states.includes(state)));assert(widths.every(width=>[1440,2560,390,320].includes(width)));
const server=http.createServer((req,res)=>{const url=new URL(req.url,'http://fixture.invalid');if(req.method!=='GET'){res.writeHead(405);res.end();return;}if(url.pathname.startsWith('/plus/static/')){const file=path.resolve(staticRoot,url.pathname.slice('/plus/static/'.length));if(!file.startsWith(staticRoot+path.sep)||!fs.existsSync(file)){res.writeHead(404);res.end();return;}const name=path.basename(file);res.writeHead(200,{'content-type':name.endsWith('.css')?'text/css':name.endsWith('.js')?'application/javascript':name.endsWith('.woff2')?'font/woff2':'image/svg+xml'});res.end(name.endsWith('.js')&&name!=='household.js'?'':fs.readFileSync(file));return;}const state=url.pathname.slice(1);if(!states.includes(state)){res.writeHead(404);res.end();return;}res.writeHead(200,{'content-type':'text/html'});res.end(fs.readFileSync(path.join(fixtures,state+'.html')));});
(async()=>{fs.mkdirSync(out,{recursive:true});await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));const base='http://127.0.0.1:'+server.address().port,browser=await chromium.launch(qaBrowser()),receipts=[];try{
 for(const width of widths)for(const state of selectedStates){const context=await browser.newContext({viewport:{width,height:900},reducedMotion:'reduce'}),page=await context.newPage(),errors=[];let blocked=0;page.on('pageerror',error=>errors.push(error.name));await page.route('**/*',route=>{if(new URL(route.request().url()).origin!==base||route.request().method()!=='GET'){blocked++;return route.abort();}return route.continue();});await page.goto(base+'/'+state);await page.evaluate(()=>document.fonts.ready);
 const panels=page.locator('.main .group');assert(await panels.count()>0);assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false);const targets=await page.locator('.main .group button:visible,.main .group a.btn:visible,.main .set-save .btn:visible').evaluateAll(nodes=>nodes.map(node=>{const r=node.getBoundingClientRect();return {height:r.height,left:r.left,right:r.right};}));assert(targets.every(r=>r.height>=(width<860?44:36)&&r.left>=0&&r.right<=width+1),JSON.stringify({state,width,targets}));
 if(state==='create'){const summary=page.locator('.main details.more > summary');await summary.focus();await page.keyboard.press('Enter');assert(await page.getByText('A very long real inventory title with a season and subtitle that must wrap safely on phones',{exact:true}).isVisible());assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false);assert.equal(await page.locator('input[name=acquisition_requests]').isChecked(),false);assert.equal(await page.locator('input[name=members_can_add]').isChecked(),false);}
 if(state==='owner-requests'){
  const title='The Last Train Through the Cedar Mountains';
  const permission=page.getByLabel('Permissions for Alex',{exact:true});
  await permission.focus();await page.keyboard.press('Enter');
  assert(await page.getByRole('checkbox',{name:'Ask for titles, for you to approve'}).isChecked());
  assert(await page.getByRole('button',{name:'Save permissions',exact:true}).isVisible());
  assert(await page.getByRole('button',{name:'Approve '+title,exact:true}).isVisible());
  assert(await page.getByRole('button',{name:'Decline '+title,exact:true}).isVisible());
  assert(await page.getByText('TV · asked by Alex',{exact:true}).isVisible());
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false);
 }
 if(state==='member'){assert.equal(await page.getByRole('button',{name:'Create invitation',exact:true}).count(),0);assert.equal(await page.getByRole('button',{name:'Save library permissions',exact:true}).count(),0);assert(await page.getByRole('button',{name:'Leave household',exact:true}).isVisible());assert.equal(await page.getByText('person1@example.invalid',{exact:true}).count(),0);}
 if(state==='join-preview'){assert(await page.getByRole('heading',{name:'Join Shared Home?',exact:true}).isVisible());assert(await page.getByRole('button',{name:'Join household',exact:true}).isVisible());}
 if(state==='error')assert(await page.getByRole('alert').isVisible());
 await page.screenshot({path:path.join(out,`${state}-${width}.png`),fullPage:true});assert.equal(blocked,0);assert.deepEqual(errors,[]);receipts.push({width,state,actualAuthenticatedRouteHTML:true,noOverflow:true,pressTargets:true,keyboardInventory:state==='create',memberAdminHidden:state==='member',mutations:0,externalCalls:0,errors:0});await context.close();}
 fs.writeFileSync(path.join(out,'receipt.json'),JSON.stringify({method:'Actual new routes rendered using three synthetic authenticated sessions; local static render only, provider/adaptor integration not proven',receipts},null,2)+'\n');console.log(JSON.stringify({result:'PASS',scenarios:receipts.length,widths,states:selectedStates}));
 }finally{await browser.close();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}})().catch(error=>{console.error(error);server.closeAllConnections();server.close();process.exit(1);});
