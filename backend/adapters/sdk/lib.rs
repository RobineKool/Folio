//! Export a pure UTF-8 JSON parser. Compile for wasm32-unknown-unknown.
//! The function receives input JSON and must return ImportBatch (v1) or ImportSet (v2) JSON bytes.
//! Protocol is selected by manifest.protocol_version; no ABI changes are required.
#[macro_export]
macro_rules! export_parser {
    ($parser:path) => {
        #[no_mangle]
        pub extern "C" fn alloc(length: u32) -> u32 {
            Box::into_raw(vec![0u8; length as usize].into_boxed_slice()) as *mut u8 as u32
        }
        #[no_mangle]
        pub unsafe extern "C" fn parse(pointer: u32, length: u32) -> u64 {
            let input = std::slice::from_raw_parts(pointer as *const u8, length as usize);
            let output: Vec<u8> = $parser(input);
            let size = output.len() as u64;
            let start = Box::into_raw(output.into_boxed_slice()) as *mut u8 as u64;
            (start << 32) | size
        }
    };
}
