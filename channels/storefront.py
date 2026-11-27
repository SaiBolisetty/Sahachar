"""The pages a customer opens from a shop's link, as one coherent shop, in the customer's language.

Shop page: who the shop is (address, hours, delivery or pickup, UPI, a way to reach them), the
products as cards, Add and a − 1 + stepper, a cart bar, a checkout sheet asking name, number,
pickup or delivery. Sending lands the customer on their own order page, a link they keep.

Order page: where the order stands (sent, confirmed, being prepared, ready or on the way,
delivered), what is due, and once the shop has confirmed, Pay by UPI with a QR code and
"I have paid", which the owner confirms in their app. Then the invoice when the shop made one.

Everything is a plain HTML form underneath; the one fixed inline script on the shop page makes
the cart feel like a shop and its hash is in the page's policy. Prices on these pages are for
show: the server prices the order and the payment from the records.
"""
from __future__ import annotations

import base64
import hashlib
from html import escape
from typing import Any
from urllib.parse import quote

import segno

from mcp_server.util import inr, qty_str

from .page_words import LANG_NAMES, LANGS, WEEKDAYS, date_text, day_text, lang_of, moment_text, w

STYLE = """
.shop{max-width:720px;margin:0 auto}
.hero{background:var(--neelam);color:#fff;border-radius:22px 22px 0 0;padding:20px 20px 18px;box-shadow:0 24px 60px -30px rgba(50,35,15,.35)}
.hero .top{display:flex;align-items:center;gap:12px}
.hero .mark{flex:none;width:46px;height:46px;border-radius:14px;background:var(--haldi);color:var(--ink);font-family:var(--disp);font-weight:800;font-size:24px;display:grid;place-items:center}
.hero .biz{font-family:var(--disp);font-weight:700;font-size:21px;line-height:1.15}
.hero .kind{font-size:13.5px;opacity:.82;margin-top:1px}
.hero .sub{margin:14px 0 0;font-size:15px;line-height:1.45;opacity:.92}
.hero .facts{display:flex;flex-direction:column;gap:6px;margin-top:14px;font-size:14px;line-height:1.4}
.hero .facts div{display:flex;gap:8px}.hero .facts b{font-weight:600;opacity:.75;min-width:64px;font-size:12.5px;text-transform:uppercase;letter-spacing:.04em;padding-top:2px}
.sheetbody{background:#fff;border-radius:0 0 22px 22px;padding:14px 14px 22px;box-shadow:0 24px 60px -30px rgba(50,35,15,.35)}
.reach{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 14px}
.reach a{display:inline-flex;align-items:center;gap:6px;padding:8px 12px;border-radius:999px;border:1.5px solid var(--line);color:var(--ink);text-decoration:none;font-size:13.5px;font-weight:600;background:#fff}
.reach a.wa{border-color:#16794A;color:#16794A}
.err{margin:0 0 12px;padding:10px 12px;border-radius:10px;background:#FBE4E1;color:var(--kumkum);font-weight:600}
h2.sec{font-family:var(--disp);font-weight:700;font-size:13px;color:var(--ink3);margin:6px 0 10px;text-transform:uppercase;letter-spacing:.06em}
.catalogue{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin:0}
@media (min-width:560px){.catalogue{grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}}
.item{display:flex;flex-direction:column;background:#fff;border:1px solid var(--line);border-radius:16px;overflow:hidden;position:relative}
.item .pic{aspect-ratio:1;background:var(--soft);border-radius:0}
.item .pic img{width:100%;height:100%;object-fit:cover;display:block}
.item .nopic{width:100%;height:100%;display:grid;place-items:center;font-family:var(--disp);font-weight:800;font-size:44px;color:#fff;background:linear-gradient(135deg,#2a4aa6,#1D3A8A)}
.item .info{padding:10px 10px 2px;flex:1}
.item .name{font-weight:600;font-size:14.5px;line-height:1.3}
.item .price{font-family:var(--disp);font-weight:700;font-size:17px;margin-top:5px;font-variant-numeric:tabular-nums}
.item .price .unit{font-family:var(--body);font-weight:500;font-size:12.5px;color:var(--ink3)}
.item .buy{padding:8px 10px 10px}
.add{width:100%;padding:9px 8px;border:0;border-radius:10px;background:var(--haldi);color:var(--ink);font-family:var(--disp);font-weight:700;font-size:14.5px;cursor:pointer}
.stepper{display:none;align-items:center;justify-content:space-between;border:1.5px solid var(--neelam);border-radius:10px;overflow:hidden;background:#fff}
.stepper button{width:40px;height:36px;border:0;background:transparent;color:var(--neelam);font-family:var(--disp);font-weight:800;font-size:22px;line-height:1;cursor:pointer}
.stepper span{font-family:var(--disp);font-weight:700;font-size:15px;min-width:2.5em;text-align:center}
.item.in .add{display:none}.item.in .stepper{display:flex}
.item .qty{width:100%;padding:8px;border:1.5px solid var(--line);border-radius:10px;font:inherit;font-size:16px;text-align:center;margin-top:6px}
.js .item .qty{position:absolute;width:1px;height:1px;opacity:0;pointer-events:none;margin:0}
.left{font-size:12px;color:var(--ink3);margin-top:3px}.left.full{color:var(--kumkum);font-weight:600}
.soldout{display:block;text-align:center;padding:9px 8px;border-radius:10px;background:var(--soft);color:var(--ink3);font-weight:600;font-size:13.5px}
.item.off .pic{opacity:.55}
.wabtn{display:block;text-align:center;padding:9px 8px;border-radius:10px;background:var(--haldi-soft);color:var(--ink);text-decoration:none;font-family:var(--disp);font-weight:700;font-size:14px}
.cartbar{display:none;position:fixed;left:0;right:0;bottom:0;z-index:5;background:#fff;border-top:1px solid var(--line);box-shadow:0 -14px 40px -24px rgba(0,0,0,.5);padding:10px 14px calc(10px + env(safe-area-inset-bottom))}
.cartbar .inner{max-width:720px;margin:0 auto;display:flex;align-items:center;gap:12px}
.cartbar .sum{flex:1;min-width:0}.cartbar .sum b{display:block;font-family:var(--disp);font-weight:700;font-size:17px}.cartbar .sum span{color:var(--ink3);font-size:13px}
.cartbar .go{padding:12px 22px;border:0;border-radius:12px;background:var(--haldi);color:var(--ink);font-family:var(--disp);font-weight:700;font-size:16px;cursor:pointer}
.js .cartbar.show{display:block}.js .shop.padded{padding-bottom:90px}
.checkout{margin-top:18px;padding:18px 16px 20px;border-radius:16px;background:var(--soft);position:relative}
.checkout h2{font-family:var(--disp);font-weight:700;font-size:20px;color:var(--ink);margin:0}
.checkout .close{display:none;position:absolute;right:14px;top:14px;width:34px;height:34px;border:0;border-radius:50%;background:var(--soft);font-size:20px;cursor:pointer}
.summary{list-style:none;margin:12px 0 0;padding:0;border-top:1px solid var(--line)}
.summary li{display:flex;justify-content:space-between;gap:12px;padding:9px 0;border-bottom:1px solid var(--line);font-size:14.5px}
.summary li.total{font-family:var(--disp);font-weight:700;font-size:17px;border-bottom:0}
.summary li.muted{color:var(--ink3)}.summary .q{color:var(--ink3);font-size:13px;margin-left:6px}
.checkout label,.payform label{display:block;margin-top:12px;font-size:13.5px;color:var(--ink2);font-weight:600}
.checkout input,.checkout textarea,.payform input{display:block;width:100%;margin-top:4px;padding:11px 12px;border:1.5px solid var(--line);border-radius:12px;font:inherit;font-size:16px;background:#fff;color:var(--ink)}
.checkout input:focus,.checkout textarea:focus,.payform input:focus{outline:none;border-color:var(--neelam)}
.seg{display:flex;gap:8px;margin-top:6px}
.seg label{flex:1;margin:0;cursor:pointer}
.seg input{position:absolute;opacity:0;width:1px;height:1px;margin:0}
.seg span{display:block;text-align:center;padding:10px 8px;border-radius:12px;border:1.5px solid var(--line);background:#fff;font-weight:600;font-size:14.5px;color:var(--ink2)}
.seg input:checked+span{border-color:var(--neelam);color:var(--neelam);background:#EEF2FB}
.js .address.off{display:none}
.send,.paybtn{display:block;width:100%;margin-top:16px;padding:14px;border:0;border-radius:12px;background:var(--haldi);color:var(--ink);font-family:var(--disp);font-weight:700;font-size:18px;cursor:pointer;text-align:center;text-decoration:none}
.send:disabled{opacity:.5;cursor:default}
.fine{font-size:12.5px;color:var(--ink3);margin:10px 0 0;line-height:1.45}.fine a{color:var(--neelam)}
.empty{display:none;margin:10px 0 0;padding:10px 12px;border-radius:10px;background:#FBE4E1;color:var(--kumkum);font-weight:600}
.js .checkout{position:fixed;left:0;right:0;bottom:0;z-index:7;max-width:720px;margin:0 auto;border-radius:22px 22px 0 0;background:#fff;box-shadow:0 -20px 60px -20px rgba(0,0,0,.45);transform:translateY(110%);transition:transform .25s ease;max-height:92vh;overflow:auto;padding-bottom:calc(20px + env(safe-area-inset-bottom))}
.js .checkout.open{transform:none}.js .checkout .close{display:block}
.backdrop{display:none;position:fixed;inset:0;background:rgba(26,22,17,.45);z-index:6}.js .backdrop.show{display:block}
.steps{display:flex;justify-content:space-between;margin:4px 0 16px;padding:0;list-style:none;position:relative}
.steps::before{content:"";position:absolute;left:10%;right:10%;top:9px;height:2px;background:var(--line)}
.steps li{position:relative;flex:1;text-align:center;font-size:11.5px;color:var(--ink3);line-height:1.2}
.steps li::before{content:"";display:block;width:18px;height:18px;border-radius:50%;background:#fff;border:2px solid var(--line);margin:0 auto 6px;box-sizing:border-box}
.steps li.done::before{background:var(--patta);border-color:var(--patta)}
.steps li.now::before{background:var(--haldi);border-color:var(--haldi);box-shadow:0 0 0 4px var(--haldi-soft)}
.steps li.now{color:var(--ink);font-weight:700}
.state{padding:14px 16px;border-radius:14px;background:var(--haldi-soft);margin:0 0 14px}
.state b{font-family:var(--disp);font-weight:700;font-size:18px;display:block}
.state p{margin:4px 0 0;font-size:14.5px;line-height:1.45}
.state.good{background:#E3F3EA}.state.bad{background:#FBE4E1}
.block{margin-top:16px;padding:16px;border-radius:14px;border:1px solid var(--line)}
.block h3{font-family:var(--disp);font-weight:700;font-size:16px;margin:0 0 6px}
.block p{margin:4px 0 0;font-size:14.5px;line-height:1.45}
.qr{display:flex;flex-direction:column;align-items:center;gap:6px;margin:14px 0 4px}
.qr svg{width:180px;height:180px}
.qr .id{font-family:var(--disp);font-weight:700;font-size:16px;user-select:all}
.qr .cap{font-size:12.5px;color:var(--ink3)}
.told{padding:12px 14px;border-radius:12px;background:#E3F3EA;color:#0F5A36;font-weight:600;margin-top:12px;font-size:14.5px}
.amountbig{font-family:var(--disp);font-weight:800;font-size:40px;line-height:1;margin:6px 0 10px;text-align:center}
.inv-row{display:flex;justify-content:space-between;gap:12px;padding:11px 0;border-bottom:1px solid var(--line)}
.inv-row .n{font-weight:600}.inv-row .m{font-size:12.5px;color:var(--ink3);margin-top:2px;line-height:1.4}
.inv-row .a{font-family:var(--disp);font-weight:700;white-space:nowrap;font-variant-numeric:tabular-nums}
.parties{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin:4px 0 12px;font-size:14px}
.parties .k{font-size:11.5px;color:var(--ink3);text-transform:uppercase;letter-spacing:.05em;margin-bottom:2px}
.parties .v{font-weight:600}.parties div div{line-height:1.4}
.small{font-size:13px;color:var(--ink3)}
@media (max-width:560px){main{padding:0 0 32px}.hero,.sheetbody{border-radius:0}.hero{padding:18px 16px 16px}.sheetbody{padding:14px 12px 20px}
 .parties{grid-template-columns:1fr}.js .checkout{border-radius:22px 22px 0 0}}
@media print{body{background:#fff}main{max-width:none;padding:0}.hero{background:#fff;color:var(--ink);box-shadow:none;border-bottom:3px solid var(--haldi)}
 .hero .mark{background:#fff;border:2px solid var(--ink)}.sheetbody{box-shadow:none}.foot,.reach,.paybtn,.qr{display:none}}
"""

