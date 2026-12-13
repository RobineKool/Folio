//! Fixed DOM fields, stable account ID and two settled reads; no guest scripts.
use folio_connector_sdk::{fail, json, request, Value};
use std::collections::BTreeSet;

// This teaching source displays canonical nonnegative amounts with two decimals.
// Larger/unknown formats fail rather than rounding through floating point.
fn cents(value: &Value) -> Option<i128> {
    let text = value.as_str()?.trim();
    if text.len() > 32 { return None }
    let (whole, fraction) = text.split_once('.')?;
    if whole.is_empty() || fraction.len() != 2 || !whole.bytes().chain(fraction.bytes()).all(|c| c.is_ascii_digit()) { return None }
    whole.parse::<i128>().ok()?.checked_mul(100)?.checked_add(fraction.parse::<i128>().ok()?)
}
fn amount(value: i128) -> String { format!("{}.{:02}", value / 100, value % 100) }

fn workflow(input: Value) -> Value {
    if input["event"]["kind"] == "start" {
        return request(json!({"phase":"navigate"}), "navigate", json!({}), "opening");
    }
    let event = &input["event"];
    if event["kind"] != "observation" || !event["receipt"].is_string() { return fail("INCOMPLETE") }
    let mut state = input["state"].clone();
    let data = &event["data"];
    match state["phase"].as_str().unwrap_or("") {
        "navigate" => {
            if data["navigated"] != true { return fail("INCOMPLETE") }
            request(json!({"phase":"ready","attempts":1}), "waiting", json!({}), "opening")
        },
        "ready" => {
            if data["ready"] != true {
                let attempts = state["attempts"].as_u64().unwrap_or(5);
                if attempts >= 5 { return fail("LOGIN_REQUIRED") }
                state["attempts"] = json!(attempts + 1);
                return request(state, "waiting", json!({}), "opening");
            }
            state = json!({"phase":"read","document":data["document"],"round":0,"step":0,"first":{},"refs":[]});
            request(state, "identity", json!({}), "reading")
        },
        "settle" => {
            if data["ready"] != true || data["document"] != state["document"] { return fail("INCOMPLETE") }
            state["phase"] = json!("read");
            request(state, "identity", json!({}), "reading")
        },
        "read" => {
            let step = state["step"].as_u64().unwrap_or(4) as usize;
            let names = ["identity", "summary", "inventory", "identity"];
            if step > 3 || data["page"] != "account" || data["view"] != names[step]
                || data["document"] != state["document"] { return fail("IDENTITY") }
            let Some(rows) = data["items"].as_array() else { return fail("INCOMPLETE") };
            if names[step] == "identity" {
                if rows.len() != 1 { return fail("IDENTITY") }
                let Some(subject) = rows[0]["subject"].as_str().filter(|s| !s.trim().is_empty()) else { return fail("IDENTITY") };
                if subject.chars().any(|c| "*•●…×".contains(c)) { return fail("IDENTITY") }
                if state.get("subject").is_some() && state["subject"] != subject.trim() { return fail("IDENTITY") }
                state["subject"] = json!(subject.trim());
            } else if state["round"] == 0 {
                state["first"][names[step]] = json!(rows);
            } else if state["first"][names[step]].as_array() != Some(rows) { return fail("INCOMPLETE") }
            state["refs"].as_array_mut().unwrap().push(event["receipt"].clone());
            if step < 3 {
                state["step"] = json!(step + 1);
                return request(state, names[step + 1], json!({}), "reading");
            }
            if state["round"] == 0 {
                state["round"] = json!(1); state["step"] = json!(0); state["phase"] = json!("settle");
                return request(state, "settling", json!({}), "checking");
            }
            let summary = &state["first"]["summary"];
            if summary.as_array().map(|a| a.len()) != Some(1) { return fail("INCOMPLETE") }
            let Some(total) = cents(&summary[0]["total"]) else { return fail("INCOMPLETE") };
            let Some(count) = summary[0]["count"].as_str().and_then(|s| s.parse::<usize>().ok()) else { return fail("INCOMPLETE") };
            let Some(items) = state["first"]["inventory"].as_array() else { return fail("INCOMPLETE") };
            if count != items.len() || count > 1000 || count == 0 && (total != 0 || summary[0]["empty"] != "EMPTY") { return fail("INCOMPLETE") }
            let mut holdings = Vec::new(); let mut symbols = BTreeSet::new(); let mut sum = 0i128;
            for row in items {
                let (Some(symbol), Some(name), Some(value)) = (row["symbol"].as_str(), row["name"].as_str(), cents(&row["value"])) else { return fail("INCOMPLETE") };
                if !symbols.insert(symbol.trim()) { return fail("INCOMPLETE") }
                let Some(next) = sum.checked_add(value) else { return fail("INCOMPLETE") }; sum = next;
                holdings.push(json!({"symbol":symbol.trim(),"name":name.trim(),"value":amount(value),
                    "market":"unmapped_synthetic","category":"other","currency":"USD"}));
            }
            if sum != total { return fail("INCOMPLETE") }
            let empty = if holdings.is_empty() { state["refs"][6].clone() } else { Value::Null };
            json!({"result":{"identity":{"kind":"stable","value":state["subject"],"evidence":state["refs"]},
                "batches":[{"scope":"holdings","kind":"value","as_of":input["context"]["acquired_at"],
                    "timestamp_kind":"retrieved","valuation":"source","holdings":holdings,"totals":{"USD":amount(total)},
                    "evidence":state["refs"],"empty_evidence":empty,"warnings":["合成网页市值；数量、价格与成本未知。"]}]}})
        },
        _ => fail("INCOMPLETE"),
    }
}

folio_connector_sdk::export_connector!(workflow);
