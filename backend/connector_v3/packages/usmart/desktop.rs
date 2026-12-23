use folio_connector_sdk::{Value,json,request};
use bigdecimal::{BigDecimal as D,Zero};
use regex::Regex;
use std::{collections::{BTreeMap,BTreeSet},str::FromStr};

type R<T> = Result<T,&'static str>;
const GROUPS:[&str;2]=["美股持仓","美股碎股持仓"];
const OTHERS:[&str;3]=["新加坡股持仓","港股持仓","期权持仓"];
const HEADERS:[&str;9]=["代码","数量","持仓盈亏","持仓盈亏比例","今日盈亏","币种","最新市值","购买均价","最新价"];
const CASH:[&str;7]=["净资产","股票市值","多头市值","空头市值","冻结资金","可用现金","可取现金"];
fn rx(pattern:&str)->Regex { Regex::new(pattern).unwrap() }
fn text(value:&Value)->R<&str>{value.as_str().ok_or("INCOMPLETE")}
fn rows(value:&Value)->R<&Vec<Value>>{value.as_array().ok_or("INCOMPLETE")}
fn names(nodes:&[Value])->Vec<&str>{nodes.iter().filter_map(|n|n["name"].as_str()).collect()}
fn identity(nodes:&[Value])->R<String>{
    let all=names(nodes);
    if !all.contains(&"退出登录"){return Err("LOGIN_REQUIRED")}
    if all.iter().any(|n| *n=="dialog" || n.contains("接入点不可用") || n.contains("网络连接失败")){return Err("INCOMPLETE")}
    let pattern=rx(r"^盈立号[:：]\s*([0-9]{5,20})$");
    let ids:BTreeSet<_>=all.iter().filter_map(|n|pattern.captures(n).map(|m|m[1].to_string())).collect();
    if ids.len()!=1 {return Err("IDENTITY")}
    Ok(ids.into_iter().next().unwrap())
}
fn check_identity(nodes:&[Value],state:&Value)->R<()> {
    if identity(nodes)?!=text(&state["identity"])? {return Err("IDENTITY")};Ok(())
}
fn target<'a>(nodes:&'a[Value],pattern:&str,kind:&str)->R<&'a str>{
    let re=rx(pattern);
    let found:Vec<_>=nodes.iter().filter(|n|n["kind"]==kind && !n["offscreen"].as_bool().unwrap_or(true) && re.is_match(n["name"].as_str().unwrap_or(""))).collect();
    if found.len()!=1{return Err("SOURCE_CHANGED")};text(&found[0]["handle"])
}
fn selected(nodes:&[Value])->R<(usize,u64)>{
    let pattern=rx(r"^(美股持仓|美股碎股持仓)\(([0-9]+)\)$");
    let found:Vec<_>=names(nodes).iter().filter_map(|n|pattern.captures(n).map(|m|(if &m[1]==GROUPS[0]{0}else{1},m[2].parse::<u64>()))).collect();
    if found.len()!=1{return Err("SOURCE_CHANGED")};
    Ok((found[0].0,found[0].1.as_ref().map_err(|_|"INCOMPLETE")?.to_owned()))
}
fn counts(nodes:&[Value])->R<Value>{
    let mut result=BTreeMap::new();
    for group in GROUPS.iter().chain(OTHERS.iter()) {
        let pattern=rx(&format!(r"^{} \(([0-9]+)\)$",regex::escape(group)));
        let values:Vec<_>=names(nodes).iter().filter_map(|n|pattern.captures(n).map(|m|m[1].parse::<u64>())).collect();
        if values.len()!=1{return Err("INCOMPLETE")}
        let number=values[0].as_ref().map_err(|_|"INCOMPLETE")?.to_owned();
        if number>1000 || (OTHERS.contains(group) && number!=0){return Err("INCOMPLETE")}
        result.insert(group.to_string(),number);
    }
    Ok(json!(result))
}
fn number(value:&Value,percent:bool)->R<D>{
    let mut s=text(value)?.trim();
    for prefix in ["盘前","盘后","夜盘","24h"] {if let Some(rest)=s.strip_prefix(prefix){s=rest.trim();break}}
    if percent {s=s.strip_suffix('%').ok_or("INCOMPLETE")?}
    if s.len()>35 || !rx(r"^[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?$").is_match(s){return Err("INCOMPLETE")}
    D::from_str(&s.replace(',',"")).map_err(|_|"INCOMPLETE")
}
fn dec(s:&str)->D{D::from_str(s).unwrap()}
fn decimal(value:&D)->String {value.to_plain_string()}
fn descendants<'a>(nodes:&'a[Value],root:&Value)->Vec<&'a Value>{
    let mut ids=BTreeSet::from([root["handle"].as_str().unwrap_or("").to_string()]);let mut out=vec![];
    for node in nodes {
        if ids.contains(node["parent"].as_str().unwrap_or("")) {ids.insert(node["handle"].as_str().unwrap_or("").to_string());out.push(node)}
    };out
}
fn table(nodes:&[Value],group:usize)->R<Value>{
    let (current,count)=selected(nodes)?;
    if current!=group{return Err("SOURCE_CHANGED")}
    let tables:Vec<_>=nodes.iter().filter(|n|n["kind"]=="TableControl").collect();
    if tables.is_empty()&&names(nodes).contains(&"暂无持仓") {return Ok(json!({"rows":[],"reported_count":count,"empty_confirmed":true}))}
    if tables.len()!=4{return Err("INCOMPLETE")}
    let mut matrices=vec![];
    for t in tables {
        let mut matrix=vec![];
        for row in descendants(nodes,t) {
            if row["kind"]!="DataItemControl" {continue}
            let children:Vec<_>=nodes.iter().filter(|n|n["parent"]==row["handle"]).collect();
            if !children.is_empty()&&children.iter().all(|n|n["kind"]=="DataItemControl") {
                matrix.push(children.iter().map(|n|n["name"].clone()).collect::<Vec<_>>());
            }
        };matrices.push(matrix);
    }
    if json!(matrices[0])!=json!([["操作","股票名称"]]) || json!(matrices[1])!=json!([HEADERS]) {return Err("SOURCE_CHANGED")}
    if matrices[2].is_empty() || matrices[2].len()>1000 || matrices[2].len()!=matrices[3].len(){return Err("INCOMPLETE")}
    let mut result=vec![];
    for (left,right) in matrices[2].iter().zip(&matrices[3]){
        if left.len()!=2 || right.len()!=9{return Err("INCOMPLETE")}
        // Sold positions remain in the displayed row count. Each of the two
        // observations must show an exact zero value for a zero quantity.
        if number(&right[1],false)?.is_zero() && !number(&right[6],false)?.is_zero(){return Err("INCOMPLETE")}
        result.push(json!({"name":left[1],"cells":right}));
    }
    Ok(json!({"rows":result,"reported_count":count,"headers":HEADERS,"complete":true}))
}
fn stable(table:&Value)->R<Value>{
    Ok(json!(rows(&table["rows"] )?.iter().map(|r|json!([r["name"],r["cells"][0],r["cells"][1],r["cells"][5],r["cells"][7]])).collect::<Vec<_>>()))
}
fn cash_overview_visible(nodes:&[Value])->bool{
    // Only skip opening the tab when its actual content is already present.
    // A visible tab label alone also exists on the Other/USD tab.
    let texts:Vec<_>=nodes.iter().filter(|n|n["kind"]=="TextControl").map(|n|n["name"].as_str().unwrap_or("")).collect();
    let start=texts.iter().position(|n|*n=="美股资产");
    let end=texts.iter().position(|n|*n=="证券交易");
    match (start,end){
        (Some(a),Some(b)) if a<b=>texts.get(a..a+3)==Some(&["美股资产","资产总览","(美元)"][..])
            && CASH.iter().all(|field|texts[a..b].contains(field)),
        _=>false
    }
}
fn cash(nodes:&[Value])->R<Value>{
    let all=names(nodes);
    if !all.contains(&"退出登录") || all.contains(&"dialog") || all.iter().any(|n|n.contains("连接失败")||n.contains("接入点不可用")){return Err("LOGIN_REQUIRED")}
    let start:Vec<_>=all.iter().enumerate().filter(|(_,n)|**n=="美股资产").map(|(i,_)|i).collect();
    let end:Vec<_>=all.iter().enumerate().filter(|(_,n)|**n=="证券交易").map(|(i,_)|i).collect();
    if start.len()!=1||end.len()!=1||start[0]>=end[0]{return Err("SOURCE_CHANGED")}
    let texts:Vec<_>=nodes[start[0]..end[0]].iter().filter(|n|n["kind"]=="TextControl").map(|n|n["name"].clone()).collect();
    if texts.len()<3||json!(&texts[..3])!=json!(["美股资产","资产总览","(美元)"]){return Err("SOURCE_CHANGED")}
    let mut values=BTreeMap::new();
    for field in CASH {
        let positions:Vec<_>=texts.iter().enumerate().filter(|(_,v)|**v==field).map(|(i,_)|i).collect();
        if positions.len()!=1||positions[0]+1>=texts.len(){return Err("INCOMPLETE")}
        let value=number(&texts[positions[0]+1],false)?;
        if value<D::zero(){return Err("INCOMPLETE")};values.insert(field,value);
    }
    let total=&values["可用现金"]+&values["冻结资金"];
    if values["空头市值"]!=D::zero() || (&values["股票市值"]-&values["多头市值"]).abs()>dec("0.02") ||
        (&values["净资产"]-&values["股票市值"]-&total).abs()>dec("0.03"){return Err("INCOMPLETE")}
    Ok(json!({"fields":values.iter().map(|(k,v)|(k.to_string(),decimal(v))).collect::<BTreeMap<_,_>>(),"total":decimal(&total)}))
}
fn stable_cash(value:&Value)->Value{
    // Market valuation can change while cash remains unchanged. Each reading
    // has already reconciled net assets - stocks against cash independently.
    json!([value["total"],value["fields"]["可用现金"],value["fields"]["冻结资金"],
        value["fields"]["可取现金"],value["fields"]["空头市值"]])
}
fn holdings(state:&Value)->R<(Vec<Value>,String)>{
    if state["cash_only"]==true{
        let total=text(&state["cash"]["total"])?;
        return Ok((vec![json!({"symbol":"CASH.USD","name":"美元现金","currency":"USD","category":"cash","quantity":total,"price":"1","value":total,
            "note":"盈立 SG 美股资产：可用现金与冻结资金合计；不叠加可取现金或购买力。"})],total.into()))
    }
    let groups=rows(&state["groups"])?;
    if groups.len()!=2{return Err("INCOMPLETE")}
    let n=rows(&groups[0]["rows"] )?.len() as u64;let f=rows(&groups[1]["rows"] )?.len() as u64;
    let a=state["counts"][GROUPS[0]].as_u64().ok_or("INCOMPLETE")?;
    let b=state["counts"][GROUPS[1]].as_u64().ok_or("INCOMPLETE")?;
    if groups[0]["reported_count"]!=a || groups[1]["reported_count"]!=f || !((a==n&&b==f)||(a==n+f&&(b==0||b==f))){return Err("INCOMPLETE")}
    let mut output=vec![];let mut seen=BTreeSet::new();let mut total=D::zero();
    for group in groups {
        for row in rows(&group["rows"])? {
            let cells=rows(&row["cells"])?;let name=text(&row["name"])?;
            if cells.len()!=9||name.is_empty()||name.chars().count()>150{return Err("INCOMPLETE")}
            let symbol=text(&cells[0])?;
            if !rx(r"^[A-Z][A-Z0-9.\-]{0,14}$").is_match(symbol)||cells[5]!="USD"||!seen.insert(symbol.to_string()){return Err("INCOMPLETE")}
            let q=number(&cells[1],false)?;let price=number(&cells[8],false)?;let value=number(&cells[6],false)?;let unit=number(&cells[7],false)?;
            let gain=number(&cells[2],false)?;let percent=number(&cells[3],true)?;let daily=number(&cells[4],false)?;
            if q<D::zero()||price<D::zero()||value<D::zero()||unit<D::zero()||(&value-&q*&price).abs()>dec("0.02")+&q*dec("0.005"){return Err("INCOMPLETE")}
            if q.is_zero(){continue}
            total+=&value;
            output.push(json!({"symbol":symbol,"name":name,"market":"us_stock","category":crate::category(symbol),"currency":"USD",
                "quantity":decimal(&q),"price":decimal(&price),"value":decimal(&value),"cost":decimal(&(&q*&unit)),
                "note":"盈立 SG 桌面美股持仓；购买均价按客户端显示精度记录。",
                "reported_returns":{"daily_label":"今日盈亏","daily":decimal(&daily),"cumulative_label":"持仓盈亏",
                    "cumulative":decimal(&gain),"percent":decimal(&percent),"unit_cost":decimal(&unit)}}));
        }
    }
    // Preserve the current desktop rule: an empty securities account requires
    // a complete statement, never infer permission to clear from a blank UI.
    if output.is_empty(){return Err("INCOMPLETE")}
    Ok((output,decimal(&total)))
}
fn progress(state:&Value,phase:&str)->&'static str{
    if state["cash_only"]!=true{return if phase.starts_with("prepare_"){"prepare"}else{"read"}}
    match phase {"entry"=>"entry","initial"=>"identity","finished"=>"identity_verify",_=>"cash"}
}
fn read(mut state:Value,phase:&str,page:&str)->Value{
    // Distinct read operations bind independent host evidence to each table and
    // inventory. Their signed guards require the corresponding visible page.
    let operation=match phase {
        "menu"|"next_group"|"final_menu"=>"group_counts",
        "table_first"|"table_second"=>if state["group"]==0{"regular_positions"}else{"fractional_positions"},
        _=>page
    };
    let label=progress(&state,phase);
    state["phase"]=json!(phase);request(state,operation,json!({}),label)
}
fn action(mut state:Value,op:&str,handle:&str,next:&str,page:&str)->Value{
    let label=progress(&state,next);
    state["phase"]=json!("action");state["after"]=json!(next);state["page"]=json!(page);
    request(state,op,json!({"handle":handle}),label)
}
fn choose(state:Value,nodes:&[Value],group:usize,next:&str)->R<Value>{
    let handle=target(nodes,&format!(r"^{} \([0-9]+\)$",GROUPS[group]),"TextControl")?;
    Ok(action(state,if group==0{"choose_regular"}else{"choose_fractional"},handle,next,"home"))
}
fn menu(state:Value,nodes:&[Value],next:&str)->R<Value>{
    let (group,_)=selected(nodes)?;
    let handle=target(nodes,&format!(r"^{}\([0-9]+\)$",GROUPS[group]),"TextControl")?;
    Ok(action(state,if group==0{"open_regular"}else{"open_fractional"},handle,next,"home"))
}

