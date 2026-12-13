//! Synthetic header-auth API with bounded pages and two independent reads.
//! Credentials stay in the host; these response fields are declared in manifest.
use folio_connector_sdk::{fail, json, request, Value};

// Exact nonnegative decimal strings. Never convert money through a float.
fn quantity(value: &Value) -> Option<String> {
    let text = value.as_str()?;
    if text.is_empty() || text.len() > 72 { return None }
    let mut parts = text.split('.');
    let whole = parts.next()?;
    let fraction = parts.next();
    if parts.next().is_some() || whole.is_empty() || !whole.bytes().all(|c| c.is_ascii_digit())
        || whole.len() > 1 && whole.starts_with('0') { return None }
    if let Some(f) = fraction {
        if f.is_empty() || !f.bytes().all(|c| c.is_ascii_digit()) { return None }
        let f = f.trim_end_matches('0');
        return Some(if f.is_empty() { whole.into() } else { format!("{whole}.{f}") });
    }
    Some(whole.into())
}

fn workflow(input: Value) -> Value {
    if input["event"]["kind"] == "start" {
        return request(json!({"phase":"first"}), "identity", json!({}), "reading");
    }
    let event = &input["event"];
    if event["kind"] != "observation" || !event["receipt"].is_string() { return fail("INCOMPLETE") }
    let data = &event["data"]["response"];
    if data["success"] != true { return fail("INCOMPLETE") }
    let mut state = input["state"].clone();
    match state["phase"].as_str().unwrap_or("") {
        "first" => {
            let Some(subject) = data["subject"].as_str().filter(|s| !s.is_empty()) else { return fail("IDENTITY") };
            if data["read_only"] != true { return fail("INCOMPLETE") }
            state = json!({"phase":"inventory","subject":subject,"identity_refs":[event["receipt"]],
                "round":0,"page":1,"rows":{},"refs":[]});
            request(state, "inventory", json!({"page":1}), "reading")
        },
        "inventory" => {
            if data["subject"] != state["subject"] { return fail("IDENTITY") }
            let Some(total) = data["total"].as_u64().filter(|n| *n <= 8) else { return fail("INCOMPLETE") };
            let page = state["page"].as_u64().unwrap_or(0);
            let pages = ((total + 1) / 2).max(1);
            if page == 0 || page > pages || data["page"].as_u64() != Some(page) { return fail("INCOMPLETE") }
            if page == 1 && state["round"] == 0 { state["total"] = json!(total) }
            if state["total"] != total { return fail("SOURCE_CHANGED") }
            let Some(rows) = data["items"].as_array() else { return fail("INCOMPLETE") };
            if rows.len() as u64 != total.saturating_sub((page - 1) * 2).min(2) { return fail("INCOMPLETE") }
            for row in rows {
                let Some(symbol) = row["symbol"].as_str().filter(|s| !s.is_empty() && s.len() <= 80) else { return fail("INCOMPLETE") };
                let Some(amount) = quantity(&row["quantity"]) else { return fail("INCOMPLETE") };
                if state["rows"].get(symbol).is_some() { return fail("INCOMPLETE") }
                state["rows"][symbol] = json!(amount);
            }
            state["refs"].as_array_mut().unwrap().push(event["receipt"].clone());
            if page < pages {
                state["page"] = json!(page + 1);
                return request(state, "inventory", json!({"page":page+1}), "reading");
            }
            if state["round"] == 0 {
                state["first_rows"] = state["rows"].take();
                state["rows"] = json!({}); state["refs"] = json!([]);
                state["round"] = json!(1); state["page"] = json!(1);
                return request(state, "inventory", json!({"page":1}), "checking");
            }
            if state["first_rows"] != state["rows"] { return fail("SOURCE_CHANGED") }
            state["phase"] = json!("final");
            request(state, "identity", json!({}), "checking")
        },
        "final" => {
            if data["subject"] != state["subject"] { return fail("IDENTITY") }
            if data["read_only"] != true { return fail("INCOMPLETE") }
            state["identity_refs"].as_array_mut().unwrap().push(event["receipt"].clone());
            let holdings: Vec<Value> = state["rows"].as_object().unwrap().iter()
                .filter(|(_, amount)| amount.as_str() != Some("0"))
                .map(|(symbol, amount)| json!({"symbol":symbol,"name":symbol,"quantity":amount,
                    "market":"unmapped_synthetic","category":"crypto","currency":"USD"})).collect();
            let empty = if holdings.is_empty() { state["refs"].as_array().unwrap().last().cloned().unwrap_or(Value::Null) } else { Value::Null };
            json!({"result":{"identity":{"kind":"stable","value":state["subject"],"evidence":state["identity_refs"]},
                "batches":[{"scope":"holdings","kind":"quantity","timestamp_kind":"retrieved",
                    "as_of":input["context"]["acquired_at"],"holdings":holdings,"evidence":state["refs"],
                    "empty_evidence":empty,"warnings":["合成 API；数量来自源站，价格与成本未知。"]}]}})
        },
        _ => fail("INCOMPLETE"),
    }
}

folio_connector_sdk::export_connector!(workflow);
