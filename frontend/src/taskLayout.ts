type Position={left:number;top:number};
const duration=360;

// Layout coordinates must exclude the transform currently moving a card. A
// server refresh during that movement is not another layout change.
function position(node:HTMLElement,root:HTMLElement):Position {
 let left=0,top=0;
 for(let current:HTMLElement|null=node;current&&current!==root;current=current.offsetParent as HTMLElement|null){
  left+=current.offsetLeft;top+=current.offsetTop;
 }
 return {left,top};
}

export class TaskLayout {
 private positions=new Map<HTMLElement,Position>();
 private animations=new Map<HTMLElement,Animation>();
 update(root:HTMLElement,reduced:boolean){
  const next=new Map<HTMLElement,Position>();
  root.querySelectorAll<HTMLElement>('[data-task-layout]').forEach(node=>{
   const current=position(node,root),previous=this.positions.get(node),running=this.animations.get(node);
   next.set(node,current);
   if(reduced){running?.cancel();this.animations.delete(node);return}
   if(!previous||previous.left===current.left&&previous.top===current.top)return;
   // If another real change interrupts a move, continue from its visible point.
   const transform=running?new DOMMatrixReadOnly(getComputedStyle(node).transform):null;
   const x=previous.left-current.left+(transform?.m41||0),y=previous.top-current.top+(transform?.m42||0);
   running?.cancel();
   const animation=node.animate([{transform:`translate(${x}px,${y}px)`},{transform:'translate(0,0)'}],{duration,easing:'cubic-bezier(.22,.75,.25,1)'});
   this.animations.set(node,animation);
   animation.onfinish=()=>{if(this.animations.get(node)===animation)this.animations.delete(node)};
  });
  for(const [node,animation] of this.animations)if(!next.has(node)){animation.cancel();this.animations.delete(node)}
  this.positions=next;
 }
 clear(){for(const animation of this.animations.values())animation.cancel();this.animations.clear();this.positions.clear()}
}
