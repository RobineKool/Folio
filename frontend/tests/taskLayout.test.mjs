import {test} from 'node:test';
import assert from 'node:assert/strict';
import {TaskLayout} from '../src/taskLayout.ts';

function fixture(){
 const root={nodes:[],querySelectorAll(){return this.nodes}};
 function card(left,top){
  const node={offsetLeft:left,offsetTop:top,offsetParent:root,moves:[],animate(frames,options){
   const animation={frames,options,cancelled:false,cancel(){this.cancelled=true}};
   this.moves.push(animation);return animation;
  }};
  root.nodes.push(node);return node;
 }
 return {root,card,layout:new TaskLayout()};
}

test('a data refresh during a grid move does not restart or reverse the animation',()=>{
 const {root,card,layout}=fixture(),first=card(0,0),second=card(400,0),third=card(0,300);
 layout.update(root,false);root.nodes=[second,third];second.offsetLeft=0;third.offsetLeft=400;third.offsetTop=0;
 layout.update(root,false);
 assert.equal(second.moves[0].frames[0].transform,'translate(400px,0px)');
 assert.equal(third.moves[0].frames[0].transform,'translate(-400px,300px)');
 // Polling and ResizeObserver can run again before those moves finish.
 layout.update(root,false);layout.update(root,false);
 assert.equal(second.moves.length,1);assert.equal(third.moves.length,1);
 assert.equal(second.moves[0].cancelled,false);assert.equal(first.moves.length,0);
});

test('another real layout change continues from the current visible position',()=>{
 const {root,card,layout}=fixture(),node=card(0,300);
 const previousMatrix=globalThis.DOMMatrixReadOnly,previousStyle=globalThis.getComputedStyle;
 globalThis.getComputedStyle=()=>({transform:'matrix(1,0,0,1,0,120)'});
 globalThis.DOMMatrixReadOnly=class{m41=0;m42=120};
 try{
  layout.update(root,false);node.offsetTop=0;layout.update(root,false);
  node.offsetTop=40;layout.update(root,false);
  assert.equal(node.moves[0].cancelled,true);
  assert.equal(node.moves[1].frames[0].transform,'translate(0px,80px)');
 }finally{globalThis.DOMMatrixReadOnly=previousMatrix;globalThis.getComputedStyle=previousStyle}
});

test('group removal moves later content and reduced motion cancels pending moves',()=>{
 const {root,card,layout}=fixture(),heading=card(0,300),laterCard=card(0,360),footer=card(0,700);
 layout.update(root,false);heading.offsetTop=0;laterCard.offsetTop=60;footer.offsetTop=400;
 layout.update(root,false);
 for(const node of root.nodes)assert.equal(node.moves[0].frames[0].transform,'translate(0px,300px)');
 layout.update(root,true);
 for(const node of root.nodes)assert.equal(node.moves[0].cancelled,true);
 footer.offsetTop=350;layout.update(root,true);assert.equal(footer.moves.length,1);
 layout.clear();
});
