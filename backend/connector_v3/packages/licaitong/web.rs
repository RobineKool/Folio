//! Provider-owned web workflow and seven-line fund parsing. No browser imports.
use bigdecimal::{BigDecimal as D, Zero};
use folio_connector_sdk::{json, Value, request};
use regex::Regex;
use std::{collections::BTreeSet,str::FromStr};
use unicode_normalization::UnicodeNormalization;

const ORDER:[&str;8]=["identity","summary","inventory","identity","identity","summary","inventory","identity"];
fn money(value:&D)->String{format!("{value:.2}")}

fn text(value:&Value)->Result<String,&'static str> {
    Ok(value.as_str().ok_or("INCOMPLETE")?.nfkc().collect::<String>().trim().to_string())
}

fn amount(value:Option<&str>,optional:bool,number:&Regex)->Result<Option<D>,&'static str> {
    let Some(value)=value else{return if optional{Ok(None)}else{Err("INCOMPLETE")}};
    if optional && matches!(value,""|"计算中"|"--"|"—"){return Ok(None)}
    if value.len()>72 || !number.is_match(value){return Err("INCOMPLETE")}
    Ok(Some(D::from_str(&value.replace(',',"")).map_err(|_|"INCOMPLETE")?))
}

fn optional_text(value:&Value)->Result<Option<String>,&'static str> {
    if value.is_null(){Ok(None)}else{text(value).map(Some)}
}

fn parse(state:&Value,context:&Value)->Result<Value,&'static str> {
    let reads=state["reads"].as_array().ok_or("INCOMPLETE")?;
    let settings:Value=folio_connector_sdk::serde_from_slice(include_str!("web-proof.json").as_bytes()).unwrap();
    let number=Regex::new(r"^[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)\.[0-9]{2}$").unwrap();
    let subject=text(&reads[0]["items"][0]["subject"])?;
    if subject.is_empty() || subject.chars().count()>100{return Err("IDENTITY")}
    let summary=&reads[1]["items"][0];
    let total=amount(Some(&text(&summary["total"])?),false,&number)?.ok_or("INCOMPLETE")?;
    if total<D::zero(){return Err("INCOMPLETE")}
    let daily=optional_text(&summary["yesterday"])?;let cumulative=optional_text(&summary["cumulative"])?;
    let daily=amount(daily.as_deref(),true,&number)?.map(|v|money(&v));
    let cumulative=amount(cumulative.as_deref(),true,&number)?.map(|v|money(&v));
    let rows=reads[2]["items"].as_array().ok_or("INCOMPLETE")?;
    if rows.is_empty() || rows.len()>1000{return Err("INCOMPLETE")}
    let groups=settings["groups"].as_array().unwrap();
    let patterns:Vec<Regex>=groups.iter().map(|g|Regex::new(g["name"]["capture"]["pattern"].as_str().unwrap()).unwrap()).collect();
    let mut holdings=vec![];let mut codes=BTreeSet::new();let mut sum=D::zero();
    for row in rows {
        let section=text(&row["section"])?;
        let index=groups.iter().position(|g|g["when"]["values"][0]==section).ok_or("INCOMPLETE")?;
        let group=&groups[index];let lines=text(&row["lines"])?;
        let captured=patterns[index].captures(&lines).ok_or("INCOMPLETE")?;
        let whole=captured.get(0).ok_or("INCOMPLETE")?;
        if whole.start()!=0 || whole.end()!=lines.len(){return Err("INCOMPLETE")}
        let name=captured.name("name").ok_or("INCOMPLETE")?.as_str().trim();
        let symbol=captured.name("symbol").ok_or("INCOMPLETE")?.as_str().trim();
        if name.is_empty() || !codes.insert(symbol.to_string()){return Err("INCOMPLETE")}
        let value=amount(captured.name("value").map(|v|v.as_str().trim()),false,&number)?.ok_or("INCOMPLETE")?;
        if value<D::zero(){return Err("INCOMPLETE")};sum+=&value;
        let day=amount(captured.name("daily").map(|v|v.as_str().trim()),true,&number)?.map(|v|money(&v));
        let accumulated=amount(captured.name("cumulative").map(|v|v.as_str().trim()),true,&number)?.map(|v|money(&v));
        let mut reported=json!({"daily_label":group["returns"]["daily_label"],"cumulative_label":group["returns"]["cumulative_label"],
            "daily":day,"cumulative":accumulated});
        if reported["daily"].is_null() && reported["cumulative"].is_null(){reported["unavailable"]=json!(true)}
        holdings.push(json!({"symbol":symbol,"name":name,"market":"cn_fund","currency":"CNY",
            "category":group["category"],"risk":"unclassified","value":money(&value),"note":group["note"],"reported_returns":reported}));
    }
    if sum!=total{return Err("INCOMPLETE")}
    let refs=&state["refs"];
    Ok(json!({"result":{"identity":{"kind":"weak","value":subject,"evidence":refs},"batches":[{
        "scope":"web_holdings","kind":"value","as_of":context["acquired_at"],"timestamp_kind":"retrieved","valuation":"source",
        "holdings":holdings,"totals":{"CNY":money(&total)},"warnings":settings["warnings"],"evidence":refs,
        "reported_totals":{"currency":"CNY","daily_label":settings["reported_totals"]["daily_label"],
            "cumulative_label":settings["reported_totals"]["cumulative_label"],"daily":daily,"cumulative":cumulative}}]}}))
}

