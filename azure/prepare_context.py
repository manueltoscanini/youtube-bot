"""Create a whitelisted, credential-free Docker context without editing the director."""
import argparse
import ast
import os
import shutil
import tempfile
from pathlib import Path


def sanitize_director(text):
    replacements = {'BASE_DIR': "os.environ.get('YOUTUBE_BOT_HOME', os.path.dirname(os.path.abspath(__file__)))"}
    replacements.update({name: f"os.environ.get('{env}', '')" for name, env in {
        'OPENROUTER_KEY': 'OPENROUTER_API_KEY', 'COVERR_KEY': 'COVERR_API_KEY',
        'PIXABAY_KEY': 'PIXABAY_API_KEY', 'PEXELS_KEY': 'PEXELS_API_KEY'}.items()})
    lines = text.splitlines(keepends=True)
    edits = []
    found = set()
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in replacements:
                edits.append((node.lineno - 1, node.end_lineno, f'{name} = {replacements[name]}\n'))
                found.add(name)
    if found != replacements.keys():
        raise ValueError('Director credential declarations changed; review context sanitizer')
    for start, end, replacement in reversed(edits):
        lines[start:end] = [replacement]
    # Debian FFmpeg 5.1 requires a positive gradient speed; keep the cloud shade nearly static.
    result = ''.join(lines).replace(':speed=0,', ':speed=0.00001,')
    ast.parse(result)
    return result


def prepare(source, output):
    source, output = Path(source).resolve(), Path(output).absolute()
    if output.exists():
        raise ValueError('Build context already exists; choose a new --output directory')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='autopilot-build-', dir=output.parent) as temp:
        stage = Path(temp) / 'context'
        stage.mkdir()
        (stage / 'autopilot_renderer.py').write_text(
            sanitize_director((source / 'auto_director_pro.py').read_text(encoding='utf-8')), encoding='utf-8')
        shutil.copyfile(source / 'autopilot_daily.py', stage / 'autopilot_daily.py')
        (stage / 'autopilot').mkdir()
        for name in ('__init__.py', 'policy.py', 'state.py', 'youtube.py', 'render.py', 'viral.py'):
            shutil.copyfile(source / 'autopilot' / name, stage / 'autopilot' / name)
        (stage / 'viral_intel').mkdir()
        for name in ('__init__.py', '__main__.py', 'analyzer.py', 'cli.py', 'extractor.py', 'ideator.py', 'llm.py', 'radar.py'):
            shutil.copyfile(source / 'viral_intel' / name, stage / 'viral_intel' / name)
        for channel in ('cosmobite', 'mythosbite', 'cryptobite'):
            niche_target = stage / 'viral_intel' / 'niches' / channel
            niche_target.mkdir(parents=True)
            shutil.copyfile(source / 'viral_intel' / 'niches' / channel / 'sources.json',
                            niche_target / 'sources.json')
        hook_skill = source / 'hook-formulas-1.0.0' / 'SKILL.md'
        if hook_skill.exists():
            (stage / 'hook-formulas-1.0.0').mkdir()
            shutil.copyfile(hook_skill, stage / 'hook-formulas-1.0.0' / 'SKILL.md')
        for name in ('Dockerfile', 'requirements.txt', '.dockerignore'):
            shutil.copyfile(source / 'azure' / name, stage / name)
        for channel in ('cosmobite', 'mythosbite', 'cryptobite'):
            target = stage / 'channels' / channel / 'branding'
            target.mkdir(parents=True)
            shutil.copyfile(source / 'channels' / channel / 'branding' / 'outro_subscribe_4s.mp4',
                            target / 'outro_subscribe_4s.mp4')
        if any(p.suffix == '.pickle' or p.name.startswith('.env') or 'client_secret' in p.name for p in stage.rglob('*')):
            raise ValueError('Unexpected credential file in context')
        os.replace(stage, output)
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1] / '.azure-build')
    args = parser.parse_args()
    path = prepare(Path(__file__).resolve().parents[1], args.output)
    print(f'Sanitized context ready: {path}')