pub fn step(input:Value)->R<Value>{
    let mut state=input["state"].clone();let event=&input["event"];let context=&input["context"];
    if event["kind"]=="start"{
        state=json!({"cash_only":context["method"]=="desktop_cash","receipts":[],"groups":[]});
        return Ok(read(state,"entry","entry"))
    }
    if event["kind"]!="observation"{return Err("INCOMPLETE")}
    let phase=text(&state["phase"] )?.to_string();
    if phase=="action"{
        if event["data"]["performed"]!=true{return Err("INCOMPLETE")}
        let next=text(&state["after"] )?.to_string();let page=text(&state["page"] )?.to_string();return Ok(read(state,&next,&page))
    }
    let nodes=rows(&event["data"]["nodes"])?;
    let all=names(nodes);
    if !all.contains(&"退出登录"){return Err("LOGIN_REQUIRED")}
    if all.iter().any(|n|*n=="dialog"||n.contains("接入点不可用")||n.contains("网络连接失败")){return Err("INCOMPLETE")}
    state["receipts"].as_array_mut().ok_or("INCOMPLETE")?.push(event["receipt"].clone());
    if !phase.starts_with("cash_") && phase!="trade" && phase!="entry" {if phase!="initial"{check_identity(nodes,&state)?}}
    match phase.as_str(){
        "entry"=>{
            let pages:Vec<_>=nodes.iter().filter(|n|n["kind"]=="DocumentControl"
                && ["/renderer/sg.html#/personal","/renderer/sg.html#/trade"].contains(&n["route"].as_str().unwrap_or(""))).collect();
            if pages.is_empty(){return Err("START_PAGE")}
            if pages.len()!=1{return Err("SOURCE_CHANGED")}
            if pages[0]["route"]!="/renderer/sg.html#/personal"{return Err("START_PAGE")}
            Ok(read(state,"initial","home"))
        },
        "initial"=>{
            state["identity"]=json!(identity(nodes)?);
            if state["cash_only"]==true{return Ok(action(state,"to_trade",target(nodes,r"^交易$","HyperlinkControl")?,"trade","trade"))}
            let original=selected(nodes)?.0;state["original"]=json!(original);
            // After entering My the regular badge may still be a local zero;
            // loading fractional positions initializes the combined inventory.
            // This preparation precedes every authoritative count/table read.
            // The later inventory equality and independent host proof stay exact.
            if original==1 {
                Ok(action(state,"refresh",target(nodes,r"^刷新$","TextControl")?,"prepare_ready","home"))
            }else{menu(state,nodes,"prepare_menu")}
        },
        "prepare_menu"=>{counts(nodes)?;choose(state,nodes,1,"prepare_selected")},
        "prepare_selected"=>{
            if selected(nodes)?.0!=1{return Err("SOURCE_CHANGED")}
            Ok(action(state,"refresh",target(nodes,r"^刷新$","TextControl")?,"prepare_ready","home"))
        },
        "prepare_ready"=>{
            if selected(nodes)?.0!=1{return Err("SOURCE_CHANGED")}
            menu(state,nodes,"menu")
        },
        "menu"=>{state["counts"]=counts(nodes)?;state["group"]=json!(0);choose(state,nodes,0,"selected")},
        "selected"=>{
            if selected(nodes)?.0!=state["group"].as_u64().ok_or("INCOMPLETE")? as usize{return Err("SOURCE_CHANGED")}
            Ok(action(state,"refresh",target(nodes,r"^刷新$","TextControl")?,"table_first","home"))
        },
        "table_first"=>{state["first"]=table(nodes,state["group"].as_u64().ok_or("INCOMPLETE")? as usize)?;Ok(read(state,"table_second","home"))},
        "table_second"=>{
            let group=state["group"].as_u64().ok_or("INCOMPLETE")? as usize;let second=table(nodes,group)?;
            if second["reported_count"]!=state["first"]["reported_count"]||stable(&second)?!=stable(&state["first"])?{return Err("INCOMPLETE")}
            state["groups"].as_array_mut().ok_or("INCOMPLETE")?.push(second);
            menu(state,nodes,if group==0{"next_group"}else{"final_menu"})
        },
        "next_group"=>{if counts(nodes)?!=state["counts"]{return Err("INCOMPLETE")};state["group"]=json!(1);choose(state,nodes,1,"selected")},
        "final_menu"=>{if counts(nodes)?!=state["counts"]{return Err("INCOMPLETE")};let original=state["original"].as_u64().ok_or("INCOMPLETE")? as usize;choose(state,nodes,original,"finished")},
        "trade"=>{
            if names(nodes).contains(&"美股碎股资产") && !names(nodes).contains(&"美股资产"){
                Ok(action(state,"open_assets",target(nodes,r"^美股碎股资产$","TextControl")?,"cash_menu","trade"))
            }else{
                if names(nodes).iter().filter(|n|**n=="美股资产").count()!=1{return Err("SOURCE_CHANGED")}
                if cash_overview_visible(nodes){
                    // This host-owned trade read is already the first complete
                    // balance observation. Keep the independent second read and
                    // the stable account checks on both sides of the balances.
                    state["cash"]=cash(nodes)?;
                    return Ok(read(state,"cash_second","trade"))
                }
                Ok(action(state,"overview",target(nodes,r"^资产总览$","TextControl")?,"cash_first","trade"))
            }
        },
        "cash_menu"=>Ok(action(state,"choose_assets",target(nodes,r"^美股资产$","TextControl")?,"trade","trade")),
        "cash_first"=>{state["cash"]=cash(nodes)?;Ok(read(state,"cash_second","trade"))},
        "cash_second"=>{
            let latest=cash(nodes)?;
            if stable_cash(&latest)!=stable_cash(&state["cash"]){return Err("INCOMPLETE")}
            state["cash"]=latest;
            Ok(action(state,"to_personal",target(nodes,r"^我的$","HyperlinkControl")?,"finished","home"))
        },
        "finished"=>{
            if state["cash_only"]!=true && selected(nodes)?.0!=state["original"].as_u64().ok_or("INCOMPLETE")? as usize{return Err("SOURCE_CHANGED")}
            let (holdings,total)=holdings(&state)?;
            let scope=if state["cash_only"]==true{"desktop_usd_cash"}else{"desktop_us_equities"};
            Ok(json!({"result":{"identity":{"kind":"stable","value":state["identity"],"evidence":state["receipts"]},
                "batches":[{"scope":scope,"kind":"quantity_value","as_of":context["acquired_at"],"timestamp_kind":"retrieved",
                    "holdings":holdings,"totals":{"USD":total},"evidence":state["receipts"],"valuation":"source",
                    "warnings":[if state["cash_only"]==true {"仅更新美元现金；美股持仓由美股任务或最近结单提供，其他币种现金和负债沿用结单。"}
                        else {"仅更新美股及美股碎股；美元现金由现金任务或最近结单提供，其他资产保留。"},
                        "时间为桌面读取时间；市值及盈亏使用客户端当前交易时段口径。",
                        "购买均价按客户端显示精度记录；手动盈亏或成本设置优先。"]}]}}))
        },
        _=>Err("INCOMPLETE")
    }
}
