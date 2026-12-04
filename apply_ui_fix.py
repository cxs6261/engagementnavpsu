"""Update timeout wording in app.html while preserving your existing layout.
Run from your chatbot folder: python apply_ui_fix.py
"""
import argparse
from datetime import datetime
from pathlib import Path
import shutil


def update(path):
    original = path.read_text(encoding='utf-8')
    text = original
    fixes = [
        ("textContent: 'Not covered by official pages'",
         "textContent: data.status_label || 'Not covered by official pages'"),
        ('ans.textContent = "I couldn\'t verify an answer to that from official Penn State Engineering pages.";',
         'ans.textContent = data.message || "I couldn\'t verify an answer to that from official Penn State Engineering pages.";'),
        ("document.createTextNode('Closest official page: ')",
         "document.createTextNode((data.status || '').indexOf('model_') === 0 ? 'Official page: ' : 'Closest official page: ')"),
    ]
    for old, new in fixes:
        if old in text:
            text = text.replace(old, new)
        elif new not in text:
            raise ValueError('app.html differs from the supported version; no changes made. Merge ui_timeout.patch manually.')
    text = text.replace('Common questions use reviewed answers linked to official pages.',
                        'Your question is matched to indexed College of Engineering pages.')
    text = text.replace('Other questions are matched to indexed pages by keywords and meaning.',
                        'Relevant passages support an answer with official source links.')
    if text == original:
        return None
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    backup = path.with_name(path.name + '.before_light_patch_' + stamp)
    shutil.copy2(path, backup)
    path.write_text(text, encoding='utf-8')
    return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--file', type=Path, default=Path('app.html'))
    args = parser.parse_args()
    try:
        backup = update(args.file)
    except (OSError, ValueError) as error:
        parser.exit(1, str(error) + '\n')
    print('Updated app.html; backup: ' + str(backup) if backup else 'UI fix already applied.')


if __name__ == '__main__':
    main()
