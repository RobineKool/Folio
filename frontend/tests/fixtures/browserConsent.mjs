export function syntheticBrowserManifest(){
 return {methods:{web:{kind:'browser',label:'合成网页持仓',scopes:['funds'],operations:['read','next','scroll'],browser:{
  network:{storage_origins:['https://account.example.test'],cookie_domains:['account.example.test'],rules:{
   page:{purpose:'读取合成资产网页',origin:'https://account.example.test',path:'/assets',resources:['document'],credentials:true},
   query:{purpose:'轮询合成登录状态',origin:'https://account.example.test',path:'/login',methods:['POST'],resources:['xhr','fetch'],
    credentials:true,interactive_only:true,encoding:'form',body:{nonce:{}},body_constants:{action:'read'}},
   static:{purpose:'加载公开脚本',origin:'https://static.example.test',path:'/js/',resources:['script'],prefix:true,frames:'any'}}},
  pages:{account:{rule:'page'}},views:{assets:{page:'account',root:'#assets',rows:'.row',max_rows:50,fields:{
   name:{selector:'.name',max_chars:150},value:{selector:'.amount',max_chars:40}}}},
  controls:{next:{page:'account',selector:'#next',label:'下一页',tag:'button',text:'下一页',actions:['invoke']},
   list:{page:'account',selector:'#list',label:'资产列表',tag:'div',actions:['scroll'],scroll:'backward'}}}},
  file:{kind:'file',label:'文件导入',scopes:['funds'],operations:['file']}},
  operations:{read:{capability:'browser.read',purpose:'读取基金名称和市值',spec:{view:'assets'}},
   next:{capability:'browser.invoke',purpose:'读取下一页',spec:{control:'next'}},
   scroll:{capability:'browser.scroll',purpose:'滚动资产列表',spec:{control:'list'}},
   file:{capability:'file.read_text',purpose:'读取本次文件',spec:{format:'pdf'}}},
  scopes:{funds:{label:'基金持仓'}},software:[]};
}
