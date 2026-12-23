//! Binance wallet orchestration. All I/O goes through signed host operations.
use folio_connector_sdk::{Value,json,request,fail};
use bigdecimal::{BigDecimal as D,Zero};
use std::{collections::{BTreeMap,BTreeSet},str::FromStr};
use std::hash::{Hash,Hasher};

type R<T> = Result<T,&'static str>;
fn text(v:&Value)->R<&str>{v.as_str().ok_or("INCOMPLETE")}
fn array(v:&Value)->R<&Vec<Value>>{v.as_array().ok_or("INCOMPLETE")}
fn number(v:&Value)->R<D>{
    let s=text(v)?;
    if s.len()>72 || s.is_empty() || !s.chars().all(|c|c.is_ascii_digit() || c=='.') || s.matches('.').count()>1{return Err("INCOMPLETE")}
    D::from_str(s).map_err(|_|"INCOMPLETE")
}
fn scalar(v:&Value)->R<String>{
    if let Some(s)=v.as_str(){if !s.is_empty(){return Ok(s.into())}}
    else if v.is_u64(){return Ok(v.to_string())}
    Err("IDENTITY")
}
fn counter(v:&Value)->R<u64>{
    let n=if let Some(n)=v.as_u64(){n}else{
        let s=text(v)?;
        if s.is_empty() || s.len()>5 || !s.chars().all(|c|c.is_ascii_digit()) || s.len()>1 && s.starts_with('0'){return Err("INCOMPLETE")}
        s.parse().map_err(|_|"INCOMPLETE")?
    };
    if n>10000{return Err("INCOMPLETE")}Ok(n)
}
fn checks(source:&Value,rules:&Value)->R<()>{
    for rule in array(rules)? {
        // This package uses same-operation shape conditions for explicitly
        // supported older permission responses; missing fields are not false.
        if rule["when_operation"]=="authorization" && !array(&rule["when_values"])?.contains(&source[text(&rule["when_field"])?]){continue}
        let value=&source[text(&rule["field"])?];
        if text(&rule["kind"])?!="one_of" || !array(&rule["values"])?.contains(value){return Err("INCOMPLETE")}
    }Ok(())
}
fn quantity_text(q:&D)->String{
    let s=q.to_plain_string();
    if s.contains('.') {s.trim_end_matches('0').trim_end_matches('.').to_string()}else{s}
}
fn fingerprint(row:&Value)->u64{
    // Only a guest memory optimization. The host retains and compares every
    // original row exactly; these fingerprints never serve as import evidence.
    let mut h=std::collections::hash_map::DefaultHasher::new();row.to_string().hash(&mut h);h.finish()
}
// Compact guest continuation state only. Full projected receipts stay in the
// host and are independently compared; no field or financial digit is dropped.
fn pack_rows(rule:&Value,data:&mut Value)->R<Value>{
    let Some(field)=rule["rows"].as_str() else{return Ok(Value::Null)};
    let rows=array(&data[field])?;let Some(first)=rows.first() else{return Ok(Value::Null)};
    let names=first.as_object().ok_or("INCOMPLETE")?.keys().cloned().collect::<Vec<_>>();
    if rows.iter().any(|r|r.as_object().map(|m|m.keys().ne(names.iter())).unwrap_or(true)){return Ok(Value::Null)}
    let packed=rows.iter().map(|r|json!(names.iter().map(|k|r[k].clone()).collect::<Vec<_>>())).collect::<Vec<_>>();
    data[field]=json!(packed);Ok(json!(names))
}
fn unpack_rows(item:&Value,field:&str)->R<Vec<Value>>{
    let rows=array(&item["data"][field])?;
    let Some(names)=item["row_fields"].as_array() else{return Ok(rows.clone())};
    let mut result=vec![];
    for packed in rows{
        let values=array(packed)?;if names.len()!=values.len(){return Err("INCOMPLETE")}
        let mut row=json!({});for (name,value) in names.iter().zip(values){row[text(name)?]=value.clone();}result.push(row);
    }Ok(result)
}
fn instrument(rule:&Value,source:&str)->R<Value>{
    let exact=&rule["instruments"][source];
    if exact.is_object(){return Ok(json!({"market":exact["market"],"symbol":exact["symbol"].as_str().unwrap_or(source),
        "name":exact["symbol"].as_str().unwrap_or(source),"category":exact["category"],"currency":exact["currency"]}))}
    let prefixes=array(&rule["instrument_prefixes"])?;
    let longest=prefixes.iter().filter_map(|p|p["prefix"].as_str().filter(|s|source.starts_with(s)).map(|s|s.len())).max();
    let mut matched=None;
    for p in prefixes {
        let prefix=text(&p["prefix"])?;
        if Some(prefix.len())!=longest || !source.starts_with(prefix){continue}
        let symbol=if p["strip_prefix"]==true{&source[prefix.len()..]}else{source};
        let first=text(&p["first_characters"])?;let alphabet=text(&p["characters"])?;
        if symbol.len()<counter(&p["min_length"])? as usize || symbol.len()>counter(&p["max_length"])? as usize ||
            !symbol.chars().next().map(|c|first.contains(c)).unwrap_or(false) || !symbol.chars().all(|c|alphabet.contains(c)){continue}
        if matched.is_some(){return Err("INCOMPLETE")}
        matched=Some(json!({"market":p["market"],"symbol":symbol,"name":symbol,"category":p["category"],"currency":p["currency"]}));
    }
    Ok(matched.unwrap_or_else(||json!({"market":rule["unknown_market"],"symbol":source,"name":source,"category":rule["category"],"currency":rule["unknown_currency"]})))
}
fn arguments(rule:&Value,page:u64,entry:&Value)->Value{
    let mut args=if let Some(name)=rule["numbered_pages"]["argument"].as_str(){json!({name:page})}else{json!({})};
    if let (Some(start),Some(end))=(rule["windows"]["start_argument"].as_str(),rule["windows"]["end_argument"].as_str()){
        args[start]=entry["start"].clone();args[end]=entry["end"].clone();
    }args
}
fn stamp(v:&Value)->R<u64>{
    let value=if let Some(n)=v.as_u64(){n}else{
        let s=text(v)?;if s.is_empty() || s.len()>16 || !s.bytes().all(|b|b.is_ascii_digit()) || s.len()>1&&s.starts_with('0'){return Err("INCOMPLETE")}
        s.parse().map_err(|_|"INCOMPLETE")?
    };
    if value>9007199254740991{return Err("INCOMPLETE")}Ok(value)
}
// Host dates are normalized UTC ISO strings. No timezone or locale is guessed.
fn millis(v:&Value)->R<u64>{
    let s=text(v)?;
    if s.len()<20 || !s.is_ascii(){return Err("BASELINE")}
    let part=|a,b|->R<i64>{s.get(a..b).ok_or("BASELINE")?.parse().map_err(|_|"BASELINE")};
    let mut y=part(0,4)?;let m=part(5,7)?;let d=part(8,10)?;
    if !(1..=12).contains(&m) || !(1..=31).contains(&d) || &s[10..11]!="T"{return Err("BASELINE")}
    y-=if m<=2{1}else{0};let era=y/400;let yoe=y-era*400;
    let doy=(153*(m+if m>2{-3}else{9})+2)/5+d-1;
    let days=era*146097+yoe*365+yoe/4-yoe/100+doy-719468;
    let tail=&s[19..];let digits=if tail.starts_with('.') {tail[1..].split(|c:char|!c.is_ascii_digit()).next().unwrap_or("")}else{""};
    let fraction=format!("{}000",digits);let sub:i64=fraction[..3].parse().map_err(|_|"BASELINE")?;
    if !s.ends_with('Z') && !s.ends_with("+00:00"){return Err("BASELINE")}
    let result=((days*86400+part(11,13)?*3600+part(14,16)?*60+part(17,19)?)*1000)+sub;
    if result<0{return Err("BASELINE")}Ok(result as u64)
}
fn queue(input:&Value,rules:&Value,state:&mut Value)->R<()>{
    let identity=text(&rules["identity_operation"])?;let mut required=BTreeSet::new();
    for scope in array(&input["context"]["scopes"])?{
        for op in array(&rules["scopes"][text(scope)?]["evidence"])?{required.insert(text(op)?.to_string());}
    }
    let mut entries=vec![json!({"operation":identity,"round":0})];
    for round in 0..2 {for name in &required {
        let window=&rules["operations"][name]["windows"];
        if window.is_object(){
            let mut start=millis(&state["baseline"]["as_of"])?;let end=millis(&input["context"]["acquired_at"])?;
            if start>end{return Err("BASELINE")}
            let size=stamp(&window["seconds"])?*1000;let mut index=0;
            loop {
                let stop=std::cmp::min(start+size,end);
                entries.push(json!({"operation":name,"round":round,"window":index.to_string(),"start":start,"end":stop}));
                index+=1;if index>54{return Err("INCOMPLETE")}if stop==end{break}start=stop;
            }
        }else{entries.push(json!({"operation":name,"round":round}));}
    }}
    entries.push(json!({"operation":identity,"round":1}));
    state["queue"]=json!(entries);state["index"]=json!(0);state["items"]=json!([]);
    state["page"]=json!(1);state["count"]=json!(0);state["total"]=Value::Null;state["opening"]=json!(false);Ok(())
}
fn positions(input:&Value,rule:&Value,state:&Value,run:&Value)->R<Vec<Value>>{
    let p=&rule["positions"];let mut latest:BTreeMap<String,Value>=BTreeMap::new();let mut versions=BTreeMap::new();
    let start=millis(&state["baseline"]["as_of"])?;let end=millis(&input["context"]["acquired_at"])?;
    for row in array(&run[text(&p["operation"])?]["rows"])? {
        let id=scalar(&row[text(&p["id"])?])?;let executed=stamp(&row[text(&p["executed_at"])?])?;
        let updated=stamp(&row[text(&p["updated_at"])?])?;let side=&row[text(&p["side"])?];
        if executed<start || executed>end || updated<executed || number(&row[text(&p["quantity"])?])?<=D::zero() ||
            (side!=&p["buy"] && side!=&p["sell"]){return Err("INCOMPLETE")}
        let version=(id.clone(),updated);
        if let Some(previous)=versions.insert(version,row.clone()){if previous!=*row{return Err("INCOMPLETE")}}
        let replace=if let Some(old)=latest.get(&id){updated>stamp(&old[text(&p["updated_at"])?])?}else{true};
        if replace{latest.insert(id,row.clone());}
    }
    let mut fills=latest.into_iter().collect::<Vec<_>>();
    fills.sort_by_key(|(id,r)|(stamp(&r[p["executed_at"].as_str().unwrap()]).unwrap(),id.clone()));
    let mut holdings:BTreeMap<String,Value>=BTreeMap::new();
    if state["baseline"]["complete"]!=true{return Err("BASELINE")}
    for h in array(&state["baseline"]["holdings"])? {
        if holdings.insert(text(&h["symbol"])?.into(),h.clone()).is_some(){return Err("BASELINE")}
    }
    for (_,row) in fills {
        if stamp(&row[text(&p["executed_at"])?])?<=start{continue}
        let symbol=text(&row[text(&p["symbol"])?])?;
        let h=holdings.entry(symbol.into()).or_insert_with(||json!({"market":rule["market"],"symbol":symbol,"name":symbol,
            "currency":p["currency"],"category":rule["category"],"quantity":"0","cost":null}));
        let q=number(&h["quantity"])?+number(&row[text(&p["quantity"])?])?*if row[text(&p["side"])?]==p["buy"]{D::from(1)}else{D::from(-1)};
        if q<D::zero(){return Err("BASELINE")}h["quantity"]=json!(quantity_text(&q));
    }
    let mut result=vec![];
    for (_,mut h) in holdings {if number(&h["quantity"])?!=D::zero(){h["cost"]=Value::Null;result.push(h)}}Ok(result)
}
fn row_index<'a>(rule:&Value,rows:&'a Value)->R<BTreeMap<Vec<u8>,&'a Value>>{
    let mut result=BTreeMap::new();
    for row in array(rows)? {
        let keys=array(&rule["unique"])?.iter().map(|k|Ok(&row[text(k)?])).collect::<R<Vec<_>>>()?;
        if result.insert(folio_connector_sdk::serde_to_vec(&keys).map_err(|_|"INCOMPLETE")?,row).is_some(){return Err("INCOMPLETE")}
    }Ok(result)
}
fn accruals(rule:&Value,first:&Value,second:&Value)->R<()>{
    let Some(pairs)=rule["accruals"].as_array() else{return Ok(())};
    let a=row_index(rule,first)?;let b=row_index(rule,second)?;
    if a.keys().ne(b.keys()){return Err("INCOMPLETE")}
    for (key,left) in a {
        let right=&b[&key];
        for pair in pairs {
            let quantity=text(&pair["quantity"])?;let counter=text(&pair["counter"])?;
            if left[quantity]==right[quantity] && left[counter]==right[counter]{number(&left[counter])?;continue}
            let q0=number(&left[quantity])?;let q1=number(&right[quantity])?;
            let c0=number(&left[counter])?;let c1=number(&right[counter])?;
            if q1<q0 || c1<c0 || q1-q0!=c1-c0{return Err("INCOMPLETE")}
        }
    }Ok(())
}
fn result(input:&Value,rules:&Value,state:&Value)->R<Value>{
    let items=array(&state["items"])?;
    let first=items.first().ok_or("IDENTITY")?;let last=items.last().ok_or("IDENTITY")?;
    let subject=scalar(&first["data"][text(&rules["identity_field"])?])?;
    if subject!=scalar(&last["data"][text(&rules["identity_field"])?])?{return Err("IDENTITY")}
    let mut runs=vec![json!({}),json!({})];
    for item in items.iter().skip(1).take(items.len()-2){
        let round=item["round"].as_u64().ok_or("INCOMPLETE")? as usize;if round>1{return Err("INCOMPLETE")}
        let name=text(&item["operation"])?;let rule=&rules["operations"][name];let data=&item["data"];
        if let Some(field)=rule["subject"].as_str(){if scalar(&data[field])?!=subject{return Err("IDENTITY")}}
        if !runs[round][name].is_object(){runs[round][name]=json!({"rows":[],"refs":[],"metadata":{},"windows":{},"row_hashes":[]})}
        let mut metadata=json!({});
        for (key,value) in data.as_object().ok_or("INCOMPLETE")?{if Some(key.as_str())!=rule["rows"].as_str(){metadata[key]=value.clone();}}
        if let Some(row)=rule["rows"].as_str(){
            runs[round][name]["rows"].as_array_mut().unwrap().extend(unpack_rows(item,row)?);
        }
        if let Some(page)=rule["numbered_pages"]["page_field"].as_str(){metadata.as_object_mut().ok_or("INCOMPLETE")?.remove(page);}
        let target=&mut runs[round][name];
        if let Some(hashes)=item["row_hashes"].as_array(){target["row_hashes"].as_array_mut().unwrap().extend(hashes.clone());}
        if rule["windows"].is_object(){
            let window=text(&item["window"])?;
            if !target["windows"][window].is_null() && target["windows"][window]!=metadata{return Err("INCOMPLETE")}
            target["windows"][window]=metadata;
        }else{
            if !array(&target["refs"])?.is_empty() && target["metadata"]!=metadata{return Err("INCOMPLETE")}
            target["metadata"]=metadata;
        }
        target["refs"].as_array_mut().unwrap().push(item["ref"].clone());
    }
    for (name,rule) in rules["operations"].as_object().ok_or("INCOMPLETE")? {
        if runs[0][name].is_null(){continue}
        if rule["windows"].is_object(){
            for run in &runs {for meta in run[name]["windows"].as_object().ok_or("INCOMPLETE")?.values(){checks(meta,&rule["checks"])?;}}
            let mut a=array(&runs[0][name]["row_hashes"])?.iter().map(|v|v.as_u64().ok_or("INCOMPLETE")).collect::<R<Vec<_>>>()?;
            let mut b=array(&runs[1][name]["rows"])?.iter().map(fingerprint).collect::<Vec<_>>();a.sort();b.sort();
            if a!=b || runs[0][name]["windows"]!=runs[1][name]["windows"]{return Err("INCOMPLETE")}
            continue;
        }
        accruals(rule,&runs[0][name]["rows"],&runs[1][name]["rows"])?;
        let mut excluded=BTreeSet::new();
        if let Some(pairs)=rule["accruals"].as_array(){for pair in pairs{for field in ["quantity","counter"]{excluded.insert(text(&pair[field])?);}}}
        let mut sorted=vec![];
        for run in &runs {
            if rule["windows"].is_object(){
                for meta in run[name]["windows"].as_object().ok_or("INCOMPLETE")?.values(){checks(meta,&rule["checks"])?;}
            }else{checks(&run[name]["metadata"],&rule["checks"])?;}
            let mut keys=BTreeSet::new();let mut rows=vec![];
            for row in array(&run[name]["rows"])? {
                let key=array(&rule["unique"])?.iter().map(|k|Ok(&row[text(k)?])).collect::<R<Vec<_>>>()?;
                if !keys.insert(folio_connector_sdk::serde_to_vec(&key).map_err(|_|"INCOMPLETE")?){return Err("INCOMPLETE")}
                let mut normalized=BTreeMap::new();
                for (field,value) in row.as_object().ok_or("INCOMPLETE")? {
                    if !excluded.contains(field.as_str()){normalized.insert(field,value);}
                }
                rows.push(folio_connector_sdk::serde_to_vec(&normalized).map_err(|_|"INCOMPLETE")?);
            }
            rows.sort();sorted.push(rows);
        }
        if runs[0][name]["metadata"]!=runs[1][name]["metadata"] || runs[0][name]["windows"]!=runs[1][name]["windows"] || sorted[0]!=sorted[1]{return Err("INCOMPLETE")}
    }
    let mut batches=vec![];
    for (scope,rule) in rules["scopes"].as_object().ok_or("INCOMPLETE")? {
        if !array(&input["context"]["scopes"])?.contains(&json!(scope)){continue}
        if rule["positions"].is_object(){
            let holdings=positions(input,rule,state,&runs[1])?;let mut refs=vec![state["baseline_ref"].clone()];
            for name in array(&rule["evidence"])?{refs.extend(array(&runs[1][text(name)?]["refs"])?.clone());}
            batches.push(json!({"scope":scope,"kind":"quantity","as_of":input["context"]["acquired_at"],"timestamp_kind":"retrieved",
                "holdings":holdings,"evidence":refs,"empty_evidence":if holdings.is_empty(){refs.last().cloned()}else{None},"warnings":rule["warnings"]}));
            continue;
        }
        let mut quantities:BTreeMap<String,D>=BTreeMap::new();
        for source in array(&rule["sources"])? {
            let name=text(&source["operation"])?;
            for row in array(&runs[1][name]["rows"])? {
                let symbol=text(&row[text(&source["symbol"])?])?;
                if symbol.is_empty() || symbol.len()>80{return Err("INCOMPLETE")}
                let mut q=D::zero();
                for field in array(&source["quantities"])?{q+=number(&row[text(field)?])?;}
                *quantities.entry(symbol.into()).or_insert_with(D::zero)+=q;
            }
        }
        let mut holdings=vec![];let mut normalized=BTreeSet::new();
        for (symbol,q) in quantities {
            if q.is_zero(){continue}
            let mut holding=instrument(rule,&symbol)?;
            if rule["include_markets"].as_array().map(|v|!v.contains(&holding["market"])).unwrap_or(false) ||
                rule["exclude_markets"].as_array().map(|v|v.contains(&holding["market"])).unwrap_or(false){continue}
            let key=json!([holding["market"],holding["symbol"]]).to_string();
            if !normalized.insert(key){return Err("INCOMPLETE")}
            holding["quantity"]=json!(quantity_text(&q));holdings.push(holding);
        }
        let mut refs=vec![];
        for name in array(&rule["evidence"])?{refs.extend(array(&runs[1][text(name)?]["refs"])?.clone());}
        batches.push(json!({"scope":scope,"kind":"quantity","as_of":input["context"]["acquired_at"],"timestamp_kind":"retrieved",
            "holdings":holdings,"evidence":refs,"empty_evidence":if holdings.is_empty(){refs.last().cloned()}else{None},"warnings":rule["warnings"]}));
    }
    Ok(json!({"result":{"identity":{"kind":"stable","value":subject,"evidence":[first["ref"],last["ref"]]},"batches":batches}}))
}
fn workflow(mut input:Value)->R<Value>{
    let bytes: &[u8]=match input["context"]["method"].as_str(){
        Some("stock_history")=>include_bytes!("stock-history-proof.json"),
        Some("api") if array(&input["context"]["scopes"])?.contains(&json!("stocks"))=>include_bytes!("proof.json"),
        Some("api")=>include_bytes!("wallet-proof.json"),
        _=>return Err("INPUT"),
    };
    let rules:Value=folio_connector_sdk::serde_from_slice(bytes).map_err(|_|"INCOMPLETE")?;
    let identity=text(&rules["identity_operation"])?;let mut state=input["state"].take();
    if input["event"]["kind"]=="start" {
        state=json!({});
        if input["context"]["method"]=="stock_history" && array(&input["context"]["scopes"])?.contains(&json!("stocks")){
            state["opening"]=json!(true);return Ok(request(state,"opening",json!({}),"reading"));
        }
        queue(&input,&rules,&mut state)?;
    }else if state["opening"]==true{
        state["baseline"]=input["event"]["data"]["baseline"].clone();state["baseline_ref"]=input["event"]["receipt"].clone();
        queue(&input,&rules,&mut state)?;
    }else{
        let index=state["index"].as_u64().ok_or("INCOMPLETE")? as usize;
        let entry=state["queue"][index].clone();let name=text(&entry["operation"])?;let rule=&rules["operations"][name];
        let data=&input["event"]["data"]["response"];
        if name==identity{checks(&data,&rules["identity_checks"])?;}else{checks(&data,&rule["checks"])?;}
        let mut saved=(*data).clone();let mut hashes=Value::Null;
        if rule["windows"].is_object() && entry["round"]==0 {
            let field=text(&rule["rows"])?;
            hashes=json!(array(&data[field])?.iter().map(fingerprint).collect::<Vec<_>>());saved[field]=json!([]);
        }
        let fields=pack_rows(rule,&mut saved)?;
        let mut item=json!({"operation":name,"round":entry["round"],"window":entry["window"],"row_hashes":hashes,"row_fields":fields,"ref":input["event"]["receipt"]});
        item["data"]=saved;state["items"].as_array_mut().ok_or("INCOMPLETE")?.push(item);
        if rule["numbered_pages"].is_object(){
            let total=counter(&data[text(&rule["numbered_pages"]["total_field"])?])?;
            let page=counter(&state["page"])?;let count=counter(&state["count"])?;
            let size=100; // fixed in this package's signed HTTP declarations
            if let Some(field)=rule["numbered_pages"]["page_field"].as_str(){if counter(&data[field])?!=page{return Err("INCOMPLETE")}}
            if (!state["total"].is_null() && counter(&state["total"])?!=total) || count>total ||
                array(&data[text(&rule["rows"])?])?.len() as u64!=std::cmp::min(size,total-count){return Err("INCOMPLETE")}
            let count=count+array(&data[text(&rule["rows"])?])?.len() as u64;
            if count<total {
                if page>=counter(&rule["max_pages"])?{return Err("INCOMPLETE")}
                state["page"]=json!(page+1);state["count"]=json!(count);state["total"]=json!(total);
                return Ok(request(state,name,arguments(rule,page+1,&entry),"reading"));
            }
        }
        state["index"]=json!(index+1);state["page"]=json!(1);state["count"]=json!(0);state["total"]=Value::Null;
    }
    let index=state["index"].as_u64().ok_or("INCOMPLETE")? as usize;
    if index==array(&state["queue"])?.len(){return result(&input,&rules,&state)}
    let name=text(&state["queue"][index]["operation"])?.to_string();
    let args=arguments(&rules["operations"][&name],1,&state["queue"][index]);
    Ok(request(state,&name,args,if name==identity{"identity"}else{"reading"}))
}
fn connector(input:Value)->Value{match workflow(input){Ok(v)=>v,Err(code)=>fail(code)}}
folio_connector_sdk::export_connector!(connector);
