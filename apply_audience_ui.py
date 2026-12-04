"""Show partial/general-answer labels without replacing the page layout."""
import argparse
from datetime import datetime
from pathlib import Path
import shutil


def update(path):
    original = path.read_text(encoding='utf-8')
    text = original
    fixes = [
        ("textContent: 'Official sources'", "textContent: data.answer_label || 'Official sources'"),
        ('renderAnswer(ans, data.answer, id); card.appendChild(ans);',
         'renderAnswer(ans, data.answer, id); card.appendChild(ans);\n'
         "      if (data.answer_note) card.appendChild(el('p', 'answer-note', data.answer_note));"),
        ('      card.appendChild(src);', '      if (data.citations.length) card.appendChild(src);'),
    ]
    for old, new in fixes:
        if new in text:
            continue
        if old not in text:
            raise ValueError('Unsupported app.html; no changes made. Merge audience_ui.patch manually.')
        text = text.replace(old, new)
    text = text.replace('Answers cite official pages only', 'Company engagement · Sources and guidance')
    text = text.replace('Any sentence without a citation is removed before you see it.',
                        'Specific Penn State facts cite sources. General guidance and missing details are labeled.')
    text = text.replace("Ask in plain language. Every sentence in an answer is tied to an official College of Engineering page, and the sources are listed under it. If the official pages don't cover your question, the Navigator says so and points you to the right office instead of guessing.",
                        'Explore recruiting, capstone sponsorship, research partnerships and other ways your company can work with Penn State Engineering. Answers link to relevant sources and label general guidance or missing details.')
    if text == original:
        return None
    backup = path.with_name(path.name + '.before_audience_patch_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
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
    print('Updated page; backup: ' + str(backup) if backup else 'Audience UI already applied.')


if __name__ == '__main__':
    main()