STYLE += """
.langs{display:flex;gap:4px;margin-left:auto;align-self:flex-start;background:rgba(255,255,255,.14);border-radius:999px;padding:3px}
.langs a{padding:4px 10px;border-radius:999px;color:#fff;text-decoration:none;font-size:13px;font-weight:600;opacity:.8}
.langs a.on{background:#fff;color:var(--neelam);opacity:1}
.again{display:flex;align-items:center;gap:12px;margin:0 0 14px;padding:12px 14px;border-radius:14px;background:#E3F3EA}
.again .t{flex:1;min-width:0}.again .k{font-size:12.5px;color:#0F5A36;font-weight:600}.again .v{font-weight:700;font-size:15px}
.again a{flex:none;padding:9px 14px;border-radius:10px;background:var(--haldi);color:var(--ink);text-decoration:none;font-family:var(--disp);font-weight:700}
.trust{margin-top:10px;font-size:12.5px;opacity:.85}
.fb{display:flex;gap:8px}.fb .send{flex:1;margin-top:10px}.send.soft{background:var(--soft);color:var(--ink)}
.seg.wrap{flex-wrap:wrap}.seg.wrap label{flex:1 1 40%}
.againlink{display:block;text-align:center;margin-top:12px;padding:12px;border-radius:12px;background:var(--haldi);color:var(--ink);text-decoration:none;font-family:var(--disp);font-weight:700;font-size:16px}
"""