pub fn workflow(mut input:Value)->Result<Value,&'static str> {
    let mut event=input["event"].take();
    if event["kind"]=="start"{
        return Ok(request(json!({"phase":"navigate"}),"web_navigate",json!({}),"opening"))
    }
    if event["kind"]!="observation" || !event["receipt"].is_string(){return Err("INCOMPLETE")}
    let mut state=input["state"].take();
    if state["phase"]=="navigate" {
        if event["data"]["navigated"]!=true{return Err("INCOMPLETE")}
        return Ok(request(json!({"phase":"waiting","attempts":0}),"web_ready",json!({}),"waiting"))
    }
    if state["phase"]=="waiting" {
        let attempts=state["attempts"].as_u64().ok_or("INCOMPLETE")?;
        if event["data"]["ready"]!=true {
            if attempts>=89{return Err("TIMEOUT")}
            state["attempts"]=json!(attempts+1);
            return Ok(request(state,"web_ready",json!({}),"waiting"))
        }
        let document=event["data"]["document"].as_str().ok_or("INCOMPLETE")?;
        if document.len()!=32 || !document.bytes().all(|b|b.is_ascii_hexdigit()){return Err("INCOMPLETE")}
        return Ok(request(json!({"phase":"reading","index":0,"document":document,"reads":[],"refs":[]}),
            "web_identity",json!({}),"reading"))
    }
    if state["phase"]=="settling" {
        if event["data"]["ready"]!=true || event["data"]["document"]!=state["document"]{return Err("INCOMPLETE")}
        state["phase"]=json!("reading");
        return Ok(request(state,"web_identity",json!({}),"reading"))
    }
    if state["phase"]!="reading"{return Err("INCOMPLETE")}
    let index=state["index"].as_u64().ok_or("INCOMPLETE")? as usize;
    let mut data=event["data"].take();
    if index>=8 || data["page"]!="account" || data["view"]!=ORDER[index] || data["document"]!=state["document"]{return Err("IDENTITY")}
    if index==3 && data!=state["reads"][0]{return Err("IDENTITY")}
    if ORDER[index]!="inventory" && data["items"].as_array().map(Vec::len)!=Some(1){return Err("INCOMPLETE")}
    if index>=4 && data!=state["reads"][index-4]{return Err("INCOMPLETE")}
    if index<4{state["reads"].as_array_mut().ok_or("INCOMPLETE")?.push(data.take())}
    state["refs"].as_array_mut().ok_or("INCOMPLETE")?.push(event["receipt"].clone());
    if index==7{return parse(&state,&input["context"])}
    state["index"]=json!(index+1);
    if index==3 {
        state["phase"]=json!("settling");return Ok(request(state,"web_settle",json!({}),"reading"))
    }
    Ok(request(state,&format!("web_{}",ORDER[index+1]),json!({}),"reading"))
}
