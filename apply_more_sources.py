"""Use five retrieved passages and three main source pages.

Run beside serve.py after applying the audience/profile patch:
    python apply_more_sources.py
"""
import argparse
from datetime import datetime
from pathlib import Path
import shutil

SETTINGS = {'NAVIGATOR_TOP_K': '5', 'NAVIGATOR_MAX_SOURCES': '3'}
SOURCE_GUIDANCE = (
    'Source breadth: For broad engagement questions, use 2-3 distinct relevant source '
    'pages when the retrieved evidence supports them. For narrow questions, cite only '
    'the sources needed. Do not add irrelevant citations just to reach a count.'
)


def configuration(text):
    lines = []
    seen = set()
    for line in text.splitlines():
        key = line.partition('=')[0].strip()
        if key in SETTINGS:
            lines.append(key + '=' + SETTINGS[key])
            seen.add(key)
        else:
            lines.append(line)
    lines.extend(key + '=' + value for key, value in SETTINGS.items() if key not in seen)
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, default=Path.cwd())
    args = parser.parse_args()
    project = args.project.resolve()
    prompt = project / 'system_prompt.txt'
    env = project / '.env'
    if not (project / 'answer.py').is_file() or not prompt.is_file():
        parser.error('Run this in the chatbot folder containing answer.py and system_prompt.txt (audience/profile patch).')
    old_env = env.read_text(encoding='utf-8-sig') if env.exists() else ''
    old_prompt = prompt.read_text(encoding='utf-8-sig')
    new_prompt = old_prompt if SOURCE_GUIDANCE in old_prompt else old_prompt.rstrip() + '\n\n' + SOURCE_GUIDANCE + '\n'
    updates = [(env, old_env, configuration(old_env)), (prompt, old_prompt, new_prompt)]
    updates = [(p, old, new) for p, old, new in updates if old != new]
    if not updates:
        print('Five passages and three main sources are already configured.')
        return
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    # Read both files first and back up existing versions before applying edits.
    for path, old, new in updates:
        if path.exists():
            backup = path.with_name(path.name + '.before_more_sources_' + stamp)
            shutil.copy2(path, backup)
            print('Backup: ' + str(backup))
    for path, old, new in updates:
        path.write_text(new, encoding='utf-8')
    print('Configured five retrieved passages and up to three main source pages.')
    print('Excerpt length, output token budget and search-candidate limit are unchanged.')
    print('Restart serve.py and hard-refresh the browser. Terminal environment variables override .env.')


if __name__ == '__main__':
    main()