STYLE += """
.more{display:block;margin-top:4px;padding:0;border:0;background:none;color:var(--neelam);font-family:var(--body);font-weight:600;font-size:12.5px;cursor:pointer;text-align:left}
.item[data-pid] .pic,.item[data-pid] .name{cursor:pointer}
.noscroll{overflow:hidden}
.pbackdrop{position:fixed;inset:0;background:rgba(26,22,17,.45);opacity:0;pointer-events:none;transition:opacity .2s;z-index:60}
.pbackdrop.show{opacity:1;pointer-events:auto}
.psheet{position:fixed;left:0;right:0;bottom:0;z-index:61;max-height:92vh;background:#fff;border-radius:22px 22px 0 0;display:flex;flex-direction:column;overflow:hidden;transform:translateY(105%);visibility:hidden;transition:transform .25s ease,visibility .25s}
.psheet.open{transform:none;visibility:visible}
@media (min-width:720px){.psheet{left:50%;right:auto;bottom:auto;top:50%;width:560px;max-height:88vh;border-radius:22px;transform:translate(-50%,-46%);opacity:0;transition:transform .2s ease,opacity .2s,visibility .2s}
.psheet.open{transform:translate(-50%,-50%);opacity:1}.psheet .ptrack{max-height:none;aspect-ratio:16/11}}
.pgal{position:relative;flex:none;background:var(--soft)}
.ptrack{display:flex;overflow-x:auto;scroll-snap-type:x mandatory;scrollbar-width:none;aspect-ratio:4/3;max-height:46vh}
.ptrack::-webkit-scrollbar{display:none}
.ptrack img,.ptrack .nopic{flex:none;width:100%;height:100%;object-fit:cover;scroll-snap-align:center}
.ptrack .nopic{display:grid;place-items:center;font-family:var(--disp);font-weight:800;font-size:56px;color:#fff;background:linear-gradient(135deg,#2a4aa6,#1D3A8A)}
.pgal>button{position:absolute;width:40px;height:40px;border:0;border-radius:50%;background:rgba(255,255,255,.92);color:var(--ink);font-size:22px;line-height:1;cursor:pointer}
.pclose{top:10px;right:10px}.pprev{left:10px;top:50%;margin-top:-20px}.pnext{right:10px;top:50%;margin-top:-20px}
.psheet.one .pprev,.psheet.one .pnext,.psheet.one .pdots,.psheet.one .pthumbs{display:none}
.pdots{position:absolute;left:0;right:0;bottom:10px;display:flex;justify-content:center;gap:6px}
.pdots button{width:8px;height:8px;padding:0;border:0;border-radius:4px;background:rgba(255,255,255,.7);cursor:pointer}
.pdots button.on{width:20px;background:#fff}
.pbody{flex:1;min-height:0;overflow:auto;padding:14px 18px 8px;display:flex;flex-direction:column;gap:10px}.pbody>*{flex-shrink:0}
.pthumbs{display:flex;gap:8px;overflow-x:auto;scrollbar-width:none}
.pthumbs .th{flex:none;width:54px;height:54px;padding:0;border:2px solid transparent;border-radius:10px;overflow:hidden;background:none;cursor:pointer}
.pthumbs .th.on{border-color:var(--ink)}.pthumbs img{width:100%;height:100%;object-fit:cover;display:block}
.pbody h2{margin:0;font-family:var(--disp);font-weight:700;font-size:22px;line-height:1.25;color:var(--ink)}
.pprice .price{font-size:21px;margin:0}
.plimit:empty{display:none}.plimit .left{display:inline-block;margin:0;padding:3px 10px;border-radius:999px;background:var(--haldi-soft)}
.pdesc{margin:0;font-size:15.5px;line-height:1.6;color:var(--ink2);white-space:pre-line}
.pshare{align-self:flex-start;border:0;background:none;padding:4px 0;color:var(--neelam);font-family:var(--body);font-weight:600;font-size:14px;cursor:pointer}
.pcopied{font-size:13px;color:var(--ink3);word-break:break-all}.pcopied:empty{display:none}
.pfoot{display:flex;gap:10px;align-items:center;padding:12px 18px calc(16px + env(safe-area-inset-bottom,0px));border-top:1px solid var(--line)}
.psheet:not(.canbuy) .pbuy{display:none}
.pstep{display:flex;align-items:center;border:1.5px solid var(--line);border-radius:12px;flex:none}
.pstep button{width:44px;height:48px;border:0;background:none;color:var(--neelam);font-family:var(--disp);font-weight:800;font-size:22px;cursor:pointer}
.pstep span{min-width:3.4em;text-align:center;font-family:var(--disp);font-weight:700;font-size:15px}
.pput{flex:1;min-height:50px;border:0;border-radius:12px;background:var(--haldi);color:var(--ink);font-family:var(--disp);font-weight:700;font-size:16px;cursor:pointer}
.pwa{flex:1;padding:14px 8px}.pwa[hidden]{display:none}
@media (prefers-reduced-motion:reduce){.psheet,.pbackdrop{transition:none}}
"""

