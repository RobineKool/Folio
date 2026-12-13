//! Replace the statement field rules while keeping the host program unchanged.
use folio_connector_sdk::{fail, json, json_statement, request, Value};

fn workflow(input: Value) -> Value {
    if input["event"]["kind"] == "start" {
        if input["context"]["method"] == "mail" {
            return request(json!({"mail":true}), "mailbox", json!({}), "reading");
        }
        return request(json!({}), "statement", json!({}), "reading");
    }
    if input["state"]["mail"] == true {
        let Some(items) = input["event"]["data"]["items"].as_array() else { return fail("INCOMPLETE") };
        // This teaching template accepts one unambiguous complete statement.
        // Production workflows must reconcile multiple dates/accounts explicitly.
        if items.len()!=1 || !items[0]["handle"].is_string() { return fail("INCOMPLETE") }
        return request(json!({}), "attachment", json!({"handle":items[0]["handle"]}), "reading");
    }
    json_statement(&input["event"], "holdings")
}

folio_connector_sdk::export_connector!(workflow);
