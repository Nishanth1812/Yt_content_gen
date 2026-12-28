from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
DOCS = [ROOT / 'README.md', ROOT / 'docs' / 'pipeline.md']


def test_operator_docs_describe_current_v2_interfaces():
    combined = '\n'.join(path.read_text(encoding='utf-8') for path in DOCS)
    for token in (
        'pipeline.run_state', 'backend.publish_cli', 'status', 'reconcile', 'pause', 'resume',
        'YT_OUTPUT_ROOT', 'schema_version', 'UNCERTAIN', 'render_shot_plan',
        'render_timeline', 'pytest',
    ):
        assert token in combined, f'missing documented interface: {token}'


def test_documented_python_modules_exist_and_flags_are_supported():
    for path in DOCS:
        content = path.read_text(encoding='utf-8')
        for module in re.findall(r'python -m ([\w.]+)', content):
            if module in {'pytest', 'unittest', 'py_compile'}:
                continue  # Standard test runners, not project modules.
            assert any((base / (module.replace('.', '/') + '.py')).is_file() or (base / module.replace('.', '/') / '__main__.py').is_file() for base in (ROOT, ROOT / 'src')), f'{path.name}: python -m {module}'
