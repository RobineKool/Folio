"""Fixed host program, executed only in a private Chromium isolated world.

All publisher selectors are ordinary data arguments. Never interpolate them in
JavaScript or expose this execution interface to a guest.
"""
SCRIPT = r'''function(command, spec, guards, bound) {
  const fail = code => {throw new Error(code);};
  const forbidden = 'input,textarea,select,option,script,style,meta,link,template,noscript,iframe,object,embed';
  const state = globalThis.__folioDomState ||= {keys:new WeakMap(), next:1};
  const key = el => {
    if (!state.keys.has(el)) state.keys.set(el, 'n' + state.next++);
    return state.keys.get(el);
  };
  const visible = el => {
    if (!el || !el.isConnected || !el.getClientRects().length) return false;
    for (let node=el; node && node.nodeType===1; node=node.parentElement) {
      const css=getComputedStyle(node);
      if (node.hidden || node.inert || node.getAttribute('aria-hidden')==='true' ||
          css.display==='none' || css.visibility!=='visible' || Number(css.opacity)===0) return false;
    }
    return true;
  };
  const safe = el => {
    if (!visible(el) || ['HTML','BODY'].includes(el.tagName) || el.isContentEditable ||
        el.closest(forbidden) || el.querySelector(forbidden) ||
        el.querySelector('[contenteditable]:not([contenteditable="false"])')) fail('SOURCE_CHANGED');
  };
  const query = (root, selector) => selector===':scope' ? [root] : Array.from(root.querySelectorAll(selector));
  const one = (root, selector) => {
    const found=query(root,selector).filter(visible);
    if(found.length!==1) fail('SOURCE_CHANGED');
    return found[0];
  };
  const text = (el, maximum) => {
    safe(el);
    const value=el.innerText.trim();
    if (value.length>maximum) fail('LIMIT');
    return value;
  };
  const control = () => {
    const el=one(document,spec.selector); safe(el);
    if (el.tagName.toLowerCase()!==spec.tag || el.disabled || el.getAttribute('aria-disabled')==='true') fail('SOURCE_CHANGED');
    if (spec.text!==null && text(el,200)!==spec.text) fail('SOURCE_CHANGED');
    return el;
  };
  try {
    for (const guard of guards) {
      const found=query(document,guard.selector).filter(visible);
      if (found.length !== (guard.present ? 1 : 0)) fail(guard.error);
      if (guard.present) {
        safe(found[0]);
        if (guard.text!==null && text(found[0],200)!==guard.text) fail(guard.error);
      }
    }
    if(command==='ready') return {data:{ready:true}};
    if (command==='read') {
      const root=one(document,spec.root);
      if (['HTML','BODY'].includes(root.tagName) || root.isContentEditable || root.closest(forbidden)) fail('SOURCE_CHANGED');
      const rows=query(root,spec.rows).filter(visible);
      if (rows.length>spec.max_rows) fail('LIMIT');
      let characters=0;
      const items=rows.map(row=>{
        const result={};
        for (const [name,field] of Object.entries(spec.fields)) {
          const found=query(row,field.selector).filter(visible);
          if (!found.length && !field.required) {result[name]=null; continue;}
          if (found.length!==1) fail('SOURCE_CHANGED');
          let el=found[0];
          if(field.parent){
            el=el.parentElement;
            if(!el || !root.contains(el) || !visible(el) || ['HTML','BODY'].includes(el.tagName) ||
                el.isContentEditable || el.closest(forbidden)) fail('SOURCE_CHANGED');
          } else safe(el);
          const value=field.attribute===null ? text(el,field.max_chars) : el.getAttribute(field.attribute);
          if (value===null && field.required) fail('SOURCE_CHANGED');
          if (value!==null) {
            if(value.length>field.max_chars) fail('LIMIT');
            characters+=value.length;
            if(characters>1000000) fail('LIMIT');
          }
          result[name]=value;
        }
        return result;
      });
      return {data:{items}};
    }
    const el=control();
    if (command==='bind') return {data:{key:key(el), target:spec.tag==='a' ? el.href : null}};
    if (!bound || key(el)!==bound.key || (spec.tag==='a' && el.href!==bound.target)) fail('CONFLICT');
    if (command==='invoke') HTMLElement.prototype.click.call(el);
    else if (command==='scroll') Element.prototype.scrollBy.call(el,{top:spec.scroll==='forward'?600:-600,behavior:'instant'});
    else fail('OPERATION');
    return {data:{performed:true}};
  } catch(error) {
    const allowed=new Set(['SOURCE_CHANGED','INCOMPLETE','LOGIN_REQUIRED','LIMIT','CONFLICT','OPERATION']);
    return {error:allowed.has(error.message)?error.message:'SOURCE_CHANGED'};
  }
}'''
