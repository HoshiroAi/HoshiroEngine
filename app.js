'use strict';
const $=id=>document.getElementById(id);
const model='hoshiro-qwen4-mid', base=location.origin+'/v1';
const narrow=()=>window.matchMedia('(max-width:860px)').matches;
const sessions=[];
let current,active=null;
function node(tag,text='',cls=''){
  const n=document.createElement(tag); n.textContent=text; n.className=cls; return n;
}
function icon(name){
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
  const use=document.createElementNS(svg.namespaceURI,'use');
  use.setAttribute('href','#'+name); svg.append(use); return svg;
}
function status(text){$('status').textContent=text}
function scroll(){ $('scroll').scrollTop=$('scroll').scrollHeight }
function fit(){
  $('input').style.height='auto';
  $('input').style.height=$('input').scrollHeight+'px';
  $('send').disabled=!active&&!$('input').value.trim();
}
function busy(value){
  active=value;
  window.hoshiroOptions?.refresh(current,!!active);
  $('send').replaceChildren(icon(active?'square':'arrow'));
  $('send').setAttribute('aria-label',active?'Остановить':'Отправить');
  for(const id of ['new','prefs','json','review'])$(id).disabled=!!active;
  document.querySelectorAll('nav button,.retry').forEach(b=>b.disabled=!!active);
  fit();
}
function menu(){
  $('threads').replaceChildren();
  for(const thread of sessions){
    const row=node('div','',thread===current?'current':'');
    const title=thread.messages[0]?.content||'Новый чат';
    const b=node('button',title.slice(0,70)); b.title=title.slice(0,150);
    b.onclick=()=>select(thread);
    const del=node('button','×','delete'); del.title='Удалить чат';
    del.setAttribute('aria-label','Удалить чат');
    del.onclick=()=>{
      if(active||thread.messages.length&&!confirm('Удалить этот чат?'))return;
      sessions.splice(sessions.indexOf(thread),1);
      if(thread!==current)menu();
      else if(sessions.length)select(sessions[0]);
      else fresh();
    };
    row.append(b,del);$('threads').append(row);
  }
}
function select(thread){
  if(active)return;
  if(current)current.draft=$('input').value;
  current=thread;
  window.hoshiroOptions?.refresh(current,false);
  $('input').value=thread.draft||'';
  if(narrow())document.body.classList.remove('toggle');
  status('');draw();fit();$('input').focus();
}
function fresh(){
  if(active)return;
  const item={messages:[]};sessions.unshift(item);select(item);
}
function format(target,text){
  // Текст модели не интерпретируется как HTML.
  target.replaceChildren();
  const parts=text.split('\x60\x60\x60');
  parts.forEach((part,i)=>{
    if(i%2){
      const pre=node('pre',part.replace(/^[a-zA-Z0-9_+#.-]*\n/,'').trimEnd());
      target.append(pre);return;
    }
    for(const bit of part.split(/(\*\*[^*\n]+\*\*|\x60[^\x60\n]+\x60)/g)){
      if(bit.startsWith('**')&&bit.endsWith('**')&&bit.length>4)target.append(node('b',bit.slice(2,-2)));
      else if(bit.startsWith('\x60')&&bit.endsWith('\x60')&&bit.length>2)target.append(node('code',bit.slice(1,-1)));
      else target.append(document.createTextNode(bit));
    }
  });
}
function bot(){
  const item=node('article');
  const head=node('div','','author');head.append(icon('star'),'Qwen4 Mid');
  const content=node('div','','content');item.append(head,content);
  $('feed').append(item);return content;
}
async function copy(b,text){
  const old=b.textContent;
  try{await navigator.clipboard.writeText(text);b.textContent='Скопировано'}
  catch{b.textContent='Нет доступа'}
  setTimeout(()=>b.textContent=old,1400);
}
function draw(){
  const messages=current.messages;
  menu();
  $('welcome').hidden=messages.length>0;
  $('feed').replaceChildren();
  let total=0;
  for(const [i,m] of messages.entries()){
    if(m.role==='user'){$('feed').append(node('article',(m.file?'▧ '+m.file.name+'\n':'')+m.content,'user'));continue}
    const content=bot();
    format(content,m.content||'Нет видимого ответа.');
    const bar=node('div','','actions');
    const btn=node('button','Копировать');btn.onclick=()=>copy(btn,m.content);bar.append(btn);
    if(i===messages.length-1){
      const retry=node('button','Повторить','retry');
      retry.onclick=()=>{
        if(active)return;
        messages.pop();const original=messages.pop();run(original.content,original.file);
      };
      bar.append(retry);
    }
    if(m.usage)total=m.usage.total_tokens;
    if(m.timings){
      const t=m.timings;
      const stats=node('span',t.tokens_per_second.toFixed(1)+' ток/с · '+(t.total_ms/1000).toFixed(2)+' с · '+m.usage.prompt_tokens+' + '+m.usage.completion_tokens+' ток.');
      stats.title='До первого токена '+Math.round(t.ttft_ms)+' мс. В выдачу входят токены рассуждения.';
      bar.append(stats);
    }
    if(m.note)bar.append(node('span',m.note));
    content.after(bar);
  }
  $('usage').textContent=total+' / 4096';scroll();
}
async function streamResponse(response,onEvent){
  if(!response.ok){
    const info=await response.json();
    throw Error(info.error?.message||'Ошибка сервера');
  }
  const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending='';
  while(true){
    const {value,done}=await reader.read();
    if(done)throw Error('Соединение прервано');
    pending+=value;
    const blocks=pending.split('\n\n');pending=blocks.pop();
    for(const block of blocks){
      if(!block.startsWith('data: '))continue;
      if(block==='data: [DONE]')return;
      const data=JSON.parse(block.slice(6));
      if(data.error)throw Error(data.error.message);
      onEvent(data);
    }
  }
}
async function run(text,file=current.file){
  if(!text||active||window.hoshiroOptions?.loading())return;
  const ctrl=new AbortController();
  const history=current.messages;
  const messages=history.filter(m=>!m.skip).map(({role,content})=>({role,content}));
  const system=$('system').value.trim();
  if(system)messages.unshift({role:'system',content:system});
  messages.push({role:'user',content:text});
  history.push({role:'user',content:text,file});delete current.file;
  $('input').value=''; status('');draw();busy(ctrl);
  const target=bot();target.append(node('span','Модель думает…','wait'));scroll();
  const response={role:'assistant',content:''};
  try{
    const req={model,messages,temperature:0,stream:true,stream_options:{include_usage:true},
      max_completion_tokens:Number($('limit').value),fit_context:true,review:$('review').checked,
      response_format:{type:$('json').checked?'json_object':'text'}};
    window.hoshiroOptions?.prepare(req,history);
    const result=await fetch(base+'/chat/completions',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(req),signal:ctrl.signal});
    await streamResponse(result,data=>{
      if(data.usage){response.usage=data.usage;response.timings=data.timings}
      const choice=data.choices[0];
      if(choice?.finish_reason==='length')response.note='Достигнут лимит ответа.';
      const piece=choice?.delta?.content;
      if(piece){
        const pane=$('scroll'),follow=pane.scrollHeight-pane.scrollTop-pane.clientHeight<110;
        if(!response.content)target.replaceChildren();
        response.content+=piece;target.append(document.createTextNode(piece));
        if(follow)scroll();
      }
    });
    if(response.note&&response.usage?.total_tokens>=4096)
      response.note='Контекст заполнен. Для продолжения начните новый чат.';
    if(!response.content)history.at(-1).skip=response.skip=true;
    history.push(response);
  }catch(e){
    if(ctrl.signal.aborted&&response.content){
      response.note='Остановлено';history.push(response);
    }else{
      history.pop();current.file=file;$('input').value=text;
      status(ctrl.signal.aborted?'Генерация остановлена.':e.message);
    }
  }finally{draw();busy(null);$('input').focus();health()}
}
function send(){
  if(active){active.abort();return}
  run($('input').value.trim());
}
async function health(){
  let h;
  try{h=await (await fetch('/health',{signal:AbortSignal.timeout(3000)})).json()}catch{}
  $('dot').classList.toggle('on',!!h?.ready);
  $('device').textContent=h?.device||'Локальный сервер';
  $('state').textContent=!h?.ready?'Нет подключения':h.busy?'Генерация':'Модель готова';
}
$('new').onclick=fresh;
$('send').onclick=send;
$('input').oninput=fit;
$('input').onkeydown=e=>{
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();if(!active)send()}
};
document.onkeydown=e=>{if(e.key==='Escape'&&active)active.abort()};
$('toggle').onclick=$('shade').onclick=()=>document.body.classList.toggle('toggle');
$('api').onclick=$('prefs').onclick=e=>{
  const api=e.currentTarget.id==='api';
  $('heading').textContent=api?'Подключение API':'Параметры';
  $('config').hidden=api;$('connection').hidden=!api;
  $('url').value=base;$('model').value=model;
  $('dialog').showModal();
};
$('copyApi').onclick=()=>copy($('copyApi'),base);
for(const button of $('suggest').children){
  const prompt=button.lastChild.textContent;
  button.lastChild.replaceWith(node('span',prompt));
  button.onclick=()=>{$('input').value=prompt;fit();$('input').focus()};
}
fresh();health();setInterval(health,6000);
