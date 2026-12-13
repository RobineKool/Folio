//! Read-only UIA contract for a synthetic app, stable identity and cash proof.
use folio_connector_sdk::{fail, json, request, Value};

fn cents(text: &str) -> Option<i128> {
    if text.len() > 32 { return None }
    let (whole, fraction) = text.split_once('.')?;
    if whole.is_empty() || fraction.len() != 2 || !whole.bytes().chain(fraction.bytes()).all(|c| c.is_ascii_digit()) { return None }
    whole.parse::<i128>().ok()?.checked_mul(100)?.checked_add(fraction.parse::<i128>().ok()?)
}
fn amount(value: i128) -> String { format!("{}.{:02}", value / 100, value % 100) }
fn visible(node: &Value) -> bool { node["kind"] == "TextControl" && node["enabled"] == true && node["offscreen"] == false }
fn account(nodes: &[Value]) -> Option<String> {
    let ids: Vec<_> = nodes.iter().filter(|n| visible(n)).filter_map(|n| n["name"].as_str()?.strip_prefix("Account: "))
        .filter(|id| id.len() == 8 && id.bytes().all(|c| c.is_ascii_digit())).collect();
    if ids.len() == 1 { Some(ids[0].into()) } else { None }
}
fn balances(nodes: &[Value]) -> Option<(Vec<i128>, i128)> {
    let names: Vec<_> = nodes.iter().filter(|n| n["kind"] == "TextControl").collect();
    let starts: Vec<_> = names.iter().enumerate().filter(|(_, n)| n["name"] == "Assets").map(|(i, _)| i).collect();
    let ends: Vec<_> = names.iter().enumerate().filter(|(_, n)| n["name"] == "Orders").map(|(i, _)| i).collect();
    if starts.len() != 1 || ends.len() != 1 || starts[0] >= ends[0] { return None }
    let panel = &names[starts[0]..ends[0]];
    if panel.len() < 2 || panel[1]["name"] != "(USD)" || panel.iter().any(|n| !visible(n)) { return None }
    let mut values = Vec::new();
    for label in ["Available", "Frozen", "Net assets", "Positions"] {
        let matches: Vec<_> = panel.iter().enumerate().filter(|(_, n)| n["name"] == label).map(|(i, _)| i).collect();
        if matches.len() != 1 { return None }
        values.push(cents(panel.get(matches[0] + 1)?["name"].as_str()?)?);
    }
    let total = values[0].checked_add(values[1])?;
    if values[2].checked_sub(values[3])? != total { return None }
    Some((values, total))
}

fn workflow(input: Value) -> Value {
    if input["event"]["kind"] == "start" {
        return request(json!({"phase":0,"refs":[]}), "identity", json!({}), "reading");
    }
    let event = &input["event"];
    if event["kind"] != "observation" || !event["receipt"].is_string() { return fail("INCOMPLETE") }
    let Some(nodes) = event["data"]["nodes"].as_array() else { return fail("INCOMPLETE") };
    let mut state = input["state"].clone();
    state["refs"].as_array_mut().unwrap().push(event["receipt"].clone());
    match state["phase"].as_u64().unwrap_or(4) {
        0 => {
            let Some(id) = account(nodes) else { return fail("IDENTITY") };
            state["subject"] = json!(id); state["phase"] = json!(1);
            request(state, "balances", json!({}), "reading")
        },
        1 => {
            let Some((values, total)) = balances(nodes) else { return fail("INCOMPLETE") };
            state["values"] = json!(values.iter().map(|v| amount(*v)).collect::<Vec<_>>());
            state["total"] = json!(amount(total)); state["phase"] = json!(2);
            request(state, "balances", json!({}), "checking")
        },
        2 => {
            let Some((values, _)) = balances(nodes) else { return fail("INCOMPLETE") };
            if state["values"] != json!(values.iter().map(|v| amount(*v)).collect::<Vec<_>>()) { return fail("INCOMPLETE") }
            state["phase"] = json!(3);
            request(state, "identity", json!({}), "checking")
        },
        3 => {
            let Some(id) = account(nodes) else { return fail("IDENTITY") };
            if state["subject"] != id { return fail("IDENTITY") }
            json!({"result":{"identity":{"kind":"stable","value":id,"evidence":state["refs"]},
                "batches":[{"scope":"holdings","kind":"quantity_value","as_of":input["context"]["acquired_at"],
                    "timestamp_kind":"retrieved","valuation":"source","evidence":state["refs"],"totals":{"USD":state["total"]},
                    "warnings":["仅合成桌面源；未推算其他持仓或成本。"],
                    "holdings":[{"symbol":"CASH.USD","name":"合成美元现金","category":"cash","currency":"USD",
                        "quantity":state["total"],"price":"1","value":state["total"],
                        "note":"合成桌面来源；可用现金与冻结现金之和，经净资产减证券市值交叉核对。"}]}]}})
        },
        _ => fail("INCOMPLETE"),
    }
}

folio_connector_sdk::export_connector!(workflow);
