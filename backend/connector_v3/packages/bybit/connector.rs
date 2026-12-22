//! Platform declarations are compiled into the package; the host has no Bybit dispatch.
use folio_connector_sdk::{Value,json,request,fail};
use bigdecimal::{BigDecimal as D,Zero};
use std::{collections::{BTreeMap,BTreeSet},str::FromStr};

type R<T> = Result<T,&'static str>;
fn text(v:&Value)->R<&str>{v.as_str().ok_or("INCOMPLETE")}
fn array(v:&Value)->R<&Vec<Value>>{v.as_array().ok_or("INCOMPLETE")}
fn number(v:&Value)->R<D>{
    let s=text(v)?;
    if s.len()>72 || s.is_empty() || !s.chars().all(|c|c.is_ascii_digit() || c=='.') || s.matches('.').count()>1 {
        return Err("INCOMPLETE")
    }
    D::from_str(s).map_err(|_|"INCOMPLETE")
}
fn scalar(v:&Value)->R<String>{
    if let Some(s)=v.as_str(){Ok(s.into())}else if v.is_u64(){Ok(v.to_string())}else{Err("IDENTITY")}
}
fn check(source:&Value,conditions:&Value,observed:&Value)->R<()>{
    for c in array(conditions)? {
        if let Some(op)=c["when_operation"].as_str(){
            let actual=&observed[op]["metadata"][text(&c["when_field"])?];
            if !array(&c["when_values"])?.contains(actual){continue}
        }
        let a=&source[text(&c["field"])?];
        let valid=match text(&c["kind"])? {
            "one_of"=>array(&c["values"])?.contains(a),
            "zero"=>number(a)?.is_zero(),
            "zero_or_empty"=>a.as_str()==Some("") || number(a)?.is_zero(),
            "equal_decimal"=>number(a)?==number(&source[text(&c["other"])?])?,
            _=>false,
        };
        if !valid {return Err("INCOMPLETE")}
    }
    Ok(())
}
fn arguments(rule:&Value,cursor:Value)->Value{
    if let Some(name)=rule["cursor_argument"].as_str(){json!({name:cursor})}else{json!({})}
}
fn result(input:&Value,rules:&Value,state:&Value)->R<Value>{
    let items=array(&state["items"])?;
    let first=items.first().ok_or("IDENTITY")?;
    let last=items.last().ok_or("IDENTITY")?;
    let field=text(&rules["identity_field"])?;
    let subject=scalar(&first["data"][field])?;
    if subject.is_empty() || subject!=scalar(&last["data"][field])? {return Err("IDENTITY")}
    let mut runs=vec![json!({}),json!({})];
    for item in items.iter().skip(1).take(items.len()-2){
        let round=item["round"].as_u64().ok_or("INCOMPLETE")? as usize;
        if round>1{return Err("INCOMPLETE")}
        let name=text(&item["operation"])?;
        let rule=&rules["operations"][name];
        if !runs[round][name].is_object(){runs[round][name]=json!({"rows":[],"refs":[],"metadata":{}})}
        let data=&item["data"];
        if let Some(subject_field)=rule["subject"].as_str(){
            if scalar(&data[subject_field])?!=subject{return Err("IDENTITY")}
        }
        let mut meta=data.clone();
        let map=meta.as_object_mut().ok_or("INCOMPLETE")?;
        if let Some(rows)=rule["rows"].as_str(){
            runs[round][name]["rows"].as_array_mut().unwrap().extend(array(&data[rows])?.clone());
            map.remove(rows);
        }
        if let Some(cursor)=rule["cursor_field"].as_str(){map.remove(cursor);}
        let target=&mut runs[round][name];
        if !array(&target["refs"])?.is_empty() && target["metadata"]!=meta {return Err("INCOMPLETE")}
        target["metadata"]=meta;
        target["refs"].as_array_mut().unwrap().push(item["ref"].clone());
    }
    for (name,rule) in rules["operations"].as_object().ok_or("INCOMPLETE")? {
        if runs[0][name].is_null(){continue}
        for run in &runs {
            check(&run[name]["metadata"],&rule["checks"],run)?;
            for row in array(&run[name]["rows"])? {check(row,&rule["row_checks"],run)?;}
        }
        let sorted=|run:&Value|->R<Vec<String>> {
            let mut rows=array(&run[name]["rows"])?.iter().map(|r|r.to_string()).collect::<Vec<_>>();
            rows.sort();Ok(rows)
        };
        let mut metadata=vec![runs[0][name]["metadata"].clone(),runs[1][name]["metadata"].clone()];
        for field in array(&rule["variable_fields"])? {
            for meta in &mut metadata {meta.as_object_mut().ok_or("INCOMPLETE")?.remove(text(field)?);}
        }
        if metadata[0]!=metadata[1] || sorted(&runs[0])?!=sorted(&runs[1])? {return Err("INCOMPLETE")}
    }
    let mut batches=vec![];
    for (scope,rule) in rules["scopes"].as_object().ok_or("INCOMPLETE")? {
        if !array(&input["context"]["scopes"])?.contains(&json!(scope)){continue}
        let mut seen=BTreeSet::new();let mut quantities:BTreeMap<String,D>=BTreeMap::new();
        let definition=&rule["sources"][0];
        let operation=text(&definition["operation"])?;
        let source=&runs[1][operation];
        for row in array(&source["rows"])? {
            let key=array(&rules["operations"][operation]["unique"])?.iter().map(|k|Ok(row[text(k)?].clone())).collect::<R<Vec<_>>>()?;
            if !seen.insert(json!(key).to_string()){return Err("INCOMPLETE")}
            let symbol=text(&row[text(&definition["symbol"])?])?.to_string();
            let quantity=number(&row[text(&definition["quantities"][0])?])?;
            if quantities.contains_key(&symbol) && rule["aggregate"]!=true {return Err("INCOMPLETE")}
            *quantities.entry(symbol).or_insert_with(D::zero)+=quantity;
        }
        let mut holdings=vec![];
        for (symbol,quantity) in quantities {
            if quantity.is_zero(){continue}
            let mapped=&rule["instruments"][&symbol];
            let known=mapped.is_object();
            let code=mapped["symbol"].as_str().unwrap_or(&symbol);
            holdings.push(json!({"market":if known{&mapped["market"]}else{&rule["unknown_market"]},
                "symbol":code,"name":code,"category":if known{&mapped["category"]}else{&rule["category"]},
                "currency":if known{&mapped["currency"]}else{&rule["unknown_currency"]},
                "quantity":quantity.normalized().to_plain_string()}));
        }
        let mut refs=vec![];
        for name in array(&rule["evidence"])?{refs.extend(array(&runs[1][text(name)?]["refs"])?.clone());}
        batches.push(json!({"scope":scope,"kind":"quantity","as_of":input["context"]["acquired_at"],
            "timestamp_kind":"retrieved","empty_evidence":if holdings.is_empty(){refs.last().cloned()}else{None},
            "holdings":holdings,"evidence":refs,"warnings":rule["warnings"]}));
    }
    Ok(json!({"result":{"identity":{"kind":"stable","value":subject,"evidence":[first["ref"],last["ref"]]},"batches":batches}}))
}
fn workflow(mut input:Value)->R<Value>{
    let rules:Value=folio_connector_sdk::serde_from_slice(include_bytes!("proof.json")).map_err(|_|"INCOMPLETE")?;
    let identity=text(&rules["identity_operation"])?;
    let mut state=input["state"].take();
    if input["event"]["kind"]=="start" {
        let mut required=BTreeSet::new();
        for scope in array(&input["context"]["scopes"])? {
            for name in array(&rules["scopes"][text(scope)?]["evidence"])?{required.insert(text(name)?.to_string());}
        }
        let mut queue=vec![json!({"operation":identity,"round":0})];
        for round in 0..2{for name in &required {queue.push(json!({"operation":name,"round":round}));}}
        queue.push(json!({"operation":identity,"round":1}));
        state=json!({"queue":queue,"index":0,"items":[],"cursor":"","pages":0,"cursors":[]});
    }else{
        let index=state["index"].as_u64().ok_or("INCOMPLETE")? as usize;
        let entry=state["queue"][index].clone();let name=text(&entry["operation"])?;
        let data=input["event"]["data"]["response"].clone();
        let rule=&rules["operations"][name];
        if name==identity{check(&data,&rules["identity_checks"],&json!({}))?;}
        state["items"].as_array_mut().ok_or("INCOMPLETE")?.push(json!({"operation":name,"round":entry["round"],"data":data,"ref":input["event"]["receipt"]}));
        let pages=state["pages"].as_u64().ok_or("INCOMPLETE")?+1;
        if let Some(field)=rule["cursor_field"].as_str(){
            let cursor=&data[field];
            if !cursor.is_null() && cursor!="" {
                if pages>=rule["max_pages"].as_u64().ok_or("INCOMPLETE")? || text(cursor)?.len()>500 || array(&state["cursors"])?.contains(cursor) {return Err("INCOMPLETE")}
                state["pages"]=json!(pages);state["cursor"]=cursor.clone();state["cursors"].as_array_mut().unwrap().push(cursor.clone());
                let args=arguments(rule,cursor.clone());
                return Ok(request(state,name,args,"reading"));
            }
        }
        state["index"]=json!(index+1);state["cursor"]=json!("");state["pages"]=json!(0);state["cursors"]=json!([]);
    }
    let index=state["index"].as_u64().ok_or("INCOMPLETE")? as usize;
    if index==array(&state["queue"])?.len(){return result(&input,&rules,&state)}
    let name=text(&state["queue"][index]["operation"])?.to_string();
    let args=arguments(&rules["operations"][&name],state["cursor"].clone());
    Ok(request(state,&name,args,if name==identity{"identity"}else{"reading"}))
}
fn connector(input:Value)->Value {match workflow(input){Ok(value)=>value,Err(code)=>fail(code)}}
folio_connector_sdk::export_connector!(connector);
