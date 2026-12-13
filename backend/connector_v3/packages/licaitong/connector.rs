//! Provider-owned certificate and mailbox workflow; no imports or host paths.
use bigdecimal::{BigDecimal as D, Zero};
use folio_connector_sdk::{json, Value, request, fail};
use regex::Regex;
use std::{collections::BTreeSet, str::FromStr};
use unicode_normalization::UnicodeNormalization;
mod web;

fn rx(s:&str)->Regex { Regex::new(s).unwrap() }
fn one(text:&str,pattern:&Regex)->Result<String,&'static str> {
    let mut found=pattern.captures_iter(text);
    let value=found.next().ok_or("INCOMPLETE")?[1].to_string();
    if found.next().is_some(){return Err("INCOMPLETE")}; Ok(value)
}
fn decimal(s:&str,max_places:usize)->Result<D,&'static str> {
    if s.len()>40 {return Err("INCOMPLETE")}
    let (whole,fraction)=s.split_once('.').ok_or("INCOMPLETE")?;
    if !(2..=max_places).contains(&fraction.len()) || !fraction.bytes().all(|b|b.is_ascii_digit()) {return Err("INCOMPLETE")}
    let groups:Vec<_>=whole.split(',').collect();
    if groups.iter().any(|g|g.is_empty() || !g.bytes().all(|b|b.is_ascii_digit())) ||
        (groups.len()>1 && (groups[0].len()>3 || groups[1..].iter().any(|g|g.len()!=3))) {return Err("INCOMPLETE")}
    D::from_str(&s.replace(',',"")).map_err(|_|"INCOMPLETE")
}
fn parse(data:&Value,receipt:&Value)->Result<(String,Value),&'static str> {
    let raw=data["pages"].as_array().ok_or("INCOMPLETE")?;
    if raw.is_empty() || raw.len()>30 {return Err("INCOMPLETE")}
    let original:Vec<&str>=raw.iter().map(|v|v.as_str().ok_or("INCOMPLETE")).collect::<Result<_,_>>()?;
    if original.iter().map(|p|p.chars().count()).sum::<usize>()>1_000_000 || data["text"]!=original.join("\n") {return Err("INCOMPLETE")}
    let page_number=rx(r"(?m)^\s*([0-9]+)[ \t]*/\s*([0-9]+)[ \t]*$");
    let document=rx(r"(?i)编号\s*\(NO\.\)\s*:\s*([0-9]+)");
    let mut serial=None;let mut parts=vec![];
    for (i,page) in original.iter().enumerate() {
        let page=page.nfkc().collect::<String>().replace('\r',"");
        let mut numbers=page_number.captures_iter(&page);
        let number=numbers.next().ok_or("INCOMPLETE")?;
        if number[1]!=(i+1).to_string() || number[2]!=raw.len().to_string() || numbers.next().is_some(){return Err("INCOMPLETE")}
        let current=one(&page,&document)?;
        if serial.as_ref().is_some_and(|s|s!=&current){return Err("INCOMPLETE")};serial=Some(current);
        parts.push(document.replace_all(&page_number.replace_all(&page,""),"").into_owned());
    }
    let text=parts.join("\n");
    if ["腾讯理财通","基金资产持有明细","腾安基金销售","查询份额","查询市值(元)"].iter().any(|v|!text.contains(v)){return Err("INCOMPLETE")}
    let account=one(&text,&rx(r"腾讯理财通账户\s*\(\s*账号\s*:\s*([0-9]+)\s*\)"))?;
    if account.len()>200{return Err("IDENTITY")}
    let date=rx(r"截止\s*([0-9]{4})年\s*([0-9]{1,2})月\s*([0-9]{1,2})日\s*([0-9]{1,2})时\s*([0-9]{1,2})分\s*([0-9]{1,2})秒");
    let mut dates=date.captures_iter(&text);let date=dates.next().ok_or("INCOMPLETE")?;
    if dates.next().is_some(){return Err("INCOMPLETE")}
    let values:Vec<u32>=(1..=6).map(|i|date[i].parse().map_err(|_|"INCOMPLETE")).collect::<Result<_,_>>()?;
    let (y,m,d)=(values[0],values[1],values[2]);
    let leap=y%4==0 && (y%100!=0 || y%400==0);
    let days=match m {1|3|5|7|8|10|12=>31,4|6|9|11=>30,2=>if leap{29}else{28},_=>0};
    if y==0 || d==0 || d>days || values[3]>23 || values[4]>59 || values[5]>59 {return Err("INCOMPLETE")}
    let stamp=format!("{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}+08:00",values[3],values[4],values[5]);
    let n=r"((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\.[0-9]{2,8})";
    let total=decimal(&one(&text,&rx(&format!(r"基金资产合计人民币\s*{n}\s*元")))?,2)?;
    let start=text.find("序号").ok_or("INCOMPLETE")?+"序号".len();
    let end=text[start..].find("注意事项").ok_or("INCOMPLETE")?+start;
    let headers=["序号","NO.","基金名称","Fund name","基金代码","Fund code","查询份额","Fund shares","查询市值(元)","Market value(CNY)"];
    let body=text[start..end].lines().map(str::trim).filter(|l|!headers.contains(l)).collect::<Vec<_>>().join("\n");
    let body=body.trim();let mut starts=vec![];let mut offset=0;
    for line in body.split('\n') {
        let digits=line.bytes().take_while(|b|b.is_ascii_digit()).count();
        if (1..=4).contains(&digits) && line.as_bytes().get(digits).is_some_and(|b|*b==b' '||*b==b'\t') && !line[digits..].trim().is_empty() {
            if starts.len()>=1000{return Err("INCOMPLETE")};starts.push(offset);
        }
        offset+=line.len()+1;
    }
    if starts.first()!=Some(&0){return Err("INCOMPLETE")}
    let settings:Value=folio_connector_sdk::serde_from_slice(include_str!("certificate-proof.json").as_bytes()).unwrap();
    let reject=rx(r"[0-9]{6}|[0-9]+\.[0-9]+|查询|Fund|Market");
    let mut codes=BTreeSet::new();let mut holdings=vec![];let mut sum=D::zero();
    for (i,start) in starts.iter().enumerate() {
        let block=&body[*start..*starts.get(i+1).unwrap_or(&body.len())];
        let cells:Vec<_>=block.split_whitespace().collect();
        if cells.len()<5 || cells[0].parse::<usize>().ok()!=Some(i+1){return Err("INCOMPLETE")}
        let code=cells[cells.len()-3];let name=cells[1..cells.len()-3].join("");
        if name.is_empty() || name.chars().count()>150 || reject.is_match(&name) || code.len()!=6 || !code.bytes().all(|b|b.is_ascii_digit()) || !codes.insert(code){return Err("INCOMPLETE")}
        let quantity=decimal(cells[cells.len()-2],8)?;let value=decimal(cells[cells.len()-1],2)?;
        if quantity==D::zero() && value!=D::zero(){return Err("INCOMPLETE")};sum+=&value;
        holdings.push(json!({"symbol":code,"name":name,"market":"cn_fund","currency":"CNY",
            "category":if name.contains("货币"){"money_fund"}else{"other"},"risk":"unclassified",
            "quantity":quantity.to_string(),"value":value.to_string(),"note":settings["note"]}));
    }
    if sum!=total{return Err("INCOMPLETE")}
    Ok((account,json!({"scope":"holdings","kind":"quantity_value","as_of":stamp,"timestamp_kind":"source",
        "valuation":"source","holdings":holdings,"totals":{"CNY":total.to_string()},"warnings":settings["warnings"],"evidence":[receipt]})))
}

