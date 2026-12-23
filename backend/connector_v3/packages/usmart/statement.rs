//! Pure parsers: no WASI, networking, files, credentials or host imports.
use bigdecimal::{BigDecimal as D, Zero};
use regex::Regex;
use folio_connector_sdk::{json, Value, request};
use std::{collections::{BTreeMap}, str::FromStr};
use unicode_normalization::UnicodeNormalization;

fn rx(s: &str) -> Regex { Regex::new(s).unwrap() }
fn dec(s: &str) -> Result<D, String> { D::from_str(&s.replace(',', "")).map_err(|_| "数值格式异常".into()) }
fn amount(text: &str, label: &str) -> Result<D, String> {
    let re = rx(&format!(r"{}\s+(-?(?:[0-9]+|[0-9]{{1,3}}(?:,[0-9]{{3}})+)(?:\.[0-9]+)?)", regex::escape(label)));
    let values: Vec<_> = re.captures_iter(text).collect();
    if values.len() != 1 { return Err("金额字段不唯一".into()); }
    dec(&values[0][1])
}
fn one(text: &str, pattern: &str) -> Result<String, String> {
    let re = rx(pattern);
    let values: Vec<_> = re.captures_iter(text).collect();
    if values.len() != 1 { return Err("身份或日期字段缺失/重复".into()); }
    Ok(values[0][1].to_string())
}
fn section<'a>(text: &'a str, start: &str, end: &str) -> Result<&'a str, String> {
    if text.matches(start).count() != 1 || text.matches(end).count() != 1 { return Err("结单区段不完整".into()); }
    let body = text.split_once(start).unwrap().1;
    body.split_once(end).map(|v| v.0).ok_or("结单区段顺序异常".into())
}
fn activity(text: &str, day: &str) -> Value {
    match activity_checked(text, day) {
        Ok(trades) => json!({"version":1,"complete":true,"reason":"成交、逐项费用及结单现金汇总已对平；证券提存为空。","trades":trades}),
        Err(_) => json!({"version":1,"complete":false,"reason":"结单缺少完整成交、费用或证券提存证据，自动成本暂停。","trades":[]})
    }
}
fn activity_checked(text: &str, day: &str) -> Result<Vec<Value>, String> {
    let trades = section(text, "股票交易明细", "期权交易明细")?;
    let flows = section(text, "资金出入", "证券提存")?;
    let transfers = section(text, "证券提存", "沽空融资利息")?;
    if !transfers.contains("暂无数据") || rx(r"(?:USD|HKD|SGD).*\d{4}-\d{2}-\d{2}").is_match(transfers) { return Err("存在转仓".into()); }
    let n = r"(-?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?)";
    let re = rx(&format!(r"(?m)^([A-Z][A-Z0-9.\-]*)[ \t]+.+?[ \t]+美国股票[ \t]+美股[ \t]+(买入|卖出)[ \t]+{n}[ \t]+USD[ \t]+{n}[ \t]+{n}[ \t]+(\d{{4}}-\d{{2}}-\d{{2}})[ \t]+\d{{4}}-\d{{2}}-\d{{2}}[ \t]*$"));
    let parsed: Vec<_> = re.captures_iter(trades).collect();
    if parsed.len() != rx(r"(?m)^\S+[^\n]*\b(?:USD|HKD|SGD)\b[^\n]*\d{4}-\d{2}-\d{2}").find_iter(trades).count() || (parsed.is_empty() && !trades.contains("暂无数据")) { return Err("成交行不完整".into()); }
    let mut sums: BTreeMap<(String,String), (D,D,D,D,bool)> = BTreeMap::new();
    for row in parsed {
        if &row[6] != day { return Err("日期不同".into()); }
        let q=dec(&row[3])?; let p=dec(&row[4])?; let a=dec(&row[5])?;
        if q<=D::zero() || p<=D::zero() || a<=D::zero() || (&q*&p-&a).abs()>dec("0.02")? { return Err("成交不平".into()); }
        let side = if &row[2]=="买入" {"buy"} else {"sell"}.to_string();
        let entry = sums.entry((row[1].to_string(),side)).or_insert((D::zero(),D::zero(),D::zero(),D::zero(),false));
        entry.0+=q; entry.1+=a;
    }
    let flow_re=rx(&format!(r"(?m)^(买入股票|卖出股票)(费用)?[ \t]+USD[ \t]+{n}[ \t]+(\d{{4}}-\d{{2}}-\d{{2}})[ \t]+([A-Z][A-Z0-9.\-]*)[^\n]*$"));
    let parsed:Vec<_>=flow_re.captures_iter(flows).collect();
    if parsed.len()!=rx(r"(?m)^\S+[^\n]*\bUSD\b[^\n]*\d{4}-\d{2}-\d{2}").find_iter(flows).count() || (parsed.is_empty()&&!flows.contains("暂无数据")) { return Err("资金行不完整".into()); }
    for row in parsed {
        if &row[4]!=day { return Err("日期不同".into()); }
        let side=if &row[1]=="买入股票" {"buy"} else {"sell"}.to_string();
        let key=(row[5].to_string(),side.clone());
        let entry=sums.get_mut(&key).ok_or("资金与成交不一致")?;
        let a=dec(&row[3])?;
        if row.get(2).is_some() {
            if a>D::zero(){return Err("费用符号错误".into());} entry.2-=a; entry.4=true;
        } else {
            if (side=="buy"&&a>=D::zero())||(side=="sell"&&a<=D::zero()){return Err("资金方向错误".into());} entry.3+=a.abs();
        }
    }
    let mut buys=D::zero(); let mut sells=D::zero(); let mut fees=D::zero(); let mut output=vec![];
    for ((symbol,side),(quantity,total,fee,cash,seen)) in &sums {
        if !seen || total!=cash {return Err("缺失费用或资金不平".into());}
        if side=="buy" {buys+=total;} else {sells+=total;} fees+=fee;
        output.push(json!({"symbol":symbol,"side":side,"quantity":quantity.to_string(),"amount":total.to_string(),"fee":fee.to_string()}));
    }
    if !sums.is_empty() && (amount(text,"总买入金额")?!=buys || amount(text,"总卖出金额")?!=sells || amount(text,"变动金额总计")?!=sells-buys-fees) {return Err("现金汇总不平".into());}
    Ok(output)
}

