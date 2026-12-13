//! Synthetic paged API; the host simulator supplies observations, never a network.
use folio_connector_sdk::{fail, json, page_complete, request, Value};

fn workflow(input: Value) -> Value {
    let event = &input["event"];
    if event["kind"] == "start" {
        return request(json!({"page": 1}), "positions", json!({"page": 1}), "reading");
    }
    if event["kind"] != "observation" || !event["receipt"].is_string() {
        return fail("INCOMPLETE");
    }
    let mut state = input["state"].clone();
    let data = &event["data"];
    let expected = state["page"].as_u64().unwrap_or(0);
    let page = data["page"].as_u64().unwrap_or(0);
    let pages = data["pages"].as_u64().unwrap_or(0);
    if !page_complete(expected, page, pages, 32) || data["complete"] != true {
        return fail("INCOMPLETE");
    }
    if page == 1 {
        if data["account"].as_str().unwrap_or("").is_empty() {
            return fail("IDENTITY");
        }
        state["account"] = data["account"].clone();
        state["as_of"] = data["as_of"].clone();
        state["total"] = data["total"].clone();
        state["pages"] = json!(pages);
        state["holdings"] = json!([]);
        state["receipts"] = json!([]);
    } else if state["account"] != data["account"] {
        return fail("IDENTITY");
    } else if state["as_of"] != data["as_of"] || state["total"] != data["total"] || state["pages"] != data["pages"] {
        return fail("SOURCE_CHANGED");
    }
    let Some(rows) = data["rows"].as_array() else { return fail("INCOMPLETE") };
    if rows.is_empty() && pages > 1 { return fail("INCOMPLETE") }
    for row in rows {
        if state["holdings"].as_array().unwrap().iter().any(|h| h["symbol"] == row["symbol"]) {
            return fail("INCOMPLETE");
        }
        state["holdings"].as_array_mut().unwrap().push(json!({
            "symbol": row["symbol"], "name": row["symbol"], "market": "us_stock", "category": "stock",
            "currency": "USD", "quantity": row["quantity"], "value": row["value"]
        }));
    }
    state["receipts"].as_array_mut().unwrap().push(event["receipt"].clone());
    if page < pages {
        state["page"] = json!(page + 1);
        return request(state, "positions", json!({"page": page + 1}), "reading");
    }
    json!({"progress": "checking", "result": {
        "identity": {"kind": "stable", "value": state["account"], "evidence": state["receipts"]},
        "batches": [{"scope": "holdings", "kind": "quantity_value", "as_of": state["as_of"],
            "timestamp_kind": "source", "holdings": state["holdings"], "totals": {"USD": state["total"]},
            "evidence": state["receipts"],
            "empty_evidence": if state["holdings"].as_array().unwrap().is_empty() { event["receipt"].clone() } else { Value::Null }
        }]
    }})
}

folio_connector_sdk::export_connector!(workflow);