fn workflow(mut input:Value)->Result<Value,&'static str> {
    let method=input["context"]["method"].as_str().ok_or("INCOMPLETE")?;
    if !matches!(method,"file"|"mail"){return Err("INCOMPLETE")}
    let mail=method=="mail";
    let event=input["event"].take();
    if event["kind"]=="start" {
        return Ok(if mail {request(json!({"phase":"mail"}),"mailbox",json!({}),"reading")}
            else {request(json!({"phase":"file"}),"certificate",json!({}),"reading")});
    }
    if event["kind"]!="observation" || !event["receipt"].is_string(){return Err("INCOMPLETE")}
    let mut state=input["state"].take();
    if state["phase"]=="mail" {
        let items=event["data"]["items"].as_array().ok_or("INCOMPLETE")?;
        if items.is_empty() || items.len()>50{return Err("INCOMPLETE")}
        let mut hashes=BTreeSet::new();let mut pending=vec![];
        for item in items {
            let hash=item["source_hash"].as_str().ok_or("INCOMPLETE")?;
            if hash.len()!=64 || !hash.bytes().all(|b|b.is_ascii_hexdigit()) || !item["handle"].is_string(){return Err("INCOMPLETE")}
            if hashes.insert(hash){pending.push(item.clone())}
        }
        let arguments=json!({"handle":pending[0]["handle"]});
        return Ok(request(json!({"phase":"attachment","items":pending,"index":0,"batches":[],"account":null}),"attachment",arguments,"reading"));
    }
    let (account,batch)=parse(&event["data"],&event["receipt"])?;
    if state["phase"]=="file" {
        return Ok(json!({"result":{"identity":{"kind":"stable","value":account,"evidence":[event["receipt"]]},"batches":[batch]}}));
    }
    if state["phase"]!="attachment"{return Err("INCOMPLETE")}
    let index=state["index"].as_u64().ok_or("INCOMPLETE")? as usize;
    if event["data"]["source_hash"]!=state["items"][index]["source_hash"]{return Err("INCOMPLETE")}
    if !state["account"].is_null() && state["account"]!=account{return Err("IDENTITY")}
    state["account"]=json!(account);
    let batches=state["batches"].as_array_mut().ok_or("INCOMPLETE")?;
    if batches.iter().any(|b|b["as_of"]==batch["as_of"]){return Err("SOURCE_CHANGED")};batches.push(batch);
    let items=state["items"].as_array().ok_or("INCOMPLETE")?;
    if index+1<items.len() {
        let args=json!({"handle":items[index+1]["handle"]});state["index"]=json!(index+1);
        return Ok(request(state,"attachment",args,"reading"));
    }
    let mut history=state["batches"].take().as_array().ok_or("INCOMPLETE")?.clone();
    history.sort_by_key(|b|b["as_of"].as_str().unwrap_or("").to_string());
    let refs:Vec<Value>=history.iter().map(|b|b["evidence"][0].clone()).collect();
    let latest=history.pop().ok_or("INCOMPLETE")?;
    Ok(json!({"result":{"identity":{"kind":"stable","value":account,"evidence":refs},"batches":[latest],"history":history}}))
}
fn connector(input:Value)->Value {
    let result=if input["context"]["method"]=="web"{web::workflow(input)}else{workflow(input)};
    match result{Ok(value)=>value,Err(code)=>fail(code)}
}
folio_connector_sdk::export_connector!(connector);
