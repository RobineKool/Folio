/** Quoted CSV cell with spreadsheet-formula neutralization for untrusted names. */
export function csvCell(value: unknown): string {
  let text = String(value ?? '');
  // Spreadsheet importers can ignore leading spaces, tabs or newlines.
  if (/^[\s\uFEFF]*[=+@-]/u.test(text)) text = "'" + text;
  return '"' + text.replaceAll('"', '""') + '"';
}
