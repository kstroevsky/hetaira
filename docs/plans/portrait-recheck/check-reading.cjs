const {JSDOM}=require(require.resolve('jsdom',{paths:['./frontend']}));
const fs=require('node:fs'),assert=require('node:assert/strict');
const dom=new JSDOM(fs.readFileSync('docs/plans/portrait-recheck/reading.html','utf8'),{runScripts:'dangerously'});
const d=dom.window.document;
const e=id=>d.getElementById(id);
let unique=new Set();
for(let s of [0,1,2,0])for(let i=0;i<3;i++){
  d.querySelectorAll('nav button')[s].click();
  e('lens').selectedIndex=i;e('lens').dispatchEvent(new dom.window.Event('change'));
  assert.equal(d.querySelectorAll('button[aria-pressed=true]').length,1)
  assert.equal(e('turns').children.length,[1,3,6][s]);
  assert.equal(d.querySelectorAll('[lang=ru]').length,[1,3,6][s]);
  for(let id of ['heading','account','limit','question'])assert.ok(e(id).textContent.length);
  unique.add(e('heading').textContent);
}
assert.equal(unique.size,9);
for(let i=0;i<=100;i+=5){e('mix').value=i;e('mix').dispatchEvent(new dom.window.Event('input'));assert.equal(e('result').textContent,Math.round((72/90)*i+(2/10)*(100-i))+'% → '+Math.round((9/10)*i+(27/90)*(100-i))+'% (+10 pp)')}
console.log('PASS',unique.size,'readings, reverse navigation, 21 common-weight comparisons');
