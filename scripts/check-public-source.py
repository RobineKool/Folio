"""Check candidate source files and local documentation links before publication.

Run from any directory. This checks the Git-selected working tree, not history;
scan the final release repository with a secret scanner separately.
"""
import html
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile
from urllib.parse import unquote, urlsplit


BUILD_PATH = re.compile(rb'(?:\b[A-Z]:[\\/](?![\\/])[\w .-]+[\\/]|[\\/]\.codex[\\/]worktrees[\\/])', re.I)


def main():
    root = Path(__file__).resolve().parents[1]
    names = set(subprocess.check_output(
        ['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'],
        cwd=root).decode('utf-8').split('\0')) - {''}
    errors = []
    home = os.environ.get('USERPROFILE', '')
    private_prefixes = []
    if home:
        private_prefixes = [value.encode('utf-8').lower() for value in
                            (home, home.replace('\\', '/'), home.replace('\\', '\\\\'))]
    links = 0
    for name in sorted(names):
        path = root / name
        if path.is_symlink() or not path.is_file():
            errors.append({'path': name, 'reason': 'missing file or symlink'})
            continue
        if set(Path(name).parts) & {'data', 'private', 'secrets', 'credentials', 'tmp', 'outputs', 'node_modules', '.venv'}:
            errors.append({'path': name, 'reason': 'private or generated directory'})
        if path.name.startswith('.env') or path.suffix.lower() in {'.pem', '.key', '.pfx', '.p12', '.dpapi', '.db', '.sqlite', '.sqlite3'}:
            errors.append({'path': name, 'reason': 'private file type'})
        content = path.read_bytes()
        if any(prefix in content.lower() for prefix in private_prefixes):
            errors.append({'path': name, 'reason': 'current Windows profile path'})
        if path.suffix == '.wasm' and BUILD_PATH.search(content):
            errors.append({'path': name, 'reason': 'build directory in Wasm'})
        if path.suffix == '.folio-adapter':
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                for member in archive.namelist():
                    if member.endswith('.wasm') and BUILD_PATH.search(archive.read(member)):
                        errors.append({'path': name + '!' + member, 'reason': 'build directory in signed Wasm'})
        if path.suffix.lower() != '.md':
            continue
        text = content.decode('utf-8-sig')
        # Skip fenced examples; check inline Markdown, reference definitions and HTML images.
        text = re.sub(r'(?ms)^(`{3,}|~{3,}).*?^\1\s*$', '', text)
        targets = re.findall(r'!?\[[^\]\n]*\]\(<?([^\s)>]+)>?(?:\s+[^)]*)?\)', text)
        targets += re.findall(r'(?m)^\s*\[[^\]]+\]:\s*<?([^\s>]+)>?', text)
        targets += re.findall(r'(?:src|href)=["\']([^"\']+)["\']', text)
        for target in targets:
            parsed = urlsplit(html.unescape(target))
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            links += 1
            resolved = (path.parent / unquote(parsed.path)).resolve()
            if not resolved.is_relative_to(root):
                errors.append({'path': name, 'target': target, 'reason': 'link outside repository'})
                continue
            relative = resolved.relative_to(root).as_posix()
            if relative not in names and not any(n.startswith(relative.rstrip('/') + '/') for n in names):
                errors.append({'path': name, 'target': target, 'reason': 'target absent from source distribution'})
    print(json.dumps({'files': len(names), 'local_links': links, 'errors': errors}, ensure_ascii=False, indent=2))
    return bool(errors)


if __name__ == '__main__':
    sys.exit(main())
