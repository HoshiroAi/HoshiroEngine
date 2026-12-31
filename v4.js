// SPDX-License-Identifier: Apache-2.0
// Локальная надстройка. Файлы остаются в памяти вкладки до закрытия чата.
'use strict';
window.hoshiroOptions=(()=>{
  const params=document.currentScript.dataset;
  const by=id=>document.getElementById(id);
  function choose(label,entries,value){
    const row=document.createElement('label');
    const control=document.createElement('select');
    row.textContent=label;
    for(const [key,text] of entries){
      const o=document.createElement('option');
      o.textContent=text; o.value=key; control.append(o);
    }
    control.value=value;
    if(!control.value)control.selectedIndex=0;
    row.append(control);
    by('limit').closest('label').after(row);
    return control;
  }
  const temps=new Set([0,.3,.6,.8,1,1.2,Number(params.temp)]);
  const temp=choose('Температура',[...temps].sort((a,b)=>a-b).map(n=>[n,n===0?'0 · жадный выбор':String(n)]),String(Number(params.temp)));
  const effortList=[['off','Отключить'],['low','Низкая'],['high','Высокая']];
  if(params.family==='glimmer')effortList.shift();
  if(['glimmer','qwen38'].includes(params.family))effortList.push(['xhigh','Максимальная']);
  const effort=choose('Глубина рассуждения',effortList,params.effort);
  let picked,file,thread,reading=false;
  function refresh(item,pending){
    thread=item;
    if(!picked)return;
    const attached=item?.file;
    picked.textContent=attached?'× '+attached.name:'＋ Прикрепить изображение';
    picked.title=attached?'Убрать изображение':'PNG, JPEG или WebP до 10 МиБ';
    picked.disabled=pending||reading;
  }
  if(params.vision==='1'){
    file=document.createElement('input'); file.type='file'; file.accept='image/png,image/jpeg,image/webp'; file.hidden=true;
    picked=document.createElement('button');picked.type='button';
    by('input').before(picked,file);
    picked.onclick=()=>{
      if(thread.file){delete thread.file;refresh(thread,false)}
      else file.click();
    };
    file.onchange=()=>{
      const f=file.files[0], owner=thread;
      file.value='';
      if(!f)return;
      if(f.size>10*1024*1024||!file.accept.split(',').includes(f.type)){
        by('status').textContent='Выберите PNG, JPEG или WebP до 10 МиБ.';
        return;
      }
      const reader=new FileReader();
      reading=true;refresh(thread,false);
      reader.onerror=()=>{by('status').textContent='Не удалось прочитать файл.'};
      reader.onload=()=>{owner.file={name:f.name,url:reader.result}};
      reader.onloadend=()=>{reading=false;refresh(thread,!!active)};
      reader.readAsDataURL(f);
    };
  }
  function prepare(req,history){
    req.reasoning_effort=effort.value;
    req.temperature=Number(temp.value);
    const turns=history.filter(m=>!m.skip);
    // В одном запросе поддерживается только последнее вложение.
    for(let i=turns.length-1;i>=0;i--){
      const m=turns[i];
      if(!m.file)continue;
      req.messages[i+req.messages.length-turns.length].content=[
        {type:'image_url',image_url:{url:m.file.url}},{type:'text',text:m.content}];
      break;
    }
  }
  return {refresh,prepare,loading:()=>reading};
})();
