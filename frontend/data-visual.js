function make(tag,cls,text){
  const element=document.createElement(tag);
  if(cls) element.className=cls;
  if(text!=null) element.textContent=text;
  return element;
}
function short(row){ return row.key.split('-').at(-1); }
function dot(row,state,text,select){
  const button=make('button','chart-mark '+state,text);
  button.type='button';
  button.dataset.plotKey=row.key;
  button.setAttribute('aria-label',row.key+' '+row.cohort);
  button.title=row.key+' · '+row.cohort;
  button.addEventListener('click',()=>select(row.key));
  return button;
}
function bar(amount,cls){
  const span=make('span',cls);
  span.style.width=`${Math.max(0,Math.min(1,amount))*100}%`;
  return span;
}
export function draw(target,rows,preview,select){
  target.replaceChildren();
  if(!rows.length){ target.append(make('p','empty','当前筛选没有可绘制单据。')); return; }
  const limit=Math.max(1,...rows.map(row=>row.upper));
    const time = make('div','tide-scale'); for(const label of [0,8,16,24,32,40]) time.append(make('span','',`${label}h`));
    target.append(time);
    for(const row of rows.slice().sort((a,b)=>a.remaining_hours-b.remaining_hours).slice(0,11)){
      const track=make('div','tide-track');
      const mark=dot(row,row.status,short(row),select);
      mark.style.setProperty('--start', Math.max(0,Math.min(88,row.remaining_hours/42*100))+'%');
      mark.style.setProperty('--span', Math.min(100,Math.max(12,row.forecast/46*42))+'%');
      track.append(mark); target.append(track);
    }
}
