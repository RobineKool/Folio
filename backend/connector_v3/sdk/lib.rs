//! Pure JSON step ABI. No host imports, credentials, network or filesystem.
pub use serde_json::{json, Value};

pub fn fail(code: &str) -> Value {
    json!({"error": {"code": code}})
}

pub fn request(state: Value, operation: &str, arguments: Value, progress: &str) -> Value {
    // Move potentially large state/observations instead of serializing a borrowed
    // Value through json!, which clones the entire tree on every workflow step.
    let mut request = serde_json::Map::new();
    request.insert("operation".into(), Value::String(operation.into()));
    request.insert("arguments".into(), arguments);
    let mut output = serde_json::Map::new();
    output.insert("state".into(), state);
    output.insert("request".into(), Value::Object(request));
    output.insert("progress".into(), Value::String(progress.into()));
    Value::Object(output)
}

/// Bounded pagination. The connector supplies the platform-specific fields;
/// a missing/repeated page cannot silently become an empty successful result.
pub fn page_complete(expected: u64, actual: u64, pages: u64, maximum: u64) -> bool {
    expected > 0 && actual == expected && pages >= actual && pages <= maximum
}

/// Rule template for complete JSON statements obtained through file.read_text.
/// Money stays as strings. The host independently checks shape, totals, evidence
/// and account binding; `complete` here is only a publisher-side precondition.
pub fn json_statement(event: &Value, scope: &str) -> Value {
    if event["kind"] != "observation" || !event["receipt"].is_string() {
        return fail("INCOMPLETE");
    }
    let Some(text) = event["data"]["text"].as_str() else { return fail("INCOMPLETE") };
    let Ok(statement) = serde_json::from_str::<Value>(text) else { return fail("INCOMPLETE") };
    let Some(rows) = statement["holdings"].as_array() else { return fail("INCOMPLETE") };
    if statement["complete"] != true || !statement["as_of"].is_string() || !statement["totals"].is_object()
        || !matches!(statement["kind"].as_str(), Some("quantity" | "value" | "quantity_value")) {
        return fail("INCOMPLETE");
    }
    if statement["account"].as_str().unwrap_or("").is_empty() { return fail("IDENTITY") }
    json!({"result": {
        "identity": {"kind": "stable", "value": statement["account"], "evidence": [event["receipt"]]},
        "batches": [{"scope": scope, "kind": statement["kind"], "as_of": statement["as_of"],
            "timestamp_kind": "source", "holdings": rows, "totals": statement["totals"],
            "liabilities": statement.get("liabilities").cloned().unwrap_or(json!({})),
            "valuation": statement.get("valuation").cloned().unwrap_or(json!("market")),
            "warnings": statement.get("warnings").cloned().unwrap_or(json!([])),
            "evidence": [event["receipt"]], "empty_evidence": if rows.is_empty() { event["receipt"].clone() } else { Value::Null }
        }]
    }})
}

/// Every step gets a fresh instance. Persist only JSON state returned to the host.
/// wasm32-unknown-unknown is required; WASI imports are rejected by the host.
#[macro_export]
macro_rules! export_connector {
    ($connector:path) => {
        #[no_mangle]
        pub extern "C" fn alloc(length: u32) -> u32 {
            Box::into_raw(vec![0u8; length as usize].into_boxed_slice()) as *mut u8 as u32
        }
        #[no_mangle]
        pub unsafe extern "C" fn step(pointer: u32, length: u32) -> u64 {
            let input = std::slice::from_raw_parts(pointer as *const u8, length as usize);
            let value = match $crate::serde_from_slice(input) {
                Ok(input) => $connector(input),
                Err(_) => $crate::fail("INCOMPLETE"),
            };
            let output = $crate::serde_to_vec(&value).expect("JSON serialization");
            let size = output.len() as u64;
            let start = Box::into_raw(output.into_boxed_slice()) as *mut u8 as u64;
            (start << 32) | size
        }
    };
}

pub use serde_json::{from_slice as serde_from_slice, to_vec as serde_to_vec};