SCRIPT = r"""
(function(){
var d=document;d.documentElement.classList.add('js');
var form=d.getElementById('orderform');
var cart=form?(function(){
var W=form.dataset;
var items=[].slice.call(form.querySelectorAll('.item[data-id]'));
var bar=d.getElementById('cartbar'),count=d.getElementById('cart-count'),total=d.getElementById('cart-total');
var sheet=d.getElementById('checkout'),back=d.getElementById('backdrop'),sum=d.getElementById('summary'),empty=d.getElementById('empty');
var shop=d.querySelector('.shop'),addr=d.getElementById('address');
function rupees(n){return '₹'+Number(n).toLocaleString('en-IN',{maximumFractionDigits:2});}
function qtyOf(it){var v=parseFloat(it.querySelector('.qty').value);return isNaN(v)||v<0?0:v;}
function setQty(it,q){q=Math.max(0,Math.min(999,Math.round(q*100)/100));it.querySelector('.qty').value=q?q:'';
it.querySelector('.stepper span').textContent=q?q+' '+it.dataset.unit:'';it.classList.toggle('in',q>0);update();}
function cell(text,cls){var s=d.createElement('span');if(cls)s.className=cls;s.textContent=text;return s;}
function update(){var n=0,t=0,lines=[];items.forEach(function(it){var q=qtyOf(it);if(q>0){n++;t+=q*parseFloat(it.dataset.price);
lines.push([it.dataset.name,q+' '+it.dataset.unit,q*parseFloat(it.dataset.price)]);}});
if(count)count.textContent=n?(n+' '+(n===1?W.one:W.many)):'';if(total)total.textContent=rupees(t);
if(bar)bar.classList.toggle('show',n>0);if(shop)shop.classList.toggle('padded',n>0);
if(sum){sum.innerHTML='';lines.forEach(function(l){var li=d.createElement('li');var a=cell(l[0]);a.appendChild(cell(l[1],'q'));
li.appendChild(a);li.appendChild(cell(rupees(l[2])));sum.appendChild(li);});if(lines.length){var li=d.createElement('li');li.className='total';
li.appendChild(cell(W.total));li.appendChild(cell(rupees(t)));sum.appendChild(li);}}
if(empty)empty.style.display='none';}
items.forEach(function(it){var add=it.querySelector('.add'),st=it.querySelector('.stepper');
if(add)add.addEventListener('click',function(){setQty(it,1);});
if(st){st.querySelector('.minus').addEventListener('click',function(){setQty(it,qtyOf(it)-1);});
st.querySelector('.plus').addEventListener('click',function(){setQty(it,qtyOf(it)+1);});}
var q=qtyOf(it);if(q>0)setQty(it,q);});
function want(){var r=form.querySelector('input[name=fulfilment]:checked');return r?r.value:'pickup';}
function modes(){if(addr)addr.classList.toggle('off',want()!=='delivery');}
[].forEach.call(form.querySelectorAll('input[name=fulfilment]'),function(r){r.addEventListener('change',modes);});modes();
function open(){if(!items.some(function(it){return qtyOf(it)>0;})){if(empty)empty.style.display='block';return;}
sheet.classList.add('open');back.classList.add('show');var f=sheet.querySelector('input[name=name]');if(f&&!f.value)f.focus();}
function close(){sheet.classList.remove('open');back.classList.remove('show');}
var go=d.getElementById('cart-go');if(go)go.addEventListener('click',open);
var x=sheet.querySelector('.close');if(x)x.addEventListener('click',close);back.addEventListener('click',close);
form.addEventListener('submit',function(e){if(!items.some(function(it){return qtyOf(it)>0;})){e.preventDefault();if(empty)empty.style.display='block';return;}
var b=form.querySelector('.send');if(b){b.disabled=true;b.textContent=W.sending;}});
update();if(sheet.dataset.open==='1')open();
return {qtyOf:qtyOf,setQty:setQty};
})():null;
// A product's own sheet: its pictures, price, description, and the same quantity as its card.
var ps=d.getElementById('psheet');if(!ps)return;
var P=ps.dataset,pb=d.getElementById('pback'),track=d.getElementById('ptrack'),dots=d.getElementById('pdots'),thumbs=d.getElementById('pthumbs');
var put=d.getElementById('pput'),pqty=d.getElementById('pqty'),pwa=d.getElementById('pwa'),copied=d.getElementById('pcopied');
var cur=null,pq=1;
function money(n){return '₹'+Number(n).toLocaleString('en-IN',{maximumFractionDigits:2});}
function tpl(it){return it.querySelector('template.pd');}
function pics(it){var t=tpl(it),out=[];if(t)[].forEach.call(t.content.querySelectorAll('img'),function(i){out.push(i.getAttribute('src'));});
if(!out.length){var c=it.querySelector('.pic img');if(c)out.push(c.getAttribute('src'));}return out;}
function about(it){var t=tpl(it),p=t&&t.content.querySelector('.desc');return p?p.textContent:'';}
function at(){return Math.round(track.scrollLeft/Math.max(1,track.clientWidth));}
function go(i){var n=track.children.length;i=(i+n)%n;track.scrollTo({left:i*track.clientWidth,behavior:'smooth'});}
function mark(){var i=at();[].forEach.call(dots.children,function(b,n){b.classList.toggle('on',n===i);});
[].forEach.call(thumbs.children,function(b,n){b.classList.toggle('on',n===i);});}
track.addEventListener('scroll',function(){window.requestAnimationFrame(mark);});
function label(n,m){return P.photo.replace('{n}',n).replace('{m}',m);}
function foot(){if(!cur||!cart)return;var price=parseFloat(cur.dataset.price||'0');pqty.textContent=pq+' '+(cur.dataset.unit||'');
put.textContent=(cart.qtyOf(cur)>0?P.putMore:P.put)+' · '+money(pq*price);}
function openP(it,quiet){cur=it;var srcs=pics(it);track.innerHTML='';dots.innerHTML='';thumbs.innerHTML='';
srcs.forEach(function(s,n){var im=d.createElement('img');im.src=s;im.alt=label(n+1,srcs.length);track.appendChild(im);
if(srcs.length>1){var b=d.createElement('button');b.type='button';b.setAttribute('aria-label',im.alt);b.addEventListener('click',function(){go(n);});dots.appendChild(b);
var t=d.createElement('button');t.type='button';t.className='th';t.setAttribute('aria-label',im.alt);var ti=d.createElement('img');ti.src=s;ti.alt='';t.appendChild(ti);
t.addEventListener('click',function(){go(n);});thumbs.appendChild(t);}});
if(!srcs.length){var np=d.createElement('div');np.className='nopic';np.textContent=(it.querySelector('.name').textContent||'').charAt(0);track.appendChild(np);}
ps.classList.toggle('one',srcs.length<2);
d.getElementById('pname').textContent=it.querySelector('.name').textContent;
var pp=d.getElementById('pprice'),pl=d.getElementById('plimit'),pr=it.querySelector('.price'),lf=it.querySelector('.left');
pp.innerHTML='';if(pr)pp.appendChild(pr.cloneNode(true));pl.innerHTML='';if(lf)pl.appendChild(lf.cloneNode(true));
var tx=about(it),pd=d.getElementById('pdesc');pd.textContent=tx;pd.hidden=!tx;copied.textContent='';
var can=!!(cart&&it.dataset.id&&!it.classList.contains('off'));ps.classList.toggle('canbuy',can);
var wa=it.querySelector('.wabtn');if(pwa){pwa.hidden=can||!wa;if(wa)pwa.href=wa.href;}
pq=can?Math.max(1,cart.qtyOf(it)):1;foot();
ps.classList.add('open');pb.classList.add('show');d.body.classList.add('noscroll');track.scrollLeft=0;mark();
if(!quiet){try{history.replaceState(null,'','#p-'+it.dataset.pid);}catch(e){}}
ps.querySelector('.pclose').focus();}
function closeP(){if(!cur)return;ps.classList.remove('open');pb.classList.remove('show');d.body.classList.remove('noscroll');
try{history.replaceState(null,'',location.pathname+location.search);}catch(e){}var m=cur.querySelector('.more');cur=null;if(m)m.focus();}
[].forEach.call(d.querySelectorAll('.item[data-pid]'),function(it){
[it.querySelector('.more'),it.querySelector('.pic'),it.querySelector('.name')].forEach(function(el){if(el)el.addEventListener('click',function(){openP(it);});});});
ps.querySelector('.pclose').addEventListener('click',closeP);pb.addEventListener('click',closeP);
ps.querySelector('.pprev').addEventListener('click',function(){go(at()-1);});ps.querySelector('.pnext').addEventListener('click',function(){go(at()+1);});
d.addEventListener('keydown',function(e){if(!cur)return;if(e.key==='Escape')closeP();else if(e.key==='ArrowLeft')go(at()-1);else if(e.key==='ArrowRight')go(at()+1);});
ps.querySelector('.pminus').addEventListener('click',function(){pq=Math.max(1,pq-1);foot();});
ps.querySelector('.pplus').addEventListener('click',function(){pq=Math.min(999,pq+1);foot();});
put.addEventListener('click',function(){if(cur&&cart){cart.setQty(cur,pq);closeP();}});
d.getElementById('pshare').addEventListener('click',function(){if(!cur)return;
var url=location.origin+location.pathname+location.search+'#p-'+cur.dataset.pid,name=cur.querySelector('.name').textContent;
if(navigator.share){navigator.share({title:name,url:url}).catch(function(){});return;}
var done=function(){copied.textContent=P.copied;};var show=function(){copied.textContent=url;};
if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(url).then(done,show);}else{show();}});
var h=location.hash.match(/^#p-([\w-]+)$/);if(h){var it=d.querySelector('.item[data-pid="'+h[1]+'"]');if(it)openP(it,true);}
})();
"""
SCRIPT_HASH = "'sha256-" + base64.b64encode(hashlib.sha256(SCRIPT.encode("utf-8")).digest()).decode() + "'"

STAGE_KEYS = ["st.sent", "st.confirmed", "st.preparing", "st.ready", "st.delivered"]
STAGE_INDEX = {"waiting": 0, "expired": 0, "declined": 0, "confirmed": 1, "preparing": 2, "ready": 3, "on_the_way": 3,
               "delivered": 4, "cancelled": 1}
DEFAULT_TITLES = {"price list", "price_list"}


def qr_svg(text: str) -> str:
    """A QR code as inline SVG: any UPI app scans it."""
    return segno.make(text, error="m").svg_inline(scale=5, border=2, dark="#1A1611", light=None)


def langs(lang: str, here: str = "") -> str:
    """The language switch: three links back to the same page; the choice is kept on the phone."""
    return '<nav class="langs" aria-label="Language">' + "".join(
        f'<a href="{escape(here, quote=True)}?l={code}" lang="{code}"{" class=" + chr(34) + "on" + chr(34) if code == lang else ""}'
        f' hreflang="{code}">{escape(LANG_NAMES[code])}</a>' for code in LANGS) + "</nav>"


def hero(shop: dict[str, Any], kind: str, sub: str | None = None, facts: list[tuple[str, str]] | None = None,
         lang: str = "en", switch: bool = True, trust: str | None = None) -> str:
    name = shop["name"]
    out = ['<header class="hero"><div class="top">',
           f'<div class="mark">{escape(name[:1].upper())}</div>',
           f'<div><div class="biz">{escape(name)}</div><div class="kind">{escape(kind)}</div></div>',
           langs(lang) if switch else "", "</div>"]
    if sub:
        out.append(f'<p class="sub">{escape(sub)}</p>')
    if facts:
        out.append('<div class="facts">' + "".join(f"<div><b>{escape(k)}</b><span>{escape(v)}</span></div>" for k, v in facts) + "</div>")
    if trust:
        out.append(f'<div class="trust">{escape(trust)}</div>')
    return "".join(out) + "</header>"


def trust_line(shop: dict[str, Any], lang: str) -> str | None:
    """What a buyer is told to look for: the food licence, the tax number, how long the shop has been at it."""
    parts = []
    if shop.get("fssai"):
        parts.append(f"{w(lang, 'f.fssai')} {shop['fssai']}")
    if shop.get("gstin"):
        parts.append(f"{w(lang, 'f.gstin')} {shop['gstin']}")
    if shop.get("since"):
        parts.append(f"{w(lang, 'f.since')} {shop['since']}")
    return " · ".join(parts) or None


