//! Platform-owned workflow. The app only executes declared capabilities.
mod desktop;
mod statement;
use folio_connector_sdk::{Value,fail};

fn category(symbol: &str) -> &'static str {
    match symbol {
        "SPY" | "QQQ" | "VOO" | "VTI" | "IVV" => "etf",
        _ => "stock",
    }
}

fn connector_step(input:Value)->Value {
    let result = match input["context"]["method"].as_str() {
        Some("file" | "mail") => statement::step(input),
        _ => desktop::step(input),
    };
    match result {
        Ok(output)=>output,
        Err(code)=>fail(code),
    }
}
folio_connector_sdk::export_connector!(connector_step);
