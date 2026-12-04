"""Set only the light-search budgets in .env, preserving model and credentials."""
import argparse
from datetime import datetime
from pathlib import Path
import shutil

SETTINGS = {
    'NAVIGATOR_SEARCH_CANDIDATES': '20',
    'NAVIGATOR_TOP_K': '3',
    'NAVIGATOR_MAX_SOURCES': '2',
    'NAVIGATOR_SOURCE_CHARS': '1000',
    'NAVIGATOR_LLM_MAX_TOKENS': '200',
}


def update(path):
    original = path.read_text(encoding='utf-8-sig') if path.exists() else ''
    lines = []
    seen = set()
    for line in original.splitlines():
        key = line.partition('=')[0].strip()
        if key in SETTINGS:
            lines.append(key + '=' + SETTINGS[key])
            seen.add(key)
        else:
            lines.append(line)
    lines.extend(key + '=' + value for key, value in SETTINGS.items() if key not in seen)
    text = '\n'.join(lines) + '\n'
    if text == original:
        return None
    backup = None
    if path.exists():
        backup = path.with_name(path.name + '.before_light_patch_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
        shutil.copy2(path, backup)
    path.write_text(text, encoding='utf-8')
    return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--file', type=Path, default=Path('.env'))
    args = parser.parse_args()
    backup = update(args.file)
    print('Light-search budgets configured. Restart serve.py to apply them.')
    if backup:
        print('Previous configuration saved to: ' + str(backup))


if __name__ == '__main__':
    main()
