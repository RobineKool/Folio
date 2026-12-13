//! Pure synthetic API parser. The host validates the output and owns every side effect.
use serde_json::{json, Value};

fn parse_document(bytes: &[u8]) -> Vec<u8> {
    let input: Value = serde_json::from_slice(bytes).expect("input JSON");
    let data = &input["responses"];
    let rows = data["positions"]["rows"].as_array().expect("positions");
    let holdings: Vec<Value> = rows.iter().map(|row| json!({
        "symbol": row["symbol"], "name": row["symbol"], "market": "us_stock",
        "currency": "USD", "category": "stock", "quantity": row["quantity"], "value": row["value"]
    })).collect();
    serde_json::to_vec(&json!({
        "as_of": data["summary"]["date"], "account_key": data["summary"]["account"],
        "holdings": holdings, "totals": {"USD": data["summary"]["totalUSD"]},
        "complete": data["positions"]["complete"],
        "empty_confirmed": rows.is_empty() && data["summary"]["empty"].as_bool() == Some(true)
    })).unwrap()
}

folio_adapter_sdk::export_parser!(parse_document);
