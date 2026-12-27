// DOM probe for the release test. It never activates an anchor to another site.
(() => {
  const shown = e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
  const clean = t => String(t || '').replace(/\s+/g, ' ').trim();
  let navigation = 0;
  const push = history.pushState;
  history.pushState = function (...a) { ++navigation; return push.apply(this,a); };
  const label = e => clean(e.getAttribute('aria-label') || e.labels?.[0]?.textContent ||
    e.textContent || e.placeholder || e.title || e.id);
  const query = 'button,a[href],summary,input:not([type=hidden]),textarea,select,[role=button],[role=option],[role=tab]';
  const identify = () => {
    const counts = new Map();
    return [...document.querySelectorAll(query)].filter(shown).map(e => {
      const root = e.closest('#rail,#top,#card,#note,.page>section')?.id || 'page';
      const area = e.closest('tr,.pl,.opt,.sk,.recs>li')?.querySelector('h2,h3,.name,td b')?.textContent || '';
      const group = e.closest('[role=group]')?.getAttribute('aria-label') || '';
      const name = label(e);
      const tag = e.localName, type = e.getAttribute('type') || '', role = e.getAttribute('role') || '';
      const ref = JSON.stringify([root, area, group, e.id, name,tag,type]);
      const key = ref + (counts.get(ref) || 0);
      counts.set(ref, (counts.get(ref) || 0)+1);
      const href = tag==='a' && e.href || '';
      const native = ['input','textarea','select'].includes(tag);
      const disabled = e.disabled || e.getAttribute('aria-disabled')==='true';
      const selected = e.getAttribute('aria-pressed')==='true' || e.hasAttribute('aria-current');
      const summary = tag==='summary';
      const priority = summary ? 0 : native && type!=='checkbox' ? 1 :
        group==='Stage'||group==='Market'||group==='What you wear'||root==='rail' ? 8 : 3;
      return [e, {key,name,root,tag,type,role,href,native,disabled:Boolean(disabled),selected,priority,
        onlyOption:tag==='select' && e.options.length<2, step:summary?e.parentElement.open:null}];
    });
  };
  const state = () => ({hash:location.hash, navigation, focus:label(document.activeElement || document.body).slice(0,120), text:document.querySelector('.page:not([hidden])')?.innerText || '',
    toast:document.querySelector('#toast')?.innerText || '', note:document.querySelector('#note')?.innerText || '',
    card:document.querySelector('#card:not([hidden])')?.innerText || '', scroll:document.querySelector('#main')?.scrollTop || 0,
    search:document.querySelector('#hits:not([hidden])')?.innerText || '',
    state:identify().map(([e,m])=>[m.key, e.value, e.checked, m.step, e.getAttribute('aria-checked'),
      e.getAttribute('aria-expanded'), e.getAttribute('aria-pressed'), e.getAttribute('aria-describedby')])});
  function use(key) {
    const hit = identify().find(([,m])=>m.key===key);
    if (!hit) return null;
    const [e,m] = hit;
    if (m.href && new URL(m.href).origin!==location.origin) return {link:m.href};
    if (m.disabled || m.onlyOption) return {passive:true};
    if (e.id==='skip') {
      e.focus({preventScroll:true}); e.click();
      return {focusTarget:document.activeElement===document.querySelector('.page:not([hidden]) h1')};
    }
    if (['select','textarea','input'].includes(m.tag) && !['checkbox','radio','button','submit'].includes(m.type)) {
      const value = m.tag==='select' ? [...e.options].find(o=>o.value!==e.value&&!o.disabled)?.value :
        m.type==='number' ? e.value==='2'?'3':'2' : e.id==='q' ? 'Gear' : e.id==='market-line' ? 'Maximum Life' : 'Release check sample';
      if(value===undefined) return {passive:true};
      const before=e.value; e.value=value;
      const actual=e.value;
      for (const type of ['input','change']) e.dispatchEvent(new Event(type,{bubbles:true}));
      return {field:before!==actual};
    }
    if(m.role==='option') e.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,pointerType:'mouse'}));
    else {
      if (e.matches('[data-card]') && !e.classList.contains('term')) {
        // The button action is still exercised; card-only buttons have a keyboard shortcut.
        const previous=location.hash, sc=document.querySelector('#main').scrollTop;
        e.click();
        if(previous===location.hash && sc===document.querySelector('#main').scrollTop && document.querySelector('#card')?.hidden) {
          e.focus({preventScroll:true});
          e.dispatchEvent(new KeyboardEvent('keydown',{key:'i',bubbles:true}));
        }
      } else if(e.classList.contains('term')) {
        // Clear a previous card so duplicate glossary words still prove they can open a card.
        window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
        e.click();
      } else e.click();
    }
    return {clicked:true};
  }
  window.releaseCheck = {controls:()=>identify().map(([,m])=>m), state, use};
  return true;
})()
