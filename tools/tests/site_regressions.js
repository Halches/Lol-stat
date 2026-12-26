// Проверка обработчиков шаблона на искусственных матчах. Сеть и DOM заменены заглушками.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../template.html'), 'utf8');
const code = source.split('<script>')[1].split('</script>')[0]
  .replace('/*META*/', '{ranks:[]}')
  .replace('/*ICONS*/', '{names:{},c:{},i:{},r:{},s:{},inames:{},snames:{},rnames:{}}');
const elements = {}, responses = [], nav = [...source.matchAll(/<button data-view="stats" data-tab="(\w+)"/g)]
  .map(([,tab]) => ({dataset:{tab}}));
const document = {
  documentElement: {dataset:{}}, addEventListener(){},
  querySelectorAll: selector => selector.includes('[data-tab]') ? nav : [],
  querySelector: () => document.getElementById('review'),
  getElementById(id) {
    if (id.startsWith('g-EUW1_') && !elements.games.innerHTML.includes('id="' + id + '"')) return null;
    return elements[id] ??= {
      value:'', innerHTML:'', dataset:{}, handlers:{},
      addEventListener(name, fn) { (this.handlers[name] ??= []).push(fn); },
      classList:{toggle(){}, add(){}, remove(){}}, scrollIntoView(){}, querySelectorAll:()=>[]
    };
  }
};
async function scenarios() {
  const game = (i, win, pos, early) => {
    const m = {who:'halch', c:'Lux', team:100, pos, win, early_d:early, k:3, d:2, a:1,
      dpos:[[4,100,200,'jungle','Ashe']], deaths:[4,7], items:[], sums:[], diffs:{},
      kp:50, csm:7, vsm:1, cw:1, share:25, tr:2};
    const me = [m, {...m, who:'drv', c:'Sett', pos:'TOP'}];
    return {id:'EUW1_'+i, ck:0, start:Date.now()-i*3600000, dur:21, q:420, ver:'16.1', me,
      parts:me.map(p=>({...p, me:p.who, n:p.who, cs:100, dmg:1000, g:2000}))};
  };
  GAMES = [game(1,true,'JUNGLE',2),game(2,false,'MIDDLE',0),game(3,true,'MIDDLE',2),game(4,true,'MIDDLE',2)];
  GBY = Object.fromEntries(GAMES.map(g=>[g.id,g]));
  Object.assign(st,{who:'duo',tab:'goals'});
  render();
  assert.equal(st.tab,'sum');
  assert.equal(nav.filter(b=>b.hidden).length,10);
  assert.ok(nav.find(b=>b.dataset.tab==='goals').hidden);
  assert.equal(nav.find(b=>b.dataset.tab==='games').hidden,false);
  Object.assign(st,{who:'halch',tab:'goals'});
  render();
  assert.equal(nav.find(b=>b.dataset.tab==='goals').hidden,false);
  assert.match($('ganks').innerHTML,/4 смертей.*1,00 за игру/);
  assert.match($('notes').innerHTML,/без них 0%/);
  st.res='win';
  render();
  assert.doesNotMatch($('notes').innerHTML,/null%|без них/);
  assert.match($('activity').innerHTML,/Сейчас серия: 1 победа подряд/);
  assert.match($('tilt').innerHTML,/После поражения.*?100% · 1 игр/);
  $('gsearch').value='несуществующий чемпион';
  $('gsearch').handlers.input[0]();
  const {id,parts}=GAMES[0];
  assert.equal($('g-'+id),null);
  $('lastbtn').onclick();
  assert.equal($('gsearch').value,'');
  assert.ok($('g-'+id).open);
  const good={id,parts,gd:[0,100],xd:[0,50],kev:[],obev:[],win100:true};
  responses.push([], [{...good,gd:null}], [good]);
  const d={dataset:{id},querySelectorAll:()=>[]};
  await $('games').handlers.toggle[0]({target:{open:true,querySelector:()=>d}});
  assert.match(d.innerHTML,/data-retry/);
  const retry=()=>$('games').handlers.click[0]({target:{closest:()=>({closest:()=>d})}});
  await retry();
  assert.match(d.innerHTML,/data-retry/);
  assert.equal(GAMES[0].loaded,false);
  await retry();
  assert.match(d.innerHTML,/Итог/);
  assert.ok(GAMES[0].loaded);
  assert.equal(responses.length,0);

  // Поздний ответ для одного из двух участников не должен изменить карточку другого.
  let finish,stream;
  const panel=$('review');
  panel.dataset.id=id;
  SAMPLE_STATE='on';
  SAMPLE=(_,options)=>new Promise(resolve=>{finish=resolve;stream=options.onText});
  $('crq-'+id).value='Вопрос первого';
  const pending=reviewGame(id);
  st.who='drv';render();renderCR(panel);
  assert.doesNotMatch(panel.innerHTML,/Вопрос первого/);
  $('crq-'+id).value='Вопрос второго';
  SAMPLE=async()=>({text:'Ответ второму'});
  await reviewGame(id);
  stream({text:'Черновик первого'});
  assert.match(panel.innerHTML,/Ответ второму/);
  finish({text:'Ответ первому'});
  await pending;
  assert.match(panel.innerHTML,/Ответ второму/);
  assert.doesNotMatch(panel.innerHTML,/первому|первого/);
  st.who='halch';render();renderCR(panel);
  assert.match(panel.innerHTML,/Ответ первому/);
  assert.doesNotMatch(panel.innerHTML,/второму|второго/);
}
vm.runInNewContext(code+'\n('+scenarios.toString()+')()', {
  assert, document, nav, responses, window:{}, addEventListener(){}, setTimeout(){}, AbortController,
  fetch:url=>url.startsWith('data/d-')?Promise.resolve({ok:true,json:()=>responses.shift()}):new Promise(()=>{})
}, {filename:'tools/template.html'}).catch(error=>{console.error(error);process.exitCode=1});