def reach(shop: dict[str, Any], whatsapp_text: str, lang: str = "en") -> str:
    """Ways to reach the shop: WhatsApp, call, directions. Only the ones the shop has."""
    out = []
    if shop.get("phone"):
        out.append(f'<a class="wa" href="https://wa.me/{escape(shop["phone"], quote=True)}?text={quote(whatsapp_text, safe="")}" rel="noopener">WhatsApp</a>')
        out.append(f'<a href="tel:+{escape(shop["phone"], quote=True)}">{escape(w(lang, "reach.call"))}</a>')
    if shop.get("address"):
        out.append(f'<a href="https://www.google.com/maps/search/?api=1&query={quote(shop["address"], safe="")}" rel="noopener">'
                   f'{escape(w(lang, "reach.dir"))}</a>')
    return f'<div class="reach">{"".join(out)}</div>' if out else ""


def shop_facts(shop: dict[str, Any], lang: str = "en") -> list[tuple[str, str]]:
    facts = []
    if shop.get("address"):
        facts.append((w(lang, "f.where"), shop["address"]))
    if shop.get("hours"):
        facts.append((w(lang, "f.hours"), shop["hours"]))
    if shop.get("delivery"):
        facts.append((w(lang, "f.delivery"), shop["delivery"]))
    if shop.get("upi_id"):
        facts.append((w(lang, "f.pay"), w(lang, "f.upi")))
    return facts


def reason_words(avail: dict[str, Any], lang: str) -> str | None:
    """Why the page takes orders for a later day, in the page's language."""
    reason, rules = avail.get("reason"), avail.get("rules") or {}
    if reason == "closed":
        return w(lang, "r.closed")
    if reason == "full":
        return w(lang, "r.full")
    if reason == "weekly_off" and avail.get("weekday") is not None:
        return w(lang, "r.weekly_off", weekday=WEEKDAYS.get(lang, WEEKDAYS["en"])[int(avail["weekday"])])
    if reason == "notice":
        n = int(rules.get("notice_days") or 1)
        return w(lang, "r.notice1") if n == 1 else w(lang, "r.notice", n=n)
    if reason == "cutoff":
        return w(lang, "r.cutoff", time=rules.get("cutoff") or "")
    return avail.get("reason_text")


def delivers(shop: dict[str, Any]) -> bool:
    text = (shop.get("delivery") or "").lower()
    return not any(x in text for x in ("pickup only", "no delivery", "takeaway only", "collect only"))


def _card(item: dict[str, Any] | None, row: list[Any], picture: str | None, orderable: bool, phone: str | None,
          qty: str = "", lang: str = "en") -> str:
    name = item["name"] if item else str(row[0])
    price_text = str(row[1]) if len(row) > 1 else ""
    shown = (f'<img src="{escape(picture, quote=True)}" alt="" loading="lazy">' if picture
             else f'<div class="nopic">{escape(name[:1].upper())}</div>')
    if item:
        amount, _, unit = price_text.partition(" / ")
        price_html = f'<div class="price">{escape(amount)} <span class="unit">/ {escape(unit or item["unit"])}</span></div>'
        lim = item.get("limit")
        if lim:
            nxt = day_text(lim.get("next_free"), lang, short=True) if lim.get("next_free") else (lim.get("next_free_text") or "")
            if lim.get("lead_days"):
                n = int(lim["lead_days"])
                price_html += (f'<div class="left">{escape(w(lang, "c.notice1") if n == 1 else w(lang, "c.notice", n=n))}'
                               + (escape(w(lang, "c.from", day=nxt)) if nxt else "") + "</div>")
            elif lim.get("full_today"):
                price_html += f'<div class="left full">{escape(w(lang, "c.full"))}' + (escape(w(lang, "c.next", day=nxt)) if nxt else "") + "</div>"
            elif float(lim.get("ordered_today") or 0) > 0:
                price_html += f'<div class="left">{escape(w(lang, "c.left", qty=qty_str(lim["left_today"]), unit=lim["unit"]))}</div>'
    else:
        price_html = f'<div class="price">{escape(price_text)}</div>'
    # A product the owner gave more pictures or a description opens its own sheet on this page; what the sheet
    # shows waits in an inert <template> (nothing loads until it opens) and the link to it is #p-<id>.
    photos = (item or {}).get("photos") or []
    about = (item or {}).get("description") or ""
    detail, more, pid = "", "", ""
    if item and (len(photos) > 1 or about):
        pid = f' data-pid="{escape(item["id"], quote=True)}"'
        more = f'<button class="more" type="button">{escape(w(lang, "c.details"))} ›</button>'
        detail = ('<template class="pd">' + "".join(f'<img src="{escape(p, quote=True)}" alt="">' for p in photos)
                  + (f'<p class="desc">{escape(about)}</p>' if about else "") + "</template>")
    if item and item.get("available") is False:
        return (f'<article class="item off"{pid}><div class="pic">{shown}</div>'
                f'<div class="info"><div class="name">{escape(name)}</div>{price_html}{more}</div>'
                f'<div class="buy"><span class="soldout">{escape(w(lang, "c.out"))}</span></div>{detail}</article>')
    if orderable and item:
        buy = (f'<input class="qty" type="number" name="q:{escape(item["id"], quote=True)}" min="0" max="999" step="any" '
               f'inputmode="decimal" placeholder="0" value="{escape(qty, quote=True)}" aria-label="{escape(w(lang, "c.qty_of", name=name), quote=True)}">'
               f'<button class="add" type="button">{escape(w(lang, "c.add"))}</button>'
               f'<div class="stepper"><button class="minus" type="button" aria-label="{escape(w(lang, "c.less"), quote=True)}">−</button><span></span>'
               f'<button class="plus" type="button" aria-label="{escape(w(lang, "c.more"), quote=True)}">+</button></div>')
        data = (f' data-id="{escape(item["id"], quote=True)}" data-name="{escape(name, quote=True)}" '
                f'data-price="{escape(str(item["price_inr"]), quote=True)}" data-unit="{escape(item["unit"], quote=True)}"')
    elif phone:
        link = f"https://wa.me/{phone}?text={quote(w(lang, 'wa.item', name=name), safe='')}"
        buy, data = f'<a class="wabtn" href="{escape(link, quote=True)}" rel="noopener">{escape(w(lang, "c.wa"))}</a>', ""
    else:
        buy, data = "", ""
    return (f'<article class="item"{data}{pid}><div class="pic">{shown}</div>'
            f'<div class="info"><div class="name">{escape(name)}</div>{price_html}{more}</div>'
            + (f'<div class="buy">{buy}</div>' if buy else "") + detail + "</article>")


def product_sheet(lang: str, phone: str | None) -> str:
    """One sheet for every product's own page: its pictures to swipe, the price, the description, and the
    same quantity buttons as its card, so what is chosen here lands in the one cart."""
    x = lambda key: escape(w(lang, key), quote=True)
    return (
        '<div class="pbackdrop" id="pback"></div>'
        f'<section class="psheet" id="psheet" role="dialog" aria-modal="true" aria-labelledby="pname" '
        f'data-photo="{x("c.photo")}" data-copied="{x("c.copied")}" data-put="{x("c.put")}" data-put-more="{x("c.put_more")}">'
        '<div class="pgal"><div class="ptrack" id="ptrack"></div>'
        f'<button class="pclose" type="button" aria-label="{x("k.close")}">×</button>'
        f'<button class="pprev" type="button" aria-label="{x("c.prev")}">‹</button>'
        f'<button class="pnext" type="button" aria-label="{x("c.next")}">›</button><div class="pdots" id="pdots"></div></div>'
        '<div class="pbody"><div class="pthumbs" id="pthumbs"></div><h2 id="pname"></h2><div class="pprice" id="pprice"></div>'
        '<div class="plimit" id="plimit"></div><p class="pdesc" id="pdesc"></p>'
        f'<button class="pshare" type="button" id="pshare">{x("c.share")}</button><span class="pcopied" id="pcopied" role="status"></span></div>'
        '<div class="pfoot"><div class="pbuy pstep"><button type="button" class="pminus" aria-label="' + x("c.less") + '">−</button>'
        '<span id="pqty"></span><button type="button" class="pplus" aria-label="' + x("c.more") + '">+</button></div>'
        '<button class="pbuy pput" type="button" id="pput"></button>'
        + (f'<a class="wabtn pwa" id="pwa" rel="noopener" href="#" hidden>{x("c.wa")}</a>' if phone else "")
        + "</div></section>")


