//! Pure parsers: no WASI, networking, files, credentials or host imports.
use bigdecimal::{BigDecimal as D, Zero};
use regex::Regex;
use serde_json::{json, Value};
use std::{collections::{BTreeMap, BTreeSet}, str::FromStr};
use unicode_normalization::UnicodeNormalization;

fn rx(s: &str) -> Regex { Regex::new(s).unwrap() }
fn dec(s: &str) -> Result<D, String> { D::from_str(&s.replace(',', "")).map_err(|_| "数值格式异常".into()) }
fn amount(text: &str, label: &str) -> Result<D, String> {
    let re = rx(&format!(r"{}\s+(-?[\d,]+\.\d+)", regex::escape(label)));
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
    let n = r"(-?[\d,]+\.\d+)";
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

fn usmart(text:&str)->Result<Value,String>{
    let text=text.replace('戶',"户").replace('⻨',"麦").replace('⻜',"飞").replace('⻢',"马");
    let day=one(&text,r"结单日期\s+(\d{4}-\d{2}-\d{2})")?;
    let account=one(&text,r"账户号码\s+(\d+)")?;
    let markets:Vec<String>=rx(r"市场/币种[ \t]+[^\s/]+/([A-Z]{3})").captures_iter(&text).map(|m|m[1].to_string()).collect();
    if markets!=vec!["USD"] || !text.contains("碎股持仓明细"){return Err("不支持此市场或结单格式".into());}
    for title in ["期权做多持仓记录","期权做空持仓记录","沽空持仓明细","结构性产品持仓明细","基金持仓明细","其他金融资产持仓明细"]{
        if let Some((_,body))=text.split_once(title){ if !body.chars().take(240).collect::<String>().contains("暂无数据"){return Err("存在未支持资产".into());} }
    }
    let body=section(&text,"股票持仓明细","期权做多持仓记录")?;
    let n=r"(-?[\d,]+\.\d+)";
    let pattern=format!(r"(?m)^([A-Z][A-Z0-9.\-]*)[ \t]+(.+?)[ \t]+(?:美国股票|香港股票|新加坡股票)[ \t]+([A-Z]{{3}})[ \t]+{n}[ \t]+{n}[ \t]+{n}[ \t]+{n}[ \t]+{n}%[ \t]+{n}[ \t]*$");
    let mut holdings=vec![]; let mut total=D::zero(); let mut exact=D::zero();
    for row in rx(&pattern).captures_iter(body){
        if &row[3]!="USD" {return Err("币种不符".into());}
        let q=dec(&row[4])?;let p=dec(&row[6])?;let v=dec(&row[7])?;total+=&v;exact+=&q*&p;
        holdings.push(json!({"symbol":&row[1],"name":&row[2],"currency":"USD","quantity":q.to_string(),"settled":dec(&row[5])?.to_string(),"price":p.to_string(),"value":v.to_string(),"category":"stock","risk":"high","market":"us_stock","price_as_of":format!("{day}T00:00:00+08:00")}));
    }
    // Reject transaction-looking holding rows that did not match completely.
    if rx(r"(?m)^[A-Z][^\n]*[ \t](?:USD|HKD|SGD)[ \t]").find_iter(body).count()!=holdings.len(){return Err("存在未识别持仓行".into());}
    let stocks=amount(&text,"期末股票市值")?;let cash=amount(&text,"期末账户结余")?;let debt=amount(&text,"期末负债总额")?;let net=amount(&text,"期末净资产")?;
    let diff=&stocks-&total;
    if cash<D::zero() || debt<D::zero(){return Err("不支持负现金或负债格式".into());}
    if diff.abs()>dec("0.01")? || (&stocks-exact.round(2)).abs()>dec("0.02")? {return Err("股票明细与汇总不平".into());}
    if (&stocks+&cash-&debt-net).abs()>dec("0.02")? {return Err("净资产汇总不平".into());}
    if diff!=D::zero(){holdings.push(json!({"symbol":"ROUNDING.USD","name":"结单舍入差额","currency":"USD","quantity":"1","value":diff.to_string(),"category":"other","note":"结单汇总与逐行四舍五入合计的差额；保留原始持仓金额。"}));}
    holdings.push(json!({"symbol":"CASH.USD","name":"美元现金","currency":"USD","quantity":cash.to_string(),"price":"1","value":cash.to_string(),"category":"cash","risk":"low"}));
    let mut warnings=vec!["结单收市估值；未提供成本保持空缺。".to_string()];
    if diff!=D::zero(){warnings.push(format!("逐行市值与结单汇总相差 {diff} USD，已单列舍入差额；数量乘价格及净资产汇总已核对。"));}
    Ok(json!({"as_of":format!("{day}T00:00:00+08:00"),"account_key":account,"holdings":holdings,"totals":{"USD":(stocks+cash).to_string()},"liabilities":{"USD":debt.to_string()},"complete":true,"cost_activity":activity(&text,&day),"warnings":warnings}))
}

fn licaitong(pages:&[Value])->Result<Value,String>{
    let page_re=rx(r"(?m)^\s*(\d+)[ \t]*/\s*(\d+)[ \t]*$");
    let serial_re=rx(r"编号\s*\(NO\.\)\s*:\s*(\d+)");
    let mut serial=None; let mut clean=vec![];
    for (i,value) in pages.iter().enumerate(){
        let page:String=value.as_str().ok_or("页面格式异常")?.nfkc().collect::<String>().replace('\r',"");
        let nums:Vec<_>=page_re.captures_iter(&page).collect();
        if nums.len()!=1 || nums[0][1].parse::<usize>().ok()!=Some(i+1) || nums[0][2].parse::<usize>().ok()!=Some(pages.len()){return Err("证明页码缺失".into());}
        let serials:Vec<_>=serial_re.captures_iter(&page).collect();
        if serials.len()!=1 {return Err("证明编号异常".into());}
        let number=serials[0][1].to_string();
        if serial.as_ref().is_some_and(|s|s!=&number){return Err("证明编号不同".into());}serial=Some(number);
        clean.push(serial_re.replace_all(&page_re.replace_all(&page,""),"").to_string());
    }
    let text=clean.join("\n");
    for label in ["腾讯理财通","基金资产持有明细","腾安基金销售","查询份额","查询市值(元)"]{if !text.contains(label){return Err("不支持此证明格式".into());}}
    let date_re=rx(r"截止\s*(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日\s*(\d{1,2})时\s*(\d{1,2})分\s*(\d{1,2})秒");
    let dates:Vec<_>=date_re.captures_iter(&text).collect();if dates.len()!=1{return Err("截止日期异常".into());}
    let d=&dates[0];let mut parts=vec![];for n in 1..7{parts.push(d[n].parse::<u32>().map_err(|_|"日期异常")?);}
    let stamp=format!("{:04}-{:02}-{:02}T{:02}:{:02}:{:02}+08:00",parts[0],parts[1],parts[2],parts[3],parts[4],parts[5]);
    let account=one(&text,r"腾讯理财通账户\s*\(\s*账号\s*:\s*(\d+)\s*\)")?;
    let n=r"((?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2,8})";
    let total=dec(&one(&text,&format!(r"基金资产合计人民币\s*{n}\s*元"))?)?;
    let headers=["NO.","基金名称","Fund name","基金代码","Fund code","查询份额","Fund shares","查询市值(元)","Market value(CNY)"];
    let body=section(&text,"序号","注意事项")?.lines().map(str::trim).filter(|s|!s.is_empty()&&!headers.contains(s)).collect::<Vec<_>>().join("\n");
    let row_re=rx(&format!(r"(?s)^\s*(\d{{1,4}})\s+(.+?)\s+(\d{{6}})\s+{n}\s+{n}\s*$"));
    let starts:Vec<usize>=rx(r"(?m)^[ \t]*\d{1,4}[ \t]+\S").find_iter(&body).map(|m|m.start()).collect();
    if starts.is_empty()||starts[0]!=0{return Err("没有完整持仓行".into());}
    let mut holdings=vec![];let mut sum=D::zero();let mut seen=BTreeSet::new();
    for (i,start) in starts.iter().enumerate(){
        let end=starts.get(i+1).copied().unwrap_or(body.len());
        let row=row_re.captures(&body[*start..end]).ok_or("持仓行格式异常")?;
        if row[1].parse::<usize>().ok()!=Some(i+1)||!seen.insert(row[3].to_string()){return Err("持仓序号或代码重复".into());}
        let name=rx(r"\s+").replace_all(&row[2],"").to_string();
        if rx(r"\d{6}|\d+\.\d+|查询|Fund|Market").is_match(&name){return Err("基金名称异常".into());}
        let qty=dec(&row[4])?;let value=dec(&row[5])?;
        if row[5].split('.').nth(1).unwrap_or("").len()>2 || (qty==D::zero()&&value!=D::zero()){return Err("数量金额异常".into());}sum+=&value;
        holdings.push(json!({"symbol":&row[3],"name":name,"currency":"CNY","quantity":qty.to_string(),"value":value.to_string(),"category":if name.contains("货币"){"money_fund"}else{"other"},"market":"cn_fund","risk":"unclassified"}));
    }
    if sum!=total{return Err("基金合计不平".into());}
    Ok(json!({"as_of":stamp,"account_key":account,"holdings":holdings,"totals":{"CNY":total.to_string()},"complete":true,"warnings":["仅包含已确认基金份额；不包含全部微信资产，未提供成本。"]}))
}

fn binance(data:&Value)->Result<Value,String>{
    let service=data["service"].as_str().ok_or("缺少账户分区")?;
    let mut amounts:BTreeMap<String,D>=BTreeMap::new();
    let mut flexible:BTreeMap<String,D>=BTreeMap::new();
    let mut meters:BTreeMap<String,BTreeMap<String,String>>=BTreeMap::new();
    let groups:Vec<(&Value,Vec<&str>)>=match service{
        "spot"=>vec![(&data["account"]["balances"],vec!["free","locked"])],
        "funding"=>vec![(&data["funding"],vec!["free","locked","freeze","withdrawing"])],
        "earn"=>vec![(&data["flexible"],vec!["totalAmount"]),(&data["locked"],vec!["amount"])],
        _=>return Err("不支持此账户分区".into())
    };
    for (rows,fields) in groups{
        for row in rows.as_array().ok_or("资产列表缺失")?{
            let asset=row["asset"].as_str().ok_or("标的缺失")?;
            if !rx(r"^[A-Z0-9_]{1,30}$").is_match(asset){return Err("标的格式异常".into());}
            let mut quantity=D::zero();
            for field in &fields{let value=dec(row[*field].as_str().ok_or("缺失余额字段")?)?;if value<D::zero(){return Err("负余额不支持".into());}quantity+=value;}
            if quantity>D::zero(){*amounts.entry(asset.into()).or_default()+=&quantity;}
            if fields==vec!["totalAmount"]{
                if quantity>D::zero(){*flexible.entry(asset.into()).or_default()+=quantity;}
                if let (Some(product),Some(reward))=(row["productId"].as_str(),row["cumulativeTotalRewards"].as_str()){
                    let value=dec(reward)?;if value<D::zero(){return Err("收益计数异常".into());}
                    meters.entry(asset.into()).or_default().insert(product.into(),value.to_string());
                }
            }
        }
    }
    let holdings:Vec<Value>=amounts.into_iter().map(|(asset,quantity)|json!({"symbol":asset,"name":asset,"currency":"USD","quantity":quantity.to_string(),"category":"crypto","risk":"high"})).collect();
    let flex:BTreeMap<String,String>=flexible.into_iter().map(|(k,v)|(k,v.to_string())).collect();
    Ok(json!({"as_of":data["as_of"],"account_key":"binance","holdings":holdings,"totals":{},"complete":true,"empty_confirmed":true,"valuation":"host_quotes","flexible_amounts":flex,"flexible_reward_meters":meters}))
}

fn parse_input(input:Value)->Result<Value,String>{
    let adapter=input["adapter_id"].as_str().ok_or("缺少适配包身份")?;
    if adapter=="org.folio.binance" {return binance(input.get("responses").ok_or("缺少接口响应")?);}
    let text:String=input["text"].as_str().unwrap_or("").nfkc().collect();
    match adapter {
        "org.folio.licaitong"=>licaitong(input["pages"].as_array().ok_or("缺少页面")?),
        "org.folio.usmart"=>usmart(&text),
        _=>Err("此官方解析器不支持当前适配包身份".into())
    }
}

#[no_mangle]
pub extern "C" fn alloc(length:u32)->u32{
    let data=vec![0u8;length as usize].into_boxed_slice();Box::into_raw(data) as *mut u8 as u32
}
#[no_mangle]
pub unsafe extern "C" fn parse(pointer:u32,length:u32)->u64{
    let bytes=std::slice::from_raw_parts(pointer as *const u8,length as usize);
    let output=serde_json::from_slice(bytes).map_err(|_|"JSON 无效".to_string()).and_then(parse_input).unwrap_or_else(|e|json!({"error":e}));
    let data=serde_json::to_vec(&output).unwrap().into_boxed_slice();let size=data.len() as u64;
    let ptr=Box::into_raw(data) as *mut u8 as u64;(ptr<<32)|size
}