fn parse(text:&str,receipt:&Value)->Result<(String,Value),String> {
    let text=text.nfkc().collect::<String>().replace('戶',"户").replace('⻨',"麦").replace('⻜',"飞").replace('⻢',"马");
    let day=one(&text,r"结单日期\s+(\d{4}-\d{2}-\d{2})")?;
    let account=one(&text,r"账户号码\s+(\d+)")?;
    let stamp=format!("{day}T00:00:00+08:00");
    let markets:Vec<String>=rx(r"市场/币种[ \t]+[^\s/]+/([A-Z]{3})").captures_iter(&text).map(|m|m[1].to_string()).collect();
    if markets!=vec!["USD"] || !text.contains("碎股持仓明细"){return Err("INCOMPLETE".into())}
    for title in ["期权做多持仓记录","期权做空持仓记录","沽空持仓明细","结构性产品持仓明细","基金持仓明细","其他金融资产持仓明细"] {
        if let Some((_,body))=text.split_once(title) {
            if text.matches(title).count()!=1 || !body.chars().take(240).collect::<String>().contains("暂无数据"){return Err("INCOMPLETE".into())}
        }
    }
    let body=section(&text,"股票持仓明细","期权做多持仓记录")?;
    let n=r"(-?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?)";
    let pattern=format!(r"(?m)^([A-Z][A-Z0-9.\-]*)[ \t]+(.+?)[ \t]+(?:美国股票|香港股票|新加坡股票)[ \t]+([A-Z]{{3}})[ \t]+{n}[ \t]+{n}[ \t]+{n}[ \t]+{n}[ \t]+{n}%[ \t]+{n}[ \t]*$");
    let mut holdings=vec![];let mut total=D::zero();let mut exact=D::zero();let mut unsettled=false;
    for row in rx(&pattern).captures_iter(body) {
        if &row[3]!="USD"{return Err("INCOMPLETE".into())}
        let q=dec(&row[4])?;let settled=dec(&row[5])?;let price=dec(&row[6])?;let value=dec(&row[7])?;
        if [&q,&settled,&price,&value].iter().any(|v|**v<D::zero()){return Err("INCOMPLETE".into())}
        total+=&value;exact+=&q*&price;unsettled|=q!=settled;
        holdings.push(json!({"symbol":&row[1],"name":&row[2],"currency":"USD","market":"us_stock","category":crate::category(&row[1]),"risk":"high",
            "quantity":q.to_string(),"settled":settled.to_string(),"price":price.to_string(),"value":value.to_string(),
            "price_as_of":stamp,"note":"结单收市价；成本未提供；风险为内部默认分类"}));
    }
    if holdings.len()>1000 || (holdings.is_empty()&&!body.contains("暂无数据")) ||
        rx(r"(?m)^[A-Z][^\n]*[ \t](?:USD|HKD|SGD)[ \t]").find_iter(body).count()!=holdings.len(){return Err("INCOMPLETE".into())}
    let stocks=amount(&text,"期末股票市值")?;let cash=amount(&text,"期末账户结余")?;
    let debt=amount(&text,"期末负债总额")?;let net=amount(&text,"期末净资产")?;
    let diff=&stocks-&total;
    if [&stocks,&cash,&debt,&net].iter().any(|v|**v<D::zero()) || diff.abs()>dec("0.01")? ||
        (&stocks-exact.round(2)).abs()>dec("0.02")? || (&stocks+&cash-&debt-net).abs()>dec("0.02")? {return Err("INCOMPLETE".into())}
    let mut warnings=vec!["结单收市估值，不是实时行情；未提供的持仓成本保持空缺。"];
    if diff!=D::zero() {
        holdings.push(json!({"symbol":"ROUNDING.USD","name":"结单舍入差额","currency":"USD","quantity":"1","value":diff.to_string(),
            "category":"other","note":"账户汇总与逐行四舍五入合计的差额"}));
        warnings.push("账户汇总与逐行市值的微小差额已单列为舍入差额。");
    }
    holdings.push(json!({"symbol":"CASH.USD","name":"美元现金","currency":"USD","quantity":cash.to_string(),"price":"1","value":cash.to_string(),
        "category":"cash","risk":"low","price_as_of":stamp}));
    if unsettled{warnings.push("存在未交收持仓，按持有数量计入；待交收款不重复扣减净资产。");}
    let mut activities=activity(&text,&day);
    for trade in activities["trades"].as_array_mut().ok_or("INCOMPLETE")? {
        trade["market"]=json!("us_stock");trade["currency"]=json!("USD");
    }
    Ok((account,json!({"scope":"holdings","kind":"quantity_value","as_of":stamp,"timestamp_kind":"source",
        "holdings":holdings,"totals":{"USD":(stocks+cash).to_string()},"liabilities":{"USD":debt.to_string()},
        "warnings":warnings,"cost_activity":activities,"evidence":[receipt]})))
}