def last_order(view: dict[str, Any], last: dict[str, Any] | None) -> tuple[list[tuple[dict[str, Any], float]], float]:
    """The customer's last order from this page, as items still on it and still sold today, with today's prices."""
    if not last:
        return [], 0.0
    known = {it["id"]: it for s in view.get("sections") or [] for it in (s.get("items") or []) if it}
    lines, total = [], 0.0
    for item_id, qty in last.get("lines") or []:
        item = known.get(str(item_id))
        try:
            q = float(qty)
        except (TypeError, ValueError):
            continue
        if item and item.get("available") is not False and q > 0:
            lines.append((item, q))
            total += q * float(item["price_inr"])
    return lines, total


def storefront_html(view: dict[str, Any], token: str, error: str | None = None, values: dict[str, str] | None = None,
                    qtys: dict[str, str] | None = None, lang: str | None = None, last: dict[str, Any] | None = None,
                    opened: bool = False) -> str:
    """The shop page. `values` and `qtys` put a customer's entries back when a send did not go through;
    `last` is what this phone ordered here before, for "Same as last time"."""
    v, q = dict(values or {}), dict(qtys or {})
    shop = view.get("shop") or {"name": view["business"], "phone": view.get("order_phone")}
    lang = lang_of(lang or shop.get("language"))
    section = next((s for s in view["sections"] if s.get("items")), None)
    orderable = bool(view.get("accept_orders") and section)
    phone = shop.get("phone")
    sub = shop.get("about") or view.get("note")
    avail = view.get("availability") or {}
    title = view.get("title") or ""
    kind = w(lang, "price_list") if not title or title.strip().lower() in DEFAULT_TITLES else title
    facts = shop_facts(shop, lang)
    if avail.get("no_day"):
        facts.append((w(lang, "f.orders"), w(lang, "o.none")))
    elif avail.get("earliest"):
        why = reason_words(avail, lang)
        facts.append((w(lang, "f.orders"), w(lang, "o.for", day=day_text(avail["earliest"], lang)) + (f" ({why})" if why else "")))
    elif (avail.get("rules") or {}).get("cutoff"):
        facts.append((w(lang, "f.orders"), w(lang, "o.until", time=avail["rules"]["cutoff"])))
    if avail.get("no_day"):
        orderable = False
    again_lines, again_total = last_order(view, last) if orderable else ([], 0.0)
    if last:
        v.setdefault("name", last.get("name") or "")
        v.setdefault("phone", last.get("phone") or "")
    body = [hero(shop, kind, sub, facts, lang=lang, trust=trust_line(shop, lang)), '<div class="sheetbody">',
            reach(shop, w(lang, "wa.looking", title=kind), lang)]
    if again_lines and not opened and not error:
        what = ", ".join(f"{it['name']} {qty_str(qn)} {it['unit']}" for it, qn in again_lines)
        body.append(f'<div class="again"><div class="t"><div class="k">{escape(w(lang, "again.title"))}</div>'
                    f'<div class="v">{escape(what)} · {escape(inr(again_total))}</div></div>'
                    f'<a href="?again=1&amp;l={lang}">{escape(w(lang, "again.btn"))}</a></div>')
    if error:
        body.append(f'<div class="err">{escape(error)}</div>')
    if orderable:
        body.append(f'<form method="post" action="/v/{escape(token, quote=True)}/order" class="orderform" id="orderform" '
                    f'data-one="{escape(w(lang, "js.one"), quote=True)}" data-many="{escape(w(lang, "js.many"), quote=True)}" '
                    f'data-total="{escape(w(lang, "js.total"), quote=True)}" data-sending="{escape(w(lang, "js.sending"), quote=True)}">'
                    f'<input type="hidden" name="l" value="{lang}">')
    for s in view["sections"]:
        if not s["rows"]:
            continue
        items = s.get("items") or []
        pictures = s.get("images") or [None] * len(s["rows"])
        body.append(f'<h2 class="sec">{escape(s["heading"])}</h2>' if s.get("heading") else f'<h2 class="sec">{escape(w(lang, "sec.default"))}</h2>')
        body.append('<div class="catalogue">')
        for n, row in enumerate(s["rows"]):
            item = items[n] if n < len(items) else None
            body.append(_card(item, row, pictures[n] if n < len(pictures) else None, orderable, phone,
                              q.get(item["id"], "") if item else "", lang))
        body.append("</div>")
    if orderable:
        open_attr = ' data-open="1"' if error or opened else ""
        mode = v.get("fulfilment") or "pickup"
        can_deliver = delivers(shop)
        seg = (f'<label>{escape(w(lang, "k.how"))}<div class="seg">'
               f'<label><input type="radio" name="fulfilment" value="pickup"{" checked" if mode != "delivery" or not can_deliver else ""}><span>{escape(w(lang, "k.pickup"))}</span></label>'
               + (f'<label><input type="radio" name="fulfilment" value="delivery"{" checked" if mode == "delivery" else ""}><span>{escape(w(lang, "k.delivery"))}</span></label>' if can_deliver else "")
               + "</div></label>")
        address = (f'<label class="address{" off" if mode != "delivery" else ""}" id="address">{escape(w(lang, "k.address"))}'
                   f'<textarea name="address" maxlength="240" rows="2">{escape(v.get("address", ""))}</textarea></label>') if can_deliver else ""
        slots = shop.get("slots") or []
        chosen = v.get("slot") or (slots[0] if slots else "")
        when = (f'<label>{escape(w(lang, "k.when"))}<div class="seg wrap">' + "".join(
            f'<label><input type="radio" name="slot" value="{escape(s, quote=True)}"{" checked" if s == chosen else ""}>'
            f'<span>{escape(s)}</span></label>' for s in slots) + "</div></label>") if slots else ""
        ways = ["upi", "cash"] + (["khata"] if shop.get("khata_ok") else [])
        paying = v.get("pay") if v.get("pay") in ways else "upi"
        pay = (f'<label>{escape(w(lang, "k.pay"))}<div class="seg wrap">' + "".join(
            f'<label><input type="radio" name="pay" value="{x}"{" checked" if x == paying else ""}><span>{escape(w(lang, "k.pay_" + x))}</span></label>'
            for x in ways) + "</div></label>") if shop.get("upi_id") or shop.get("khata_ok") else ""
        wa = (f' {escape(w(lang, "k.or"))} <a href="https://wa.me/{escape(phone, quote=True)}?text={quote(w(lang, "wa.list"), safe="")}" '
              f'rel="noopener">{escape(w(lang, "k.wa", shop=shop["name"]))}</a>.') if phone else ""
        pay_line = (" " + w(lang, "k.pay_line")) if shop.get("upi_id") else ""
        body.append(
            '<div class="cartbar" id="cartbar"><div class="inner"><div class="sum"><b id="cart-count"></b>'
            f'<span id="cart-total"></span></div><button class="go" type="button" id="cart-go">{escape(w(lang, "k.order"))}</button></div></div>'
            '<div class="backdrop" id="backdrop"></div>'
            f'<section class="checkout" id="checkout"{open_attr}>'
            f'<button class="close" type="button" aria-label="{escape(w(lang, "k.close"), quote=True)}">×</button>'
            f'<h2>{escape(w(lang, "k.your_order"))}</h2><ul class="summary" id="summary"></ul>'
            f'<div class="empty" id="empty">{escape(w(lang, "k.empty"))}</div>'
            f'<label>{escape(w(lang, "k.name"))}<input name="name" maxlength="80" required autocomplete="name" value="{escape(v.get("name", ""), quote=True)}"></label>'
            f'<label>{escape(w(lang, "k.phone"))}<input name="phone" type="tel" inputmode="numeric" maxlength="20" required autocomplete="tel" '
            f'value="{escape(v.get("phone", ""), quote=True)}"></label>'
            + seg + address + when + pay +
            f'<label>{escape(w(lang, "k.note"))}<textarea name="note" maxlength="200" rows="2">{escape(v.get("note", ""))}</textarea></label>'
            '<input type="text" name="website" class="hp" tabindex="-1" autocomplete="off" aria-hidden="true">'
            f'<button class="send" type="submit">{escape(w(lang, "k.place"))}</button>'
            f'<p class="fine">{escape(w(lang, "k.fine", shop=shop["name"]))}{escape(pay_line)}{wa}</p>'
            "</section></form>")
    body.append("</div>")
    if any(len(it.get("photos") or []) > 1 or it.get("description") for s in view["sections"] for it in s.get("items") or []):
        body.append(product_sheet(lang, phone))
    return (f'<div class="shop">{"".join(body)}</div>'
            f'<p class="foot">{escape(w(lang, "foot.shared", shop=shop["name"]))}</p>'
            f"<script>{SCRIPT}</script>")


