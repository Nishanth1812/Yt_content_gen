import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def names(requirements):
    return {re.split(r'[\[<>=!~; ]', item, 1)[0].lower() for item in requirements}

def test_light_install_and_documented_extras():
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']
    extras = project.get('optional-dependencies', {})
    assert {'pytest', 'pytest-timeout'} <= names(extras.get('test', []))
    heavy = {'torch', 'torchaudio', 'chatterbox-tts', 'faster-whisper', 'resemblyzer'}
    assert not heavy & names(project['dependencies'])
    assert heavy <= names(extras.get('media', []))
    readme = (ROOT / 'README.md').read_text().lower()
    for extra in extras:
        assert f'--extra {extra}' in readme