fn checked_step(input:Value)->Result<Value,String> {
    let event=&input["event"];
    if event["kind"]=="start" {
        return Ok(if input["context"]["method"]=="mail" {
            request(json!({"phase":"mail"}),"mailbox",json!({}),"reading")
        } else {request(json!({"phase":"file"}),"statement",json!({}),"reading")});
    }
    if event["kind"]!="observation" || !event["receipt"].is_string(){return Err("INCOMPLETE".into())}
    let mut state=input["state"].clone();
    if state["phase"]=="mail" {
        let items=event["data"]["items"].as_array().ok_or("INCOMPLETE")?;
        if items.is_empty() || items.len()>50{return Err("INCOMPLETE".into())}
        let mut hashes=std::collections::BTreeSet::new();let mut pending=vec![];
        for item in items {
            let hash=item["source_hash"].as_str().ok_or("INCOMPLETE")?;
            if !item["handle"].is_string(){return Err("INCOMPLETE".into())}
            if hashes.insert(hash.to_string()){pending.push(item.clone());}
        }
        let arguments=json!({"handle":pending[0]["handle"]});
        return Ok(request(json!({"phase":"attachment","items":pending,"index":0,"batches":[],"account":null}),"attachment",arguments,"reading"));
    }
    let (account,batch)=parse(event["data"]["text"].as_str().ok_or("INCOMPLETE")?,&event["receipt"])?;
    if state["phase"]=="file" {
        return Ok(json!({"result":{"identity":{"kind":"stable","value":account,"evidence":[event["receipt"]]},"batches":[batch]}}));
    }
    if state["phase"]!="attachment"{return Err("INCOMPLETE".into())}
    let index=state["index"].as_u64().ok_or("INCOMPLETE")? as usize;
    if event["data"]["source_hash"]!=state["items"][index]["source_hash"]{return Err("INCOMPLETE".into())}
    if !state["account"].is_null() && state["account"]!=account{return Err("IDENTITY".into())}
    state["account"]=json!(account);
    let batches=state["batches"].as_array_mut().ok_or("INCOMPLETE")?;
    if batches.iter().any(|b| b["as_of"]==batch["as_of"]) {
        // Two different documents for the same source date need explicit user
        // selection; mailbox order must never choose an arbitrary revision.
        return Err("SOURCE_CHANGED".into());
    }
    batches.push(batch);
    let items=state["items"].as_array().ok_or("INCOMPLETE")?;
    if index+1<items.len() {
        let args=json!({"handle":items[index+1]["handle"]});state["index"]=json!(index+1);
        return Ok(request(state,"attachment",args,"reading"));
    }
    let mut history=state["batches"].as_array().ok_or("INCOMPLETE")?.clone();
    history.sort_by_key(|b|b["as_of"].as_str().unwrap_or("").to_string());
    let refs:Vec<Value>=history.iter().map(|b|b["evidence"][0].clone()).collect();
    let latest=history.pop().ok_or("INCOMPLETE")?;
    Ok(json!({"result":{"identity":{"kind":"stable","value":account,"evidence":refs},"batches":[latest],"history":history}}))
}

pub fn step(input:Value)->Result<Value,&'static str> {
    checked_step(input).map_err(|code|match code.as_str() {
        "IDENTITY"=>"IDENTITY","SOURCE_CHANGED"=>"SOURCE_CHANGED",_=>"INCOMPLETE"
    })
}