def _stage_text(page: dict[str, Any], lang: str) -> tuple[str, str, str]:
    """(class, heading, line) for the state banner."""
    shop, stage = page["shop"]["name"], page["stage"]
    delivery = page.get("fulfilment") == "delivery"
    phone = page.get("phone") or w(lang, "s.your_number")
    if stage == "waiting":
        return "", w(lang, "s.waiting.h"), w(lang, "s.waiting.l", shop=shop, phone=phone)
    if stage in ("expired", "declined", "cancelled"):
        return "bad", w(lang, f"s.{stage}.h"), w(lang, f"s.{stage}.l", shop=shop)
    if stage == "confirmed":
        return "good", w(lang, "s.confirmed.h", shop=shop), w(lang, "s.confirmed.delivery" if delivery else "s.confirmed.pickup")
    if stage == "preparing":
        return "good", w(lang, "s.preparing.h"), w(lang, "s.preparing.l")
    if stage == "ready":
        return "good", w(lang, "s.ready.delivery" if delivery else "s.ready.pickup"), ("" if delivery else w(lang, "s.ready.l"))
    if stage == "on_the_way":
        return "good", w(lang, "s.on_the_way.h"), w(lang, "s.on_the_way.l")
    return "good", w(lang, "s.delivered.h"), w(lang, "s.delivered.l")


def order_html(page: dict[str, Any], token: str, notice: str | None = None, error: str | None = None,
               lang: str | None = None) -> str:
    """The customer's own order page."""
    shop = page["shop"]
    lang = lang_of(lang or shop.get("language"))
    stage = page["stage"]
    number = w(lang, "order.no", n=page["order_no"]) if page.get("order_no") else w(lang, "order.yours")
    delivery = page.get("fulfilment") == "delivery"
    steps = [w(lang, k) for k in STAGE_KEYS]
    if delivery:
        steps[3] = w(lang, "st.on_the_way")
    idx = STAGE_INDEX.get(stage, 0)
    klass, head, line = _stage_text(page, lang)
    steps_html = "".join(
        f'<li class="{"done" if i < idx or stage == "delivered" else "now" if i == idx and stage not in ("declined", "expired", "cancelled") else ""}">{escape(s)}</li>'
        for i, s in enumerate(steps))
    lines = "".join(f'<li><span>{escape(x["name"])}<span class="q">{escape(x["qty"])}</span></span><span>{escape(inr(x["total_inr"]))}</span></li>'
                    for x in page["lines"])
    paid = float(page.get("paid_inr") or 0)
    balance = float(page.get("balance_inr") or 0)
    sums = f'<li class="total"><span>{escape(w(lang, "sum.total"))}</span><span>{escape(inr(page["total_inr"]))}</span></li>'
    if paid:
        sums += f'<li class="muted"><span>{escape(w(lang, "sum.paid"))}</span><span>{escape(inr(paid))}</span></li>'
        sums += (f'<li class="total"><span>{escape(w(lang, "sum.balance"))}</span><span>{escape(inr(balance))}</span></li>' if balance > 0
                 else f'<li class="total"><span>{escape(w(lang, "sum.full"))}</span><span>✓</span></li>')
    if delivery:
        how = w(lang, "how.to", a=page["address"]) if page.get("address") else w(lang, "how.delivery")
    else:
        how = (w(lang, "how.pickup") + (w(lang, "how.from", a=shop["address"]) if shop.get("address") else "")
               + (f" · {shop['hours']}" if shop.get("hours") and not page.get("slot") else ""))
    if page.get("slot"):
        how += f" · {page['slot']}"
    placed = moment_text(page["placed_iso"], lang) if page.get("placed_iso") else (page.get("placed") or "")
    due = day_text(page["due_iso"], lang) if page.get("due_iso") else page.get("due")
    body = [hero(shop, number, None, [(w(lang, "f.placed"), placed), (w(lang, "f.name"), page.get("customer") or ""),
                                      (w(lang, "f.how"), how)] + ([(w(lang, "f.needed"), due)] if due else []), lang=lang),
            '<div class="sheetbody">']
    if notice:
        body.append(f'<div class="told">{escape(notice)}</div>')
    if error:
        body.append(f'<div class="err">{escape(error)}</div>')
    body.append(f'<ul class="steps">{steps_html}</ul>')
    body.append(f'<div class="state {klass}"><b>{escape(head)}</b>' + (f"<p>{escape(line)}</p>" if line else "") + "</div>")
    body.append(f'<ul class="summary">{lines}{sums}</ul>')
    if page.get("note"):
        body.append(f'<p class="small">{escape(w(lang, "note", note=page["note"]))}</p>')
    payment, claim = page.get("payment"), page.get("claim")
    if payment and stage not in ("waiting", "expired", "declined", "cancelled"):
        amount = inr(payment["amount_inr"])
        body.append(f'<div class="block"><h3>{escape(w(lang, "pay.title"))}</h3>')
        if claim and claim.get("state") == "told":
            when = moment_text(claim["when_iso"], lang) if claim.get("when_iso") else claim.get("when")
            body.append(f'<div class="told">{escape(w(lang, "pay.told", amount=amount, when=when))}</div>')
        else:
            if claim and claim.get("state") == "declined":
                body.append(f'<p class="small">{escape(w(lang, "pay.notfound"))}</p>')
            body.append(f'<a class="paybtn" href="{escape(payment["link"], quote=True)}">{escape(w(lang, "pay.btn", amount=amount))}</a>')
            body.append(f'<div class="qr">{qr_svg(payment["link"])}<div class="cap">{escape(w(lang, "pay.scan"))}</div>'
                        f'<div class="id">{escape(payment["upi_id"])}</div></div>')
            body.append(f'<form method="post" action="/o/{escape(token, quote=True)}/paid" class="payform">'
                        f'<input type="hidden" name="l" value="{lang}">'
                        f'<label>{escape(w(lang, "pay.ref"))}<input name="utr" maxlength="40" inputmode="numeric" '
                        f'placeholder="{escape(w(lang, "pay.eg"), quote=True)}"></label>'
                        f'<button class="send" type="submit">{escape(w(lang, "pay.done", amount=amount))}</button>'
                        f'<p class="fine">{escape(w(lang, "pay.checks", shop=shop["name"]))}</p></form>')
        body.append("</div>")
    elif page.get("pay") == "khata" and stage not in ("expired", "declined", "cancelled"):
        body.append(f'<div class="block"><h3>{escape(w(lang, "pay.khata_title"))}</h3><p>{escape(w(lang, "pay.khata", shop=shop["name"]))}</p></div>')
    elif stage == "waiting" and shop.get("upi_id"):
        body.append(f'<p class="small" style="margin-top:12px">{escape(w(lang, "pay.later"))}</p>')
    if page.get("pay") == "cash" and stage not in ("expired", "declined", "cancelled", "delivered"):
        body.append(f'<p class="small" style="margin-top:8px">{escape(w(lang, "pay.cash_note"))}</p>')
    if page.get("invoice"):
        body.append(f'<div class="block"><h3>{escape(w(lang, "inv.title"))}</h3><p><a href="{escape(page["invoice"], quote=True)}?l={lang}">'
                    f'{escape(w(lang, "inv.open"))}</a>{escape(w(lang, "inv.save"))}</p></div>')
    if stage in ("ready", "on_the_way", "delivered"):
        said = page.get("feedback")
        if said:
            body.append(f'<div class="told">{escape(w(lang, "fb.thanks", shop=shop["name"]))}</div>')
        else:
            body.append(f'<form method="post" action="/o/{escape(token, quote=True)}/feedback" class="block payform">'
                        f'<h3>{escape(w(lang, "fb.title"))}</h3><p class="small">{escape(w(lang, "fb.private", shop=shop["name"]))}</p>'
                        f'<input type="hidden" name="l" value="{lang}">'
                        f'<label>{escape(w(lang, "fb.line"))}<input name="text" maxlength="200"></label>'
                        f'<div class="fb"><button class="send" type="submit" name="good" value="1">{escape(w(lang, "fb.good"))}</button>'
                        f'<button class="send soft" type="submit" name="good" value="0">{escape(w(lang, "fb.bad"))}</button></div></form>')
    if page.get("shop_page") and stage not in ("waiting",):
        body.append(f'<a class="againlink" href="{escape(page["shop_page"], quote=True)}?again=1&amp;l={lang}">{escape(w(lang, "again.btn"))}</a>')
    body.append(reach(shop, w(lang, "wa.order", no=f" #{page['order_no']}" if page.get("order_no") else ""), lang))
    body.append("</div>")
    return (f'<div class="shop">{"".join(body)}</div>'
            f'<p class="foot">{escape(w(lang, "foot.order", shop=shop["name"]))}</p>')


def invoice_html(b: dict[str, Any], lang: str | None = None) -> str:
    """A numbered invoice, a tax invoice when the business has a GSTIN. Reads the same on a phone and on paper.
    Tax words a bill must carry stay as they are in every language."""
    lang = lang_of(lang or b.get("language"))
    tax = b.get("tax")
    seller = b.get("seller") or {}
    shop = {"name": b["business"]}
    no = b.get("invoice_no") or f"#{b['order_no']}"
    title = b.get("title") or "Invoice"
    shown_title = w(lang, "inv.title") if title == "Invoice" else title
    date = date_text(b["date_iso"], lang) if b.get("date_iso") else b["date"]
    head = hero(shop, shown_title, None, [(w(lang, "inv.number"), no), (w(lang, "inv.date"), date),
                                          (w(lang, "inv.order"), f"#{b['order_no']}")], lang=lang)

    def block(label: str, lines: list[str | None]) -> str:
        shown = "".join(f"<div>{escape(x)}</div>" for x in lines if x)
        return f'<div><div class="k">{escape(label)}</div>{shown}</div>'

    parties = '<div class="parties">' + block(w(lang, "inv.from"), [
        seller.get("name") or b["business"], f"GSTIN {seller['gstin']}" if seller.get("gstin") else None,
        f"FSSAI {seller['fssai']}" if seller.get("fssai") else None,
        seller.get("address"), seller.get("state")]) + block(w(lang, "inv.to"), [
        b.get("customer") or w(lang, "inv.customer"), b.get("customer_phone"),
        f"GSTIN {b['customer_gstin']}" if b.get("customer_gstin") else None, b.get("customer_address")]) + "</div>"
    rows = []
    if tax:
        inter = b.get("interstate")
        for x in tax["lines"]:
            meta = [x.get("qty") or "", f"HSN {x['hsn']}" if x.get("hsn") else "",
                    (f"GST {float(x['rate']):g}% (" + (f"IGST {inr(x['igst'])}" if inter else f"CGST {inr(x['cgst'])} + SGST {inr(x['sgst'])}") + ")")
                    if x.get("rate") is not None else w(lang, "inv.norate"), f"{w(lang, 'inv.taxable')} {inr(x['taxable'])}"]
            rows.append((x["name"], " · ".join(m for m in meta if m), inr(x["amount"])))
        t = tax["totals"]
        sums = [(w(lang, "inv.taxable_value"), inr(t["taxable"]), "")]
        sums += [("IGST", inr(t["igst"]), "")] if inter else [("CGST", inr(t["cgst"]), ""), ("SGST", inr(t["sgst"]), "")]
    else:
        for x in b["lines"]:
            rows.append((x["name"], f"{x['qty']} × {inr(x['unit_price'])}", inr(x["total"])))
        sums = []
        if float(b["discount"]):
            sums.append((w(lang, "inv.discount"), "−" + inr(b["discount"]), ""))
        if float(b["delivery"]):
            sums.append((w(lang, "inv.delivery"), inr(b["delivery"]), ""))
    sums.append((w(lang, "sum.total"), inr(b["total"]), "total"))
    if float(b["paid"]):
        sums.append((w(lang, "sum.paid"), inr(b["paid"]), ""))
    sums.append((w(lang, "sum.balance"), inr(b["balance"]), "total") if float(b["balance"]) > 0
                else (w(lang, "inv.fully"), w(lang, "inv.thanks"), "total"))
    rows_html = "".join(f'<div class="inv-row"><div><div class="n">{escape(n)}</div><div class="m">{escape(m)}</div></div>'
                        f'<div class="a">{escape(a)}</div></div>' for n, m, a in rows)
    sums_html = '<ul class="summary">' + "".join(
        f'<li class="{cls}"><span>{escape(k)}</span><span>{escape(v)}</span></li>' for k, v, cls in sums) + "</ul>"
    notes = []
    if tax:
        notes.append(w(lang, "inv.incl") + (w(lang, "inv.pos", x=b["place_of_supply"]) if b.get("place_of_supply") else ""))
        if tax.get("missing_rates"):
            notes.append(w(lang, "inv.missing", x=", ".join(tax["missing_rates"])))
        if float(b["discount"]):
            notes.append(w(lang, "inv.after", x=inr(b["discount"])))
    pay = ""
    if b.get("upi_id") and float(b["balance"]) > 0:
        from mcp_server.sharing import upi_link
        link = upi_link(b["upi_id"], b["business"], b["balance"], note=f"Invoice {no}")
        pay = (f'<div class="block"><h3>{escape(w(lang, "inv.pay"))}</h3><a class="paybtn" href="{escape(link, quote=True)}">'
               f'{escape(w(lang, "pay.btn", amount=inr(b["balance"])))}</a>'
               f'<div class="qr">{qr_svg(link)}<div class="cap">{escape(w(lang, "pay.scan"))}</div><div class="id">{escape(b["upi_id"])}</div></div></div>')
    return (f'<div class="shop">{head}<div class="sheetbody">{parties}{rows_html}{sums_html}'
            + (f'<p class="small" style="margin-top:12px">{escape(" ".join(notes))}</p>' if notes else "")
            + pay + "</div></div>"
            f'<p class="foot">{escape(w(lang, "inv.foot", title=shown_title, business=b["business"]))}</p>')


def pay_html(payee: str, upi: str, amount: Any, link: str, to: str | None = None, lang: str | None = None) -> str:
    """A payment request page: the amount, the button, the QR."""
    lang = lang_of(lang)
    return (f'<div class="shop">{hero({"name": payee}, w(lang, "payreq"), w(lang, "payreq.for", to=to) if to else None, lang=lang)}'
            f'<div class="sheetbody"><div class="amountbig">{escape(inr(amount))}</div>'
            f'<a class="paybtn" href="{escape(link, quote=True)}">{escape(w(lang, "payreq.btn"))}</a>'
            f'<div class="qr">{qr_svg(link)}<div class="cap">{escape(w(lang, "pay.scan"))}</div><div class="id">{escape(upi)}</div></div>'
            f'</div></div><p class="foot">{escape(w(lang, "payreq.foot"))}</p>')
